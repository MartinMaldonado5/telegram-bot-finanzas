use chrono::{Datelike, Duration, NaiveDate};
use reqwest::Client;
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::path::Path;

use crate::config::{lima_now, lima_today_str};
use crate::db::open_db;
use crate::models::{parse_iso_date, SuscripcionInput, CATEGORIAS_PERMITIDAS};
use crate::services::currency::{consultar_tipo_cambio, CurrencyCache};
use crate::services::ledger::{insertar_transaccion_en_conexion, new_short_id};

fn days_in_month(year: i32, month: u32) -> u32 {
    if month == 12 {
        31
    } else {
        let next = NaiveDate::from_ymd_opt(year, month + 1, 1).expect("valid date");
        let curr = NaiveDate::from_ymd_opt(year, month, 1).expect("valid date");
        next.signed_duration_since(curr).num_days() as u32
    }
}

pub fn equivalent_monthly_amount(amount: f64, billing_interval: i64, billing_unit: &str) -> f64 {
    let iv = billing_interval.max(1) as f64;
    match billing_unit {
        "week" => amount * 52.0 / (iv * 12.0),
        "month" => amount / iv,
        "year" => amount / (iv * 12.0),
        _ => amount,
    }
}

pub fn siguiente_fecha_cobro(
    due_date: &str,
    billing_interval: i64,
    billing_unit: &str,
    anchor_day: u32,
    anchor_is_month_end: bool,
) -> Result<NaiveDate, String> {
    let current = parse_iso_date(due_date)?;
    if billing_unit == "week" {
        return Ok(current + Duration::weeks(billing_interval));
    }
    let (year, month) = if billing_unit == "month" {
        let idx = current.year() * 12 + (current.month() as i32 - 1) + billing_interval as i32;
        (idx.div_euclid(12), idx.rem_euclid(12) as u32 + 1)
    } else if billing_unit == "year" {
        (current.year() + billing_interval as i32, current.month())
    } else {
        return Err("La frecuencia guardada no es válida.".to_string());
    };
    let last_day = days_in_month(year, month);
    let day = if anchor_is_month_end {
        last_day
    } else {
        anchor_day.min(last_day)
    };
    NaiveDate::from_ymd_opt(year, month, day).ok_or_else(|| "Fecha resultante inválida.".to_string())
}

#[derive(Clone, Debug)]
pub struct PreparedSubscription {
    pub service_name: String,
    pub plan_name: String,
    pub amount: f64,
    pub currency: String,
    pub billing_interval: i64,
    pub billing_unit: String,
    pub next_due: String,
    pub start_date: String,
    pub anchor_day: i64,
    pub anchor_is_month_end: i64,
    pub category: String,
    pub reminder_days_before: i64,
    pub notes: String,
}

impl PreparedSubscription {
    pub fn to_json(&self) -> Value {
        json!({
            "service_name": self.service_name,
            "plan_name": self.plan_name,
            "amount": self.amount,
            "currency": self.currency,
            "billing_interval": self.billing_interval,
            "billing_unit": self.billing_unit,
            "next_due": self.next_due,
            "start_date": self.start_date,
            "anchor_day": self.anchor_day,
            "anchor_is_month_end": self.anchor_is_month_end,
            "category": self.category,
            "reminder_days_before": self.reminder_days_before,
            "notes": self.notes,
        })
    }
}

