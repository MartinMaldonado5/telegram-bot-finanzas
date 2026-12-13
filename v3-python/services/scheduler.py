import asyncio
from typing import Any, Awaitable, Callable, Dict, List, Optional

from config import logger, obtener_fecha_hora_lima
from database import get_db
from services.subscriptions import (
    marcar_aviso_suscripcion_enviado,
    suscripciones_por_notificar,
)


async def obtener_recordatorios_vencidos(fecha_hoy: str) -> List[Dict[str, Any]]:
    """Retorna recordatorios activos cuya fecha ya llegó y aún no han sido notificados."""
    async with get_db() as db:
        cur = await db.execute(
            """
            SELECT id, titulo, fecha, descripcion
            FROM reminders
            WHERE activo = 1 AND notificado = 0 AND fecha <= ?
            ORDER BY fecha ASC
            """,
            (fecha_hoy,),
        )
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def marcar_recordatorio_notificado(reminder_id: str) -> None:
    async with get_db() as db:
        await db.execute(
            "UPDATE reminders SET notificado = 1 WHERE id = ?",
            (reminder_id,),
        )
        await db.commit()


async def obtener_chat_id_autorizado() -> int | None:
    from config import settings
    if settings.telegram_allowed_chat_id:
        return settings.telegram_allowed_chat_id
    async with get_db() as db:
        cur = await db.execute("SELECT value FROM app_settings WHERE key = 'allowed_chat_id'")
        row = await cur.fetchone()
        if row:
            try:
                return int(row["value"])
            except ValueError:
                return None
    return None


async def verificar_y_enviar_recordatorios(
    enviar_fn: Callable[..., Awaitable[Optional[Dict[str, Any]]]],
) -> int:
    """Revisa recordatorios vencidos hoy y envía alerta por Telegram una sola vez."""
    chat_id = await obtener_chat_id_autorizado()
    if not chat_id:
        return 0
    hoy = obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    pendientes = await obtener_recordatorios_vencidos(hoy)
    enviados = 0
    for rec in pendientes:
        detalle = f"\n📝 {rec['descripcion']}" if rec.get("descripcion") else ""
        mensaje = (
            f"⏰ *Recordatorio de pago*\n"
            f"• *{rec['titulo']}*\n"
            f"• Fecha programada: `{rec['fecha']}`{detalle}"
        )
        try:
            response = await enviar_fn(chat_id, mensaje)
            if response is not None:
                await marcar_recordatorio_notificado(rec["id"])
                enviados += 1
        except Exception as exc:
            logger.error(f"No se pudo enviar alerta del recordatorio {rec['id']}: {exc}")

    for subscription in await suscripciones_por_notificar():
        days_until = int(subscription["days_until_due"])
        if subscription["notification_stage"] == "upcoming":
            timing = f"en {days_until} día/s"
        elif days_until == 0:
            timing = "hoy"
        else:
            timing = f"venció hace {abs(days_until)} día/s"

        plan = f" · {subscription['plan_name']}" if subscription.get("plan_name") else ""
        message = (
            f"🔔 *Suscripción: {subscription['service_name']}{plan}*\n"
            f"• Cobro: {subscription['currency']} {float(subscription['amount']):.2f}\n"
            f"• Fecha: `{subscription['next_due']}` ({timing})\n\n"
            "Pulsa *Ya pagué* cuando se haya realizado el cobro."
        )
        markup = {
            "inline_keyboard": [[
                {
                    "text": "✅ Ya pagué",
                    "callback_data": f"sub:paid:{subscription['id']}:{subscription['next_due']}",
                }
            ]]
        }
        try:
            response = await enviar_fn(chat_id, message, reply_markup=markup)
            if response is not None:
                await marcar_aviso_suscripcion_enviado(
                    subscription["id"], subscription["next_due"], subscription["notification_stage"]
                )
                enviados += 1
        except Exception as exc:
            logger.error(f"No se pudo enviar aviso de suscripción {subscription['id']}: {exc}")
    return enviados


async def run_reminder_scheduler(
    enviar_fn: Callable[..., Awaitable[Optional[Dict[str, Any]]]],
    stop_event: asyncio.Event,
    interval_seconds: int = 60,
) -> None:
    """Loop asíncrono en segundo plano para disparar recordatorios en la fecha programada."""
    logger.info("Scheduler local de recordatorios iniciado.")
    while not stop_event.is_set():
        try:
            await verificar_y_enviar_recordatorios(enviar_fn)
        except Exception as exc:
            logger.error(f"Error en scheduler de recordatorios: {exc}")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            continue
    logger.info("Scheduler local de recordatorios detenido.")
