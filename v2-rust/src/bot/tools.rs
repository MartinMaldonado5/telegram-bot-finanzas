use chrono::Duration;
use reqwest::Client;
use rusqlite::{params, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::Path;

use crate::config::{lima_now, lima_today_str, Settings};
use crate::db::open_db;
use crate::models::{parse_iso_date, SuscripcionInput};
use crate::services::currency::{consultar_tipo_cambio, CurrencyCache};
use crate::services::ledger::{
    buscar_duplicado_reciente, buscar_transacciones_db, new_short_id, normalizar_categoria,
    obtener_resumen_general,
};
use crate::services::subscriptions::{
    cambiar_estado_suscripcion, listar_suscripciones, marcar_suscripcion_pagada,
    prepare_subscription, resumen_suscripciones,
};
use crate::services::ws::WsManager;

fn sha256_str(s: &str) -> String {
    let mut h = Sha256::new();
    h.update(s.as_bytes());
    hex::encode(h.finalize())
}

pub fn subscription_action_key(service_name: &str, plan_name: &str) -> String {
    sha256_str(&format!(
        "{}\x1f{}",
        service_name.trim().to_lowercase(),
        plan_name.trim().to_lowercase()
    ))
}

pub fn transaction_action_key(
    tipo: &str,
    monto: f64,
    categoria: &str,
    descripcion: &str,
    fecha: &str,
) -> String {
    sha256_str(&format!(
        "{}\x1f{:.2}\x1f{}\x1f{}\x1f{}",
        tipo.trim().to_lowercase(),
        (monto * 100.0).round() / 100.0,
        categoria.trim().to_lowercase(),
        descripcion.trim().to_lowercase(),
        fecha.trim()
    ))
}

#[allow(clippy::too_many_arguments)]
pub fn crear_borrador_transaccion(
    db_path: &Path,
    chat_id: i64,
    monto: f64,
    tipo: &str,
    categoria: &str,
    descripcion: &str,
    fecha: Option<&str>,
    moneda_original: &str,
    monto_original: Option<f64>,
    media_hash: Option<&str>,
    duplicate_warning: &str,
    source_message_id: Option<&str>,
    source_action_key: Option<&str>,
) -> Result<Value, String> {
    let tipo_clean = tipo.trim().to_lowercase();
    let cat_clean = normalizar_categoria(categoria, &tipo_clean);
    let fecha_str = fecha
        .filter(|s| !s.trim().is_empty())
        .map(|s| s.trim().to_string())
        .unwrap_or_else(lima_today_str);
    let monto_r = (monto * 100.0).round() / 100.0;
    let payload = json!({
        "monto": monto_r,
        "tipo": tipo_clean,
        "categoria": cat_clean,
        "descripcion": descripcion.trim(),
        "fecha": fecha_str,
        "moneda_original": moneda_original.trim().to_uppercase(),
        "monto_original": monto_original.unwrap_or(monto_r),
    });

    let mut conn = open_db(db_path).map_err(|e| e.to_string())?;
    let tx_sql = conn
        .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
        .map_err(|e| e.to_string())?;

    if let (Some(src_id), Some(act_key)) = (source_message_id, source_action_key) {
        let existing: Option<(String, String, Option<String>, String, String)> = tx_sql
            .query_row(
                "SELECT id, payload_json, media_hash, duplicate_warning, status
                 FROM pending_actions
                 WHERE chat_id = ?1 AND action_type = 'transaction'
                   AND source_message_id = ?2 AND source_action_key = ?3",
                params![chat_id, src_id, act_key],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
            )
            .optional()
            .map_err(|e| e.to_string())?;
        if let Some(ex) = existing {
            tx_sql.commit().map_err(|e| e.to_string())?;
            let p_val: Value = serde_json::from_str(&ex.1).unwrap_or(json!({}));
            return Ok(json!({
                "id": ex.0,
                "chat_id": chat_id,
                "kind": "transaction",
                "payload": p_val,
                "media_hash": ex.2,
                "duplicate_warning": ex.3,
                "status": ex.4,
                "already_exists": true,
            }));
        }
    }

    let draft_id = new_short_id(12);
    let now_iso = lima_now().to_rfc3339();
    tx_sql
        .execute(
            "INSERT INTO pending_actions
                (id, chat_id, action_type, payload_json, media_hash, duplicate_warning, status, created_at, source_message_id, source_action_key)
             VALUES (?1, ?2, 'transaction', ?3, ?4, ?5, 'pending', ?6, ?7, ?8)",
            params![
                draft_id,
                chat_id,
                payload.to_string(),
                media_hash,
                duplicate_warning,
                now_iso,
                source_message_id,
                source_action_key,
            ],
        )
        .map_err(|e| e.to_string())?;
    tx_sql.commit().map_err(|e| e.to_string())?;

    Ok(json!({
        "id": draft_id,
        "chat_id": chat_id,
        "kind": "transaction",
        "payload": payload,
        "media_hash": media_hash,
        "duplicate_warning": duplicate_warning,
        "status": "pending",
    }))
}

pub fn openai_tool_definitions() -> Value {
    json!([
        {"type":"function","function":{"name":"proponer_transaccion","description":"Prepara una vista previa de transacción (ingreso o egreso) para confirmar en Telegram.","parameters":{"type":"object","properties":{"monto":{"type":"number"},"tipo":{"type":"string","enum":["ingreso","egreso"]},"categoria":{"type":"string"},"descripcion":{"type":"string"},"fecha":{"type":"string"},"moneda":{"type":"string"}},"required":["monto","tipo","categoria"]}}},
        {"type":"function","function":{"name":"consultar_balance_actual","description":"Consulta ingresos, egresos y balance neto actual.","parameters":{"type":"object","properties":{}}}},
        {"type":"function","function":{"name":"listar_movimientos_recientes","description":"Lista las transacciones recientes registradas.","parameters":{"type":"object","properties":{"limite":{"type":"integer"}}}}},
        {"type":"function","function":{"name":"buscar_transaccion_extrema","description":"Encuentra la transacción mayor o menor según tipo.","parameters":{"type":"object","properties":{"tipo":{"type":"string"},"orden":{"type":"string"}}}}},
        {"type":"function","function":{"name":"obtener_resumen_por_categorias","description":"Desglose por categoría.","parameters":{"type":"object","properties":{}}}},
        {"type":"function","function":{"name":"ejecutar_consulta_financiera","description":"Búsqueda filtrada de transacciones.","parameters":{"type":"object","properties":{"fecha_inicio":{"type":"string"},"fecha_fin":{"type":"string"},"tipo":{"type":"string"},"categoria":{"type":"string"},"texto_buscar":{"type":"string"},"monto_minimo":{"type":"number"},"monto_maximo":{"type":"number"}}}}},
        {"type":"function","function":{"name":"registrar_deuda","description":"Registra deuda entre personas ('debo' o 'me_deben').","parameters":{"type":"object","properties":{"persona":{"type":"string"},"monto":{"type":"number"},"tipo":{"type":"string"},"descripcion":{"type":"string"}},"required":["persona","monto","tipo"]}}},
        {"type":"function","function":{"name":"listar_deudas","description":"Lista deudas activas.","parameters":{"type":"object","properties":{}}}},
        {"type":"function","function":{"name":"registrar_recordatorio","description":"Programa recordatorio con fecha YYYY-MM-DD.","parameters":{"type":"object","properties":{"titulo":{"type":"string"},"fecha":{"type":"string"},"descripcion":{"type":"string"}},"required":["titulo","fecha"]}}},
        {"type":"function","function":{"name":"listar_recordatorios","description":"Lista recordatorios pendientes.","parameters":{"type":"object","properties":{}}}},
        {"type":"function","function":{"name":"calcular_fecha_relativa","description":"Calcula fecha YYYY-MM-DD sumando o restando días a hoy en Lima.","parameters":{"type":"object","properties":{"dias_diferencia":{"type":"integer"}}}}},
        {"type":"function","function":{"name":"obtener_tipo_cambio","description":"Consulta tipo de cambio entre monedas.","parameters":{"type":"object","properties":{"moneda_origen":{"type":"string"},"moneda_destino":{"type":"string"},"fecha":{"type":"string"}}}}},
        {"type":"function","function":{"name":"guardar_dato_perfil","description":"Guarda preferencia del usuario.","parameters":{"type":"object","properties":{"clave":{"type":"string"},"valor":{"type":"string"}},"required":["clave","valor"]}}},
        {"type":"function","function":{"name":"obtener_datos_perfil","description":"Lista preferencias guardadas.","parameters":{"type":"object","properties":{}}}},
        {"type":"function","function":{"name":"proponer_suscripcion","description":"Prepara una vista previa de suscripción para confirmar en Telegram.","parameters":{"type":"object","properties":{"service_name":{"type":"string"},"amount":{"type":"number"},"next_due":{"type":"string"},"currency":{"type":"string"},"billing_interval":{"type":"integer"},"billing_unit":{"type":"string"},"plan_name":{"type":"string"},"category":{"type":"string"},"reminder_days_before":{"type":"integer"},"notes":{"type":"string"}},"required":["service_name","amount"]}}},
        {"type":"function","function":{"name":"consultar_suscripciones","description":"Lista servicios suscritos.","parameters":{"type":"object","properties":{}}}},
        {"type":"function","function":{"name":"resumen_gasto_suscripciones","description":"Equivalente mensual aproximado y próximos cobros.","parameters":{"type":"object","properties":{}}}},
        {"type":"function","function":{"name":"actualizar_estado_suscripcion","description":"Pausa, reactiva o cancela una suscripción por nombre.","parameters":{"type":"object","properties":{"service_name":{"type":"string"},"status":{"type":"string"}},"required":["service_name","status"]}}},
        {"type":"function","function":{"name":"confirmar_pago_suscripcion","description":"Registra un pago explícitamente confirmado.","parameters":{"type":"object","properties":{"service_name":{"type":"string"},"amount":{"type":"number"},"currency":{"type":"string"}},"required":["service_name"]}}}
    ])
}

pub struct ToolContext<'a> {
    pub settings: &'a Settings,
    pub http_client: &'a Client,
    pub currency_cache: &'a CurrencyCache,
    pub ws_manager: &'a WsManager,
    pub chat_id: i64,
    pub source_message_id: Option<&'a str>,
    pub drafts: &'a mut Vec<Value>,
    pub confirmation_requested: &'a mut bool,
    pub suppress_reply: &'a mut bool,
    pub direct_action_results: &'a mut Vec<String>,
}