pub fn prepare_subscription(input: &SuscripcionInput) -> Result<PreparedSubscription, String> {
    let service_name = input.service_name.trim().to_string();
    if service_name.is_empty() {
        return Err("Indica el nombre del servicio.".to_string());
    }
    if service_name.chars().count() > 80 {
        return Err("El nombre del servicio no puede superar 80 caracteres.".to_string());
    }
    let plan_name = input.plan_name.trim().to_string();
    let notes = input.notes.trim().to_string();
    if plan_name.chars().count() > 80 || notes.chars().count() > 500 {
        return Err("El plan admite hasta 80 caracteres y las notas hasta 500.".to_string());
    }
    let amount = (input.amount * 100.0).round() / 100.0;
    if !amount.is_finite() || amount <= 0.0 {
        return Err("El importe debe ser mayor que cero.".to_string());
    }
    let currency = input.currency.trim().to_uppercase();
    if !matches!(currency.as_str(), "PEN" | "USD" | "EUR") {
        return Err("La moneda debe ser PEN, USD o EUR.".to_string());
    }

    let raw_unit = input.billing_unit.trim().to_lowercase();
    let mut unit = match raw_unit.as_str() {
        "weekly" | "semanal" | "semanalmente" => "week",
        "monthly" | "mensual" | "mensualmente" => "month",
        "quarterly" | "trimestral" | "trimestralmente" => "quarter",
        "yearly" | "annual" | "anual" | "anualmente" => "year",
        other => other,
    };
    let mut billing_interval = input.billing_interval;
    if unit == "quarter" {
        unit = "month";
        if billing_interval == 1 {
            billing_interval = 3;
        }
    }
    if !matches!(unit, "week" | "month" | "year") {
        return Err("La frecuencia debe ser semanal, mensual o anual.".to_string());
    }
    let max_interval = match unit {
        "week" => 52,
        "month" => 12,
        _ => 5,
    };
    if billing_interval < 1 || billing_interval > max_interval {
        return Err(format!("El intervalo debe estar entre 1 y {max_interval}."));
    }

    let next_due = parse_iso_date(&input.next_due)?;
    let start_date = match &input.start_date {
        Some(s) if !s.trim().is_empty() => parse_iso_date(s)?,
        _ => parse_iso_date(&lima_today_str())?,
    };
    let category = if input.category.trim().is_empty() {
        "Entretenimiento".to_string()
    } else {
        input.category.trim().to_string()
    };
    if !CATEGORIAS_PERMITIDAS.contains(&category.as_str()) {
        return Err("La categoría seleccionada no es válida.".to_string());
    }
    if !(0..=30).contains(&input.reminder_days_before) {
        return Err("El aviso puede programarse entre 0 y 30 días antes.".to_string());
    }

    let last_day = days_in_month(next_due.year(), next_due.month());
    Ok(PreparedSubscription {
        service_name,
        plan_name,
        amount,
        currency,
        billing_interval,
        billing_unit: unit.to_string(),
        next_due: next_due.format("%Y-%m-%d").to_string(),
        start_date: start_date.format("%Y-%m-%d").to_string(),
        anchor_day: next_due.day() as i64,
        anchor_is_month_end: i64::from(next_due.day() == last_day),
        category,
        reminder_days_before: input.reminder_days_before,
        notes,
    })
}

fn row_to_subscription_json(r: &Row) -> rusqlite::Result<Value> {
    let amount: f64 = r.get("amount")?;
    let billing_interval: i64 = r.get("billing_interval")?;
    let billing_unit: String = r.get("billing_unit")?;
    let monthly_eq = (equivalent_monthly_amount(amount, billing_interval, &billing_unit) * 100.0).round() / 100.0;
    Ok(json!({
        "id": r.get::<_, String>("id")?,
        "service_name": r.get::<_, String>("service_name")?,
        "plan_name": r.get::<_, String>("plan_name")?,
        "amount": amount,
        "currency": r.get::<_, String>("currency")?,
        "billing_interval": billing_interval,
        "billing_unit": billing_unit,
        "next_due": r.get::<_, String>("next_due")?,
        "start_date": r.get::<_, String>("start_date")?,
        "anchor_day": r.get::<_, i64>("anchor_day")?,
        "anchor_is_month_end": r.get::<_, i64>("anchor_is_month_end")?,
        "category": r.get::<_, String>("category")?,
        "reminder_days_before": r.get::<_, i64>("reminder_days_before")?,
        "status": r.get::<_, String>("status")?,
        "notes": r.get::<_, String>("notes")?,
        "created_at": r.get::<_, String>("created_at")?,
        "updated_at": r.get::<_, String>("updated_at")?,
        "monthly_equivalent": monthly_eq,
    }))
}

