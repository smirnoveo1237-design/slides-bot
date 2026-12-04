# Slides Bot — презентации из темы прямо в Telegram

Пользователь присылает тему («презентация про кофейню для инвесторов, 8 слайдов»),
бот генерирует структуру через бесплатную LLM и присылает два файла: **.pptx** (16:9) и **.pdf**.

- На слайде: заголовок + 2–5 тезисов.
- В заметках докладчика (.pptx): что сказать вслух.
- Количество слайдов из сообщения, по умолчанию 8, максимум 15.
- Язык презентации = язык сообщения пользователя.
- Формат выбирает пользователь кнопкой: **с картинками** (фото на каждом слайде) или **без**.
- Кириллица в PDF — на шрифтах DejaVu из `fonts/`.

## Как работает выбор формата

1. Пользователь присылает тему → бот отвечает двумя кнопками: «🖼 С картинками» и «📝 Без картинок».
2. Кнопка несёт короткий id темы (тема живёт в памяти процесса 1 час), вебхук получает
   `callback_query` и запускает сборку в фоне.
3. Режим «с картинками»: LLM возвращает к каждому слайду 2–4 английских слова-ключа,
   по ним ищется фото на Wikimedia Commons, кадрируется под место в вёрстке и
   подписывается (автор/лицензия). Титульный слайд получает широкое фото.
4. Если фото не нашлось или сервис недоступен, слайд остаётся текстовым, а в подписи
   к файлу бот пишет, что картинки не получились.

## Стек

FastAPI + вебхук Telegram, httpx, python-pptx, reportlab, Pillow. Хостинг — Render
(free web service), конфиг в `render.yaml`. Бот сам регистрирует вебхук при старте по `PUBLIC_URL`.

## Переменные окружения

| Переменная | Обязательно | Назначение |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | да | токен из @BotFather |
| `TELEGRAM_WEBHOOK_SECRET` | да | секрет вебхука (Telegram присылает его в заголовке `X-Telegram-Bot-Api-Secret-Token`) |
| `PUBLIC_URL` | да | публичный адрес сервиса, например `https://slides-bot.onrender.com` |
| `LLM_PROVIDERS` | нет | порядок провайдеров, по умолчанию `zai,groq,gemini,openrouter` |
| `GROQ_API_KEY` | нет* | ключ Groq (бесплатный) |
| `GEMINI_API_KEY` | нет* | ключ Google AI Studio (бесплатный) |
| `OPENROUTER_API_KEY` | нет* | ключ OpenRouter (бесплатные модели `:free`) |
| `ZAI_API_KEY` / `LLM_API_KEY` | нет* | ключ Z.ai (`LLM_API_KEY` — legacy-алиас) |

\* нужен хотя бы один LLM-ключ. Для каждого провайдера можно переопределить
`<NAME>_BASE_URL`, `<NAME>_MODEL`, `<NAME>_FALLBACK_MODELS`
(например `GEMINI_MODEL`, `GROQ_FALLBACK_MODELS`). Ключи в коде не хранятся.

## Цепочка LLM

`provider_chain()` собирает провайдеров из `LLM_PROVIDERS`; провайдер без ключа пропускается.
Для каждого провайдера сначала основная модель, затем запасные. HTTP 4xx/5xx, пустой ответ
или не-JSON — переход к следующей модели/провайдеру. Сеть: 1 повтор с паузой 1 с.
Ошибки собираются, в конце — `DeckError` с последними тремя.

Пресеты по умолчанию:

- groq — `openai/gpt-oss-120b` → `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`
- gemini — `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite`, `gemini-3.5-flash`
- openrouter — `nvidia/nemotron-3-ultra-550b-a55b:free`
- zai — `glm-4.7-flash` → `glm-4.5-flash`

## Локальный запуск

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
python fetch_fonts.py   # DejaVu в fonts/ (нужны для кириллицы в PDF)
export TELEGRAM_BOT_TOKEN=... TELEGRAM_WEBHOOK_SECRET=... PUBLIC_URL=https://<туннель> \
       GEMINI_API_KEY=...
.venv/bin/uvicorn bot:app --host 0.0.0.0 --port 8000
```

Для живой проверки нужен публичный HTTPS-адрес (Render или туннель):
Telegram не присылает вебхуки на localhost.

## Сборка презентации без Telegram

```bash
python make_deck.py "презентация про кофейню для инвесторов, 8 слайдов" out/
python make_deck.py "история кофе, 6 слайдов" out/ --images
```

## Эндпоинты

- `POST /webhook/{TELEGRAM_WEBHOOK_SECRET}` — вебхук Telegram (проверяется заголовок
  `X-Telegram-Bot-Api-Secret-Token`), принимает `message` и `callback_query`.
- `GET /health` — health check для Render.
- `GET /status` — состояние вебхука (без секретов).

## Деплой на Render

1. New + → Blueprint → выбрать репозиторий: Render прочитает `render.yaml`
   (free web service, `pip install -r requirements.txt && python fetch_fonts.py`,
   `uvicorn bot:app --host 0.0.0.0 --port $PORT`).
2. Вписать `TELEGRAM_BOT_TOKEN`, `PUBLIC_URL` (= URL сервиса) и LLM-ключи.
   `TELEGRAM_WEBHOOK_SECRET` генерируется автоматически.
3. Задеплоить. В логах должно появиться `Вебхук зарегистрирован: ...`.
4. Написать боту в Telegram, выбрать формат кнопкой — придут .pptx и .pdf.

Шрифты DejaVu не лежат в репозитории: их скачивает `python fetch_fonts.py` в build-шаге
(если не вышло — при старте бота, с записью в лог).

Бесплатный инстанс Render засыпает после ~15 минут простоя: первый запрос после сна
поднимает сервис за 30–60 секунд, вебхук перерегистрируется при старте автоматически.

## Поведение

- `/start`, `/help` — инструкция.
- Любой текст без команды — тема презентации → выбор формата кнопкой.
- Ошибка LLM или рендера → сообщение об ошибке в чат, без падения сервиса.