fn find_subscription_by_service(db_path: &Path, service_name: &str) -> Result<(Option<Value>, Vec<Value>), String> {
    let query = service_name.trim().to_lowercase();
    let rows: Vec<Value> = listar_suscripciones(db_path)?
        .into_iter()
        .filter(|r| r["status"].as_str() != Some("cancelled"))
        .collect();
    let mut matches: Vec<Value> = rows
        .iter()
        .filter(|r| r["service_name"].as_str().unwrap_or("").to_lowercase() == query)
        .cloned()
        .collect();
    if matches.is_empty() {
        matches = rows
            .into_iter()
            .filter(|r| r["service_name"].as_str().unwrap_or("").to_lowercase().contains(&query))
            .collect();
    }
    let single = if matches.len() == 1 { Some(matches[0].clone()) } else { None };
    Ok((single, matches))
}

pub async fn execute_tool(name: &str, args: &Value, ctx: &mut ToolContext<'_>) -> String {
    match name {
        "proponer_transaccion" => {
            let monto = args["monto"].as_f64().unwrap_or(0.0);
            if monto <= 0.0 {
                return "Error: El monto debe ser mayor a cero.".to_string();
            }
            let tipo_clean = args["tipo"].as_str().unwrap_or("").trim().to_lowercase();
            if tipo_clean != "ingreso" && tipo_clean != "egreso" {
                return "Error: El tipo debe ser 'ingreso' o 'egreso'.".to_string();
            }
            let fecha_str = args["fecha"]
                .as_str()
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
                .unwrap_or_else(lima_today_str);
            if parse_iso_date(&fecha_str).is_err() {
                return "Error: La fecha debe tener formato YYYY-MM-DD.".to_string();
            }
            let categoria = args["categoria"].as_str().unwrap_or("Otros");
            let moneda_clean = args["moneda"].as_str().unwrap_or("PEN").trim().to_uppercase();
            let mut desc_clean = args["descripcion"].as_str().unwrap_or("").trim().to_string();
            let mut monto_pen = monto;
            if moneda_clean != "PEN" {
                let tasa = consultar_tipo_cambio(
                    ctx.http_client,
                    ctx.currency_cache,
                    &moneda_clean,
                    "PEN",
                    Some(&fecha_str),
                )
                .await;
                monto_pen = (monto * tasa * 100.0).round() / 100.0;
                desc_clean = format!("{desc_clean} [Equiv. a {moneda_clean} {monto:.2} T.C. {tasa:.4}]")
                    .trim()
                    .to_string();
            }
            let dup_msg = match buscar_duplicado_reciente(&ctx.settings.db_path, monto_pen, &tipo_clean, &fecha_str) {
                Ok(Some(d)) => format!(
                    "Ya existe un {} el {} por S/ {:.2} ({}).",
                    d["tipo"].as_str().unwrap_or(""),
                    d["fecha"].as_str().unwrap_or(""),
                    d["monto"].as_f64().unwrap_or(0.0),
                    d["descripcion"].as_str().unwrap_or("")
                ),
                _ => String::new(),
            };
            let act_key = transaction_action_key(&tipo_clean, monto_pen, categoria, &desc_clean, &fecha_str);
            match crear_borrador_transaccion(
                &ctx.settings.db_path,
                ctx.chat_id,
                monto_pen,
                &tipo_clean,
                categoria,
                &desc_clean,
                Some(&fecha_str),
                &moneda_clean,
                Some(monto),
                None,
                &dup_msg,
                ctx.source_message_id,
                Some(&act_key),
            ) {
                Ok(draft) => {
                    if draft.get("already_exists").and_then(|v| v.as_bool()) == Some(true) {
                        *ctx.confirmation_requested = true;
                        *ctx.suppress_reply = true;
                        return json!({
                            "estado": "accion_ya_procesada",
                            "draft_id": draft["id"],
                            "status": draft["status"]
                        })
                        .to_string();
                    }
                    let id = draft["id"].clone();
                    let payload = draft["payload"].clone();
                    ctx.drafts.push(draft);
                    json!({
                        "estado": "vista_previa_creada",
                        "draft_id": id,
                        "monto": payload["monto"],
                        "tipo": payload["tipo"],
                        "categoria": payload["categoria"],
                        "descripcion": payload["descripcion"],
                        "fecha": payload["fecha"],
                        "duplicate_warning": dup_msg,
                    })
                    .to_string()
                }
                Err(e) => format!("Error creando vista previa: {e}"),
            }
        }
        "consultar_balance_actual" => match obtener_resumen_general(&ctx.settings.db_path) {
            Ok(r) => format!(
                "Balance Actual:\n- Total Ingresos: S/ {:.2}\n- Total Egresos: S/ {:.2}\n- Balance Neto: S/ {:.2}",
                r["total_ingresos"].as_f64().unwrap_or(0.0),
                r["total_egresos"].as_f64().unwrap_or(0.0),
                r["balance_neto"].as_f64().unwrap_or(0.0),
            ),
            Err(e) => format!("Error: {e}"),
        },
        "listar_movimientos_recientes" => {
            let limite = args["limite"].as_i64().unwrap_or(5).clamp(1, 25);
            match crate::services::ledger::listar_transacciones_db(&ctx.settings.db_path, limite) {
                Ok(rows) if rows.is_empty() => "No tienes movimientos registrados todavía.".to_string(),
                Ok(rows) => rows
                    .iter()
                    .map(|r| {
                        let s = if r.tipo == "ingreso" { "+" } else { "-" };
                        let d = if r.descripcion.is_empty() { String::new() } else { format!(" ({})", r.descripcion) };
                        format!("- [{}] {}S/ {:.2} | {}{}", r.fecha, s, r.monto, r.categoria, d)
                    })
                    .collect::<Vec<_>>()
                    .join("\n"),
                Err(e) => format!("Error: {e}"),
            }
        }
        "buscar_transaccion_extrema" => {
            let tipo = args["tipo"].as_str().unwrap_or("egreso").trim().to_lowercase();
            if tipo != "ingreso" && tipo != "egreso" {
                return "Error: tipo debe ser 'ingreso' o 'egreso'.".to_string();
            }
            let orden = args["orden"].as_str().unwrap_or("mayor").trim().to_lowercase();
            let order_sql = if orden == "menor" { "ASC" } else { "DESC" };
            let Ok(conn) = open_db(&ctx.settings.db_path) else {
                return "Error abriendo base de datos.".to_string();
            };
            let sql = format!(
                "SELECT fecha, categoria, monto, descripcion FROM transactions WHERE deleted_at IS NULL AND tipo = ?1 ORDER BY monto {order_sql} LIMIT 1"
            );
            match conn.query_row(&sql, params![tipo], |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get::<_, f64>(2)?, r.get::<_, String>(3)?))
            }).optional() {
                Ok(Some((f, c, m, d))) => format!(
                    "El {tipo} {orden} fue el {f} en '{c}' por S/ {m:.2} ({}).",
                    if d.is_empty() { "Sin descripción" } else { &d }
                ),
                Ok(None) => format!("No hay transacciones de tipo {tipo} registradas."),
                Err(e) => format!("Error: {e}"),
            }
        }
        "obtener_resumen_por_categorias" => match obtener_resumen_general(&ctx.settings.db_path) {
            Ok(r) => {
                let Some(cats) = r["categorias"].as_object() else {
                    return "No hay datos categorizados aún.".to_string();
                };
                if cats.is_empty() {
                    return "No hay datos categorizados aún.".to_string();
                }
                let mut lines = vec!["Desglose por categorías:".to_string()];
                for (cat, info) in cats {
                    lines.push(format!(
                        "- {cat}: Ingresos S/ {:.2} | Egresos S/ {:.2} ({} mov.)",
                        info["ingresos"].as_f64().unwrap_or(0.0),
                        info["egresos"].as_f64().unwrap_or(0.0),
                        info["count"].as_i64().unwrap_or(0)
                    ));
                }
                lines.join("\n")
            }
            Err(e) => format!("Error: {e}"),
        },
        "ejecutar_consulta_financiera" => {
            match buscar_transacciones_db(
                &ctx.settings.db_path,
                args["fecha_inicio"].as_str(),
                args["fecha_fin"].as_str(),
                args["categoria"].as_str(),
                args["monto_minimo"].as_f64(),
                args["monto_maximo"].as_f64(),
                args["tipo"].as_str(),
                args["texto_buscar"].as_str(),
                25,
            ) {
                Ok(rows) if rows.is_empty() => "No se encontraron transacciones con esos filtros.".to_string(),
                Ok(rows) => {
                    let total: f64 = rows.iter().map(|r| r.monto).sum();
                    let mut lines = vec![format!("Encontrados {} movimientos (Suma: S/ {:.2}):", rows.len(), total)];
                    for r in rows.iter().take(15) {
                        let s = if r.tipo == "ingreso" { "+" } else { "-" };
                        lines.push(format!("- [{}] {}S/ {:.2} | {} - {}", r.fecha, s, r.monto, r.categoria, r.descripcion));
                    }
                    lines.join("\n")
                }
                Err(e) => format!("Error: {e}"),
            }
        }
        "registrar_deuda" => {
            let monto = args["monto"].as_f64().unwrap_or(0.0);
            if monto <= 0.0 {
                return "Error: El monto debe ser positivo.".to_string();
            }
            let tipo = args["tipo"].as_str().unwrap_or("").trim().to_lowercase();
            if tipo != "debo" && tipo != "me_deben" {
                return "Error: tipo debe ser 'debo' o 'me_deben'.".to_string();
            }
            let persona = args["persona"].as_str().unwrap_or("").trim();
            let desc = args["descripcion"].as_str().unwrap_or("").trim();
            let id = new_short_id(16);
            let now = lima_now().to_rfc3339();
            if let Ok(conn) = open_db(&ctx.settings.db_path) {
                let _ = conn.execute(
                    "INSERT INTO debts (id, persona, monto, tipo, descripcion, fecha_registro, activo) VALUES (?1, ?2, ?3, ?4, ?5, ?6, 1)",
                    params![id, persona, monto, tipo, desc, now],
                );
            }
            ctx.ws_manager.broadcast("debts_updated", json!({ "id": id })).await;
            let lbl = if tipo == "debo" { format!("Le debes a {persona}") } else { format!("{persona} te debe") };
            format!("Deuda registrada: {lbl} S/ {monto:.2} ({}).", if desc.is_empty() { "Sin detalle" } else { desc })
        }
        "listar_deudas" => {
            let Ok(conn) = open_db(&ctx.settings.db_path) else {
                return "Error abriendo base de datos.".to_string();
            };
            let Ok(mut stmt) = conn.prepare("SELECT persona, monto, tipo, descripcion FROM debts WHERE activo = 1 ORDER BY fecha_registro DESC") else {
                return "Error consultando deudas.".to_string();
            };
            let rows: Vec<(String, f64, String, String)> = stmt
                .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))
                .map(|m| m.filter_map(Result::ok).collect())
                .unwrap_or_default();
            if rows.is_empty() {
                return "No tienes deudas activas registradas.".to_string();
            }
            rows.into_iter()
                .map(|(p, m, t, d)| {
                    let lbl = if t == "debo" { "Debes a" } else { "Te debe" };
                    let desc = if d.is_empty() { String::new() } else { format!(" ({d})") };
                    format!("- {lbl} {p}: S/ {m:.2}{desc}")
                })
                .collect::<Vec<_>>()
                .join("\n")
        }
        "registrar_recordatorio" => {
            let fecha = args["fecha"].as_str().unwrap_or("").trim();
            if parse_iso_date(fecha).is_err() {
                return "Error: La fecha del recordatorio debe tener formato YYYY-MM-DD.".to_string();
            }
            let titulo = args["titulo"].as_str().unwrap_or("").trim();
            let desc = args["descripcion"].as_str().unwrap_or("").trim();
            let id = new_short_id(16);
            let now = lima_now().to_rfc3339();
            if let Ok(conn) = open_db(&ctx.settings.db_path) {
                let _ = conn.execute(
                    "INSERT INTO reminders (id, titulo, fecha, descripcion, fecha_registro, activo, notificado) VALUES (?1, ?2, ?3, ?4, ?5, 1, 0)",
                    params![id, titulo, fecha, desc, now],
                );
            }
            ctx.ws_manager.broadcast("reminders_updated", json!({ "id": id })).await;
            format!("Recordatorio programado: '{titulo}' para el {fecha}.")
        }
        "listar_recordatorios" => {
            let Ok(conn) = open_db(&ctx.settings.db_path) else {
                return "Error abriendo base de datos.".to_string();
            };
            let Ok(mut stmt) = conn.prepare("SELECT titulo, fecha, descripcion FROM reminders WHERE activo = 1 ORDER BY fecha ASC") else {
                return "Error consultando recordatorios.".to_string();
            };
            let rows: Vec<(String, String, String)> = stmt
                .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
                .map(|m| m.filter_map(Result::ok).collect())
                .unwrap_or_default();
            if rows.is_empty() {
                return "No tienes recordatorios pendientes.".to_string();
            }
            rows.into_iter()
                .map(|(t, f, d)| {
                    let desc = if d.is_empty() { String::new() } else { format!(" ({d})") };
                    format!("- [{f}] {t}{desc}")
                })
                .collect::<Vec<_>>()
                .join("\n")
        }
        "calcular_fecha_relativa" => {
            let dias = args["dias_diferencia"].as_i64().unwrap_or(0);
            (lima_now() + Duration::days(dias)).format("%Y-%m-%d").to_string()
        }
        "obtener_tipo_cambio" => {
            let orig = args["moneda_origen"].as_str().unwrap_or("USD");
            let dest = args["moneda_destino"].as_str().unwrap_or("PEN");
            let tasa = consultar_tipo_cambio(ctx.http_client, ctx.currency_cache, orig, dest, args["fecha"].as_str()).await;
            format!("1 {} = {:.4} {}", orig.to_uppercase(), tasa, dest.to_uppercase())
        }
        "guardar_dato_perfil" => {
            let k = args["clave"].as_str().unwrap_or("").trim();
            let v = args["valor"].as_str().unwrap_or("").trim();
            if let Ok(conn) = open_db(&ctx.settings.db_path) {
                let _ = conn.execute(
                    "INSERT OR REPLACE INTO user_profile (clave, valor, updated_at) VALUES (?1, ?2, ?3)",
                    params![k, v, lima_now().to_rfc3339()],
                );
            }
            format!("Preferencia guardada: {k} = {v}")
        }
        "obtener_datos_perfil" => {
            let Ok(conn) = open_db(&ctx.settings.db_path) else {
                return "Error abriendo base de datos.".to_string();
            };
            let Ok(mut stmt) = conn.prepare("SELECT clave, valor FROM user_profile ORDER BY clave ASC") else {
                return "Error consultando perfil.".to_string();
            };
            let rows: Vec<(String, String)> = stmt
                .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
                .map(|m| m.filter_map(Result::ok).collect())
                .unwrap_or_default();
            if rows.is_empty() {
                "No hay preferencias guardadas aún.".to_string()
            } else {
                rows.into_iter().map(|(k, v)| format!("- {k}: {v}")).collect::<Vec<_>>().join("\n")
            }
        }
        "proponer_suscripcion" => {
            let Some(next_due) = args["next_due"].as_str().filter(|s| !s.trim().is_empty()) else {
                return "Para preparar la suscripción necesito saber la próxima fecha de cobro (YYYY-MM-DD).".to_string();
            };
            let input = SuscripcionInput {
                service_name: args["service_name"].as_str().unwrap_or("").to_string(),
                plan_name: args["plan_name"].as_str().unwrap_or("").to_string(),
                amount: args["amount"].as_f64().unwrap_or(0.0),
                currency: args["currency"].as_str().unwrap_or("PEN").to_string(),
                billing_interval: args["billing_interval"].as_i64().unwrap_or(1),
                billing_unit: args["billing_unit"].as_str().unwrap_or("month").to_string(),
                next_due: next_due.to_string(),
                start_date: None,
                category: args["category"].as_str().unwrap_or("Entretenimiento").to_string(),
                reminder_days_before: args["reminder_days_before"].as_i64().unwrap_or(3),
                notes: args["notes"].as_str().unwrap_or("").to_string(),
            };
            let prepared = match prepare_subscription(&input) {
                Ok(p) => p,
                Err(e) => return format!("No pude preparar la suscripción: {e}"),
            };
            let action_key = subscription_action_key(&prepared.service_name, &prepared.plan_name);
            let now = lima_now().to_rfc3339();
            let prepared_json = prepared.to_json();

            let Ok(mut conn) = open_db(&ctx.settings.db_path) else {
                return "Error abriendo base de datos.".to_string();
            };
            let Ok(tx_sql) = conn.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate) else {
                return "Error iniciando transacción.".to_string();
            };
            let existing: Option<(String, String)> = if let Some(src_id) = ctx.source_message_id {
                tx_sql
                    .query_row(
                        "SELECT id, status FROM pending_actions
                         WHERE chat_id = ?1 AND action_type = 'subscription_create'
                           AND source_message_id = ?2 AND source_action_key = ?3",
                        params![ctx.chat_id, src_id, action_key],
                        |r| Ok((r.get(0)?, r.get(1)?)),
                    )
                    .optional()
                    .unwrap_or(None)
            } else {
                None
            };

            let (draft_id, existing_status) = if let Some((eid, est)) = existing {
                if est == "pending" {
                    let _ = tx_sql.execute(
                        "UPDATE pending_actions SET payload_json = ?1 WHERE id = ?2 AND status = 'pending'",
                        params![prepared_json.to_string(), eid],
                    );
                }
                (eid, Some(est))
            } else {
                let new_id = new_short_id(12);
                let _ = tx_sql.execute(
                    "INSERT INTO pending_actions (id, chat_id, action_type, payload_json, status, created_at, source_message_id, source_action_key)
                     VALUES (?1, ?2, 'subscription_create', ?3, 'pending', ?4, ?5, ?6)",
                    params![new_id, ctx.chat_id, prepared_json.to_string(), now, ctx.source_message_id, action_key],
                );
                (new_id, None)
            };
            let _ = tx_sql.commit();
            *ctx.confirmation_requested = true;

            if matches!(existing_status.as_deref(), Some("confirmed" | "cancelled")) {
                *ctx.suppress_reply = true;
                return json!({"estado": "accion_ya_procesada", "draft_id": draft_id, "status": existing_status}).to_string();
            }
            if existing_status.as_deref() == Some("pending") {
                *ctx.suppress_reply = true;
            } else {
                ctx.drafts.push(json!({
                    "id": draft_id,
                    "chat_id": ctx.chat_id,
                    "kind": "subscription",
                    "source_action_key": action_key,
                    "payload": prepared_json,
                    "status": "pending",
                }));
            }
            json!({
                "estado": "vista_previa_suscripcion",
                "draft_id": draft_id,
                "actualizada": existing_status.as_deref() == Some("pending"),
                "service_name": prepared.service_name,
                "amount": prepared.amount,
                "currency": prepared.currency,
                "next_due": prepared.next_due,
            })
            .to_string()
        }
        "consultar_suscripciones" => match listar_suscripciones(&ctx.settings.db_path) {
            Ok(rows) if rows.is_empty() => "Todavía no tienes suscripciones registradas.".to_string(),
            Ok(rows) => {
                let lines: Vec<String> = rows
                    .into_iter()
                    .filter(|r| r["status"].as_str() != Some("cancelled"))
                    .map(|r| {
                        let plan = r["plan_name"].as_str().filter(|s| !s.is_empty()).map(|p| format!(" ({p})")).unwrap_or_default();
                        let st = if r["status"].as_str() == Some("active") { "activa" } else { "pausada" };
                        format!(
                            "- {}{}: {} {:.2}; próximo cobro {} ({st})",
                            r["service_name"].as_str().unwrap_or(""),
                            plan,
                            r["currency"].as_str().unwrap_or("PEN"),
                            r["amount"].as_f64().unwrap_or(0.0),
                            r["next_due"].as_str().unwrap_or("")
                        )
                    })
                    .collect();
                if lines.is_empty() { "No tienes suscripciones activas o pausadas.".to_string() } else { lines.join("\n") }
            }
            Err(e) => format!("Error: {e}"),
        },
        "resumen_gasto_suscripciones" => match resumen_suscripciones(&ctx.settings.db_path) {
            Ok(s) => {
                let count = s["active_count"].as_u64().unwrap_or(0);
                if count == 0 {
                    return "No tienes suscripciones activas registradas.".to_string();
                }
                let totals = s["monthly_totals"]
                    .as_object()
                    .map(|m| m.iter().map(|(c, a)| format!("{c} {:.2}/mes", a.as_f64().unwrap_or(0.0))).collect::<Vec<_>>().join(" · "))
                    .unwrap_or_default();
                format!(
                    "Tienes {count} suscripciones activas. Equivalente mensual: {totals}. Próximas en 7 días: {}; en 30 días: {}.",
                    s["upcoming_7_days"].as_u64().unwrap_or(0),
                    s["upcoming_30_days"].as_u64().unwrap_or(0),
                )
            }
            Err(e) => format!("Error: {e}"),
        },
        "actualizar_estado_suscripcion" => {
            let service = args["service_name"].as_str().unwrap_or("");
            let Ok((single, matches)) = find_subscription_by_service(&ctx.settings.db_path, service) else {
                return "Error consultando suscripciones.".to_string();
            };
            let Some(sub) = single else {
                if !matches.is_empty() {
                    let opts = matches.iter().map(|r| {
                        format!("{} ({})", r["service_name"].as_str().unwrap_or(""), r["plan_name"].as_str().filter(|s| !s.is_empty()).unwrap_or(r["id"].as_str().unwrap_or("")))
                    }).collect::<Vec<_>>().join(", ");
                    return format!("Hay varias coincidencias: {opts}. Indica cuál servicio o plan quieres cambiar.");
                }
                return format!("No encontré una suscripción llamada {service}.");
            };
            let raw_status = args["status"].as_str().unwrap_or("").trim().to_lowercase();
            let status_clean = match raw_status.as_str() {
                "pausada" | "pausar" => "paused",
                "activa" | "reanudar" => "active",
                "cancelada" | "cancelar" => "cancelled",
                other => other,
            };
            match cambiar_estado_suscripcion(&ctx.settings.db_path, sub["id"].as_str().unwrap_or(""), status_clean) {
                Ok(updated) => {
                    ctx.ws_manager.broadcast("subscriptions_updated", updated.clone()).await;
                    let label = match status_clean {
                        "active" => "activa",
                        "paused" => "pausada",
                        _ => "cancelada",
                    };
                    let msg = format!("{} quedó {label}.", updated["service_name"].as_str().unwrap_or(""));
                    ctx.direct_action_results.push(msg.clone());
                    msg
                }
                Err(e) => e,
            }
        }
        "confirmar_pago_suscripcion" => {
            let service = args["service_name"].as_str().unwrap_or("");
            let Ok((single, matches)) = find_subscription_by_service(&ctx.settings.db_path, service) else {
                return "Error consultando suscripciones.".to_string();
            };
            let Some(sub) = single else {
                return if !matches.is_empty() {
                    "Hay varias coincidencias; indica el plan exacto antes de registrar el pago.".to_string()
                } else {
                    format!("No encontré una suscripción llamada {service}.")
                };
            };
            match marcar_suscripcion_pagada(
                &ctx.settings.db_path,
                ctx.http_client,
                ctx.currency_cache,
                sub["id"].as_str().unwrap_or(""),
                args["amount"].as_f64(),
                args["currency"].as_str().map(|s| s.to_string()),
                None,
                None,
                ctx.source_message_id.map(|s| s.to_string()),
            )
            .await
            {
                Ok(res) => {
                    if res["status"].as_str() == Some("already_paid") {
                        let msg = format!(
                            "El pago del ciclo {} de {service} ya estaba registrado; no se creó otro egreso.",
                            res["payment"]["cycle_due_date"].as_str().unwrap_or("")
                        );
                        ctx.direct_action_results.push(msg.clone());
                        return msg;
                    }
                    ctx.ws_manager.broadcast("transactions_updated", res["transaction"].clone()).await;
                    ctx.ws_manager.broadcast("subscriptions_updated", res["subscription"].clone()).await;
                    let msg = format!(
                        "Pago de {service} registrado: egreso de S/ {:.2} el {}. Próximo cobro: {}.",
                        res["transaction"]["monto"].as_f64().unwrap_or(0.0),
                        res["transaction"]["fecha"].as_str().unwrap_or(""),
                        res["subscription"]["next_due"].as_str().unwrap_or("")
                    );
                    ctx.direct_action_results.push(msg.clone());
                    msg
                }
                Err(e) => format!("No pude registrar el pago: {e}"),
            }
        }
        other => format!("Herramienta desconocida: {other}"),
    }
}
