import hashlib
import uuid
from typing import Any, Dict, List, Optional

import aiosqlite

from config import obtener_fecha_hora_lima
from database import get_db
from models import CATEGORIAS_PERMITIDAS


class TransactionNotFoundError(ValueError):
    """The requested transaction or archived record does not exist."""


def normalizar_categoria(categoria: str, tipo: str = "egreso") -> str:
    """Mapea variaciones de texto a una de las 6 categorías estándar."""
    cat_input = (categoria or "").strip().lower()
    cat_map = {
        "comida": "Comida",
        "comidas": "Comida",
        "alimento": "Comida",
        "alimentos": "Comida",
        "restaurante": "Comida",
        "restaurantes": "Comida",
        "supermercado": "Comida",
        "transporte": "Transporte",
        "transportes": "Transporte",
        "taxi": "Transporte",
        "taxis": "Transporte",
        "uber": "Transporte",
        "bus": "Transporte",
        "pasaje": "Transporte",
        "pasajes": "Transporte",
        "combustible": "Transporte",
        "sueldo": "Sueldo",
        "sueldos": "Sueldo",
        "salario": "Sueldo",
        "ingreso": "Sueldo",
        "honorarios": "Sueldo",
        "pago": "Sueldo",
        "abono": "Sueldo",
        "hogar": "Hogar",
        "casa": "Hogar",
        "alquiler": "Hogar",
        "servicios": "Hogar",
        "luz": "Hogar",
        "agua": "Hogar",
        "internet": "Hogar",
        "entretenimiento": "Entretenimiento",
        "diversion": "Entretenimiento",
        "diversión": "Entretenimiento",
        "cine": "Entretenimiento",
        "salida": "Entretenimiento",
        "ocio": "Entretenimiento",
        "suscripcion": "Entretenimiento",
        "suscripción": "Entretenimiento",
        "otros": "Otros",
        "otro": "Otros",
        "varios": "Otros",
    }
    mapped = cat_map.get(cat_input)
    if mapped in CATEGORIAS_PERMITIDAS:
        return mapped
    for allowed in CATEGORIAS_PERMITIDAS:
        if allowed.lower() == cat_input:
            return allowed
    if tipo == "ingreso" and cat_input in ("yape", "plin", "transferencia", "deposito", "depósito"):
        return "Otros"
    return "Otros"


