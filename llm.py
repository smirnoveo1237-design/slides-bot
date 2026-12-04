"""Структура презентации через бесплатную LLM Z.ai (OpenAI-совместимый API)."""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

import httpx

from layout import DEFAULT_SLIDES, MAX_SLIDES, MIN_SLIDES


class DeckError(RuntimeError):
    pass


def _llm_config() -> tuple[str, str]:
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    base_url = os.environ.get("LLM_BASE_URL", "https://api.z.ai/api/paas/v4").strip().rstrip("/")
    if not api_key:
        raise DeckError("LLM_API_KEY не задан")
    return api_key, base_url


def model_candidates() -> list[str]:
    """Основная модель из LLM_MODEL + запасные из LLM_FALLBACK_MODELS.

    Бесплатные модели Z.ai периодически отвечают 1305 «overloaded», поэтому при
    перегрузке пробуем альтернативу, а не показываем пользователю ошибку.
    """
    primary = os.environ.get("LLM_MODEL", "glm-4.7-flash").strip() or "glm-4.7-flash"
    fallbacks = [
        m.strip()
        for m in os.environ.get("LLM_FALLBACK_MODELS", "glm-4.5-flash").split(",")
        if m.strip()
    ]
    result = [primary]
    for model in fallbacks:
        if model not in result:
            result.append(model)
    return result


def language_line(topic: str) -> str:
    """Жёстко фиксирует язык колоды по тексту запроса."""
    if re.search(r"[А-Яа-яЁё]", topic):
        return "- Язык ВСЕЙ презентации: русский. Ни одного английского слова в заголовках и тезисах."
    if re.search(r"[A-Za-z]", topic):
        return "- Language of the whole deck: English. Do not answer in Russian even if the example prompt is in Russian."
    return "- Язык всей презентации = язык темы выше."


def build_messages(topic: str, content_slides: int) -> list[dict[str, str]]:
    system = (
        "You are a presentation writer. You output strictly valid JSON, no markdown, "
        "no comments. Never use emoji."
    )
    user = f"""Тема запроса пользователя:
\"\"\"{topic}\"\"\"

Подготовь презентацию. Требования:
{language_line(topic)}
- Язык ВСЕГО текста (title, subtitle, слайды, заметки) = язык темы запроса пользователя.
- Ровно {content_slides} содержательных слайдов (без титульного).
- На каждом слайде: короткий заголовок (до 70 символов) и от 2 до 5 тезисов.
- Тезис — одна законченная мысль, до 170 символов, без маркдауна и нумерации.
- Тезисы конкретные: цифры, факты, аргументы, а не общие слова.
- notes — 2-4 предложения о том, что сказать вслух на этом слайде.
- Титульный слайд: title — название презентации, subtitle — одна строка (для кого/о чём).

Верни ТОЛЬКО JSON такой формы:
{{"title": "...", "subtitle": "...", "slides": [{{"title": "...", "bullets": ["...", "..."], "notes": "..."}}]}}"""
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
        slides.append(
            {
                "title": slide_title[:110],
                "bullets": bullets,
                "notes": str(item.get("notes") or "").strip(),
            }
        )

    if not slides:
        raise DeckError("в ответе LLM нет пригодных слайдов")
    if len(slides) > content_slides:
        slides = slides[:content_slides]
    while len(slides) < content_slides and slides:
        slides.append(slides[-1])
    return {"title": title, "subtitle": subtitle, "slides": slides}


async def generate_deck(topic: str, total_slides: int = DEFAULT_SLIDES) -> dict[str, Any]:
    """Тема -> структура презентации. total_slides включает титульный слайд."""
    total_slides = max(MIN_SLIDES, min(MAX_SLIDES, int(total_slides)))
    content_slides = total_slides - 1
    api_key, base_url = _llm_config()
    messages = build_messages(topic[:1500], content_slides)
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    errors: list[str] = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=20.0)) as client:
        for model in model_candidates():
            payload = {
                "model": model,
                "messages": messages,
                "temperature": 0.5,
                "max_tokens": 5000,
                "stream": False,
            }
            for attempt in range(2):
                try:
                    resp = await client.post(
                        f"{base_url}/chat/completions", json=payload, headers=headers
                    )
                    if resp.status_code in (429, 500, 502, 503, 504):
                        # 1305 «overloaded»: ждать смысла нет, сразу запасная модель
                        errors.append(f"{model}: HTTP {resp.status_code}")
                        break
                    if resp.status_code >= 400:
                        errors.append(f"{model}: HTTP {resp.status_code} {resp.text[:120]}")
                        break
                    choices = resp.json().get("choices") or [{}]
                    content = (choices[0].get("message") or {}).get("content")
                    if not content:
                        errors.append(f"{model}: пустой ответ")
                        if attempt == 0:
                            continue
                        break
                    return normalize(extract_json(content), topic, content_slides)
                except json.JSONDecodeError as exc:
                    errors.append(f"{model}: не JSON ({exc})")
                    if attempt == 0:
                        continue
                    break
                except Exception as exc:  # noqa: BLE001 - сеть, таймаут
                    errors.append(f"{model}: {exc}")
                    if attempt == 0:
                        await asyncio.sleep(1)
                        continue
                    break
    raise DeckError("LLM недоступна (" + "; ".join(errors[-3:]) + ")")
