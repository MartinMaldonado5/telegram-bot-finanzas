use reqwest::Client;
use rusqlite::{params, OptionalExtension};
use serde_json::{json, Value};
use std::path::Path;
use std::time::Duration;
use tokio::sync::watch;

use crate::bot::telegram::enviar_mensaje_telegram;
use crate::config::{lima_today_str, Settings};
use crate::db::open_db;
use crate::models::parse_iso_date;
use crate::services::subscriptions::{marcar_aviso_suscripcion_enviado, suscripciones_por_notificar};

fn obtener_chat_id_autorizado(settings: &Settings) -> Option<i64> {
    if let Some(id) = settings.telegram_allowed_chat_id {
        return Some(id);
    }
    let conn = open_db(&settings.db_path).ok()?;
    let val: Option<String> = conn
        .query_row("SELECT value FROM app_settings WHERE key = 'allowed_chat_id'", [], |r| r.get(0))
        .optional()
        .ok()?;
    val.and_then(|s| s.parse::<i64>().ok())
}

fn obtener_recordatorios_vencidos(db_path: &Path, fecha_hoy: &str) -> Vec<(String, String, String, String)> {
    let Ok(conn) = open_db(db_path) else {
        return Vec::new();
    };
    let Ok(mut stmt) = conn.prepare(
        "SELECT id, titulo, fecha, descripcion FROM reminders WHERE activo = 1 AND notificado = 0 AND fecha <= ?1 ORDER BY fecha ASC",
    ) else {
        return Vec::new();
    };
    let Ok(rows) = stmt.query_map(params![fecha_hoy], |r| {
        Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
    }) else {
        return Vec::new();
    };
    rows.filter_map(Result::ok).collect()
}

pub async fn verificar_y_enviar_recordatorios(settings: &Settings, http_client: &Client) -> usize {
    let Some(chat_id) = obtener_chat_id_autorizado(settings) else {
        return 0;
    };
    let hoy = lima_today_str();
    let mut enviados = 0;

    for (id, titulo, fecha, desc) in obtener_recordatorios_vencidos(&settings.db_path, &hoy) {
        let detalle = if desc.trim().is_empty() {
            String::new()
        } else {
            format!("\n📝 {desc}")
        };
        let msg = format!(
            "⏰ *Recordatorio de pago*\n• *{titulo}*\n• Fecha programada: `{fecha}`{detalle}"
        );
        if enviar_mensaje_telegram(settings, http_client, chat_id, &msg, None).await.is_some() {
            if let Ok(conn) = open_db(&settings.db_path) {
                let _ = conn.execute("UPDATE reminders SET notificado = 1 WHERE id = ?1", params![id]);
            }
            enviados += 1;
        }
    }

    if let Ok(subs) = suscripciones_por_notificar(&settings.db_path) {
        for sub in subs {
            let days_until = sub["days_until_due"].as_i64().unwrap_or(0);
            let timing = if sub["notification_stage"].as_str() == Some("upcoming") {
                format!("en {days_until} día/s")
            } else if days_until == 0 {
                "hoy".to_string()
            } else {
                format!("venció hace {} día/s", days_until.abs())
            };
            let plan = sub["plan_name"]
                .as_str()
                .filter(|s| !s.is_empty())
                .map(|p| format!(" · {p}"))
                .unwrap_or_default();
            let sub_id = sub["id"].as_str().unwrap_or("");
            let next_due = sub["next_due"].as_str().unwrap_or("");
            let msg = format!(
                "🔔 *Suscripción: {}{}*\n• Cobro: {} {:.2}\n• Fecha: `{}` ({})\n\nPulsa *Ya pagué* cuando se haya realizado el cobro.",
                sub["service_name"].as_str().unwrap_or(""),
                plan,
                sub["currency"].as_str().unwrap_or("PEN"),
                sub["amount"].as_f64().unwrap_or(0.0),
                next_due,
                timing
            );
            let markup: Value = json!({
                "inline_keyboard": [[{
                    "text": "✅ Ya pagué",
                    "callback_data": format!("sub:paid:{sub_id}:{next_due}")
                }]]
            });
            if enviar_mensaje_telegram(settings, http_client, chat_id, &msg, Some(markup))
                .await
                .is_some()
            {
                let stage = sub["notification_stage"].as_str().unwrap_or("due");
                let _ = marcar_aviso_suscripcion_enviado(&settings.db_path, sub_id, next_due, stage);
                enviados += 1;
            }
        }
    }

    let _ = parse_iso_date(&hoy);
    enviados
}

pub async fn run_reminder_scheduler(
    settings: Settings,
    http_client: Client,
    mut stop_rx: watch::Receiver<bool>,
) {
    tracing::info!("Scheduler local de recordatorios iniciado (Rust).");
    loop {
        if *stop_rx.borrow() {
            break;
        }
        let _ = verificar_y_enviar_recordatorios(&settings, &http_client).await;
        tokio::select! {
            _ = tokio::time::sleep(Duration::from_secs(60)) => {},
            _ = stop_rx.changed() => {
                if *stop_rx.borrow() {
                    break;
                }
            }
        }
    }
    tracing::info!("Scheduler local de recordatorios detenido (Rust).");
}
