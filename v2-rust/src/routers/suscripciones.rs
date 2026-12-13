use axum::extract::{Path as AxumPath, Query, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::{routing::get, routing::patch, routing::post, Json, Router};
use serde::Deserialize;

use crate::models::{SuscripcionEstadoInput, SuscripcionInput, SuscripcionPagoInput};
use crate::services::subscriptions::{
    actualizar_suscripcion, cambiar_estado_suscripcion, crear_suscripcion, historial_pagos,
    listar_suscripciones, marcar_suscripcion_pagada, resumen_suscripciones,
};
use crate::state::{api_error, require_auth, AppState};

#[derive(Deserialize)]
struct LimitQuery {
    #[serde(default = "default_limit")]
    limit: i64,
}

fn default_limit() -> i64 {
    100
}

async fn obtener_resumen_suscripciones(State(state): State<AppState>, headers: HeaderMap) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    match resumen_suscripciones(&state.settings.db_path) {
        Ok(s) => Json(s).into_response(),
        Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn obtener_suscripciones(State(state): State<AppState>, headers: HeaderMap) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    match listar_suscripciones(&state.settings.db_path) {
        Ok(list) => Json(list).into_response(),
        Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn crear_suscripcion_api(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(body): Json<SuscripcionInput>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    match crear_suscripcion(&state.settings.db_path, &body) {
        Ok(sub) => {
            state.ws_manager.broadcast("subscriptions_updated", sub.clone()).await;
            (StatusCode::CREATED, Json(sub)).into_response()
        }
        Err(e) => api_error(StatusCode::UNPROCESSABLE_ENTITY, e),
    }
}

async fn obtener_historial_pagos(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(subscription_id): AxumPath<String>,
    Query(q): Query<LimitQuery>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    match historial_pagos(&state.settings.db_path, &subscription_id, q.limit) {
        Ok(rows) => Json(rows).into_response(),
        Err(e) if e.starts_with("NOT_FOUND:") => {
            api_error(StatusCode::NOT_FOUND, e.trim_start_matches("NOT_FOUND:"))
        }
        Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn marcar_suscripcion_pagada_api(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(subscription_id): AxumPath<String>,
    Json(body): Json<SuscripcionPagoInput>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    match marcar_suscripcion_pagada(
        &state.settings.db_path,
        &state.http_client,
        &state.currency_cache,
        &subscription_id,
        body.amount,
        body.currency,
        body.paid_date,
        body.cycle_due_date,
        None,
    )
    .await
    {
        Ok(result) => {
            if result["status"].as_str() == Some("paid") {
                state
                    .ws_manager
                    .broadcast("transactions_updated", result["transaction"].clone())
                    .await;
                state
                    .ws_manager
                    .broadcast("subscriptions_updated", result["subscription"].clone())
                    .await;
            }
            Json(result).into_response()
        }
        Err(e) if e.starts_with("NOT_FOUND:") => {
            api_error(StatusCode::NOT_FOUND, e.trim_start_matches("NOT_FOUND:"))
        }
        Err(e) => api_error(StatusCode::CONFLICT, e),
    }
}

async fn editar_suscripcion_api(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(subscription_id): AxumPath<String>,
    Json(body): Json<SuscripcionInput>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    match actualizar_suscripcion(&state.settings.db_path, &subscription_id, &body) {
        Ok(sub) => {
            state.ws_manager.broadcast("subscriptions_updated", sub.clone()).await;
            Json(sub).into_response()
        }
        Err(e) if e.starts_with("NOT_FOUND:") => {
            api_error(StatusCode::NOT_FOUND, e.trim_start_matches("NOT_FOUND:"))
        }
        Err(e) => api_error(StatusCode::UNPROCESSABLE_ENTITY, e),
    }
}

async fn cambiar_estado_suscripcion_api(
    State(state): State<AppState>,
    headers: HeaderMap,
    AxumPath(subscription_id): AxumPath<String>,
    Json(body): Json<SuscripcionEstadoInput>,
) -> Response {
    if let Err(resp) = require_auth(&state, &headers) {
        return resp;
    }
    match cambiar_estado_suscripcion(&state.settings.db_path, &subscription_id, &body.status) {
        Ok(sub) => {
            state.ws_manager.broadcast("subscriptions_updated", sub.clone()).await;
            Json(sub).into_response()
        }
        Err(e) if e.starts_with("NOT_FOUND:") => {
            api_error(StatusCode::NOT_FOUND, e.trim_start_matches("NOT_FOUND:"))
        }
        Err(e) => api_error(StatusCode::UNPROCESSABLE_ENTITY, e),
    }
}

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/suscripciones/resumen", get(obtener_resumen_suscripciones))
        .route("/suscripciones", get(obtener_suscripciones).post(crear_suscripcion_api))
        .route("/suscripciones/:subscription_id/pagos", get(obtener_historial_pagos))
        .route("/suscripciones/:subscription_id/pagar", post(marcar_suscripcion_pagada_api))
        .route("/suscripciones/:subscription_id", axum::routing::put(editar_suscripcion_api))
        .route("/suscripciones/:subscription_id/estado", patch(cambiar_estado_suscripcion_api))
}
