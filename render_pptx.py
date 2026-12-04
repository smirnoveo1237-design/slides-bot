"""Рендер .pptx (python-pptx): титульный слайд + заголовок и тезисы, заметки докладчика.

Если в колоде есть картинки (deck["hero_image"], slide["image"]), титульный слайд
получает широкую иллюстрацию, а текст содержательных слайдов уходит в левую колонку.
"""

from __future__ import annotations

import io
import logging
from typing import Any

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

import layout as L

log = logging.getLogger("slides-bot")


def _rgb(value: str) -> RGBColor:
    return RGBColor.from_string(value)


def _rect(slide, left: float, top: float, width: float, height: float, color: str) -> None:
    shape = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height)
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(color)
    shape.line.fill.background()
    shape.shadow.inherit = False


def _textbox(slide, left: float, top: float, width: float, height: float):
    tf = slide.shapes.add_textbox(
        Inches(left), Inches(top), Inches(width), Inches(height)
    ).text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    return tf


def _picture(slide, data: bytes, left: float, top: float, width: float, height: float) -> None:
    try:
        slide.shapes.add_picture(
            io.BytesIO(data), Inches(left), Inches(top), Inches(width), Inches(height)
        )
    except Exception as exc:  # noqa: BLE001 - битый файл картинки не должен ломать колоду
        log.warning("Картинка не вставилась в PPTX: %s", exc)


def _write(paragraph, text: str, size: float, bold: bool, color: str) -> None:
    run = paragraph.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = _rgb(color)
    run.font.name = L.PPTX_FONT


def _bullet(paragraph) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    pPr.set("marL", str(int(Inches(0.3))))
    pPr.set("indent", str(int(-Inches(0.3))))
    for tag in ("a:buNone", "a:buChar", "a:buAutoNum", "a:buFont"):
        for element in pPr.findall(qn(tag)):
            pPr.remove(element)
    pPr.append(pPr.makeelement(qn("a:buFont"), {"typeface": L.PPTX_FONT}))
    pPr.append(pPr.makeelement(qn("a:buChar"), {"char": "•"}))


def build_pptx(deck: dict[str, Any]) -> bytes:
    prs = Presentation()
    prs.slide_width = Inches(L.SLIDE_W_IN)
    prs.slide_height = Inches(L.SLIDE_H_IN)
    blank = prs.slide_layouts[6]
    hero = deck.get("hero_image")
    text_w = L.pt2in(L.body_text_width(deck))

    # --- титульный слайд
    slide = prs.slides.add_slide(blank)
    _rect(slide, 0, 0, L.SLIDE_W_IN, 0.42, L.ACCENT)
    tf = _textbox(slide, 1.0, 2.15, (5.4 if hero else 11.3), 2.3)
    tf.vertical_anchor = MSO_ANCHOR.BOTTOM
    _write(tf.paragraphs[0], "ПРЕЗЕНТАЦИЯ", 13, True, L.ACCENT)
    tf.paragraphs[0].space_after = Pt(10)
    _write(tf.add_paragraph(), deck["title"], 40, True, L.INK)
    _rect(slide, 1.0, 4.72, 1.6, 0.06, L.ACCENT)
    if deck.get("subtitle"):
        sub = _textbox(slide, 1.0, 4.98, (5.4 if hero else 11.3), 1.2)
        _write(sub.paragraphs[0], deck["subtitle"], 19, False, L.MUTED)
    if hero:
        _picture(
            slide,
            hero,
            L.pt2in(L.IMG_HERO_LEFT),
            L.pt2in(L.IMG_HERO_TOP),
            L.pt2in(L.IMG_HERO_W),
            L.pt2in(L.IMG_HERO_H),
        )
        if deck.get("hero_credit"):
            credit = _textbox(
                slide,
                L.pt2in(L.IMG_HERO_LEFT),
                L.pt2in(L.IMG_HERO_TOP + L.IMG_HERO_H + 6),
                L.pt2in(L.IMG_HERO_W),
                0.25,
            )
            _write(credit.paragraphs[0], deck["hero_credit"], 8, False, L.MUTED)
    slide.notes_slide.notes_text_frame.text = deck.get("subtitle") or deck["title"]

    # --- содержательные слайды
    size = L.fit_size(deck)
    total = len(deck["slides"]) + 1
    body_left = L.pt2in(L.BODY_LEFT)
    for index, item in enumerate(deck["slides"], start=1):
        slide = prs.slides.add_slide(blank)
        _rect(slide, 0, 0, 0.32, L.SLIDE_H_IN, L.ACCENT)
        _write(_textbox(slide, body_left, 0.62, text_w, 1.05).paragraphs[0], item["title"], 29, True, L.INK)
        _rect(slide, body_left, 1.78, text_w, 0.02, L.RULE)

        body = _textbox(slide, body_left, 2.15, text_w, 4.5)
        for i, bullet in enumerate(item["bullets"]):
            p = body.paragraphs[0] if i == 0 else body.add_paragraph()
            _write(p, bullet, size, False, L.INK)
            p.space_after = Pt(size * 0.55)
            p.line_spacing = 1.3
            _bullet(p)

        if item.get("image"):
            _picture(
                slide,
                item["image"],
                L.pt2in(L.IMG_CONTENT_LEFT),
                L.pt2in(L.IMG_CONTENT_TOP),
                L.pt2in(L.IMG_CONTENT_SIZE),
                L.pt2in(L.IMG_CONTENT_SIZE),
            )
            if item.get("image_credit"):
                credit = _textbox(
                    slide,
                    L.pt2in(L.IMG_CONTENT_LEFT),
                    L.pt2in(L.IMG_CONTENT_TOP + L.IMG_CONTENT_SIZE + 6),
                    L.pt2in(L.IMG_CONTENT_SIZE),
                    0.25,
                )
                _write(credit.paragraphs[0], item["image_credit"], 8, False, L.MUTED)

        _write(_textbox(slide, body_left, 6.85, 8.0, 0.4).paragraphs[0], deck["title"], 10, False, L.MUTED)
        page = _textbox(slide, 11.4, 6.85, 1.05, 0.4).paragraphs[0]
        page.alignment = PP_ALIGN.RIGHT
        _write(page, f"{index + 1} / {total}", 10, False, L.MUTED)

        slide.notes_slide.notes_text_frame.text = item["notes"] or item["title"]

    buffer = io.BytesIO()
    prs.save(buffer)
    return buffer.getvalue()
