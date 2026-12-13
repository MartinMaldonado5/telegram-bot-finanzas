use reqwest::Client;
use rusqlite::{params, OptionalExtension};
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::watch;

use crate::bot::agent::{ejecutar_agente_texto, guardar_mensaje_historial, transcribir_audio_openai};
use crate::bot::tools::crear_borrador_transaccion;
use crate::config::Settings;
use crate::db::open_db;
use crate::models::CATEGORIAS_PERMITIDAS;
use crate::services::currency::CurrencyCache;
use crate::services::ledger::{insertar_transaccion_en_conexion, obtener_resumen_general};
use crate::services::subscriptions::{insert_subscription_conn, marcar_suscripcion_pagada, prepare_subscription};
use crate::services::vision::analizar_recibo_con_ia;
use crate::services::ws::WsManager;

fn split_telegram_message(text: &str, max_len: usize) -> Vec<String> {
    if text.chars().count() <= max_len {
        return vec![text.to_string()];
    }
    let mut chunks = Vec::new();
    let mut current = String::new();
    for line in text.split('\n') {
        if current.chars().count() + line.chars().count() + 1 > max_len && !current.is_empty() {
            chunks.push(current.trim_end().to_string());
            current.clear();
        }
        if !current.is_empty() {
            current.push('\n');
        }
        current.push_str(line);
    }
    if !current.is_empty() {
        chunks.push(current);
    }
    chunks
}

pub async fn enviar_mensaje_telegram(
    settings: &Settings,
    http_client: &Client,
    chat_id: i64,
    text: &str,
    reply_markup: Option<Value>,
) -> Option<Value> {
    if !settings.telegram_configured() {
        return None;
    }
    let url = format!("{}/sendMessage", settings.telegram_api_url());
    let chunks = split_telegram_message(text, 4000);
    let mut last_result = None;
    for (idx, chunk) in chunks.iter().enumerate() {
        let mut payload = json!({
            "chat_id": chat_id,
            "text": chunk,
            "parse_mode": "Markdown",
        });
        if idx == chunks.len() - 1 {
            if let Some(ref rm) = reply_markup {
                payload["reply_markup"] = rm.clone();
            }
        }
        if let Ok(res) = http_client.post(&url).json(&payload).timeout(Duration::from_secs(15)).send().await {
            if res.status().is_success() {
                if let Ok(j) = res.json::<Value>().await {
                    last_result = Some(j["result"].clone());
                    continue;
                }
            }
            if let Some(obj) = payload.as_object_mut() {
                obj.remove("parse_mode");
            }
            if let Ok(res2) = http_client.post(&url).json(&payload).timeout(Duration::from_secs(15)).send().await {
                if res2.status().is_success() {
                    if let Ok(j) = res2.json::<Value>().await {
                        last_result = Some(j["result"].clone());
                        continue;
                    }
                }
            }
        }
        return None;
    }
    last_result
}

async fn editar_mensaje_telegram(
    settings: &Settings,
    http_client: &Client,
    chat_id: i64,
    message_id: i64,
    text: &str,
    reply_markup: Option<Value>,
) {
    if !settings.telegram_configured() {
        return;
    }
    let url = format!("{}/editMessageText", settings.telegram_api_url());
    let mut payload = json!({
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "Markdown",
    });
    if let Some(rm) = reply_markup {
        payload["reply_markup"] = rm;
    }
    if let Ok(res) = http_client.post(&url).json(&payload).timeout(Duration::from_secs(15)).send().await {
        if !res.status().is_success() {
            if let Some(obj) = payload.as_object_mut() {
                obj.remove("parse_mode");
            }
            let _ = http_client.post(&url).json(&payload).timeout(Duration::from_secs(15)).send().await;
        }
    }
}

async fn editar_teclado_telegram(
    settings: &Settings,
    http_client: &Client,
    chat_id: i64,
    message_id: i64,
    reply_markup: Value,
) {
    if !settings.telegram_configured() {
        return;
    }
    let url = format!("{}/editMessageReplyMarkup", settings.telegram_api_url());
    let _ = http_client
        .post(&url)
        .json(&json!({ "chat_id": chat_id, "message_id": message_id, "reply_markup": reply_markup }))
        .timeout(Duration::from_secs(10))
        .send()
        .await;
}

async fn responder_callback(settings: &Settings, http_client: &Client, cb_id: &str, text: &str) {
    if !settings.telegram_configured() {
        return;
    }
    let url = format!("{}/answerCallbackQuery", settings.telegram_api_url());
    let _ = http_client
        .post(&url)
        .json(&json!({ "callback_query_id": cb_id, "text": text }))
        .timeout(Duration::from_secs(10))
        .send()
        .await;
}

