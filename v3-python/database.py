from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import aiosqlite
import httpx

from config import logger, settings

# Cliente HTTP persistente para Telegram y consultas de tipo de cambio
http_client = httpx.AsyncClient(timeout=60.0)


def get_db_path() -> Path:
    return settings.db_path


@asynccontextmanager
async def get_db() -> AsyncIterator[aiosqlite.Connection]:
    """Abre una conexión SQLite configurada con WAL y row_factory dict-like."""
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(str(db_path))
    conn.row_factory = aiosqlite.Row
    await conn.execute("PRAGMA journal_mode=WAL;")
    await conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
    finally:
        await conn.close()


async def init_db() -> None:
    """Inicializa el esquema local SQLite de forma idempotente."""
    async with get_db() as db:
        await db.executescript(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id TEXT PRIMARY KEY,
                monto REAL NOT NULL,
                tipo TEXT NOT NULL CHECK(tipo IN ('ingreso', 'egreso')),
                categoria TEXT NOT NULL,
                descripcion TEXT NOT NULL DEFAULT '',
                fecha TEXT NOT NULL,
                fecha_registro TEXT NOT NULL,
                moneda_original TEXT NOT NULL DEFAULT 'PEN',
                monto_original REAL,
                media_hash TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_transactions_fecha ON transactions(fecha DESC);
            CREATE INDEX IF NOT EXISTS idx_transactions_tipo ON transactions(tipo);
            CREATE INDEX IF NOT EXISTS idx_transactions_categoria ON transactions(categoria);

            CREATE TABLE IF NOT EXISTS debts (
                id TEXT PRIMARY KEY,
                persona TEXT NOT NULL,
                monto REAL NOT NULL,
                tipo TEXT NOT NULL CHECK(tipo IN ('debo', 'me_deben')),
                descripcion TEXT NOT NULL DEFAULT '',
                fecha_registro TEXT NOT NULL,
                activo INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS reminders (
                id TEXT PRIMARY KEY,
                titulo TEXT NOT NULL,
                fecha TEXT NOT NULL,
                descripcion TEXT NOT NULL DEFAULT '',
                fecha_registro TEXT NOT NULL,
                activo INTEGER NOT NULL DEFAULT 1,
                notificado INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(activo, notificado, fecha);

            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                text TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_chat_history_chat ON chat_history(chat_id, id DESC);

            CREATE TABLE IF NOT EXISTS user_profile (
                clave TEXT PRIMARY KEY,
                valor TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pending_actions (
                id TEXT PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                action_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                media_hash TEXT,
                duplicate_warning TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS processed_media (
                media_hash TEXT PRIMARY KEY,
                transaction_id TEXT,
                descripcion TEXT NOT NULL DEFAULT '',
                monto REAL,
                fecha TEXT,
                created_at TEXT NOT NULL
            );
            """
        )
        await db.commit()
    logger.info(f"Base de datos SQLite inicializada en: {get_db_path()}")
