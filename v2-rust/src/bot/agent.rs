use reqwest::multipart::{Form, Part};
use reqwest::Client;
use rusqlite::params;
use serde_json::{json, Value};
use std::collections::HashSet;
use std::path::Path;

use crate::bot::tools::{execute_tool, openai_tool_definitions, ToolContext};
use crate::config::{lima_now, Settings};
use crate::db::open_db;
use crate::services::currency::CurrencyCache;
use crate::services::ws::WsManager;

pub fn guardar_mensaje_historial(db_path: &Path, chat_id: i64, role: &str, text: &str) {
    if text.is_empty() {
        return;
    }
    let Ok(conn) = open_db(db_path) else {
        return;
    };
    let now = lima_now().to_rfc3339();
    let _ = conn.execute(
        "INSERT INTO chat_history (chat_id, role, text, created_at) VALUES (?1, ?2, ?3, ?4)",
        params![chat_id, role, text, now],
    );
    let _ = conn.execute(
        "DELETE FROM chat_history WHERE chat_id = ?1 AND id NOT IN (SELECT id FROM chat_history WHERE chat_id = ?1 ORDER BY id DESC LIMIT 40)",
        params![chat_id],
    );
}

fn obtener_historial_reciente(db_path: &Path, chat_id: i64, limite: i64) -> Vec<(String, String)> {
    let Ok(conn) = open_db(db_path) else {
        return Vec::new();
    };
    let Ok(mut stmt) = conn.prepare("SELECT role, text FROM chat_history WHERE chat_id = ?1 ORDER BY id DESC LIMIT ?2") else {
        return Vec::new();
    };
    let mut rows: Vec<(String, String)> = stmt
        .query_map(params![chat_id, limite], |r| Ok((r.get(0)?, r.get(1)?)))
        .map(|m| m.filter_map(Result::ok).collect())
        .unwrap_or_default();
    rows.reverse();
    rows
}

pub async fn transcribir_audio_openai(
    settings: &Settings,
    http_client: &Client,
    audio_bytes: Vec<u8>,
    mime_type: &str,
) -> Result<String, String> {
    if settings.openai_api_key.is_empty() || settings.openai_api_key.starts_with("PEGA_AQUI") {
        return Err("Falta OPENAI_API_KEY válida en .env".to_string());
    }
    let ext = if mime_type.contains("ogg") { "ogg" } else { "mp3" };
    let part = Part::bytes(audio_bytes).file_name(format!("voice.{ext}"));
    let form = Form::new()
        .text("model", settings.openai_transcribe_model.clone())
        .text("language", "es")
        .part("file", part);

    let url = format!("{}/audio/transcriptions", settings.openai_base_url.trim_end_matches('/'));
    let resp = http_client
        .post(url)
        .bearer_auth(&settings.openai_api_key)
        .multipart(form)
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        return Err(format!("OpenAI Transcriptions HTTP {}", resp.status()));
    }
    let json_val: Value = resp.json().await.map_err(|e| e.to_string())?;
    Ok(json_val["text"].as_str().unwrap_or("").trim().to_string())
}

fn construir_system_prompt(settings: &Settings) -> String {
    let hoy = lima_now();
    let dias_es = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"];
    let idx = hoy.format("%u").to_string().parse::<usize>().unwrap_or(1).saturating_sub(1);
    let dia_nombre = dias_es.get(idx).copied().unwrap_or("Hoy");
    let fecha_str = hoy.format("%Y-%m-%d");
    format!(
        "Eres el asistente financiero personal de {} en Telegram.\n\
        Fecha actual en Lima (UTC-5): {} {}.\n\n\
        REGLAS PRINCIPALES:\n\
        1. Responde directo, claro y conciso en español.\n\
        2. Para gastos, compras o ingresos (PEN por defecto, o USD/EUR), llama a `proponer_transaccion`.\n\
        3. `proponer_transaccion` crea una vista previa con botones; NO digas que ya quedó guardado definitivamente.\n\
        4. Deudas entre personas -> `registrar_deuda` / `listar_deudas`.\n\
        5. Recordatorios -> `registrar_recordatorio` / `listar_recordatorios`.\n\
        6. Consultas de saldo/movimientos -> herramientas de consulta.\n\
        7. Suscripciones personales -> `proponer_suscripcion` (espera Confirmar).\n\
        8. Consultas de suscripciones -> `consultar_suscripciones` / `resumen_gasto_suscripciones`; pausar/cancelar -> `actualizar_estado_suscripcion`; pago explícito -> `confirmar_pago_suscripcion`.",
        settings.user_display_name, dia_nombre, fecha_str
    )
}