async fn descargar_archivo_telegram(settings: &Settings, http_client: &Client, file_id: &str) -> Option<Vec<u8>> {
    let url = format!("{}/getFile", settings.telegram_api_url());
    let res = http_client.get(url).query(&[("file_id", file_id)]).timeout(Duration::from_secs(15)).send().await.ok()?;
    if !res.status().is_success() {
        return None;
    }
    let j: Value = res.json().await.ok()?;
    let file_path = j["result"]["file_path"].as_str()?;
    let dl = http_client
        .get(format!("{}/{file_path}", settings.telegram_file_url()))
        .timeout(Duration::from_secs(30))
        .send()
        .await
        .ok()?;
    if !dl.status().is_success() {
        return None;
    }
    dl.bytes().await.ok().map(|b| b.to_vec())
}

fn verificar_autorizacion_chat(settings: &Settings, chat_id: i64) -> (bool, bool) {
    if let Some(allowed) = settings.telegram_allowed_chat_id {
        return (chat_id == allowed, false);
    }
    let Ok(conn) = open_db(&settings.db_path) else {
        return (false, false);
    };
    let existing: Option<String> = conn
        .query_row("SELECT value FROM app_settings WHERE key = 'allowed_chat_id'", [], |r| r.get(0))
        .optional()
        .unwrap_or(None);
    if let Some(val) = existing {
        return (val == chat_id.to_string(), false);
    }
    let _ = conn.execute(
        "INSERT INTO app_settings (key, value) VALUES ('allowed_chat_id', ?1)",
        params![chat_id.to_string()],
    );
    (true, true)
}

fn formatear_preview_borrador(payload: &Value, duplicate_warning: &str) -> String {
    let tipo = payload["tipo"].as_str().unwrap_or("egreso");
    let tipo_txt = if tipo == "ingreso" { "💰 *Ingreso*" } else { "💸 *Egreso*" };
    let desc = payload["descripcion"].as_str().filter(|s| !s.is_empty()).unwrap_or("Sin descripción");
    let warn_block = if duplicate_warning.is_empty() {
        String::new()
    } else {
        format!("\n\n⚠️ _{duplicate_warning}_")
    };
    format!(
        "🧾 *Vista previa del movimiento*\n• Tipo: {tipo_txt}\n• Monto: *S/ {:.2}*\n• Categoría: *{}*\n• Descripción: {desc}\n• Fecha: `{}`{warn_block}\n\n¿Confirmas guardarlo en tu registro?",
        payload["monto"].as_f64().unwrap_or(0.0),
        payload["categoria"].as_str().unwrap_or("Otros"),
        payload["fecha"].as_str().unwrap_or("")
    )
}

fn construir_teclado_preview(draft_id: &str, tipo_actual: &str) -> Value {
    let otro = if tipo_actual == "egreso" { "Ingreso" } else { "Egreso" };
    json!({
        "inline_keyboard": [
            [
                {"text": "✅ Confirmar", "callback_data": format!("cb:confirm:{draft_id}")},
                {"text": "❌ Cancelar", "callback_data": format!("cb:cancel:{draft_id}")}
            ],
            [
                {"text": format!("🔄 Cambiar a {otro}"), "callback_data": format!("cb:toggle:{draft_id}")},
                {"text": "🏷️ Categoría", "callback_data": format!("cb:cats:{draft_id}")}
            ]
        ]
    })
}

fn construir_teclado_categorias(draft_id: &str) -> Value {
    let mut rows = Vec::new();
    for chunk in CATEGORIAS_PERMITIDAS.chunks(3) {
        let row: Vec<Value> = chunk
            .iter()
            .map(|c| json!({"text": c, "callback_data": format!("cb:setcat:{draft_id}:{c}")}))
            .collect();
        rows.push(row);
    }
    rows.push(vec![json!({"text": "⬅️ Volver", "callback_data": format!("cb:back:{draft_id}")})]);
    json!({ "inline_keyboard": rows })
}