pub fn insert_subscription_conn(conn: &Connection, p: &PreparedSubscription) -> Result<Value, String> {
    let now = lima_now().to_rfc3339();
    let sub_id = new_short_id(16);
    conn.execute(
        "INSERT INTO subscriptions (
            id, service_name, plan_name, amount, currency, billing_interval,
            billing_unit, next_due, start_date, anchor_day, anchor_is_month_end,
            category, reminder_days_before, status, notes, created_at, updated_at
        ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, 'active', ?14, ?15, ?16)",
        params![
            sub_id, p.service_name, p.plan_name, p.amount, p.currency, p.billing_interval,
            p.billing_unit, p.next_due, p.start_date, p.anchor_day, p.anchor_is_month_end,
            p.category, p.reminder_days_before, p.notes, now, now
        ],
    )
    .map_err(|e| e.to_string())?;
    conn.query_row("SELECT * FROM subscriptions WHERE id = ?1", params![sub_id], row_to_subscription_json)
        .map_err(|e| e.to_string())
}

pub fn crear_suscripcion(db_path: &Path, input: &SuscripcionInput) -> Result<Value, String> {
    let prepared = prepare_subscription(input)?;
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    insert_subscription_conn(&conn, &prepared)
}

pub fn obtener_suscripcion(db_path: &Path, id: &str) -> Result<Option<Value>, String> {
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    conn.query_row("SELECT * FROM subscriptions WHERE id = ?1", params![id], row_to_subscription_json)
        .optional()
        .map_err(|e| e.to_string())
}

pub fn listar_suscripciones(db_path: &Path) -> Result<Vec<Value>, String> {
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let mut stmt = conn
        .prepare(
            "SELECT * FROM subscriptions
             ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END,
                      next_due ASC, service_name COLLATE NOCASE ASC",
        )
        .map_err(|e| e.to_string())?;
    let rows = stmt.query_map([], row_to_subscription_json).map_err(|e| e.to_string())?;
    Ok(rows.filter_map(Result::ok).collect())
}

pub fn actualizar_suscripcion(db_path: &Path, id: &str, input: &SuscripcionInput) -> Result<Value, String> {
    let p = prepare_subscription(input)?;
    let now = lima_now().to_rfc3339();
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let changed = conn
        .execute(
            "UPDATE subscriptions SET
                service_name = ?1, plan_name = ?2, amount = ?3, currency = ?4,
                billing_interval = ?5, billing_unit = ?6, next_due = ?7, start_date = ?8,
                anchor_day = ?9, anchor_is_month_end = ?10, category = ?11,
                reminder_days_before = ?12, notes = ?13, updated_at = ?14
             WHERE id = ?15",
            params![
                p.service_name, p.plan_name, p.amount, p.currency,
                p.billing_interval, p.billing_unit, p.next_due, p.start_date,
                p.anchor_day, p.anchor_is_month_end, p.category,
                p.reminder_days_before, p.notes, now, id
            ],
        )
        .map_err(|e| e.to_string())?;
    if changed == 0 {
        return Err("NOT_FOUND:No se encontró esa suscripción.".to_string());
    }
    obtener_suscripcion(db_path, id)?.ok_or_else(|| "NOT_FOUND:No se encontró esa suscripción.".to_string())
}

pub fn cambiar_estado_suscripcion(db_path: &Path, id: &str, status: &str) -> Result<Value, String> {
    if !matches!(status, "active" | "paused" | "cancelled") {
        return Err("El estado debe ser active, paused o cancelled.".to_string());
    }
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let changed = conn
        .execute(
            "UPDATE subscriptions SET status = ?1, updated_at = ?2 WHERE id = ?3",
            params![status, lima_now().to_rfc3339(), id],
        )
        .map_err(|e| e.to_string())?;
    if changed == 0 {
        return Err("NOT_FOUND:No se encontró esa suscripción.".to_string());
    }
    obtener_suscripcion(db_path, id)?.ok_or_else(|| "NOT_FOUND:No se encontró esa suscripción.".to_string())
}

