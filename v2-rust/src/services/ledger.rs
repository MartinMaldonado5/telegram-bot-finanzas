use rusqlite::{params, types::Value as SqlValue, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::path::Path;
use uuid::Uuid;

use crate::config::{lima_now, lima_today_str};
use crate::db::open_db;
use crate::models::{TransactionResponse, CATEGORIAS_PERMITIDAS};

pub fn normalizar_categoria(categoria: &str, tipo: &str) -> String {
    let cat_input = categoria.trim().to_lowercase();
    let mapped = match cat_input.as_str() {
        "comida" | "comidas" | "alimento" | "alimentos" | "restaurante" | "restaurantes" | "supermercado" => Some("Comida"),
        "transporte" | "transportes" | "taxi" | "taxis" | "uber" | "bus" | "pasaje" | "pasajes" | "combustible" => Some("Transporte"),
        "sueldo" | "sueldos" | "salario" | "ingreso" | "honorarios" | "pago" | "abono" => Some("Sueldo"),
        "hogar" | "casa" | "alquiler" | "servicios" | "luz" | "agua" | "internet" => Some("Hogar"),
        "entretenimiento" | "diversion" | "diversión" | "cine" | "salida" | "ocio" | "suscripcion" | "suscripción" => Some("Entretenimiento"),
        "otros" | "otro" | "varios" => Some("Otros"),
        _ => None,
    };
    if let Some(m) = mapped {
        return m.to_string();
    }
    for allowed in CATEGORIAS_PERMITIDAS {
        if allowed.to_lowercase() == cat_input {
            return allowed.to_string();
        }
    }
    if tipo == "ingreso" && matches!(cat_input.as_str(), "yape" | "plin" | "transferencia" | "deposito" | "depósito") {
        return "Otros".to_string();
    }
    "Otros".to_string()
}

pub fn calcular_sha256(data: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(data);
    hex::encode(hasher.finalize())
}

pub fn new_short_id(len: usize) -> String {
    let hex_str = Uuid::new_v4().simple().to_string();
    hex_str.chars().take(len).collect()
}

pub fn buscar_duplicado_media(db_path: &Path, media_hash: &str) -> Result<Option<Value>, String> {
    if media_hash.is_empty() {
        return Ok(None);
    }
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let row = conn
        .query_row(
            "SELECT media_hash, transaction_id, descripcion, monto, fecha, created_at FROM processed_media WHERE media_hash = ?1",
            params![media_hash],
            |r| {
                Ok(json!({
                    "media_hash": r.get::<_, String>(0)?,
                    "transaction_id": r.get::<_, Option<String>>(1)?,
                    "descripcion": r.get::<_, String>(2)?,
                    "monto": r.get::<_, Option<f64>>(3)?,
                    "fecha": r.get::<_, Option<String>>(4)?,
                    "created_at": r.get::<_, String>(5)?,
                }))
            },
        )
        .optional()
        .map_err(|e| e.to_string())?;
    Ok(row)
}

pub fn buscar_duplicado_reciente(db_path: &Path, monto: f64, tipo: &str, fecha: &str) -> Result<Option<Value>, String> {
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let row = conn
        .query_row(
            "SELECT id, monto, tipo, categoria, descripcion, fecha FROM transactions WHERE deleted_at IS NULL AND ABS(monto - ?1) < 0.01 AND tipo = ?2 AND fecha = ?3 ORDER BY fecha_registro DESC LIMIT 1",
            params![monto, tipo.to_lowercase(), fecha],
            |r| {
                Ok(json!({
                    "id": r.get::<_, String>(0)?,
                    "monto": r.get::<_, f64>(1)?,
                    "tipo": r.get::<_, String>(2)?,
                    "categoria": r.get::<_, String>(3)?,
                    "descripcion": r.get::<_, String>(4)?,
                    "fecha": r.get::<_, String>(5)?,
                }))
            },
        )
        .optional()
        .map_err(|e| e.to_string())?;
    Ok(row)
}

#[allow(clippy::too_many_arguments)]
pub fn insertar_transaccion_en_conexion(
    conn: &Connection,
    monto: f64,
    tipo: &str,
    categoria: &str,
    descripcion: &str,
    fecha: Option<&str>,
    moneda_original: &str,
    monto_original: Option<f64>,
    media_hash: Option<&str>,
) -> Result<TransactionResponse, String> {
    let tipo_clean = tipo.trim().to_lowercase();
    if tipo_clean != "ingreso" && tipo_clean != "egreso" {
        return Err("El tipo debe ser 'ingreso' o 'egreso'.".to_string());
    }
    if !monto.is_finite() || monto <= 0.0 {
        return Err("El monto debe ser positivo.".to_string());
    }
    let cat_clean = normalizar_categoria(categoria, &tipo_clean);
    let fecha_str = fecha
        .filter(|s| !s.trim().is_empty())
        .map(|s| s.trim().to_string())
        .unwrap_or_else(lima_today_str);
    let fecha_registro = lima_now().to_rfc3339();
    let tx_id = new_short_id(16);
    let desc_clean = descripcion.trim().to_string();
    let mon_orig = moneda_original.trim().to_uppercase();
    let m_orig = monto_original.unwrap_or(monto);

    conn.execute(
        "INSERT INTO transactions (id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, media_hash)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
        params![tx_id, monto, tipo_clean, cat_clean, desc_clean, fecha_str, fecha_registro, mon_orig, m_orig, media_hash],
    )
    .map_err(|e| e.to_string())?;

    if let Some(mh) = media_hash.filter(|s| !s.is_empty()) {
        conn.execute(
            "INSERT OR REPLACE INTO processed_media (media_hash, transaction_id, descripcion, monto, fecha, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
            params![mh, tx_id, desc_clean, monto, fecha_str, fecha_registro],
        )
        .map_err(|e| e.to_string())?;
    }

    Ok(TransactionResponse {
        id: tx_id,
        monto,
        tipo: tipo_clean,
        categoria: cat_clean,
        descripcion: desc_clean,
        fecha: fecha_str,
        fecha_registro,
        moneda: "PEN".to_string(),
    })
}

#[allow(clippy::too_many_arguments)]
pub fn insertar_transaccion(
    db_path: &Path,
    monto: f64,
    tipo: &str,
    categoria: &str,
    descripcion: &str,
    fecha: Option<&str>,
    moneda_original: &str,
    monto_original: Option<f64>,
    media_hash: Option<&str>,
) -> Result<TransactionResponse, String> {
    let mut conn = open_db(db_path).map_err(|e| e.to_string())?;
    let tx_sql = conn.transaction().map_err(|e| e.to_string())?;
    let res = insertar_transaccion_en_conexion(
        &tx_sql,
        monto,
        tipo,
        categoria,
        descripcion,
        fecha,
        moneda_original,
        monto_original,
        media_hash,
    )?;
    tx_sql.commit().map_err(|e| e.to_string())?;
    Ok(res)
}

pub fn obtener_resumen_general(db_path: &Path) -> Result<Value, String> {
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let (total_ingresos, total_egresos): (f64, f64) = conn
        .query_row(
            "SELECT COALESCE(SUM(CASE WHEN tipo = 'ingreso' THEN monto ELSE 0 END), 0.0),
                    COALESCE(SUM(CASE WHEN tipo = 'egreso' THEN monto ELSE 0 END), 0.0)
             FROM transactions WHERE deleted_at IS NULL",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .map_err(|e| e.to_string())?;

    let mut stmt = conn
        .prepare(
            "SELECT categoria,
                    COALESCE(SUM(CASE WHEN tipo = 'ingreso' THEN monto ELSE 0 END), 0.0) AS ingresos,
                    COALESCE(SUM(CASE WHEN tipo = 'egreso' THEN monto ELSE 0 END), 0.0) AS egresos,
                    COUNT(*) AS count
             FROM transactions WHERE deleted_at IS NULL GROUP BY categoria",
        )
        .map_err(|e| e.to_string())?;

    let mut categorias = BTreeMap::new();
    let rows = stmt
        .query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, f64>(1)?,
                r.get::<_, f64>(2)?,
                r.get::<_, i64>(3)?,
            ))
        })
        .map_err(|e| e.to_string())?;
    for item in rows.flatten() {
        categorias.insert(
            item.0,
            json!({ "ingresos": item.1, "egresos": item.2, "count": item.3 }),
        );
    }

    Ok(json!({
        "total_ingresos": total_ingresos,
        "total_egresos": total_egresos,
        "balance_neto": total_ingresos - total_egresos,
        "categorias": categorias,
    }))
}

