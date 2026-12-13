mod bot;
mod config;
mod db;
mod models;
mod routers;
mod services;
mod state;

use axum::body::Body;
use axum::http::{header, HeaderValue, Method, Request, StatusCode};
use axum::middleware::{self, Next};
use axum::response::Response;
use axum::Router;
use reqwest::Client;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::watch;

use crate::bot::telegram::run_telegram_polling;
use crate::config::Settings;
use crate::db::init_db;
use crate::services::auth::LoginRateLimiter;
use crate::services::currency::CurrencyCache;
use crate::services::scheduler::run_reminder_scheduler;
use crate::services::ws::WsManager;
use crate::state::{api_error, AppState};

const CSP_POLICY: &str = "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com; font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com; img-src 'self' data: blob:; connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'";

fn parse_origin_host(origin: &str) -> Option<String> {
    let after_scheme = origin.split_once("://")?.1;
    let authority = after_scheme.split('/').next()?;
    Some(authority.to_lowercase())
}

async fn security_and_origin_middleware(req: Request<Body>, next: Next) -> Response {
    if matches!(
        *req.method(),
        Method::POST | Method::PUT | Method::PATCH | Method::DELETE
    ) {
        if let Some(origin_val) = req.headers().get(header::ORIGIN).and_then(|v| v.to_str().ok()) {
            let origin_host = parse_origin_host(origin_val).unwrap_or_default();
            let expected_host = req
                .headers()
                .get("x-forwarded-host")
                .or_else(|| req.headers().get(header::HOST))
                .and_then(|v| v.to_str().ok())
                .and_then(|s| s.split(',').next())
                .map(|s| s.trim().to_lowercase())
                .unwrap_or_default();
            if !expected_host.is_empty() && origin_host != expected_host {
                return api_error(StatusCode::FORBIDDEN, "Origen no permitido.");
            }
        }
    }

    let mut resp = next.run(req).await;
    let headers = resp.headers_mut();
    headers.entry("x-content-type-options").or_insert(HeaderValue::from_static("nosniff"));
    headers.entry("x-frame-options").or_insert(HeaderValue::from_static("DENY"));
    headers.entry("referrer-policy").or_insert(HeaderValue::from_static("same-origin"));
    headers.entry("permissions-policy").or_insert(HeaderValue::from_static("camera=(), microphone=(), geolocation=()"));
    headers.entry("content-security-policy").or_insert(HeaderValue::from_static(CSP_POLICY));
    resp
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()))
        .init();

    let settings = Settings::from_env();
    init_db(&settings.db_path).expect("Error inicializando SQLite");
    tracing::info!("Base de datos SQLite inicializada en: {:?}", settings.db_path);

    let http_client = Client::builder()
        .timeout(Duration::from_secs(60))
        .build()
        .expect("reqwest client");

    let state = AppState {
        settings: settings.clone(),
        http_client: http_client.clone(),
        ws_manager: WsManager::new(),
        currency_cache: Arc::new(CurrencyCache::default()),
        login_limiter: Arc::new(LoginRateLimiter::default()),
    };

    let (stop_tx, stop_rx) = watch::channel(false);
    let polling_handle = tokio::spawn(run_telegram_polling(
        settings.clone(),
        http_client.clone(),
        state.currency_cache.clone(),
        state.ws_manager.clone(),
        stop_rx.clone(),
    ));
    let scheduler_handle = tokio::spawn(run_reminder_scheduler(
        settings.clone(),
        http_client,
        stop_rx,
    ));

    let app = Router::new()
        .merge(routers::web_ui::router())
        .merge(routers::auth::router())
        .merge(routers::transacciones::router())
        .merge(routers::deudas_recordatorios::router())
        .merge(routers::suscripciones::router())
        .merge(routers::ws::router())
        .layer(middleware::from_fn(security_and_origin_middleware))
        .with_state(state);

    let addr: SocketAddr = format!("{}:{}", settings.host, settings.port)
        .parse()
        .expect("valid bind address");
    tracing::info!("Servidor Rust escuchando en http://{addr}");

    let listener = tokio::net::TcpListener::bind(addr)
        .await
        .expect("bind tcp port");

    axum::serve(
        listener,
        app.into_make_service_with_connect_info::<SocketAddr>(),
    )
    .with_graceful_shutdown(async {
        let _ = tokio::signal::ctrl_c().await;
    })
    .await
    .expect("axum serve");

    let _ = stop_tx.send(true);
    let _ = polling_handle.await;
    let _ = scheduler_handle.await;
}