pub fn resumen_suscripciones(db_path: &Path) -> Result<Value, String> {
    let subs = listar_suscripciones(db_path)?;
    let today = parse_iso_date(&lima_today_str())?;
    let mut monthly: BTreeMap<String, f64> = BTreeMap::new();
    let mut annual: BTreeMap<String, f64> = BTreeMap::new();
    let mut active_count = 0usize;
    let mut next_7 = 0usize;
    let mut next_30 = 0usize;
    let mut overdue = 0usize;

    for s in subs {
        if s["status"].as_str() != Some("active") {
            continue;
        }
        active_count += 1;
        let curr = s["currency"].as_str().unwrap_or("PEN").to_string();
        let m_eq = s["monthly_equivalent"].as_f64().unwrap_or(0.0);
        *monthly.entry(curr.clone()).or_insert(0.0) += m_eq;
        *annual.entry(curr).or_insert(0.0) += m_eq * 12.0;

        if let Some(nd) = s["next_due"].as_str() {
            if let Ok(due) = parse_iso_date(nd) {
                let days = due.signed_duration_since(today).num_days();
                if days < 0 {
                    overdue += 1;
                }
                if (0..=7).contains(&days) {
                    next_7 += 1;
                }
                if (0..=30).contains(&days) {
                    next_30 += 1;
                }
            }
        }
    }

    let monthly_rounded: BTreeMap<String, f64> = monthly.into_iter().map(|(k, v)| (k, (v * 100.0).round() / 100.0)).collect();
    let annual_rounded: BTreeMap<String, f64> = annual.into_iter().map(|(k, v)| (k, (v * 100.0).round() / 100.0)).collect();

    Ok(json!({
        "active_count": active_count,
        "monthly_totals": monthly_rounded,
        "annual_totals": annual_rounded,
        "upcoming_7_days": next_7,
        "upcoming_30_days": next_30,
        "overdue": overdue,
    }))
}

pub fn historial_pagos(db_path: &Path, subscription_id: &str, limit: i64) -> Result<Vec<Value>, String> {
    let safe_limit = limit.clamp(1, 500);
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let exists: Option<String> = conn
        .query_row("SELECT id FROM subscriptions WHERE id = ?1", params![subscription_id], |r| r.get(0))
        .optional()
        .map_err(|e| e.to_string())?;
    if exists.is_none() {
        return Err("NOT_FOUND:No se encontró esa suscripción.".to_string());
    }
    let mut stmt = conn
        .prepare(
            "SELECT p.id, p.subscription_id, p.cycle_due_date, p.paid_date, p.amount_original,
                    p.currency_original, p.amount_pen, p.exchange_rate, p.transaction_id,
                    p.source_message_id, p.created_at, t.categoria, t.descripcion
             FROM subscription_payments p
             JOIN transactions t ON t.id = p.transaction_id
             WHERE p.subscription_id = ?1
             ORDER BY p.paid_date DESC, p.created_at DESC
             LIMIT ?2",
        )
        .map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map(params![subscription_id, safe_limit], |r| {
            Ok(json!({
                "id": r.get::<_, String>(0)?,
                "subscription_id": r.get::<_, String>(1)?,
                "cycle_due_date": r.get::<_, String>(2)?,
                "paid_date": r.get::<_, String>(3)?,
                "amount_original": r.get::<_, f64>(4)?,
                "currency_original": r.get::<_, String>(5)?,
                "amount_pen": r.get::<_, f64>(6)?,
                "exchange_rate": r.get::<_, f64>(7)?,
                "transaction_id": r.get::<_, String>(8)?,
                "source_message_id": r.get::<_, Option<String>>(9)?,
                "created_at": r.get::<_, String>(10)?,
                "categoria": r.get::<_, String>(11)?,
                "descripcion": r.get::<_, String>(12)?,
            }))
        })
        .map_err(|e| e.to_string())?;
    Ok(rows.filter_map(Result::ok).collect())
}