pub fn listar_transacciones_db(db_path: &Path, limit: i64) -> Result<Vec<TransactionResponse>, String> {
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let mut stmt = conn
        .prepare(
            "SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro
             FROM transactions WHERE deleted_at IS NULL
             ORDER BY fecha DESC, fecha_registro DESC LIMIT ?1",
        )
        .map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map(params![limit], |r| {
            Ok(TransactionResponse {
                id: r.get(0)?,
                monto: r.get(1)?,
                tipo: r.get(2)?,
                categoria: r.get(3)?,
                descripcion: r.get(4)?,
                fecha: r.get(5)?,
                fecha_registro: r.get(6)?,
                moneda: "PEN".to_string(),
            })
        })
        .map_err(|e| e.to_string())?;
    Ok(rows.filter_map(Result::ok).collect())
}

#[allow(clippy::too_many_arguments)]
pub fn buscar_transacciones_db(
    db_path: &Path,
    fecha_inicio: Option<&str>,
    fecha_fin: Option<&str>,
    categoria: Option<&str>,
    monto_minimo: Option<f64>,
    monto_maximo: Option<f64>,
    tipo: Option<&str>,
    texto_buscar: Option<&str>,
    limit: i64,
) -> Result<Vec<TransactionResponse>, String> {
    let mut clauses = vec!["deleted_at IS NULL".to_string()];
    let mut sql_params: Vec<SqlValue> = Vec::new();

    if let Some(t) = tipo.filter(|s| !s.trim().is_empty()) {
        sql_params.push(SqlValue::from(t.trim().to_string()));
        clauses.push(format!("LOWER(tipo) = LOWER(?{})", sql_params.len()));
    }
    if let Some(c) = categoria.filter(|s| !s.trim().is_empty()) {
        sql_params.push(SqlValue::from(c.trim().to_string()));
        clauses.push(format!("LOWER(categoria) = LOWER(?{})", sql_params.len()));
    }
    if let Some(min_m) = monto_minimo {
        sql_params.push(SqlValue::from(min_m));
        clauses.push(format!("monto >= ?{}", sql_params.len()));
    }
    if let Some(max_m) = monto_maximo {
        sql_params.push(SqlValue::from(max_m));
        clauses.push(format!("monto <= ?{}", sql_params.len()));
    }
    if let Some(fi) = fecha_inicio.filter(|s| !s.trim().is_empty()) {
        sql_params.push(SqlValue::from(fi.trim().to_string()));
        clauses.push(format!("fecha >= ?{}", sql_params.len()));
    }
    if let Some(ff) = fecha_fin.filter(|s| !s.trim().is_empty()) {
        sql_params.push(SqlValue::from(ff.trim().to_string()));
        clauses.push(format!("fecha <= ?{}", sql_params.len()));
    }
    if let Some(q) = texto_buscar.filter(|s| !s.trim().is_empty()) {
        let like = format!("%{}%", q.trim().to_lowercase());
        sql_params.push(SqlValue::from(like));
        let idx = sql_params.len();
        clauses.push(format!("(LOWER(descripcion) LIKE ?{idx} OR LOWER(categoria) LIKE ?{idx})"));
    }

    sql_params.push(SqlValue::from(limit));
    let limit_idx = sql_params.len();
    let sql = format!(
        "SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro
         FROM transactions WHERE {} ORDER BY fecha DESC, fecha_registro DESC LIMIT ?{}",
        clauses.join(" AND "),
        limit_idx
    );

    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let mut stmt = conn.prepare(&sql).map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map(rusqlite::params_from_iter(sql_params), |r| {
            Ok(TransactionResponse {
                id: r.get(0)?,
                monto: r.get(1)?,
                tipo: r.get(2)?,
                categoria: r.get(3)?,
                descripcion: r.get(4)?,
                fecha: r.get(5)?,
                fecha_registro: r.get(6)?,
                moneda: "PEN".to_string(),
            })
        })
        .map_err(|e| e.to_string())?;
    Ok(rows.filter_map(Result::ok).collect())
}

