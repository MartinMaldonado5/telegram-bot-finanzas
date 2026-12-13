use rusqlite::Connection;
use std::collections::HashSet;
use std::fs;
use std::path::Path;

pub fn open_db(db_path: &Path) -> Result<Connection, rusqlite::Error> {
    if let Some(parent) = db_path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let conn = Connection::open(db_path)?;
    conn.execute_batch(
        "PRAGMA busy_timeout=5000;
         PRAGMA journal_mode=WAL;
         PRAGMA foreign_keys=ON;",
    )?;
    Ok(conn)
}

pub fn init_db(db_path: &Path) -> Result<(), rusqlite::Error> {
    let conn = open_db(db_path)?;
    conn.execute_batch(
        r#"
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
        "#,
    )?;

    let migrations = [
        ("transactions", vec![("deleted_at", "TEXT")]),
        ("pending_actions", vec![("source_message_id", "TEXT"), ("source_action_key", "TEXT")]),
        ("subscription_payments", vec![("source_message_id", "TEXT")]),
    ];

    for (table, cols) in migrations {
        let mut stmt = conn.prepare(&format!("PRAGMA table_info({table})"))?;
        let existing: HashSet<String> = stmt
            .query_map([], |row| row.get::<_, String>(1))?
            .filter_map(Result::ok)
            .collect();
        for (col, decl) in cols {
            if !existing.contains(col) {
                conn.execute(&format!("ALTER TABLE {table} ADD COLUMN {col} {decl}"), [])?;
            }
        }
    }

    conn.execute_batch(
        r#"
        CREATE INDEX IF NOT EXISTS idx_transactions_active_fecha
            ON transactions(deleted_at, fecha DESC);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_subscription_source
            ON pending_actions(chat_id, source_message_id, source_action_key)
            WHERE action_type = 'subscription_create'
              AND source_message_id IS NOT NULL
              AND source_action_key IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_transaction_source
            ON pending_actions(chat_id, source_message_id, source_action_key)
            WHERE action_type = 'transaction'
              AND source_message_id IS NOT NULL
              AND source_action_key IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_subscription_payment_source
            ON subscription_payments(subscription_id, source_message_id)
            WHERE source_message_id IS NOT NULL;
        "#,
    )?;
    Ok(())
}
