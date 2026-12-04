"""Сборка презентации без Telegram: тема -> .pptx + .pdf в папку.

    python make_deck.py "презентация про кофейню для инвесторов, 8 слайдов" out/

Нужны LLM_API_KEY (и обычно LLM_BASE_URL, LLM_MODEL) в окружении.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import fetch_fonts
import layout

from llm import generate_deck
from render_pdf import build_pdf
from render_pptx import build_pptx
from texts import parse_slide_count, slugify


try:  # .env рядом с проектом — для локальных запусков
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


async def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    topic = sys.argv[1]
    out_dir = Path(sys.argv[2] if len(sys.argv) > 2 else "out")
    out_dir.mkdir(parents=True, exist_ok=True)
    fetch_fonts.ensure_fonts(quiet=False)
    layout.ensure_pdf_fonts()

    deck = await generate_deck(topic, parse_slide_count(topic))
    base = slugify(deck["title"])
    (out_dir / f"{base}.pptx").write_bytes(build_pptx(deck))
    (out_dir / f"{base}.pdf").write_bytes(build_pdf(deck))
    print(f"{deck['title']}: {len(deck['slides']) + 1} слайдов -> {out_dir}/{base}.pptx, .pdf")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
