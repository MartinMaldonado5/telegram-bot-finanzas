import asyncio
import json
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from bot.agent import (
    ejecutar_agente_texto,
    guardar_mensaje_historial,
    transcribir_audio_openai,
)
from bot.tools import crear_borrador_transaccion
from config import logger, settings
from database import get_db, http_client
from models import CATEGORIAS_PERMITIDAS
from services.ledger import insertar_transaccion, obtener_resumen_general
from services.vision import analizar_recibo_con_ia
from services.ws_manager import ws_manager


def _telegram_configured() -> bool:
    return bool(settings.telegram_bot_token) and not settings.telegram_bot_token.startswith("PEGA_AQUI")


async def enviar_accion_chat(chat_id: int, action: str = "typing") -> None:
    if not _telegram_configured():
        return
    try:
        await http_client.post(
            f"{settings.telegram_api_url}/sendChatAction",
            json={"chat_id": chat_id, "action": action},
            timeout=5.0,
        )
    except Exception:
        pass


async def enviar_mensaje_telegram(
    chat_id: int,
    text: str,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    if not _telegram_configured():
        return None
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "Markdown",
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup

    try:
        res = await http_client.post(
            f"{settings.telegram_api_url}/sendMessage",
            json=payload,
            timeout=15.0,
        )
        if res.status_code == 200:
            return res.json().get("result")
        # Fallback sin Markdown si Telegram rechaza algún carácter
        payload.pop("parse_mode", None)
        res2 = await http_client.post(
            f"{settings.telegram_api_url}/sendMessage",
            json=payload,
            timeout=15.0,
        )
        if res2.status_code == 200:
            return res2.json().get("result")
        logger.error(f"Error sendMessage Telegram ({res2.status_code}): {res2.text}")
    except Exception as exc:
        logger.error(f"Excepción al enviar mensaje Telegram: {exc}")
    return None


async def editar_mensaje_telegram(
    chat_id: int,
    message_id: int,
    text: str,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> None:
    if not _telegram_configured():
        return
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "Markdown",
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    try:
        res = await http_client.post(
            f"{settings.telegram_api_url}/editMessageText",
            json=payload,
            timeout=15.0,
        )
        if res.status_code != 200:
            payload.pop("parse_mode", None)
            await http_client.post(
                f"{settings.telegram_api_url}/editMessageText",
                json=payload,
                timeout=15.0,
            )
    except Exception as exc:
        logger.error(f"Error editMessageText Telegram: {exc}")


async def editar_teclado_telegram(
    chat_id: int,
    message_id: int,
    reply_markup: Dict[str, Any],
) -> None:
    if not _telegram_configured():
        return
    try:
        await http_client.post(
            f"{settings.telegram_api_url}/editMessageReplyMarkup",
            json={"chat_id": chat_id, "message_id": message_id, "reply_markup": reply_markup},
            timeout=10.0,
        )
    except Exception as exc:
        logger.error(f"Error editMessageReplyMarkup Telegram: {exc}")


async def responder_callback(callback_id: str, text: str = "") -> None:
    if not _telegram_configured():
        return
    try:
        await http_client.post(
            f"{settings.telegram_api_url}/answerCallbackQuery",
            json={"callback_query_id": callback_id, "text": text},
            timeout=10.0,
        )
    except Exception:
        pass


async def descargar_archivo_telegram(file_id: str) -> Optional[bytes]:
    if not _telegram_configured():
        return None
    try:
        res = await http_client.get(
            f"{settings.telegram_api_url}/getFile",
            params={"file_id": file_id},
            timeout=15.0,
        )
        if res.status_code != 200:
            return None
        file_path = res.json().get("result", {}).get("file_path")
        if not file_path:
            return None
        dl = await http_client.get(f"{settings.telegram_file_url}/{file_path}", timeout=30.0)
        return dl.content if dl.status_code == 200 else None
    except Exception as exc:
        logger.error(f"Error descargando archivo Telegram ({file_id}): {exc}")
        return None


def formatear_preview_borrador(draft: Dict[str, Any]) -> str:
    payload = draft["payload"] if "payload" in draft else json.loads(draft["payload_json"])
    tipo = payload["tipo"]
    tipo_txt = "💰 *Ingreso*" if tipo == "ingreso" else "💸 *Egreso*"
    desc = payload.get("descripcion") or "Sin descripción"
    warn = draft.get("duplicate_warning") or ""
    warn_block = f"\n\n⚠️ _{warn}_" if warn else ""
    return (
        "🧾 *Vista previa del movimiento*\n"
        f"• Tipo: {tipo_txt}\n"
        f"• Monto: *S/ {float(payload['monto']):.2f}*\n"
        f"• Categoría: *{payload['categoria']}*\n"
        f"• Descripción: {desc}\n"
        f"• Fecha: `{payload['fecha']}`"
        f"{warn_block}\n\n"
        "¿Confirmas guardarlo en tu registro?"
    )


def construir_teclado_preview(draft_id: str, tipo_actual: str) -> Dict[str, Any]:
    otro_tipo = "Ingreso" if tipo_actual == "egreso" else "Egreso"
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Confirmar", "callback_data": f"cb:confirm:{draft_id}"},
                {"text": "❌ Cancelar", "callback_data": f"cb:cancel:{draft_id}"},
            ],
            [
                {"text": f"🔄 Cambiar a {otro_tipo}", "callback_data": f"cb:toggle:{draft_id}"},
                {"text": "🏷️ Categoría", "callback_data": f"cb:cats:{draft_id}"},
            ],
        ]
    }


