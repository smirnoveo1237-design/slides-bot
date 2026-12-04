# Slides Bot — презентации из темы прямо в Telegram

Пользователь присылает тему («презентация про кофейню для инвесторов, 8 слайдов»),
бот генерирует структуру через бесплатную LLM Z.ai (OpenAI-совместимый API) и присылает
два файла: **.pptx** (16:9) и **.pdf**.

- На слайде: заголовок + 2–5 тезисов.
- В заметках докладчика (.pptx): что сказать вслух.
- Количество слайдов из сообщения, по умолчанию 8, максимум 15.
- Язык презентации = язык сообщения пользователя.
- Только текст: без картинок, графиков и диаграмм.
- Кириллица в PDF — на шрифтах DejaVu из `fonts/`.

## Стек

FastAPI + вебхук Telegram, httpx, python-pptx, reportlab. Хостинг — Render (free web service),
конфиг в `render.yaml`. Бот сам регистрирует вебхук при старте по `PUBLIC_URL`.

## Переменные окружения

| Переменная | Обязательно | Назначение |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | да | токен из @BotFather |
| `TELEGRAM_WEBHOOK_SECRET` | да | секрет вебхука (Telegram присылает его в заголовке `X-Telegram-Bot-Api-Secret-Token`) |
| `PUBLIC_URL` | да | публичный адрес сервиса, например `https://slides-bot.onrender.com` |
| `LLM_API_KEY` | да | ключ Z.ai |
| `LLM_BASE_URL` | да | `https://api.z.ai/api/paas/v4` |
| `LLM_MODEL` | да | `glm-4.7-flash` |
| `LLM_FALLBACK_MODELS` | нет | запасные модели через запятую, по умолчанию `glm-4.5-flash` |

Ключи в коде не хранятся — только в переменных окружения.

Бесплатная `glm-4.7-flash` иногда отвечает `1305 The service may be temporarily overloaded`;
тогда бот сразу пробует `LLM_FALLBACK_MODELS`, а не показывает ошибку. Модель без баланса
(например `glm-4.6`) на бесплатном ключе вернёт `1113 Insufficient balance`.

## Локальный запуск

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
python fetch_fonts.py   # DejaVu в fonts/ (нужны для кириллицы в PDF)
export TELEGRAM_BOT_TOKEN=... TELEGRAM_WEBHOOK_SECRET=... PUBLIC_URL=https://<туннель> \
       LLM_API_KEY=... LLM_BASE_URL=https://api.z.ai/api/paas/v4 LLM_MODEL=glm-4.7-flash
.venv/bin/uvicorn bot:app --host 0.0.0.0 --port 8000
```

Для живой проверки нужен публичный HTTPS-адрес (Render или туннель):
Telegram не присылает вебхуки на localhost.

## Сборка презентации без Telegram

```bash
python make_deck.py "презентация про кофейню для инвесторов, 8 слайдов" out/
```

## Эндпоинты

- `POST /webhook/{TELEGRAM_WEBHOOK_SECRET}` — вебхук Telegram (проверяется заголовок
  `X-Telegram-Bot-Api-Secret-Token`).
- `GET /health` — health check для Render.
- `GET /status` — состояние вебхука (без секретов).

## Деплой на Render

1. New + → Blueprint → выбрать репозиторий: Render прочитает `render.yaml`
   (free web service, `pip install -r requirements.txt && python fetch_fonts.py`,
   `uvicorn bot:app --host 0.0.0.0 --port $PORT`).
2. Вписать `TELEGRAM_BOT_TOKEN`, `PUBLIC_URL` (= URL сервиса), `LLM_API_KEY`.
   `TELEGRAM_WEBHOOK_SECRET` генерируется автоматически, `LLM_BASE_URL`, `LLM_MODEL`
   и `LLM_FALLBACK_MODELS` уже заданы.
3. Задеплоить. В логах должно появиться `Вебхук зарегистрирован: ...`.
4. Написать боту в Telegram — придут .pptx и .pdf.

Шрифты DejaVu не лежат в репозитории: их скачивает `python fetch_fonts.py` в build-шаге
(если не вышло — при старте бота, с записью в лог).

Бесплатный инстанс Render засыпает после ~15 минут простоя: первый запрос после сна
поднимает сервис за 30–60 секунд, вебхук перерегистрируется при старте автоматически.

## Поведение

- `/start`, `/help` — инструкция.
- Любой текст без команды — тема презентации.
- Ошибка LLM или рендера → сообщение об ошибке в чат, без падения сервиса.
