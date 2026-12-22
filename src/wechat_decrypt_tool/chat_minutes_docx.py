"""Render validated chat minutes and library/agent reports as editable, offline DOCX."""

from io import BytesIO
import re

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MAX_REPORT_TOTAL_CHARS = 524288
_REPORT_KEYS = frozenset(
    {"title", "subtitle", "edit_notice", "warnings", "metadata", "sections", "citations", "references"}
)
_CITATION_KEYS = frozenset(
    {"number", "conversation", "sender", "time", "text", "anchor", "source_id", "account"}
)


def _apply_style_formatting(
    style,
    *,
    size: float,
    before: float,
    after: float,
    bold: bool = False,
    color: str = "000000",
    keep_with_next: bool = False,
    keep_together: bool = False,
    left_indent_mm: float | None = None,
) -> None:
    style.font.name = "Times New Roman"
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.italic = False
    style.font.color.rgb = RGBColor.from_string(color)
    fonts = style.element.get_or_add_rPr().rFonts
    for attribute in tuple(fonts.attrib):
        if attribute.lower().endswith("theme"):
            del fonts.attrib[attribute]
    fonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    paragraph = style.paragraph_format
    paragraph.line_spacing = 1.12
    paragraph.space_before, paragraph.space_after = Pt(before), Pt(after)
    paragraph.keep_with_next = keep_with_next
    paragraph.keep_together = keep_together
    paragraph.widow_control = True
    if left_indent_mm is not None:
        paragraph.left_indent = Mm(left_indent_mm)


def _create_base_document(title: str) -> Document:
    word = Document()
    page = word.sections[0]
    page.page_width, page.page_height = Mm(210), Mm(297)
    page.top_margin = page.bottom_margin = page.left_margin = page.right_margin = Mm(25.4)
    word.core_properties.title = title
    word.core_properties.author = "xwechat"
    word.core_properties.comments = ""

    styles = word.styles
    for name in ("Minutes Scope", "Minutes Source"):
        styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH).base_style = styles["Normal"]
    for name, size, before, after in (
        ("Normal", 12, 0, 6),
        ("Title", 18, 0, 6),
        ("Heading 1", 15, 10, 4),
        ("List Bullet", 12, 0, 4),
        ("Minutes Scope", 10, 0, 6),
        ("Minutes Source", 10, 0, 6),
    ):
        _apply_style_formatting(
            styles[name],
            size=size,
            before=before,
            after=after,
            bold=name in {"Title", "Heading 1"},
            color="444444" if name.startswith("Minutes ") else "000000",
            keep_with_next=name in {"Title", "Heading 1", "Minutes Scope"},
            keep_together=name in {"Title", "Heading 1"},
            left_indent_mm=6.35 if name == "Minutes Source" else None,
        )
    for border in styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    return word


def validate_report_document(document: dict) -> dict:
    """Validate structured report/library export payload shared by DOCX and desktop PDF."""
    if not isinstance(document, dict) or set(document.keys()) != _REPORT_KEYS:
        raise ValueError("报告导出数据结构无效。")

    total_chars = 0

    def check_text(value: object, max_len: int, *, required: bool = False) -> str:
        nonlocal total_chars
        if not isinstance(value, str):
            raise ValueError("报告导出文本字段必须为字符串。")
        if required and not value.strip():
            raise ValueError("报告导出必填文本不能为空。")
        if len(value) > max_len or _CONTROL_CHAR_RE.search(value):
            raise ValueError("报告导出文本包含非法控制字符或超过长度限制。")
        total_chars += len(value)
        if total_chars > _MAX_REPORT_TOTAL_CHARS:
            raise ValueError("报告导出内容超过长度限制。")
        return value

    title = check_text(document["title"], 300, required=True)
    subtitle = check_text(document["subtitle"], 500)
    edit_notice = check_text(document["edit_notice"], 500)

    raw_warnings = document["warnings"]
    if not isinstance(raw_warnings, list) or len(raw_warnings) > 64:
        raise ValueError("报告提醒数量无效。")
    warnings = [check_text(item, 2000, required=True) for item in raw_warnings]

    raw_metadata = document["metadata"]
    if not isinstance(raw_metadata, list) or len(raw_metadata) > 64:
        raise ValueError("报告元数据数量无效。")
    metadata = []
    for entry in raw_metadata:
        if not isinstance(entry, dict) or set(entry.keys()) != {"label", "value"}:
            raise ValueError("报告元数据项结构无效。")
        metadata.append({
            "label": check_text(entry["label"], 120, required=True),
            "value": check_text(entry["value"], 4000),
        })

    raw_sections = document["sections"]
    if not isinstance(raw_sections, list) or len(raw_sections) > 32:
        raise ValueError("报告章节数量无效。")
    sections = []
    for section in raw_sections:
        if not isinstance(section, dict) or set(section.keys()) != {"title", "body"}:
            raise ValueError("报告章节结构无效。")
        sections.append({
            "title": check_text(section["title"], 200, required=True),
            "body": check_text(section["body"], _MAX_REPORT_TOTAL_CHARS),
        })

    raw_citations = document["citations"]
    if not isinstance(raw_citations, list) or len(raw_citations) > 500:
        raise ValueError("报告引用数量无效。")
    citations = []
    for citation in raw_citations:
        if not isinstance(citation, dict) or set(citation.keys()) != _CITATION_KEYS:
            raise ValueError("报告引用项结构无效。")
        number = citation["number"]
        if type(number) is not int or number < 1:
            raise ValueError("报告引用编号无效。")
        citations.append({
            "number": number,
            "conversation": check_text(citation["conversation"], 500),
            "sender": check_text(citation["sender"], 500),
            "time": check_text(citation["time"], 200),
            "text": check_text(citation["text"], 20000),
            "anchor": check_text(citation["anchor"], 500),
            "source_id": check_text(citation["source_id"], 200),
            "account": check_text(citation["account"], 255),
        })

    raw_references = document["references"]
    if not isinstance(raw_references, list) or len(raw_references) > 500:
        raise ValueError("报告参考项数量无效。")
    references = []
    for ref in raw_references:
        if not isinstance(ref, dict) or set(ref.keys()) != {"label", "kind", "detail"}:
            raise ValueError("报告参考项结构无效。")
        references.append({
            "label": check_text(ref["label"], 500, required=True),
            "kind": check_text(ref["kind"], 100),
            "detail": check_text(ref["detail"], 4000),
        })

    return {
        "title": title,
        "subtitle": subtitle,
        "edit_notice": edit_notice,
        "warnings": warnings,
        "metadata": metadata,
        "sections": sections,
        "citations": citations,
        "references": references,
    }


