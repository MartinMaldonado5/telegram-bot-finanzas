import asyncio
from typing import Awaitable, Callable, List, Dict, Any

from config import logger, obtener_fecha_hora_lima
from database import get_db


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
    enviar_fn: Callable[[int, str], Awaitable[None]],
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
            await enviar_fn(chat_id, mensaje)
            await marcar_recordatorio_notificado(rec["id"])
            enviados += 1
        except Exception as exc:
            logger.error(f"No se pudo enviar alerta del recordatorio {rec['id']}: {exc}")
    return enviados


async def run_reminder_scheduler(
    enviar_fn: Callable[[int, str], Awaitable[None]],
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
