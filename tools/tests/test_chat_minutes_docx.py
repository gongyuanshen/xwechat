"""Structure and text checks for the actual chat minutes Word renderer."""

from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Mm, Pt
import pytest

from wechat_decrypt_tool.chat_minutes_docx import build_minutes_docx


def _minutes():
    return {
        "title": "客户端联调会议纪要",
        "scope": "最近 80 条消息（2026-12-11）",
        "overview": "先核对导出文件，再确认测试结论。",
        "sections": [
            {
                "title": "待办事项",
                "points": [
                    {
                        "text": "周五前检查中文样式、A&B 和 <原文>。",
                        "sources": ["2026-12-11 09:08 林同学", "2026-12-11 09:11 陈同学"],
                    }
                ],
            }
        ],
    }


def test_editable_chinese_headings_bullets_and_source_labels():
    output = Document(BytesIO(build_minutes_docx(_minutes())))
    assert [(p.style.name, p.text) for p in output.paragraphs] == [
        ("Title", "客户端联调会议纪要"),
        ("Minutes Scope", "最近 80 条消息（2026-12-11）"),
        ("Heading 1", "概览"),
        ("Normal", "先核对导出文件，再确认测试结论。"),
        ("Heading 1", "待办事项"),
        ("List Bullet", "周五前检查中文样式、A&B 和 <原文>。"),
        ("Minutes Source", "来源：2026-12-11 09:08 林同学；2026-12-11 09:11 陈同学"),
    ]
    assert output.core_properties.author == "xwechat"
    page = output.sections[0]
    assert abs(page.page_width - Mm(210)) <= 635
    assert abs(page.page_height - Mm(297)) <= 635
    assert page.left_margin == Mm(25.4)
    assert output.styles["Normal"].font.size == Pt(12)
    for name in {paragraph.style.name for paragraph in output.paragraphs}:
        fonts = output.styles[name].element.rPr.rFonts
        assert fonts.get(qn("w:eastAsia")) == "Microsoft YaHei"
        assert not any(attribute.lower().endswith("theme") for attribute in fonts.attrib)
    assert output.styles["List Bullet"].element.xpath("./w:pPr/w:numPr/w:numId")
    assert output.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom")[0].get(qn("w:val")) == "nil"


def test_model_url_is_only_text_not_an_external_relationship():
    document = _minutes()
    document["overview"] = '<a href="https://example.test/">原始文本</a>'
    payload = build_minutes_docx(document)
    assert Document(BytesIO(payload)).paragraphs[3].text == document["overview"]
    with ZipFile(BytesIO(payload)) as package:
        for name in package.namelist():
            if name.endswith(".rels"):
                assert all(rel.get("TargetMode") != "External" for rel in ElementTree.fromstring(package.read(name)))
        xml = ElementTree.fromstring(package.read("word/document.xml"))
        assert not xml.findall(".//" + qn("w:hyperlink"))
        assert not xml.findall(".//" + qn("w:instrText"))


def test_long_sections_keep_headings_and_flow_across_pages():
    document = _minutes()
    points = [
        {"text": f"第 {i} 条：" + "未完成的事和确认后的结论。" * 24, "sources": ["09:08 甲"]}
        for i in range(100)
    ]
    document["sections"][0]["points"] = points
    output = Document(BytesIO(build_minutes_docx(document)))
    assert [p.text for p in output.paragraphs if p.style.name == "List Bullet"] == [p["text"] for p in points]
    assert output.styles["Heading 1"].paragraph_format.keep_with_next
    assert output.styles["List Bullet"].paragraph_format.keep_together is False
    assert not output.element.xpath('.//w:br[@w:type="page"] | .//w:pageBreakBefore')


def test_invalid_xml_character_fails_without_an_altered_successful_document():
    document = _minutes()
    document["overview"] = "头\x00尾"
    with pytest.raises(ValueError):
        build_minutes_docx(document)
