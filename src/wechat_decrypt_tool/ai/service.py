from __future__ import annotations
from .diagnostics import observed, event as diagnostic_event, context as diagnostic_context, new_id, failures
import logging

import asyncio
import copy
import json
import hashlib
import threading
import time
from datetime import datetime, timedelta
from typing import TypedDict

from .agent_budget import model_output_limit
from .media import MediaService
from .model_execution import model_policy
from .messages import advance_cursor, filter_after, read_messages
from .providers import ModelService, ProviderFailure, public_profile
from .schemas import Matches, RuleInput, Summary, TaskInput
from .storage import AIStore
from . import model_access
from .model_selection import routing, selected_profile
from .model_switch import WAITING, rule_choice, rule_feature, scoped
from ..app_paths import get_output_dir
from ..account_workers import account_to_thread
from ..snapshot_registry import SnapshotRegistryError, account_work, create_account_task


_SUMMARY_FIELDS = (
    "overview 用简短的一段话概述资料。把事项分到以下三个栏目，同一事实只写一次。\n"
    "todos 回答谁接下来要做什么。只摘录明确交办或承诺的工作，保留原有负责人和期限。例：我明天负责寄出样品。\n"
    "conclusions 回答最终确定了什么。只摘录已确认的决定或安排，不写任务。例：已确定下周二开课。\n"
    "topics 只列讨论主题，不罗列人名。未决问题只放在这里。例：要不要换场地？尚未决定。\n"
    "示例不是资料。每项 sources 只列直接证明该项的 source，不重复编号。没有依据的栏目填空数组，不补写细节。"
)


class TaskCancelled(Exception):
    pass


class GraphState(TypedDict, total=False):
    task_id: str
    index: int
    conversations: list[dict]
    results: list[dict]
    overview: dict


