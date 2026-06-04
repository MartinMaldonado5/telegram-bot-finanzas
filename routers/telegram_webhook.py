import base64
import json
import asyncio
from fastapi import APIRouter, HTTPException, Request, BackgroundTasks

from config import logger, SECRET_TOKEN
from database import db, publisher_client, topic_path
from bot.agent import (
    procesar_agente_inteligente,
    obtener_datos_usuario_telegram,
    realizar_vinculacion,
    guardar_mensaje_historial,
    descargar_audio_telegram,
    descargar_foto_telegram,
    descargar_documento_telegram,
    actualizar_ultimo_mensaje_voz_historial,
    enviar_accion_chat_telegram,
    enviar_mensaje_telegram
)

router = APIRouter(tags=["Telegram"])

async def publicar_en_pubsub(payload: dict) -> bool:
    if not publisher_client or not topic_path:
        logger.error("PublisherClient de Pub/Sub no está disponible. No se pudo publicar el mensaje.")
        return False
    try:
        payload_bytes = json.dumps(payload).encode("utf-8")
        future = publisher_client.publish(topic_path, payload_bytes)
        message_id = await asyncio.to_thread(future.result)
        logger.info(f"Mensaje publicado exitosamente en Pub/Sub con ID oficial: {message_id}")
        return True
    except Exception as e:
        logger.error(f"Error al publicar en Pub/Sub usando SDK oficial: {e}")
        return False

async def procesar_webhook_en_segundo_plano(chat_id: int, msg: dict):
    await enviar_accion_chat_telegram(chat_id, "typing")
    
    user_info = await obtener_datos_usuario_telegram(chat_id)
    if not user_info:
        texto_clean = ""
        if "text" in msg:
            texto_clean = msg["text"].strip()
        elif "voice" in msg or "photo" in msg:
            await enviar_mensaje_telegram(chat_id, "🤖 Hola, veo que aún no has vinculado tu cuenta de Telegram con la aplicación web.\n\nEnvía el comando `/vincular` para recibir las instrucciones de 1 minuto.")
            return
            
        if texto_clean.startswith("/vincular") or texto_clean.startswith("/start"):
            if texto_clean.startswith("/start"):
                parts = texto_clean.split()
                if len(parts) == 2 and parts[1].isdigit() and len(parts[1]) == 6:
                    codigo_deep = parts[1]
                    respuesta = await realizar_vinculacion(chat_id, f"/vincular {codigo_deep}")
                    await enviar_mensaje_telegram(chat_id, respuesta)
                    return
                else:
                    texto_clean = "/vincular"
                    
            if texto_clean == "/vincular":
                await enviar_mensaje_telegram(chat_id, "👋 ¡Hola! Para poder usar este bot, necesitas vincular tu cuenta de la aplicación web.\n\n"
                                                       "1. Inicia sesión en: https://finanzaslima.online\n"
                                                       "2. Haz clic en 'Generar Código' en la sección 'Vincular Telegram 🤖' del menú.\n"
                                                       "3. Envía aquí el comando: `/vincular <TU_CODIGO_DE_6_DIGITOS>`")
                return
                
            respuesta = await realizar_vinculacion(chat_id, texto_clean)
            await enviar_mensaje_telegram(chat_id, respuesta)
            return
            
        await enviar_mensaje_telegram(chat_id, "🤖 Hola, veo que aún no has vinculado tu cuenta de Telegram con la aplicación web.\n\nEnvía el comando `/vincular` para recibir las instrucciones de 1 minuto.")
        return

    # Si ya está vinculado, procesamos el mensaje normal (texto, voz, foto o PDF)
    audio_bytes = None
    mime_type = None
    foto_bytes = None
    pdf_bytes = None
    texto_usuario = ""

    uid = user_info["uid"]
    nombre_usuario = user_info["name"]

    if "photo" in msg:
        file_id = msg["photo"][-1]["file_id"]
        await enviar_mensaje_telegram(chat_id, "📸 _Analizando imagen del recibo..._")
        await enviar_accion_chat_telegram(chat_id, "typing")
        
        foto_bytes = await descargar_foto_telegram(file_id)
        if not foto_bytes:
            await enviar_mensaje_telegram(chat_id, "⚠️ No logré descargar la foto del recibo. Por favor intenta de nuevo.")
            return
            
        caption = msg.get("caption", "").strip()
        hist_text = f"[Foto de recibo] {caption}".strip() if caption else "[Foto de recibo]"
        await guardar_mensaje_historial(uid, "user", hist_text)
        texto_usuario = caption
    elif "document" in msg:
        doc = msg["document"]
        mime = doc.get("mime_type", "")
        file_name = doc.get("file_name", "documento.pdf")
        
        if mime == "application/pdf" or file_name.lower().endswith(".pdf"):
            file_id = doc["file_id"]
            await enviar_mensaje_telegram(chat_id, "📄 _Analizando el documento PDF..._")
            await enviar_accion_chat_telegram(chat_id, "typing")
            
            pdf_bytes = await descargar_documento_telegram(file_id)
            if not pdf_bytes:
                await enviar_mensaje_telegram(chat_id, "⚠️ No logré descargar el archivo PDF. Por favor intenta de nuevo.")
                return
                
            await guardar_mensaje_historial(uid, "user", f"[Documento PDF: {file_name}]")
            texto_usuario = ""
        else:
            await enviar_mensaje_telegram(chat_id, "🤖 Por el momento solo puedo procesar documentos PDF. Envía tu comprobante o boleta en formato PDF.")
            return
    elif "voice" in msg:
        file_id = msg["voice"]["file_id"]
        await enviar_mensaje_telegram(chat_id, "🎙️ _Escuchando nota de voz..._")
        await enviar_accion_chat_telegram(chat_id, "typing")
        
        audio_data = await descargar_audio_telegram(file_id)
        if not audio_data:
            await enviar_mensaje_telegram(chat_id, "⚠️ No logré descargar el audio de los servidores de Telegram. Por favor intenta nuevamente o envíame un texto.")
            return
            
        audio_bytes, mime_type = audio_data
        await guardar_mensaje_historial(uid, "user", "[Nota de voz]")
        texto_usuario = "" 
    elif "text" in msg:
        texto_usuario = msg["text"]
        await guardar_mensaje_historial(uid, "user", texto_usuario)
    else:
        await enviar_mensaje_telegram(chat_id, "🤖 Por el momento solo puedo entender tus mensajes de texto, fotos de recibos, documentos PDF y notas de voz.")
        return

    await enviar_accion_chat_telegram(chat_id, "typing")
        
    respuesta_agente = await procesar_agente_inteligente(chat_id, texto_usuario, uid, nombre_usuario, audio_bytes, mime_type, foto_bytes, pdf_bytes)
    
    if audio_bytes and mime_type:
        transcripcion = ""
        if '📝 Entendí: "' in respuesta_agente:
            try:
                start = respuesta_agente.find('📝 Entendí: "') + len('📝 Entendí: "')
                end = respuesta_agente.find('"', start)
                if start != -1 and end != -1:
                    transcripcion = respuesta_agente[start:end]
            except Exception:
                pass
        
        if transcripcion:
            await actualizar_ultimo_mensaje_voz_historial(uid, transcripcion)
            
    await enviar_mensaje_telegram(chat_id, respuesta_agente)