#[allow(clippy::too_many_arguments)]
async fn manejar_callback_query(
    settings: &Settings,
    http_client: &Client,
    currency_cache: &CurrencyCache,
    ws_manager: &WsManager,
    cb: Value,
) {
    let cb_id = cb["id"].as_str().unwrap_or("");
    let data = cb["data"].as_str().unwrap_or("");
    let msg = &cb["message"];
    let Some(chat_id) = msg["chat"]["id"].as_i64() else {
        responder_callback(settings, http_client, cb_id, "").await;
        return;
    };
    let message_id = msg["message_id"].as_i64();
    if !data.starts_with("cb:") && !data.starts_with("sub:") {
        responder_callback(settings, http_client, cb_id, "").await;
        return;
    }
    let (auth, _) = verificar_autorizacion_chat(settings, chat_id);
    if !auth {
        responder_callback(settings, http_client, cb_id, "No autorizado").await;
        return;
    }

    if data.starts_with("sub:") {
        let parts: Vec<&str> = data.split(':').collect();
        if parts.len() == 4 && parts[1] == "create" && matches!(parts[2], "confirm" | "cancel") {
            let draft_id = parts[3];
            let outcome: Result<(&'static str, Option<Value>), &'static str> = {
                let Ok(mut conn) = open_db(&settings.db_path) else { return; };
                let Ok(tx_sql) = conn.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate) else { return; };
                let row: Option<(String, String)> = tx_sql
                    .query_row(
                        "SELECT payload_json, status FROM pending_actions WHERE id = ?1 AND chat_id = ?2 AND action_type = 'subscription_create'",
                        params![draft_id, chat_id],
                        |r| Ok((r.get(0)?, r.get(1)?)),
                    )
                    .optional()
                    .unwrap_or(None);
                match row {
                    None => Err("Vista previa de suscripción no encontrada."),
                    Some((_, status)) if status != "pending" => Err("Esta vista previa ya fue procesada."),
                    Some((_, _)) if parts[2] == "cancel" => {
                        let _ = tx_sql.execute("UPDATE pending_actions SET status = 'cancelled' WHERE id = ?1 AND status = 'pending'", params![draft_id]);
                        let _ = tx_sql.commit();
                        Ok(("cancelled", None))
                    }
                    Some((payload_str, _)) => {
                        if let Ok(input) = serde_json::from_str::<crate::models::SuscripcionInput>(&payload_str) {
                            if let Ok(prep) = prepare_subscription(&input) {
                                if let Ok(sub) = insert_subscription_conn(&tx_sql, &prep) {
                                    let _ = tx_sql.execute("UPDATE pending_actions SET status = 'confirmed' WHERE id = ?1 AND status = 'pending'", params![draft_id]);
                                    if tx_sql.commit().is_ok() {
                                        Ok(("confirmed", Some(sub)))
                                    } else {
                                        Err("No pude guardar la suscripción.")
                                    }
                                } else {
                                    Err("No pude guardar la suscripción.")
                                }
                            } else {
                                Err("No pude guardar la suscripción.")
                            }
                        } else {
                            Err("No pude guardar la suscripción.")
                        }
                    }
                }
            };
            match outcome {
                Err(msg_err) => {
                    responder_callback(settings, http_client, cb_id, msg_err).await;
                }
                Ok(("cancelled", _)) => {
                    responder_callback(settings, http_client, cb_id, "Suscripción descartada.").await;
                    if let Some(mid) = message_id {
                        editar_mensaje_telegram(settings, http_client, chat_id, mid, "❌ *Registro de suscripción cancelado.*", Some(json!({"inline_keyboard": []}))).await;
                    }
                }
                Ok((_, Some(sub))) => {
                    ws_manager.broadcast("subscriptions_updated", sub.clone()).await;
                    responder_callback(settings, http_client, cb_id, "Suscripción guardada.").await;
                    if let Some(mid) = message_id {
                        let txt = format!("✅ *Suscripción guardada*\n• {}\n• Próximo cobro: `{}`", sub["service_name"].as_str().unwrap_or(""), sub["next_due"].as_str().unwrap_or(""));
                        editar_mensaje_telegram(settings, http_client, chat_id, mid, &txt, Some(json!({"inline_keyboard": []}))).await;
                    }
                }
                _ => {}
            }
            return;
        }
        if parts.len() == 4 && parts[1] == "paid" {
            match marcar_suscripcion_pagada(
                &settings.db_path,
                http_client,
                currency_cache,
                parts[2],
                None,
                None,
                None,
                Some(parts[3].to_string()),
                None,
            )
            .await
            {
                Ok(res) => {
                    if res["status"].as_str() == Some("already_paid") {
                        responder_callback(settings, http_client, cb_id, "Ese ciclo ya estaba registrado; no se duplicó el egreso.").await;
                        return;
                    }
                    ws_manager.broadcast("transactions_updated", res["transaction"].clone()).await;
                    ws_manager.broadcast("subscriptions_updated", res["subscription"].clone()).await;
                    responder_callback(settings, http_client, cb_id, "Pago y egreso registrados.").await;
                    if let Some(mid) = message_id {
                        let txt = format!(
                            "✅ *Pago registrado*\n• {}: S/ {:.2}\n• Próxima fecha: `{}`",
                            res["subscription"]["service_name"].as_str().unwrap_or(""),
                            res["transaction"]["monto"].as_f64().unwrap_or(0.0),
                            res["subscription"]["next_due"].as_str().unwrap_or("")
                        );
                        editar_mensaje_telegram(settings, http_client, chat_id, mid, &txt, Some(json!({"inline_keyboard": []}))).await;
                    }
                }
                Err(e) => {
                    responder_callback(settings, http_client, cb_id, &e.chars().take(180).collect::<String>()).await;
                }
            }
        }
        return;
    }

    let parts: Vec<&str> = data.splitn(4, ':').collect();
    let action = parts.get(1).copied().unwrap_or("");
    let draft_id = parts.get(2).copied().unwrap_or("");

    match action {
        "confirm" => {
            let outcome: Result<crate::models::TransactionResponse, String> = {
                let Ok(mut conn) = open_db(&settings.db_path) else { return; };
                let Ok(tx_sql) = conn.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate) else { return; };
                let row: Option<(String, Option<String>, String)> = tx_sql
                    .query_row(
                        "SELECT payload_json, media_hash, status FROM pending_actions WHERE id = ?1 AND chat_id = ?2 AND action_type = 'transaction'",
                        params![draft_id, chat_id],
                        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
                    )
                    .optional()
                    .unwrap_or(None);
                match row {
                    None => Err("Vista previa no encontrada.".to_string()),
                    Some((_, _, status)) if status != "pending" => Err(format!("Ya procesado ({status}).")),
                    Some((payload_str, media_hash, _)) => {
                        let payload: Value = serde_json::from_str(&payload_str).unwrap_or(json!({}));
                        match insertar_transaccion_en_conexion(
                            &tx_sql,
                            payload["monto"].as_f64().unwrap_or(0.0),
                            payload["tipo"].as_str().unwrap_or("egreso"),
                            payload["categoria"].as_str().unwrap_or("Otros"),
                            payload["descripcion"].as_str().unwrap_or(""),
                            payload["fecha"].as_str(),
                            payload["moneda_original"].as_str().unwrap_or("PEN"),
                            payload["monto_original"].as_f64(),
                            media_hash.as_deref(),
                        ) {
                            Ok(tx) => {
                                let upd = tx_sql
                                    .execute("UPDATE pending_actions SET status = 'confirmed' WHERE id = ?1 AND status = 'pending'", params![draft_id])
                                    .unwrap_or(0);
                                if upd != 1 || tx_sql.commit().is_err() {
                                    Err("Esta vista previa ya fue procesada.".to_string())
                                } else {
                                    Ok(tx)
                                }
                            }
                            Err(_) => Err("No pude guardar el movimiento.".to_string()),
                        }
                    }
                }
            };
            let tx = match outcome {
                Ok(t) => t,
                Err(msg_err) => {
                    responder_callback(settings, http_client, cb_id, &msg_err).await;
                    return;
                }
            };
            ws_manager.broadcast("transactions_updated", serde_json::to_value(&tx).unwrap_or(json!({}))).await;
            let balance = obtener_resumen_general(&settings.db_path)
                .ok()
                .and_then(|r| r["balance_neto"].as_f64())
                .unwrap_or(0.0);
            let emoji = if tx.tipo == "ingreso" { "💰" } else { "💸" };
            let txt = format!(
                "✅ *Movimiento guardado*\n• {emoji} *{}*: *S/ {:.2}* ({})\n• {} | `{}`\n\n💼 Balance neto actual: *S/ {:.2}*",
                tx.tipo,
                tx.monto,
                tx.categoria,
                if tx.descripcion.is_empty() { "Sin descripción" } else { &tx.descripcion },
                tx.fecha,
                balance
            );
            responder_callback(settings, http_client, cb_id, "Guardado").await;
            if let Some(mid) = message_id {
                editar_mensaje_telegram(settings, http_client, chat_id, mid, &txt, Some(json!({"inline_keyboard": []}))).await;
            }
            guardar_mensaje_historial(&settings.db_path, chat_id, "assistant", &format!("Confirmado {} S/ {:.2} ({})", tx.tipo, tx.monto, tx.categoria));
        }
        "cancel" => {
            {
                let Ok(mut conn) = open_db(&settings.db_path) else { return; };
                let Ok(tx_sql) = conn.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate) else { return; };
                let _ = tx_sql.execute("UPDATE pending_actions SET status = 'cancelled' WHERE id = ?1 AND chat_id = ?2 AND status = 'pending'", params![draft_id, chat_id]);
                let _ = tx_sql.commit();
            }
            responder_callback(settings, http_client, cb_id, "Cancelado").await;
            if let Some(mid) = message_id {
                editar_mensaje_telegram(settings, http_client, chat_id, mid, "❌ *Registro cancelado.*", Some(json!({"inline_keyboard": []}))).await;
            }
        }
        "toggle" | "setcat" => {
            let updated: Option<(Value, String)> = {
                let Ok(mut conn) = open_db(&settings.db_path) else { return; };
                let Ok(tx_sql) = conn.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate) else { return; };
                let row: Option<(String, String, String)> = tx_sql
                    .query_row(
                        "SELECT payload_json, duplicate_warning, status FROM pending_actions WHERE id = ?1 AND chat_id = ?2 AND action_type = 'transaction'",
                        params![draft_id, chat_id],
                        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
                    )
                    .optional()
                    .unwrap_or(None);
                match row {
                    Some((p_str, warn, status)) if status == "pending" => {
                        let mut payload: Value = serde_json::from_str(&p_str).unwrap_or(json!({}));
                        if action == "toggle" {
                            let next_tipo = if payload["tipo"].as_str() == Some("egreso") { "ingreso" } else { "egreso" };
                            payload["tipo"] = json!(next_tipo);
                        } else if let Some(&new_cat) = parts.get(3) {
                            if CATEGORIAS_PERMITIDAS.contains(&new_cat) {
                                payload["categoria"] = json!(new_cat);
                            }
                        }
                        let _ = tx_sql.execute("UPDATE pending_actions SET payload_json = ?1 WHERE id = ?2 AND status = 'pending'", params![payload.to_string(), draft_id]);
                        let _ = tx_sql.commit();
                        Some((payload, warn))
                    }
                    _ => None,
                }
            };
            let Some((payload, warn)) = updated else { return; };
            let tipo_now = payload["tipo"].as_str().unwrap_or("egreso");
            let cb_txt = if action == "toggle" {
                format!("Cambiado a {tipo_now}")
            } else {
                format!("Categoría: {}", payload["categoria"].as_str().unwrap_or("Otros"))
            };
            responder_callback(settings, http_client, cb_id, &cb_txt).await;
            if let Some(mid) = message_id {
                editar_mensaje_telegram(settings, http_client, chat_id, mid, &formatear_preview_borrador(&payload, &warn), Some(construir_teclado_preview(draft_id, tipo_now))).await;
            }
        }
        "cats" | "back" => {
            let payload_opt: Option<Value> = {
                let Ok(conn) = open_db(&settings.db_path) else { return; };
                let row: Option<(String, String)> = conn
                    .query_row("SELECT payload_json, status FROM pending_actions WHERE id = ?1 AND chat_id = ?2", params![draft_id, chat_id], |r| Ok((r.get(0)?, r.get(1)?)))
                    .optional()
                    .unwrap_or(None);
                match row {
                    Some((p_str, status)) if status == "pending" => Some(serde_json::from_str(&p_str).unwrap_or(json!({}))),
                    _ => None,
                }
            };
            let Some(payload) = payload_opt else { return; };
            responder_callback(settings, http_client, cb_id, "").await;
            if let Some(mid) = message_id {
                let kb = if action == "cats" {
                    construir_teclado_categorias(draft_id)
                } else {
                    construir_teclado_preview(draft_id, payload["tipo"].as_str().unwrap_or("egreso"))
                };
                editar_teclado_telegram(settings, http_client, chat_id, mid, kb).await;
            }
        }
        _ => responder_callback(settings, http_client, cb_id, "").await,
    }
}

