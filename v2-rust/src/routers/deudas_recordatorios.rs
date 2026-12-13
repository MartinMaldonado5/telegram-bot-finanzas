use axum::extract::{Path as AxumPath, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::{routing::delete, routing::post, Json, Router};
use rusqlite::{params, OptionalExtension};
use serde_json::{json, Value};

use crate::config::lima_now;
use crate::db::open_db;
use crate::models::{DeudaInput, RecordatorioInput};
use crate::services::ledger::new_short_id;
use crate::state::{api_error, require_auth, AppState};

async fn crear_deuda(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(deuda): Json<DeudaInput>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    if let Err(msg) = deuda.validate() {
        return api_error(StatusCode::UNPROCESSABLE_ENTITY, msg);
    }
    let id = new_short_id(16);
    let fecha_reg = lima_now().to_rfc3339();
    let persona = deuda.persona.trim().to_string();
    let desc = deuda.descripcion.as_deref().unwrap_or("").trim().to_string();
    let Ok(conn) = open_db(&state.settings.db_path) else {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error de base de datos.");
    };
    if conn
        .execute(
            "INSERT INTO debts (id, persona, monto, tipo, descripcion, fecha_registro, activo) VALUES (?1, ?2, ?3, ?4, ?5, ?6, 1)",
            params![id, persona, deuda.monto, deuda.tipo, desc, fecha_reg],
        )
        .is_err()
    {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error creando deuda.");
    }
    let doc = json!({
        "id": id,
        "persona": persona,
        "monto": deuda.monto,
        "tipo": deuda.tipo,
        "descripcion": desc,
        "fecha_registro": fecha_reg,
        "activo": true,
    });
    state.ws_manager.broadcast("debts_updated", doc.clone()).await;
    (StatusCode::CREATED, Json(doc)).into_response()
}

async fn listar_deudas(State(state): State<AppState>, headers: HeaderMap) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    let Ok(conn) = open_db(&state.settings.db_path) else {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error de base de datos.");
    };
    let Ok(mut stmt) = conn.prepare(
        "SELECT id, persona, monto, tipo, descripcion, fecha_registro FROM debts WHERE activo = 1 ORDER BY fecha_registro DESC",
    ) else {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error consultando deudas.");
    };
    let rows: Vec<Value> = stmt
        .query_map([], |r| {
            Ok(json!({
                "id": r.get::<_, String>(0)?,
                "persona": r.get::<_, String>(1)?,
                "monto": r.get::<_, f64>(2)?,
                "tipo": r.get::<_, String>(3)?,
                "descripcion": r.get::<_, String>(4)?,
                "fecha_registro": r.get::<_, String>(5)?,
                "activo": true,
            }))
        })
        .map(|m| m.filter_map(Result::ok).collect())
        .unwrap_or_default();
    Json(rows).into_response()
}

async fn desactivar_deuda(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(debt_id): AxumPath<String>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    let Ok(conn) = open_db(&state.settings.db_path) else {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error de base de datos.");
    };
    let exists: Option<String> = conn
        .query_row("SELECT id FROM debts WHERE id = ?1", params![debt_id], |r| r.get(0))
        .optional()
        .unwrap_or(None);
    if exists.is_none() {
        return api_error(StatusCode::NOT_FOUND, "Deuda no encontrada.");
    }
    let _ = conn.execute("UPDATE debts SET activo = 0 WHERE id = ?1", params![debt_id]);
    state.ws_manager.broadcast("debts_updated", json!({ "id": debt_id })).await;
    Json(json!({ "resultado": "deuda_pagada", "id": debt_id })).into_response()
}

async fn crear_recordatorio(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(rec): Json<RecordatorioInput>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    if let Err(msg) = rec.validate() {
        return api_error(StatusCode::UNPROCESSABLE_ENTITY, msg);
    }
    let id = new_short_id(16);
    let fecha_reg = lima_now().to_rfc3339();
    let titulo = rec.titulo.trim().to_string();
    let fecha = rec.fecha.trim().to_string();
    let desc = rec.descripcion.as_deref().unwrap_or("").trim().to_string();
    let Ok(conn) = open_db(&state.settings.db_path) else {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error de base de datos.");
    };
    if conn
        .execute(
            "INSERT INTO reminders (id, titulo, fecha, descripcion, fecha_registro, activo, notificado) VALUES (?1, ?2, ?3, ?4, ?5, 1, 0)",
            params![id, titulo, fecha, desc, fecha_reg],
        )
        .is_err()
    {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error creando recordatorio.");
    }
    let doc = json!({
        "id": id,
        "titulo": titulo,
        "fecha": fecha,
        "descripcion": desc,
        "fecha_registro": fecha_reg,
        "activo": true,
    });
    state.ws_manager.broadcast("reminders_updated", doc.clone()).await;
    (StatusCode::CREATED, Json(doc)).into_response()
}

async fn listar_recordatorios(State(state): State<AppState>, headers: HeaderMap) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    let Ok(conn) = open_db(&state.settings.db_path) else {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error de base de datos.");
    };
    let Ok(mut stmt) = conn.prepare(
        "SELECT id, titulo, fecha, descripcion, fecha_registro, notificado FROM reminders WHERE activo = 1 ORDER BY fecha ASC",
    ) else {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error consultando recordatorios.");
    };
    let rows: Vec<Value> = stmt
        .query_map([], |r| {
            Ok(json!({
                "id": r.get::<_, String>(0)?,
                "titulo": r.get::<_, String>(1)?,
                "fecha": r.get::<_, String>(2)?,
                "descripcion": r.get::<_, String>(3)?,
                "fecha_registro": r.get::<_, String>(4)?,
                "activo": true,
                "notificado": r.get::<_, i64>(5)? != 0,
            }))
        })
        .map(|m| m.filter_map(Result::ok).collect())
        .unwrap_or_default();
    Json(rows).into_response()
}

async fn desactivar_recordatorio(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(rec_id): AxumPath<String>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    let Ok(conn) = open_db(&state.settings.db_path) else {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error de base de datos.");
    };
    let exists: Option<String> = conn
        .query_row("SELECT id FROM reminders WHERE id = ?1", params![rec_id], |r| r.get(0))
        .optional()
        .unwrap_or(None);
    if exists.is_none() {
        return api_error(StatusCode::NOT_FOUND, "Recordatorio no encontrado.");
    }
    let _ = conn.execute("UPDATE reminders SET activo = 0 WHERE id = ?1", params![rec_id]);
    state.ws_manager.broadcast("reminders_updated", json!({ "id": rec_id })).await;
    Json(json!({ "resultado": "recordatorio_completado", "id": rec_id })).into_response()
}

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/deudas", post(crear_deuda).get(listar_deudas))
        .route("/deudas/:debt_id", delete(desactivar_deuda))
        .route("/recordatorios", post(crear_recordatorio).get(listar_recordatorios))
        .route("/recordatorios/:rec_id", delete(desactivar_recordatorio))
}