fn find_existing_payment(
    conn: &Connection,
    subscription_id: &str,
    cycle_due_date: Option<&str>,
    source_message_id: Option<&str>,
) -> Result<Option<Value>, String> {
    let mut payment: Option<Value> = None;
    let map_pay = |r: &Row| -> rusqlite::Result<Value> {
        Ok(json!({
            "id": r.get::<_, String>("id")?,
            "subscription_id": r.get::<_, String>("subscription_id")?,
            "cycle_due_date": r.get::<_, String>("cycle_due_date")?,
            "paid_date": r.get::<_, String>("paid_date")?,
            "amount_original": r.get::<_, f64>("amount_original")?,
            "currency_original": r.get::<_, String>("currency_original")?,
            "amount_pen": r.get::<_, f64>("amount_pen")?,
            "exchange_rate": r.get::<_, f64>("exchange_rate")?,
            "transaction_id": r.get::<_, String>("transaction_id")?,
            "source_message_id": r.get::<_, Option<String>>("source_message_id")?,
            "created_at": r.get::<_, String>("created_at")?,
        }))
    };

    if let Some(msg_id) = source_message_id {
        payment = conn
            .query_row(
                "SELECT * FROM subscription_payments WHERE subscription_id = ?1 AND source_message_id = ?2",
                params![subscription_id, msg_id],
                map_pay,
            )
            .optional()
            .map_err(|e| e.to_string())?;
    }
    if payment.is_none() {
        if let Some(cycle) = cycle_due_date {
            payment = conn
                .query_row(
                    "SELECT * FROM subscription_payments WHERE subscription_id = ?1 AND cycle_due_date = ?2",
                    params![subscription_id, cycle],
                    map_pay,
                )
                .optional()
                .map_err(|e| e.to_string())?;
        }
    }
    let Some(pay) = payment else {
        return Ok(None);
    };
    let tx_id = pay["transaction_id"].as_str().unwrap_or("");
    let tx = conn
        .query_row(
            "SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro FROM transactions WHERE id = ?1",
            params![tx_id],
            |r| {
                Ok(json!({
                    "id": r.get::<_, String>(0)?,
                    "monto": r.get::<_, f64>(1)?,
                    "tipo": r.get::<_, String>(2)?,
                    "categoria": r.get::<_, String>(3)?,
                    "descripcion": r.get::<_, String>(4)?,
                    "fecha": r.get::<_, String>(5)?,
                    "fecha_registro": r.get::<_, String>(6)?,
                    "moneda": "PEN",
                }))
            },
        )
        .optional()
        .map_err(|e| e.to_string())?;
    let sub = conn
        .query_row("SELECT * FROM subscriptions WHERE id = ?1", params![subscription_id], row_to_subscription_json)
        .optional()
        .map_err(|e| e.to_string())?;

    Ok(Some(json!({
        "status": "already_paid",
        "payment": pay,
        "transaction": tx,
        "subscription": sub,
    })))
}

