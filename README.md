# bisness-sys

Универсальный скелет FastAPI-микросервиса для тестового задания.

## Состав

- Python 3.12+, FastAPI, uv (менеджер окружения)
- aiosqlite — асинхронный SQLite (`data/app.db`)
- pydantic-settings — конфигурация из `.env`

## Локальный запуск

```bash
uv sync
uv run uvicorn app.main:app --reload
```

Сервер доступен на `http://127.0.0.1:8000`.

## Эндпоинты

| Метод | Путь | Описание |
|-------|------|----------|
| GET | `/health` | Смоук-тест, возвращает `{"status": "ok"}` |

## Настройки

Скопируйте `.env.example` в `.env` и при необходимости измените значения
(`LOG_LEVEL`, `PORT`).

## Деплой

`Dockerfile` подходит для Railway/Render: образ собирается через
`uv sync --frozen --no-dev`, порт настраивается переменной окружения
`PORT` (дефолт 8000).

## Тесты и линтер

```bash
uv run pytest -q
uv run ruff check .
```
