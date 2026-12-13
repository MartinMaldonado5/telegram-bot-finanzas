use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use reqwest::Client;
use serde_json::json;
use std::sync::Arc;

use crate::config::Settings;
use crate::services::auth::{check_web_auth, LoginRateLimiter};
use crate::services::currency::CurrencyCache;
use crate::services::ws::WsManager;

#[derive(Clone)]
pub struct AppState {
    pub settings: Settings,
    pub http_client: Client,
    pub ws_manager: WsManager,
    pub currency_cache: Arc<CurrencyCache>,
    pub login_limiter: Arc<LoginRateLimiter>,
}

pub fn api_error(status: StatusCode, detail: impl Into<String>) -> Response {
    (status, Json(json!({ "detail": detail.into() }))).into_response()
}

pub fn require_auth(state: &AppState, headers: &HeaderMap) -> Result<String, Response> {
    check_web_auth(&state.settings, headers).map_err(|_| {
        api_error(
            StatusCode::UNAUTHORIZED,
            "Sesión requerida. Inicia sesión en el panel web.",
        )
    })
}