def construir_teclado_categorias(draft_id: str) -> Dict[str, Any]:
    rows: List[List[Dict[str, str]]] = []
    for i in range(0, len(CATEGORIAS_PERMITIDAS), 3):
        chunk = CATEGORIAS_PERMITIDAS[i : i + 3]
        rows.append([{"text": c, "callback_data": f"cb:setcat:{draft_id}:{c}"} for c in chunk])
    rows.append([{"text": "⬅️ Volver", "callback_data": f"cb:back:{draft_id}"}])
    return {"inline_keyboard": rows}


async def verificar_autorizacion_chat(chat_id: int) -> Tuple[bool, bool]:
    """
    Verifica si el chat_id está autorizado.
    Retorna (autorizado, recien_vinculado).
    """
    if settings.telegram_allowed_chat_id is not None:
        return (chat_id == settings.telegram_allowed_chat_id, False)

    async with get_db() as db:
        cur = await db.execute("SELECT value FROM app_settings WHERE key = 'allowed_chat_id'")
        row = await cur.fetchone()
        if row:
            return (str(chat_id) == str(row["value"]), False)

        await db.execute(
            "INSERT INTO app_settings (key, value) VALUES ('allowed_chat_id', ?)",
            (str(chat_id),),
        )
        await db.commit()
    return (True, True)


