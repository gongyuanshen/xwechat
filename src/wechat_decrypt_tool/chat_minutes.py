"""Summarize explicitly selected chat evidence through the selected, authorized minutes model."""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .ai.agent_budget import input_limit, output_limit, request_size
from .ai.diagnostics import observed
from .ai.messages import iter_message_pages
from .ai.model_execution import model_policy
from .ai.providers import ProviderFailure, analysis_messages
from .ai.schemas import Point
from .ai.service import validate_sources


RECENT_LIMIT = 80
_TEXT_LIMIT = 120_000
# XML/print layout controls are not part of the document language.
_BAD_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff\u202a-\u202e\u2066-\u2069]")
_MINUTES_FIELDS = (
    "把每条发言中不同的事实分开归类，不要重复。概览 概述会议，讨论话题 只列讨论主题。"
    "已确认的决定 回答“最终确定了什么？”只摘录已经确认的决定，不写任务或要求。"
    "明确交办的任务 回答“接下来谁要做什么？”只摘录明确要求或承诺去做的工作，保留原文中出现的负责人和期限。"
    "同一条消息中既有决定又有待办时，分别摘录对应原句，不能把同一件事同时放进两个栏目。"
    "概览中的决定仍须列入 已确认的决定。忽略重复的背景材料。没有依据的栏目填空数组，不补写细节。"
    "各条 sources 只填能证明它的来源 ID。\n以下例子仅用于示范分类，不是资料：\n"
    '“决定选用红色。” → {"已确认的决定":[{"text":"决定选用红色。","sources":["x"]}],"明确交办的任务":[]}\n'
    '“要不要增加一班？尚未确定。” → {"已确认的决定":[],"明确交办的任务":[],"讨论话题":[{"text":"要不要增加一班？尚未确定。","sources":["x"]}]}\n'
    '“我明天寄出样品。” → {"已确认的决定":[],"明确交办的任务":[{"text":"我明天寄出样品。","sources":["x"]}]}\n'
)
_PASSAGE_FIELDS = (
    "依据原文整理概览。category 标明分段提取的类型：明确待办放到“明确交办的任务”，明确决定放到“已确认的决定”。"
    "原文包含其他明确结论或任务时分别摘录，不作猜测。讨论话题只列讨论主题。每一项 sources 填能支持该项的来源 ID。"
    "没有依据的栏目填空数组，不改写负责人和期限。"
)
_MERGE_FIELDS = (
    "合并分段纪要，重复的事项只列一次。topics 仅讨论，conclusions 仅决定，todos 仅任务。"
    "保留不同的事项、负责人和期限。仅复制同栏目中直接证明该项的 sources 编号，不连续补号或补充事实。无依据的栏目填空数组。"
)
_FRAGMENT_FIELDS = (
    "overview 填空字符串，最终概览由合并阶段写。topics 只列讨论主题。conclusions 仅列明确决定。"
    "todos 只摘录明确交办或承诺的具体工作，保留原有负责人和期限。负责人或对象不同须分别保留。"
    "同一事项只提取一次，消息序号不算事项。只有确认、致谢或回执，没有具体工作内容时，todos 填空数组。"
    "sources 只填直接证明该项的编号。无依据的栏目填空数组。例如反复说“好的，明天完成”但没有写明做什么：todos=[]。"
)


class MinutesPoint(Point):
    text: str = Field(min_length=1, max_length=1800)
    sources: list[str] = Field(min_length=1, max_length=8)


class MinutesSummary(BaseModel):
    # Ask for assignments before decisions in constrained decoding. Document order is independent.
    overview: str = Field(validation_alias="概览", min_length=1, max_length=3000)
    todos: list[MinutesPoint] = Field(validation_alias="明确交办的任务", max_length=16)
    conclusions: list[MinutesPoint] = Field(validation_alias="已确认的决定", max_length=16)
    topics: list[MinutesPoint] = Field(validation_alias="讨论话题", max_length=16)


class MinutesFragmentPoint(MinutesPoint):
    text: str = Field(min_length=1, max_length=240)


class MinutesFragment(BaseModel):
    # Match MinutesSummary: extract assignments before decisions in constrained decoding.
    overview: Literal[""]
    todos: list[MinutesFragmentPoint] = Field(max_length=16)
    conclusions: list[MinutesFragmentPoint] = Field(max_length=16)
    topics: list[MinutesFragmentPoint] = Field(max_length=2)


class MinutesPassage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["参考资料", "明确决定", "明确待办", "讨论内容"]


def _passage_prompt(text):
    return ("原文：\n" + text + "\n\n为这段资料选择最合适的类别。参考资料包括背景描述、记录、清单和档案，"
            "不是讨论意见。明确决定是已经定下的事项，明确待办是交给人做的任务。")


