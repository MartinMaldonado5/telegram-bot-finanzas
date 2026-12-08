import contextvars
import json
import uuid
from datetime import timedelta
from typing import Any, Dict, List, Optional

from langchain_core.tools import tool

from config import logger, obtener_fecha_hora_lima
from database import get_db
from services.currency import consultar_tipo_cambio
from services.ledger import (
    buscar_duplicado_reciente,
    buscar_transacciones_db,
    normalizar_categoria,
    obtener_resumen_general,
)
from services.ws_manager import ws_manager

# Contexto por ejecución del agente para asociar borradores al chat_id actual
current_chat_id_var: contextvars.ContextVar[int] = contextvars.ContextVar("current_chat_id", default=0)
created_drafts_var: contextvars.ContextVar[Optional[List[Dict[str, Any]]]] = contextvars.ContextVar(
    "created_drafts", default=None
)


async def crear_borrador_transaccion(
    chat_id: int,
    monto: float,
    tipo: str,
    categoria: str,
    descripcion: str = "",
    fecha: Optional[str] = None,
    moneda_original: str = "PEN",
    monto_original: Optional[float] = None,
    media_hash: Optional[str] = None,
    duplicate_warning: str = "",
) -> Dict[str, Any]:
    """Crea un borrador pendiente en SQLite para confirmación por botones en Telegram."""
    tipo_clean = tipo.lower().strip()
    cat_clean = normalizar_categoria(categoria, tipo_clean)
    fecha_str = fecha or obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    draft_id = uuid.uuid4().hex[:12]

    payload = {
        "monto": round(float(monto), 2),
        "tipo": tipo_clean,
        "categoria": cat_clean,
        "descripcion": (descripcion or "").strip(),
        "fecha": fecha_str,
        "moneda_original": moneda_original.upper(),
        "monto_original": float(monto_original) if monto_original is not None else round(float(monto), 2),
    }

    now_iso = obtener_fecha_hora_lima().isoformat()
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO pending_actions
                (id, chat_id, action_type, payload_json, media_hash, duplicate_warning, status, created_at)
            VALUES (?, ?, 'transaction', ?, ?, ?, 'pending', ?)
            """,
            (
                draft_id,
                chat_id,
                json.dumps(payload, ensure_ascii=False),
                media_hash,
                duplicate_warning,
                now_iso,
            ),
        )
        await db.commit()

    return {
        "id": draft_id,
        "chat_id": chat_id,
        "payload": payload,
        "media_hash": media_hash,
        "duplicate_warning": duplicate_warning,
        "status": "pending",
    }


@tool
async def proponer_transaccion(
    monto: float,
    tipo: str,
    categoria: str,
    descripcion: str = "",
    fecha: Optional[str] = None,
    moneda: str = "PEN",
) -> str:
    """
    Prepara una vista previa de transacción (ingreso o egreso) para que el usuario la confirme con botones en Telegram.
    Úsala siempre que el usuario quiera registrar un gasto, compra o ingreso.
    Args:
        monto: Monto numérico positivo.
        tipo: 'ingreso' o 'egreso'.
        categoria: Una de 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros'.
        descripcion: Comercio o detalle corto.
        fecha: Fecha en formato YYYY-MM-DD (si no se indica, usar hoy).
        moneda: Código de moneda de 3 letras (PEN, USD, EUR). Por defecto PEN.
    """
    if monto <= 0:
        return "Error: El monto debe ser mayor a cero."
    tipo_clean = tipo.lower().strip()
    if tipo_clean not in ("ingreso", "egreso"):
        return "Error: El tipo debe ser 'ingreso' o 'egreso'."

    fecha_str = fecha or obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    moneda_clean = (moneda or "PEN").upper().strip()
    monto_pen = float(monto)
    desc_clean = (descripcion or "").strip()

    if moneda_clean != "PEN":
        try:
            tasa = await consultar_tipo_cambio(moneda_clean, "PEN", fecha=fecha_str)
            monto_pen = round(float(monto) * tasa, 2)
            desc_clean = f"{desc_clean} [Equiv. a {moneda_clean} {float(monto):.2f} T.C. {tasa:.4f}]".strip()
        except Exception as exc:
            logger.error(f"Error al convertir moneda en proponer_transaccion: {exc}")

    dup = await buscar_duplicado_reciente(monto_pen, tipo_clean, fecha_str)
    dup_msg = ""
    if dup:
        dup_msg = (
            f"Ya existe un {dup['tipo']} el {dup['fecha']} por S/ {float(dup['monto']):.2f} "
            f"({dup.get('descripcion', '')})."
        )

    chat_id = current_chat_id_var.get()
    draft = await crear_borrador_transaccion(
        chat_id=chat_id,
        monto=monto_pen,
        tipo=tipo_clean,
        categoria=categoria,
        descripcion=desc_clean,
        fecha=fecha_str,
        moneda_original=moneda_clean,
        monto_original=float(monto),
        duplicate_warning=dup_msg,
    )

    drafts_list = created_drafts_var.get()
    if drafts_list is not None:
        drafts_list.append(draft)

    return json.dumps(
        {
            "estado": "vista_previa_creada",
            "draft_id": draft["id"],
            **draft["payload"],
            "duplicate_warning": dup_msg,
        },
        ensure_ascii=False,
    )


@tool
async def consultar_balance_actual() -> str:
    """Consulta el resumen general: total de ingresos, total de egresos y balance neto actual."""
    resumen = await obtener_resumen_general()
    return (
        f"Balance Actual:\n"
        f"- Total Ingresos: S/ {resumen['total_ingresos']:.2f}\n"
        f"- Total Egresos: S/ {resumen['total_egresos']:.2f}\n"
        f"- Balance Neto: S/ {resumen['balance_neto']:.2f}"
    )


@tool
async def listar_movimientos_recientes(limite: int = 5) -> str:
    """Lista las transacciones más recientes registradas en SQLite."""
    limite = max(1, min(int(limite), 25))
    async with get_db() as db:
        cur = await db.execute(
            "SELECT fecha, tipo, categoria, monto, descripcion "
            "FROM transactions ORDER BY fecha DESC, fecha_registro DESC LIMIT ?",
            (limite,),
        )
        rows = await cur.fetchall()
    if not rows:
        return "No tienes movimientos registrados todavía."
    lines = []
    for r in rows:
        signo = "+" if r["tipo"] == "ingreso" else "-"
        desc = f" ({r['descripcion']})" if r["descripcion"] else ""
        lines.append(f"- [{r['fecha']}] {signo}S/ {float(r['monto']):.2f} | {r['categoria']}{desc}")
    return "\n".join(lines)


@tool
async def buscar_transaccion_extrema(tipo: str = "egreso", orden: str = "mayor") -> str:
    """Encuentra la transacción de mayor o menor monto según tipo ('ingreso' o 'egreso')."""
    tipo_clean = tipo.lower().strip()
    if tipo_clean not in ("ingreso", "egreso"):
        return "Error: tipo debe ser 'ingreso' o 'egreso'."
    order_sql = "DESC" if orden.lower().strip() != "menor" else "ASC"
    async with get_db() as db:
        cur = await db.execute(
            f"SELECT fecha, categoria, monto, descripcion FROM transactions "
            f"WHERE tipo = ? ORDER BY monto {order_sql} LIMIT 1",
            (tipo_clean,),
        )
        row = await cur.fetchone()
    if not row:
        return f"No hay transacciones de tipo {tipo_clean} registradas."
    return (
        f"El {tipo_clean} {orden} fue el {row['fecha']} en '{row['categoria']}' "
        f"por S/ {float(row['monto']):.2f} ({row['descripcion'] or 'Sin descripción'})."
    )


@tool
async def obtener_resumen_por_categorias() -> str:
    """Retorna el desglose de ingresos, egresos y cantidad de movimientos por categoría."""
    resumen = await obtener_resumen_general()
    cats = resumen.get("categorias", {})
    if not cats:
        return "No hay datos categorizados aún."
    lines = ["Desglose por categorías:"]
    for cat, info in cats.items():
        lines.append(
            f"- {cat}: Ingresos S/ {info['ingresos']:.2f} | "
            f"Egresos S/ {info['egresos']:.2f} ({info['count']} mov.)"
        )
    return "\n".join(lines)


@tool
async def ejecutar_consulta_financiera(
    fecha_inicio: Optional[str] = None,
    fecha_fin: Optional[str] = None,
    tipo: Optional[str] = None,
    categoria: Optional[str] = None,
    texto_buscar: Optional[str] = None,
    monto_minimo: Optional[float] = None,
    monto_maximo: Optional[float] = None,
) -> str:
    """Realiza búsquedas filtradas sobre transacciones por fechas, tipo, categoría, texto o rango de monto."""
    rows = await buscar_transacciones_db(
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        categoria=categoria,
        monto_minimo=monto_minimo,
        monto_maximo=monto_maximo,
        tipo=tipo,
        texto_buscar=texto_buscar,
        limit=25,
    )
    if not rows:
        return "No se encontraron transacciones con esos filtros."
    total = sum(float(r["monto"]) for r in rows)
    lines = [f"Encontrados {len(rows)} movimientos (Suma: S/ {total:.2f}):"]
    for r in rows[:15]:
        signo = "+" if r["tipo"] == "ingreso" else "-"
        lines.append(
            f"- [{r['fecha']}] {signo}S/ {float(r['monto']):.2f} | {r['categoria']} - {r.get('descripcion', '')}"
        )
    return "\n".join(lines)


@tool
async def registrar_deuda(persona: str, monto: float, tipo: str, descripcion: str = "") -> str:
    """Registra una deuda o préstamo entre personas. tipo debe ser 'debo' o 'me_deben'."""
    if monto <= 0:
        return "Error: El monto debe ser positivo."
    tipo_clean = tipo.lower().strip()
    if tipo_clean not in ("debo", "me_deben"):
        return "Error: tipo debe ser 'debo' o 'me_deben'."
    debt_id = uuid.uuid4().hex[:16]
    fecha_reg = obtener_fecha_hora_lima().isoformat()
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO debts (id, persona, monto, tipo, descripcion, fecha_registro, activo)
            VALUES (?, ?, ?, ?, ?, ?, 1)
            """,
            (debt_id, persona.strip(), float(monto), tipo_clean, (descripcion or "").strip(), fecha_reg),
        )
        await db.commit()
    await ws_manager.broadcast("debts_updated", {"id": debt_id})
    label = f"Le debes a {persona}" if tipo_clean == "debo" else f"{persona} te debe"
    return f"Deuda registrada: {label} S/ {float(monto):.2f} ({descripcion or 'Sin detalle'})."


