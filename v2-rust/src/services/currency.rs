use chrono::{Duration as ChronoDuration, NaiveDate};
use reqwest::Client;
use serde_json::Value;
use std::collections::HashMap;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use crate::config::lima_today_str;

const LIVE_TTL: Duration = Duration::from_secs(900);
const HIST_TTL: Duration = Duration::from_secs(86400);
const MAX_CACHE: usize = 256;

#[derive(Default)]
pub struct CurrencyCache {
    entries: Mutex<HashMap<(String, String, String), (f64, Instant)>>,
}

impl CurrencyCache {
    fn get(&self, key: &(String, String, String)) -> Option<f64> {
        let now = Instant::now();
        let mut map = self.entries.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(&(rate, exp)) = map.get(key) {
            if now < exp {
                return Some(rate);
            }
            map.remove(key);
        }
        None
    }

    fn set(&self, key: (String, String, String), rate: f64, ttl: Duration) {
        let mut map = self.entries.lock().unwrap_or_else(|e| e.into_inner());
        if map.len() >= MAX_CACHE {
            if let Some(first_key) = map.keys().next().cloned() {
                map.remove(&first_key);
            }
        }
        map.insert(key, (rate, Instant::now() + ttl));
    }
}

pub async fn consultar_tipo_cambio(
    client: &Client,
    cache: &CurrencyCache,
    moneda_origen: &str,
    moneda_destino: &str,
    fecha: Option<&str>,
) -> f64 {
    let origen = moneda_origen.trim().to_uppercase();
    let destino = moneda_destino.trim().to_uppercase();
    if origen == destino {
        return 1.0;
    }

    let today_str = lima_today_str();
    let is_historical = fecha.map(|f| f < today_str.as_str()).unwrap_or(false);
    let fecha_key = if is_historical {
        fecha.unwrap_or(&today_str).trim().to_string()
    } else {
        format!("live:{today_str}")
    };
    let cache_key = (origen.clone(), destino.clone(), fecha_key);
    if let Some(rate) = cache.get(&cache_key) {
        return rate;
    }

    if !is_historical {
        let url = format!("https://open.er-api.com/v6/latest/{origen}");
        if let Ok(resp) = client.get(url).timeout(Duration::from_secs(10)).send().await {
            if resp.status().is_success() {
                if let Ok(data) = resp.json::<Value>().await {
                    if data.get("result").and_then(|v| v.as_str()) == Some("success") {
                        if let Some(rate) = data.get("rates").and_then(|r| r.get(&destino)).and_then(|v| v.as_f64()) {
                            cache.set(cache_key, rate, LIVE_TTL);
                            return rate;
                        }
                    }
                }
            }
        }
    } else if let Some(fecha_str) = fecha {
        let serie = match (origen.as_str(), destino.as_str()) {
            ("USD", "PEN") => Some("PD04637PD"),
            ("EUR", "PEN") => Some("PD04647PD"),
            _ => None,
        };
        if let Some(serie) = serie {
            if let Ok(dt) = NaiveDate::parse_from_str(fecha_str, "%Y-%m-%d") {
                let ini = (dt - ChronoDuration::days(7)).format("%Y-%m-%d").to_string();
                let url = format!("https://estadisticas.bcrp.gob.pe/estadisticas/series/api/{serie}/json/{ini}/{fecha_str}/esp");
                if let Ok(resp) = client
                    .get(url)
                    .header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
                    .timeout(Duration::from_secs(10))
                    .send()
                    .await
                {
                    if resp.status().is_success() {
                        if let Ok(data) = resp.json::<Value>().await {
                            if let Some(periods) = data.get("periods").and_then(|p| p.as_array()) {
                                for p in periods.iter().rev() {
                                    if let Some(val_str) = p.get("values").and_then(|v| v.as_array()).and_then(|a| a.first()).and_then(|s| s.as_str()) {
                                        if val_str != "n.d." {
                                            if let Ok(rate) = val_str.parse::<f64>() {
                                                cache.set(cache_key, rate, HIST_TTL);
                                                return rate;
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        let url = format!("https://api.frankfurter.app/{fecha_str}?from={origen}&to={destino}");
        if let Ok(resp) = client
            .get(url)
            .header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
            .timeout(Duration::from_secs(10))
            .send()
            .await
        {
            if resp.status().is_success() {
                if let Ok(data) = resp.json::<Value>().await {
                    if let Some(rate) = data.get("rates").and_then(|r| r.get(&destino)).and_then(|v| v.as_f64()) {
                        cache.set(cache_key, rate, HIST_TTL);
                        return rate;
                    }
                }
            }
        }
    }

    match (origen.as_str(), destino.as_str()) {
        ("USD", "PEN") => 3.75,
        ("EUR", "PEN") => 4.05,
        ("USD", "EUR") => 0.92,
        ("PEN", "USD") => 0.27,
        _ => 1.0,
    }
}