def recent_minutes_messages(account, username, checkpoint) -> list[dict]:
    pages = iter_message_pages(account, username, None, None, descending=True, page_size=RECENT_LIMIT,
                               max_batch_chars=float("inf"), checkpoint=checkpoint)
    try:
        # Preserve the snapshot's sort_seq and local_id order within each second.
        return list(reversed(next(pages)["messages"]))
    finally:
        pages.close()


def _text(value: str) -> str:
    if not value.strip() or _BAD_TEXT.search(value):
        raise ProviderFailure("纪要包含空内容或不支持的控制字符，未生成文件。")
    return value.strip()


def _minutes_prompt(instruction, material, sources, fields=_MINUTES_FIELDS):
    allowed = "、".join(sorted(sources)) or "无（各栏目不列要点）"
    return instruction + fields + f"本次仅允许引用这些编号：{allowed}。\n资料：" + json.dumps(material, ensure_ascii=False)


def _minutes_rows(rows, fits, capacity, checkpoint, *, paragraphs=False):
    for row in rows:
        text = row["text"]
        # System messages from search can have a space instead of the original newline.
        breaks = [m.end() for m in re.finditer(r"(?:\n|(?<=[。！？])[ \t])\s*", text.rstrip())] if paragraphs else []
        offset = 0
        while offset < len(text):
            checkpoint()
            upper = min(len(text) - offset, capacity)
            # JSON escapes also consume space; fit an exact Unicode prefix without dropping any text.
            low, high = 0, upper
            if fits([{**row, "text": text[offset:offset + upper]}]):
                low = upper
            while low < high:
                middle = (low + high + 1) // 2
                if fits([{**row, "text": text[offset:offset + middle]}]):
                    low = middle
                else:
                    high = middle - 1
            if not low:
                raise ValueError("所选模型的上下文窗口太小，无法容纳一条纪要资料。")
            end = offset + low
            if breaks:
                # Keep both the lead-in and the postscript separate from an oversized paragraph.
                first, after = bisect_right(breaks, offset), bisect_right(breaks, end)
                if first < after:
                    if offset and (not first or breaks[first - 1] != offset):
                        end = breaks[first]
                    elif end < len(text):
                        end = breaks[after - 1]
            yield {**row, "text": text[offset:end]}
            offset = end


def _minutes_groups(items, fits, *, count_limit=None):
    group = []
    for item in items:
        if group and (len(group) == count_limit or not fits([*group, item])):
            yield group
            group = []
        group.append(item)
    if group:
        yield group


def _statements(points):
    return {(point["text"].strip().rstrip("。.!！;；"), source)
            for point in points for source in point["sources"]}


def _minutes_merge_sources(parts, sections=("topics", "conclusions", "todos")):
    return {source for part in parts for section in sections
            for point in part[section] for source in point["sources"]}