def calcular_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def buscar_duplicado_media(media_hash: str) -> Optional[Dict[str, Any]]:
    """Verifica si una captura/PDF con el mismo SHA-256 ya fue procesada."""
    if not media_hash:
        return None
    async with get_db() as db:
        cur = await db.execute(
            "SELECT media_hash, transaction_id, descripcion, monto, fecha, created_at "
            "FROM processed_media WHERE media_hash = ?",
            (media_hash,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def buscar_duplicado_reciente(monto: float, tipo: str, fecha: str) -> Optional[Dict[str, Any]]:
    """Detecta si ya existe una transacción idéntica por monto, tipo y fecha."""
    async with get_db() as db:
        cur = await db.execute(
            "SELECT id, monto, tipo, categoria, descripcion, fecha "
            "FROM transactions WHERE deleted_at IS NULL AND ABS(monto - ?) < 0.01 AND tipo = ? AND fecha = ? "
            "ORDER BY fecha_registro DESC LIMIT 1",
            (float(monto), tipo.lower(), fecha),
        )
        row = await cur.fetchone()
        return dict(row) if row else None


async def insertar_transaccion(
    monto: float,
    tipo: str,
    categoria: str,
    descripcion: str = "",
    fecha: Optional[str] = None,
    moneda_original: str = "PEN",
    monto_original: Optional[float] = None,
    media_hash: Optional[str] = None,
) -> Dict[str, Any]:
    """Inserta una transacción en SQLite y registra su hash si proviene de captura/PDF."""
    async with get_db() as db:
        tx = await insertar_transaccion_en_conexion(
            db,
            monto=monto,
            tipo=tipo,
            categoria=categoria,
            descripcion=descripcion,
            fecha=fecha,
            moneda_original=moneda_original,
            monto_original=monto_original,
            media_hash=media_hash,
        )
        await db.commit()
    return tx


async def insertar_transaccion_en_conexion(
    db: aiosqlite.Connection,
    monto: float,
    tipo: str,
    categoria: str,
    descripcion: str = "",
    fecha: Optional[str] = None,
    moneda_original: str = "PEN",
    monto_original: Optional[float] = None,
    media_hash: Optional[str] = None,
) -> Dict[str, Any]:
    """Inserta una transacción en una conexión abierta, para operaciones atómicas."""
    tipo_clean = tipo.lower().strip()
    if tipo_clean not in ("ingreso", "egreso"):
        raise ValueError("El tipo debe ser 'ingreso' o 'egreso'.")
    if monto <= 0:
        raise ValueError("El monto debe ser positivo.")

    cat_clean = normalizar_categoria(categoria, tipo_clean)
    fecha_str = fecha or obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    fecha_registro = obtener_fecha_hora_lima().isoformat()
    tx_id = uuid.uuid4().hex[:16]

    await db.execute(
        """
        INSERT INTO transactions
            (id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, media_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tx_id,
            float(monto),
            tipo_clean,
            cat_clean,
            (descripcion or "").strip(),
            fecha_str,
            fecha_registro,
            moneda_original.upper(),
            float(monto_original) if monto_original is not None else float(monto),
            media_hash,
        ),
    )
    if media_hash:
        await db.execute(
            """
            INSERT OR REPLACE INTO processed_media
                (media_hash, transaction_id, descripcion, monto, fecha, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (media_hash, tx_id, (descripcion or "").strip(), float(monto), fecha_str, fecha_registro),
        )

    return {
        "id": tx_id,
        "monto": float(monto),
        "tipo": tipo_clean,
        "categoria": cat_clean,
        "descripcion": (descripcion or "").strip(),
        "fecha": fecha_str,
        "fecha_registro": fecha_registro,
        "moneda": "PEN",
    }


async def obtener_resumen_general() -> Dict[str, Any]:
    """Calcula el resumen consolidado de ingresos, egresos, balance y categorías desde SQLite."""
    async with get_db() as db:
        cur = await db.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN tipo = 'ingreso' THEN monto ELSE 0 END), 0.0) AS total_ingresos,
                COALESCE(SUM(CASE WHEN tipo = 'egreso' THEN monto ELSE 0 END), 0.0) AS total_egresos
            FROM transactions
            WHERE deleted_at IS NULL
            """
        )
        totals = await cur.fetchone()
        total_ingresos = float(totals["total_ingresos"]) if totals else 0.0
        total_egresos = float(totals["total_egresos"]) if totals else 0.0

        cur_cat = await db.execute(
            """
            SELECT
                categoria,
                COALESCE(SUM(CASE WHEN tipo = 'ingreso' THEN monto ELSE 0 END), 0.0) AS ingresos,
                COALESCE(SUM(CASE WHEN tipo = 'egreso' THEN monto ELSE 0 END), 0.0) AS egresos,
                COUNT(*) AS count
            FROM transactions
            WHERE deleted_at IS NULL
            GROUP BY categoria
            """
        )
        rows = await cur_cat.fetchall()

    categorias: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        categorias[row["categoria"]] = {
            "ingresos": float(row["ingresos"]),
            "egresos": float(row["egresos"]),
            "count": int(row["count"]),
        }

    return {
        "total_ingresos": total_ingresos,
        "total_egresos": total_egresos,
        "balance_neto": total_ingresos - total_egresos,
        "categorias": categorias,
    }


async def listar_transacciones_db(limit: int = 100) -> List[Dict[str, Any]]:
    async with get_db() as db:
        cur = await db.execute(
            """
            SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro
            FROM transactions
            WHERE deleted_at IS NULL
            ORDER BY fecha DESC, fecha_registro DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cur.fetchall()
    return [{**dict(r), "moneda": "PEN"} for r in rows]


async def buscar_transacciones_db(
    fecha_inicio: Optional[str] = None,
    fecha_fin: Optional[str] = None,
    categoria: Optional[str] = None,
    monto_minimo: Optional[float] = None,
    monto_maximo: Optional[float] = None,
    tipo: Optional[str] = None,
    texto_buscar: Optional[str] = None,
    limit: int = 100,
) -> List[Dict[str, Any]]:
    clauses: List[str] = ["deleted_at IS NULL"]
    params: List[Any] = []

    if tipo:
        clauses.append("LOWER(tipo) = LOWER(?)")
        params.append(tipo.strip())
    if categoria:
        clauses.append("LOWER(categoria) = LOWER(?)")
        params.append(categoria.strip())
    if monto_minimo is not None:
        clauses.append("monto >= ?")
        params.append(float(monto_minimo))
    if monto_maximo is not None:
        clauses.append("monto <= ?")
        params.append(float(monto_maximo))
    if fecha_inicio:
        clauses.append("fecha >= ?")
        params.append(fecha_inicio.strip())
    if fecha_fin:
        clauses.append("fecha <= ?")
        params.append(fecha_fin.strip())
    if texto_buscar:
        clauses.append("(LOWER(descripcion) LIKE ? OR LOWER(categoria) LIKE ?)")
        like = f"%{texto_buscar.strip().lower()}%"
        params.extend([like, like])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    async with get_db() as db:
        cur = await db.execute(
            f"""
            SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro
            FROM transactions
            {where_sql}
            ORDER BY fecha DESC, fecha_registro DESC
            LIMIT ?
            """,
            tuple(params),
        )
        rows = await cur.fetchall()
    return [{**dict(r), "moneda": "PEN"} for r in rows]


async def archivar_transaccion(tx_id: str) -> Dict[str, Any]:
    """Soft-delete a transaction while preserving its linked payment references."""
    deleted_at = obtener_fecha_hora_lima().isoformat()
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cur = await db.execute(
                "SELECT * FROM transactions WHERE id = ? AND deleted_at IS NULL", (tx_id,)
            )
            row = await cur.fetchone()
            if not row:
                cur = await db.execute("SELECT * FROM deleted_transactions WHERE id = ?", (tx_id,))
                archived = await cur.fetchone()
                await db.rollback()
                if archived:
                    return {"status": "already_archived", "transaction": dict(archived)}
                raise TransactionNotFoundError("La transacción no existe.")

            transaction = dict(row)
            await db.execute(
                """
                INSERT INTO deleted_transactions (
                    id, monto, tipo, categoria, descripcion, fecha, fecha_registro,
                    moneda_original, monto_original, media_hash, deleted_at, deletion_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user')
                """,
                (
                    transaction["id"], transaction["monto"], transaction["tipo"],
                    transaction["categoria"], transaction["descripcion"], transaction["fecha"],
                    transaction["fecha_registro"], transaction["moneda_original"],
                    transaction["monto_original"], transaction["media_hash"], deleted_at,
                ),
            )
            await db.execute(
                "UPDATE transactions SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
                (deleted_at, tx_id),
            )
            await db.commit()
            transaction["deleted_at"] = deleted_at
            return {"status": "archived", "transaction": transaction}
        except Exception:
            await db.rollback()
            raise


async def listar_transacciones_eliminadas(limit: int = 100) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 500))
    async with get_db() as db:
        cur = await db.execute(
            """
            SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro,
                   moneda_original, monto_original, media_hash, deleted_at, deletion_reason
            FROM deleted_transactions
            ORDER BY deleted_at DESC
            LIMIT ?
            """,
            (safe_limit,),
        )
        rows = await cur.fetchall()
    return [{**dict(row), "moneda": "PEN"} for row in rows]


