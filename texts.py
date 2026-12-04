"""Тексты ответов бота и разбор сообщения пользователя."""

from __future__ import annotations

import re

from layout import DEFAULT_SLIDES, MAX_SLIDES, MIN_SLIDES

WORD_NUMBERS = {
    "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7,
    "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12,
    "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15,
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15,
}

TEXTS = {
    "ru": {
        "start": (
            "Привет! Пришли тему — соберу презентацию в .pptx и .pdf.\n\n"
            "Например: «Презентация про кофейню для инвесторов, 8 слайдов».\n\n"
            "• Язык презентации = язык твоего сообщения\n"
            "• Слайдов по умолчанию 8, максимум 15 (напиши «12 слайдов», чтобы изменить)\n"
            "• Выберешь формат: с картинками или без\n"
            "• В заметках докладчика — что сказать вслух"
        ),
        "empty": (
            "Пришли тему презентации текстом. Например: "
            "«Презентация про кофейню для инвесторов, 8 слайдов»."
        ),
        "choose": (
            "Тема принята: {topic}\n\n"
            "Какой формат? С картинками — добавлю по иллюстрации на каждый слайд "
            "(сборка дольше на 30–60 секунд)."
        ),
        "btn_images": "🖼 С картинками",
        "btn_text": "📝 Без картинок",
        "expired": "Тема устарела — пришли её заново.",
        "working": "⏳ Собираю презентацию ({n} слайдов). Это занимает 20–60 секунд…",
        "working_images": (
            "⏳ Собираю презентацию с картинками ({n} слайдов). "
            "Рисую иллюстрации — это занимает 1–3 минуты…"
        ),
        "caption": "Готово: {title}\nСлайдов: {n}. В .pptx заметки докладчика заполнены.",
        "caption_images": (
            "Готово: {title}\nСлайдов: {n}. Иллюстраций: {images}. "
            "В .pptx заметки докладчика заполнены."
        ),
        "images_failed": (
            "\n\n⚠️ Картинки сейчас не получились (сервис иллюстраций не ответил) — "
            "прислал чистую текстовую версию. Попробуй ещё раз позже."
        ),
        "pdf_caption": "PDF-версия.",
        "error": "Не получилось собрать презентацию: {err}\nПопробуй ещё раз или переформулируй тему.",
    },
    "en": {
        "start": (
            "Hi! Send me a topic and I'll build a presentation as .pptx and .pdf.\n\n"
            "For example: «Presentation about a coffee shop for investors, 8 slides».\n\n"
            "• The deck language follows your message language\n"
            "• 8 slides by default, 15 max (say \"12 slides\" to change it)\n"
            "• You pick the format: with images or without\n"
            "• Speaker notes tell you what to say out loud"
        ),
        "empty": (
            "Send the presentation topic as text. For example: "
            "«Presentation about a coffee shop for investors, 8 slides»."
        ),
        "choose": (
            "Topic received: {topic}\n\n"
            "Which format? With images — one illustration per slide "
            "(adds 30–60 seconds to the build)."
        ),
        "btn_images": "🖼 With images",
        "btn_text": "📝 Text only",
        "expired": "This topic expired — please send it again.",
        "working": "⏳ Building your deck ({n} slides). This takes 20–60 seconds…",
        "working_images": (
            "⏳ Building your deck with images ({n} slides). "
            "Drawing illustrations takes 1–3 minutes…"
        ),
        "caption": "Done: {title}\nSlides: {n}. Speaker notes are filled in the .pptx.",
        "caption_images": (
            "Done: {title}\nSlides: {n}. Illustrations: {images}. "
            "Speaker notes are filled in the .pptx."
        ),
        "images_failed": (
            "\n\n⚠️ Images failed right now (the illustration service did not answer) — "
            "sent you the clean text version instead. Try again later."
        ),
        "pdf_caption": "PDF version.",
        "error": "Could not build the presentation: {err}\nTry again or rephrase the topic.",
    },
}

TRANSLIT = str.maketrans(
    {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
        "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
        "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }
)


def is_russian(text: str) -> bool:
    return bool(re.search(r"[А-Яа-яЁё]", text))


def texts_for(text: str) -> dict[str, str]:
    return TEXTS["ru"] if is_russian(text) else TEXTS["en"]


def parse_slide_count(text: str) -> int:
    """Слайдов из сообщения: по умолчанию 8, максимум 15."""
    lowered = text.lower()
    match = re.search(r"(\d{1,2})\s*(?:слайд|slide|стр)", lowered) or re.search(
        r"(?:слайд\w*|slide\w*)\D{0,8}(\d{1,2})", lowered
    )
    if match:
        count = int(match.group(1))
    else:
        count = DEFAULT_SLIDES
        for word, value in WORD_NUMBERS.items():
            if re.search(rf"\b{word}\b", lowered):
                count = value
                break
    return max(MIN_SLIDES, min(MAX_SLIDES, count))


def slugify(text: str) -> str:
    """Имя файла: латиница, без пробелов, до 48 символов."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower().translate(TRANSLIT)).strip("-")
    slug = "-".join(slug.split("-")[:6])
    return (slug or "presentation")[:48]
