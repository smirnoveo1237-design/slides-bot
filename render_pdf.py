"""Рендер .pdf (reportlab): слайды 16:9 и доклад A4, кириллица на DejaVu.

В режиме «с картинками» справа появляется иллюстрация, текст сужается.
Доклад — сплошной текст на A4 через platypus.
"""

from __future__ import annotations

import io
import logging
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate

import layout as L

log = logging.getLogger("slides-bot")

INK_RGB = (0.106, 0.141, 0.188)
MUTED_RGB = (0.357, 0.4, 0.451)
ACCENT_RGB = (0.12, 0.44, 0.92)


def _report_styles() -> dict[str, ParagraphStyle]:
    return {
        "title": ParagraphStyle(
            "ReportTitle",
            fontName=L.PDF_BOLD,
            fontSize=22,
            leading=27,
            textColor=HexColor("#1B2430"),
            spaceAfter=6,
        ),
        "subtitle": ParagraphStyle(
            "ReportSubtitle",
            fontName=L.PDF_REGULAR,
            fontSize=11,
            leading=15,
            textColor=HexColor("#5B6673"),
            spaceAfter=16,
        ),
        "heading": ParagraphStyle(
            "ReportHeading",
            fontName=L.PDF_BOLD,
            fontSize=14,
            leading=18,
            textColor=HexColor("#1F6FEB"),
            spaceBefore=14,
            spaceAfter=6,
            keepWithNext=1,
        ),
        "body": ParagraphStyle(
            "ReportBody",
            fontName=L.PDF_REGULAR,
            fontSize=11,
            leading=16,
            textColor=HexColor("#1B2430"),
            spaceAfter=8,
            firstLineIndent=22,
            alignment=TA_JUSTIFY,
        ),
        "bullet": ParagraphStyle(
            "ReportBullet",
            fontName=L.PDF_REGULAR,
            fontSize=11,
            leading=16,
            textColor=HexColor("#1B2430"),
            spaceAfter=4,
            leftIndent=18,
            bulletIndent=6,
        ),
    }


def _report_footer(c: canvas.Canvas, doc_: Any) -> None:
    c.saveState()
    c.setFont(L.PDF_REGULAR, 8)
    c.setFillColorRGB(*MUTED_RGB)
    c.drawCentredString(A4[0] / 2, 12 * mm, str(doc_.page))
    c.restoreState()


def build_report_pdf(report: dict[str, Any]) -> bytes:
    """Доклад -> A4 PDF: заголовок, разделы, абзацы с красной строкой, списки."""
    L.ensure_pdf_fonts()
    styles = _report_styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=25 * mm,
        rightMargin=25 * mm,
        topMargin=22 * mm,
        bottomMargin=22 * mm,
        title=report["title"],
        author="slides-bot",
    )
    story: list[Any] = [Paragraph(escape(report["title"]), styles["title"])]
    if report.get("subtitle"):
        story.append(Paragraph(escape(report["subtitle"]), styles["subtitle"]))
    for item in report["sections"]:
        story.append(Paragraph(escape(item["heading"]), styles["heading"]))
        for text in item["paragraphs"]:
            story.append(Paragraph(escape(text), styles["body"]))
        for bullet in item.get("bullets") or []:
            story.append(Paragraph(escape(bullet), styles["bullet"], bulletText="•"))
    doc.build(story, onFirstPage=_report_footer, onLaterPages=_report_footer)
    return buffer.getvalue()


def _image(c: canvas.Canvas, data: bytes, left: float, top: float, width: float, height: float) -> None:
    """Рисует картинку в координатах «от верхнего края слайда»."""
    try:
        reader = ImageReader(io.BytesIO(data))
        c.drawImage(reader, left, L.SLIDE_H_PT - top - height, width, height, mask="auto")
    except Exception as exc:  # noqa: BLE001 - битая картинка не должна ломать колоду
        log.warning("Картинка не нарисовалась в PDF: %s", exc)


