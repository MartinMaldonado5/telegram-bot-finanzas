use axum::http::HeaderMap;
use base64::engine::general_purpose::{URL_SAFE, URL_SAFE_NO_PAD};
use base64::Engine;
use hmac::{Hmac, Mac};
use pbkdf2::pbkdf2_hmac;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, VecDeque};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use crate::config::Settings;

pub const SESSION_COOKIE_NAME: &str = "finanzas_session";
pub const PBKDF2_ITERATIONS: u32 = 200_000;
const LOGIN_MAX_ATTEMPTS: usize = 5;
const LOGIN_WINDOW: Duration = Duration::from_secs(60);

type HmacSha256 = Hmac<Sha256>;

#[derive(Serialize, Deserialize)]
struct SessionPayload {
    u: String,
    exp: u64,
}

#[derive(Default)]
pub struct LoginRateLimiter {
    failures: Mutex<HashMap<String, VecDeque<Instant>>>,
}

impl LoginRateLimiter {
    pub fn is_blocked(&self, keys: &[String]) -> u64 {
        let now = Instant::now();
        let mut map = self.failures.lock().unwrap_or_else(|e| e.into_inner());
        let mut retry_after = 0u64;
        for key in keys {
            if let Some(bucket) = map.get_mut(key) {
                while let Some(&front) = bucket.front() {
                    if now.duration_since(front) >= LOGIN_WINDOW {
                        bucket.pop_front();
                    } else {
                        break;
                    }
                }
                if bucket.len() >= LOGIN_MAX_ATTEMPTS {
                    if let Some(&oldest) = bucket.front() {
                        let rem = LOGIN_WINDOW.saturating_sub(now.duration_since(oldest)).as_secs() + 1;
                        retry_after = retry_after.max(rem.max(1));
                    }
                }
            }
        }
        retry_after
    }

    pub fn record_failure(&self, keys: &[String]) {
        let now = Instant::now();
        let mut map = self.failures.lock().unwrap_or_else(|e| e.into_inner());
        for key in keys {
            let bucket = map.entry(key.clone()).or_default();
            while let Some(&front) = bucket.front() {
                if now.duration_since(front) >= LOGIN_WINDOW {
                    bucket.pop_front();
                } else {
                    break;
                }
            }
            bucket.push_back(now);
        }
    }

    pub fn reset(&self, keys: &[String]) {
        let mut map = self.failures.lock().unwrap_or_else(|e| e.into_inner());
        for key in keys {
            map.remove(key);
        }
    }
}

pub fn is_web_auth_enabled(settings: &Settings) -> bool {
    !settings.web_auth_username.is_empty() && !settings.web_auth_password_hash.is_empty()
}

pub fn constant_time_eq(a: &str, b: &str) -> bool {
    let ab = a.as_bytes();
    let bb = b.as_bytes();
    let mut diff = ab.len() ^ bb.len();
    let len = ab.len().min(bb.len());
    for i in 0..len {
        diff |= (ab[i] ^ bb[i]) as usize;
    }
    diff == 0
}

pub fn verify_password(password: &str, stored_hash: &str) -> bool {
    let parts: Vec<&str> = stored_hash.splitn(3, '$').collect();
    if parts.len() != 3 || parts[0] != "pbkdf2_sha256" {
        return false;
    }
    let mut dk = [0u8; 32];
    pbkdf2_hmac::<Sha256>(password.as_bytes(), parts[1].as_bytes(), PBKDF2_ITERATIONS, &mut dk);
    constant_time_eq(&hex::encode(dk), parts[2])
}

fn signing_key(settings: &Settings) -> [u8; 32] {
    let raw = if !settings.web_auth_secret.is_empty() {
        settings.web_auth_secret.clone()
    } else {
        format!(
            "{}:{}:{}",
            settings.web_auth_username, settings.web_auth_password_hash, settings.telegram_bot_token
        )
    };
    let mut hasher = Sha256::new();
    hasher.update(raw.as_bytes());
    hasher.finalize().into()
}

pub fn create_session_token(settings: &Settings, username: &str, ttl_seconds: u64) -> String {
    let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs();
    let payload = SessionPayload {
        u: username.to_string(),
        exp: now + ttl_seconds,
    };
    let json_bytes = serde_json::to_vec(&payload).unwrap_or_default();
    let payload_b64 = URL_SAFE.encode(json_bytes);
    let key = signing_key(settings);
    let mut mac = HmacSha256::new_from_slice(&key).expect("hmac key");
    mac.update(payload_b64.as_bytes());
    let sig = hex::encode(mac.finalize().into_bytes());
    format!("{payload_b64}.{sig}")
}

pub fn verify_session_token(settings: &Settings, token: Option<&str>) -> Option<String> {
    let token = token?;
    let (payload_b64, sig_hex) = token.rsplit_once('.')?;
    let key = signing_key(settings);
    let mut mac = HmacSha256::new_from_slice(&key).ok()?;
    mac.update(payload_b64.as_bytes());
    let sig_bytes = hex::decode(sig_hex).ok()?;
    mac.verify_slice(&sig_bytes).ok()?;

    let decoded = URL_SAFE
        .decode(payload_b64)
        .or_else(|_| URL_SAFE_NO_PAD.decode(payload_b64.trim_end_matches('=')))
        .ok()?;
    let payload: SessionPayload = serde_json::from_slice(&decoded).ok()?;
    let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs();
    if payload.exp < now || payload.u != settings.web_auth_username {
        return None;
    }
    Some(payload.u)
}

pub fn extract_cookie<'a>(headers: &'a HeaderMap, name: &str) -> Option<String> {
    let cookie_header = headers.get(axum::http::header::COOKIE)?.to_str().ok()?;
    for part in cookie_header.split(';') {
        let trimmed = part.trim();
        if let Some((k, v)) = trimmed.split_once('=') {
            if k.trim() == name {
                return Some(v.trim().trim_matches('"').to_string());
            }
        }
    }
    None
}

pub fn check_web_auth(settings: &Settings, headers: &HeaderMap) -> Result<String, ()> {
    if !is_web_auth_enabled(settings) {
        return Ok(settings.user_display_name.clone());
    }
    let token = extract_cookie(headers, SESSION_COOKIE_NAME);
    verify_session_token(settings, token.as_deref()).ok_or(())
}
