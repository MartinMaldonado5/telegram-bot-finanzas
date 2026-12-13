import calendar
import uuid
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

import aiosqlite

from config import obtener_fecha_hora_lima
from database import get_db
from models import CATEGORIAS_PERMITIDAS
from services.currency import consultar_tipo_cambio
from services.ledger import insertar_transaccion_en_conexion


class SubscriptionError(ValueError):
    """A subscription operation cannot be completed with the supplied state."""


def _as_date(value: Any, field_name: str) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise SubscriptionError(f"{field_name} debe tener formato YYYY-MM-DD.") from exc


def prepare_subscription(payload: Dict[str, Any]) -> Dict[str, Any]:
    service_name = str(payload.get("service_name", "")).strip()
    if not service_name:
        raise SubscriptionError("Indica el nombre del servicio.")
    if len(service_name) > 80:
        raise SubscriptionError("El nombre del servicio no puede superar 80 caracteres.")

    plan_name = str(payload.get("plan_name") or "").strip()
    notes = str(payload.get("notes") or "").strip()
    if len(plan_name) > 80 or len(notes) > 500:
        raise SubscriptionError("El plan admite hasta 80 caracteres y las notas hasta 500.")

    amount = round(float(payload.get("amount", 0)), 2)
    if amount <= 0:
        raise SubscriptionError("El importe debe ser mayor que cero.")

    currency = str(payload.get("currency", "PEN")).upper().strip()
    if currency not in {"PEN", "USD", "EUR"}:
        raise SubscriptionError("La moneda debe ser PEN, USD o EUR.")

    billing_unit = str(payload.get("billing_unit", "month")).strip().lower()
    unit_aliases = {
        "weekly": "week", "semanal": "week", "semanalmente": "week",
        "monthly": "month", "mensual": "month", "mensualmente": "month",
        "quarterly": "quarter", "trimestral": "quarter", "trimestralmente": "quarter",
        "yearly": "year", "annual": "year", "anual": "year", "anualmente": "year",
    }
    billing_unit = unit_aliases.get(billing_unit, billing_unit)
    if billing_unit == "quarter":
        billing_unit = "month"
        if int(payload.get("billing_interval", 1)) == 1:
            payload = {**payload, "billing_interval": 3}
    if billing_unit not in {"week", "month", "year"}:
        raise SubscriptionError("La frecuencia debe ser semanal, mensual o anual.")
    try:
        billing_interval = int(payload.get("billing_interval", 1))
    except (TypeError, ValueError) as exc:
        raise SubscriptionError("El intervalo de cobro no es válido.") from exc
    max_interval = 52 if billing_unit == "week" else (12 if billing_unit == "month" else 5)
    if not 1 <= billing_interval <= max_interval:
        raise SubscriptionError(f"El intervalo debe estar entre 1 y {max_interval}.")

    next_due = _as_date(payload.get("next_due"), "La próxima fecha de cobro")
    today = obtener_fecha_hora_lima().date()
    start_date = _as_date(payload.get("start_date") or today, "La fecha de inicio")

    category = str(payload.get("category") or "Entretenimiento").strip()
    if category not in CATEGORIAS_PERMITIDAS:
        raise SubscriptionError("La categoría seleccionada no es válida.")

    try:
        reminder_days_before = int(payload.get("reminder_days_before", 3))
    except (TypeError, ValueError) as exc:
        raise SubscriptionError("Los días de aviso deben ser un número entero.") from exc
    if not 0 <= reminder_days_before <= 30:
        raise SubscriptionError("El aviso puede programarse entre 0 y 30 días antes.")

    last_day = calendar.monthrange(next_due.year, next_due.month)[1]
    return {
        "service_name": service_name,
        "plan_name": plan_name,
        "amount": amount,
        "currency": currency,
        "billing_interval": billing_interval,
        "billing_unit": billing_unit,
        "next_due": next_due.isoformat(),
        "start_date": start_date.isoformat(),
        "anchor_day": next_due.day,
        "anchor_is_month_end": int(next_due.day == last_day),
        "category": category,
        "reminder_days_before": reminder_days_before,
        "notes": notes,
    }


def siguiente_fecha_cobro(
    due_date: str | date,
    billing_interval: int,
    billing_unit: str,
    anchor_day: int,
    anchor_is_month_end: bool,
) -> date:
    current = _as_date(due_date, "La fecha de cobro")
    if billing_unit == "week":
        return current + timedelta(weeks=billing_interval)

    if billing_unit == "month":
        month_index = current.year * 12 + (current.month - 1) + billing_interval
        year, zero_based_month = divmod(month_index, 12)
        month = zero_based_month + 1
    elif billing_unit == "year":
        year = current.year + billing_interval
        month = current.month
    else:
        raise SubscriptionError("La frecuencia guardada no es válida.")

    last_day = calendar.monthrange(year, month)[1]
    day = last_day if anchor_is_month_end else min(anchor_day, last_day)
    return date(year, month, day)