pub fn archivar_transaccion(db_path: &Path, tx_id: &str) -> Result<(String, Value), String> {
    let deleted_at = lima_now().to_rfc3339();
    let mut conn = open_db(db_path).map_err(|e| e.to_string())?;
    let tx_sql = conn
        .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
        .map_err(|e| e.to_string())?;

    let active_row = tx_sql
        .query_row(
            "SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, media_hash
             FROM transactions WHERE id = ?1 AND deleted_at IS NULL",
            params![tx_id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, f64>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                    r.get::<_, String>(5)?,
                    r.get::<_, String>(6)?,
                    r.get::<_, String>(7)?,
                    r.get::<_, Option<f64>>(8)?,
                    r.get::<_, Option<String>>(9)?,
                ))
            },
        )
        .optional()
        .map_err(|e| e.to_string())?;

    let Some(row) = active_row else {
        let archived = tx_sql
            .query_row(
                "SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro, deleted_at FROM deleted_transactions WHERE id = ?1",
                params![tx_id],
                |r| {
                    Ok(json!({
                        "id": r.get::<_, String>(0)?,
                        "monto": r.get::<_, f64>(1)?,
                        "tipo": r.get::<_, String>(2)?,
                        "categoria": r.get::<_, String>(3)?,
                        "descripcion": r.get::<_, String>(4)?,
                        "fecha": r.get::<_, String>(5)?,
                        "fecha_registro": r.get::<_, String>(6)?,
                        "deleted_at": r.get::<_, String>(7)?,
                    }))
                },
            )
            .optional()
            .map_err(|e| e.to_string())?;
        if let Some(a) = archived {
            return Ok(("already_archived".to_string(), a));
        }
        return Err("NOT_FOUND:La transacción no existe.".to_string());
    };

    tx_sql
        .execute(
            "INSERT INTO deleted_transactions (id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, media_hash, deleted_at, deletion_reason)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, 'user')",
            params![row.0, row.1, row.2, row.3, row.4, row.5, row.6, row.7, row.8, row.9, deleted_at],
        )
        .map_err(|e| e.to_string())?;
    tx_sql
        .execute(
            "UPDATE transactions SET deleted_at = ?1 WHERE id = ?2 AND deleted_at IS NULL",
            params![deleted_at, tx_id],
        )
        .map_err(|e| e.to_string())?;
    tx_sql.commit().map_err(|e| e.to_string())?;

    Ok((
        "archived".to_string(),
        json!({
            "id": row.0, "monto": row.1, "tipo": row.2, "categoria": row.3,
            "descripcion": row.4, "fecha": row.5, "fecha_registro": row.6,
            "deleted_at": deleted_at, "moneda": "PEN"
        }),
    ))
}