def split_messages(messages, limit=18000):
    """保持来源标识；长附件逐段送入模型，并为提醒保留前文上下文。"""
    chunks, current, size = [], [], 0
    for message in messages:
        text = message["text"] or f"[{message['kind']}]"
        for offset in range(0, len(text), limit // 2):
            part = {k: message[k] for k in ("source", "time", "sender")}
            part["text"] = text[offset:offset + limit // 2]
            length = len(json.dumps(part, ensure_ascii=False))
            if current and size + length > limit:
                chunks.append(current)
                current, size = [], 0
            current.append(part)
            size += length
    if current:
        chunks.append(current)
    return chunks


def validate_sources(result, allowed, alert=False):
    groups = [result.get("matches", [])] if alert else [result.get(k, []) for k in ("topics", "conclusions", "todos")]
    for group in groups:
        for point in group:
            if any(source not in allowed for source in point.get("sources", [])):
                raise ProviderFailure("模型返回了无效消息来源，请重试")
    return result


def task_options(record):
    return TaskInput.model_validate({k: record[k] for k in TaskInput.model_fields if k in record}).model_dump()


def summary_feature(task):
    return rule_feature(task) if task.get("rule_id") else "summary"


def rule_scope(rule):
    return model_access.digest({k: rule[k] for k in (
        "account", "conversations", "kind", "trigger", "range", "threshold", "daily_time",
        "interval_seconds", "condition", "media", "max_attachment_mb")})


def next_due(rule, now=None):
    now = time.time() if now is None else now
    if rule["trigger"] == "daily":
        hour, minute = map(int, rule["daily_time"].split(":"))
        target = datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target.timestamp() <= now:
            target += timedelta(days=1)
        return target.timestamp()
    return now + (10 if rule["trigger"] == "count" else rule["interval_seconds"])


class AIService:
    def __init__(self, store=None, models=None, reader=None):
        self.store = store or AIStore()
        self.models = models or ModelService(self.store)
        self.media = MediaService(self.store, self.models)
        self.reader = reader or read_messages
        self.loop_task = None
        self.reminder_task = None
        self.worker = None
        self.active_id = None
        self.stopping = False
        self.deleted_accounts = set()
        # 删除账号与重新接入后的首次写入必须互斥。
        self.account_lifecycle_lock = threading.Lock()
        self.rule_locks = {}
        self.recovered_queue = set()

    def check(self, id):
        task = self.store.get("task", id)
        if self.stopping or not task or task.get("cancel_requested") or task["account"] in self.deleted_accounts:
            raise TaskCancelled()
        return task

    def update_task(self, id, **fields):
        task = self.store.get("task", id)
        if task is None:
            return
        if fields.get("stage") and fields["stage"] != task.get("stage"):
            fields["stage_started_at"] = time.time()
            activity = list(task.get("activity", []))
            # 记录真实阶段，不保存模型思考过程或提示词。
            activity.append({"stage": fields["stage"], "time": fields["stage_started_at"]})
            fields["activity"] = activity[-60:]
        if fields.get("status") in {"completed", "failed", "partial", "cancelled"}:
            fields["finished_at"] = time.time()
        fields["updated_at"] = time.time()
        self.store.put("task", task | fields, id=id)
        if fields.get('status') and fields['status'] != task.get('status'):
            diagnostic_event('summary.task.state', level=logging.ERROR if fields['status']=='failed' else logging.INFO,
                             task_id=id, status=fields['status'], failed_count=sum(bool(r.get('error')) for r in fields.get('results', task.get('results', []))))
        self.store.event(task["account"], "task", {"task_id": id, **{k: v for k, v in fields.items() if k in {"status", "stage", "progress"}}})

    def snapshot_models(self, options, rule=None, *, source="user"):
        feature = rule_feature(rule) if rule else "summary"
        account = options["account"]
        text = model_access.target(self.models, account, feature, rule=rule, source=source,
                                   explicit=rule_choice(self.store, options, "text"))
        vision = {}
        if options["media"]:
            vision = model_access.vision_target(self.models, text, rule=rule,
                                                explicit=rule_choice(self.store, options, "vision"))
        return {"text": public_profile(text), "vision": public_profile(vision) if vision else {}}

    def _check_version(self, version):
        if version is not None and routing(self.store).version != version:
            raise ProviderFailure("模型设置已变化，请刷新后确认。", reason="stale_configuration")

    @observed('summary.create_task', id_field='task_id')
    def create_task(self, options):
        data = TaskInput.model_validate(options).model_dump()
        with account_work(get_output_dir() / "databases" / data["account"]), self.store.transaction():
            self._check_version(data["routing_version"])
            return self._enqueue(data, self.snapshot_models(data), "user")

    def _enqueue(self, options, models, source, rule=None, prepared=None):
        # The last complete second is immutable for this request, including manual retries.
        scope = options["range"]
        end = min(scope.get("end") or int(time.time()) - 1, int(time.time()) - 1)
        start = max(0, end - int(scope["hours"] * 3600)) if scope["mode"] == "hours" else scope.get("start")
        task = self.store.put("task", {**options, "range": {**scope, "start": start, "end": end},
            "trace_id": diagnostic_context.get().get('trace_id') or new_id(),
            "status": "queued", "stage": "等待执行", "created": time.time(), "models": models, "source": source,
            "rule_id": rule["id"] if rule else "", "rule_revision": rule["revision"] if rule else None,
            "rule_scope": rule_scope(rule) if rule else None,
            "input_digest": model_access.digest(prepared) if prepared is not None else None,
            "kind": rule["kind"] if rule else "summary", "condition": rule["condition"] if rule else "",
            "cursors": copy.deepcopy(rule["cursors"]) if rule else {}, "results": [], "overview": {},
            "cancel_requested": False, "progress": 0, "error": "", "attempts": 0, "retry_at": 0})
        if prepared is not None:
            self.store.put("prepared", {"conversations": prepared}, id=task["id"], account=task["account"])
        diagnostic_event('summary.task.created', task_id=task['id'], start=start, end=end, mode=scope['mode'],
                         count=len(options['conversations']))
        return task

    def verify_task(self, task):
        for role, snapshot in task["models"].items():
            if snapshot:
                route = model_access.check(self.store, snapshot, task["account"])
                if (route["role"] != role or route["feature"] != summary_feature(task) or
                        route["source"] != task["source"] or route.get("rule_id", "") != task["rule_id"] or
                        route.get("rule_revision") != task["rule_revision"]):
                    raise ProviderFailure("原任务的执行来源或授权已变化。", reason="scope_changed")

    def checkpoint(self, task):
        self.check(task["id"])
        self.verify_task(task)

    def task_profile(self, task, vision=False):
        snapshot = task["models"]["vision" if vision else "text"]
        if not snapshot:
            return {}
        self.checkpoint(task)
        live = self.store.get("profile", snapshot["id"])
        return {**snapshot, "api_key": live.get("api_key", "")}

    @observed('summary.read_conversations', id_field='task_id')
    async def read_conversations(self, options, rule=None, checkpoint=None):
        with account_work(get_output_dir() / "databases" / options["account"]):
            end = options["range"].get("end") or int(time.time()) - 1
            conversations = []
            for username in options["conversations"]:
                if checkpoint:
                    checkpoint()
                cursor = (rule or {}).get("cursors", {}).get(username)
                start = options["range"].get("start")
                incremental = bool(rule and (rule["kind"] == "alert" or rule["trigger"] == "count" or options["range"]["mode"] == "since"))
                if incremental and cursor:
                    start = cursor["time"]
                count = options["range"]["count"] if options["range"]["mode"] == "count" and not incremental else None
                try:
                    read_started = time.monotonic()
                    diagnostic_event('summary.conversation.read.started', username=username, start=start, end=end, incremental=incremental, count=count)
                    conv = await account_to_thread(get_output_dir() / "databases" / options["account"], self.reader, options["account"], username, start, end, count,
                        checkpoint=checkpoint)
                    if incremental and cursor:
                        conv["messages"] = filter_after(conv["messages"], cursor)
                    conv["context"] = []
                    if rule and rule["kind"] == "alert" and conv["messages"]:
                        # 只补充近期对话，低频会话不能为了凑足条数回溯多年前的无关资料。
                        context_end = conv["messages"][0]["time"]
                        context_start = max(0, context_end - 24 * 3600, options["range"].get("start") or 0)
                        context = await account_to_thread(get_output_dir() / "databases" / options["account"], self.reader, options["account"], username, context_start,
                            context_end, 20, checkpoint=checkpoint)
                        new_sources = {m["source"] for m in conv["messages"]}
                        conv["context"] = [m for m in context["messages"] if m["source"] not in new_sources]
                    conversations.append(conv)
                    diagnostic_event('summary.conversation.read.finished', username=username, returned=len(conv['messages']), duration_ms=(time.monotonic()-read_started)*1000)
                except (TaskCancelled, SnapshotRegistryError, ProviderFailure):
                    raise
                except Exception as exc:
                    diagnostic_event('summary.conversation.read.failed', level=logging.ERROR, error=exc, username=username)
                    conversations.append({"username": username, "name": username, "messages": [], "error": "消息读取失败：" + (str(exc) if isinstance(exc, ValueError) else "请检查消息数据源")})
            return conversations

    async def verify_prepared(self, job, original):
        if not original or job['input_digest'] != model_access.digest(original['conversations']):
            raise ValueError('原始消息快照丢失或与任务不一致。')
        conversations = original['conversations']
        if [c['username'] for c in conversations] != job['conversations']:
            raise ValueError('会话范围与原任务不符。')
        for conv in conversations:
            entries = conv['messages'] + conv['context']
            if not entries:
                continue
            times = [m['time'] for m in entries]
            fresh = await account_to_thread(get_output_dir() / 'databases' / job['account'], self.reader,
                job['account'], conv['username'], min(times), max(times), None)
            found = {m['identity']: m for m in fresh['messages']}
            if (fresh.get('source') != conv.get('source') or fresh.get('warning') or
                    any(found.get(m['identity']) != m or m['media'].get('isRevoked') for m in entries)):
                raise ValueError('消息已撤回、删除或原文发生变化，未执行。')

    @observed('summary.graph_read', id_field='task_id')
    async def graph_read(self, state):
        task = self.check(state["task_id"])
        self.update_task(task["id"], stage="读取消息", progress=2)
        prepared = self.store.get("prepared", task["id"])
        if task["id"] in self.recovered_queue or task["source"] == "confirmed":
            try:
                await self.verify_prepared(task, prepared)
            except ValueError as exc:
                raise ProviderFailure(str(exc), reason="scope_changed") from None
            self.recovered_queue.discard(task["id"])
            conversations = prepared["conversations"]
        elif prepared:
            if task.get("input_digest") != model_access.digest(prepared["conversations"]):
                raise ProviderFailure("任务消息快照不一致，已停止执行。", reason="scope_changed")
            diagnostic_event('summary.read.cache', cached=True, count=len(prepared['conversations']))
            conversations = prepared["conversations"]
        else:
            if task.get("input_digest"):
                raise ProviderFailure("缺少任务消息快照，已停止执行。", reason="scope_changed")
            rule = self.store.get("rule", task["rule_id"]) if task["rule_id"] else None
            if rule:
                rule = {**rule, "cursors": task["cursors"]}
            conversations = await self.read_conversations(task, rule, lambda: self.check(task["id"]))
        self.check(task["id"])
        self.update_task(task["id"], conversation_names=[c["name"] for c in conversations], message_count=sum(len(c["messages"]) for c in conversations))
        return {"conversations": conversations, "index": 0, "results": []}

    async def _analyze_text(self, task, prompt, schema):
        profile = self.task_profile(task)
        # Use the selected text model's output budget for both segments and merges, not the vision role's.
        with model_policy(output_tokens=model_output_limit(profile)):
            return await self.models.invoke(profile, prompt, schema, account=task["account"],
                                            checkpoint=lambda: self.checkpoint(task))

    @observed('summary.summarize_parts', id_field='task_id')
    async def summarize_parts(self, task, messages, prefix, alert=False, progress=None):
        chunks = split_messages(messages)
        output = []
        for i, chunk in enumerate(chunks):
            self.check(task["id"])
            if progress:
                progress(i, len(chunks))
            digest = hashlib.sha256(json.dumps(chunk, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            key = f"{task['id']}:{model_access.digest(task['models'])}:{prefix}:{i}:{digest}"
            cached = self.store.get("partial", key)
            if cached:
                diagnostic_event('summary.segment.cache', task_id=task['id'], index=i, cached=True)
                output.append(cached["result"])
                continue
            context = chunks[i - 1][-5:] if alert and i else []
            diagnostic_event('summary.segment.started', index=i, count=len(chunk), segments=len(chunks))
            if alert:
                prompt = ("判断是否满足关注条件：" + task["condition"] + "。仅对新增消息给出命中。"
                          "每条命中的 sources 只列直接满足条件的消息编号，不附带无关消息。不满足返回空 matches。")
            else:
                prompt = "总结资料。" + _SUMMARY_FIELDS
            prompt += "\n前文上下文：" + json.dumps(context, ensure_ascii=False) + "\n资料：" + json.dumps(chunk, ensure_ascii=False)
            result = await self._analyze_text(task, prompt, Matches if alert else Summary)
            self.checkpoint(task)
            validate_sources(result, {m["source"] for m in chunk + context}, alert)
            self.store.put("partial", {"result": result}, id=key, account=task["account"])
            output.append(result)
            diagnostic_event('summary.segment.finished', index=i, validation_status='success')
        if alert:
            return {"matches": [m for x in output for m in x["matches"]]}
        if not output:
            return Summary(overview="该范围没有可总结的消息").model_dump()
        return await self.merge_summaries(task, output, {m["source"] for m in messages}, prefix)

    @observed('summary.merge_summaries', id_field='task_id')
    async def merge_summaries(self, task, output, allowed_sources, prefix):
        # 层次合并，避免大量分段摘要再次超出模型上下文。
        level = 0
        while len(output) > 1:
            self.update_task(task["id"], stage="合并分段摘要")
            merged = []
            for i in range(0, len(output), 4):
                self.check(task["id"])
                group = output[i:i + 4]
                digest = hashlib.sha256(json.dumps(group, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                key = f"{task['id']}:{model_access.digest(task['models'])}:{prefix}:merge:{level}:{i}:{digest}"
                cached = self.store.get("partial", key)
                diagnostic_event('summary.merge.started', index=i, merge_level=level, count=len(group), cached=bool(cached))
                if cached:
                    value = cached["result"]
                else:
                    prompt = "合并以下摘要，保留消息来源并去除重复，不增加未经证实的信息。" + _SUMMARY_FIELDS
                    value = await self._analyze_text(task, prompt + "\n" + json.dumps(group, ensure_ascii=False), Summary)
                    self.checkpoint(task)
                    validate_sources(value, allowed_sources)
                    self.store.put("partial", {"result": value}, id=key, account=task["account"])
                merged.append(value)
                diagnostic_event('summary.merge.finished', index=i, merge_level=level, cached=bool(cached), validation_status='success')
            output = merged
            level += 1
        return output[0]

    @observed('summary.graph_analyze', id_field='task_id')
    async def graph_analyze(self, state):
        task = self.check(state["task_id"])
        index = state["index"]
        conv = state["conversations"][index]
        result = {"username": conv["username"], "name": conv["name"], "count": len(conv["messages"]),
                  "first_time": min((m["time"] for m in conv["messages"]), default=None),
                  "last_time": max((m["time"] for m in conv["messages"]), default=None),
                  "warning": conv.get("warning", ""), "sources": [], "coverage": [], "error": conv.get("error", "")}
        if not result["error"]:
            try:
                base = 5 + 85 * index / len(state["conversations"])
                share = 85 / len(state["conversations"])
                messages = conv.get("context", []) + conv["messages"]
                media_total = sum(m["kind"] in {"image", "file"} for m in messages) if task["media"] else 0
                media_index = 0
                self.update_task(task["id"], stage=f"已读取 {len(conv['messages'])} 条消息，准备分析", progress=round(base))
                enriched = []
                for message_index, message in enumerate(messages):
                    self.check(task["id"])
                    if task["media"] and message["kind"] in {"image", "file"}:
                        media_index += 1
                        self.update_task(task["id"], stage=f"处理图片与附件 {media_index}/{media_total} · {conv['name']}",
                                         progress=round(base + share * .5 * message_index / max(1, len(messages))))
                    value = await self.media.enrich(task["account"], message, task, self.task_profile(task, True) if task["media"] and message["kind"] in {"image", "file"} else {},
                                                    lambda: self.checkpoint(task))
                    enriched.append(value)
                    result["sources"].append({k: message[k] for k in ("source", "anchor", "username", "time", "sender")})
                    if value.get("coverage"):
                        result["coverage"].append({"source": value["source"], "status": value["coverage"]})
                def report_summary(done, total):
                    self.update_task(task["id"], stage=f"{'判断关注条件' if task['kind'] == 'alert' else '生成摘要'} {done + 1}/{total} · {conv['name']}",
                                     progress=round(base + share * (.5 + .5 * done / max(1, total))))
                result["summary"] = await self.summarize_parts(task, enriched, conv["username"], task["kind"] == "alert", report_summary)
                if any(not x["status"].startswith("已分析") and x["status"] != "未启用媒体分析" for x in result["coverage"]):
                    result["error"] = "部分附件未分析，请补齐附件或调整模型后重试；检查点尚未推进"
                if task["kind"] == "alert":
                    new_ids = {m["source"] for m in conv["messages"]}
                    result["summary"]["matches"] = [{**m, "sources": [s for s in m["sources"] if s in new_ids]} for m in result["summary"]["matches"] if any(s in new_ids for s in m["sources"])]
                result["cursor"] = advance_cursor(conv["messages"], task["cursors"].get(conv["username"]))
            except TaskCancelled:
                raise
            except ProviderFailure as exc:
                diagnostic_event('summary.conversation.analyze.failed', level=logging.ERROR, error=exc, username=conv['username'])
                # A refusal, broken stream or revoked route is not an empty match and must not be replayed.
                raise
            except Exception as exc:
                diagnostic_event('summary.conversation.analyze.failed', level=logging.ERROR, error=exc, username=conv['username'])
                result["error"] = "资料解析失败，请检查附件格式后重试"
        results = state["results"] + [result]
        self.checkpoint(task)
        self.update_task(task["id"], results=results, progress=round(5 + 85 * (index + 1) / len(state["conversations"])))
        return {"results": results, "index": index + 1}

    @observed('summary.graph_overview', id_field='task_id')
    async def graph_overview(self, state):
        task = self.check(state["task_id"])
        if task["kind"] == "alert":
            return {"overview": {}}
        self.update_task(task["id"], stage="整理总结结果", progress=92)
        successful = [x for x in state["results"] if x.get("summary")]
        if len(successful) == 1:
            return {"overview": successful[0]["summary"]}
        if not successful:
            return {"overview": {"overview": "没有成功分析的会话"}}
        # 保留每个会话的概述，不能只从话题条目拼装，以免漏掉空话题列表的有效概述。
        summaries = [{**r["summary"], "overview": r["name"] + "：" + r["summary"]["overview"]} for r in successful]
        allowed = {s["source"] for r in successful for s in r["sources"]}
        return {"overview": await self.merge_summaries(task, summaries, allowed, "overview")}

    @observed('summary.pause_rule', id_field='task_id')
    def pause_rule(self, task, error):
        rule = self.store.get("rule", task["rule_id"])
        if rule and rule["revision"] == task["rule_revision"]:
            self.store.put("rule", rule | {"enabled": False, "error": error}, id=rule["id"])

    @observed('summary.execute', id_field='task_id', execution=True)
    async def execute(self, id):
        from .providers import audit_task_id
        from langgraph.graph import StateGraph, START, END
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
        with self.store.transaction():
            task = self.store.get("task", id)
            if not task or task["status"] != "queued":
                return
            self.check(id)
            try:
                self.verify_task(task)
            except ProviderFailure as exc:
                self.hold(task, str(exc))
                return
            self.update_task(id, status="running", error="", attempts=task.get("attempts", 0) + 1,
                             retry_at=0, started_at=task.get("started_at") or time.time(), finished_at=None)
        self.active_id = id
        graph = StateGraph(GraphState)
        graph.add_node("read", self.graph_read)
        graph.add_node("analyze", self.graph_analyze)
        graph.add_node("overview", self.graph_overview)
        graph.add_edge(START, "read")
        graph.add_conditional_edges("read", lambda s: "analyze" if s["conversations"] else "overview")
        graph.add_conditional_edges("analyze", lambda s: "analyze" if s["index"] < len(s["conversations"]) else "overview")
        graph.add_edge("overview", END)
        config = {"configurable": {"thread_id": id}, "recursion_limit": 1000, "callbacks": []}
        try:
            audit_token = audit_task_id.set(id)
            from langsmith import tracing_context
            async with AsyncSqliteSaver.from_conn_string(str(self.store.root / "checkpoints.sqlite3")) as saver:
                compiled = graph.compile(checkpointer=saver)
                if task.get("attempts"):
                    # Only validated, role-bound partial results are reusable, never a previous graph's pending node.
                    await saver.setup()
                    await saver.adelete_thread(id)
                with tracing_context(enabled=False), model_policy(strict_output=True):
                    state = await compiled.ainvoke({"task_id": id}, config)
            with self.store.transaction():
                self.checkpoint(task)
                self.finalize(task, state)
        except TaskCancelled:
            if not self.stopping:
                self.update_task(id, status="cancelled", stage="已取消")
        except Exception as exc:
            diagnostic_id = new_id()
            diagnostic_event('summary.execution.failed', level=logging.ERROR, error=exc, task_id=id, diagnostic_id=diagnostic_id)
            error = str(exc) if isinstance(exc, ProviderFailure) else "任务执行失败，可重试恢复已完成阶段"
            with self.store.transaction():
                self.update_task(id, status="failed", error=error, stage="执行失败", diagnostic_id=diagnostic_id,
                                 reason=exc.reason if isinstance(exc, ProviderFailure) else "task_failed")
                if isinstance(exc, ProviderFailure):
                    if task["rule_id"] and exc.reason not in {"scope_changed", "paused", "stale_configuration"}:
                        self.pause_rule(task, error)
                else:
                    self.schedule_retry(id)
        finally:
            audit_task_id.reset(audit_token)
            if self.active_id == id:
                self.active_id = None
            if task["account"] in self.deleted_accounts:
                await self.reset_graph(id)

    @observed('summary.cancel_task', id_field='task_id')
    async def cancel_task(self, id):
        self.update_task(id, cancel_requested=True, retry_at=0, status="cancelled", stage="已取消")
        if self.active_id == id and self.worker and not self.worker.done():
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)

    @observed('summary.schedule_retry', id_field='task_id')
    def schedule_retry(self, id):
        task = self.store.get("task", id)
        if not task or not task["rule_id"]:
            return
        rule = self.store.get("rule", task["rule_id"])
        if not rule or not rule["enabled"] or rule["revision"] != task["rule_revision"]:
            return
        if any(p.get("provider") == "chatgpt" for p in task["models"].values()):
            self.pause_rule(task, "套餐任务失败，已暂停。请核对用量与任务状态。")
            return
        if task.get("attempts", 0) >= 3:
            self.pause_rule(task, "任务连续失败 3 次，已暂停；请检查失败原因后重新启用")
            return
        retry_at = time.time() + 60 * (2 ** max(0, task.get("attempts", 1) - 1))
        diagnostic_event('summary.retry.scheduled', task_id=id, rule_id=rule['id'], wait_seconds=retry_at-time.time(), attempt=task.get('attempts', 0)+1)
        self.update_task(id, retry_at=retry_at, stage="执行失败，等待自动重试")
        self.store.put("rule", rule | {"next_due": max(rule["next_due"], retry_at + 5)}, id=rule["id"])

    @observed('summary.finalize', id_field='task_id')
    def finalize(self, task, state):
        results = state.get("results", [])
        failed = [x for x in results if x.get("error")]
        status = "partial" if failed and any(x.get("summary") for x in results) else "failed" if failed else "completed"
        # 结果与通知先持久化，检查点后推进；通知具有稳定唯一键，恢复重放不会重复创建。
        self.update_task(task["id"], results=results, overview=state.get("overview", {}))
        if task["kind"] == "alert":
            for result in results:
                matches = result.get("summary", {}).get("matches", [])
                new_matches = []
                sources = {x["source"]: x for x in result["sources"]}
                for match in matches:
                    for source in match["sources"]:
                        key = f"{task['rule_id']}:{source}"
                        existing = self.store.get("alert", key)
                        if existing:
                            if existing.get("task_id") == task["id"] and not existing.get("hidden"):
                                new_matches.append(existing)
                            continue
                        alert = self.store.put("alert", {"task_id": task["id"], "rule_id": task["rule_id"], "reason": match["reason"], "name": result["name"], **sources[source]}, id=key, account=task["account"])
                        new_matches.append(alert)
                if new_matches:
                    diagnostic_event('summary.alert.matches', task_id=task['id'], rule_id=task['rule_id'], matches=len(new_matches), count=len(matches))
                    first = new_matches[0]
                    self.notify(task, result["name"], "；".join(dict.fromkeys(m["reason"] for m in new_matches)), first, f"alert:{task['id']}:{result['username']}")
        elif any(x.get("summary") and x["count"] for x in results):
            self.notify(task, "AI 总结已完成", f"已处理 {len(results) - len(failed)} 个会话" + (f"，{len(failed)} 个失败" if failed else ""), {}, f"summary:{task['id']}")
        rule = self.store.get("rule", task["rule_id"]) if task["rule_id"] else None
        if rule and rule.get("revision") == task["rule_revision"]:
            cursors = dict(rule["cursors"])
            for result in results:
                if not result["error"] and result.get("cursor"):
                    name, point = result["username"], result["cursor"]
                    previous = cursors.get(name)
                    if not previous or point["time"] > previous["time"]:
                        cursors[name] = point
                    elif point["time"] == previous["time"]:
                        cursors[name] = {"time": point["time"], "ids": sorted(set(point["ids"] + previous["ids"]))}
            self.store.put("rule", rule | {"cursors": cursors, "last_task": task["id"], "error": "部分会话处理失败，请查看任务" if failed else ""}, id=rule["id"])
            diagnostic_event('summary.rule.checkpoint.committed', rule_id=rule['id'], count=len(results)-len(failed), failed_count=len(failed), committed=True)
        self.update_task(task["id"], status=status, stage="处理完成" if not failed else "部分资料处理失败", progress=100,
                         error="；".join(x["name"] + "：" + x["error"] for x in failed))
        if failed:
            self.schedule_retry(task["id"])

    @observed('summary.notify', id_field='task_id')
    def notify(self, task, title, body, source, key):
        if task["notify"]:
            hidden = task["hide_content"]
            self.store.event(task["account"], "notification", {"title": "有新的 AI 提醒" if hidden else title,
                "body": "打开应用查看" if hidden else body[:240], "target": {"account": task["account"], "task_id": task["id"], "username": source.get("username", ""), "anchor": source.get("anchor", "")}}, key)

    def rule_authorizations(self, rule, allowed):
        from .chatgpt import session_for
        feature = rule_feature(rule)
        account = rule["account"]
        text = selected_profile(self.models, feature, explicit=rule_choice(self.store, rule, "text"))
        roles = {"text": text}
        if rule["media"]:
            vision = model_access.vision_profile(self.models, text, feature, rule_choice(self.store, rule, "vision"))
            if vision:
                roles["vision"] = vision
        keys = []
        for role, profile in roles.items():
            info = model_access.disclosure(self.store, account, feature, profile)
            grant = self.store.get("model_consent", info["id"])
            if not grant:
                raise ProviderFailure("请先确认此规则向 " + info["recipient"] + " 发送内容。", reason="consent_required")
            if info["plan"]:
                if not allowed or rule["trigger"] not in {"daily", "interval"} or rule.get("routing_version") is None:
                    raise ProviderFailure("请单独授权每天或固定间隔的时间表使用套餐。", reason="schedule_required")
                generation = session_for(self.store, profile)["generation"]
                keys.append(model_access.plan_scope(profile, role, generation, grant["stamp"]))
        return keys

    @observed('summary.save_rule', id_field='rule_id')
    async def save_rule(self, options, id=None, *, preview=False):
        rule = RuleInput.model_validate(options).model_dump()
        approval = rule.pop("authorize_plan")
        proof, resume = rule.pop("proof"), rule.pop("resume")
        root = get_output_dir() / "databases" / rule["account"]
        with account_work(root):
            old = self.store.get("rule", id) if id else None
            if ((id and (not old or old["account"] != rule["account"])) or
                    rule["revision"] != (old["revision"] if old else 0)):
                raise ValueError("规则已变更，请重新打开")
            changed_scope = not old or old["conversations"] != rule["conversations"]
            rule["revision"] += 1
            rule["cursors"] = old["cursors"] if old else {}
            rule["error"] = ""
            if changed_scope and not preview:
                end = int(time.time())
                rule["cursors"] = {}
                for username in rule["conversations"]:
                    conv = await account_to_thread(root, self.reader, rule["account"], username, end, end, None)
                    rule["cursors"][username] = advance_cursor(conv["messages"], {"time": end, "ids": []})
            with self.store.transaction() as db:
                if id and self.store.get("rule", id) != old:
                    raise ValueError("读取期间规则或进度已变化，请刷新")
                self._check_version(rule["routing_version"])
                rule["plan_connections"] = self.rule_authorizations(rule, approval) if rule["enabled"] else []
                rule["next_due"] = next_due(rule)
                if old and rule["kind"] != old["kind"]:
                    raise ValueError("不能跨功能修改规则")
                if old and rule["enabled"]:
                    result = scoped(self.models, db, rule["account"], {(rule_feature(rule), id): (rule, None)},
                                    proof, resume, preview)
                    if preview:
                        return result
                elif preview:
                    return {"impacts": [], "proof": ""}
                if id:
                    for job in self.store.tasks_in_status(["queued", "failed", "partial"]):
                        if job.get("rule_id") == id and (job["status"] == "queued" or job.get("retry_at")):
                            self.hold(job, "规则已修改或暂停，需重新核对原范围。")
                return self.store.put("rule", rule, id=id)

    def hold(self, task, error):
        self.update_task(task["id"], status=WAITING, stage="等待确认", held_feature=summary_feature(task),
                         error=error, retry_at=0, held_at=time.time())

    def recover_tasks(self):
        with self.store.transaction():
            for task in self.store.tasks_in_status(["queued", "running", "failed", "partial"]):
                if task["status"] == "running":
                    self.update_task(task["id"], status="failed", stage="上次执行中断", retry_at=0,
                                     error="可能已发送请求，请核对用量，未自动重试。", reason="interrupted")
                    if task["rule_id"]:
                        self.pause_rule(task, "上次执行中断，需核对任务及用量。")
                elif task["status"] == "queued" or task.get("retry_at"):
                    # A restart is not a new timer authorization or permission to replay a call.
                    if (task["status"] != "queued" or task.get("attempts") or not task.get("input_digest") or
                            task.get("source") not in {"timer", "threshold"} or
                            any(p.get("provider") == "chatgpt" for p in task["models"].values())):
                        self.hold(task, "上次运行遗留，未自动执行。")
                        continue
                    try:
                        self.verify_task(task)
                    except ProviderFailure as exc:
                        self.hold(task, str(exc))
                    else:
                        self.recovered_queue.add(task["id"])
            for rule in self.store.list("rule"):
                if rule["enabled"] and rule["next_due"] <= time.time():
                    self.store.put("rule", rule | {"next_due": next_due(rule)})

    def retry(self, id, account, version):
        with self.store.transaction():
            self._check_version(version)
            task = self.store.get("task", id)
            if not task or task["account"] != account or task["status"] not in {"failed", "partial", "cancelled"}:
                raise ValueError("当前任务不能重试")
            rule = self.store.get("rule", task["rule_id"]) if task["rule_id"] else None
            if task["rule_id"] and (not rule or rule["revision"] != task["rule_revision"] or rule["account"] != account):
                raise ValueError("原规则已变化，不能直接重试")
            models = self.snapshot_models(task, rule, source="manual_retry")
            self.requeue(task, models, "manual_retry")
            return self.store.get("task", id)

    def requeue(self, task, models, source, **changes):
        self.update_task(task["id"], status="queued", cancel_requested=False, error="", reason="", retry_at=0,
                         stage="等待执行", models=models, source=source, results=[], overview={}, progress=0,
                         previous_models=task.get("previous_models", []) + [task["models"]], **changes)

    def _without_held(self, rule, prepared):
        # A reserved message is neither a fresh trigger nor context for a later period.
        reserved = set()
        for old in self.store.tasks_in_status([WAITING, "failed", "partial", "discarded"]):
            if old.get("rule_id") != rule["id"] or old["account"] != rule["account"]:
                continue
            data = self.store.get("prepared", old["id"])
            if not data:
                raise ValueError("旧任务缺少原始范围，暂停增量检查。")
            for conv in data["conversations"]:
                reserved.update(m["source"] for m in conv["messages"] + conv["context"])
        if reserved:
            for conv in prepared:
                for field in ("messages", "context"):
                    conv[field] = [m for m in conv[field] if m["source"] not in reserved]
        return prepared

    @observed('summary.run_rule', id_field='rule_id')
    async def run_rule(self, rule, force=False, version=None):
        with account_work(get_output_dir() / "databases" / rule["account"]):
            lock = self.rule_locks.setdefault(rule["id"], asyncio.Lock())
            async with lock:
                self._check_version(version)
                return await self._run_rule(rule, force)

    async def _run_rule(self, rule, force=False):
        with self.store.transaction():
            if self.store.get("rule", rule["id"]) != rule:
                raise ValueError("规则或进度已更新")
            if not force and (not rule["enabled"] or rule["next_due"] > time.time()):
                return None
            if any(t.get("rule_id") == rule["id"] and (t["status"] in {"queued", "running"} or t.get("retry_at"))
                   for t in self.store.tasks_in_status(["queued", "running", "failed", "partial"])):
                diagnostic_event('summary.rule.skipped', rule_id=rule['id'], reason_code='active_task')
                return None
            source = "manual_rule" if force else "threshold" if rule["trigger"] == "count" else "timer"
            options = task_options(rule)
            models = self.snapshot_models(options, rule, source=source)
            options["routing_version"] = routing(self.store).version
        end = int(time.time()) - 1
        options["range"]["end"] = min(options["range"].get("end") or end, end)
        if options["range"]["mode"] == "hours":
            options["range"]["start"] = max(0, end - int(options["range"]["hours"] * 3600))
        prepared = await self.read_conversations(options, rule)
        if any(x.get("error") for x in prepared):
            raise ValueError("；".join(x["error"] for x in prepared if x.get("error")))
        with self.store.transaction():
            if self.store.get("rule", rule["id"]) != rule:
                raise ValueError("读取期间规则或进度已更新")
            for profile in models.values():
                if profile:
                    model_access.check(self.store, profile, rule["account"])
            prepared = self._without_held(rule, prepared)
            if not force:
                self.store.put("rule", rule | {"last_due": rule["next_due"], "next_due": next_due(rule)})
            new_count = sum(len(filter_after(c["messages"], rule["cursors"][c["username"]])) for c in prepared)
            if not new_count or (not force and rule["trigger"] == "count" and new_count < rule["threshold"]):
                diagnostic_event('summary.rule.skipped', rule_id=rule['id'], reason_code='no_new_messages' if not new_count else 'below_threshold', count=new_count)
                return None
            return self._enqueue(options, models, source, rule, prepared)

    async def schedule_matter_reminders(self):
        from ..matter_service import MatterService
        matters = MatterService(self, lambda account: account)
        while not self.stopping:
            try:
                matters.dispatch_due()
                failures.recovered('matters.scheduler')
            except Exception as exc:
                failures.report('matters.scheduler', exc)
            await asyncio.sleep(2)

    async def dispatch(self):
        if self.worker is None or self.worker.done():
            if self.worker and not self.worker.cancelled():
                finished, self.worker = self.worker, None
                finished.result()
            for task in self.store.tasks_in_status(["failed", "partial"]):
                if not task.get("retry_at") or task["retry_at"] > time.time():
                    continue
                with self.store.transaction():
                    if task != self.store.get("task", task["id"]):
                        continue
                    try:
                        self.verify_task(task)
                    except ProviderFailure as exc:
                        self.hold(task, str(exc))
                        continue
                    self.update_task(task["id"], status="queued", retry_at=0)
            pending = self.store.tasks_in_status(["queued"])
            if pending:
                job = pending[-1]
                self.worker = create_account_task(get_output_dir() / "databases" / job["account"], self.execute, job["id"])
        for rule in self.store.list("rule"):
            if (not rule["enabled"] or rule["next_due"] > time.time() or
                    model_access.paused(self.store, rule["account"], rule_feature(rule), rule["id"])):
                continue
            try:
                await self.run_rule(rule)
                failures.recovered('summary.rule.'+rule['id'])
            except Exception as exc:
                failures.report('summary.rule.'+rule['id'], exc)
                with self.store.transaction():
                    if self.store.get("rule", rule["id"]) == rule:
                        message = str(exc) if isinstance(exc, (ValueError, ProviderFailure)) else "自动任务失败，已暂停，请核对"
                        self.store.put("rule", rule | {"enabled": False, "error": message})

    async def scheduler(self):
        while not self.stopping:
            try:
                await self.dispatch()
                failures.recovered('summary.scheduler')
            except Exception as exc:
                failures.report('summary.scheduler', exc)
            await asyncio.sleep(2)

    @observed('summary.start', id_field='task_id')
    def start(self):
        if self.loop_task is None:
            self.recover_tasks()
            self.stopping = False
            self.loop_task = asyncio.create_task(self.scheduler())
            self.reminder_task = asyncio.create_task(self.schedule_matter_reminders())

    @observed('summary.stop', id_field='task_id')
    async def stop(self):
        self.stopping = True
        if self.models.login:
            self.models.login.close()
        tasks = [task for task in (self.loop_task, self.reminder_task, self.worker) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.loop_task = self.reminder_task = self.worker = None

    @observed('summary.reset_graph', id_field='task_id')
    async def reset_graph(self, id):
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
        async with AsyncSqliteSaver.from_conn_string(str(self.store.root / "checkpoints.sqlite3")) as saver:
            await saver.setup()
            await saver.adelete_thread(id)

    @observed('summary.purge_account', id_field='task_id')
    def purge_account(self, account):
        import sqlite3
        was_deleted = account in self.deleted_accounts
        self.deleted_accounts.add(account)
        from . import agent_service, insights, auto_reply
        try:
            if auto_reply._auto_reply is not None:
                auto_reply._auto_reply.purge_account(account)
            if agent_service._agent is not None:
                agent_service._agent.cancel_account(account)
            if insights._insights is not None:
                insights._insights.cancel_account(account)
        except Exception:
            if not was_deleted:
                self.deleted_accounts.discard(account)
            raise
        from ..local_search import service as local_search_service
        if local_search_service._service is not None:
            local_search_service._service.purge(account)
        ids = [t["id"] for t in self.store.list("task", account)]
        agent_ids = [r['id'] for r in self.store.list('agent_run', account)]
        self.store.purge_account(account)
        # Saved attachment bytes are owned by the account, independently of
        # Agent run history. Remove only after its records were purged.
        import hashlib
        import shutil
        library_root = self.store.root.resolve() / 'library'
        library_account = library_root / hashlib.sha256(account.encode()).hexdigest()
        if not library_account.resolve().is_relative_to(self.store.root.resolve()):
            raise ValueError('资料库附件目录越出所属数据目录')
        if library_account.exists():
            shutil.rmtree(library_account)
        path = self.store.root / "checkpoints.sqlite3"
        if path.exists():
            with sqlite3.connect(path, timeout=30) as db:
                tables = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in ("checkpoints", "writes"):
                    if table in tables:
                        db.executemany(f"DELETE FROM {table} WHERE thread_id=?", [(id,) for id in ids])
        agent_path = self.store.root / 'agent_checkpoints.sqlite3'
        if agent_path.exists():
            with sqlite3.connect(agent_path, timeout=30) as db:
                tables = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in ('checkpoints', 'writes'):
                    if table in tables:
                        db.executemany(f'DELETE FROM {table} WHERE thread_id=?', [(id,) for id in agent_ids])
        deep_path = self.store.root / 'deepagents_checkpoints.sqlite3'
        if deep_path.exists():
            # 历史清理可能已删掉 agent_run，只留下以账号开头的孤儿检查点。
            prefix = f'{account}:'
            with sqlite3.connect(deep_path, timeout=30) as db:
                tables = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in ('checkpoints', 'writes'):
                    if table in tables:
                        db.execute(f'DELETE FROM {table} WHERE substr(thread_id,1,?)=?', (len(prefix), prefix))


_service = None


def get_ai_service():
    global _service
    if _service is None:
        _service = AIService()
    return _service
