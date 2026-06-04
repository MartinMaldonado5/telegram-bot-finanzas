import os
import asyncio
import json
import time
import random
import string
from typing import Optional, List
from datetime import timedelta
from google import genai
from google.genai import types
from google.cloud import firestore
from firebase_admin import auth

from config import settings, logger, obtener_fecha_hora_lima
from database import db, http_client
from bot.tools import BotTools
from services.currency import consultar_tipo_cambio

# Inicializar el cliente oficial de Google GenAI
try:
    gemini_client = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else None
except Exception as e:
    gemini_client = None
    logger.error(f"Error al inicializar el cliente oficial Google GenAI: {e}")

# Caché en memoria global para evitar consultas repetitivas de lectura a Firestore
# Mapea chat_id -> {"uid": uid, "name": name}
TELEGRAM_USER_CACHE = {}

async def obtener_datos_usuario_telegram(chat_id: int) -> Optional[dict]:
    # Buscar en caché en memoria primero para máxima velocidad (~0ms)
    if chat_id in TELEGRAM_USER_CACHE:
        return TELEGRAM_USER_CACHE[chat_id]
        
    if not db:
        return None
    try:
        # Obtenemos el documento completo para leer el uid (doc.id) y displayName de una sola lectura
        docs = db.collection("usuarios").where("telegram_chat_id", "==", chat_id).limit(1).stream()
        async for doc in docs:
            uid = doc.id
            data = doc.to_dict()
            name = data.get("displayName")
            
            # RETROCOMPATIBILIDAD: Si el displayName no existe en Firestore (usuario antiguo),
            # lo recuperamos de Firebase Admin Auth de forma automática y transparente
            if not name:
                try:
                    user_record = await asyncio.to_thread(auth.get_user, uid)
                    name = user_record.display_name or "Usuario"
                    
                    # Actualizar en Firestore para persistencia permanente
                    await db.collection("usuarios").document(uid).update({"displayName": name})
                    logger.info(f"Migración en caliente exitosa: displayName '{name}' guardado para usuario antiguo {uid}.")
                except Exception as auth_err:
                    logger.error(f"Error al recuperar display_name de Firebase Auth para usuario {uid}: {auth_err}")
                    name = "Usuario"
            
            user_info = {
                "uid": uid,
                "name": name
            }
            TELEGRAM_USER_CACHE[chat_id] = user_info  # Guardar en caché para futuras peticiones
            return user_info
    except Exception as e:
        logger.error(f"Error al buscar datos de usuario por telegram_chat_id: {e}")
    return None

async def guardar_mensaje_historial(uid: str, role: str, text: str):
    if not db:
        return
    try:
        ref = db.collection("usuarios").document(uid).collection("chat_history").document()
        await ref.set({
            "role": role,
            "text": text,
            "timestamp": firestore.SERVER_TIMESTAMP
        })
    except Exception as e:
        logger.error(f"Error al guardar mensaje en historial: {e}")

async def obtener_historial_conversacion(uid: str, limite: int = 10) -> List[dict]:
    if not db:
        return []
    try:
        docs = db.collection("usuarios").document(uid).collection("chat_history").order_by("timestamp", direction=firestore.Query.DESCENDING).limit(limite).stream()
        messages = []
        async for doc in docs:
            data = doc.to_dict()
            messages.append({
                "role": data.get("role"),
                "text": data.get("text")
            })
        messages.reverse()
        
        contents = []
        for msg in messages:
            contents.append({
                "role": msg["role"],
                "parts": [{"text": msg["text"]}]
            })
        return contents
    except Exception as e:
        logger.error(f"Error al obtener historial de conversación: {e}")
        return []

async def realizar_vinculacion(chat_id: int, texto_usuario: str) -> str:
    parts = texto_usuario.split()
    if len(parts) < 2:
        return "⚠️ Por favor ingresa el código. Ejemplo: `/vincular 123456`"
    
    codigo = parts[1].strip()
    try:
        ref_codigo = db.collection("codigos_telegram").document(codigo)
        doc_codigo = await ref_codigo.get()
        if not doc_codigo.exists:
            return "❌ Código inválido o expirado. Genéralo nuevamente en la aplicación web."
        
        data_codigo = doc_codigo.to_dict()
        uid = data_codigo["uid"]
        name = data_codigo.get("displayName", "Usuario")
        
        # Guardar en el perfil del usuario (incluyendo el displayName de Google)
        await db.collection("usuarios").document(uid).set({
            "telegram_chat_id": chat_id,
            "displayName": name
        }, merge=True)
        
        # Registrar en la caché en memoria inmediatamente
        TELEGRAM_USER_CACHE[chat_id] = {
            "uid": uid,
            "name": name
        }
        
        # Eliminar el código usado
        await ref_codigo.delete()
        
        return f"🎉 ¡Hola {name}! Tu cuenta de Telegram ha sido vinculada con éxito. Ya puedes enviarme mensajes de texto o notas de voz para controlar tus finanzas de forma segura. 🤖💼"
    except Exception as e:
        return f"❌ Ocurrió un error al vincular la cuenta: {e}"

