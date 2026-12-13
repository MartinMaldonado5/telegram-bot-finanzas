use axum::extract::{Multipart, Path as AxumPath, Query, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::{routing::get, routing::post, Json, Router};
use rusqlite::{params, OptionalExtension};
use serde::Deserialize;
use serde_json::json;

use crate::config::lima_today_str;
use crate::db::open_db;
use crate::models::{TransactionInput, TransactionResponse};
use crate::services::currency::consultar_tipo_cambio;
use crate::services::exporter::{generar_csv_transacciones, generar_xlsx_transacciones};
use crate::services::ledger::{
    archivar_transaccion, buscar_transacciones_db, insertar_transaccion,
    listar_transacciones_db, listar_transacciones_eliminadas, normalizar_categoria,
    obtener_resumen_general, restaurar_transaccion,
};
use crate::services::vision::{analizar_recibo_con_ia, MAX_RECEIPT_BYTES};
use crate::state::{api_error, require_auth, AppState};

#[derive(Deserialize)]
struct LimitQuery {
    #[serde(default = "default_limit")]
    limit: i64,
}

fn default_limit() -> i64 {
    100
}

#[derive(Deserialize)]
struct SearchQuery {
    fecha_inicio: Option<String>,
    fecha_fin: Option<String>,
    categoria: Option<String>,
    monto_minimo: Option<f64>,
    monto_maximo: Option<f64>,
    tipo: Option<String>,
    texto: Option<String>,
    #[serde(default = "default_limit")]
    limit: i64,
}

#[derive(Deserialize)]
struct ExportQuery {
    #[serde(default = "default_csv")]
    formato: String,
    fecha_inicio: Option<String>,
    fecha_fin: Option<String>,
    tipo: Option<String>,
    categoria: Option<String>,
}

fn default_csv() -> String {
    "csv".to_string()
}

async fn crear_transaccion(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(trans): Json<TransactionInput>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    if let Err(msg) = trans.validate() {
        return api_error(StatusCode::UNPROCESSABLE_ENTITY, msg);
    }
    let tipo_clean = trans.tipo.trim().to_lowercase();
    if tipo_clean != "ingreso" && tipo_clean != "egreso" {
        return api_error(StatusCode::BAD_REQUEST, "Tipo de transacción inválido.");
    }
    let fecha_str = trans
        .fecha
        .as_deref()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(lima_today_str);
    let moneda = trans
        .moneda
        .as_deref()
        .unwrap_or("PEN")
        .trim()
        .to_uppercase();
    let mut monto_final = trans.monto;
    let mut desc = trans.descripcion.as_deref().unwrap_or("").trim().to_string();

    if moneda != "PEN" {
        let tasa = consultar_tipo_cambio(
            &state.http_client,
            &state.currency_cache,
            &moneda,
            "PEN",
            Some(&fecha_str),
        )
        .await;
        monto_final = (trans.monto * tasa * 100.0).round() / 100.0;
        desc = format!("{desc} [Equiv. a {moneda} {:.2} con T.C. {tasa:.4}]", trans.monto)
            .trim()
            .to_string();
    }

    match insertar_transaccion(
        &state.settings.db_path,
        monto_final,
        &tipo_clean,
        &trans.categoria,
        &desc,
        Some(&fecha_str),
        &moneda,
        Some(trans.monto),
        None,
    ) {
        Ok(tx) => {
            state
                .ws_manager
                .broadcast("transactions_updated", serde_json::to_value(&tx).unwrap_or(json!({})))
                .await;
            (StatusCode::CREATED, Json(tx)).into_response()
        }
        Err(e) => {
            tracing::error!("Error al guardar transacción: {e}");
            api_error(StatusCode::INTERNAL_SERVER_ERROR, "No se pudo guardar la transacción.")
        }
    }
}

async fn escanear_recibo(
    State(state): State<AppState>,
    headers: HeaderMap,
    mut multipart: Multipart,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    let mut file_bytes: Option<Vec<u8>> = None;
    let mut content_type = "image/jpeg".to_string();
    let mut filename: Option<String> = None;

    while let Ok(Some(field)) = multipart.next_field().await {
        if field.name() == Some("file") {
            if let Some(ct) = field.content_type() {
                content_type = ct.to_string();
            }
            filename = field.file_name().map(|s| s.to_string());
            match field.bytes().await {
                Ok(b) => {
                    if b.len() > MAX_RECEIPT_BYTES {
                        return api_error(
                            StatusCode::PAYLOAD_TOO_LARGE,
                            "El archivo supera el límite de 20 MB.",
                        );
                    }
                    file_bytes = Some(b.to_vec());
                    break;
                }
                Err(_) => return api_error(StatusCode::BAD_REQUEST, "No se pudo leer el archivo."),
            }
        }
    }

    let Some(bytes) = file_bytes else {
        return api_error(StatusCode::BAD_REQUEST, "Falta el archivo.");
    };

    match analizar_recibo_con_ia(
        &state.settings,
        &state.http_client,
        &state.currency_cache,
        &bytes,
        &content_type,
        "",
        filename.as_deref(),
    )
    .await
    {
        Ok(extracted) => {
            match insertar_transaccion(
                &state.settings.db_path,
                extracted["monto"].as_f64().unwrap_or(0.0),
                extracted["tipo"].as_str().unwrap_or("egreso"),
                extracted["categoria"].as_str().unwrap_or("Otros"),
                extracted["descripcion"].as_str().unwrap_or(""),
                extracted["fecha"].as_str(),
                extracted["moneda_original"].as_str().unwrap_or("PEN"),
                extracted["monto_original"].as_f64(),
                extracted["media_hash"].as_str(),
            ) {
                Ok(tx) => {
                    let mut val = serde_json::to_value(&tx).unwrap_or(json!({}));
                    state.ws_manager.broadcast("transactions_updated", val.clone()).await;
                    if let Some(obj) = val.as_object_mut() {
                        obj.insert(
                            "duplicate_warning".to_string(),
                            json!(extracted["duplicate_warning"].as_str().unwrap_or("")),
                        );
                    }
                    (StatusCode::CREATED, Json(val)).into_response()
                }
                Err(e) => {
                    tracing::error!("Error guardando recibo: {e}");
                    api_error(StatusCode::INTERNAL_SERVER_ERROR, "No se pudo analizar el recibo con IA.")
                }
            }
        }
        Err(e) if e.contains("vacío") || e.contains("compatible") || e.contains("límite") => {
            api_error(StatusCode::BAD_REQUEST, e)
        }
        Err(e) => {
            tracing::error!("Error al escanear recibo: {e}");
            api_error(StatusCode::INTERNAL_SERVER_ERROR, "No se pudo analizar el recibo con IA.")
        }
    }
}

async fn listar_transacciones(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(q): Query<LimitQuery>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    if !(1..=500).contains(&q.limit) {
        return api_error(StatusCode::UNPROCESSABLE_ENTITY, "limit debe estar entre 1 y 500.");
    }
    match listar_transacciones_db(&state.settings.db_path, q.limit) {
        Ok(rows) => Json(rows).into_response(),
        Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn buscar_transacciones_api(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(q): Query<SearchQuery>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    if !(1..=500).contains(&q.limit) {
        return api_error(StatusCode::UNPROCESSABLE_ENTITY, "limit debe estar entre 1 y 500.");
    }
    match buscar_transacciones_db(
        &state.settings.db_path,
        q.fecha_inicio.as_deref(),
        q.fecha_fin.as_deref(),
        q.categoria.as_deref(),
        q.monto_minimo,
        q.monto_maximo,
        q.tipo.as_deref(),
        q.texto.as_deref(),
        q.limit,
    ) {
        Ok(rows) => Json(rows).into_response(),
        Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn exportar_transacciones(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(q): Query<ExportQuery>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    let rows = match buscar_transacciones_db(
        &state.settings.db_path,
        q.fecha_inicio.as_deref(),
        q.fecha_fin.as_deref(),
        q.categoria.as_deref(),
        None,
        None,
        q.tipo.as_deref(),
        None,
        5000,
    ) {
        Ok(r) => r,
        Err(e) => return api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    };
    let fmt = q.formato.trim().to_lowercase();
    let hoy = lima_today_str();
    if fmt == "xlsx" {
        match generar_xlsx_transacciones(&rows) {
            Ok(bytes) => (
                StatusCode::OK,
                [
                    (header::CONTENT_TYPE, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet".to_string()),
                    (header::CONTENT_DISPOSITION, format!("attachment; filename=\"finanzas_{hoy}.xlsx\"")),
                ],
                bytes,
            )
                .into_response(),
            Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
        }
    } else if fmt == "csv" {
        let bytes = generar_csv_transacciones(&rows);
        (
            StatusCode::OK,
            [
                (header::CONTENT_TYPE, "text/csv; charset=utf-8".to_string()),
                (header::CONTENT_DISPOSITION, format!("attachment; filename=\"finanzas_{hoy}.csv\"")),
            ],
            bytes,
        )
            .into_response()
    } else {
        api_error(StatusCode::BAD_REQUEST, "Formato inválido. Usa 'csv' o 'xlsx'.")
    }
}

async fn editar_transaccion(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(tx_id): AxumPath<String>,
    Json(trans): Json<TransactionInput>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    if let Err(msg) = trans.validate() {
        return api_error(StatusCode::UNPROCESSABLE_ENTITY, msg);
    }
    let tipo_clean = trans.tipo.trim().to_lowercase();
    if tipo_clean != "ingreso" && tipo_clean != "egreso" {
        return api_error(StatusCode::BAD_REQUEST, "Tipo de transacción inválido.");
    }
    let fecha_str = trans
        .fecha
        .as_deref()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(lima_today_str);
    let moneda = trans.moneda.as_deref().unwrap_or("PEN").trim().to_uppercase();
    let mut monto_final = trans.monto;
    let mut desc = trans.descripcion.as_deref().unwrap_or("").trim().to_string();

    if moneda != "PEN" {
        let tasa = consultar_tipo_cambio(
            &state.http_client,
            &state.currency_cache,
            &moneda,
            "PEN",
            Some(&fecha_str),
        )
        .await;
        monto_final = (trans.monto * tasa * 100.0).round() / 100.0;
        desc = format!("{desc} [Equiv. a {moneda} {:.2} con T.C. {tasa:.4}]", trans.monto)
            .trim()
            .to_string();
    }
    let cat_clean = normalizar_categoria(&trans.categoria, &tipo_clean);
    let Ok(conn) = open_db(&state.settings.db_path) else {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error de base de datos.");
    };
    let fecha_reg: Option<String> = conn
        .query_row(
            "SELECT fecha_registro FROM transactions WHERE id = ?1 AND deleted_at IS NULL",
            params![tx_id],
            |r| r.get(0),
        )
        .optional()
        .unwrap_or(None);
    let Some(fecha_registro) = fecha_reg else {
        return api_error(StatusCode::NOT_FOUND, "La transacción no existe.");
    };
    if conn
        .execute(
            "UPDATE transactions SET monto = ?1, tipo = ?2, categoria = ?3, descripcion = ?4, fecha = ?5, moneda_original = ?6, monto_original = ?7 WHERE id = ?8 AND deleted_at IS NULL",
            params![monto_final, tipo_clean, cat_clean, desc, fecha_str, moneda, trans.monto, tx_id],
        )
        .is_err()
    {
        return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Error actualizando transacción.");
    }

    let updated = TransactionResponse {
        id: tx_id,
        monto: monto_final,
        tipo: tipo_clean,
        categoria: cat_clean,
        descripcion: desc,
        fecha: fecha_str,
        fecha_registro,
        moneda: "PEN".to_string(),
    };
    state
        .ws_manager
        .broadcast("transactions_updated", serde_json::to_value(&updated).unwrap_or(json!({})))
        .await;
    Json(updated).into_response()
}

async fn listar_eliminadas(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(q): Query<LimitQuery>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    if !(1..=500).contains(&q.limit) {
        return api_error(StatusCode::UNPROCESSABLE_ENTITY, "limit debe estar entre 1 y 500.");
    }
    match listar_transacciones_eliminadas(&state.settings.db_path, q.limit) {
        Ok(rows) => Json(rows).into_response(),
        Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn restaurar_tx(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(tx_id): AxumPath<String>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    match restaurar_transaccion(&state.settings.db_path, &tx_id) {
        Ok(tx) => {
            let tx_val = serde_json::to_value(&tx).unwrap_or(json!({}));
            state.ws_manager.broadcast("transactions_updated", tx_val).await;
            state
                .ws_manager
                .broadcast("deleted_transactions_updated", json!({ "restored_id": tx_id }))
                .await;
            Json(json!({ "resultado": "restaurado", "transaction": tx })).into_response()
        }
        Err(e) if e.starts_with("NOT_FOUND:") => {
            api_error(StatusCode::NOT_FOUND, e.trim_start_matches("NOT_FOUND:"))
        }
        Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn eliminar_tx(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(tx_id): AxumPath<String>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    match archivar_transaccion(&state.settings.db_path, &tx_id) {
        Ok((status, _)) => {
            if status == "archived" {
                state
                    .ws_manager
                    .broadcast("transactions_updated", json!({ "deleted_id": tx_id }))
                    .await;
                state
                    .ws_manager
                    .broadcast("deleted_transactions_updated", json!({ "deleted_id": tx_id }))
                    .await;
            }
            Json(json!({ "resultado": status, "id": tx_id })).into_response()
        }
        Err(e) if e.starts_with("NOT_FOUND:") => {
            api_error(StatusCode::NOT_FOUND, e.trim_start_matches("NOT_FOUND:"))
        }
        Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn obtener_resumen(State(state): State<AppState>, headers: HeaderMap) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    match obtener_resumen_general(&state.settings.db_path) {
        Ok(res) => {
            let balance = res["balance_neto"].as_f64().unwrap_or(0.0);
            let nombre = &state.settings.user_display_name;
            let alerta = if balance < 0.0 {
                format!("¡Cuidado {nombre}! Tu balance neto es negativo. Estás gastando de más.")
            } else {
                format!("¡Excelente {nombre}! Tu balance financiero está saludable.")
            };
            Json(json!({
                "total_ingresos": res["total_ingresos"],
                "total_egresos": res["total_egresos"],
                "balance_neto": balance,
                "categorias": res["categorias"],
                "alerta": alerta,
            }))
            .into_response()
        }
        Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/transacciones", post(crear_transaccion).get(listar_transacciones))
        .route("/transacciones/escanear-recibo", post(escanear_recibo))
        .route("/transacciones/buscar", get(buscar_transacciones_api))
        .route("/transacciones/exportar", get(exportar_transacciones))
        .route("/transacciones/eliminadas", get(listar_eliminadas))
        .route("/transacciones/eliminadas/:tx_id/restaurar", post(restaurar_tx))
        .route("/transacciones/:tx_id", axum::routing::put(editar_transaccion).delete(eliminar_tx))
        .route("/resumen", get(obtener_resumen))
}
