import contextvars
import hashlib
import json
import uuid
from datetime import date, timedelta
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
from services.subscriptions import (
    SubscriptionError,
    cambiar_estado_suscripcion as _cambiar_estado_suscripcion,
    listar_suscripciones as _listar_suscripciones,
    marcar_suscripcion_pagada as _marcar_suscripcion_pagada,
    prepare_subscription,
    resumen_suscripciones as _resumen_suscripciones,
)
from services.ws_manager import ws_manager

# Contexto por ejecución del agente para asociar borradores al chat_id actual
current_chat_id_var: contextvars.ContextVar[int] = contextvars.ContextVar("current_chat_id", default=0)
created_drafts_var: contextvars.ContextVar[Optional[List[Dict[str, Any]]]] = contextvars.ContextVar(
    "created_drafts", default=None
)
current_source_message_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "current_source_message_id", default=None
)
confirmation_action_requested_var: contextvars.ContextVar[Optional[List[bool]]] = contextvars.ContextVar(
    "confirmation_action_requested", default=None
)
suppress_agent_reply_var: contextvars.ContextVar[Optional[List[bool]]] = contextvars.ContextVar(
    "suppress_agent_reply", default=None
)


def _subscription_action_key(service_name: str, plan_name: str) -> str:
    identity = f"{service_name.strip().casefold()}\x1f{plan_name.strip().casefold()}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _transaction_action_key(
    tipo: str, monto: float, categoria: str, descripcion: str, fecha: str
) -> str:
    identity = "\x1f".join(
        [
            tipo.strip().lower(),
            f"{round(float(monto), 2):.2f}",
            categoria.strip().casefold(),
            descripcion.strip().casefold(),
            fecha.strip(),
        ]
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _mark_confirmation_action_requested() -> None:
    state = confirmation_action_requested_var.get()
    if state is not None:
        state[0] = True


def _suppress_duplicate_agent_reply() -> None:
    state = suppress_agent_reply_var.get()
    if state is not None:
        state[0] = True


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
    source_message_id: Optional[str] = None,
    source_action_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Crea un borrador pendiente en SQLite para confirmación por botones en Telegram."""
    tipo_clean = tipo.lower().strip()
    cat_clean = normalizar_categoria(categoria, tipo_clean)
    fecha_str = fecha or obtener_fecha_hora_lima().strftime("%Y-%m-%d")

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
        await db.execute("BEGIN IMMEDIATE")
        try:
            if source_message_id and source_action_key:
                cur = await db.execute(
                    """
                    SELECT * FROM pending_actions
                    WHERE chat_id = ? AND action_type = 'transaction'
                      AND source_message_id = ? AND source_action_key = ?
                    """,
                    (chat_id, source_message_id, source_action_key),
                )
                existing = await cur.fetchone()
                if existing:
                    await db.commit()
                    return {
                        "id": existing["id"],
                        "chat_id": chat_id,
                        "kind": "transaction",
                        "payload": json.loads(existing["payload_json"]),
                        "media_hash": existing["media_hash"],
                        "duplicate_warning": existing["duplicate_warning"] or "",
                        "status": existing["status"],
                        "already_exists": True,
                    }

            draft_id = uuid.uuid4().hex[:12]
            await db.execute(
                """
                INSERT INTO pending_actions
                    (id, chat_id, action_type, payload_json, media_hash, duplicate_warning, status, created_at,
                     source_message_id, source_action_key)
                VALUES (?, ?, 'transaction', ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (
                    draft_id,
                    chat_id,
                    json.dumps(payload, ensure_ascii=False),
                    media_hash,
                    duplicate_warning,
                    now_iso,
                    source_message_id,
                    source_action_key,
                ),
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise

    return {
        "id": draft_id,
        "chat_id": chat_id,
        "kind": "transaction",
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

    fecha_str = (fecha or obtener_fecha_hora_lima().strftime("%Y-%m-%d")).strip()
    try:
        date.fromisoformat(fecha_str)
    except ValueError:
        return "Error: La fecha debe tener formato YYYY-MM-DD."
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
    source_message_id = current_source_message_id_var.get()
    action_key = _transaction_action_key(tipo_clean, monto_pen, categoria, desc_clean, fecha_str)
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
        source_message_id=source_message_id,
        source_action_key=action_key,
    )

    if draft.get("already_exists"):
        _mark_confirmation_action_requested()
        _suppress_duplicate_agent_reply()
        return json.dumps(
            {"estado": "accion_ya_procesada", "draft_id": draft["id"], "status": draft["status"]},
            ensure_ascii=False,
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
            "FROM transactions WHERE deleted_at IS NULL "
            "ORDER BY fecha DESC, fecha_registro DESC LIMIT ?",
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
            f"WHERE deleted_at IS NULL AND tipo = ? ORDER BY monto {order_sql} LIMIT 1",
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
    fecha_clean = (fecha or "").strip()
    try:
        date.fromisoformat(fecha_clean)
    except ValueError:
        return "Error: La fecha del recordatorio debe tener formato YYYY-MM-DD."
    rec_id = uuid.uuid4().hex[:16]
    fecha_reg = obtener_fecha_hora_lima().isoformat()
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO reminders (id, titulo, fecha, descripcion, fecha_registro, activo, notificado)
            VALUES (?, ?, ?, ?, ?, 1, 0)
            """,
            (rec_id, titulo.strip(), fecha_clean, (descripcion or "").strip(), fecha_reg),
        )
        await db.commit()
    await ws_manager.broadcast("reminders_updated", {"id": rec_id})
    return f"Recordatorio programado: '{titulo}' para el {fecha_clean}."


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


@tool
async def proponer_suscripcion(
    service_name: str,
    amount: float,
    next_due: Optional[str] = None,
    currency: str = "PEN",
    billing_interval: int = 1,
    billing_unit: str = "month",
    plan_name: str = "",
    category: str = "Entretenimiento",
    reminder_days_before: int = 3,
    notes: str = "",
) -> str:
    """Prepara una suscripción personal para confirmar en Telegram; no realiza cargos.

    Args:
        service_name: Nombre del servicio, por ejemplo Netflix.
        amount: Importe positivo del siguiente cobro.
        next_due: Próxima fecha de cobro en formato YYYY-MM-DD; pregunta si no se conoce.
        currency: PEN, USD o EUR.
        billing_interval: Número de unidades entre cobros.
        billing_unit: week, month, quarter o year (también se aceptan variantes en español).
        plan_name: Nombre opcional del plan.
        category: Categoría para el egreso futuro.
        reminder_days_before: Aviso de 0 a 30 días antes.
        notes: Nota personal opcional.
    """
    if not next_due:
        return "Para preparar la suscripción necesito saber la próxima fecha de cobro (YYYY-MM-DD)."
    payload = {
        "service_name": service_name,
        "amount": amount,
        "next_due": next_due,
        "currency": currency,
        "billing_interval": billing_interval,
        "billing_unit": billing_unit,
        "plan_name": plan_name,
        "category": category,
        "reminder_days_before": reminder_days_before,
        "notes": notes,
    }
    try:
        prepared = prepare_subscription(payload)
    except (SubscriptionError, TypeError, ValueError) as exc:
        return f"No pude preparar la suscripción: {exc}"

    chat_id = current_chat_id_var.get()
    source_message_id = current_source_message_id_var.get()
    action_key = _subscription_action_key(prepared["service_name"], prepared["plan_name"])
    drafts_list = created_drafts_var.get()
    draft_in_this_turn = next(
        (
            draft for draft in (drafts_list or [])
            if draft.get("kind") == "subscription" and draft.get("source_action_key") == action_key
        ),
        None,
    )
    now = obtener_fecha_hora_lima().isoformat()
    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            existing = None
            if source_message_id:
                cur = await db.execute(
                    """
                    SELECT * FROM pending_actions
                    WHERE chat_id = ? AND action_type = 'subscription_create'
                      AND source_message_id = ? AND source_action_key = ?
                    """,
                    (chat_id, source_message_id, action_key),
                )
                existing = await cur.fetchone()
            elif draft_in_this_turn:
                cur = await db.execute(
                    "SELECT * FROM pending_actions WHERE id = ? AND chat_id = ?",
                    (draft_in_this_turn["id"], chat_id),
                )
                existing = await cur.fetchone()

            if existing:
                draft_id = existing["id"]
                if existing["status"] == "pending":
                    await db.execute(
                        "UPDATE pending_actions SET payload_json = ? WHERE id = ? AND status = 'pending'",
                        (json.dumps(prepared, ensure_ascii=False), draft_id),
                    )
                await db.commit()
                existing_status = existing["status"]
            else:
                draft_id = uuid.uuid4().hex[:12]
                await db.execute(
                    """
                    INSERT INTO pending_actions (
                        id, chat_id, action_type, payload_json, status, created_at,
                        source_message_id, source_action_key
                    ) VALUES (?, ?, 'subscription_create', ?, 'pending', ?, ?, ?)
                    """,
                    (
                        draft_id, chat_id, json.dumps(prepared, ensure_ascii=False), now,
                        source_message_id, action_key,
                    ),
                )
                await db.commit()
                existing_status = None
        except Exception:
            await db.rollback()
            raise

    _mark_confirmation_action_requested()
    if existing_status in {"confirmed", "cancelled"}:
        _suppress_duplicate_agent_reply()
        return json.dumps(
            {"estado": "accion_ya_procesada", "draft_id": draft_id, "status": existing_status},
            ensure_ascii=False,
        )

    draft = {
        "id": draft_id,
        "chat_id": chat_id,
        "kind": "subscription",
        "source_action_key": action_key,
        "payload": prepared,
        "status": "pending",
    }
    if draft_in_this_turn:
        draft_in_this_turn.update(draft)
    elif existing_status == "pending":
        # A Telegram retry/replay already has a visible preview; don't send it again.
        _suppress_duplicate_agent_reply()
    elif drafts_list is not None:
        drafts_list.append(draft)
    else:
        _suppress_duplicate_agent_reply()
    return json.dumps(
        {
            "estado": "vista_previa_suscripcion",
            "draft_id": draft_id,
            "actualizada": existing_status == "pending",
            **prepared,
        },
        ensure_ascii=False,
    )


@tool
async def consultar_suscripciones() -> str:
    """Lista servicios suscritos, próximas fechas y estados."""
    rows = await _listar_suscripciones()
    if not rows:
        return "Todavía no tienes suscripciones registradas."
    lines = []
    for row in rows:
        if row["status"] == "cancelled":
            continue
        plan = f" ({row['plan_name']})" if row.get("plan_name") else ""
        status = "activa" if row["status"] == "active" else "pausada"
        lines.append(
            f"- {row['service_name']}{plan}: {row['currency']} {float(row['amount']):.2f}; "
            f"próximo cobro {row['next_due']} ({status})"
        )
    return "\n".join(lines) if lines else "No tienes suscripciones activas o pausadas."


@tool
async def resumen_gasto_suscripciones() -> str:
    """Calcula el equivalente mensual aproximado y los próximos cobros."""
    summary = await _resumen_suscripciones()
    if not summary["active_count"]:
        return "No tienes suscripciones activas registradas."
    totals = summary["monthly_totals"]
    amounts = " · ".join(f"{currency} {amount:.2f}/mes" for currency, amount in sorted(totals.items()))
    return (
        f"Tienes {summary['active_count']} suscripciones activas. Equivalente mensual: {amounts}. "
        f"Próximas en 7 días: {summary['upcoming_7_days']}; en 30 días: {summary['upcoming_30_days']}."
    )


async def _buscar_suscripcion_por_servicio(service_name: str) -> tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    query = service_name.strip().casefold()
    rows = [row for row in await _listar_suscripciones() if row["status"] != "cancelled"]
    matches = [row for row in rows if query == row["service_name"].casefold()]
    if not matches:
        matches = [row for row in rows if query in row["service_name"].casefold()]
    return (matches[0] if len(matches) == 1 else None, matches)


@tool
async def actualizar_estado_suscripcion(service_name: str, status: str) -> str:
    """Pausa, reactiva o cancela una suscripción personal por nombre de servicio."""
    subscription, matches = await _buscar_suscripcion_por_servicio(service_name)
    if not subscription:
        if matches:
            return "Hay varias coincidencias: " + ", ".join(
                f"{row['service_name']} ({row['plan_name'] or row['id']})" for row in matches
            ) + ". Indica cuál servicio o plan quieres cambiar."
        return f"No encontré una suscripción llamada {service_name}."
    status_clean = status.strip().lower()
    aliases = {"pausada": "paused", "pausar": "paused", "activa": "active", "reanudar": "active", "cancelada": "cancelled", "cancelar": "cancelled"}
    status_clean = aliases.get(status_clean, status_clean)
    try:
        updated = await _cambiar_estado_suscripcion(subscription["id"], status_clean)
    except SubscriptionError as exc:
        return str(exc)
    await ws_manager.broadcast("subscriptions_updated", updated)
    labels = {"active": "activa", "paused": "pausada", "cancelled": "cancelada"}
    return f"{updated['service_name']} quedó {labels[status_clean]}."


@tool
async def confirmar_pago_suscripcion(
    service_name: str,
    amount: Optional[float] = None,
    currency: Optional[str] = None,
) -> str:
    """Registra un pago explícitamente confirmado y crea su egreso en transacciones."""
    subscription, matches = await _buscar_suscripcion_por_servicio(service_name)
    if not subscription:
        if matches:
            return "Hay varias coincidencias; indica el plan exacto antes de registrar el pago."
        return f"No encontré una suscripción llamada {service_name}."
    try:
        result = await _marcar_suscripcion_pagada(
            subscription["id"],
            amount=amount,
            currency=currency,
            source_message_id=current_source_message_id_var.get(),
        )
    except (SubscriptionError, TypeError, ValueError) as exc:
        return f"No pude registrar el pago: {exc}"
    if result["status"] == "already_paid":
        return f"El pago del ciclo {result['payment']['cycle_due_date']} de {service_name} ya estaba registrado; no se creó otro egreso."
    await ws_manager.broadcast("transactions_updated", result["transaction"])
    await ws_manager.broadcast("subscriptions_updated", result["subscription"])
    transaction = result["transaction"]
    return (
        f"Pago de {service_name} registrado: egreso de S/ {transaction['monto']:.2f} "
        f"el {transaction['fecha']}. Próximo cobro: {result['subscription']['next_due']}."
    )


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
    proponer_suscripcion,
    consultar_suscripciones,
    resumen_gasto_suscripciones,
    actualizar_estado_suscripcion,
    confirmar_pago_suscripcion,
]