pub fn listar_transacciones_eliminadas(db_path: &Path, limit: i64) -> Result<Vec<Value>, String> {
    let safe_limit = limit.clamp(1, 500);
    let conn = open_db(db_path).map_err(|e| e.to_string())?;
    let mut stmt = conn
        .prepare(
            "SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, media_hash, deleted_at, deletion_reason
             FROM deleted_transactions ORDER BY deleted_at DESC LIMIT ?1",
        )
        .map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map(params![safe_limit], |r| {
            Ok(json!({
                "id": r.get::<_, String>(0)?,
                "monto": r.get::<_, f64>(1)?,
                "tipo": r.get::<_, String>(2)?,
                "categoria": r.get::<_, String>(3)?,
                "descripcion": r.get::<_, String>(4)?,
                "fecha": r.get::<_, String>(5)?,
                "fecha_registro": r.get::<_, String>(6)?,
                "moneda_original": r.get::<_, String>(7)?,
                "monto_original": r.get::<_, Option<f64>>(8)?,
                "media_hash": r.get::<_, Option<String>>(9)?,
                "deleted_at": r.get::<_, String>(10)?,
                "deletion_reason": r.get::<_, String>(11)?,
                "moneda": "PEN",
            }))
        })
        .map_err(|e| e.to_string())?;
    Ok(rows.filter_map(Result::ok).collect())
}

pub fn restaurar_transaccion(db_path: &Path, tx_id: &str) -> Result<TransactionResponse, String> {
    let mut conn = open_db(db_path).map_err(|e| e.to_string())?;
    let tx_sql = conn
        .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
        .map_err(|e| e.to_string())?;

    let archived = tx_sql
        .query_row(
            "SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, media_hash
             FROM deleted_transactions WHERE id = ?1",
            params![tx_id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, f64>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                    r.get::<_, String>(5)?,
                    r.get::<_, String>(6)?,
                    r.get::<_, String>(7)?,
                    r.get::<_, Option<f64>>(8)?,
                    r.get::<_, Option<String>>(9)?,
                ))
            },
        )
        .optional()
        .map_err(|e| e.to_string())?;

    let Some(a) = archived else {
        return Err("NOT_FOUND:No se encontró la transacción en la papelera.".to_string());
    };

    let exists: Option<String> = tx_sql
        .query_row("SELECT id FROM transactions WHERE id = ?1", params![tx_id], |r| r.get(0))
        .optional()
        .map_err(|e| e.to_string())?;

    if exists.is_some() {
        tx_sql
            .execute("UPDATE transactions SET deleted_at = NULL WHERE id = ?1", params![tx_id])
            .map_err(|e| e.to_string())?;
    } else {
        tx_sql
            .execute(
                "INSERT INTO transactions (id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, media_hash, deleted_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, NULL)",
                params![a.0, a.1, a.2, a.3, a.4, a.5, a.6, a.7, a.8, a.9],
            )
            .map_err(|e| e.to_string())?;
    }
    tx_sql
        .execute("DELETE FROM deleted_transactions WHERE id = ?1", params![tx_id])
        .map_err(|e| e.to_string())?;
    tx_sql.commit().map_err(|e| e.to_string())?;

    Ok(TransactionResponse {
        id: a.0,
        monto: a.1,
        tipo: a.2,
        categoria: a.3,
        descripcion: a.4,
        fecha: a.5,
        fecha_registro: a.6,
        moneda: "PEN".to_string(),
    })
}
