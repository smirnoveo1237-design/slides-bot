"""Картинки для режима «с картинками»: фото с Wikimedia Commons (бесплатно, без ключа).

Для каждого содержательного слайда — квадратное фото, для титульного — широкое.
Ищем по английскому описанию слайда от LLM, кадрируем под место в вёрстке и
подписываем автора/лицензию. Если ничего не нашлось, слайд остаётся текстовым.
"""

from __future__ import annotations

import asyncio
import html
import io
import logging
import re
from typing import Any

import httpx
from PIL import Image

log = logging.getLogger("slides-bot")

API = "https://commons.wikimedia.org/w/api.php"
# Wikimedia отклоняет запросы без контактного адреса в User-Agent.
UA = "slides-bot/1.0 (+https://github.com/smirnoveo1237-design/slides-bot)"
SEARCH_LIMIT = 8
TRIES = 3
SCALE = 2  # картинка рисуется в 2x от размера на слайде
CONTENT_BOX = (300, 300)  # pt
HERO_BOX = (380, 214)  # pt


def _plain(text: Any) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(str(text or "")))).strip()


# Служебная графика из Commons редко годится для слайда.
BAD_TITLE_WORDS = (
    "map", "diagram", "logo", "flag", "coat of arms", "signature",
    "stamp", "chart", "graph", "icon", "cover", "title page",
)

STOPWORDS = {
    "a", "an", "the", "of", "in", "on", "at", "for", "to", "with", "and", "or",
    "from", "by", "about", "presentation", "slide", "photo", "image", "illustration",
    "и", "в", "на", "для", "с", "о", "об", "про", "по", "из", "к", "от", "слайд",
    "презентация", "фото", "картинка",
}


def _keywords(text: str, limit: int) -> str:
    """Короткий поисковый запрос: значимые слова, без стоп-слов."""
    words = [
        word.strip(".,:;!?()\"'—-»«").lower()
        for word in re.split(r"\s+", text or "")
        if word.strip(".,:;!?()\"'—-»«")
    ]
    keywords = [word for word in words if word not in STOPWORDS and len(word) > 2]
    if not keywords:
        keywords = words
    return " ".join(keywords[:limit])


def _queries(visual: str, topic: str) -> list[str]:
    """Запросы от точного к общему: сначала описание слайда, потом сама тема."""
    base = (visual or "").strip() or topic
    queries = [_keywords(base, 4), _keywords(base, 2), _keywords(topic, 3), _keywords(topic, 2)]
    unique: list[str] = []
    for query in queries:
        if query and query not in unique:
            unique.append(query)
    return unique


def _prepare(data: bytes, box: tuple[int, int]) -> bytes:
    """Центральный кроп под пропорции места и ресайз в JPEG."""
    target_w, target_h = int(box[0] * SCALE), int(box[1] * SCALE)
    image = Image.open(io.BytesIO(data)).convert("RGB")
    width, height = image.size
    target_ratio = target_w / target_h
    if width / height > target_ratio:
        new_width = int(height * target_ratio)
        left = (width - new_width) // 2
        image = image.crop((left, 0, left + new_width, height))
    else:
        new_height = int(width / target_ratio)
        top = (height - new_height) // 2
        image = image.crop((0, top, width, top + new_height))
    image = image.resize((target_w, target_h), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=86, optimize=True)
    return buffer.getvalue()


async def _search(client: httpx.AsyncClient, query: str) -> list[dict[str, str]]:
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}",
        "gsrnamespace": "6",
        "gsrlimit": str(SEARCH_LIMIT),
        "prop": "imageinfo",
        "iiprop": "url|extmetadata|size",
        "iiurlwidth": "1400",
    }
    try:
        resp = await client.get(API, params=params, headers={"User-Agent": UA})
        pages = (resp.json().get("query") or {}).get("pages") or {}
    except Exception as exc:  # noqa: BLE001 - поиск не должен ломать колоду
        log.warning("Поиск картинок не удался (%s): %s", query, exc)
        return []
    found: list[dict[str, str]] = []
    for page in sorted(pages.values(), key=lambda p: p.get("index", 0)):
        info = (page.get("imageinfo") or [{}])[0]
        url = str(info.get("thumburl") or info.get("url") or "")
        if not url or url.lower().endswith(".svg"):
            continue
        title = str(page.get("title") or "").lower()
        if any(word in title for word in BAD_TITLE_WORDS):
            continue
        meta = info.get("extmetadata") or {}
        artist = _plain((meta.get("Artist") or {}).get("value"))[:48]
        license_name = _plain((meta.get("LicenseShortName") or {}).get("value"))[:28]
        credit = " · ".join(part for part in (artist, license_name, "Wikimedia Commons") if part)
        found.append({"url": url, "credit": credit[:90]})
    return found


async def _acquire(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    queries: list[str],
    box: tuple[int, int],
) -> tuple[bytes, str] | None:
    async with sem:
        for query in queries:
            for candidate in (await _search(client, query))[:TRIES]:
                try:
                    resp = await client.get(candidate["url"], headers={"User-Agent": UA})
                    if resp.status_code != 200 or len(resp.content) < 8000:
                        continue
                    return _prepare(resp.content, box), candidate["credit"]
                except Exception as exc:  # noqa: BLE001 - пробуем следующее фото
                    log.warning("Картинка не скачалась (%s): %s", candidate["url"][:80], exc)
    return None


async def attach_images(deck: dict[str, Any], topic: str) -> int:
    """Добавляет hero_image + slide["image"] и подписи. Возвращает число картинок."""
    slides = deck.get("slides") or []
    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0), follow_redirects=True) as client:
        sem = asyncio.Semaphore(4)
        tasks = [
            _acquire(client, sem, _queries(deck.get("title") or "", topic), HERO_BOX),
            *[
                _acquire(client, sem, _queries(slide.get("image_prompt") or "", topic), CONTENT_BOX)
                for slide in slides
            ],
        ]
        results = await asyncio.gather(*tasks)

    got = 0
    if results and results[0]:
        deck["hero_image"], deck["hero_credit"] = results[0]
        got += 1
    for slide, result in zip(slides, results[1:]):
        if result:
            slide["image"], slide["image_credit"] = result
            got += 1
    log.info("Картинки: получено %s из %s", got, len(slides) + 1)
    return got