def build_minutes_docx(document: dict) -> bytes:
    word = _create_base_document(document["title"])
    word.add_paragraph(document["title"], style="Title")
    word.add_paragraph(document["scope"], style="Minutes Scope")
    word.add_heading("概览", level=1)
    word.add_paragraph(document["overview"])
    for section in document["sections"]:
        word.add_heading(section["title"], level=1)
        for point in section["points"]:
            bullet = word.add_paragraph(point["text"], style="List Bullet")
            if point["sources"]:
                bullet.paragraph_format.keep_with_next = True
                word.add_paragraph("来源：" + "；".join(point["sources"]), style="Minutes Source")

    stream = BytesIO()
    word.save(stream)
    return stream.getvalue()


def build_report_docx(document: dict) -> bytes:
    """Render a validated Agent answer or Local Library report/item as offline DOCX."""
    doc = validate_report_document(document)
    word = _create_base_document(doc["title"])
    styles = word.styles
    for name, size, before, after, bold, color, keep_next, indent in (
        ("Report Notice", 10.5, 2, 6, False, "243B53", False, None),
        ("Report Warning", 10.5, 0, 4, False, "92400E", False, 4.0),
        ("Report Meta", 10.5, 0, 3, False, "334E68", False, None),
        ("Report Citation Head", 10.5, 6, 2, True, "102A43", True, None),
    ):
        styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH).base_style = styles["Normal"]
        _apply_style_formatting(
            styles[name],
            size=size,
            before=before,
            after=after,
            bold=bold,
            color=color,
            keep_with_next=keep_next,
            left_indent_mm=indent,
        )

    word.add_paragraph(doc["title"], style="Title")
    if doc["subtitle"]:
        word.add_paragraph(doc["subtitle"], style="Minutes Scope")
    if doc["edit_notice"]:
        word.add_paragraph(doc["edit_notice"], style="Report Notice")

    if doc["warnings"]:
        word.add_heading("覆盖与核对提醒", level=1)
        for warning in doc["warnings"]:
            word.add_paragraph("提醒：" + warning, style="Report Warning")

    if doc["metadata"]:
        word.add_heading("范围与信息", level=1)
        for entry in doc["metadata"]:
            p = word.add_paragraph(style="Report Meta")
            label_run = p.add_run(f"{entry['label']}：")
            label_run.bold = True
            p.add_run(entry["value"] or "—")

    for section in doc["sections"]:
        word.add_heading(section["title"], level=1)
        body = section["body"]
        lines = [line for line in body.splitlines() if line.strip()]
        if not lines:
            word.add_paragraph("（无）", style="Normal")
        else:
            for line in lines:
                word.add_paragraph(line, style="Normal")

    if doc["citations"]:
        word.add_heading(f"原消息引用证据（共 {len(doc['citations'])} 条）", level=1)
        for citation in doc["citations"]:
            head_parts = [f"[{citation['number']}]"]
            for field in ("conversation", "sender", "time"):
                if citation[field]:
                    head_parts.append(citation[field])
            word.add_paragraph(" · ".join(head_parts), style="Report Citation Head")

            meta_parts = []
            if citation["account"]:
                meta_parts.append(f"账号：{citation['account']}")
            if citation["anchor"]:
                meta_parts.append(f"定位：{citation['anchor']}")
            if citation["source_id"]:
                meta_parts.append(f"来源编号：{citation['source_id']}")

            if citation["text"]:
                text_lines = [line for line in citation["text"].splitlines() if line.strip()] or [citation["text"]]
                for idx, line in enumerate(text_lines):
                    p = word.add_paragraph(line, style="Normal")
                    p.paragraph_format.left_indent = Mm(6.35)
                    if meta_parts and idx == len(text_lines) - 1:
                        p.paragraph_format.keep_with_next = True

            if meta_parts:
                word.add_paragraph(" ｜ ".join(meta_parts), style="Minutes Source")

    if doc["references"]:
        word.add_heading("相关引用与参考", level=1)
        for ref in doc["references"]:
            head = f"{ref['label']}（{ref['kind']}）" if ref["kind"] else ref["label"]
            bullet = word.add_paragraph(head, style="List Bullet")
            if ref["detail"]:
                bullet.paragraph_format.keep_with_next = True
                word.add_paragraph(ref["detail"], style="Minutes Source")

    stream = BytesIO()
    word.save(stream)
    return stream.getvalue()
