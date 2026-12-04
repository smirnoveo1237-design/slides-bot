"""Общая типографика слайда 16:9 (960 x 540 pt) для PPTX и PDF.

Здесь же регистрация шрифтов DejaVu: reportlab без них не рисует кириллицу,
а также геометрия картинок для режима «с картинками».
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

BASE_DIR = Path(__file__).resolve().parent
FONTS_DIR = Path(os.environ.get("FONTS_DIR", BASE_DIR / "fonts"))

PDF_FONT = "DejaVu"
PDF_FONT_BOLD = "DejaVu-Bold"
PPTX_FONT = "Arial"

SLIDE_W_IN = 13.333
SLIDE_H_IN = 7.5
SLIDE_W_PT = SLIDE_W_IN * 72
SLIDE_H_PT = SLIDE_H_IN * 72

INK = "1B2430"
MUTED = "5B6673"
ACCENT = "1F6FEB"
RULE = "DDE3EA"

MAX_SLIDES = 15
MIN_SLIDES = 2
DEFAULT_SLIDES = 8

# Геометрия текстового блока, в pt.
BODY_LEFT = 62
BODY_WIDTH = 836
BODY_TOP = 156
BODY_HEIGHT = 322
BULLET_INDENT = 22

# Текстовая колонка, когда на слайде есть картинка.
IMAGE_TEXT_WIDTH = 470
# Картинка содержательного слайда: квадрат справа.
IMG_CONTENT_LEFT = 598
IMG_CONTENT_TOP = 156
IMG_CONTENT_SIZE = 300
# Картинка титульного слайда.
IMG_HERO_LEFT = 500
IMG_HERO_TOP = 150
IMG_HERO_W = 380
IMG_HERO_H = 214

HAVE_FONTS = False
MEASURE_FONT = "Helvetica"
PDF_REGULAR = "Helvetica"
PDF_BOLD = "Helvetica"


def pt2in(value: float) -> float:
    return value / 72.0


def ensure_pdf_fonts() -> bool:
    """Регистрирует DejaVu, если файлы уже скачаны. Можно звать повторно."""
    global HAVE_FONTS, MEASURE_FONT, PDF_REGULAR, PDF_BOLD
    registered = pdfmetrics.getRegisteredFontNames()
    if PDF_FONT not in registered:
        try:
            pdfmetrics.registerFont(TTFont(PDF_FONT, str(FONTS_DIR / "DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont(PDF_FONT_BOLD, str(FONTS_DIR / "DejaVuSans-Bold.ttf")))
            registered = pdfmetrics.getRegisteredFontNames()
        except Exception:  # noqa: BLE001 - шрифтов нет, остаёмся на Helvetica
            return False
    HAVE_FONTS = PDF_FONT in registered
    if HAVE_FONTS:
        MEASURE_FONT = PDF_FONT
        PDF_REGULAR = PDF_FONT
        PDF_BOLD = PDF_FONT_BOLD if PDF_FONT_BOLD in registered else PDF_FONT
    return HAVE_FONTS


ensure_pdf_fonts()


def wrap(text: str, size: float, width: float) -> list[str]:
    """Переносит строку по словам; пустых строк не возвращает."""
    lines = simpleSplit(text, MEASURE_FONT, size, width)
    return [line for line in lines if line.strip()] or [text]


def has_images(deck: dict[str, Any]) -> bool:
    """Есть ли в колоде хотя бы одна картинка (влияет на ширину текста)."""
    if deck.get("hero_image"):
        return True
    return any(slide.get("image") for slide in deck.get("slides", []))


def body_text_width(deck: dict[str, Any]) -> float:
    return IMAGE_TEXT_WIDTH if has_images(deck) else BODY_WIDTH


def fit_size(deck: dict[str, Any], text_width: float | None = None) -> float:
    """Наибольший кегль тезисов, при котором самый плотный слайд влезает в блок."""
    width = text_width if text_width is not None else body_text_width(deck)
    text_width = width - BULLET_INDENT
    for size in (22, 21, 20, 19, 18, 17, 16, 15, 14, 13, 12):
        leading = size * 1.35
        gap = size * 0.55
        heaviest = 0.0
        for slide in deck["slides"]:
            height = 0.0
            for bullet in slide["bullets"]:
                height += len(wrap(bullet, size, text_width)) * leading + gap
            heaviest = max(heaviest, height)
        if heaviest <= BODY_HEIGHT:
            return float(size)
    return 12.0