@tool
async def listar_deudas() -> str:
    """Lista todas las deudas y préstamos activos (lo que debes y lo que te deben)."""
    async with get_db() as db:
        cur = await db.execute(
            "SELECT persona, monto, tipo, descripcion FROM debts WHERE activo = 1 ORDER BY fecha_registro DESC"
        )
        rows = await cur.fetchall()
    if not rows:
        return "No tienes deudas activas registradas."
    lines = []
    for r in rows:
        etiqueta = "Debes a" if r["tipo"] == "debo" else "Te debe"
        desc = f" ({r['descripcion']})" if r["descripcion"] else ""
        lines.append(f"- {etiqueta} {r['persona']}: S/ {float(r['monto']):.2f}{desc}")
    return "\n".join(lines)


@tool
async def registrar_recordatorio(titulo: str, fecha: str, descripcion: str = "") -> str:
    """Programa un recordatorio de pago futuro (servicios, suscripciones, alquiler) con fecha YYYY-MM-DD."""
    rec_id = uuid.uuid4().hex[:16]
    fecha_reg = obtener_fecha_hora_lima().isoformat()
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO reminders (id, titulo, fecha, descripcion, fecha_registro, activo, notificado)
            VALUES (?, ?, ?, ?, ?, 1, 0)
            """,
            (rec_id, titulo.strip(), fecha.strip(), (descripcion or "").strip(), fecha_reg),
        )
        await db.commit()
    await ws_manager.broadcast("reminders_updated", {"id": rec_id})
    return f"Recordatorio programado: '{titulo}' para el {fecha}."


@tool
async def listar_recordatorios() -> str:
    """Lista los recordatorios pendientes activos."""
    async with get_db() as db:
        cur = await db.execute(
            "SELECT titulo, fecha, descripcion FROM reminders WHERE activo = 1 ORDER BY fecha ASC"
        )
        rows = await cur.fetchall()
    if not rows:
        return "No tienes recordatorios pendientes."
    lines = []
    for r in rows:
        desc = f" ({r['descripcion']})" if r["descripcion"] else ""
        lines.append(f"- [{r['fecha']}] {r['titulo']}{desc}")
    return "\n".join(lines)


@tool
async def calcular_fecha_relativa(dias_diferencia: int = 0) -> str:
    """Calcula una fecha exacta YYYY-MM-DD sumando o restando días respecto a hoy en Lima."""
    fecha = obtener_fecha_hora_lima() + timedelta(days=int(dias_diferencia))
    return fecha.strftime("%Y-%m-%d")


@tool
async def obtener_tipo_cambio(moneda_origen: str = "USD", moneda_destino: str = "PEN", fecha: Optional[str] = None) -> str:
    """Consulta el tipo de cambio actual o histórico (BCRP/mercado) entre monedas."""
    tasa = await consultar_tipo_cambio(moneda_origen, moneda_destino, fecha=fecha)
    return f"1 {moneda_origen.upper()} = {tasa:.4f} {moneda_destino.upper()}"


@tool
async def guardar_dato_perfil(clave: str, valor: str) -> str:
    """Guarda una preferencia o dato personal del usuario en SQLite."""
    now_iso = obtener_fecha_hora_lima().isoformat()
    async with get_db() as db:
        await db.execute(
            "INSERT OR REPLACE INTO user_profile (clave, valor, updated_at) VALUES (?, ?, ?)",
            (clave.strip(), valor.strip(), now_iso),
        )
        await db.commit()
    return f"Preferencia guardada: {clave} = {valor}"


@tool
async def obtener_datos_perfil() -> str:
    """Lista las preferencias guardadas del usuario."""
    async with get_db() as db:
        cur = await db.execute("SELECT clave, valor FROM user_profile ORDER BY clave ASC")
        rows = await cur.fetchall()
    if not rows:
        return "No hay preferencias guardadas aún."
    return "\n".join(f"- {r['clave']}: {r['valor']}" for r in rows)


ALL_TOOLS = [
    proponer_transaccion,
    consultar_balance_actual,
    listar_movimientos_recientes,
    buscar_transaccion_extrema,
    obtener_resumen_por_categorias,
    ejecutar_consulta_financiera,
    registrar_deuda,
    listar_deudas,
    registrar_recordatorio,
    listar_recordatorios,
    calcular_fecha_relativa,
    obtener_tipo_cambio,
    guardar_dato_perfil,
    obtener_datos_perfil,
]
