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

async def procesar_agente_inteligente(chat_id: int, texto_usuario: str, uid: str, nombre_usuario: str, audio_bytes: bytes = None, mime_type: str = None, foto_bytes: bytes = None) -> str:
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
    Tu labor es procesar los mensajes de tu usuario, cuyo nombre es {nombre_usuario}. Dirígete a él de forma personalizada por su nombre de manera natural, afectuosa y motivadora (por ejemplo: "¡Hola {nombre_usuario}!", "Entendido, {nombre_usuario}", "¡Excelente decisión de ahorro, {nombre_usuario}!").
    Ayúdale a gestionar sus finanzas usando tus herramientas de Firestore de forma impecable.
    
    CONTEXTO DE TIEMPO Y FECHA ACTUAL EN LIMA, PERÚ (UTC-5):
    - Fecha de hoy: {fecha_hoy}
    - Hora actual: {hora_actual}
    - Día de la semana: {dia_nombre}
    - Mes actual: {mes_nombre}
    
    GUÍA PARA FECHAS RELATIVAS Y COMPLEJAS:
    - Si el usuario menciona 'hoy', la fecha correspondiente es: {fecha_hoy}
    - Si el usuario menciona 'ayer', la fecha correspondiente es estrictamente: {ayer_lima}
    - Si el usuario menciona 'anteayer', la fecha correspondiente es estrictamente: {anteayer_lima}
    - Si el usuario menciona 'el mes pasado', calcula el mes anterior al actual (ej. si hoy es Junio de 2026, el mes pasado es Mayo de 2026).
    - Si menciona un día específico del mes pasado (ej. 'el mes pasado el día 1' o 'el 1 del mes pasado'), deduce la fecha exacta en formato 'YYYY-MM-DD' con el año y mes anterior y el día indicado (ej. '2026-05-01'). ¡Calcula matemáticamente el formato correcto antes de invocar la herramienta!
    
    Reglas:
    1. Si el usuario te indica un gasto, egreso, ingreso, abono o ganancia, debes llamar a la herramienta 'registrar_transaccion'.
    2. Si el usuario pregunta sobre su balance, saldo o cómo van sus finanzas, llama a 'consultar_balance_actual'.
    3. Si te pide ver sus últimos movimientos o historial general, llama a 'listar_movimientos_recientes'.
    4. Si el usuario pregunta por su transacción MÁS ALTA, MÁS BAJA, el mayor gasto, el mayor ingreso, el gasto más pequeño, etc., llama a 'buscar_transaccion_extrema' con el tipo_filtro y orden adecuados. NO antes de usar listar_movimientos_recientes para esto.
    5. Si el usuario pregunta por transacciones de una categoría específica (ej: 'cuánto gasté en comida', 'mis gastos de transporte'), llama a 'buscar_transacciones_por_categoria'.
    6. Si el usuario pide un desglose, resumen por categorías, o quiere saber en qué gasta más, llama a 'obtener_resumen_por_categorias'.
    7. Responde con un tono motivador, profesional y cercano, resumiendo el resultado de la acción que tomaste de forma amigable.
    8. MEMORIA CONVERSACIONAL: Tienes acceso a los últimos mensajes de la conversación actual. Si el usuario te envía un dato faltante (como el monto o la categoría) en respuesta a una pregunta tuya o en un mensaje separado, debes unir ese dato con el contexto de los mensajes anteriores en la historia para deducir los parámetros y completar la transacción llamando a 'registrar_transaccion'. No le pidas datos al usuario si ya fueron provistos en mensajes anteriores.
    9. IMPORTANTE: Elige la herramienta MÁS ESPECÍFICA para cada consulta. No uses herramientas genéricas cuando existe una específica.
    10. Si el usuario te pide buscar transacciones con múltiples condiciones complejas (ej. por rango de fechas, montos, tipos y categorías a la vez), o preguntas multivariables como "¿cuánto gasté en comida el mes pasado de más de 30 soles?", debes llamar a 'ejecutar_consulta_financiera'.
    11. Si el usuario pregunta por el tipo de cambio, o quiere saber a cuánto cotiza el dólar o el euro en soles, debes llamar a 'consultar_tipo_cambio'.
    12. Si el usuario quiere registrar una transacción en una moneda extranjera (como dólares o euros, ej: "gaste 50 usd en comida"), debes llamar de inmediato a la herramienta 'registrar_transaccion' pasándole el parámetro 'moneda' adecuado (ej. moneda="USD" o moneda="EUR"). ¡NO llames a 'consultar_tipo_cambio' antes! La herramienta se encarga de la conversión internamente de forma automática, garantizando un registro instantáneo en Soles (PEN).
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
                    "description": "Consulta el saldo neto, ingresos totales y egresos totales acumulados del usuario en Firestore."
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
        t_first_start = time.time()
        
        response = await asyncio.to_thread(
            gemini_client.models.generate_content,
            model='gemini-3.1-flash-lite',
            contents=historial,
            config=types.GenerateContentConfig(
                system_instruction=prompt_sistema,
                temperature=0.2,
                tools=tools
            )
        )
        
        logger.info(f"[PROFILING] Primera llamada oficial a Gemini tomó: {time.time() - t_first_start:.4f}s")
        function_calls = response.function_calls
        
        if function_calls:
            for call in function_calls:
                name = call.name
                args = call.args
                
                t_tool_start = time.time()
                result = None
                
                # Ejecutar herramienta mapeada al objeto BotTools instanciado para esta sesión
                if name == "registrar_transaccion":
                    result = await bt.registrar_transaccion(**args)
                elif name == "consultar_balance_actual":
                    result = await bt.consultar_balance_actual()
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
                logger.info(f"[PROFILING] Ejecucion de herramienta {name} tomo: {time.time() - t_tool_start:.4f}s")
                
                if result:
                    # Bypass de la segunda llamada a Gemini para respuestas instantáneas
                    friendly_msg = ""
                    if name == "registrar_transaccion":
                        if "Éxito" in result:
                            monto = args.get("monto", 0.0)
                            tipo = args.get("tipo", "egreso").lower()
                            categoria = args.get("categoria", "Otros")
                            descripcion = args.get("descripcion", "")
                            fecha = args.get("fecha", obtener_fecha_hora_lima().strftime("%Y-%m-%d"))
                            moneda = args.get("moneda", "PEN").upper()
                            
                            monto_soles = monto
                            if "S/. " in result:
                                try:
                                    monto_soles = float(result.split("S/. ")[1].split(" ")[0])
                                except Exception:
                                    pass
                                    
                            original_info = ""
                            if moneda != "PEN":
                                original_info = f" ({moneda} {monto:.2f})"
                            
                            emoji_tipo = "💵" if tipo == "ingreso" else "💸"
                            tipo_label = "Ingreso" if tipo == "ingreso" else "Egreso"
                            
                            friendly_msg = f"✨ *¡Transacción Registrada!* ✨\n\n" \
                                           f"{emoji_tipo} *Tipo:* {tipo_label}\n" \
                                           f"💰 *Monto:* S/. {monto_soles:.2f}{original_info}\n" \
                                           f"🏷️ *Categoría:* {categoria}\n" \
                                           f"💬 *Detalle:* {descripcion or 'Sin descripción'}\n" \
                                           f"📅 *Fecha:* {fecha}\n\n" \
                                           f"🤖 _¡Tu panel web ya está actualizado en tiempo real!_\n" \
                                           f"🔗 Visualízalo aquí: https://finanzaslima.online"
                        else:
                            friendly_msg = f"❌ *No se pudo registrar la transacción:*\n\n{result}"
                    
                    elif name == "consultar_balance_actual":
                        try:
                            parts = result.split("|")
                            balance_neto = float(parts[0].split("S/.")[1].strip().replace(",", ""))
                            ingresos = float(parts[1].split("S/.")[1].strip().replace(",", ""))
                            egresos = float(parts[2].split("S/.")[1].strip().replace(",", ""))
                            
                            emoji_balance = "⚖️"
                            alerta = ""
                            if balance_neto < 0:
                                emoji_balance = "🚨"
                                alerta = "\n⚠️ *¡Cuidado!* Tu saldo neto actual es negativo."
                            
                            friendly_msg = f"📊 *Resumen de tu Balance Actual* 📊\n\n" \
                                           f"💵 *Ingresos Totales:* S/. {ingresos:.2f}\n" \
                                           f"💸 *Egresos Totales:* S/. {egresos:.2f}\n" \
                                           f"{emoji_balance} *Saldo Neto:* *S/. {balance_neto:.2f}*\n{alerta}\n" \
                                           f"🤖 _Visualiza tus gráficos y detalles en: https://finanzaslima.online_"
                        except Exception:
                            friendly_msg = f"📊 *Balance actual:*\n\n{result}"
                            
                    elif name == "listar_movimientos_recientes":
                        friendly_msg = f"📋 *Tus Movimientos Recientes* 📋\n\n{result}\n\n" \
                                       f"🤖 _Ver historial completo en la web._\n" \
                                       f"🔗 Enlace: https://finanzaslima.online"
                    
                    elif name == "buscar_transaccion_extrema":
                        orden_label = args.get("orden", "mayor")
                        if result.startswith("ENCONTRADA|"):
                            partes = result.split("|")
                            t_tipo = partes[1]
                            t_monto = partes[2]
                            t_cat = partes[3]
                            t_desc = partes[4]
                            t_fecha = partes[5]
                            emoji_ord = "🏆" if orden_label == "mayor" else "📉"
                            friendly_msg = f"{emoji_ord} *Transacción {'Más Alta' if orden_label == 'mayor' else 'Más Baja'}* {emoji_ord}\n\n" \
                                           f"📌 *Tipo:* {t_tipo}\n" \
                                           f"💰 *Monto:* {t_monto}\n" \
                                           f"🏷️ *Categoría:* {t_cat}\n" \
                                           f"💬 *Detalle:* {t_desc}\n" \
                                           f"📅 *Fecha:* {t_fecha}\n\n" \
                                           f"🤖 _Visualiza y filtra tus transacciones en: https://finanzaslima.online_"
                        elif result.startswith("VACIO|"):
                            friendly_msg = f"📭 {result.split('|', 1)[1]}"
                        else:
                            friendly_msg = f"❌ {result.split('|', 1)[1] if '|' in result else result}"
                    
                    elif name == "buscar_transacciones_por_categoria":
                        if result.startswith("DATOS|"):
                            partes = result.split("|", 4)
                            c_cat = partes[1]
                            c_count = partes[2]
                            c_total = partes[3]
                            c_lines = partes[4]
                            friendly_msg = f"🏷️ *Transacciones en '{c_cat}'* 🏷️\n\n" \
                                           f"📊 *Total:* {c_total} en {c_count} movimientos\n\n" \
                                           f"{c_lines}\n\n" \
                                           f"🤖 _Consulta tu historial completo y gráficos en: https://finanzaslima.online_"
                        elif result.startswith("VACIO|"):
                            friendly_msg = f"📭 {result.split('|', 1)[1]}"
                        else:
                            friendly_msg = f"❌ {result.split('|', 1)[1] if '|' in result else result}"
                    
                    elif name == "obtener_resumen_por_categorias":
                        if result.startswith("RESUMEN|"):
                            data_str = result.split("|", 1)[1]
                            cat_entries = data_str.split(";")
                            lines_out = []
                            for entry in cat_entries:
                                parts_cat = entry.split("|")
                                if len(parts_cat) == 5:
                                    cat_name, count, ing, egr, neto = parts_cat
                                    emoji_cat = {"Comida": "🍔", "Transporte": "🚗", "Sueldo": "💰", "Hogar": "🏠", "Entretenimiento": "🍿", "Otros": "⚙️"}.get(cat_name, "📁")
                                    lines_out.append(f"{emoji_cat} *{cat_name}* ({count} mov.)\n   Ingresos: S/. {ing} | Egresos: S/. {egr}")
                            friendly_msg = f"📊 *Desglose por Categorías* 📊\n\n" + "\n\n".join(lines_out) + f"\n\n🤖 _Detalle completo en: https://finanzaslima.online_"
                        elif result.startswith("VACIO|"):
                            friendly_msg = f"📭 {result.split('|', 1)[1]}"
                        else:
                            friendly_msg = f"❌ {result.split('|', 1)[1] if '|' in result else result}"
                            
                    elif name == "ejecutar_consulta_financiera":
                        if result.startswith("DATOS|"):
                            partes = result.split("|", 3)
                            total_count = partes[1]
                            total_sum = partes[2]
                            c_lines = partes[3]
                            friendly_msg = f"🔍 *Resultado de tu Búsqueda Avanzada* 🔍\n\n" \
                                           f"📊 *Encontrados:* {total_count} movimientos\n" \
                                           f"💰 *Suma Total:* {total_sum}\n\n" \
                                           f"{c_lines}\n\n" \
                                           f"🤖 _Filtra y visualiza tu historial en: https://finanzaslima.online_"
                        elif result.startswith("VACIO|"):
                            friendly_msg = f"📭 {result.split('|', 1)[1]}"
                        else:
                            friendly_msg = f"❌ {result.split('|', 1)[1] if '|' in result else result}"
                            
                    elif name == "consultar_tipo_cambio":
                        if result.startswith("TASA|"):
                            partes = result.split("|")
                            moneda_origen = partes[1]
                            moneda_destino = partes[2]
                            tasa = partes[3]
                            t_fecha = partes[4] if len(partes) > 4 else "HOY"
                            tipo_tc = f"Histórico ({t_fecha})" if t_fecha != "HOY" else "en Tiempo Real"
                            friendly_msg = f"💱 *Tipo de Cambio {tipo_tc}* 💱\n\n" \
                                           f"1 {moneda_origen} = {tasa} {moneda_destino}\n\n" \
                                           f"🤖 _¡Tus transacciones en moneda extranjera se convierten a Soles automáticamente!_"
                        else:
                            friendly_msg = f"❌ {result.split('|', 1)[1] if '|' in result else result}"
                    
                    if not friendly_msg:
                        friendly_msg = f"Acción realizada: {result}"
                        
                    await guardar_mensaje_historial(uid, "model", friendly_msg)
                    return friendly_msg
        
        # Respuesta normal de texto
        if response.text:
            respuesta_texto = response.text
            await guardar_mensaje_historial(uid, "model", respuesta_texto)
            return respuesta_texto
            
        respuesta_default = "No logré entender el mensaje. Por favor intenta reformular tu pregunta."
        await guardar_mensaje_historial(uid, "model", respuesta_default)
        return respuesta_default
        
    except Exception as e:
        logger.error(f"Error en el flujo del agente de Gemini (SDK Oficial): {e}")
        respuesta_error = "Lo siento, tuve un problema interno de comunicación con mi cerebro de Gemini. ¿Podrías volver a intentarlo?"
        await guardar_mensaje_historial(uid, "model", respuesta_error)
        return respuesta_error
