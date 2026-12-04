"""Скачивает шрифты DejaVu в fonts/, если их там нет.

Нужны для кириллицы в PDF (reportlab). Вызывается из build-шага Render и при
старте бота, поэтому локальная копия TTF в репозитории не обязательна.

    python fetch_fonts.py
"""

from __future__ import annotations

import io
import sys
import urllib.request
import zipfile
from pathlib import Path

FONTS_DIR = Path(__file__).resolve().parent / "fonts"
REQUIRED = ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")

SOURCES = (
    "https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/dejavu-fonts-ttf-2.37.zip",
    "https://sourceforge.net/projects/dejavu/files/dejavu/2.37/dejavu-fonts-ttf-2.37.zip/download",
)

SYSTEM_FALLBACKS = (
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/dejavu"),
    Path("/usr/local/share/fonts/truetype/dejavu"),
)


def _from_system() -> bool:
    for directory in SYSTEM_FALLBACKS:
        if all((directory / name).exists() for name in REQUIRED):
            FONTS_DIR.mkdir(parents=True, exist_ok=True)
            for name in REQUIRED:
                (FONTS_DIR / name).write_bytes((directory / name).read_bytes())
            return True
    return False


def _from_archive() -> bool:
    for url in SOURCES:
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                payload = response.read()
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                members = {Path(name).name: name for name in archive.namelist()}
                if not all(name in members for name in REQUIRED):
                    continue
                FONTS_DIR.mkdir(parents=True, exist_ok=True)
                for name in REQUIRED:
                    (FONTS_DIR / name).write_bytes(archive.read(members[name]))
            return True
        except Exception as exc:  # noqa: BLE001 - пробуем следующий источник
            print(f"fetch_fonts: {url} -> {exc}", file=sys.stderr)
    return False


def ensure_fonts(quiet: bool = False) -> bool:
    if all((FONTS_DIR / name).exists() for name in REQUIRED):
        return True
    ok = _from_system() or _from_archive()
    if not quiet:
        print("fonts: " + ("ok" if ok else "НЕ НАЙДЕНЫ — кириллица в PDF будет битой"), file=sys.stderr)
    return ok


if __name__ == "__main__":
    sys.exit(0 if ensure_fonts() else 1)