# Endpoint POST: Recibir Webhooks de Telegram (Recepción ultra-rápida y fallback local)
@router.post("/telegram-webhook")
async def telegram_webhook(request: Request, background_tasks: BackgroundTasks):
    try:
        payload = await request.json()
    except Exception:
        return {"status": "bad_request"}
        
    if "message" not in payload:
        return {"status": "ignored"}
        
    enqueued = await publicar_en_pubsub(payload)
    if not enqueued:
        logger.warning("Pub/Sub no disponible o falló. Procesando mensaje localmente con BackgroundTasks...")
        msg = payload["message"]
        chat_id = msg["chat"]["id"]
        background_tasks.add_task(procesar_webhook_en_segundo_plano, chat_id, msg)
        return {"status": "processed_locally"}
        
    return {"status": "accepted"}

# Núcleo de lógica común para procesar el worker de Pub/Sub
async def procesar_webhook_worker_core(request: Request, background_tasks: BackgroundTasks):
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Cuerpo de petición inválido.")
        
    if "message" not in payload or "data" not in payload["message"]:
        logger.error("Mensaje recibido en el worker no tiene el formato estándar de Pub/Sub.")
        return {"status": "ignored"}
        
    try:
        data_b64 = payload["message"]["data"]
        data_bytes = base64.b64decode(data_b64)
        telegram_payload = json.loads(data_bytes)
    except Exception as e:
        logger.error(f"Error al decodificar payload de Pub/Sub: {e}")
        raise HTTPException(status_code=400, detail="Error de decodificación.")
        
    if "message" not in telegram_payload:
        return {"status": "ignored"}
        
    msg = telegram_payload["message"]
    chat_id = msg["chat"]["id"]
    
    background_tasks.add_task(procesar_webhook_en_segundo_plano, chat_id, msg)
    
    return {"status": "processed"}

# Endpoint POST Worker Seguro: Validado mediante cabecera HTTP 'X-Webhook-Secret'
@router.post("/telegram-webhook-worker")
async def telegram_webhook_worker_secure(request: Request, background_tasks: BackgroundTasks):
    secret_header = request.headers.get("X-Webhook-Secret")
    if not secret_header or secret_header != SECRET_TOKEN:
        logger.error("Acceso denegado: Token secreto no provisto o inválido en cabecera 'X-Webhook-Secret'.")
        raise HTTPException(status_code=401, detail="No autorizado.")
        
    return await procesar_webhook_worker_core(request, background_tasks)

# Endpoint POST Worker Legado: Invocado asíncronamente por GCP Pub/Sub (Deprecado)
@router.post("/telegram-webhook-worker/{secret}")
async def telegram_webhook_worker_legacy(secret: str, request: Request, background_tasks: BackgroundTasks):
    if secret != SECRET_TOKEN:
        logger.error("Intento de acceso no autorizado al worker legado con token secreto inválido.")
        raise HTTPException(status_code=401, detail="No autorizado.")
        
    logger.warning("Uso de endpoint legado para el worker. Por favor, actualiza la suscripción push para usar el header 'X-Webhook-Secret'.")
    return await procesar_webhook_worker_core(request, background_tasks)