async fn manejar_mensaje_telegram(
    settings: &Settings,
    http_client: &Client,
    currency_cache: &CurrencyCache,
    ws_manager: &WsManager,
    msg: Value,
) {
    let Some(chat_id) = msg["chat"]["id"].as_i64() else { return; };
    let (auth, recien) = verificar_autorizacion_chat(settings, chat_id);
    if !auth {
        enviar_mensaje_telegram(settings, http_client, chat_id, "⛔ Este bot funciona en modo personal local y ya está vinculado a otra cuenta.", None).await;
        return;
    }
    if recien {
        enviar_mensaje_telegram(settings, http_client, chat_id, &format!("🔓 *Chat autorizado en modo local*\nTu `chat_id` es `{chat_id}`."), None).await;
    }

    let raw_text = msg["text"].as_str().unwrap_or("").trim().to_string();
    let has_media = msg.get("photo").is_some() || msg.get("document").is_some() || msg.get("voice").is_some();
    if !raw_text.is_empty() && !has_media {
        let cmd = raw_text.split_whitespace().next().unwrap_or("").to_lowercase();
        if matches!(cmd.as_str(), "/start" | "/ayuda" | "/help") {
            enviar_mensaje_telegram(
                settings,
                http_client,
                chat_id,
                "👋 *Bot de Finanzas Local (Rust + SQLite)*\n\n• Mándame una *captura* o *PDF* y te mostraré una vista previa con botones antes de guardar.\n• Escríbeme o mándame un audio, ej. _'almuerzo 25 soles'_.\n• Atajo rápido: `/balance` para ver tu saldo al instante.",
                None,
            ).await;
            return;
        }
        if cmd == "/balance" {
            if let Ok(r) = obtener_resumen_general(&settings.db_path) {
                let txt = format!(
                    "💼 *Resumen actual*\n• Ingresos: *S/ {:.2}*\n• Egresos: *S/ {:.2}*\n• Balance Neto: *S/ {:.2}*",
                    r["total_ingresos"].as_f64().unwrap_or(0.0),
                    r["total_egresos"].as_f64().unwrap_or(0.0),
                    r["balance_neto"].as_f64().unwrap_or(0.0),
                );
                enviar_mensaje_telegram(settings, http_client, chat_id, &txt, None).await;
            }
            return;
        }
    }

    let src_msg_id = msg["message_id"].as_i64().map(|id| id.to_string());

    if let Some(photos) = msg["photo"].as_array() {
        let st = enviar_mensaje_telegram(settings, http_client, chat_id, "📸 _Analizando captura..._", None).await;
        let status_mid = st.as_ref().and_then(|v| v["message_id"].as_i64());
        let file_id = if photos.len() >= 2 { photos[photos.len() - 2]["file_id"].as_str() } else { photos.last().and_then(|p| p["file_id"].as_str()) }.unwrap_or("");
        let Some(bytes) = descargar_archivo_telegram(settings, http_client, file_id).await else {
            if let Some(mid) = status_mid {
                editar_mensaje_telegram(settings, http_client, chat_id, mid, "⚠️ No pude descargar la imagen de Telegram.", Some(json!({"inline_keyboard": []}))).await;
            }
            return;
        };
        let caption = msg["caption"].as_str().unwrap_or("");
        match analizar_recibo_con_ia(settings, http_client, currency_cache, &bytes, "image/jpeg", caption, None).await {
            Ok(ext) => {
                if let Ok(draft) = crear_borrador_transaccion(
                    &settings.db_path,
                    chat_id,
                    ext["monto"].as_f64().unwrap_or(0.0),
                    ext["tipo"].as_str().unwrap_or("egreso"),
                    ext["categoria"].as_str().unwrap_or("Otros"),
                    ext["descripcion"].as_str().unwrap_or(""),
                    ext["fecha"].as_str(),
                    ext["moneda_original"].as_str().unwrap_or("PEN"),
                    ext["monto_original"].as_f64(),
                    ext["media_hash"].as_str(),
                    ext["duplicate_warning"].as_str().unwrap_or(""),
                    src_msg_id.as_deref(),
                    ext["media_hash"].as_str(),
                ) {
                    guardar_mensaje_historial(&settings.db_path, chat_id, "user", &format!("[Captura] {caption}").trim());
                    let text = formatear_preview_borrador(&draft["payload"], draft["duplicate_warning"].as_str().unwrap_or(""));
                    let kb = construir_teclado_preview(draft["id"].as_str().unwrap_or(""), draft["payload"]["tipo"].as_str().unwrap_or("egreso"));
                    if let Some(mid) = status_mid {
                        editar_mensaje_telegram(settings, http_client, chat_id, mid, &text, Some(kb)).await;
                    } else {
                        enviar_mensaje_telegram(settings, http_client, chat_id, &text, Some(kb)).await;
                    }
                }
            }
            Err(_) => {
                if let Some(mid) = status_mid {
                    editar_mensaje_telegram(settings, http_client, chat_id, mid, "⚠️ No pude analizar la captura. Intenta con otra imagen más clara.", Some(json!({"inline_keyboard": []}))).await;
                }
            }
        }
        return;
    }

    if let Some(doc) = msg.get("document") {
        let fname = doc["file_name"].as_str().unwrap_or("comprobante.pdf");
        let mime = doc["mime_type"].as_str().unwrap_or("").to_lowercase();
        if mime != "application/pdf" && !fname.to_lowercase().ends_with(".pdf") {
            enviar_mensaje_telegram(settings, http_client, chat_id, "📄 Por ahora solo proceso documentos PDF o imágenes.", None).await;
            return;
        }
        let st = enviar_mensaje_telegram(settings, http_client, chat_id, "📄 _Analizando el documento PDF..._", None).await;
        let status_mid = st.as_ref().and_then(|v| v["message_id"].as_i64());
        let Some(bytes) = descargar_archivo_telegram(settings, http_client, doc["file_id"].as_str().unwrap_or("")).await else {
            if let Some(mid) = status_mid {
                editar_mensaje_telegram(settings, http_client, chat_id, mid, "⚠️ No pude descargar el PDF.", Some(json!({"inline_keyboard": []}))).await;
            }
            return;
        };
        match analizar_recibo_con_ia(settings, http_client, currency_cache, &bytes, "application/pdf", msg["caption"].as_str().unwrap_or(""), Some(fname)).await {
            Ok(ext) => {
                if let Ok(draft) = crear_borrador_transaccion(
                    &settings.db_path,
                    chat_id,
                    ext["monto"].as_f64().unwrap_or(0.0),
                    ext["tipo"].as_str().unwrap_or("egreso"),
                    ext["categoria"].as_str().unwrap_or("Otros"),
                    ext["descripcion"].as_str().unwrap_or(""),
                    ext["fecha"].as_str(),
                    ext["moneda_original"].as_str().unwrap_or("PEN"),
                    ext["monto_original"].as_f64(),
                    ext["media_hash"].as_str(),
                    ext["duplicate_warning"].as_str().unwrap_or(""),
                    src_msg_id.as_deref(),
                    ext["media_hash"].as_str(),
                ) {
                    guardar_mensaje_historial(&settings.db_path, chat_id, "user", &format!("[PDF: {fname}]"));
                    let text = formatear_preview_borrador(&draft["payload"], draft["duplicate_warning"].as_str().unwrap_or(""));
                    let kb = construir_teclado_preview(draft["id"].as_str().unwrap_or(""), draft["payload"]["tipo"].as_str().unwrap_or("egreso"));
                    if let Some(mid) = status_mid {
                        editar_mensaje_telegram(settings, http_client, chat_id, mid, &text, Some(kb)).await;
                    } else {
                        enviar_mensaje_telegram(settings, http_client, chat_id, &text, Some(kb)).await;
                    }
                }
            }
            Err(_) => {
                if let Some(mid) = status_mid {
                    editar_mensaje_telegram(settings, http_client, chat_id, mid, "⚠️ No pude procesar el PDF.", Some(json!({"inline_keyboard": []}))).await;
                }
            }
        }
        return;
    }

    let mut texto_usuario = raw_text;
    let mut prefix_voz = String::new();
    let mut status_mid: Option<i64> = None;
    if let Some(voice) = msg.get("voice") {
        let st = enviar_mensaje_telegram(settings, http_client, chat_id, "🎙️ _Escuchando nota de voz..._", None).await;
        status_mid = st.as_ref().and_then(|v| v["message_id"].as_i64());
        let Some(audio_bytes) = descargar_archivo_telegram(settings, http_client, voice["file_id"].as_str().unwrap_or("")).await else {
            return;
        };
        match transcribir_audio_openai(settings, http_client, audio_bytes, voice["mime_type"].as_str().unwrap_or("audio/ogg")).await {
            Ok(txt) if !txt.is_empty() => {
                prefix_voz = format!("🎙️ *Entendí:* \"{txt}\"\n\n");
                texto_usuario = txt;
            }
            _ => {
                if let Some(mid) = status_mid {
                    editar_mensaje_telegram(settings, http_client, chat_id, mid, "🎙️ No logré entender el audio.", Some(json!({"inline_keyboard": []}))).await;
                }
                return;
            }
        }
    } else if !texto_usuario.is_empty() {
        let st = enviar_mensaje_telegram(settings, http_client, chat_id, "💭 _Procesando..._", None).await;
        status_mid = st.as_ref().and_then(|v| v["message_id"].as_i64());
    }

    if texto_usuario.is_empty() {
        enviar_mensaje_telegram(settings, http_client, chat_id, "Envíame un texto, nota de voz, foto/captura o PDF.", None).await;
        return;
    }

    match ejecutar_agente_texto(
        settings,
        http_client,
        currency_cache,
        ws_manager,
        chat_id,
        &texto_usuario,
        src_msg_id.as_deref(),
    )
    .await
    {
        Ok((reply, drafts, suppress)) => {
            if suppress && drafts.is_empty() {
                if let Some(mid) = status_mid {
                    editar_mensaje_telegram(settings, http_client, chat_id, mid, "ℹ️ Esta solicitud ya tiene una vista previa; no se creó otra.", Some(json!({"inline_keyboard": []}))).await;
                }
                return;
            }
            guardar_mensaje_historial(&settings.db_path, chat_id, "user", &texto_usuario);
            if !drafts.is_empty() {
                for (i, d) in drafts.iter().enumerate() {
                    let mid = if i == 0 { status_mid } else { None };
                    if d["kind"].as_str() == Some("subscription") {
                        let p = &d["payload"];
                        let text = format!(
                            "🧾 *Vista previa de suscripción*\n• Servicio: *{}*\n• Importe: *{} {:.2}*\n• Próximo cobro: `{}`\n\nNo se realizará ningún cargo automático. ¿La guardo?",
                            p["service_name"].as_str().unwrap_or(""),
                            p["currency"].as_str().unwrap_or("PEN"),
                            p["amount"].as_f64().unwrap_or(0.0),
                            p["next_due"].as_str().unwrap_or("")
                        );
                        let did = d["id"].as_str().unwrap_or("");
                        let kb = json!({"inline_keyboard": [[{"text": "✅ Confirmar suscripción", "callback_data": format!("sub:create:confirm:{did}")}, {"text": "❌ Cancelar", "callback_data": format!("sub:create:cancel:{did}")}]]});
                        if let Some(m) = mid {
                            editar_mensaje_telegram(settings, http_client, chat_id, m, &text, Some(kb)).await;
                        } else {
                            enviar_mensaje_telegram(settings, http_client, chat_id, &text, Some(kb)).await;
                        }
                    } else {
                        let pfx = if i == 0 { prefix_voz.as_str() } else { "" };
                        let text = format!("{pfx}{}", formatear_preview_borrador(&d["payload"], d["duplicate_warning"].as_str().unwrap_or("")));
                        let kb = construir_teclado_preview(d["id"].as_str().unwrap_or(""), d["payload"]["tipo"].as_str().unwrap_or("egreso"));
                        if let Some(m) = mid {
                            editar_mensaje_telegram(settings, http_client, chat_id, m, &text, Some(kb)).await;
                        } else {
                            enviar_mensaje_telegram(settings, http_client, chat_id, &text, Some(kb)).await;
                        }
                    }
                }
                guardar_mensaje_historial(&settings.db_path, chat_id, "assistant", &format!("Vista previa enviada ({} acción/acciones).", drafts.len()));
            } else {
                let body = if reply.is_empty() { "Listo." } else { &reply };
                guardar_mensaje_historial(&settings.db_path, chat_id, "assistant", body);
                let final_msg = format!("{prefix_voz}{body}");
                if let Some(mid) = status_mid {
                    editar_mensaje_telegram(settings, http_client, chat_id, mid, &final_msg, Some(json!({"inline_keyboard": []}))).await;
                } else {
                    enviar_mensaje_telegram(settings, http_client, chat_id, &final_msg, None).await;
                }
            }
        }
        Err(_) => {
            if let Some(mid) = status_mid {
                editar_mensaje_telegram(settings, http_client, chat_id, mid, "⚠️ Ocurrió un error al procesar tu mensaje. Intenta de nuevo en unos segundos.", Some(json!({"inline_keyboard": []}))).await;
            }
        }
    }
}

