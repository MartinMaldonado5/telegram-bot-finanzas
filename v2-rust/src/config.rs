use chrono::{DateTime, FixedOffset, Utc};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};

pub fn lima_offset() -> FixedOffset {
    FixedOffset::west_opt(5 * 3600).expect("valid UTC-5 offset")
}

pub fn lima_now() -> DateTime<FixedOffset> {
    Utc::now().with_timezone(&lima_offset())
}

pub fn lima_today_str() -> String {
    lima_now().format("%Y-%m-%d").to_string()
}

fn load_env_file(path: &Path) {
    let Ok(content) = fs::read_to_string(path) else {
        return;
    };
    for raw_line in content.lines() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let Some((k, v)) = line.split_once('=') else {
            continue;
        };
        let key = k.trim();
        let val = v.trim().trim_matches(|c| c == '\'' || c == '"');
        if !key.is_empty() && env::var_os(key).is_none() {
            env::set_var(key, val);
        }
    }
}

fn env_str(key: &str, default: &str) -> String {
    match env::var(key) {
        Ok(v) => {
            let trimmed = v.trim().trim_matches(|c| c == '\'' || c == '"').trim().to_string();
            if trimmed.is_empty() {
                default.to_string()
            } else {
                trimmed
            }
        }
        Err(_) => default.to_string(),
    }
}

#[derive(Clone, Debug)]
pub struct Settings {
    pub telegram_bot_token: String,
    pub openai_api_key: String,
    pub openai_model: String,
    pub openai_vision_model: String,
    pub openai_transcribe_model: String,
    pub openai_base_url: String,
    pub telegram_api_base: String,
    pub telegram_allowed_chat_id: Option<i64>,
    pub user_display_name: String,
    pub web_auth_username: String,
    pub web_auth_password_hash: String,
    pub web_auth_secret: String,
    pub db_path: PathBuf,
    pub templates_dir: PathBuf,
    pub host: String,
    pub port: u16,
}

impl Settings {
    pub fn from_env() -> Self {
        let cwd = env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
        load_env_file(&cwd.join(".env"));
        if let Some(parent) = cwd.parent() {
            load_env_file(&parent.join(".env"));
        }

        let allowed_chat = env::var("TELEGRAM_ALLOWED_CHAT_ID")
            .ok()
            .and_then(|s| s.trim().parse::<i64>().ok());

        let db_default = cwd.join("data").join("finanzas.db");
        let db_path = env::var("FINANZAS_DB_PATH")
            .ok()
            .filter(|s| !s.trim().is_empty())
            .map(PathBuf::from)
            .unwrap_or(db_default);

        let port = env_str("PORT", "8001").parse::<u16>().unwrap_or(8001);

        Self {
            telegram_bot_token: env_str("TELEGRAM_BOT_TOKEN", ""),
            openai_api_key: env_str("OPENAI_API_KEY", ""),
            openai_model: env_str("OPENAI_MODEL", "gpt-4o-mini"),
            openai_vision_model: env_str("OPENAI_VISION_MODEL", "gpt-6-luna"),
            openai_transcribe_model: env_str("OPENAI_TRANSCRIBE_MODEL", "whisper-1"),
            openai_base_url: env_str("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            telegram_api_base: env_str("TELEGRAM_API_BASE", "https://api.telegram.org"),
            telegram_allowed_chat_id: allowed_chat,
            user_display_name: env_str("USER_DISPLAY_NAME", "Usuario"),
            web_auth_username: env_str("WEB_AUTH_USERNAME", ""),
            web_auth_password_hash: env_str("WEB_AUTH_PASSWORD_HASH", ""),
            web_auth_secret: env_str("WEB_AUTH_SECRET", ""),
            db_path,
            templates_dir: cwd.join("templates"),
            host: env_str("HOST", "0.0.0.0"),
            port,
        }
    }

    pub fn telegram_configured(&self) -> bool {
        !self.telegram_bot_token.is_empty() && !self.telegram_bot_token.starts_with("PEGA_AQUI")
    }

    pub fn telegram_api_url(&self) -> String {
        format!("{}/bot{}", self.telegram_api_base.trim_end_matches('/'), self.telegram_bot_token)
    }

    pub fn telegram_file_url(&self) -> String {
        format!("{}/file/bot{}", self.telegram_api_base.trim_end_matches('/'), self.telegram_bot_token)
    }
}