@observed("minutes.summarize")
async def summarize_chat_minutes(models, profile: dict, messages: list[dict], account: str, label: str, checkpoint) -> dict:
    if not messages:
        raise ValueError("所选范围没有可生成纪要的消息。")
    if sum(len(message["text"]) for message in messages) > _TEXT_LIMIT:
        raise ValueError("所选消息文字过多，请缩小搜索范围后再生成纪要。")

    # A minutes citation names a selected row, even when another result has the same server message ID.
    messages = [{**message, "source": f"m{number}"} for number, message in enumerate(messages, start=1)]
    rows = [{**{key: row[key] for key in ("source", "time", "sender")},
             "text": row["text"] or f"[{row['kind']}]"} for row in messages]

    # Match the provider's output reservation, including any explicit thinking budget.
    def reserve(target):
        return min(output_limit(profile), max(target, (profile.get("thinking_budget") or 0) + 1))

    final_output, fragment_output = reserve(3072), reserve(1536)
    final_capacity = input_limit(profile, output_tokens=final_output)
    fragment_capacity = input_limit(profile, output_tokens=fragment_output)

    def prompt_sizer(schema):
        extra = None
        if profile.get("model_metadata", {}).get("structured_output") is True:
            extra = {"type": "json_schema", "json_schema": {
                "name": schema.__name__, "strict": True, "schema": schema.model_json_schema(),
            }}
        return lambda prompt: request_size(analysis_messages(prompt, schema), extra)

    final_size = prompt_sizer(MinutesSummary)
    fragment_size = prompt_sizer(MinutesFragment)

    def raw_prompt(batch, partial=False):
        fields = _MINUTES_FIELDS
        if partial:
            fields = _FRAGMENT_FIELDS
        elif any("category" in row for row in batch):
            fields = _PASSAGE_FIELDS
        return _minutes_prompt("总结聊天资料。", batch, {row["source"] for row in batch}, fields)

    def merge_prompt(parts, partial=False):
        instruction = "overview 填空字符串，最终概览由合并阶段写。" if partial else "写概览。"
        # Each point already carries its sources. A second global ID list repeats evidence across sections.
        material = [{key: part[key] for key in ("todos", "conclusions", "topics")} for part in parts]
        return instruction + _MERGE_FIELDS + "\n资料：" + json.dumps(material, ensure_ascii=False, separators=(",", ":"))

    def fits_raw(rows):
        return fragment_size(raw_prompt(rows, partial=True)) <= fragment_capacity

    def fits_merge(parts):
        return fragment_size(merge_prompt(parts, partial=True)) <= fragment_capacity

    async def invoke(prompt, schema, reserved):
        checkpoint()
        with model_policy(strict_output=True, output_tokens=reserved):
            value = await models.invoke(profile, prompt, schema, account=account, checkpoint=checkpoint)
        checkpoint()
        return value

    async def summarize(prompt, material, schema=MinutesSummary, reserved=final_output, *, merge=False):
        sources = _minutes_merge_sources(material) if merge else {row["source"] for row in material}
        result = validate_sources(await invoke(prompt, schema, reserved), sources)
        if merge:
            for section in ("conclusions", "todos"):
                evidence = _minutes_merge_sources(material, (section,))
                if any(source not in evidence for point in result[section] for source in point["sources"]):
                    raise ProviderFailure("合并纪要时，结论或待办缺少对应的分段依据，未生成文件。")
        # One message may support both fields, but not with the very same statement.
        if _statements(result["conclusions"]) & _statements(result["todos"]):
            raise ProviderFailure("模型将同一条原文重复列为结论与待办，未生成纪要。")
        return result

    complete = raw_prompt(rows)
    reference_count = 0
    single_request = final_size(complete) <= final_capacity
    if not single_request:
        passage_output = reserve(128)
        passage_capacity = input_limit(profile, output_tokens=passage_output)
        passage_size = prompt_sizer(MinutesPassage)

        def fits_selection(batch):
            return passage_size(_passage_prompt(batch[0]["text"])) <= passage_capacity

        # The selector can label a passage but cannot rewrite the evidence or its source.
        selected = []
        for row in rows:
            if fits_raw([row]):
                selected.append(row)
                continue
            for piece in _minutes_rows([row], fits_selection, passage_capacity, checkpoint, paragraphs=True):
                category = await invoke(_passage_prompt(piece["text"]), MinutesPassage, passage_output)
                if category["type"] == "参考资料":
                    reference_count += 1
                else:
                    selected.append({**piece, "category": category["type"]})
        if not selected:
            raise ProviderFailure("模型将长消息全部判为参考资料，未选出可核对的发言，未生成文件。")
        rows = selected
        complete = raw_prompt(rows)
        single_request = final_size(complete) <= final_capacity
    if single_request:
        result = await summarize(complete, rows)
    else:
        parts = [await summarize(raw_prompt(chunk, partial=True), chunk, MinutesFragment, fragment_output)
                 for chunk in _minutes_groups(_minutes_rows(rows, fits_raw, fragment_capacity, checkpoint), fits_raw)]
        while True:
            prompt = merge_prompt(parts)
            size = final_size(prompt)
            # Spend only unused output headroom on evidence, retaining at least the
            # fragment reservation (including thinking) and the provider safety margin.
            if size <= fragment_capacity:
                reserved = final_output - max(0, size - final_capacity)
                result = await summarize(prompt, parts, reserved=reserved, merge=True)
                break
            groups = list(_minutes_groups(parts, fits_merge, count_limit=4))
            if len(groups) == len(parts):
                raise ValueError("所选模型的上下文窗口太小，无法合并分段纪要。请缩小资料范围或选择更大窗口的模型。")
            parts = [group[0] if len(group) == 1 else await summarize(merge_prompt(group, partial=True),
                     group, MinutesFragment, fragment_output, merge=True) for group in groups]
    # A classified passage mentioned only in the overview loses its citation in both file formats.
    for category, section in (("明确决定", "conclusions"), ("明确待办", "todos")):
        required = {row["source"] for row in rows if row.get("category") == category}
        cited = {source for point in result[section] for source in point["sources"]}
        if not required <= cited:
            raise ProviderFailure(f"模型遗漏了{category}的分段来源，未生成纪要。")
    descriptions = {
        message["source"]: "第 {} 条，{}，{}".format(
            index, datetime.fromtimestamp(message["time"]).strftime("%Y-%m-%d %H:%M"),
            _text(message["sender"] or "未标明发送者")[:80],
        )
        for index, message in enumerate(messages, start=1)
    }
    sections = []
    for key, title in (("topics", "主要话题"), ("conclusions", "已确定的结论"), ("todos", "待办事项")):
        points = [{"text": _text(point["text"]), "sources": list(dict.fromkeys(descriptions[s] for s in point["sources"]))}
                  for point in result[key]]
        if points:
            sections.append({"title": title, "points": points})
    if not sections:
        raise ProviderFailure("模型没有提供带来源的要点，未生成纪要。")
    scope = f"{label}，共 {len(messages)} 条消息"
    if reference_count:
        scope += f"（模型识别出 {reference_count} 段参考资料，未列入要点）"
    return {"title": "聊天纪要", "scope": scope,
            "overview": _text(result["overview"]), "sections": sections}
