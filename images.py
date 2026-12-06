"""Картинки для режима «с картинками»: Википедия (обложка) и Wikimedia Commons.

Релевантность важнее количества: кандидат принимается, только если слова запроса
встречаются в названии файла, описании или категориях. Если подходящего фото нет,
слайд остаётся текстовым — лучше без картинки, чем со случайной.

Для титульного слайда сначала смотрится изображение статьи Википедии по теме:
оно почти всегда про саму тему, а не про соседнее слово из поиска.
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

COMMONS = "https://commons.wikimedia.org/w/api.php"
WIKIPEDIA = "https://{lang}.wikipedia.org/w/api.php"
# Wikimedia отклоняет запросы без контактного адреса в User-Agent.
UA = "slides-bot/1.0 (+https://github.com/smirnoveo1237-design/slides-bot)"
SEARCH_LIMIT = 10
TRIES = 4
SCALE = 2  # картинка рисуется в 2x от размера на слайде
CONTENT_BOX = (300, 300)  # pt
HERO_BOX = (380, 214)  # pt
MIN_SIDE = 480  # минимальная сторона исходника, px
MAX_RATIO = 2.8  # панорамы и вытянутые полоски не годятся
MIN_BYTES = 8000


def _plain(text: Any) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(str(text or "")))).strip()


# Служебная графика из Commons редко годится для слайда.
BAD_TITLE_WORDS = (
    "map", "diagram", "logo", "flag", "coat of arms", "signature", "stamp", "seal",
    "chart", "graph", "icon", "cover", "title page", "plaque", "screenshot", "poster",
    "barnstar", "infographic", "banner", "emblem", "wordmark", "collage", "flyer",
    "brochure", "clipart", "award", "certificate",
)

STOPWORDS = {
    "a", "an", "the", "of", "in", "on", "at", "for", "to", "with", "and", "or", "from",
    "by", "about", "presentation", "slide", "photo", "image", "picture", "illustration",
    "и", "в", "на", "для", "с", "о", "об", "про", "по", "из", "к", "от", "слайд",
    "презентация", "фото", "картинка", "доклад", "тема",
}

# Абстракции: по ним поиск выдаёт что попало, для проверки релевантности они бесполезны.
GENERIC = {
    "business", "success", "successful", "growth", "future", "team", "teamwork", "people",
    "person", "concept", "conceptual", "background", "abstract", "modern", "innovation",
    "innovative", "technology", "technologies", "market", "company", "office", "work",
    "workplace", "idea", "ideas", "plan", "planning", "strategy", "digital", "global",
    "development", "management", "education", "study", "science", "nature", "life", "world",
    "money", "finance", "financial", "investment", "investor", "investors", "startup",
    "product", "products", "service", "services", "quality", "process", "system",
    "information", "content", "design", "graphic", "data", "statistics", "analysis",
}


def _norm(text: Any) -> str:
    return _plain(text).lower()


def _words(text: str) -> list[str]:
    cleaned = [w.strip(".,:;!?()\"'—-»«[]{}") for w in re.split(r"\s+", _norm(text))]
    return [w for w in cleaned if w]


def _match_tokens(text: str) -> list[str]:
    """Слова, по которым можно проверить релевантность: значимые и конкретные."""
    words = _words(text)
    tokens: list[str] = []
    for word in words:
        if len(word) > 2 and word not in STOPWORDS and word not in GENERIC and word not in tokens:
            tokens.append(word)
    return tokens


def _mentions(token: str, haystack: str) -> bool:
    return re.search(rf"\b{re.escape(token)}", haystack) is not None


def _stem(word: str) -> str:
    """Грубая основа слова: «кофейню» и «кофейня» дают одно «кофей»."""
    return word[:5] if len(word) > 5 else word


def _stem_hit(tokens: list[str], haystack: str) -> bool:
    return any(re.search(rf"\b{re.escape(_stem(token))}", haystack) for token in tokens)


def _score(tokens: list[str], title: str, meta: str) -> int:
    """Совпадение в названии файла весит больше, чем в описании или категориях."""
    score = 0
    for token in tokens:
        if _mentions(token, title):
            score += 2
        elif _mentions(token, meta):
            score += 1
    return score


def _keywords(text: str, limit: int) -> str:
    """Короткий поисковый запрос: значимые слова, без стоп-слов."""
    words = _words(text)
    keywords = [word for word in words if word not in STOPWORDS and len(word) > 2]
    if not keywords:
        keywords = words
    return " ".join(keywords[:limit])


def _core(text: str) -> str:
    """Два последних значимых слова: в английском описании предмет стоит в конце."""
    words = [w for w in _words(text) if w not in STOPWORDS and len(w) > 2]
    return " ".join(words[-2:])


def _queries(visual: str, topic: str) -> list[str]:
    """Запросы от точного к общему: описание слайда, его предмет, затем тема."""
    base = (visual or "").strip() or topic
    queries = [
        _keywords(base, 4),
        _core(base),
        _keywords(base, 2),
        _keywords(topic, 3),
        _keywords(topic, 2),
    ]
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


async def _json(client: httpx.AsyncClient, url: str, params: dict[str, str]) -> dict[str, Any]:
    resp = await client.get(url, params=params, headers={"User-Agent": UA})
    if resp.status_code != 200:
        return {}
    try:
        return resp.json()
    except ValueError:
        return {}


async def _download(client: httpx.AsyncClient, url: str) -> bytes | None:
    try:
        resp = await client.get(url, headers={"User-Agent": UA})
        if resp.status_code != 200 or len(resp.content) < MIN_BYTES:
            return None
        return resp.content
    except Exception as exc:  # noqa: BLE001 - одно фото не должно ломать колоду
        log.warning("Картинка не скачалась (%s): %s", url[:80], exc)
        return None


def _credit(meta: dict[str, Any]) -> str:
    artist = _plain((meta.get("Artist") or {}).get("value"))[:48]
    license_name = _plain((meta.get("LicenseShortName") or {}).get("value"))[:28]
    return " · ".join(part for part in (artist, license_name, "Wikimedia Commons") if part)[:90]


async def _search(client: httpx.AsyncClient, query: str) -> list[dict[str, Any]]:
    """Кандидаты по запросу, отсортированные по совпадению слов запроса."""
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}",
        "gsrnamespace": "6",
        "gsrlimit": str(SEARCH_LIMIT),
        "prop": "imageinfo|categories",
        "cllimit": "20",
        "iiprop": "url|extmetadata|size",
        "iiurlwidth": "1400",
    }
    try:
        data = await _json(client, COMMONS, params)
    except Exception as exc:  # noqa: BLE001 - поиск не должен ломать колоду
        log.warning("Поиск картинок не удался (%s): %s", query, exc)
        return []

    # Запрос из одних абстракций («success», «teamwork») — картинку не ищем:
    # по таким словам любой файл формально «подходит».
    tokens = _match_tokens(query)
    if not tokens:
        return []
    # Нужно совпадение почти всех слов запроса: одного общего слова мало —
    # по «database server» иначе легко прилетает скриншот Windows Server.
    need = len(tokens) if len(tokens) <= 2 else max(2, len(tokens) - 1)
    found: list[dict[str, Any]] = []
    for page in ((data.get("query") or {}).get("pages") or {}).values():
        info = (page.get("imageinfo") or [{}])[0]
        url = str(info.get("thumburl") or info.get("url") or "")
        path = url.lower().split("?")[0]
        # Только фотографии в JPEG: скриншоты, схемы и графика на Commons — это PNG.
        if not url or not path.endswith((".jpg", ".jpeg")):
            continue
        title = _norm(page.get("title"))
        if any(word in title for word in BAD_TITLE_WORDS):
            continue

        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
        too_narrow = min(width, height) < MIN_SIDE if width and height else False
        if too_narrow or (width and height and (width / height > MAX_RATIO or height / width > MAX_RATIO)):
            continue

        meta_raw = info.get("extmetadata") or {}
        categories = " ".join(str((item or {}).get("title") or "") for item in page.get("categories") or [])
        meta = " ".join(
            [
                _norm((meta_raw.get("ImageDescription") or {}).get("value")),
                _norm((meta_raw.get("ObjectName") or {}).get("value")),
                _norm(categories),
            ]
        )
        score = _score(tokens, title, meta)
        if score < need:
            continue
        found.append(
            {
                "url": url,
                "credit": _credit(meta_raw),
                "score": score,
                "index": int(page.get("index") or 0),
            }
        )

    found.sort(key=lambda item: (-item["score"], item["index"]))
    return found


async def _acquire(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    queries: list[str],
    box: tuple[int, int],
    used: set[str],
) -> tuple[bytes, str] | None:
    async with sem:
        for query in queries:
            for candidate in (await _search(client, query))[:TRIES]:
                if candidate["url"] in used:
                    continue
                raw = await _download(client, candidate["url"])
                if not raw:
                    continue
                used.add(candidate["url"])
                return _prepare(raw, box), candidate["credit"]
    return None


async def _file_credit(client: httpx.AsyncClient, filename: str) -> str:
    """Автор и лицензия файла статьи Википедии (файл обычно лежит на Commons)."""
    data = await _json(
        client,
        COMMONS,
        {
            "action": "query",
            "format": "json",
            "titles": f"File:{filename}",
            "prop": "imageinfo",
            "iiprop": "extmetadata",
        },
    )
    for page in ((data.get("query") or {}).get("pages") or {}).values():
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        if meta:
            return _credit(meta)
    return "Wikimedia Commons"


async def _wikipedia_image(
    client: httpx.AsyncClient, topic: str, box: tuple[int, int]
) -> tuple[bytes, str, str] | None:
    """Главная картинка статьи Википедии по запросу — она почти всегда про саму тему."""
    lang = "ru" if re.search(r"[А-Яа-яЁё]", topic) else "en"
    terms = [_keywords(topic, 3), _keywords(topic, 5)]
    for term in terms:
        if not term:
            continue
        data = await _json(
            client,
            WIKIPEDIA.format(lang=lang),
            {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": term,
                "gsrnamespace": "0",
                "gsrlimit": "3",
                "prop": "pageimages",
                "piprop": "name|thumbnail",
                "pithumbsize": "1600",
            },
        )
        pages = sorted(
            ((data.get("query") or {}).get("pages") or {}).values(),
            key=lambda page: int(page.get("index") or 0),
        )
        for page in pages:
            name = str(page.get("pageimage") or "")
            source = str((page.get("thumbnail") or {}).get("source") or "")
            if not name or not source:
                continue
            if any(word in name.lower() for word in BAD_TITLE_WORDS):
                continue
            # Статья должна быть про сам запрос, а не про одно из лишних слов темы.
            tokens = _match_tokens(topic)
            if tokens and not _stem_hit(tokens, _norm(page.get("title"))):
                continue
            raw = await _download(client, source)
            if not raw:
                continue
            return _prepare(raw, box), await _file_credit(client, name), source
    return None


async def _hero(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    deck_prompt: str,
    title: str,
    topic: str,
    used: set[str],
) -> tuple[bytes, str] | None:
    """Обложка: запрос от LLM, затем статья Википедии, затем поиск по названию темы."""
    prompt = (deck_prompt or "").strip()
    if prompt:
        found = await _acquire(client, sem, _queries(prompt, topic), HERO_BOX, used)
        if found:
            return found
    wiki = await _wikipedia_image(client, topic, HERO_BOX)
    if wiki and wiki[2] not in used:
        used.add(wiki[2])
        return wiki[0], wiki[1]
    return await _acquire(client, sem, _queries(title, topic), HERO_BOX, used)


async def attach_images(deck: dict[str, Any], topic: str) -> int:
    """Добавляет hero_image + slide["image"] и подписи. Возвращает число картинок."""
    slides = deck.get("slides") or []
    used: set[str] = set()
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(60.0, connect=15.0), follow_redirects=True
    ) as client:
        sem = asyncio.Semaphore(4)
        tasks = [
            _hero(client, sem, deck.get("image_prompt") or "", deck.get("title") or "", topic, used),
            *[
                _acquire(
                    client,
                    sem,
                    _queries(slide.get("image_prompt") or "", topic),
                    CONTENT_BOX,
                    used,
                )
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
