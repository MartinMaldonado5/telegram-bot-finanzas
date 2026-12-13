use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use tokio::sync::{mpsc, RwLock};

#[derive(Clone, Default)]
pub struct WsManager {
    connections: Arc<RwLock<HashMap<usize, mpsc::UnboundedSender<String>>>>,
    next_id: Arc<AtomicUsize>,
}

impl WsManager {
    pub fn new() -> Self {
        Self::default()
    }

    pub async fn register(&self) -> (usize, mpsc::UnboundedReceiver<String>) {
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let (tx, rx) = mpsc::unbounded_channel();
        self.connections.write().await.insert(id, tx);
        (id, rx)
    }

    pub async fn unregister(&self, id: usize) {
        self.connections.write().await.remove(&id);
    }

    pub async fn broadcast(&self, event: &str, data: Value) {
        let conns = self.connections.read().await;
        if conns.is_empty() {
            return;
        }
        let payload = json!({ "event": event, "data": data }).to_string();
        let mut stale = Vec::new();
        for (id, tx) in conns.iter() {
            if tx.send(payload.clone()).is_err() {
                stale.push(*id);
            }
        }
        drop(conns);
        if !stale.is_empty() {
            let mut w = self.connections.write().await;
            for id in stale {
                w.remove(&id);
            }
        }
    }
}
