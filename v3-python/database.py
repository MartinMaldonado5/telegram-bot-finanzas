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
    await conn.execute("PRAGMA busy_timeout=5000;")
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
                media_hash TEXT,
                deleted_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_transactions_fecha ON transactions(fecha DESC);
            CREATE INDEX IF NOT EXISTS idx_transactions_tipo ON transactions(tipo);
            CREATE INDEX IF NOT EXISTS idx_transactions_categoria ON transactions(categoria);

            CREATE TABLE IF NOT EXISTS deleted_transactions (
                id TEXT PRIMARY KEY,
                monto REAL NOT NULL,
                tipo TEXT NOT NULL CHECK(tipo IN ('ingreso', 'egreso')),
                categoria TEXT NOT NULL,
                descripcion TEXT NOT NULL DEFAULT '',
                fecha TEXT NOT NULL,
                fecha_registro TEXT NOT NULL,
                moneda_original TEXT NOT NULL DEFAULT 'PEN',
                monto_original REAL,
                media_hash TEXT,
                deleted_at TEXT NOT NULL,
                deletion_reason TEXT NOT NULL DEFAULT 'user'
            );

            CREATE INDEX IF NOT EXISTS idx_deleted_transactions_deleted_at
                ON deleted_transactions(deleted_at DESC);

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

            CREATE TABLE IF NOT EXISTS subscriptions (
                id TEXT PRIMARY KEY,
                service_name TEXT NOT NULL,
                plan_name TEXT NOT NULL DEFAULT '',
                amount REAL NOT NULL CHECK(amount > 0),
                currency TEXT NOT NULL CHECK(currency IN ('PEN', 'USD', 'EUR')),
                billing_interval INTEGER NOT NULL DEFAULT 1 CHECK(billing_interval > 0),
                billing_unit TEXT NOT NULL CHECK(billing_unit IN ('week', 'month', 'year')),
                next_due TEXT NOT NULL,
                start_date TEXT NOT NULL,
                anchor_day INTEGER NOT NULL CHECK(anchor_day BETWEEN 1 AND 31),
                anchor_is_month_end INTEGER NOT NULL DEFAULT 0,
                category TEXT NOT NULL DEFAULT 'Entretenimiento',
                reminder_days_before INTEGER NOT NULL DEFAULT 3 CHECK(reminder_days_before BETWEEN 0 AND 30),
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'paused', 'cancelled')),
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_subscriptions_status_due
                ON subscriptions(status, next_due);

            CREATE TABLE IF NOT EXISTS subscription_payments (
                id TEXT PRIMARY KEY,
                subscription_id TEXT NOT NULL REFERENCES subscriptions(id),
                cycle_due_date TEXT NOT NULL,
                paid_date TEXT NOT NULL,
                amount_original REAL NOT NULL CHECK(amount_original > 0),
                currency_original TEXT NOT NULL CHECK(currency_original IN ('PEN', 'USD', 'EUR')),
                amount_pen REAL NOT NULL CHECK(amount_pen > 0),
                exchange_rate REAL NOT NULL CHECK(exchange_rate > 0),
                transaction_id TEXT NOT NULL UNIQUE REFERENCES transactions(id),
                source_message_id TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(subscription_id, cycle_due_date)
            );

            CREATE INDEX IF NOT EXISTS idx_subscription_payments_history
                ON subscription_payments(subscription_id, paid_date DESC);

            CREATE TABLE IF NOT EXISTS subscription_notifications (
                id TEXT PRIMARY KEY,
                subscription_id TEXT NOT NULL REFERENCES subscriptions(id),
                cycle_due_date TEXT NOT NULL,
                stage TEXT NOT NULL CHECK(stage IN ('upcoming', 'due')),
                sent_at TEXT NOT NULL,
                UNIQUE(subscription_id, cycle_due_date, stage)
            );

            CREATE INDEX IF NOT EXISTS idx_subscription_notifications_cycle
                ON subscription_notifications(subscription_id, cycle_due_date);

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
                created_at TEXT NOT NULL,
                source_message_id TEXT,
                source_action_key TEXT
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

        # Additive migrations for databases created before Telegram action idempotency.
        migrations = {
            "transactions": {
                "deleted_at": "TEXT",
            },
            "pending_actions": {
                "source_message_id": "TEXT",
                "source_action_key": "TEXT",
            },
            "subscription_payments": {
                "source_message_id": "TEXT",
            },
        }
        for table, columns_to_add in migrations.items():
            cur = await db.execute(f"PRAGMA table_info({table})")
            existing_columns = {row["name"] for row in await cur.fetchall()}
            for column, declaration in columns_to_add.items():
                if column not in existing_columns:
                    await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")

        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_transactions_active_fecha "
            "ON transactions(deleted_at, fecha DESC)"
        )
        await db.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_subscription_source
            ON pending_actions(chat_id, source_message_id, source_action_key)
            WHERE action_type = 'subscription_create'
              AND source_message_id IS NOT NULL
              AND source_action_key IS NOT NULL
            """
        )
        await db.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_transaction_source
            ON pending_actions(chat_id, source_message_id, source_action_key)
            WHERE action_type = 'transaction'
              AND source_message_id IS NOT NULL
              AND source_action_key IS NOT NULL
            """
        )
        await db.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_subscription_payment_source
            ON subscription_payments(subscription_id, source_message_id)
            WHERE source_message_id IS NOT NULL
            """
        )
        await db.commit()
    logger.info(f"Base de datos SQLite inicializada en: {get_db_path()}")


async def backup_db(destination: Path) -> Path:
    """Crea un respaldo consistente de SQLite (compatible con modo WAL) usando la API online backup."""
    src_path = get_db_path()
    dest_path = Path(destination)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(str(src_path)) as src_conn:
        await src_conn.execute("PRAGMA busy_timeout=5000;")
        async with aiosqlite.connect(str(dest_path)) as dest_conn:
            await src_conn.backup(dest_conn)
    return dest_path