pub async fn run_telegram_polling(
    settings: Settings,
    http_client: Client,
    currency_cache: Arc<CurrencyCache>,
    ws_manager: WsManager,
    mut stop_rx: watch::Receiver<bool>,
) {
    if !settings.telegram_configured() {
        tracing::warn!("Polling de Telegram omitido: falta TELEGRAM_BOT_TOKEN en .env");
        return;
    }
    let _ = http_client
        .post(format!("{}/deleteWebhook", settings.telegram_api_url()))
        .json(&json!({"drop_pending_updates": false}))
        .timeout(Duration::from_secs(10))
        .send()
        .await;

    tracing::info!("Telegram Long Polling iniciado (Rust).");
    let mut offset: i64 = 0;

    loop {
        if *stop_rx.borrow() {
            break;
        }
        let req = http_client
            .get(format!("{}/getUpdates", settings.telegram_api_url()))
            .query(&[
                ("offset", offset.to_string()),
                ("timeout", "25".to_string()),
                ("allowed_updates", "[\"message\",\"callback_query\"]".to_string()),
            ])
            .timeout(Duration::from_secs(35))
            .send();

        tokio::select! {
            _ = stop_rx.changed() => {
                if *stop_rx.borrow() {
                    break;
                }
            }
            resp = req => {
                match resp {
                    Ok(r) if r.status().is_success() => {
                        if let Ok(j) = r.json::<Value>().await {
                            if let Some(updates) = j["result"].as_array() {
                                for upd in updates {
                                    if let Some(uid) = upd["update_id"].as_i64() {
                                        offset = offset.max(uid + 1);
                                    }
                                    let s = settings.clone();
                                    let hc = http_client.clone();
                                    let cc = currency_cache.clone();
                                    let wm = ws_manager.clone();
                                    if upd.get("callback_query").is_some() {
                                        let cb = upd["callback_query"].clone();
                                        tokio::spawn(async move {
                                            manejar_callback_query(&s, &hc, &cc, &wm, cb).await;
                                        });
                                    } else if upd.get("message").is_some() {
                                        let m = upd["message"].clone();
                                        tokio::spawn(async move {
                                            manejar_mensaje_telegram(&s, &hc, &cc, &wm, m).await;
                                        });
                                    }
                                }
                            }
                        }
                    }
                    _ => {
                        tokio::time::sleep(Duration::from_secs(3)).await;
                    }
                }
            }
        }
    }
    tracing::info!("Telegram Long Polling detenido (Rust).");
}
