use chrono::NaiveDate;
use serde::{Deserialize, Serialize};

pub const CATEGORIAS_PERMITIDAS: [&str; 6] = [
    "Comida",
    "Transporte",
    "Sueldo",
    "Hogar",
    "Entretenimiento",
    "Otros",
];

pub fn parse_iso_date(value: &str) -> Result<NaiveDate, String> {
    let trimmed = value.trim();
    if trimmed.len() != 10 {
        return Err("La fecha debe tener formato YYYY-MM-DD.".to_string());
    }
    NaiveDate::parse_from_str(trimmed, "%Y-%m-%d")
        .map_err(|_| "La fecha debe tener formato YYYY-MM-DD.".to_string())
}

#[derive(Debug, Deserialize)]
pub struct TransactionInput {
    pub monto: f64,
    pub tipo: String,
    pub categoria: String,
    #[serde(default)]
    pub descripcion: Option<String>,
    #[serde(default)]
    pub fecha: Option<String>,
    #[serde(default)]
    pub moneda: Option<String>,
}

impl TransactionInput {
    pub fn validate(&self) -> Result<(), String> {
        if !self.monto.is_finite() || self.monto <= 0.0 {
            return Err("El monto debe ser positivo.".to_string());
        }
        let tipo_len = self.tipo.trim().len();
        if tipo_len == 0 || tipo_len > 20 {
            return Err("Tipo de transacción inválido.".to_string());
        }
        let cat_len = self.categoria.trim().len();
        if cat_len == 0 || cat_len > 40 {
            return Err("Categoría inválida.".to_string());
        }
        if let Some(desc) = &self.descripcion {
            if desc.chars().count() > 500 {
                return Err("La descripción no puede superar 500 caracteres.".to_string());
            }
        }
        if let Some(f) = &self.fecha {
            let trimmed = f.trim();
            if !trimmed.is_empty() {
                parse_iso_date(trimmed)?;
            }
        }
        if let Some(m) = &self.moneda {
            if m.trim().len() > 10 {
                return Err("Código de moneda inválido.".to_string());
            }
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TransactionResponse {
    pub id: String,
    pub monto: f64,
    pub tipo: String,
    pub categoria: String,
    pub descripcion: String,
    pub fecha: String,
    pub fecha_registro: String,
    pub moneda: String,
}

#[derive(Debug, Deserialize)]
pub struct DeudaInput {
    pub persona: String,
    pub monto: f64,
    pub tipo: String,
    #[serde(default)]
    pub descripcion: Option<String>,
}

impl DeudaInput {
    pub fn validate(&self) -> Result<(), String> {
        let p = self.persona.trim();
        if p.is_empty() || p.chars().count() > 120 {
            return Err("Persona inválida.".to_string());
        }
        if !self.monto.is_finite() || self.monto <= 0.0 {
            return Err("El monto debe ser positivo.".to_string());
        }
        if self.tipo != "debo" && self.tipo != "me_deben" {
            return Err("Tipo de deuda debe ser 'debo' o 'me_deben'.".to_string());
        }
        if let Some(d) = &self.descripcion {
            if d.chars().count() > 500 {
                return Err("La descripción supera 500 caracteres.".to_string());
            }
        }
        Ok(())
    }
}

#[derive(Debug, Deserialize)]
pub struct RecordatorioInput {
    pub titulo: String,
    pub fecha: String,
    #[serde(default)]
    pub descripcion: Option<String>,
}

impl RecordatorioInput {
    pub fn validate(&self) -> Result<(), String> {
        let t = self.titulo.trim();
        if t.is_empty() || t.chars().count() > 160 {
            return Err("Título inválido.".to_string());
        }
        parse_iso_date(&self.fecha)?;
        if let Some(d) = &self.descripcion {
            if d.chars().count() > 500 {
                return Err("La descripción supera 500 caracteres.".to_string());
            }
        }
        Ok(())
    }
}

#[derive(Debug, Deserialize)]
pub struct SuscripcionInput {
    pub service_name: String,
    #[serde(default)]
    pub plan_name: String,
    pub amount: f64,
    #[serde(default = "default_pen")]
    pub currency: String,
    #[serde(default = "default_interval")]
    pub billing_interval: i64,
    #[serde(default = "default_unit")]
    pub billing_unit: String,
    pub next_due: String,
    #[serde(default)]
    pub start_date: Option<String>,
    #[serde(default = "default_category")]
    pub category: String,
    #[serde(default = "default_reminder_days")]
    pub reminder_days_before: i64,
    #[serde(default)]
    pub notes: String,
}

fn default_pen() -> String { "PEN".to_string() }
fn default_interval() -> i64 { 1 }
fn default_unit() -> String { "month".to_string() }
fn default_category() -> String { "Entretenimiento".to_string() }
fn default_reminder_days() -> i64 { 3 }

#[derive(Debug, Deserialize)]
pub struct SuscripcionEstadoInput {
    pub status: String,
}

#[derive(Debug, Deserialize)]
pub struct SuscripcionPagoInput {
    #[serde(default)]
    pub amount: Option<f64>,
    #[serde(default)]
    pub currency: Option<String>,
    #[serde(default)]
    pub paid_date: Option<String>,
    #[serde(default)]
    pub cycle_due_date: Option<String>,
}
