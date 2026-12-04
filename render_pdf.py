"""Рендер .pdf (reportlab) — та же вёрстка, что и в .pptx, кириллица на DejaVu."""

from __future__ import annotations

import io
from typing import Any

from reportlab.lib.colors import HexColor
from reportlab.pdfgen import canvas

import layout as L

INK_RGB = (0.106, 0.141, 0.188)
MUTED_RGB = (0.357, 0.4, 0.451)
ACCENT_RGB = (0.12, 0.44, 0.92)


def build_pdf(deck: dict[str, Any]) -> bytes:
    L.ensure_pdf_fonts()
    size = L.fit_size(deck)
    total = len(deck["slides"]) + 1
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(L.SLIDE_W_PT, L.SLIDE_H_PT))
    c.setTitle(deck["title"])

    # --- титульный слайд
    c.setFillColor(HexColor("#" + L.ACCENT))
    c.rect(0, L.SLIDE_H_PT - 30, L.SLIDE_W_PT, 30, stroke=0, fill=1)

    c.setFont(L.PDF_BOLD, 13)
    c.setFillColorRGB(*ACCENT_RGB)
    c.drawString(72, 350, "ПРЕЗЕНТАЦИЯ")

    c.setFillColorRGB(*INK_RGB)
    y = 318
    for line in L.wrap(deck["title"], 38, 816)[:3]:
        c.setFont(L.PDF_BOLD, 38)
        c.drawString(72, y, line)
        y -= 46

    c.setFillColorRGB(*ACCENT_RGB)
    c.rect(72, y - 8, 115, 4, stroke=0, fill=1)

    if deck.get("subtitle"):
        c.setFillColorRGB(*MUTED_RGB)
        sy = y - 44
        for line in L.wrap(deck["subtitle"], 17, 816)[:3]:
            c.setFont(L.PDF_REGULAR, 17)
            c.drawString(72, sy, line)
            sy -= 24
    c.showPage()

    # --- содержательные слайды
    text_width = L.BODY_WIDTH - L.BULLET_INDENT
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

        c.setFont(L.PDF_REGULAR, 9)
        c.setFillColorRGB(*MUTED_RGB)
        c.drawString(62, 26, deck["title"][:95])
        c.drawRightString(898, 26, f"{index + 1} / {total}")
        c.showPage()

    c.save()
    return buffer.getvalue()
