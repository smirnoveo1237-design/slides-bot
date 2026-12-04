"""Рендер доклада в .docx (python-docx): заголовок, разделы, абзацы, списки."""

from __future__ import annotations

import io
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor

FONT = "Calibri"
INK = RGBColor(0x1B, 0x24, 0x30)
MUTED = RGBColor(0x5B, 0x66, 0x73)
ACCENT = RGBColor(0x1F, 0x6F, 0xEB)


def build_docx(report: dict[str, Any]) -> bytes:
    doc = Document()
    section = doc.sections[0]
    section.left_margin = section.right_margin = Cm(2.5)
    section.top_margin = section.bottom_margin = Cm(2.0)

    normal = doc.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(12)
    normal.paragraph_format.space_after = Pt(8)
    normal.paragraph_format.line_spacing = 1.3

    title = doc.add_paragraph()
    title.paragraph_format.space_after = Pt(4)
    title_run = title.add_run(report["title"])
    title_run.bold = True
    title_run.font.name = FONT
    title_run.font.size = Pt(22)
    title_run.font.color.rgb = INK

    if report.get("subtitle"):
        sub = doc.add_paragraph()
        sub.paragraph_format.space_after = Pt(18)
        sub_run = sub.add_run(report["subtitle"])
        sub_run.italic = True
        sub_run.font.name = FONT
        sub_run.font.size = Pt(12)
        sub_run.font.color.rgb = MUTED

    for item in report["sections"]:
        heading = doc.add_paragraph()
        heading.paragraph_format.space_before = Pt(14)
        heading.paragraph_format.space_after = Pt(6)
        heading.paragraph_format.keep_with_next = True
        heading_run = heading.add_run(item["heading"])
        heading_run.bold = True
        heading_run.font.name = FONT
        heading_run.font.size = Pt(15)
        heading_run.font.color.rgb = ACCENT

        for text in item["paragraphs"]:
            paragraph = doc.add_paragraph(text)
            paragraph.paragraph_format.first_line_indent = Cm(1.0)
            paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        for bullet in item.get("bullets") or []:
            doc.add_paragraph(bullet, style="List Bullet")

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