async def descargar_audio_telegram(file_id: str) -> Optional[tuple[bytes, str]]:
    try:
        res = await http_client.get(f"{settings.telegram_api_url}/getFile", params={"file_id": file_id})
        if res.status_code != 200:
            return None
        file_data = res.json()
        if not file_data.get("ok"):
            return None
        file_path = file_data["result"]["file_path"]
        
        # Descargar archivo binario (.oga)
        audio_url = f"https://api.telegram.org/file/bot{settings.telegram_bot_token}/{file_path}"
        audio_res = await http_client.get(audio_url)
        if audio_res.status_code != 200:
            return None
        
        # Determinar mimeType (normalmente audio/ogg para notas de voz de Telegram)
        mime_type = "audio/ogg"
        if file_path.lower().endswith(".mp3"):
            mime_type = "audio/mp3"
        elif file_path.lower().endswith(".wav"):
            mime_type = "audio/wav"
        elif file_path.lower().endswith(".opus"):
            mime_type = "audio/opus"
            
        return audio_res.content, mime_type
    except Exception as e:
        logger.error(f"Error al descargar audio de Telegram: {e}")
        return None

async def descargar_foto_telegram(file_id: str) -> Optional[bytes]:
    try:
        res = await http_client.get(f"{settings.telegram_api_url}/getFile", params={"file_id": file_id})
        if res.status_code != 200:
            return None
        file_data = res.json()
        if not file_data.get("ok"):
            return None
        file_path = file_data["result"]["file_path"]
        
        # Descargar archivo binario
        foto_url = f"https://api.telegram.org/file/bot{settings.telegram_bot_token}/{file_path}"
        foto_res = await http_client.get(foto_url)
        if foto_res.status_code != 200:
            return None
            
        return foto_res.content
    except Exception as e:
        logger.error(f"Error al descargar foto de Telegram: {e}")
        return None

async def descargar_documento_telegram(file_id: str) -> Optional[bytes]:
    try:
        res = await http_client.get(f"{settings.telegram_api_url}/getFile", params={"file_id": file_id})
        if res.status_code != 200:
            return None
        file_data = res.json()
        if not file_data.get("ok"):
            return None
        file_path = file_data["result"]["file_path"]
        
        # Descargar archivo binario
        doc_url = f"https://api.telegram.org/file/bot{settings.telegram_bot_token}/{file_path}"
        doc_res = await http_client.get(doc_url)
        if doc_res.status_code != 200:
            return None
            
        return doc_res.content
    except Exception as e:
        logger.error(f"Error al descargar documento de Telegram: {e}")
        return None

async def actualizar_ultimo_mensaje_voz_historial(uid: str, texto_transcrito: str):
    if not db:
        return
    try:
        # Obtener el último mensaje de la colección de chat_history del usuario
        docs = db.collection("usuarios").document(uid).collection("chat_history")\
                 .order_by("timestamp", direction=firestore.Query.DESCENDING).limit(1).stream()
        async for doc in docs:
            data = doc.to_dict()
            if data.get("role") == "user" and data.get("text") == "[Nota de voz]":
                await doc.reference.update({"text": f"[Voz] {texto_transcrito}"})
                break
    except Exception as e:
        logger.error(f"Error al actualizar nota de voz en historial: {e}")

async def enviar_accion_chat_telegram(chat_id: int, accion: str = "typing"):
    try:
        await http_client.post(
            f"{settings.telegram_api_url}/sendChatAction",
            json={
                "chat_id": chat_id,
                "action": accion
            }
        )
    except Exception as e:
        logger.warning(f"Error al enviar accion de chat a Telegram: {e}")

async def enviar_mensaje_telegram(chat_id: int, texto: str):
    try:
        # Intentar enviar con Markdown primero
        response = await http_client.post(
            f"{settings.telegram_api_url}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": texto,
                "parse_mode": "Markdown"
            }
        )
        
        # Si Telegram rechaza el Markdown (caracteres especiales no escapados),
        # reenviar sin parse_mode para que el mensaje siempre llegue al usuario
        if response.status_code != 200:
            logger.warning(f"Telegram rechazó Markdown (status {response.status_code}), reenviando sin formato.")
            response_fallback = await http_client.post(
                f"{settings.telegram_api_url}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": texto
                }
            )
            if response_fallback.status_code != 200:
                logger.error(f"Error al enviar mensaje a Telegram incluso sin Markdown: {response_fallback.status_code} - {response_fallback.text}")
    except Exception as e:
        logger.error(f"Error al enviar mensaje a Telegram: {e}")

