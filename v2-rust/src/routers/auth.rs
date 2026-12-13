use axum::extract::{ConnectInfo, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::{routing::get, routing::post, Json, Router};
use serde::Deserialize;
use serde_json::json;
use std::net::SocketAddr;

use crate::services::auth::{
    constant_time_eq, create_session_token, extract_cookie, is_web_auth_enabled,
    verify_password, verify_session_token, SESSION_COOKIE_NAME,
};
use crate::state::{api_error, AppState};

#[derive(Deserialize)]
struct LoginRequest {
    username: String,
    password: String,
    #[serde(default = "default_true")]
    remember: bool,
}

fn default_true() -> bool {
    true
}

async fn auth_status(State(state): State<AppState>, headers: HeaderMap) -> Json<serde_json::Value> {
    if !is_web_auth_enabled(&state.settings) {
        return Json(json!({
            "auth_enabled": false,
            "authenticated": true,
            "username": state.settings.user_display_name,
        }));
    }
    let token = extract_cookie(&headers, SESSION_COOKIE_NAME);
    let username = verify_session_token(&state.settings, token.as_deref());
    Json(json!({
        "auth_enabled": true,
        "authenticated": username.is_some(),
        "username": username,
    }))
}

fn rate_keys(headers: &HeaderMap, addr: Option<SocketAddr>, username: &str) -> Vec<String> {
    let forwarded = headers
        .get("x-forwarded-for")
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.split(',').next())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    let ip = forwarded.unwrap_or_else(|| {
        addr.map(|a| a.ip().to_string())
            .unwrap_or_else(|| "unknown".to_string())
    });
    vec![format!("ip:{ip}"), format!("user:{}", username.trim().to_lowercase())]
}

async fn login(
    State(state): State<AppState>,
    addr: Option<ConnectInfo<SocketAddr>>,
    headers: HeaderMap,
    Json(body): Json<LoginRequest>,
) -> Response {
    if !is_web_auth_enabled(&state.settings) {
        return Json(json!({ "ok": true, "username": state.settings.user_display_name })).into_response();
    }

    let keys = rate_keys(&headers, addr.map(|c| c.0), &body.username);
    let retry_after = state.login_limiter.is_blocked(&keys);
    if retry_after > 0 {
        let mut resp = api_error(
            StatusCode::TOO_MANY_REQUESTS,
            "Demasiados intentos fallidos. Espera un minuto antes de volver a intentar.",
        );
        if let Ok(hv) = HeaderValue::from_str(&retry_after.to_string()) {
            resp.headers_mut().insert(header::RETRY_AFTER, hv);
        }
        return resp;
    }

    let user_ok = constant_time_eq(body.username.trim(), &state.settings.web_auth_username);
    let pass_ok = verify_password(&body.password, &state.settings.web_auth_password_hash);
    if !(user_ok && pass_ok) {
        state.login_limiter.record_failure(&keys);
        return api_error(StatusCode::UNAUTHORIZED, "Usuario o contraseña incorrectos.");
    }

    state.login_limiter.reset(&keys);
    let ttl = if body.remember { 7 * 86400 } else { 86400 };
    let token = create_session_token(&state.settings, &state.settings.web_auth_username, ttl);
    let is_https = headers
        .get("x-forwarded-proto")
        .and_then(|v| v.to_str().ok())
        .map(|s| s.eq_ignore_ascii_case("https"))
        .unwrap_or(false);

    let mut cookie = format!("{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax");
    if body.remember {
        cookie.push_str(&format!("; Max-Age={ttl}"));
    }
    if is_https {
        cookie.push_str("; Secure");
    }

    let mut resp = Json(json!({ "ok": true, "username": state.settings.web_auth_username })).into_response();
    if let Ok(hv) = HeaderValue::from_str(&cookie) {
        resp.headers_mut().insert(header::SET_COOKIE, hv);
    }
    resp
}

async fn logout() -> Response {
    let mut resp = Json(json!({ "ok": true })).into_response();
    let cookie = format!("{SESSION_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax");
    if let Ok(hv) = HeaderValue::from_str(&cookie) {
        resp.headers_mut().insert(header::SET_COOKIE, hv);
    }
    resp
}

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/auth/me", get(auth_status))
        .route("/auth/login", post(login))
        .route("/auth/logout", post(logout))
}