async def obtener_borrador(draft_id: str) -> Optional[Dict[str, Any]]:
    async with get_db() as db:
        cur = await db.execute("SELECT * FROM pending_actions WHERE id = ?", (draft_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def actualizar_borrador_payload(draft_id: str, payload: Dict[str, Any]) -> None:
    async with get_db() as db:
        await db.execute(
            "UPDATE pending_actions SET payload_json = ? WHERE id = ?",
            (json.dumps(payload, ensure_ascii=False), draft_id),
        )
        await db.commit()


async def actualizar_borrador_estado(draft_id: str, status: str) -> None:
    async with get_db() as db:
        await db.execute("UPDATE pending_actions SET status = ? WHERE id = ?", (status, draft_id))
        await db.commit()


async def manejar_callback_query(cb: Dict[str, Any]) -> Dict[str, str]:
    """Procesa los botones inline de vista previa (confirmar, cancelar, cambiar tipo o categoría)."""
    cb_id = cb["id"]
    data = cb.get("data", "")
    message = cb.get("message") or {}
    chat_id = message.get("chat", {}).get("id")
    message_id = message.get("message_id")

    if not chat_id or not data.startswith("cb:"):
        await responder_callback(cb_id)
        return {"status": "ignored"}

    autorizado, _ = await verificar_autorizacion_chat(chat_id)
    if not autorizado:
        await responder_callback(cb_id, "No autorizado")
        return {"status": "unauthorized"}

    parts = data.split(":", 3)
    action = parts[1] if len(parts) > 1 else ""
    draft_id = parts[2] if len(parts) > 2 else ""

    draft = await obtener_borrador(draft_id)
    if not draft:
        await responder_callback(cb_id, "Vista previa no encontrada.")
        return {"status": "not_found"}

    if draft["status"] != "pending":
        await responder_callback(cb_id, f"Ya procesado ({draft['status']}).")
        return {"status": "already_processed"}

    payload = json.loads(draft["payload_json"])

    if action == "confirm":
        t0 = time.perf_counter()
        tx = await insertar_transaccion(
            monto=float(payload["monto"]),
            tipo=payload["tipo"],
            categoria=payload["categoria"],
            descripcion=payload.get("descripcion", ""),
            fecha=payload.get("fecha"),
            moneda_original=payload.get("moneda_original", "PEN"),
            monto_original=payload.get("monto_original"),
            media_hash=draft.get("media_hash"),
        )
        await actualizar_borrador_estado(draft_id, "confirmed")
        t_db = time.perf_counter()
        await ws_manager.broadcast("transactions_updated", tx)

        resumen = await obtener_resumen_general()
        tipo_emoji = "💰" if tx["tipo"] == "ingreso" else "💸"
        texto_ok = (
            "✅ *Movimiento guardado*\n"
            f"• {tipo_emoji} *{tx['tipo'].title()}*: *S/ {tx['monto']:.2f}* ({tx['categoria']})\n"
            f"• {tx['descripcion'] or 'Sin descripción'} | `{tx['fecha']}`\n\n"
            f"💼 Balance neto actual: *S/ {resumen['balance_neto']:.2f}*"
        )
        await responder_callback(cb_id, "Guardado")
        if message_id:
            await editar_mensaje_telegram(chat_id, message_id, texto_ok, reply_markup={"inline_keyboard": []})
        await guardar_mensaje_historial(chat_id, "assistant", f"Confirmado {tx['tipo']} S/ {tx['monto']:.2f} ({tx['categoria']})")
        logger.info(
            f"[PROFILING] Confirmacion boton ({draft_id}): sqlite={(t_db - t0) * 1000:.0f}ms "
            f"total={(time.perf_counter() - t0) * 1000:.0f}ms"
        )
        return {"status": "confirmed", "transaction_id": tx["id"]}

    if action == "cancel":
        await actualizar_borrador_estado(draft_id, "cancelled")
        await responder_callback(cb_id, "Cancelado")
        if message_id:
            await editar_mensaje_telegram(chat_id, message_id, "❌ *Registro cancelado.*", reply_markup={"inline_keyboard": []})
        return {"status": "cancelled"}

    if action == "toggle":
        payload["tipo"] = "ingreso" if payload["tipo"] == "egreso" else "egreso"
        await actualizar_borrador_payload(draft_id, payload)
        draft["payload_json"] = json.dumps(payload, ensure_ascii=False)
        await responder_callback(cb_id, f"Cambiado a {payload['tipo']}")
        if message_id:
            await editar_mensaje_telegram(
                chat_id,
                message_id,
                formatear_preview_borrador(draft),
                reply_markup=construir_teclado_preview(draft_id, payload["tipo"]),
            )
        return {"status": "toggled"}

    if action == "cats":
        await responder_callback(cb_id)
        if message_id:
            await editar_teclado_telegram(chat_id, message_id, construir_teclado_categorias(draft_id))
        return {"status": "cat_menu"}

    if action == "setcat" and len(parts) == 4:
        nueva_cat = parts[3]
        if nueva_cat in CATEGORIAS_PERMITIDAS:
            payload["categoria"] = nueva_cat
            await actualizar_borrador_payload(draft_id, payload)
            draft["payload_json"] = json.dumps(payload, ensure_ascii=False)
        await responder_callback(cb_id, f"Categoría: {payload['categoria']}")
        if message_id:
            await editar_mensaje_telegram(
                chat_id,
                message_id,
                formatear_preview_borrador(draft),
                reply_markup=construir_teclado_preview(draft_id, payload["tipo"]),
            )
        return {"status": "cat_updated"}

    if action == "back":
        await responder_callback(cb_id)
        if message_id:
            await editar_teclado_telegram(
                chat_id,
                message_id,
                construir_teclado_preview(draft_id, payload["tipo"]),
            )
        return {"status": "back"}

    await responder_callback(cb_id)
    return {"status": "ignored"}


async def _enviar_preview_borrador(
    chat_id: int,
    draft: Dict[str, Any],
    prefix: str = "",
    status_msg_id: Optional[int] = None,
) -> None:
    payload = draft["payload"]
    text = f"{prefix}{formatear_preview_borrador(draft)}"
    markup = construir_teclado_preview(draft["id"], payload["tipo"])
    if status_msg_id:
        await editar_mensaje_telegram(chat_id, status_msg_id, text, reply_markup=markup)
    else:
        await enviar_mensaje_telegram(chat_id, text, reply_markup=markup)


async def _entregar_texto_o_error(
    chat_id: int,
    text: str,
    status_msg_id: Optional[int] = None,
) -> None:
    if status_msg_id:
        await editar_mensaje_telegram(chat_id, status_msg_id, text, reply_markup={"inline_keyboard": []})
    else:
        await enviar_mensaje_telegram(chat_id, text)


async def _typing_loop(chat_id: int, stop_event: asyncio.Event) -> None:
    """Mantiene vivo el indicador 'escribiendo...' en Telegram mientras dura el proceso."""
    while not stop_event.is_set():
        await enviar_accion_chat(chat_id, "typing")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=4.0)
        except asyncio.TimeoutError:
            continue


async def manejar_mensaje_telegram(msg: Dict[str, Any]) -> None:
    chat_id = msg.get("chat", {}).get("id")
    if not chat_id:
        return

    autorizado, recien_vinculado = await verificar_autorizacion_chat(chat_id)
    if not autorizado:
        await enviar_mensaje_telegram(
            chat_id,
            "⛔ Este bot funciona en modo personal local y ya está vinculado a otra cuenta.",
        )
        return

    if recien_vinculado:
        await enviar_mensaje_telegram(
            chat_id,
            f"🔓 *Chat autorizado en modo local*\nTu `chat_id` es `{chat_id}` (puedes fijarlo en `TELEGRAM_ALLOWED_CHAT_ID` en `.env`).",
        )

    t_msg_start = time.perf_counter()

    # Atajos instantáneos locales sin mostrar estado temporal ni consumir OpenAI
    raw_text = (msg.get("text") or "").strip()
    if raw_text and not any(k in msg for k in ("photo", "document", "voice")):
        cmd = raw_text.split()[0].lower()
        if cmd in ("/start", "/ayuda", "/help"):
            await enviar_mensaje_telegram(
                chat_id,
                "👋 *Bot de Finanzas Local (LangChain + OpenAI + SQLite)*\n\n"
                "• Mándame una *captura* (Yape, Plin, banco, boleta) o *PDF* y te mostraré una vista previa con botones antes de guardar.\n"
                "• Escríbeme o mándame un audio, ej. _'almuerzo 25 soles'_ o _'me pagaron 500'_.\n"
                "• Atajo rápido: `/balance` para ver tu saldo al instante.",
            )
            return
        if cmd == "/balance":
            resumen = await obtener_resumen_general()
            await enviar_mensaje_telegram(
                chat_id,
                f"💼 *Resumen actual*\n"
                f"• Ingresos: *S/ {resumen['total_ingresos']:.2f}*\n"
                f"• Egresos: *S/ {resumen['total_egresos']:.2f}*\n"
                f"• Balance Neto: *S/ {resumen['balance_neto']:.2f}*",
            )
            return

    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(_typing_loop(chat_id, stop_typing))
    status_msg_id: Optional[int] = None

    try:
        # 1. Foto / captura de pantalla
        if "photo" in msg:
            status_res = await enviar_mensaje_telegram(chat_id, "📸 _Analizando captura..._")
            status_msg_id = status_res.get("message_id") if status_res else None

            photos = msg["photo"]
            file_id = photos[-2]["file_id"] if len(photos) >= 2 else photos[-1]["file_id"]
            caption = (msg.get("caption") or "").strip()
            t_dl = time.perf_counter()
            photo_bytes = await descargar_archivo_telegram(file_id)
            dl_ms = (time.perf_counter() - t_dl) * 1000
            if not photo_bytes:
                await _entregar_texto_o_error(chat_id, "⚠️ No pude descargar la imagen de Telegram. Intenta de nuevo.", status_msg_id)
                return
            try:
                t_ia = time.perf_counter()
                extracted = await analizar_recibo_con_ia(photo_bytes, "image/jpeg", caption=caption)
                ia_ms = (time.perf_counter() - t_ia) * 1000
                t_db = time.perf_counter()
                draft = await crear_borrador_transaccion(
                    chat_id=chat_id,
                    monto=extracted["monto"],
                    tipo=extracted["tipo"],
                    categoria=extracted["categoria"],
                    descripcion=extracted["descripcion"],
                    fecha=extracted["fecha"],
                    moneda_original=extracted.get("moneda_original", "PEN"),
                    monto_original=extracted.get("monto_original"),
                    media_hash=extracted.get("media_hash"),
                    duplicate_warning=extracted.get("duplicate_warning", ""),
                )
                await guardar_mensaje_historial(chat_id, "user", f"[Captura] {caption}".strip())
                db_ms = (time.perf_counter() - t_db) * 1000
                t_send = time.perf_counter()
                await _enviar_preview_borrador(chat_id, draft, status_msg_id=status_msg_id)
                send_ms = (time.perf_counter() - t_send) * 1000
                total_ms = (time.perf_counter() - t_msg_start) * 1000
                logger.info(
                    f"[PROFILING] Captura ({len(photo_bytes)}B): descarga_tg={dl_ms:.0f}ms "
                    f"openai_vision={ia_ms:.0f}ms sqlite={db_ms:.0f}ms envio_tg={send_ms:.0f}ms total={total_ms:.0f}ms"
                )
            except Exception as exc:
                logger.error(f"Error analizando captura: {exc}", exc_info=True)
                await _entregar_texto_o_error(chat_id, f"⚠️ No pude analizar la captura: {exc}", status_msg_id)
            return

        # 2. Documento PDF
        if "document" in msg:
            doc = msg["document"]
            mime = (doc.get("mime_type") or "").lower()
            file_name = doc.get("file_name", "comprobante.pdf")
            if mime != "application/pdf" and not file_name.lower().endswith(".pdf"):
                await enviar_mensaje_telegram(chat_id, "📄 Por ahora solo proceso documentos PDF o imágenes.")
                return
            status_res = await enviar_mensaje_telegram(chat_id, "📄 _Analizando el documento PDF..._")
            status_msg_id = status_res.get("message_id") if status_res else None

            t_dl = time.perf_counter()
            pdf_bytes = await descargar_archivo_telegram(doc["file_id"])
            dl_ms = (time.perf_counter() - t_dl) * 1000
            if not pdf_bytes:
                await _entregar_texto_o_error(chat_id, "⚠️ No pude descargar el PDF. Intenta de nuevo.", status_msg_id)
                return
            try:
                t_ia = time.perf_counter()
                extracted = await analizar_recibo_con_ia(pdf_bytes, "application/pdf", caption=(msg.get("caption") or "").strip())
                ia_ms = (time.perf_counter() - t_ia) * 1000
                draft = await crear_borrador_transaccion(
                    chat_id=chat_id,
                    monto=extracted["monto"],
                    tipo=extracted["tipo"],
                    categoria=extracted["categoria"],
                    descripcion=extracted["descripcion"],
                    fecha=extracted["fecha"],
                    moneda_original=extracted.get("moneda_original", "PEN"),
                    monto_original=extracted.get("monto_original"),
                    media_hash=extracted.get("media_hash"),
                    duplicate_warning=extracted.get("duplicate_warning", ""),
                )
                await guardar_mensaje_historial(chat_id, "user", f"[PDF: {file_name}]")
                await _enviar_preview_borrador(chat_id, draft, status_msg_id=status_msg_id)
                logger.info(
                    f"[PROFILING] PDF ({len(pdf_bytes)}B): descarga_tg={dl_ms:.0f}ms "
                    f"openai={ia_ms:.0f}ms total={(time.perf_counter() - t_msg_start) * 1000:.0f}ms"
                )
            except Exception as exc:
                logger.error(f"Error analizando PDF: {exc}", exc_info=True)
                await _entregar_texto_o_error(chat_id, f"⚠️ No pude procesar el PDF: {exc}", status_msg_id)
            return

        # 3. Nota de voz o texto
        texto_usuario = raw_text
        prefix_voz = ""
        dl_audio_ms = 0.0
        stt_ms = 0.0

        if "voice" in msg:
            status_res = await enviar_mensaje_telegram(chat_id, "🎙️ _Escuchando nota de voz..._")
            status_msg_id = status_res.get("message_id") if status_res else None
            voice = msg["voice"]
            t_dl = time.perf_counter()
            audio_bytes = await descargar_archivo_telegram(voice["file_id"])
            dl_audio_ms = (time.perf_counter() - t_dl) * 1000
            if not audio_bytes:
                await _entregar_texto_o_error(chat_id, "⚠️ No pude descargar la nota de voz.", status_msg_id)
                return
            try:
                t_stt = time.perf_counter()
                texto_usuario = await transcribir_audio_openai(audio_bytes, voice.get("mime_type", "audio/ogg"))
                stt_ms = (time.perf_counter() - t_stt) * 1000
                if not texto_usuario:
                    await _entregar_texto_o_error(
                        chat_id,
                        "🎙️ No logré entender el audio. ¿Puedes repetirlo o escribirlo?",
                        status_msg_id,
                    )
                    return
                prefix_voz = f'🎙️ *Entendí:* "{texto_usuario}"\n\n'
            except Exception as exc:
                logger.error(f"Error transcribiendo audio: {exc}", exc_info=True)
                await _entregar_texto_o_error(chat_id, f"⚠️ Error transcribiendo audio: {exc}", status_msg_id)
                return
        elif texto_usuario:
            status_res = await enviar_mensaje_telegram(chat_id, "💭 _Procesando..._")
            status_msg_id = status_res.get("message_id") if status_res else None

        if not texto_usuario:
            await enviar_mensaje_telegram(chat_id, "Envíame un texto, nota de voz, foto/captura o PDF.")
            return

        try:
            t_ia = time.perf_counter()
            respuesta, drafts = await ejecutar_agente_texto(chat_id, texto_usuario)
            ia_ms = (time.perf_counter() - t_ia) * 1000
        except Exception as exc:
            logger.error(f"Error ejecutando agente LangChain/OpenAI: {exc}", exc_info=True)
            await _entregar_texto_o_error(chat_id, f"⚠️ Error procesando tu mensaje: {exc}", status_msg_id)
            return

        t_out = time.perf_counter()
        await guardar_mensaje_historial(chat_id, "user", texto_usuario)
        if drafts:
            await _enviar_preview_borrador(chat_id, drafts[0], prefix=prefix_voz, status_msg_id=status_msg_id)
            for extra in drafts[1:]:
                await _enviar_preview_borrador(chat_id, extra)
            await guardar_mensaje_historial(chat_id, "assistant", f"Vista previa enviada ({len(drafts)} movimiento/s).")
        else:
            final_msg = f"{prefix_voz}{respuesta or 'Listo.'}"
            await guardar_mensaje_historial(chat_id, "assistant", respuesta or "Listo.")
            await _entregar_texto_o_error(chat_id, final_msg, status_msg_id)
        logger.info(
            f"[PROFILING] Mensaje texto/voz: descarga_audio={dl_audio_ms:.0f}ms stt={stt_ms:.0f}ms "
            f"ia={ia_ms:.0f}ms envio_y_sqlite={(time.perf_counter() - t_out) * 1000:.0f}ms "
            f"total={(time.perf_counter() - t_msg_start) * 1000:.0f}ms"
        )
    finally:
        stop_typing.set()
        typing_task.cancel()
        try:
            await typing_task
        except asyncio.CancelledError:
            pass


async def run_telegram_polling(stop_event: asyncio.Event) -> None:
    """Ejecuta Long Polling (getUpdates) en local con cliente HTTP dedicado."""
    if not _telegram_configured():
        logger.warning("Polling de Telegram omitido: falta TELEGRAM_BOT_TOKEN en .env")
        return

    async with httpx.AsyncClient(timeout=35.0) as polling_client:
        # Limpiar cualquier webhook previo (ej. despliegue antiguo en Cloud Run) para evitar 409 Conflict
        try:
            await polling_client.post(
                f"{settings.telegram_api_url}/deleteWebhook",
                json={"drop_pending_updates": False},
                timeout=10.0,
            )
        except Exception as exc:
            logger.warning(f"No se pudo limpiar webhook previo de Telegram: {exc}")

        logger.info("Telegram Long Polling iniciado.")
        offset = 0
        while not stop_event.is_set():
            try:
                res = await polling_client.get(
                    f"{settings.telegram_api_url}/getUpdates",
                    params={
                        "offset": offset,
                        "timeout": 25,
                        "allowed_updates": json.dumps(["message", "callback_query"]),
                    },
                )
                if res.status_code != 200:
                    logger.warning(f"Telegram getUpdates HTTP {res.status_code}: {res.text[:200]}")
                    await asyncio.sleep(3)
                    continue

                updates = res.json().get("result", [])
                for upd in updates:
                    offset = max(offset, upd["update_id"] + 1)
                    if "callback_query" in upd:
                        asyncio.create_task(manejar_callback_query(upd["callback_query"]))
                    elif "message" in upd:
                        asyncio.create_task(manejar_mensaje_telegram(upd["message"]))
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"Error en polling de Telegram: {exc}")
                await asyncio.sleep(3)

        logger.info("Telegram Long Polling detenido.")
