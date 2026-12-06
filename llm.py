"""Структура презентации через бесплатные LLM (OpenAI-совместимые API).

Провайдеры перебираются по цепочке: у каждого сначала основная модель,
затем запасные. Провайдер без ключа просто пропускается.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Callable
from typing import Any

import httpx

from layout import DEFAULT_SLIDES, MAX_SLIDES, MIN_SLIDES

log = logging.getLogger("slides-bot")


class DeckError(RuntimeError):
    pass


# Порядок и модели по умолчанию. Всё переопределяется через env.
PRESETS: dict[str, dict[str, Any]] = {
    "zai": {
        "base_url": "https://api.z.ai/api/paas/v4",
        "models": ["glm-4.7-flash", "glm-4.5-flash"],
        "env": "ZAI_API_KEY",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "models": ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"],
        "env": "GROQ_API_KEY",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "models": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash"],
        "env": "GEMINI_API_KEY",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "models": ["nvidia/nemotron-3-ultra-550b-a55b:free"],
        "env": "OPENROUTER_API_KEY",
    },
}


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def provider_chain() -> list[tuple[str, str, list[str]]]:
    """[(provider, api_key, [модели])] — только провайдеры, у которых есть ключ."""
    names = [n.strip().lower() for n in (_env("LLM_PROVIDERS") or "zai,groq,gemini,openrouter").split(",")]
    chain: list[tuple[str, str, list[str]]] = []
    for name in names:
        preset = PRESETS.get(name)
        if not preset:
            continue
        upper = name.upper()
        api_key = _env(f"{upper}_API_KEY")
        if not api_key and name == "zai":
            # Совместимость: старый LLM_API_KEY — это ключ Z.ai.
            api_key = _env("LLM_API_KEY")
        if not api_key:
            continue
        primary = _env(f"{upper}_MODEL")
        fallbacks_raw = _env(f"{upper}_FALLBACK_MODELS")
        if name == "zai":
            primary = primary or _env("LLM_MODEL")
            fallbacks_raw = fallbacks_raw or _env("LLM_FALLBACK_MODELS")
        models = model_candidates(primary, fallbacks_raw, preset["models"])
        chain.append((name, api_key, models))
    return chain


def base_url_for(provider: str) -> str:
    """Базовый URL провайдера: <NAME>_BASE_URL, для zai ещё и legacy LLM_BASE_URL."""
    url = _env(f"{provider.upper()}_BASE_URL")
    if not url and provider == "zai":
        url = _env("LLM_BASE_URL")
    return (url or PRESETS[provider]["base_url"]).rstrip("/")


def model_candidates(primary: str, fallbacks_raw: str, defaults: list[str]) -> list[str]:
    """Основная модель (env или первая из пресета) + запасные, без повторов."""
    if not primary and not fallbacks_raw:
        return list(defaults)
    result: list[str] = []
    for model in [primary, *[m.strip() for m in fallbacks_raw.split(",")]]:
        model = model.strip()
        if model and model not in result:
            result.append(model)
    return result or list(defaults)


def language_line(topic: str, lang: str = "auto", kind: str = "deck") -> str:
    """Жёстко фиксирует язык результата.

    lang: «auto» — по тексту запроса, «ru»/«en» — из настроек пользователя.
    """
    ru_what = "доклада" if kind == "report" else "презентации"
    en_what = "report" if kind == "report" else "presentation"
    use_ru = lang == "ru" or (lang == "auto" and re.search(r"[А-Яа-яЁё]", topic))
    if use_ru:
        return f"- Язык ВСЕГО {ru_what}: русский. Ни одного английского слова в заголовках и тексте."
    if lang == "en" or re.search(r"[A-Za-z]", topic):
        return (
            f"- Language of the whole {en_what}: English. "
            "Do not answer in Russian even if the example prompt is in Russian."
        )
    return f"- Язык {ru_what} = язык темы выше."


def build_messages(
    topic: str, content_slides: int, want_images: bool = False, lang: str = "auto"
) -> list[dict[str, str]]:
    system = (
        "You are a presentation writer. You output strictly valid JSON, no markdown, "
        "no comments. Never use emoji."
    )
    image_rules = ""
    image_shape = ""
    hero_shape = ""
    if want_images:
        image_rules = (
            "- title_image — 2-4 английских слова для фото на титульном слайде: "
            "общий образ темы (\"coffee shop interior\", \"wind farm landscape\").\n"
            "- image — что показать на слайде: 2-4 английских слова, конкретный "
            "фотографируемый объект (\"coffee plantation\", \"old european cafe\", "
            "\"database server room\"). Без предлогов и без текста на картинке. "
            "Не бери абстракции: success, growth, business, future, teamwork, innovation, "
            "technology, concept, background, people, team. "
            "На разных слайдах — разные объекты, не повторяй один и тот же запрос.\n"
        )
        image_shape = ', "image": "..."'
        hero_shape = ', "title_image": "..."'
    user = f"""Тема запроса пользователя:
\"\"\"{topic}\"\"\"

Подготовь презентацию. Требования:
{language_line(topic, lang)}
- Язык ВСЕГО текста (title, subtitle, слайды, заметки) = язык темы запроса пользователя.
- Ровно {content_slides} содержательных слайдов (без титульного).
- На каждом слайде: короткий заголовок (до 70 символов) и от 2 до 5 тезисов.
- Тезис — одна законченная мысль, до 170 символов, без маркдауна и нумерации.
- Тезисы конкретные: цифры, факты, аргументы, а не общие слова.
- notes — 2-4 предложения о том, что сказать вслух на этом слайде.
- Титульный слайд: title — название презентации, subtitle — одна строка (для кого/о чём).
{image_rules}
Верни ТОЛЬКО JSON такой формы:
{{"title": "...", "subtitle": "..."{hero_shape}, "slides": [{{"title": "...", "bullets": ["...", "..."], "notes": "..."{image_shape}}}]}}"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def build_report_messages(topic: str, lang: str = "auto") -> list[dict[str, str]]:
    system = (
        "You are a report writer. You output strictly valid JSON, no markdown, "
        "no comments. Never use emoji."
    )
    user = f"""Тема доклада и пожелания пользователя:
\"\"\"{topic}\"\"\"

Напиши доклад — связный текст выступления, а не тезисы для слайдов. Требования:
{language_line(topic, lang, "report")}
- Учти все уточнения из запроса: аудиторию, акценты, объём, спорные места.
- 5–7 разделов, у каждого содержательный заголовок без нумерации.
- В разделе 1–3 абзаца по 3–6 предложений; абзац — законченная мысль до 700 символов.
- Начни с постановки вопроса, закончи выводами и рекомендациями.
- Конкретика: цифры, факты, примеры, где они уместны.
- Объём: 900–1300 слов суммарно.
- До 4 маркированных пунктов в разделе и только для перечислений.
- Без маркдауна, без заголовков вида «#», без эмодзи, без обращения к читателю.

Верни ТОЛЬКО JSON такой формы:
{{"title": "...", "subtitle": "...", "sections": [{{"heading": "...", "paragraphs": ["...", "..."], "bullets": ["..."]}}]}}"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidate = text[start : end + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            return json.loads(re.sub(r",\s*([}\]])", r"\1", candidate))
    raise DeckError("LLM вернула не JSON")


def normalize(raw: dict[str, Any], topic: str, content_slides: int) -> dict[str, Any]:
    """Приводит ответ модели к строгой форме: 2-5 тезисов, точное число слайдов."""
    title = str(raw.get("title") or topic).strip()[:120]
    subtitle = str(raw.get("subtitle") or "").strip()[:160]

    slides_in = raw.get("slides")
    if not isinstance(slides_in, list) or not slides_in:
        raise DeckError("LLM вернула пустой список слайдов")

    slides: list[dict[str, Any]] = []
    for item in slides_in:
        if not isinstance(item, dict):
            continue
        slide_title = str(item.get("title") or "").strip()
        if not slide_title:
            continue
        bullets = [
            str(b).strip().lstrip("-•*· ").strip()[:200]
            for b in (item.get("bullets") or [])
            if str(b).strip()
        ]
        if not bullets:
            continue
        bullets = bullets[:5]
        while len(bullets) < 2:
            bullets.append(bullets[-1])
        slide: dict[str, Any] = {
            "title": slide_title[:110],
            "bullets": bullets,
            "notes": str(item.get("notes") or "").strip(),
        }
        visual = str(item.get("image") or "").strip()
        if visual:
            slide["image_prompt"] = visual[:200]
        slides.append(slide)

    if not slides:
        raise DeckError("в ответе LLM нет пригодных слайдов")
    if len(slides) > content_slides:
        slides = slides[:content_slides]
    while len(slides) < content_slides and slides:
        slides.append(slides[-1])
    deck: dict[str, Any] = {"title": title, "subtitle": subtitle, "slides": slides}
    hero = str(raw.get("title_image") or "").strip()
    if hero:
        deck["image_prompt"] = hero[:200]
    return deck


def normalize_report(raw: dict[str, Any], topic: str) -> dict[str, Any]:
    """Приводит ответ модели к строгой форме доклада: разделы с абзацами."""
    title = str(raw.get("title") or topic).strip()[:120]
    subtitle = str(raw.get("subtitle") or "").strip()[:200]
    sections_in = raw.get("sections")
    if not isinstance(sections_in, list) or not sections_in:
        raise DeckError("LLM вернула пустой доклад")

    sections: list[dict[str, Any]] = []
    for item in sections_in:
        if not isinstance(item, dict):
            continue
        heading = re.sub(r"^[\d\s.,)§-]+", "", str(item.get("heading") or "")).strip()
        paragraphs = [
            str(p).strip() for p in (item.get("paragraphs") or []) if str(p).strip()
        ][:4]
        bullets = [
            str(b).strip().lstrip("-•*· ").strip()[:300]
            for b in (item.get("bullets") or [])
            if str(b).strip()
        ][:4]
        if not heading or not (paragraphs or bullets):
            continue
        sections.append(
            {"heading": heading[:120], "paragraphs": paragraphs, "bullets": bullets}
        )
    if not sections:
        raise DeckError("в ответе LLM нет пригодных разделов доклада")
    return {"title": title, "subtitle": subtitle, "sections": sections}


def report_word_count(report: dict[str, Any]) -> int:
    pieces = [report.get("title", ""), report.get("subtitle", "")]
    for item in report.get("sections") or []:
        pieces.append(item.get("heading", ""))
        pieces.extend(item.get("paragraphs") or [])
        pieces.extend(item.get("bullets") or [])
    return len(" ".join(pieces).split())


async def _try_provider(
    client: httpx.AsyncClient,
    provider: str,
    api_key: str,
    models: list[str],
    messages: list[dict[str, str]],
    parser: Callable[[dict[str, Any]], dict[str, Any]],
    errors: list[str],
    max_tokens: int = 5000,
) -> dict[str, Any] | None:
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    base_url = base_url_for(provider)
    for model in models:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0.5,
            "max_tokens": max_tokens,
            "stream": False,
        }
        for attempt in range(2):
            try:
                resp = await client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
                if resp.status_code >= 400:
                    # 429 «overloaded», нет баланса, неизвестная модель: сразу следующая модель
                    errors.append(f"{provider}/{model}: HTTP {resp.status_code} {resp.text[:100]}")
                    break
                choices = resp.json().get("choices") or [{}]
                content = (choices[0].get("message") or {}).get("content")
                if not content:
                    errors.append(f"{provider}/{model}: пустой ответ")
                    if attempt == 0:
                        continue
                    break
                return parser(extract_json(content))
            except json.JSONDecodeError as exc:
                errors.append(f"{provider}/{model}: не JSON ({exc})")
                if attempt == 0:
                    continue
                break
            except Exception as exc:  # noqa: BLE001 - сеть, таймаут
                errors.append(f"{provider}/{model}: {exc}")
                if attempt == 0:
                    await asyncio.sleep(1)
                    continue
                break
    return None


async def generate_deck(
    topic: str,
    total_slides: int = DEFAULT_SLIDES,
    want_images: bool = False,
    lang: str = "auto",
) -> dict[str, Any]:
    """Тема -> структура презентации. total_slides включает титульный слайд."""
    total_slides = max(MIN_SLIDES, min(MAX_SLIDES, int(total_slides)))
    content_slides = total_slides - 1
    chain = provider_chain()
    if not chain:
        raise DeckError("ни одного LLM-ключа не задано (GROQ_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY)")
    messages = build_messages(topic[:1500], content_slides, want_images, lang)

    errors: list[str] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=20.0)) as client:
        for provider, api_key, models in chain:
            deck = await _try_provider(
                client,
                provider,
                api_key,
                models,
                messages,
                lambda raw: normalize(raw, topic, content_slides),
                errors,
            )
            if deck is not None:
                deck["provider"] = provider
                return deck

    raise DeckError("LLM недоступна (" + "; ".join(errors[-3:]) + ")")


async def generate_report(topic: str, lang: str = "auto") -> dict[str, Any]:
    """Тема -> структура доклада (связный текст по разделам)."""
    chain = provider_chain()
    if not chain:
        raise DeckError("ни одного LLM-ключа не задано (GROQ_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY)")
    messages = build_report_messages(topic[:1500], lang)

    errors: list[str] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=20.0)) as client:
        for provider, api_key, models in chain:
            report = await _try_provider(
                client,
                provider,
                api_key,
                models,
                messages,
                lambda raw: normalize_report(raw, topic),
                errors,
                max_tokens=6000,
            )
            if report is not None:
                report["provider"] = provider
                return report

    raise DeckError("LLM недоступна (" + "; ".join(errors[-3:]) + ")")