#[allow(clippy::too_many_arguments)]
pub async fn marcar_suscripcion_pagada(
    db_path: &Path,
    http_client: &Client,
    currency_cache: &CurrencyCache,
    subscription_id: &str,
    amount: Option<f64>,
    currency: Option<String>,
    paid_date: Option<String>,
    cycle_due_date: Option<String>,
    source_message_id: Option<String>,
) -> Result<Value, String> {
    let initial = obtener_suscripcion(db_path, subscription_id)?
        .ok_or_else(|| "NOT_FOUND:No se encontró esa suscripción.".to_string())?;
    if initial["status"].as_str() != Some("active") {
        return Err("Solo puedes registrar pagos de una suscripción activa.".to_string());
    }

    let src_msg = source_message_id
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    let expected_due_raw = cycle_due_date
        .as_deref()
        .unwrap_or_else(|| initial["next_due"].as_str().unwrap_or(""));
    let expected_due = parse_iso_date(expected_due_raw)?.format("%Y-%m-%d").to_string();

    if src_msg.is_some() || cycle_due_date.is_some() {
        let conn = open_db(db_path).map_err(|e| e.to_string())?;
        if let Some(existing) = find_existing_payment(
            &conn,
            subscription_id,
            if cycle_due_date.is_some() { Some(&expected_due) } else { None },
            src_msg.as_deref(),
        )? {
            return Ok(existing);
        }
    }

    let paid_on = match paid_date.as_deref().filter(|s| !s.trim().is_empty()) {
        Some(p) => parse_iso_date(p)?.format("%Y-%m-%d").to_string(),
        None => lima_today_str(),
    };
    let initial_amount = initial["amount"].as_f64().unwrap_or(0.0);
    let initial_currency = initial["currency"].as_str().unwrap_or("PEN").to_string();

    let orig_amount = (amount.unwrap_or(initial_amount) * 100.0).round() / 100.0;
    let orig_currency = currency.as_deref().unwrap_or(&initial_currency).trim().to_uppercase();
    if !orig_amount.is_finite() || orig_amount <= 0.0 {
        return Err("El importe pagado debe ser mayor que cero.".to_string());
    }
    if !matches!(orig_currency.as_str(), "PEN" | "USD" | "EUR") {
        return Err("La moneda debe ser PEN, USD o EUR.".to_string());
    }

    let rate = if orig_currency == "PEN" {
        1.0
    } else {
        consultar_tipo_cambio(http_client, currency_cache, &orig_currency, "PEN", Some(&paid_on)).await
    };
    let amount_pen = (orig_amount * rate * 100.0).round() / 100.0;
    if amount_pen <= 0.0 {
        return Err("No se pudo calcular un importe positivo en soles.".to_string());
    }

    let db_path_owned = db_path.to_path_buf();
    let sub_id_owned = subscription_id.to_string();
    let expected_due_c = expected_due.clone();
    let paid_on_c = paid_on.clone();
    let orig_curr_c = orig_currency.clone();
    let src_msg_c = src_msg.clone();

    tokio::task::spawn_blocking(move || {
        let now = lima_now().to_rfc3339();
        let payment_id = new_short_id(16);
        let mut conn = open_db(&db_path_owned).map_err(|e| e.to_string())?;
        let tx_sql = conn
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
            .map_err(|e| e.to_string())?;

        if let Some(existing) = find_existing_payment(&tx_sql, &sub_id_owned, Some(&expected_due_c), src_msg_c.as_deref())? {
            return Ok(existing);
        }

        let current = tx_sql
            .query_row("SELECT * FROM subscriptions WHERE id = ?1", params![sub_id_owned], row_to_subscription_json)
            .optional()
            .map_err(|e| e.to_string())?
            .ok_or_else(|| "La suscripción ya no está activa.".to_string())?;

        if current["status"].as_str() != Some("active") {
            return Err("La suscripción ya no está activa.".to_string());
        }
        if current["next_due"].as_str() != Some(&expected_due_c) {
            return Err("La próxima fecha de cobro cambió; actualiza y vuelve a intentarlo.".to_string());
        }
        if amount.is_none() && (current["amount"].as_f64().unwrap_or(0.0) - initial_amount).abs() > 1e-6 {
            return Err("El importe de la suscripción cambió; vuelve a marcar el pago.".to_string());
        }
        if currency.is_none() && current["currency"].as_str() != Some(&initial_currency) {
            return Err("La moneda de la suscripción cambió; vuelve a marcar el pago.".to_string());
        }

        let service_name = current["service_name"].as_str().unwrap_or("");
        let plan_name = current["plan_name"].as_str().unwrap_or("");
        let mut description = format!("Suscripción {service_name}");
        if !plan_name.is_empty() {
            description.push_str(&format!(" - {plan_name}"));
        }
        if orig_curr_c != "PEN" {
            description.push_str(&format!(" [{orig_curr_c} {orig_amount:.2}; T.C. {rate:.4}]"));
        }

        let category = current["category"].as_str().unwrap_or("Entretenimiento");
        let tx_created = insertar_transaccion_en_conexion(
            &tx_sql,
            amount_pen,
            "egreso",
            category,
            &description,
            Some(&paid_on_c),
            &orig_curr_c,
            Some(orig_amount),
            None,
        )?;

        tx_sql
            .execute(
                "INSERT INTO subscription_payments (
                    id, subscription_id, cycle_due_date, paid_date, amount_original,
                    currency_original, amount_pen, exchange_rate, transaction_id,
                    source_message_id, created_at
                ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
                params![
                    payment_id, sub_id_owned, expected_due_c, paid_on_c, orig_amount,
                    orig_curr_c, amount_pen, rate, tx_created.id, src_msg_c, now
                ],
            )
            .map_err(|e| e.to_string())?;

        let next_due = siguiente_fecha_cobro(
            current["next_due"].as_str().unwrap_or(""),
            current["billing_interval"].as_i64().unwrap_or(1),
            current["billing_unit"].as_str().unwrap_or("month"),
            current["anchor_day"].as_i64().unwrap_or(1) as u32,
            current["anchor_is_month_end"].as_i64().unwrap_or(0) != 0,
        )?
        .format("%Y-%m-%d")
        .to_string();

        tx_sql
            .execute(
                "UPDATE subscriptions SET next_due = ?1, updated_at = ?2 WHERE id = ?3",
                params![next_due, now, sub_id_owned],
            )
            .map_err(|e| e.to_string())?;

        tx_sql.commit().map_err(|e| e.to_string())?;

        let updated_sub = obtener_suscripcion(&db_path_owned, &sub_id_owned)?;
        let conn2 = open_db(&db_path_owned).map_err(|e| e.to_string())?;
        let payment_row = conn2
            .query_row(
                "SELECT id, subscription_id, cycle_due_date, paid_date, amount_original, currency_original, amount_pen, exchange_rate, transaction_id, source_message_id, created_at
                 FROM subscription_payments WHERE id = ?1",
                params![payment_id],
                |r| {
                    Ok(json!({
                        "id": r.get::<_, String>(0)?,
                        "subscription_id": r.get::<_, String>(1)?,
                        "cycle_due_date": r.get::<_, String>(2)?,
                        "paid_date": r.get::<_, String>(3)?,
                        "amount_original": r.get::<_, f64>(4)?,
                        "currency_original": r.get::<_, String>(5)?,
                        "amount_pen": r.get::<_, f64>(6)?,
                        "exchange_rate": r.get::<_, f64>(7)?,
                        "transaction_id": r.get::<_, String>(8)?,
                        "source_message_id": r.get::<_, Option<String>>(9)?,
                        "created_at": r.get::<_, String>(10)?,
                    }))
                },
            )
            .optional()
            .map_err(|e| e.to_string())?;

        Ok(json!({
            "status": "paid",
            "payment": payment_row,
            "transaction": tx_created,
            "subscription": updated_sub,
        }))
    })
    .await
    .map_err(|e| e.to_string())?
}