def equivalent_monthly_amount(amount: float, billing_interval: int, billing_unit: str) -> float:
    if billing_unit == "week":
        return amount * 52 / (billing_interval * 12)
    if billing_unit == "month":
        return amount / billing_interval
    if billing_unit == "year":
        return amount / (billing_interval * 12)
    return amount


async def insert_subscription(db: aiosqlite.Connection, payload: Dict[str, Any]) -> Dict[str, Any]:
    values = prepare_subscription(payload)
    now = obtener_fecha_hora_lima().isoformat()
    subscription_id = uuid.uuid4().hex[:16]
    await db.execute(
        """
        INSERT INTO subscriptions (
            id, service_name, plan_name, amount, currency, billing_interval,
            billing_unit, next_due, start_date, anchor_day, anchor_is_month_end,
            category, reminder_days_before, status, notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
        """,
        (
            subscription_id,
            values["service_name"],
            values["plan_name"],
            values["amount"],
            values["currency"],
            values["billing_interval"],
            values["billing_unit"],
            values["next_due"],
            values["start_date"],
            values["anchor_day"],
            values["anchor_is_month_end"],
            values["category"],
            values["reminder_days_before"],
            values["notes"],
            now,
            now,
        ),
    )
    cur = await db.execute("SELECT * FROM subscriptions WHERE id = ?", (subscription_id,))
    row = await cur.fetchone()
    return dict(row)


async def crear_suscripcion(payload: Dict[str, Any]) -> Dict[str, Any]:
    async with get_db() as db:
        subscription = await insert_subscription(db, payload)
        await db.commit()
    return subscription


async def obtener_suscripcion(subscription_id: str) -> Optional[Dict[str, Any]]:
    async with get_db() as db:
        cur = await db.execute("SELECT * FROM subscriptions WHERE id = ?", (subscription_id,))
        row = await cur.fetchone()
    return dict(row) if row else None


def _with_monthly_equivalent(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        **row,
        "monthly_equivalent": round(
            equivalent_monthly_amount(
                float(row["amount"]), int(row["billing_interval"]), str(row["billing_unit"])
            ),
            2,
        ),
    }


async def listar_suscripciones() -> List[Dict[str, Any]]:
    async with get_db() as db:
        cur = await db.execute(
            """
            SELECT * FROM subscriptions
            ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END,
                     next_due ASC, service_name COLLATE NOCASE ASC
            """
        )
        rows = await cur.fetchall()
    return [_with_monthly_equivalent(dict(row)) for row in rows]