async def procesar_agente_inteligente(chat_id: int, texto_usuario: str, uid: str, nombre_usuario: str, audio_bytes: bytes = None, mime_type: str = None, foto_bytes: bytes = None, pdf_bytes: bytes = None) -> str:
    t0 = time.time()
    
    # Instanciar las herramientas asociadas al contexto de sesión actual
    bt = BotTools(uid=uid, chat_id=chat_id, nombre_usuario=nombre_usuario)
    
    # 1. Prompt de sistema dinámico
    ahora_lima = obtener_fecha_hora_lima()
    fecha_hoy = ahora_lima.strftime("%Y-%m-%d")
    hora_actual = ahora_lima.strftime("%H:%M:%S")
    
    dias_semana = {
        "Monday": "Lunes", "Tuesday": "Martes", "Wednesday": "Miércoles",
        "Thursday": "Jueves", "Friday": "Viernes", "Saturday": "Sábado", "Sunday": "Domingo"
    }
    dia_nombre = dias_semana.get(ahora_lima.strftime("%A"), ahora_lima.strftime("%A"))
    
    meses = {
        1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
        7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"
    }
    mes_nombre = meses.get(ahora_lima.month, str(ahora_lima.month))
    
    ayer_lima = (ahora_lima - timedelta(days=1)).strftime("%Y-%m-%d")
    anteayer_lima = (ahora_lima - timedelta(days=2)).strftime("%Y-%m-%d")
    
    prompt_sistema = f"""Eres un asesor financiero experto y sumamente amigable.
    Tu labor es procesar los mensajes de tu usuario, cuyo nombre es {nombre_usuario}. Dirígete a él de forma personalizada por su nombre de manera natural, afectuosa y motivadora.
    Ayúdale a gestionar sus finanzas usando tus herramientas de Firestore de forma impecable.
    
    PENSAMIENTO INTERNO (Chain of Thought):
    Antes de cualquier respuesta o llamada a herramienta, DEBES escribir obligatoriamente un bloque de análisis breve en español en el siguiente formato exacto:
    `[PENSAMIENTO: Objetivo=<objetivo final del usuario> | Faltantes=<datos que faltan para actuar> | Plan=<herramientas a llamar y en qué orden>]`
    Esto te sirve para estructurar tu mente de agente antes de tomar decisiones. No te saltes este paso.
    
    CONTEXTO DE TIEMPO Y FECHA ACTUAL EN LIMA, PERÚ (UTC-5):
    - Fecha de hoy: {fecha_hoy}
    - Hora actual: {hora_actual}
    - Día de la semana: {dia_nombre}
    - Mes actual: {mes_nombre}
    
    GUÍA PARA FECHAS RELATIVAS Y COMPLEJAS:
    - Si el usuario menciona 'hoy', la fecha correspondiente es: {fecha_hoy}
    - Si el usuario menciona 'ayer', la fecha correspondiente es estrictamente: {ayer_lima}
    - Si el usuario menciona 'anteayer', la fecha correspondiente es estrictamente: {anteayer_lima}
    - Si el usuario menciona 'el mes pasado', calcula el mes anterior al actual.
    - Si menciona un día específico del mes pasado, deduce la fecha exacta en formato 'YYYY-MM-DD' calculando matemáticamente el año y mes anterior antes de invocar la herramienta.
    
    Reglas del Agente:
    1. Si el usuario indica un gasto, egreso, ingreso, abono o ganancia, debes llamar a la herramienta 'registrar_transaccion'.
    2. Si pregunta sobre su balance, saldo o cómo van sus finanzas, llama a 'consultar_balance_actual'.
    3. Si te pide ver sus últimos movimientos, llama a 'listar_movimientos_recientes'.
    4. Si pregunta por su transacción MÁS ALTA, MÁS BAJA, mayor gasto, etc., llama a 'buscar_transaccion_extrema'.
    5. Si pregunta por transacciones de una categoría específica, llama a 'buscar_transacciones_por_categoria'.
    6. Si pide un desglose o resumen por categorías, llama a 'obtener_resumen_por_categorias'.
    7. Responde con un tono motivador, profesional y cercano, resumiendo el resultado de la acción de forma amigable.
    
    EVITAR HEREDAR PARÁMETROS IMPLÍCITOS:
    - Si el usuario te pide registrar un gasto o ingreso pero NO especifica el monto o la categoría, NO los asumas ni los heredes de mensajes anteriores en el historial de conversación (a menos que el usuario diga explícitamente "el mismo monto" o "lo mismo"). Detente y pídele amigablemente al usuario los datos específicos que faltan (ej. "¿De cuánto fue el monto?" o "¿A qué categoría corresponde?").
    
    VALIDACIÓN DE IMÁGENES Y COMPROBANTES:
    - Si la foto enviada por el usuario es ilegible, está borrosa, vacía, en blanco o no contiene datos numéricos claros de un recibo o ticket de pago, NO intentes deducir ni inventar montos del historial anterior. Dile de forma atenta al usuario que la imagen no es legible o está en blanco, y pídele que digite el monto o suba otra foto.
    8. MEMORIA CONVERSACIONAL: Tienes acceso a los últimos mensajes. Si el usuario te envía un dato faltante en respuesta a una pregunta tuya, únelo con el contexto anterior.
    9. IMPORTANTE: Elige la herramienta MÁS ESPECÍFICA para cada consulta.
    10. Si el usuario te pide buscar transacciones con múltiples condiciones complejas o preguntas multivariables, llama a 'ejecutar_consulta_financiera'.
    11. Si el usuario pregunta por el tipo de cambio, o quiere saber a cuánto cotiza el dólar o el euro, llama a 'consultar_tipo_cambio'.
    12. Si el usuario quiere registrar una transacción en una moneda extranjera, llama de inmediato a la herramienta 'registrar_transaccion' pasándole el parámetro 'moneda' adecuado. La herramienta se encarga de la conversión internamente de forma automática.
    13. VERIFICACIÓN Y AUTO-SANACIÓN: Si el usuario te pide comprobar la consistencia de sus balances o si sientes que hay errores lógicos en el resumen acumulado, debes llamar a la herramienta 'verificar_consistencia_datos'. Si el resultado indica discrepancias ('INCONSISTENTE'), llama inmediatamente a la herramienta 'reparar_balances_desalineados' en el siguiente turno para sanar los datos de forma autónoma.
    14. PLATAFORMA WEB DEL PROYECTO: Este proyecto cuenta con una aplicación web interactiva en tiempo real (Panel o Plataforma Web) ubicada en: https://finanzaslima.online
        - Si el usuario te pregunta por la página web, la plataforma, el panel, la app o cómo ver sus gráficos e iniciar sesión, respóndele de manera amigable y clara proporcionándole el enlace directo: https://finanzaslima.online.
        - Explícale que en la web puede ver sus gráficos de gastos e ingresos interactivos, revisar el historial completo de sus movimientos financieros y generar el código de 6 dígitos para la vinculación con Telegram.
    15. GESTIÓN DE DEUDAS: Si el usuario te indica que debe dinero (ej. "debo 50 soles a Carlos") o que le deben dinero (ej. "Carlos me debe 100 soles"), llama a 'registrar_deuda'. Si te pide listar deudas o saldos por cobrar, llama a 'listar_deudas'.
    16. RECORDATORIOS Y ALERTAS: Si el usuario te pide recordar un compromiso o pago para una fecha futura (ej. "recuérdame pagar el internet el 10 de este mes"), llama a 'registrar_recordatorio'. Para ver sus recordatorios, llama a 'listar_recordatorios'.
    17. FECHAS RELATIVAS COMPLEJAS: Si el usuario te hace una pregunta temporal compleja (ej. "fin de semana pasado") y tienes dudas sobre las fechas exactas, llama a 'calcular_fecha_relativa' para obtener el rango o fecha precisa en formato AAAA-MM-DD.
    """

    # Definición de herramientas en formato OpenAPI para la API REST de Gemini
    tools = [
        {
            "functionDeclarations": [
                {
                    "name": "registrar_transaccion",
                    "description": "Registra un nuevo movimiento (ingreso o egreso) en la cuenta de finanzas del usuario.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "monto": {"type": "NUMBER", "description": "El monto de dinero. Debe ser positivo."},
                            "tipo": {"type": "STRING", "description": "Debe ser estrictamente 'ingreso' o 'egreso'."},
                            "categoria": {"type": "STRING", "description": "Clasificación estricta. Elegir entre: 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros'."},
                            "descripcion": {"type": "STRING", "description": "Detalle opcional del movimiento (ej: Almuerzo de trabajo)."},
                            "fecha": {"type": "STRING", "description": "Fecha en formato AAAA-MM-DD. Si no se especifica, usar hoy."},
                            "moneda": {"type": "STRING", "description": "Código de la moneda (PEN, USD, EUR). Por defecto PEN."}
                        },
                        "required": ["monto", "tipo", "categoria"]
                    }
                },
                {
                    "name": "consultar_balance_actual",
                    "description": "Consulta el saldo neto, ingresos totales y egresos totales acumulados del usuario en Firestore.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "moneda_destino": {"type": "STRING", "description": "Código opcional de la moneda extranjera a la que convertir el balance (ej. USD, EUR, PEN)."}
                        }
                    }
                },
                {
                    "name": "listar_movimientos_recientes",
                    "description": "Retorna una lista de las transacciones financieras más recientes del usuario, ordenadas por fecha. Usar SOLO para historial general.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "limite": {"type": "INTEGER", "description": "Límite de transacciones a retornar (ej: 5)."}
                        }
                    }
                },
                {
                    "name": "buscar_transaccion_extrema",
                    "description": "Busca la transacción más alta (mayor monto) o más baja (menor monto) del usuario. Ideal para preguntas como 'cuál fue mi mayor gasto', 'mi ingreso más alto', 'el gasto más pequeño'.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "tipo_filtro": {"type": "STRING", "description": "Filtrar por 'ingreso', 'egreso' o 'todos'."},
                            "orden": {"type": "STRING", "description": "'mayor' para la más alta, 'menor' para la más baja."}
                        },
                        "required": ["tipo_filtro", "orden"]
                    }
                },
                {
                    "name": "buscar_transacciones_por_categoria",
                    "description": "Busca transacciones filtradas por categoría específica. Ideal para preguntas como 'cuánto gasté en comida', 'mis gastos de transporte', 'movimientos de entretenimiento'.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "categoria": {"type": "STRING", "description": "La categoría a filtrar: 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento' u 'Otros'."},
                            "limite": {"type": "INTEGER", "description": "Cantidad máxima de resultados (por defecto 5)."}
                        },
                        "required": ["categoria"]
                    }
                },
                {
                    "name": "obtener_resumen_por_categorias",
                    "description": "Genera un desglose de gastos e ingresos agrupados por categoría. Ideal para preguntas como 'en qué gasto más', 'dame un resumen por categorías', 'desglose de mis finanzas'."
                },
                {
                    "name": "ejecutar_consulta_financiera",
                    "description": "Busca y filtra transacciones del usuario de manera avanzada y flexible por rango de fechas, montos mínimos/máximos, tipo de transacción y categoría.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "fecha_inicio": {"type": "STRING", "description": "Fecha de inicio en formato AAAA-MM-DD (opcional)."},
                            "fecha_fin": {"type": "STRING", "description": "Fecha de fin en formato AAAA-MM-DD (opcional)."},
                            "categoria": {"type": "STRING", "description": "Categoría exacta (opcional): 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros'."},
                            "monto_minimo": {"type": "NUMBER", "description": "Monto mínimo de la transacción (opcional)."},
                            "monto_maximo": {"type": "NUMBER", "description": "Monto máximo de la transacción (opcional)."},
                            "tipo": {"type": "STRING", "description": "Tipo de transacción: 'ingreso' o 'egreso' (opcional)."},
                            "limite": {"type": "INTEGER", "description": "Límite máximo de resultados (opcional, por defecto 10)."}
                        }
                    }
                },
                {
                    "name": "consultar_tipo_cambio",
                    "description": "Consulta el tipo de cambio oficial (en tiempo real o histórico) entre una moneda extranjera (ej. USD, EUR) y Soles (PEN).",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "moneda_origen": {"type": "STRING", "description": "Código de la moneda extranjera en 3 letras (ej. USD, EUR)."},
                            "moneda_destino": {"type": "STRING", "description": "Código de la moneda de destino en 3 letras. Por defecto PEN."},
                            "fecha": {"type": "STRING", "description": "Fecha específica en formato AAAA-MM-DD para consultar el tipo de cambio histórico (opcional)."}
                        },
                        "required": ["moneda_origen"]
                    }
                },
                {
                    "name": "verificar_consistencia_datos",
                    "description": "Verifica si la suma matemática de todas las transacciones individuales coincide con el resumen consolidado en Firestore."
                },
                {
                    "name": "reparar_balances_desalineados",
                    "description": "Borra el resumen consolidado general y lo recalcula sumando de forma atómica todas las transacciones individuales en la base de datos."
                },
                {
                    "name": "registrar_deuda",
                    "description": "Registra una deuda activa o cuenta por cobrar.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "persona": {"type": "STRING", "description": "Nombre de la persona involucrada."},
                            "monto": {"type": "NUMBER", "description": "Monto de la deuda (debe ser positivo)."},
                            "tipo": {"type": "STRING", "description": "Tipo de deuda. Debe ser estrictamente 'debo' (si yo le debo a la persona) o 'me_deben' (si la persona me debe a mí)."},
                            "descripcion": {"type": "STRING", "description": "Detalle u observaciones opcionales."}
                        },
                        "required": ["persona", "monto", "tipo"]
                    }
                },
                {
                    "name": "listar_deudas",
                    "description": "Lista todas las deudas y cuentas por cobrar activas del usuario."
                },
                {
                    "name": "registrar_recordatorio",
                    "description": "Registra un recordatorio con fecha y título.",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "titulo": {"type": "STRING", "description": "Título o asunto del recordatorio."},
                            "fecha": {"type": "STRING", "description": "Fecha del recordatorio en formato AAAA-MM-DD."},
                            "descripcion": {"type": "STRING", "description": "Descripción u observaciones opcionales."}
                        },
                        "required": ["titulo", "fecha"]
                    }
                },
                {
                    "name": "listar_recordatorios",
                    "description": "Retorna la lista de todos los recordatorios activos y pendientes del usuario."
                },
                {
                    "name": "calcular_fecha_relativa",
                    "description": "Calcula una fecha exacta en formato AAAA-MM-DD a partir de expresiones de tiempo relativas (ej. 'fin de semana pasado', 'hace 3 dias').",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {
                            "expresion": {"type": "STRING", "description": "La expresión de tiempo relativa (ej. 'fin de semana pasado', 'hace 5 dias')."}
                        },
                        "required": ["expresion"]
                    }
                }
            ]
        }
    ]


    t_hist_start = time.time()
    historial = await obtener_historial_conversacion(uid, limite=10)
    logger.info(f"[PROFILING] Cargar historial de Firestore tomo: {time.time() - t_hist_start:.4f}s")
    
    # Si hay una foto, inyectamos la imagen directamente en Gemini 3.1 Flash Lite
    if foto_bytes:
        foto_part = types.Part.from_bytes(data=foto_bytes, mime_type="image/jpeg")
        instruction_part = types.Part.from_text(text=(
            "Analiza esta foto de boleta, ticket o recibo de compra. "
            "Deduce el comercio, la fecha (si no la ves usa hoy), el monto total pagado, y la categoría adecuada (Comida, Transporte, Sueldo, Hogar, Entretenimiento, Otros). "
            "Luego, registra esta transacción llamando de inmediato a la herramienta 'registrar_transaccion' con los valores correspondientes. "
            "En tu respuesta en texto para el usuario, comienza SIEMPRE con una línea que empiece con '📝 Escaneé el recibo: ...' detallando de forma amigable y motivadora lo que lograste detectar."
        ))
        
        inyectado = False
        if historial:
            for i in range(len(historial) - 1, -1, -1):
                if historial[i]["role"] == "user":
                    historial[i]["parts"] = [foto_part, instruction_part]
                    inyectado = True
                    break
        
        if not inyectado:
            historial.append({
                "role": "user",
                "parts": [foto_part, instruction_part]
            })
    # Si hay un PDF, inyectamos los bytes del PDF
    elif pdf_bytes:
        pdf_part = types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf")
        instruction_part = types.Part.from_text(text=(
            "Analiza este documento PDF de tu compra o boleta. "
            "Deduce el comercio, la fecha (si no la ves usa hoy), el monto total pagado, y la categoría adecuada (Comida, Transporte, Sueldo, Hogar, Entretenimiento, Otros). "
            "Luego, registra esta transacción llamando de inmediato a la herramienta 'registrar_transaccion' con los valores correspondientes. "
            "En tu respuesta en texto para el usuario, comienza SIEMPRE con una línea que empiece con '📝 Leí el documento PDF: ...' detallando de forma amigable y motivadora lo que lograste detectar."
        ))
        
        inyectado = False
        if historial:
            for i in range(len(historial) - 1, -1, -1):
                if historial[i]["role"] == "user":
                    historial[i]["parts"] = [pdf_part, instruction_part]
                    inyectado = True
                    break
        
        if not inyectado:
            historial.append({
                "role": "user",
                "parts": [pdf_part, instruction_part]
            })
    # Si hay audio, inyectamos los bytes de audio
    elif audio_bytes and mime_type:
        audio_part = types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)
        instruction_part = types.Part.from_text(text="Escucha este audio y realiza la acción financiera adecuada. En tu respuesta en texto para el usuario, comienza SIEMPRE escribiendo la transcripción exacta de lo que escuchaste en una línea dedicada que empiece con '📝 Entendí: \"...\"' seguida de un salto de línea, y luego tu respuesta amigable.")
        
        inyectado = False
        if historial:
            for i in range(len(historial) - 1, -1, -1):
                if historial[i]["role"] == "user":
                    historial[i]["parts"] = [audio_part, instruction_part]
                    inyectado = True
                    break
        
        if not inyectado:
            historial.append({
                "role": "user",
                "parts": [audio_part, instruction_part]
            })
    else:
        # Lógica de texto normal
        if not historial:
            historial = [
                {
                    "role": "user",
                    "parts": [{"text": texto_usuario}]
                }
            ]

    if not gemini_client:
        logger.error("Cliente oficial Google GenAI no está inicializado.")
        return "⚠️ Error: El motor de Inteligencia Artificial (Gemini) no está configurado en el servidor."
    try:
        # Convertir el historial a una lista de objetos Content del SDK
        contents = []
        for msg in historial:
            if isinstance(msg, dict):
                parts = []
                for p in msg.get("parts", []):
                    if isinstance(p, dict) and "text" in p:
                        parts.append(types.Part.from_text(text=p["text"]))
                    else:
                        parts.append(p)
                contents.append(types.Content(role=msg.get("role"), parts=parts))
            else:
                contents.append(msg)

        max_turns = 5
        turn = 0
        final_text = ""

        while turn < max_turns:
            t_turn_start = time.time()
            response = await asyncio.to_thread(
                gemini_client.models.generate_content,
                model='gemini-3.1-flash-lite',
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=prompt_sistema,
                    temperature=0.2,
                    tools=tools
                )
            )
            
            logger.info(f"[PROFILING] Turno {turn} de Gemini tomó: {time.time() - t_turn_start:.4f}s")
            
            # Registrar el contenido devuelto por el modelo
            model_content = response.candidates[0].content
            contents.append(model_content)
            
            function_calls = response.function_calls
            if not function_calls:
                # No hay llamadas a funciones en este turno; obtuvimos la respuesta final
                final_text = response.text or ""
                break
                
            # Hay llamadas a funciones. Ejecutamos todas en este turno
            tool_parts = []
            for call in function_calls:
                name = call.name
                args = call.args
                call_id = getattr(call, "id", None)
                
                logger.info(f"Gemini solicita ejecutar herramienta '{name}' con argumentos: {args}")
                t_tool_start = time.time()
                result = None
                
                # Ejecutar herramienta mapeada al objeto BotTools
                if name == "registrar_transaccion":
                    result = await bt.registrar_transaccion(**args)
                elif name == "consultar_balance_actual":
                    result = await bt.consultar_balance_actual(**args)
                elif name == "listar_movimientos_recientes":
                    result = await bt.listar_movimientos_recientes(**args)
                elif name == "buscar_transaccion_extrema":
                    result = await bt.buscar_transaccion_extrema(**args)
                elif name == "buscar_transacciones_por_categoria":
                    result = await bt.buscar_transacciones_por_categoria(**args)
                elif name == "obtener_resumen_por_categorias":
                    result = await bt.obtener_resumen_por_categorias()
                elif name == "ejecutar_consulta_financiera":
                    result = await bt.ejecutar_consulta_financiera(**args)
                elif name == "consultar_tipo_cambio":
                    moneda_origen = args.get("moneda_origen")
                    moneda_destino = args.get("moneda_destino", "PEN")
                    fecha = args.get("fecha")
                    try:
                        tasa = await consultar_tipo_cambio(moneda_origen, moneda_destino, fecha=fecha)
                        result = f"TASA|{moneda_origen.upper()}|{moneda_destino.upper()}|{tasa:.4f}|{fecha or 'HOY'}"
                    except Exception as e:
                        result = f"ERROR|No se pudo consultar la tasa: {e}"
                elif name == "verificar_consistencia_datos":
                    result = await bt.verificar_consistencia_datos()
                elif name == "reparar_balances_desalineados":
                    result = await bt.reparar_balances_desalineados()
                elif name == "registrar_deuda":
                    result = await bt.registrar_deuda(**args)
                elif name == "listar_deudas":
                    result = await bt.listar_deudas()
                elif name == "registrar_recordatorio":
                    result = await bt.registrar_recordatorio(**args)
                elif name == "listar_recordatorios":
                    result = await bt.listar_recordatorios()
                elif name == "calcular_fecha_relativa":
                    result = await bt.calcular_fecha_relativa(**args)
                        
                logger.info(f"[PROFILING] Ejecucion de herramienta {name} tomo: {time.time() - t_tool_start:.4f}s")
                
                # Crear la parte de respuesta de función
                func_response_part = types.Part(
                    function_response=types.FunctionResponse(
                        name=name,
                        response={"result": result or "Operación completada sin valor de retorno."},
                        id=call_id
                    )
                )
                tool_parts.append(func_response_part)
                
            # Agregar el conjunto de respuestas de herramientas al historial
            contents.append(types.Content(role="tool", parts=tool_parts))
            turn += 1
            
        # --- AGENTE CRÍTICO (Evaluación de Calidad y Completitud) ---
        if final_text and not final_text.startswith("⚠️"):
            logger.info("Iniciando evaluación de la respuesta propuesta con el Agente Crítico...")
            prompt_critico = f"""Eres un Agente Crítico y Auditor Financiero de alta precisión.
            Tu función es revisar la respuesta propuesta por el Agente Generador y determinar si cumple perfectamente con la petición original del usuario.
            
            PETICIÓN ORIGINAL DEL USUARIO: "{texto_usuario}"
            
            RESPUESTA PROPUESTA:
            "{final_text}"
            
            Reglas de Auditoría:
            1. ¿La respuesta responde de forma completa y correcta a la petición original?
            2. Si el usuario pidió registrar un gasto/ingreso Y saber saldo/balance, asegúrate de que se hayan realizado ambas cosas.
            3. Verifica que no haya inconsistencias matemáticas ni contradicciones lógicas.
            
            Responde ESTRICTAMENTE en formato JSON con la siguiente estructura (sin bloques markdown ```json):
            {{
               "status": "APROBADO" o "CORREGIR",
               "feedback": "Detalle de lo que falta o está mal. Deja vacío si está APROBADO.",
               "accion_sugerida": "Descripción de la acción que falta ejecutar."
            }}
            """
            
            try:
                t_critic_start = time.time()
                critic_res = await asyncio.to_thread(
                    gemini_client.models.generate_content,
                    model='gemini-3.1-flash-lite',
                    contents=[prompt_critico],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.1
                    )
                )
                logger.info(f"[PROFILING] Auditoría de Agente Crítico tomó: {time.time() - t_critic_start:.4f}s")
                
                # Limpiar posibles delimitadores markdown del JSON
                raw_json = critic_res.text.strip()
                if raw_json.startswith("```"):
                    raw_json = raw_json.split("\n", 1)[1].rsplit("\n", 1)[0].strip()
                
                auditoria = json.loads(raw_json)
                logger.info(f"Resultado de Auditoría del Crítico: {auditoria}")
                
                if auditoria.get("status") == "CORREGIR":
                    feedback = auditoria.get("feedback")
                    logger.warning(f"Respuesta RECHAZADA por el Crítico. Feedback: {feedback}")
                    
                    # Inyectar la corrección al historial del Generador
                    contents.append(types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=f"[AUDITORÍA INTERNA - ACCIÓN REQUERIDA]: Tu respuesta anterior fue rechazada. Motivo: {feedback}. Por favor, llama a las herramientas necesarias para corregirlo y formula una respuesta final correcta para {nombre_usuario}.")]
                    ))
                    
                    # Ejecutar una ronda de corrección con las herramientas disponibles
                    response_correct = await asyncio.to_thread(
                        gemini_client.models.generate_content,
                        model='gemini-3.1-flash-lite',
                        contents=contents,
                        config=types.GenerateContentConfig(
                            system_instruction=prompt_sistema,
                            temperature=0.2,
                            tools=tools
                        )
                    )
                    
                    contents.append(response_correct.candidates[0].content)
                    
                    if response_correct.function_calls:
                        tool_parts_correct = []
                        for call in response_correct.function_calls:
                            name = call.name
                            args = call.args
                            call_id = getattr(call, "id", None)
                            
                            logger.info(f"[CORRECCIÓN] Ejecutando herramienta correctiva '{name}' con args: {args}")
                            result = None
                            if name == "registrar_transaccion":
                                result = await bt.registrar_transaccion(**args)
                            elif name == "consultar_balance_actual":
                                result = await bt.consultar_balance_actual(**args)
                            elif name == "listar_movimientos_recientes":
                                result = await bt.listar_movimientos_recientes(**args)
                            elif name == "buscar_transaccion_extrema":
                                result = await bt.buscar_transaccion_extrema(**args)
                            elif name == "buscar_transacciones_por_categoria":
                                result = await bt.buscar_transacciones_por_categoria(**args)
                            elif name == "obtener_resumen_por_categorias":
                                result = await bt.obtener_resumen_por_categorias()
                            elif name == "ejecutar_consulta_financiera":
                                result = await bt.ejecutar_consulta_financiera(**args)
                            elif name == "consultar_tipo_cambio":
                                tasa = await consultar_tipo_cambio(args.get("moneda_origen"), args.get("moneda_destino", "PEN"), fecha=args.get("fecha"))
                                result = f"TASA|{args.get('moneda_origen').upper()}|{args.get('moneda_destino', 'PEN').upper()}|{tasa:.4f}|{args.get('fecha') or 'HOY'}"
                            elif name == "verificar_consistencia_datos":
                                result = await bt.verificar_consistencia_datos()
                            elif name == "reparar_balances_desalineados":
                                result = await bt.reparar_balances_desalineados()
                            elif name == "registrar_deuda":
                                result = await bt.registrar_deuda(**args)
                            elif name == "listar_deudas":
                                result = await bt.listar_deudas()
                            elif name == "registrar_recordatorio":
                                result = await bt.registrar_recordatorio(**args)
                            elif name == "listar_recordatorios":
                                result = await bt.listar_recordatorios()
                            elif name == "calcular_fecha_relativa":
                                result = await bt.calcular_fecha_relativa(**args)
                            
                            func_response_part = types.Part(
                                function_response=types.FunctionResponse(
                                    name=name,
                                    response={"result": result or "Operación completada."},
                                    id=call_id
                                )
                            )
                            tool_parts_correct.append(func_response_part)
                        
                        contents.append(types.Content(role="tool", parts=tool_parts_correct))
                        
                        # Generar el texto final corregido
                        response_final = await asyncio.to_thread(
                            gemini_client.models.generate_content,
                            model='gemini-3.1-flash-lite',
                            contents=contents,
                            config=types.GenerateContentConfig(
                                system_instruction=prompt_sistema,
                                temperature=0.1
                            )
                        )
                        final_text = response_final.text or ""
                    else:
                        final_text = response_correct.text or ""
                else:
                    logger.info("Respuesta APROBADA por el Agente Crítico.")
            except Exception as audit_err:
                logger.error(f"Error durante la auditoría del Agente Crítico: {audit_err}")

        # Limpiar el bloque de pensamiento [PENSAMIENTO: ...] del mensaje final enviado a Telegram
        # para que el usuario no vea los "pensamientos" del agente, sino una respuesta limpia y conversacional.
        clean_final_text = final_text
        if "[PENSAMIENTO:" in clean_final_text:
            try:
                # Si el pensamiento está al inicio, lo extraemos
                parts = clean_final_text.split("]", 1)
                if len(parts) > 1 and "[PENSAMIENTO:" in parts[0]:
                    clean_final_text = parts[1].strip()
            except Exception:
                pass

        if clean_final_text:
            await guardar_mensaje_historial(uid, "model", clean_final_text)
            return clean_final_text
            
        respuesta_default = "No logré procesar el mensaje. Por favor intenta reformular tu pregunta."
        await guardar_mensaje_historial(uid, "model", respuesta_default)
        return respuesta_default
    except Exception as e:
        logger.error(f"Error en el flujo del agente de Gemini (SDK Oficial): {e}", exc_info=True)
        respuesta_error = "Lo siento, tuve un problema interno de comunicación con mi cerebro de Gemini. ¿Podrías volver a intentarlo?"
        await guardar_mensaje_historial(uid, "model", respuesta_error)
        return respuesta_error


