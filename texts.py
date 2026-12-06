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
            "• Язык результата = язык твоего сообщения\n"
            "• Слайдов по умолчанию 8, максимум 15 (напиши «12 слайдов», чтобы изменить)\n"
            "• Выберешь режим: презентация (с картинками или без) или доклад\n"
            "• В заметках докладчика — что сказать вслух\n\n"
            "⚙️ Настройки — слайды, картинки, режим и язык по умолчанию.\n"
            "📜 История — твои прошлые запросы, любой можно повторить."
        ),
        "empty": (
            "Пришли тему презентации текстом. Например: "
            "«Презентация про кофейню для инвесторов, 8 слайдов»."
        ),
        "choose": (
            "Тема принята: {topic}\n\n"
            "Что собрать?\n"
            "• Презентация — слайды в .pptx и .pdf, можно с картинками\n"
            "• Доклад — связный текст в .docx и .pdf\n"
            "• «По моим настройкам» — то, что выбрано в ⚙️ Настройках"
        ),
        "btn_images": "🖼 Презентация с картинками",
        "btn_text": "📝 Презентация без картинок",
        "btn_report": "📄 Доклад по теме",
        "btn_quick": "⚡ По моим настройкам",
        "working_report": "⏳ Пишу доклад по теме. Это занимает 20–60 секунд…",
        "caption_report": (
            "Готово: {title}\nДоклад: {words} слов, {sections} разделов. "
            "В .docx текст можно править, в .pdf — готово к печати."
        ),
        "expired": "Тема устарела — пришли её заново.",
        "working": "⏳ Собираю презентацию ({n} слайдов). Это занимает 20–60 секунд…",
        "working_images": (
            "⏳ Собираю презентацию с картинками ({n} слайдов). "
            "Подбираю иллюстрации — это занимает 1–3 минуты…"
        ),
        "caption": "Готово: {title}\nСлайдов: {n}. В .pptx заметки докладчика заполнены.",
        "caption_images": (
            "Готово: {title}\nСлайдов: {n}. Иллюстраций: {images}. "
            "В .pptx заметки докладчика заполнены."
        ),
        "images_failed": (
            "\n\n⚠️ Подходящих иллюстраций не нашлось (или сервис не ответил) — "
            "прислал чистую текстовую версию. Попробуй ещё раз позже."
        ),
        "pdf_caption": "PDF-версия.",
        "error": "Не получилось собрать: {err}\nПопробуй ещё раз или переформулируй тему.",
        # --- настройки
        "btn_settings": "⚙️ Настройки",
        "btn_history": "📜 История",
        "btn_close": "✖️ Закрыть",
        "settings": (
            "⚙️ Настройки\n\n"
            "🔢 Слайдов: {slides}\n"
            "🖼 Картинки: {images}\n"
            "⚡ Режим «по настройкам»: {mode}\n"
            "🌍 Язык: {lang}\n\n"
            "Кнопка «⚡ По моим настройкам» собирает ровно то, что выбрано здесь. "
            "Настройки у каждого пользователя свои."
        ),
        "slides_btn": "Слайдов: {n}",
        "images_btn": "🖼 Картинки: {state}",
        "mode_btn": "⚡ По настройкам: {mode}",
        "lang_btn": "🌍 Язык: {lang}",
        "on": "включены",
        "off": "выключены",
        "mode_img": "презентация с картинками",
        "mode_txt": "презентация без картинок",
        "mode_doc": "доклад",
        "lang_auto": "как в сообщении",
        "lang_ru": "русский",
        "lang_en": "English",
        # --- история
        "history_title": "📜 Твои последние запросы:",
        "history_item": "{n}. {topic} — {kind}, {when}",
        "history_hint": "Нажми номер под списком, чтобы собрать заново.",
        "history_empty": "📜 История пуста. Пришли тему — запросы появятся здесь.",
        "history_clear": "🗑 Очистить",
        "history_cleared": "История очищена.",
        "history_delete_q": "Удалить всю историю?",
        "item_missing": "Запись не найдена.",
        "kind_img": "презентация с картинками",
        "kind_txt": "презентация",
        "kind_doc": "доклад",
    },
    "en": {
        "start": (
            "Hi! Send me a topic and I'll build a presentation as .pptx and .pdf.\n\n"
            "For example: «Presentation about a coffee shop for investors, 8 slides».\n\n"
            "• The deck language follows your message language\n"
            "• 8 slides by default, 15 max (say \"12 slides\" to change it)\n"
            "• You pick the mode: presentation (with images or without) or report\n"
            "• Speaker notes tell you what to say out loud\n\n"
            "⚙️ Settings — default slides, images, mode and language.\n"
            "📜 History — your previous requests, any of them can be rebuilt."
        ),
        "empty": (
            "Send the presentation topic as text. For example: "
            "«Presentation about a coffee shop for investors, 8 slides»."
        ),
        "choose": (
            "Topic received: {topic}\n\n"
            "What should I build?\n"
            "• Presentation — slides as .pptx and .pdf, optionally with images\n"
            "• Report — running text as .docx and .pdf\n"
            "• «My settings» — whatever is chosen in ⚙️ Settings"
        ),
        "btn_images": "🖼 Presentation with images",
        "btn_text": "📝 Presentation without images",
        "btn_report": "📄 Report on the topic",
        "btn_quick": "⚡ Use my settings",
        "working_report": "⏳ Writing the report. This takes 20–60 seconds…",
        "caption_report": (
            "Done: {title}\nReport: {words} words, {sections} sections. "
            "Edit the text in the .docx, print the .pdf as is."
        ),
        "expired": "This topic expired — please send it again.",
        "working": "⏳ Building your deck ({n} slides). This takes 20–60 seconds…",
        "working_images": (
            "⏳ Building your deck with images ({n} slides). "
            "Picking illustrations takes 1–3 minutes…"
        ),
        "caption": "Done: {title}\nSlides: {n}. Speaker notes are filled in the .pptx.",
        "caption_images": (
            "Done: {title}\nSlides: {n}. Illustrations: {images}. "
            "Speaker notes are filled in the .pptx."
        ),
        "images_failed": (
            "\n\n⚠️ No matching illustrations were found (or the service did not answer) — "
            "sent you the clean text version instead. Try again later."
        ),
        "pdf_caption": "PDF version.",
        "error": "Could not build the presentation: {err}\nTry again or rephrase the topic.",
        "btn_settings": "⚙️ Settings",
        "btn_history": "📜 History",
        "btn_close": "✖️ Close",
        "settings": (
            "⚙️ Settings\n\n"
            "🔢 Slides: {slides}\n"
            "🖼 Images: {images}\n"
            "⚡ Mode for «my settings»: {mode}\n"
            "🌍 Language: {lang}\n\n"
            "The «⚡ Use my settings» button builds exactly what is chosen here. "
            "Every user has their own settings."
        ),
        "slides_btn": "Slides: {n}",
        "images_btn": "🖼 Images: {state}",
        "mode_btn": "⚡ My settings: {mode}",
        "lang_btn": "🌍 Language: {lang}",
        "on": "on",
        "off": "off",
        "mode_img": "presentation with images",
        "mode_txt": "presentation without images",
        "mode_doc": "report",
        "lang_auto": "same as message",
        "lang_ru": "Russian",
        "lang_en": "English",
        "history_title": "📜 Your latest requests:",
        "history_item": "{n}. {topic} — {kind}, {when}",
        "history_hint": "Tap a number below the list to build it again.",
        "history_empty": "📜 History is empty. Send a topic and your requests will show up here.",
        "history_clear": "🗑 Clear",
        "history_cleared": "History cleared.",
        "history_delete_q": "Delete the whole history?",
        "item_missing": "That entry was not found.",
        "kind_img": "presentation with images",
        "kind_txt": "presentation",
        "kind_doc": "report",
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


def texts_for(text: str, lang: str = "auto") -> dict[str, str]:
    """Язык ответов: из настроек пользователя или по тексту сообщения."""
    if lang in ("ru", "en"):
        return TEXTS[lang]
    return TEXTS["ru"] if is_russian(text) else TEXTS["en"]


def ui_lang(setting: str, hint: str = "") -> str:
    """Язык служебных экранов (настройки, история): настройка или язык Telegram."""
    if setting in ("ru", "en"):
        return setting
    return "ru" if hint.startswith("ru") or not hint else "en"


def parse_slide_count(text: str, default: int | None = None) -> int:
    """Слайдов из сообщения; без указания — default пользователя (иначе 8)."""
    lowered = text.lower()
    match = re.search(r"(\d{1,2})\s*(?:слайд|slide|стр)", lowered) or re.search(
        r"(?:слайд\w*|slide\w*)\D{0,8}(\d{1,2})", lowered
    )
    if match:
        count = int(match.group(1))
    else:
        count = None
        for word, value in WORD_NUMBERS.items():
            near = re.search(rf"\b{word}\s*(?:слайд|slide)", lowered) or re.search(
                rf"(?:слайд\w*|slide\w*)\D{{0,8}}\b{word}\b", lowered
            )
            if near:
                count = value
                break
        if count is None:
            count = default if default is not None else DEFAULT_SLIDES
    return max(MIN_SLIDES, min(MAX_SLIDES, count))


def slugify(text: str) -> str:
    """Имя файла: латиница, без пробелов, до 48 символов."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower().translate(TRANSLIT)).strip("-")
    slug = "-".join(slug.split("-")[:6])
    return (slug or "presentation")[:48]
