"""Точка входа FastAPI-приложения."""

import asyncio
import logging
import os

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import settings
from app.db import init_db
from app.merge import build_result

logger: logging.Logger = logging.getLogger(__name__)


def _setup_logging() -> None:
    """Настраивает корневое логирование согласно настройкам."""
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


_setup_logging()


async def _lifespan(app: FastAPI):
    """Цикл жизни приложения: инициализация БД при старте."""
    await init_db()
    logger.info("Приложение %s запущено", app.title)
    yield
    logger.info("Приложение %s остановлено", app.title)


app = FastAPI(title=settings.app_name, lifespan=_lifespan)

# Сохраняем стандартную обработку HTTP-ошибок (404 и т.п.);
# глобальный обработчик ловит только по-настоящему необработанные исключения
app.add_exception_handler(StarletteHTTPException, http_exception_handler)

# Кэш результата в памяти: вычисляется один раз, ?refresh=true пересчитывает
_result_cache: dict | None = None
_result_lock: asyncio.Lock = asyncio.Lock()


@app.exception_handler(Exception)
async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    """Глобальный обработчик 500: логирует traceback, отдаёт общий ответ."""
    logger.exception("Необработанное исключение: %s", exc)
    return JSONResponse(status_code=500, content={"detail": "internal error"})


@app.get("/health")
async def health() -> dict[str, str]:
    """Смоук-тест сервиса."""
    return {"status": "ok"}


@app.get("/")
async def root() -> RedirectResponse:
    """Корень перенаправляет на /result."""
    return RedirectResponse("/result")


@app.get("/result")
async def result(refresh: bool = False) -> JSONResponse:
    """Объединённые клиенты CRM + 1С (ленивый расчёт с кэшем).

    refresh=true — принудительно пересчитать; при ошибке fetch — 502.
    """
    global _result_cache

    # Lock защищает от гонок: при refresh=один запрос пересчитывает,
    # остальные ждут готовый результат
    async with _result_lock:
        if _result_cache is None or refresh:
            try:
                _result_cache = await build_result()
            except Exception:
                logger.exception("Ошибка получения данных из источников")
                return JSONResponse(
                    status_code=502, content={"detail": "upstream error"}
                )
    return JSONResponse(_result_cache)


if __name__ == "__main__":
    # Порт берётся из переменной окружения PORT, дефолт 8000
    port: int = int(os.environ.get("PORT", "8000"))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port)