#[allow(clippy::too_many_arguments)]
pub async fn ejecutar_agente_texto(
    settings: &Settings,
    http_client: &Client,
    currency_cache: &CurrencyCache,
    ws_manager: &WsManager,
    chat_id: i64,
    texto_usuario: &str,
    source_message_id: Option<&str>,
) -> Result<(String, Vec<Value>, bool), String> {
    if settings.openai_api_key.is_empty() || settings.openai_api_key.starts_with("PEGA_AQUI") {
        return Err("Falta OPENAI_API_KEY válida en .env".to_string());
    }
    let mut messages = vec![json!({ "role": "system", "content": construir_system_prompt(settings) })];
    for (role, txt) in obtener_historial_reciente(&settings.db_path, chat_id, 8) {
        messages.push(json!({ "role": role, "content": txt }));
    }
    messages.push(json!({ "role": "user", "content": texto_usuario }));

    let tools = openai_tool_definitions();
    let url = format!("{}/chat/completions", settings.openai_base_url.trim_end_matches('/'));
    let mut drafts: Vec<Value> = Vec::new();
    let mut confirmation_requested = false;
    let mut suppress_reply = false;
    let mut direct_action_results: Vec<String> = Vec::new();
    let mut executed_action_calls: HashSet<String> = HashSet::new();
    let mut final_text = String::new();

    for _ in 0..5 {
        let payload = json!({
            "model": settings.openai_model,
            "temperature": 0.2,
            "messages": messages,
            "tools": tools,
        });
        let resp = http_client
            .post(&url)
            .bearer_auth(&settings.openai_api_key)
            .json(&payload)
            .send()
            .await
            .map_err(|e| e.to_string())?;
        if !resp.status().is_success() {
            return Err(format!("OpenAI HTTP {}", resp.status()));
        }
        let resp_json: Value = resp.json().await.map_err(|e| e.to_string())?;
        let msg = &resp_json["choices"][0]["message"];
        messages.push(msg.clone());

        let tool_calls = msg["tool_calls"].as_array().cloned().unwrap_or_default();
        if tool_calls.is_empty() {
            final_text = msg["content"].as_str().unwrap_or("").trim().to_string();
            break;
        }

        let drafts_before = drafts.len();
        for tc in tool_calls {
            let name = tc["function"]["name"].as_str().unwrap_or("");
            let call_id = tc["id"].as_str().unwrap_or(name);
            let args_raw = tc["function"]["arguments"].as_str().unwrap_or("{}");
            let args: Value = serde_json::from_str(args_raw).unwrap_or_else(|_| json!({}));

            if matches!(
                name,
                "proponer_transaccion"
                    | "proponer_suscripcion"
                    | "confirmar_pago_suscripcion"
                    | "actualizar_estado_suscripcion"
            ) {
                let action_key = format!("{name}:{args}");
                if executed_action_calls.contains(&action_key) {
                    messages.push(json!({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": "La misma acción ya se procesó en este mensaje y no se repitió."
                    }));
                    continue;
                }
                executed_action_calls.insert(action_key);
            }

            let mut ctx = ToolContext {
                settings,
                http_client,
                currency_cache,
                ws_manager,
                chat_id,
                source_message_id,
                drafts: &mut drafts,
                confirmation_requested: &mut confirmation_requested,
                suppress_reply: &mut suppress_reply,
                direct_action_results: &mut direct_action_results,
            };
            let result_str = execute_tool(name, &args, &mut ctx).await;
            messages.push(json!({
                "role": "tool",
                "tool_call_id": call_id,
                "content": result_str
            }));
        }

        if drafts.len() > drafts_before || confirmation_requested {
            final_text = if !drafts.is_empty() {
                "Preparé una vista previa para confirmar.".to_string()
            } else {
                String::new()
            };
            break;
        }
        if !direct_action_results.is_empty() {
            final_text = direct_action_results.join("\n");
            break;
        }
    }

    if final_text.is_empty() && drafts.is_empty() && !suppress_reply {
        final_text = "No logré completar la consulta en el límite de pasos.".to_string();
    }

    Ok((final_text, drafts, suppress_reply))
}
