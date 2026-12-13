use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::State;
use axum::http::HeaderMap;
use axum::response::Response;
use axum::{routing::get, Router};
use futures_util::{SinkExt, StreamExt};

use crate::services::auth::check_web_auth;
use crate::state::AppState;

async fn websocket_handler(
    ws: WebSocketUpgrade,
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Response {
    let authed = check_web_auth(&state.settings, &headers).is_ok();
    ws.on_upgrade(move |socket| handle_socket(socket, state, authed))
}

async fn handle_socket(mut socket: WebSocket, state: AppState, authed: bool) {
    if !authed {
        let _ = socket
            .send(Message::Close(Some(CloseFrame {
                code: 1008,
                reason: "Unauthorized".into(),
            })))
            .await;
        return;
    }

    let (conn_id, mut rx) = state.ws_manager.register().await;
    let (mut sender, mut receiver) = socket.split();

    let send_task = tokio::spawn(async move {
        while let Some(msg) = rx.recv().await {
            if sender.send(Message::Text(msg)).await.is_err() {
                break;
            }
        }
    });

    while let Some(Ok(msg)) = receiver.next().await {
        if matches!(msg, Message::Close(_)) {
            break;
        }
    }

    send_task.abort();
    state.ws_manager.unregister(conn_id).await;
}

pub fn router() -> Router<AppState> {
    Router::new().route("/ws", get(websocket_handler))
}
