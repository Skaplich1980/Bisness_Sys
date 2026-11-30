"""Асинхронный доступ к SQLite (aiosqlite)."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

logger: logging.Logger = logging.getLogger(__name__)

# Каталог data расположен в корне проекта
DATA_DIR: Path = Path(__file__).resolve().parent.parent / "data"
DB_PATH: Path = DATA_DIR / "app.db"


async def init_db() -> None:
    """Инициализирует файл БД и проверяет соединение."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn: aiosqlite.Connection = await aiosqlite.connect(str(DB_PATH))
    try:
        await conn.execute("SELECT 1")
        logger.info("SQLite DB готов: %s", DB_PATH)
    finally:
        await conn.close()


@asynccontextmanager
async def get_db() -> AsyncIterator[aiosqlite.Connection]:
    """Контекстный менеджер: выдаёт соединение с БД для обработчиков."""
    conn: aiosqlite.Connection = await aiosqlite.connect(str(DB_PATH))
    try:
        yield conn
    finally:
        await conn.close()