async def restaurar_transaccion(tx_id: str) -> Dict[str, Any]:
    """Restore an archived transaction to the active ledger atomically."""
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cur = await db.execute("SELECT * FROM deleted_transactions WHERE id = ?", (tx_id,))
            archived = await cur.fetchone()
            if not archived:
                raise TransactionNotFoundError("No se encontró la transacción en la papelera.")

            cur = await db.execute("SELECT id FROM transactions WHERE id = ?", (tx_id,))
            existing = await cur.fetchone()
            if existing:
                await db.execute(
                    "UPDATE transactions SET deleted_at = NULL WHERE id = ?", (tx_id,)
                )
            else:
                await db.execute(
                    """
                    INSERT INTO transactions (
                        id, monto, tipo, categoria, descripcion, fecha, fecha_registro,
                        moneda_original, monto_original, media_hash, deleted_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        archived["id"], archived["monto"], archived["tipo"], archived["categoria"],
                        archived["descripcion"], archived["fecha"], archived["fecha_registro"],
                        archived["moneda_original"], archived["monto_original"], archived["media_hash"],
                    ),
                )
            await db.execute("DELETE FROM deleted_transactions WHERE id = ?", (tx_id,))
            await db.commit()
        except Exception:
            await db.rollback()
            raise

    async with get_db() as db:
        cur = await db.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,))
        row = await cur.fetchone()
    if not row:
        raise TransactionNotFoundError("No se pudo restaurar la transacción.")
    return {**dict(row), "moneda": "PEN"}
