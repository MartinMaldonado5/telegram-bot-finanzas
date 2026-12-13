use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;
use reqwest::Client;
use serde::Deserialize;
use serde_json::{json, Value};
use std::path::Path;

use crate::config::{lima_today_str, Settings};
use crate::services::currency::{consultar_tipo_cambio, CurrencyCache};
use crate::services::ledger::{
    buscar_duplicado_media, buscar_duplicado_reciente, calcular_sha256, normalizar_categoria,
};

pub const MAX_RECEIPT_BYTES: usize = 20 * 1024 * 1024;

#[derive(Deserialize)]
struct ExtractedReceipt {
    monto: f64,
    tipo: String,
    categoria: String,
    descripcion: String,
    fecha: String,
    #[serde(default = "default_pen")]
    moneda: String,
    #[serde(default = "default_conf")]
    confianza: String,
}

fn default_pen() -> String { "PEN".to_string() }
fn default_conf() -> String { "alta".to_string() }

pub async fn analizar_recibo_con_ia(
    settings: &Settings,
    http_client: &Client,
    currency_cache: &CurrencyCache,
    content: &[u8],
    content_type: &str,
    caption: &str,
    filename: Option<&str>,
) -> Result<Value, String> {
    if content.is_empty() {
        return Err("El archivo recibido está vacío.".to_string());
    }
    if content.len() > MAX_RECEIPT_BYTES {
        return Err("El archivo supera el límite de 20 MB para análisis.".to_string());
    }
    if settings.openai_api_key.is_empty() || settings.openai_api_key.starts_with("PEGA_AQUI") {
        return Err("OPENAI_API_KEY no está configurada en .env".to_string());
    }

    let media_hash = calcular_sha256(content);
    let dup_media = buscar_duplicado_media(&settings.db_path, &media_hash)?;
    let hoy = lima_today_str();

    let mut instrucciones = format!(
        "Analiza este comprobante, captura de pago o transferencia (Yape, Plin, banco, boleta o ticket). Determina con precisión:\n\
        - tipo: 'ingreso' si recibiste dinero o 'egreso' si pagaste o gastaste dinero.\n\
        - monto: monto total numérico positivo.\n\
        - moneda: 'PEN', 'USD' o 'EUR'. Por defecto PEN.\n\
        - categoria: una de ['Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros'].\n\
        - descripcion: comercio, persona o motivo corto y claro.\n\
        - fecha: formato AAAA-MM-DD (si no aparece en la captura, usa {hoy}).\n\
        - confianza: 'alta', 'media' o 'baja'."
    );
    if !caption.trim().is_empty() {
        instrucciones.push_str(&format!("\nNota o contexto adicional del usuario: {}", caption.trim()));
    }

    let mime = content_type
        .split(';')
        .next()
        .unwrap_or("image/jpeg")
        .trim()
        .to_lowercase();
    let b64 = B64.encode(content);
    let content_items = if mime == "application/pdf" {
        let fname = filename
            .and_then(|f| Path::new(f).file_name())
            .and_then(|s| s.to_str())
            .filter(|s| s.to_lowercase().ends_with(".pdf"))
            .unwrap_or("comprobante.pdf");
        vec![
            json!({ "type": "input_text", "text": format!("{instrucciones}\nAnaliza todas las páginas del PDF, incluidas las escaneadas.") }),
            json!({
                "type": "input_file",
                "filename": fname,
                "file_data": format!("data:application/pdf;base64,{b64}")
            }),
        ]
    } else if mime.starts_with("image/") {
        vec![
            json!({ "type": "input_text", "text": instrucciones }),
            json!({
                "type": "input_image",
                "image_url": format!("data:{mime};base64,{b64}"),
                "detail": "high"
            }),
        ]
    } else {
        return Err("El archivo debe ser una imagen compatible o un PDF.".to_string());
    };

    let body = json!({
        "model": settings.openai_vision_model,
        "reasoning": { "effort": "low" },
        "input": [{ "role": "user", "content": content_items }],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "ExtractedTransaction",
                "strict": true,
                "schema": {
                    "type": "object",
                    "properties": {
                        "monto": { "type": "number" },
                        "tipo": { "type": "string", "enum": ["ingreso", "egreso"] },
                        "categoria": { "type": "string", "enum": ["Comida", "Transporte", "Sueldo", "Hogar", "Entretenimiento", "Otros"] },
                        "descripcion": { "type": "string" },
                        "fecha": { "type": "string" },
                        "moneda": { "type": "string" },
                        "confianza": { "type": "string", "enum": ["alta", "media", "baja"] }
                    },
                    "required": ["monto", "tipo", "categoria", "descripcion", "fecha", "moneda", "confianza"],
                    "additionalProperties": false
                }
            }
        }
    });

    let url = format!("{}/responses", settings.openai_base_url.trim_end_matches('/'));
    let resp = http_client
        .post(url)
        .bearer_auth(&settings.openai_api_key)
        .json(&body)
        .send()
        .await
        .map_err(|e| format!("Error conectando con OpenAI Vision: {e}"))?;
    if !resp.status().is_success() {
        let code = resp.status();
        let text = resp.text().await.unwrap_or_default();
        return Err(format!("OpenAI Vision HTTP {code}: {}", &text[..text.len().min(200)]));
    }
    let resp_json: Value = resp.json().await.map_err(|e| e.to_string())?;
    let raw_text = resp_json
        .get("output_text")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string())
        .or_else(|| {
            resp_json["output"]
                .as_array()?
                .iter()
                .flat_map(|item| item["content"].as_array().into_iter().flatten())
                .find_map(|c| c.get("text").and_then(|t| t.as_str()).map(|s| s.to_string()))
        })
        .ok_or_else(|| "Respuesta vacía de OpenAI Vision.".to_string())?;

    let extracted: ExtractedReceipt =
        serde_json::from_str(&raw_text).map_err(|e| format!("JSON inválido de Vision: {e}"))?;

    let moneda_orig = extracted.moneda.trim().to_uppercase();
    let monto_orig = extracted.monto;
    let mut monto_pen = monto_orig;
    let mut descripcion = extracted.descripcion.trim().to_string();
    if moneda_orig != "PEN" {
        let tasa = consultar_tipo_cambio(http_client, currency_cache, &moneda_orig, "PEN", Some(&extracted.fecha)).await;
        monto_pen = (monto_orig * tasa * 100.0).round() / 100.0;
        descripcion = format!("{descripcion} [Equiv. a {moneda_orig} {monto_orig:.2} T.C. {tasa:.4}]").trim().to_string();
    }

    let categoria = normalizar_categoria(&extracted.categoria, &extracted.tipo);
    let dup_soft = if dup_media.is_none() {
        buscar_duplicado_reciente(&settings.db_path, monto_pen, &extracted.tipo, &extracted.fecha)?
    } else {
        None
    };

    let duplicate_warning = if let Some(dm) = dup_media {
        format!(
            "Posible captura duplicada: ya se registró una imagen idéntica el {} por S/ {:.2} ({}).",
            dm["fecha"].as_str().unwrap_or(""),
            dm["monto"].as_f64().unwrap_or(0.0),
            dm["descripcion"].as_str().unwrap_or("")
        )
    } else if let Some(ds) = dup_soft {
        format!(
            "Posible movimiento repetido: ya existe un {} el {} por S/ {:.2} ({}).",
            ds["tipo"].as_str().unwrap_or(""),
            ds["fecha"].as_str().unwrap_or(""),
            ds["monto"].as_f64().unwrap_or(0.0),
            ds["descripcion"].as_str().unwrap_or("")
        )
    } else {
        String::new()
    };

    Ok(json!({
        "monto": (monto_pen * 100.0).round() / 100.0,
        "tipo": extracted.tipo,
        "categoria": categoria,
        "descripcion": descripcion,
        "fecha": extracted.fecha,
        "moneda_original": moneda_orig,
        "monto_original": monto_orig,
        "confianza": extracted.confianza,
        "media_hash": media_hash,
        "duplicate_warning": duplicate_warning,
    }))
}
