package db

import (
	"database/sql"
	"fmt"
	"os"
	"path/filepath"

	_ "modernc.org/sqlite"
)

func Open(dbPath string) (*sql.DB, error) {
	if err := os.MkdirAll(filepath.Dir(dbPath), 0o755); err != nil {
		return nil, err
	}
	dsn := fmt.Sprintf("file:%s?_pragma=busy_timeout(5000)&_pragma=journal_mode(WAL)&_pragma=foreign_keys(1)", dbPath)
	conn, err := sql.Open("sqlite", dsn)
	if err != nil {
		return nil, err
	}
	conn.SetMaxOpenConns(1)
	if _, err := conn.Exec("PRAGMA busy_timeout=5000; PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;"); err != nil {
		_ = conn.Close()
		return nil, err
	}
	return conn, nil
}

func Init(dbPath string) (*sql.DB, error) {
	conn, err := Open(dbPath)
	if err != nil {
		return nil, err
	}

	schema := `
	CREATE TABLE IF NOT EXISTS users (
		id TEXT PRIMARY KEY,
		email TEXT NOT NULL UNIQUE COLLATE NOCASE,
		display_name TEXT NOT NULL,
		password_hash TEXT NOT NULL,
		telegram_chat_id INTEGER UNIQUE,
		ai_usage_date TEXT NOT NULL DEFAULT '',
		ai_usage_count INTEGER NOT NULL DEFAULT 0,
		created_at TEXT NOT NULL,
		updated_at TEXT NOT NULL
	);
	CREATE INDEX IF NOT EXISTS idx_users_telegram_chat ON users(telegram_chat_id);

	CREATE TABLE IF NOT EXISTS telegram_link_tokens (
		code TEXT PRIMARY KEY,
		user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
		expires_at TEXT NOT NULL,
		used_at TEXT,
		created_at TEXT NOT NULL
	);
	CREATE INDEX IF NOT EXISTS idx_telegram_link_user ON telegram_link_tokens(user_id, created_at DESC);

	CREATE TABLE IF NOT EXISTS transactions (
		id TEXT PRIMARY KEY,
		user_id TEXT NOT NULL DEFAULT '',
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
		user_id TEXT NOT NULL DEFAULT '',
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
		user_id TEXT NOT NULL DEFAULT '',
		persona TEXT NOT NULL,
		monto REAL NOT NULL,
		tipo TEXT NOT NULL CHECK(tipo IN ('debo', 'me_deben')),
		descripcion TEXT NOT NULL DEFAULT '',
		fecha_registro TEXT NOT NULL,
		activo INTEGER NOT NULL DEFAULT 1
	);

	CREATE TABLE IF NOT EXISTS reminders (
		id TEXT PRIMARY KEY,
		user_id TEXT NOT NULL DEFAULT '',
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
		user_id TEXT NOT NULL DEFAULT '',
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
		user_id TEXT NOT NULL DEFAULT '',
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
		user_id TEXT NOT NULL DEFAULT '',
		subscription_id TEXT NOT NULL REFERENCES subscriptions(id),
		cycle_due_date TEXT NOT NULL,
		stage TEXT NOT NULL CHECK(stage IN ('upcoming', 'due')),
		sent_at TEXT NOT NULL,
		UNIQUE(subscription_id, cycle_due_date, stage)
	);
	CREATE INDEX IF NOT EXISTS idx_subscription_notifications_cycle ON subscription_notifications(subscription_id, cycle_due_date);

	CREATE TABLE IF NOT EXISTS chat_history (
		id INTEGER PRIMARY KEY AUTOINCREMENT,
		user_id TEXT NOT NULL DEFAULT '',
		chat_id INTEGER NOT NULL,
		role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
		text TEXT NOT NULL,
		created_at TEXT NOT NULL
	);
	CREATE INDEX IF NOT EXISTS idx_chat_history_chat ON chat_history(chat_id, id DESC);

	CREATE TABLE IF NOT EXISTS user_profile (
		user_id TEXT NOT NULL DEFAULT '',
		clave TEXT NOT NULL,
		valor TEXT NOT NULL,
		updated_at TEXT NOT NULL,
		PRIMARY KEY (user_id, clave)
	);

	CREATE TABLE IF NOT EXISTS app_settings (
		key TEXT PRIMARY KEY,
		value TEXT NOT NULL
	);

	CREATE TABLE IF NOT EXISTS pending_actions (
		id TEXT PRIMARY KEY,
		user_id TEXT NOT NULL DEFAULT '',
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
		user_id TEXT NOT NULL DEFAULT '',
		media_hash TEXT NOT NULL,
		transaction_id TEXT,
		descripcion TEXT NOT NULL DEFAULT '',
		monto REAL,
		fecha TEXT,
		created_at TEXT NOT NULL,
		PRIMARY KEY (user_id, media_hash)
	);
	`
	if _, err := conn.Exec(schema); err != nil {
		_ = conn.Close()
		return nil, err
	}

	migrations := map[string]map[string]string{
		"transactions":               {"user_id": "TEXT NOT NULL DEFAULT ''", "deleted_at": "TEXT"},
		"deleted_transactions":       {"user_id": "TEXT NOT NULL DEFAULT ''"},
		"debts":                      {"user_id": "TEXT NOT NULL DEFAULT ''"},
		"reminders":                  {"user_id": "TEXT NOT NULL DEFAULT ''"},
		"subscriptions":              {"user_id": "TEXT NOT NULL DEFAULT ''"},
		"subscription_payments":      {"user_id": "TEXT NOT NULL DEFAULT ''", "source_message_id": "TEXT"},
		"subscription_notifications": {"user_id": "TEXT NOT NULL DEFAULT ''"},
		"chat_history":               {"user_id": "TEXT NOT NULL DEFAULT ''"},
		"pending_actions":            {"user_id": "TEXT NOT NULL DEFAULT ''", "source_message_id": "TEXT", "source_action_key": "TEXT"},
	}
	for table, cols := range migrations {
		rows, err := conn.Query(fmt.Sprintf("PRAGMA table_info(%s)", table))
		if err != nil {
			_ = conn.Close()
			return nil, err
		}
		existing := map[string]bool{}
		for rows.Next() {
			var cid int
			var name, typ string
			var notnull int
			var dflt sql.NullString
			var pk int
			if err := rows.Scan(&cid, &name, &typ, &notnull, &dflt, &pk); err == nil {
				existing[name] = true
			}
		}
		_ = rows.Close()
		for col, decl := range cols {
			if !existing[col] {
				if _, err := conn.Exec(fmt.Sprintf("ALTER TABLE %s ADD COLUMN %s %s", table, col, decl)); err != nil {
					_ = conn.Close()
					return nil, err
				}
			}
		}
	}

	idxSQL := `
	CREATE INDEX IF NOT EXISTS idx_transactions_active_fecha ON transactions(deleted_at, fecha DESC);
	CREATE INDEX IF NOT EXISTS idx_transactions_user_active_fecha ON transactions(user_id, deleted_at, fecha DESC);
	CREATE INDEX IF NOT EXISTS idx_deleted_user ON deleted_transactions(user_id, deleted_at DESC);
	CREATE INDEX IF NOT EXISTS idx_debts_user ON debts(user_id, activo, fecha_registro DESC);
	CREATE INDEX IF NOT EXISTS idx_reminders_user ON reminders(user_id, activo, notificado, fecha);
	CREATE INDEX IF NOT EXISTS idx_subscriptions_user ON subscriptions(user_id, status, next_due);
	CREATE INDEX IF NOT EXISTS idx_subscription_payments_user ON subscription_payments(user_id, subscription_id, paid_date DESC);
	CREATE INDEX IF NOT EXISTS idx_chat_history_user ON chat_history(user_id, id DESC);
	CREATE INDEX IF NOT EXISTS idx_pending_user ON pending_actions(user_id, id);
	CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_subscription_source
		ON pending_actions(chat_id, source_message_id, source_action_key)
		WHERE action_type = 'subscription_create' AND source_message_id IS NOT NULL AND source_action_key IS NOT NULL;
	CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_transaction_source
		ON pending_actions(chat_id, source_message_id, source_action_key)
		WHERE action_type = 'transaction' AND source_message_id IS NOT NULL AND source_action_key IS NOT NULL;
	CREATE UNIQUE INDEX IF NOT EXISTS idx_subscription_payment_source
		ON subscription_payments(subscription_id, source_message_id)
		WHERE source_message_id IS NOT NULL;
	`
	if _, err := conn.Exec(idxSQL); err != nil {
		_ = conn.Close()
		return nil, err
	}
	return conn, nil
}
