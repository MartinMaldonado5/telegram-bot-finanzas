"""Genera una base SQLite determinista (seed) idéntica para comparar v1-go, v2-rust y v3-python."""

import argparse
import sqlite3
import uuid
from datetime import date, timedelta
from pathlib import Path

CATEGORIES = ["Comida", "Transporte", "Sueldo", "Hogar", "Entretenimiento", "Otros"]


def create_seed_db(dest_path: Path, tx_count: int = 1000) -> Path:
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists():
        dest_path.unlink()

    conn = sqlite3.connect(str(dest_path))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.executescript(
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
        CREATE INDEX IF NOT EXISTS idx_transactions_active_fecha ON transactions(deleted_at, fecha DESC);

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
        CREATE INDEX IF NOT EXISTS idx_deleted_transactions_deleted_at ON deleted_transactions(deleted_at DESC);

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
        CREATE INDEX IF NOT EXISTS idx_subscriptions_status_due ON subscriptions(status, next_due);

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
        CREATE INDEX IF NOT EXISTS idx_subscription_payments_history ON subscription_payments(subscription_id, paid_date DESC);

        CREATE TABLE IF NOT EXISTS subscription_notifications (
            id TEXT PRIMARY KEY,
            subscription_id TEXT NOT NULL REFERENCES subscriptions(id),
            cycle_due_date TEXT NOT NULL,
            stage TEXT NOT NULL CHECK(stage IN ('upcoming', 'due')),
            sent_at TEXT NOT NULL,
            UNIQUE(subscription_id, cycle_due_date, stage)
        );
        CREATE INDEX IF NOT EXISTS idx_subscription_notifications_cycle ON subscription_notifications(subscription_id, cycle_due_date);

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

    base_day = date(2026, 1, 1)
    tx_rows = []
    for i in range(tx_count):
        tx_id = f"seedtx{i:010d}"
        is_income = (i % 10 == 0)
        tipo = "ingreso" if is_income else "egreso"
        categoria = "Sueldo" if is_income else CATEGORIES[(i % 5) if (i % 5) != 2 else 0]
        monto = round(1500.0 + (i % 7) * 50.0, 2) if is_income else round(12.5 + (i % 45) * 3.25, 2)
        d = (base_day + timedelta(days=i % 330)).isoformat()
        ts = f"{d}T12:00:{i % 60:02d}-05:00"
        tx_rows.append((tx_id, monto, tipo, categoria, f"Movimiento benchmark #{i}", d, ts, "PEN", monto, None, None))

    conn.executemany(
        """
        INSERT INTO transactions (
            id, monto, tipo, categoria, descripcion, fecha, fecha_registro,
            moneda_original, monto_original, media_hash, deleted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        tx_rows,
    )

    for s in range(10):
        sub_id = f"seedsub{s:09d}"
        due = (date(2026, 12, 15) + timedelta(days=s)).isoformat()
        conn.execute(
            """
            INSERT INTO subscriptions (
                id, service_name, plan_name, amount, currency, billing_interval,
                billing_unit, next_due, start_date, anchor_day, anchor_is_month_end,
                category, reminder_days_before, status, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'PEN', 1, 'month', ?, '2026-01-01', ?, 0, 'Entretenimiento', 3, 'active', '', '2026-01-01T10:00:00-05:00', '2026-01-01T10:00:00-05:00')
            """,
            (sub_id, f"Servicio {s+1}", "Estándar", 29.9 + s * 5.0, due, 15 + s),
        )

    for d_idx in range(5):
        conn.execute(
            "INSERT INTO debts (id, persona, monto, tipo, descripcion, fecha_registro, activo) VALUES (?, ?, ?, ?, ?, ?, 1)",
            (f"seeddebt{d_idx:08d}", f"Persona {d_idx+1}", 100.0 + d_idx * 25.0, "debo" if d_idx % 2 == 0 else "me_deben", "Préstamo seed", "2026-12-01T10:00:00-05:00"),
        )
        conn.execute(
            "INSERT INTO reminders (id, titulo, fecha, descripcion, fecha_registro, activo, notificado) VALUES (?, ?, ?, ?, ?, 1, 0)",
            (f"seedrem{d_idx:09d}", f"Pago servicio {d_idx+1}", "2026-12-28", "Recordatorio seed", "2026-12-01T10:00:00-05:00"),
        )

    conn.commit()
    conn.close()
    return dest_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--count", type=int, default=1000)
    args = parser.parse_args()
    out = create_seed_db(args.output, tx_count=args.count)
    print(f"Seed SQLite creada en {out} ({args.count} transacciones)")