async def actualizar_suscripcion(subscription_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    values = prepare_subscription(payload)
    now = obtener_fecha_hora_lima().isoformat()
    async with get_db() as db:
        cur = await db.execute("SELECT status FROM subscriptions WHERE id = ?", (subscription_id,))
        existing = await cur.fetchone()
        if not existing:
            raise SubscriptionError("No se encontró esa suscripción.")

        await db.execute(
            """
            UPDATE subscriptions SET
                service_name = ?, plan_name = ?, amount = ?, currency = ?,
                billing_interval = ?, billing_unit = ?, next_due = ?, start_date = ?,
                anchor_day = ?, anchor_is_month_end = ?, category = ?,
                reminder_days_before = ?, notes = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                values["service_name"], values["plan_name"], values["amount"], values["currency"],
                values["billing_interval"], values["billing_unit"], values["next_due"],
                values["start_date"], values["anchor_day"], values["anchor_is_month_end"],
                values["category"], values["reminder_days_before"], values["notes"], now,
                subscription_id,
            ),
        )
        await db.commit()
    result = await obtener_suscripcion(subscription_id)
    return _with_monthly_equivalent(result) if result else {}


async def cambiar_estado_suscripcion(subscription_id: str, status: str) -> Dict[str, Any]:
    if status not in {"active", "paused", "cancelled"}:
        raise SubscriptionError("El estado debe ser active, paused o cancelled.")
    async with get_db() as db:
        cur = await db.execute(
            "UPDATE subscriptions SET status = ?, updated_at = ? WHERE id = ?",
            (status, obtener_fecha_hora_lima().isoformat(), subscription_id),
        )
        if cur.rowcount == 0:
            raise SubscriptionError("No se encontró esa suscripción.")
        await db.commit()
    result = await obtener_suscripcion(subscription_id)
    return _with_monthly_equivalent(result) if result else {}


async def resumen_suscripciones() -> Dict[str, Any]:
    subscriptions = await listar_suscripciones()
    active = [row for row in subscriptions if row["status"] == "active"]
    monthly: Dict[str, float] = {}
    annual: Dict[str, float] = {}
    today = obtener_fecha_hora_lima().date()
    next_7 = 0
    next_30 = 0
    overdue = 0
    for row in active:
        currency = row["currency"]
        monthly[currency] = monthly.get(currency, 0.0) + float(row["monthly_equivalent"])
        annual[currency] = annual.get(currency, 0.0) + float(row["monthly_equivalent"]) * 12
        days = (_as_date(row["next_due"], "La próxima fecha de cobro") - today).days
        if days < 0:
            overdue += 1
        if 0 <= days <= 7:
            next_7 += 1
        if 0 <= days <= 30:
            next_30 += 1
    return {
        "active_count": len(active),
        "monthly_totals": {currency: round(value, 2) for currency, value in monthly.items()},
        "annual_totals": {currency: round(value, 2) for currency, value in annual.items()},
        "upcoming_7_days": next_7,
        "upcoming_30_days": next_30,
        "overdue": overdue,
    }


async def historial_pagos(subscription_id: str, limit: int = 100) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 500))
    async with get_db() as db:
        cur = await db.execute("SELECT id FROM subscriptions WHERE id = ?", (subscription_id,))
        if not await cur.fetchone():
            raise SubscriptionError("No se encontró esa suscripción.")
        cur = await db.execute(
            """
            SELECT p.*, t.categoria, t.descripcion
            FROM subscription_payments p
            JOIN transactions t ON t.id = p.transaction_id
            WHERE p.subscription_id = ?
            ORDER BY p.paid_date DESC, p.created_at DESC
            LIMIT ?
            """,
            (subscription_id, safe_limit),
        )
        rows = await cur.fetchall()
    return [dict(row) for row in rows]


async def _pago_existente(
    db: aiosqlite.Connection,
    subscription_id: str,
    *,
    cycle_due_date: Optional[str] = None,
    source_message_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    payment = None
    if source_message_id:
        cur = await db.execute(
            "SELECT * FROM subscription_payments WHERE subscription_id = ? AND source_message_id = ?",
            (subscription_id, source_message_id),
        )
        payment = await cur.fetchone()
    if payment is None and cycle_due_date:
        cur = await db.execute(
            "SELECT * FROM subscription_payments WHERE subscription_id = ? AND cycle_due_date = ?",
            (subscription_id, cycle_due_date),
        )
        payment = await cur.fetchone()
    if payment is None:
        return None

    cur = await db.execute("SELECT * FROM transactions WHERE id = ?", (payment["transaction_id"],))
    transaction = await cur.fetchone()
    cur = await db.execute("SELECT * FROM subscriptions WHERE id = ?", (subscription_id,))
    subscription = await cur.fetchone()
    return {
        "status": "already_paid",
        "payment": dict(payment),
        "transaction": dict(transaction) if transaction else None,
        "subscription": _with_monthly_equivalent(dict(subscription)) if subscription else None,
    }


async def marcar_suscripcion_pagada(
    subscription_id: str,
    *,
    amount: Optional[float] = None,
    currency: Optional[str] = None,
    paid_date: Optional[str | date] = None,
    cycle_due_date: Optional[str | date] = None,
    source_message_id: Optional[str] = None,
) -> Dict[str, Any]:
    initial = await obtener_suscripcion(subscription_id)
    if not initial:
        raise SubscriptionError("No se encontró esa suscripción.")
    if initial["status"] != "active":
        raise SubscriptionError("Solo puedes registrar pagos de una suscripción activa.")

    source_message_id = str(source_message_id).strip() if source_message_id else None
    expected_due = _as_date(cycle_due_date or initial["next_due"], "El ciclo de cobro").isoformat()
    if source_message_id or cycle_due_date:
        async with get_db() as db:
            existing = await _pago_existente(
                db,
                subscription_id,
                cycle_due_date=expected_due if cycle_due_date else None,
                source_message_id=source_message_id,
            )
        if existing:
            return existing
    paid_on = _as_date(paid_date or obtener_fecha_hora_lima().date(), "La fecha de pago").isoformat()
    original_amount = round(float(amount if amount is not None else initial["amount"]), 2)
    original_currency = str(currency or initial["currency"]).upper().strip()
    if original_amount <= 0:
        raise SubscriptionError("El importe pagado debe ser mayor que cero.")
    if original_currency not in {"PEN", "USD", "EUR"}:
        raise SubscriptionError("La moneda debe ser PEN, USD o EUR.")

    rate = 1.0 if original_currency == "PEN" else await consultar_tipo_cambio(
        original_currency, "PEN", fecha=paid_on
    )
    amount_pen = round(original_amount * float(rate), 2)
    if amount_pen <= 0:
        raise SubscriptionError("No se pudo calcular un importe positivo en soles.")

    now = obtener_fecha_hora_lima().isoformat()
    payment_id = uuid.uuid4().hex[:16]

    async with get_db() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            existing = await _pago_existente(
                db,
                subscription_id,
                cycle_due_date=expected_due,
                source_message_id=source_message_id,
            )
            if existing:
                await db.rollback()
                return existing

            cur = await db.execute("SELECT * FROM subscriptions WHERE id = ?", (subscription_id,))
            current = await cur.fetchone()
            if not current or current["status"] != "active":
                raise SubscriptionError("La suscripción ya no está activa.")
            if current["next_due"] != expected_due:
                raise SubscriptionError("La próxima fecha de cobro cambió; actualiza y vuelve a intentarlo.")
            if amount is None and current["amount"] != initial["amount"]:
                raise SubscriptionError("El importe de la suscripción cambió; vuelve a marcar el pago.")
            if currency is None and current["currency"] != initial["currency"]:
                raise SubscriptionError("La moneda de la suscripción cambió; vuelve a marcar el pago.")

            description = f"Suscripción {current['service_name']}"
            if current["plan_name"]:
                description += f" - {current['plan_name']}"
            if original_currency != "PEN":
                description += f" [{original_currency} {original_amount:.2f}; T.C. {float(rate):.4f}]"

            transaction = await insertar_transaccion_en_conexion(
                db,
                monto=amount_pen,
                tipo="egreso",
                categoria=current["category"],
                descripcion=description,
                fecha=paid_on,
                moneda_original=original_currency,
                monto_original=original_amount,
            )
            transaction_id = transaction["id"]
            await db.execute(
                """
                INSERT INTO subscription_payments (
                    id, subscription_id, cycle_due_date, paid_date, amount_original,
                    currency_original, amount_pen, exchange_rate, transaction_id,
                    source_message_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payment_id, subscription_id, expected_due, paid_on, original_amount,
                    original_currency, amount_pen, float(rate), transaction_id, source_message_id, now,
                ),
            )
            next_due = siguiente_fecha_cobro(
                current["next_due"],
                int(current["billing_interval"]),
                current["billing_unit"],
                int(current["anchor_day"]),
                bool(current["anchor_is_month_end"]),
            ).isoformat()
            await db.execute(
                "UPDATE subscriptions SET next_due = ?, updated_at = ? WHERE id = ?",
                (next_due, now, subscription_id),
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise

    updated_subscription = await obtener_suscripcion(subscription_id)
    async with get_db() as db:
        cur = await db.execute("SELECT * FROM subscription_payments WHERE id = ?", (payment_id,))
        payment_row = await cur.fetchone()
    return {
        "status": "paid",
        "payment": dict(payment_row) if payment_row else None,
        "transaction": transaction,
        "subscription": _with_monthly_equivalent(updated_subscription) if updated_subscription else None,
    }


async def suscripciones_por_notificar(today: Optional[date] = None) -> List[Dict[str, Any]]:
    today = today or obtener_fecha_hora_lima().date()
    today_str = today.isoformat()
    async with get_db() as db:
        cur = await db.execute(
            "SELECT * FROM subscriptions WHERE status = 'active' AND next_due <= ? ORDER BY next_due ASC",
            ((today + timedelta(days=30)).isoformat(),),
        )
        rows = await cur.fetchall()
        results: List[Dict[str, Any]] = []
        for raw in rows:
            row = dict(raw)
            due = _as_date(row["next_due"], "La próxima fecha de cobro")
            days_until = (due - today).days
            if days_until <= 0:
                stage = "due"
            elif days_until <= int(row["reminder_days_before"]):
                stage = "upcoming"
            else:
                continue
            cur = await db.execute(
                """
                SELECT 1 FROM subscription_notifications
                WHERE subscription_id = ? AND cycle_due_date = ? AND stage = ?
                """,
                (row["id"], row["next_due"], stage),
            )
            if not await cur.fetchone():
                results.append({**row, "notification_stage": stage, "days_until_due": days_until})
    return results


async def marcar_aviso_suscripcion_enviado(subscription_id: str, cycle_due_date: str, stage: str) -> None:
    if stage not in {"upcoming", "due"}:
        raise SubscriptionError("Etapa de aviso no válida.")
    async with get_db() as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO subscription_notifications
                (id, subscription_id, cycle_due_date, stage, sent_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                uuid.uuid4().hex[:16], subscription_id, cycle_due_date, stage,
                obtener_fecha_hora_lima().isoformat(),
            ),
        )
        await db.commit()