pub fn suscripciones_por_notificar(db_path: &Path) -> Result<Vec<Value>, String> {
    let today = parse_iso_date(&lima_today_str())?;
    let horizon = (today + Duration::days(30)).format("%Y-%m-%d").to_string();
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let mut stmt = conn
        .prepare("SELECT * FROM subscriptions WHERE status = 'active' AND next_due <= ?1 ORDER BY next_due ASC")
        .map_err(|e| e.to_string())?;
    let rows: Vec<Value> = stmt
        .query_map(params![horizon], row_to_subscription_json)
        .map_err(|e| e.to_string())?
        .filter_map(Result::ok)
        .collect();

    let mut out = Vec::new();
    for mut row in rows {
        let next_due = row["next_due"].as_str().unwrap_or("");
        let Ok(due) = parse_iso_date(next_due) else {
            continue;
        };
        let days_until = due.signed_duration_since(today).num_days();
        let rem_days = row["reminder_days_before"].as_i64().unwrap_or(3);
        let stage = if days_until <= 0 {
            "due"
        } else if days_until <= rem_days {
            "upcoming"
        } else {
            continue;
        };
        let sub_id = row["id"].as_str().unwrap_or("");
        let already: Option<i64> = conn
            .query_row(
                "SELECT 1 FROM subscription_notifications WHERE subscription_id = ?1 AND cycle_due_date = ?2 AND stage = ?3",
                params![sub_id, next_due, stage],
                |r| r.get(0),
            )
            .optional()
            .map_err(|e| e.to_string())?;
        if already.is_none() {
            if let Some(obj) = row.as_object_mut() {
                obj.insert("notification_stage".to_string(), json!(stage));
                obj.insert("days_until_due".to_string(), json!(days_until));
            }
            out.push(row);
        }
    }
    Ok(out)
}

pub fn marcar_aviso_suscripcion_enviado(
    db_path: &Path,
    subscription_id: &str,
    cycle_due_date: &str,
    stage: &str,
) -> Result<(), String> {
    if stage != "upcoming" && stage != "due" {
        return Err("Etapa de aviso no válida.".to_string());
    }
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    conn.execute(
        "INSERT OR IGNORE INTO subscription_notifications (id, subscription_id, cycle_due_date, stage, sent_at)
         VALUES (?1, ?2, ?3, ?4, ?5)",
        params![new_short_id(16), subscription_id, cycle_due_date, stage, lima_now().to_rfc3339()],
    )
    .map_err(|e| e.to_string())?;
    Ok(())
}