def build_pdf(deck: dict[str, Any]) -> bytes:
    L.ensure_pdf_fonts()
    size = L.fit_size(deck)
    total = len(deck["slides"]) + 1
    hero = deck.get("hero_image")
    text_width = L.body_text_width(deck) - L.BULLET_INDENT
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(L.SLIDE_W_PT, L.SLIDE_H_PT))
    c.setTitle(deck["title"])

    # --- титульный слайд
    c.setFillColor(HexColor("#" + L.ACCENT))
    c.rect(0, L.SLIDE_H_PT - 30, L.SLIDE_W_PT, 30, stroke=0, fill=1)

    c.setFont(L.PDF_BOLD, 13)
    c.setFillColorRGB(*ACCENT_RGB)
    c.drawString(72, 350, "ПРЕЗЕНТАЦИЯ")

    title_width = 420 if hero else 816
    c.setFillColorRGB(*INK_RGB)
    y = 318
    for line in L.wrap(deck["title"], 38, title_width)[:3]:
        c.setFont(L.PDF_BOLD, 38)
        c.drawString(72, y, line)
        y -= 46

    c.setFillColorRGB(*ACCENT_RGB)
    c.rect(72, y - 8, 115, 4, stroke=0, fill=1)

    if deck.get("subtitle"):
        c.setFillColorRGB(*MUTED_RGB)
        sy = y - 44
        for line in L.wrap(deck["subtitle"], 17, title_width)[:3]:
            c.setFont(L.PDF_REGULAR, 17)
            c.drawString(72, sy, line)
            sy -= 24
    if hero:
        _image(c, hero, L.IMG_HERO_LEFT, L.IMG_HERO_TOP, L.IMG_HERO_W, L.IMG_HERO_H)
        if deck.get("hero_credit"):
            c.setFont(L.PDF_REGULAR, 7.5)
            c.setFillColorRGB(*MUTED_RGB)
            c.drawString(
                L.IMG_HERO_LEFT,
                L.SLIDE_H_PT - L.IMG_HERO_TOP - L.IMG_HERO_H - 12,
                deck["hero_credit"][:78],
            )
    c.showPage()

    # --- содержательные слайды
    leading = size * 1.35
    gap = size * 0.55
    for index, item in enumerate(deck["slides"], start=1):
        c.setFillColorRGB(*ACCENT_RGB)
        c.rect(0, 0, 23, L.SLIDE_H_PT, stroke=0, fill=1)

        c.setFillColorRGB(*INK_RGB)
        hy = L.SLIDE_H_PT - 78
        for line in L.wrap(item["title"], 28, 816)[:2]:
            c.setFont(L.PDF_BOLD, 28)
            c.drawString(62, hy, line)
            hy -= 34

        c.setStrokeColorRGB(0.867, 0.89, 0.918)
        c.setLineWidth(1)
        c.line(62, L.SLIDE_H_PT - 128, 898, L.SLIDE_H_PT - 128)

        y = L.SLIDE_H_PT - L.BODY_TOP
        for bullet in item["bullets"]:
            c.setFillColorRGB(*ACCENT_RGB)
            c.setFont(L.PDF_REGULAR, size)
            c.drawString(62, y - size * 0.78, "•")
            c.setFillColorRGB(*INK_RGB)
            for line in L.wrap(bullet, size, text_width):
                c.setFont(L.PDF_REGULAR, size)
                c.drawString(62 + L.BULLET_INDENT, y - size * 0.78, line)
                y -= leading
            y -= gap

        if item.get("image"):
            _image(
                c,
                item["image"],
                L.IMG_CONTENT_LEFT,
                L.IMG_CONTENT_TOP,
                L.IMG_CONTENT_SIZE,
                L.IMG_CONTENT_SIZE,
            )
            if item.get("image_credit"):
                c.setFont(L.PDF_REGULAR, 7.5)
                c.setFillColorRGB(*MUTED_RGB)
                c.drawString(
                    L.IMG_CONTENT_LEFT,
                    L.SLIDE_H_PT - L.IMG_CONTENT_TOP - L.IMG_CONTENT_SIZE - 12,
                    item["image_credit"][:78],
                )

        c.setFont(L.PDF_REGULAR, 9)
        c.setFillColorRGB(*MUTED_RGB)
        c.drawString(62, 26, deck["title"][:95])
        c.drawRightString(898, 26, f"{index + 1} / {total}")
        c.showPage()

    c.save()
    return buffer.getvalue()
