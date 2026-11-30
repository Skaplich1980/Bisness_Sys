"""Точка входа FastAPI-приложения."""

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import settings
from app.db import init_db

logger: logging.Logger = logging.getLogger(__name__)


def _setup_logging() -> None:
    """Настраивает корневое логирование согласно настройкам."""
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


_setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Цикл жизни приложения: инициализация БД при старте."""
    await init_db()
    logger.info("Приложение %s запущено", app.title)
    yield
    logger.info("Приложение %s остановлено", app.title)


app = FastAPI(title=settings.app_name, lifespan=lifespan)

# Сохраняем стандартную обработку HTTP-ошибок (404 и т.п.);
# глобальный обработчик ловит только по-настоящему необработанные исключения
app.add_exception_handler(StarletteHTTPException, http_exception_handler)


@app.exception_handler(Exception)
async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    """Глобальный обработчик 500: логирует traceback, отдаёт общий ответ."""
    logger.exception("Необработанное исключение: %s", exc)
    return JSONResponse(status_code=500, content={"detail": "internal error"})


@app.get("/health")
async def health() -> dict[str, str]:
    """Смоук-тест сервиса."""
    return {"status": "ok"}


if __name__ == "__main__":
    # Порт берётся из переменной окружения PORT, дефолт 8000
    port: int = int(os.environ.get("PORT", "8000"))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port)
