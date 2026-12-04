"""Сборка презентации без Telegram: тема -> .pptx + .pdf в папку.

    python make_deck.py "презентация про кофейню для инвесторов, 8 слайдов" out/
    python make_deck.py "презентация про кофейню" out/ --images

Нужен хотя бы один LLM-ключ (GROQ_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY) в окружении.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import fetch_fonts
import layout
from images import attach_images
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
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    if not args:
        print(__doc__)
        return 2
    topic = args[0]
    out_dir = Path(args[1] if len(args) > 1 else "out")
    out_dir.mkdir(parents=True, exist_ok=True)
    fetch_fonts.ensure_fonts(quiet=False)
    layout.ensure_pdf_fonts()

    want_images = "--images" in flags
    deck = await generate_deck(topic, parse_slide_count(topic), want_images=want_images)
    if want_images:
        got = await attach_images(deck, topic)
        print(f"картинок: {got} из {len(deck['slides']) + 1}")

    base = slugify(deck["title"])
    (out_dir / f"{base}.pptx").write_bytes(build_pptx(deck))
    (out_dir / f"{base}.pdf").write_bytes(build_pdf(deck))
    print(
        f"{deck['title']}: {len(deck['slides']) + 1} слайдов "
        f"({deck.get('provider')}) -> {out_dir}/{base}.pptx, .pdf"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
