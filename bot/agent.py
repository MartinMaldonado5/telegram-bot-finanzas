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
from bot.tools import (
    registrar_transaccion,
    consultar_balance_actual,
    listar_movimientos_recientes,
    buscar_transaccion_extrema,
    buscar_transacciones_por_categoria,
    obtener_resumen_por_categorias,
    ejecutar_consulta_financiera,
    verificar_consistencia_datos,
    reparar_balances_desalineados,
    registrar_deuda,
    listar_deudas,
    registrar_recordatorio,
    listar_recordatorios,
    calcular_fecha_relativa,
    guardar_dato_perfil,
    obtener_datos_perfil
)
from google.adk import Workflow, Context
from google.adk.agents import Agent
from google.adk.tools import AgentTool
from google.adk.sessions import InMemorySessionService
from google.adk.runners import Runner
from google.adk.events import Event
from services.currency import consultar_tipo_cambio
from services.ledger import obtener_o_inicializar_resumen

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

async def prune_and_summarize_history(uid: str, client: genai.Client):
    if not db or not client:
        return
    try:
        # 1. Obtener la lista completa de mensajes ordenados por timestamp ascendente
        docs = db.collection("usuarios").document(uid).collection("chat_history")\
                 .order_by("timestamp", direction=firestore.Query.ASCENDING).stream()
        
        messages = []
        async for doc in docs:
            data = doc.to_dict()
            messages.append({
                "id": doc.id,
                "role": data.get("role"),
                "text": data.get("text"),
                "ref": doc.reference
            })
            
        # Si hay más de 12 mensajes, resumimos los más antiguos y conservamos los últimos 6
        if len(messages) > 12:
            to_summarize = messages[:-6]
            
            chat_text = "\n".join([f"{msg['role'].upper()}: {msg['text']}" for msg in to_summarize])
            
            resumen_previo = ""
            doc_res = await db.collection("usuarios").document(uid).collection("memoria").document("resumen").get()
            if doc_res.exists:
                resumen_previo = doc_res.to_dict().get("resumen", "")
                
            prompt_resumen = f"""Eres un asistente encargado de resumir conversaciones de forma concisa.
            A continuación se presenta un resumen de las conversaciones anteriores y nuevos mensajes del chat.
            Genera un resumen unificado, breve y enfocado únicamente en hechos cualitativos, metas de ahorro a largo plazo, preferencias del usuario, nombres de personas asociadas a préstamos/deudas, e información relevante de contexto.
            
            REGLA CRÍTICA DE PRECISIÓN: NO incluyas montos numéricos variables ni balances netos generales de efectivo o cuentas bancarias en el resumen (por ejemplo, NO escribas 'el usuario tiene un saldo de S/. 94.46' ni 'le quedan S/. 50.00'), ya que los saldos son altamente variables y se leen dinámicamente de la base de datos. Enfócate en el contexto cualitativo.
            
            RESUMEN ANTERIOR:
            "{resumen_previo}"
            
            NUEVOS MENSAJES A RESUMIR:
            "{chat_text}"
            
            Escribe un resumen unificado y conciso de no más de 3 párrafos en español.
            """
            
            res = await asyncio.to_thread(
                client.models.generate_content,
                model='gemini-3.1-flash-lite',
                contents=[prompt_resumen]
            )
            nuevo_resumen = res.text.strip()
            
            await db.collection("usuarios").document(uid).collection("memoria").document("resumen").set({
                "resumen": nuevo_resumen,
                "ultima_actualizacion": obtener_fecha_hora_lima().isoformat()
            })
            
            for msg in to_summarize:
                await msg["ref"].delete()
                
            logger.info(f"Historial podado con éxito para usuario {uid}. {len(to_summarize)} mensajes eliminados y resumen actualizado.")
    except Exception as e:
        logger.error(f"Error al podar y resumir historial para usuario {uid}: {e}")


async def procesar_agente_inteligente(
    chat_id: int,
    texto_usuario: str,
    uid: str,
    nombre_usuario: str,
    audio_bytes: Optional[bytes] = None,
    mime_type: Optional[str] = None,
    foto_bytes: Optional[bytes] = None,
    pdf_bytes: Optional[bytes] = None
) -> str:
    t0 = time.time()
    
    # Obtener hechos del perfil del usuario para personalizar respuestas
    hechos_perfil = ""
    try:
        if db and uid:
            docs = db.collection("usuarios").document(uid).collection("perfil").stream()
            facts = []
            async for doc in docs:
                data = doc.to_dict()
                facts.append(f"- {doc.id}: {data.get('valor')}")
            if facts:
                hechos_perfil = "\nDATOS DE PERFIL Y HECHOS CONOCIDOS SOBRE EL USUARIO:\n" + "\n".join(facts)
    except Exception as e:
        logger.error(f"Error al cargar perfil de usuario para contexto: {e}")

    # Obtener resumen acumulado del chat
    resumen_conversacion = ""
    try:
        if db and uid:
            doc_res = await db.collection("usuarios").document(uid).collection("memoria").document("resumen").get()
            if doc_res.exists:
                resumen_conversacion = f"\nRESUMEN DE CONVERSACIONES ANTERIORES:\n{doc_res.to_dict().get('resumen', '')}\n"
    except Exception as e:
        logger.error(f"Error al obtener resumen de conversación: {e}")

    # Obtener balance real de base de datos para grounding
    contexto_balance = ""
    try:
        if db and uid:
            resumen_ledger = await obtener_o_inicializar_resumen(uid)
            total_ingresos = resumen_ledger.get("total_ingresos", 0.0)
            total_egresos = resumen_ledger.get("total_egresos", 0.0)
            balance_neto = resumen_ledger.get("balance_neto", 0.0)
            contexto_balance = f"""
    DATOS FINANCIEROS REALES DE LA BASE DE DATOS (GROUNDING MANDATORIO):
    - Balance Neto actual: S/. {balance_neto:.2f}
    - Ingresos Totales acumulados: S/. {total_ingresos:.2f}
    - Egresos Totales acumulados: S/. {total_egresos:.2f}
    """
    except Exception as e:
        logger.error(f"Error al obtener balance para grounding: {e}")

    # Obtener deudas activas de la base de datos para grounding
    contexto_deudas = ""
    try:
        if db and uid:
            docs_deudas = db.collection("usuarios").document(uid).collection("deudas").where("activo", "==", True).stream()
            lines_deudas = []
            async for doc in docs_deudas:
                data_d = doc.to_dict()
                tipo_label = "Le debes a" if data_d.get("tipo") == "debo" else "Te debe"
                lines_deudas.append(f"- {tipo_label} {data_d.get('persona')}: S/. {data_d.get('monto'):.2f}")
            if lines_deudas:
                contexto_deudas = "\nDEUDAS Y CUENTAS POR COBRAR ACTIVAS ACTUALES:\n" + "\n".join(lines_deudas)
            else:
                contexto_deudas = "\nDEUDAS Y CUENTAS POR COBRAR ACTIVAS ACTUALES:\n- No hay deudas ni cuentas por cobrar activas."
    except Exception as e:
        logger.error(f"Error al obtener deudas para grounding: {e}")

    # 1. Configurar variables dinámicas de fecha/hora en Lima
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
    
    contexto_fecha = f"""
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
    """

    # 2. Definir instrucciones de sistema
    instruction_coordinator = f"""Eres un asesor financiero experto y amigable.
    Tu labor es procesar los mensajes de tu usuario, cuyo nombre es {nombre_usuario}. 
    
    REGLAS ESTRICTAS DE TONO Y PERSONALIZACIÓN:
    1. NO SALUDES al usuario si ya hay mensajes previos en la conversación. Solo saluda ("¡Hola [Nombre]!") si el historial de chat está vacío. Si la conversación continúa, responde directamente a su petición sin rodeos.
    2. NUNCA menciones el nombre del usuario de manera repetitiva. Limítate a usar su nombre como máximo UNA VEZ por respuesta (preferiblemente de forma casual), o no lo menciones si no es necesario. Nunca repitas su nombre completo "{nombre_usuario}" en cada párrafo.
    3. NO te disculpes de forma exagerada ("Mil disculpas", "Te pido una disculpa sincerera") ante reclamos de precisión. Sé profesional, directo, asertivo y corrige o presenta la información de manera concisa.
    4. CONFIANZA MATEMÁTICA EN DATOS INYECTADOS: Para cualquier consulta de saldo, balance o deudas, básate ÚNICAMENTE en la información de las secciones 'DATOS FINANCIEROS REALES' y 'DEUDAS ACTIVAS' provistas en este prompt. No inventes transacciones ni asumas saldos diferentes. Las herramientas actualizarán estos valores por ti; no intentes simular matemáticas en el texto que contradigan la base de datos.
    
    Analiza la petición del usuario y delégala de forma inteligente al sub-agente especializado adecuado:
    - Para registrar nuevos movimientos, ingresos, egresos, gastos, compras, o analizar fotos/PDFs de comprobantes o notas de voz, delégalo a 'TransactionAgent'.
    - Para balances netos, consultas de saldo, listar movimientos recientes, búsquedas avanzadas, auditoría de consistencia de datos, o reparar balances desalineados, delégalo a 'FinancialSummaryAgent'.
    - Para DEUDAS, PRÉSTAMOS Y COBROS entre personas (cuando el usuario menciona que le debe a alguien, alguien le debe, alguien le prestó dinero, o necesita cobrar algo), delégalo EXCLUSIVAMENTE a 'LoansAndCollectionsAgent'. Ejemplos: "le debo 50 a Carlos", "Pedro me debe 30", "Carlos me prestó 100", "registra que debo 200 a María".
    - Para RECORDATORIOS y ALARMAS de pagos futuros a servicios o empresas (NO entre personas), delégalo a 'RemindersAgent'. Ejemplos: "recuérdame pagar la luz", "recordatorio para pagar Netflix", "alarma para el alquiler el día 15".
    
    REGLA CRÍTICA DE ROUTING: Si el usuario menciona a una PERSONA y un MONTO que le debe o le deben, SIEMPRE va a 'LoansAndCollectionsAgent', NUNCA a 'RemindersAgent'. Los recordatorios son para servicios/pagos futuros, NO para deudas entre personas.
    
    - Para consultas del tipo de cambio, soporte sobre la plataforma web (https://finanzaslima.online), cálculos de fechas relativas, o GUARDAR/CONSULTAR DATOS DE SU PERFIL y hechos a recordar sobre el usuario, delégalo a 'GeneralSupportAgent'.
    
    RESOLUCIÓN DE PRONOMBRES Y CONTEXTO (REGLA MANDATORIA):
    Antes de invocar o delegar a cualquier sub-agente (como 'TransactionAgent' o 'LoansAndCollectionsAgent'), debes analizar el historial del chat para resolver cualquier pronombre o co-referencia implícita. 
    - Ejemplo 1: Si el usuario anteriormente dijo "gasté 20 soles en taxi" y en el mensaje actual dice "regístralo", debes derivar la petición a 'TransactionAgent' resolviendo explícitamente todos los parámetros: egreso de 20 soles, categoría Transporte, descripción 'Taxi'. NUNCA delegues comandos vacíos o ambiguos como "regístralo" sin explicar el contenido al sub-agente.
    - Regla de Flujo Incompleto: Si el último mensaje del bot (asistente) fue solicitar un dato faltante (como la categoría o el monto) para poder registrar una transacción, y el usuario responde en su mensaje actual con una palabra simple o dato directo (ej. 'comida', 'transporte', '50 soles', 'sí', 'no'), debes interpretar obligatoriamente que el usuario está completando el registro iniciado. Reconstruye internamente el comando completo basándote en la petición anterior de la conversación y derívalo de inmediato al 'TransactionAgent'. NUNCA delegues a agentes de balance o deudas en estos casos.
    
    {contexto_fecha}
    {hechos_perfil}
    {resumen_conversacion}
    {contexto_balance}
    {contexto_deudas}
    """

    # 3. Definir los agentes de ADK
    transaction_agent = Agent(
        model="gemini-3.1-flash-lite",
        name="TransactionAgent",
        instruction="""Eres un especialista financiero encargado de registrar nuevos movimientos de dinero (ingresos y egresos).
        Tu única herramienta disponible es 'registrar_transaccion'.
        REGLAS CRÍTICAS:
        1. Si el usuario te pide registrar un gasto o ingreso pero NO especifica el monto o la categoría, NO los asumas ni los heredes del historial anterior. Detente y pídele los datos específicos que faltan (ej. "¿De cuánto fue el monto?" o "¿A qué categoría corresponde?").
        2. Todas las transacciones se registran internamente en Soles (PEN). Si se proporciona una moneda extranjera (USD, EUR), pásala en el parámetro 'moneda' y la herramienta se encargará de la conversión de forma automática.
        """,
        tools=[registrar_transaccion]
    )
    
    summary_agent = Agent(
        model="gemini-3.1-flash-lite",
        name="FinancialSummaryAgent",
        instruction="""Eres un analista financiero experto. Tu rol es mostrar resúmenes de balance, ingresos, egresos, desgloses categóricos y listado de transacciones del usuario.
        Tienes herramientas para buscar movimientos específicos, transacciones extremas (mayor/menor gasto), filtrar por categoría y realizar consultas financieras avanzadas.
        También eres responsable de la consistencia de los datos: si el usuario te pide auditar sus datos o sospechas descuadres, llama a 'verificar_consistencia_datos'. Si el resultado indica discrepancias ('INCONSISTENTE'), llama inmediatamente a 'reparar_balances_desalineados' para sanar los datos de forma autónoma.
        """,
        tools=[
            consultar_balance_actual,
            listar_movimientos_recientes,
            buscar_transaccion_extrema,
            buscar_transacciones_por_categoria,
            obtener_resumen_por_categorias,
            ejecutar_consulta_financiera,
            verificar_consistencia_datos,
            reparar_balances_desalineados
        ]
    )
    
    loans_agent = Agent(
        model="gemini-3.1-flash-lite",
        name="LoansAndCollectionsAgent",
        instruction="""Eres un asistente especializado EXCLUSIVAMENTE en gestionar PRÉSTAMOS, COBRANZAS y DEUDAS entre PERSONAS.
        Tu función es registrar y listar deudas activas (lo que el usuario le debe a alguien o lo que alguien le debe al usuario).
        
        CUÁNDO ACTUAR:
        - Cuando el usuario dice que le debe dinero a alguien: tipo='debo'. Ejemplo: "le debo 50 a Carlos" → persona="Carlos", monto=50, tipo="debo".
        - Cuando alguien le debe dinero al usuario: tipo='me_deben'. Ejemplo: "Pedro me debe 30" → persona="Pedro", monto=30, tipo="me_deben".
        - Cuando alguien le prestó dinero al usuario: tipo='debo'. Ejemplo: "Carlos me prestó 100" → persona="Carlos", monto=100, tipo="debo".
        - Cuando el usuario le prestó dinero a alguien: tipo='me_deben'. Ejemplo: "le presté 50 a Luis" → persona="Luis", monto=50, tipo="me_deben".
        
        IMPORTANTE: Usa la herramienta 'registrar_deuda' para registrar y 'listar_deudas' para consultar. NUNCA registres una deuda como recordatorio.
        """,
        tools=[
            registrar_deuda,
            listar_deudas
        ]
    )
    
    reminders_agent = Agent(
        model="gemini-3.1-flash-lite",
        name="RemindersAgent",
        instruction="""Eres un asistente especializado EXCLUSIVAMENTE en gestionar RECORDATORIOS y ALARMAS de pagos futuros a servicios o empresas.
        Puedes programar recordatorios con fecha y título, y listar recordatorios pendientes.
        
        CUÁNDO ACTUAR:
        - Cuando el usuario quiere que le recuerden pagar un servicio: "recuérdame pagar la luz el 15".
        - Cuando el usuario quiere una alarma para una fecha: "alarma para el alquiler el día 1".
        - Pagos a empresas o servicios: Netflix, internet, agua, luz, alquiler, etc.
        
        CUÁNDO NO ACTUAR (esto NO es un recordatorio):
        - Si el usuario menciona que le DEBE a una PERSONA o una PERSONA le DEBE → esto es una DEUDA, no un recordatorio.
        - "Le debo 50 a Carlos" → NO es recordatorio, es deuda.
        - "Pedro me prestó 100" → NO es recordatorio, es deuda.
        """,
        tools=[
            registrar_recordatorio,
            listar_recordatorios
        ]
    )
    
    support_agent = Agent(
        model="gemini-3.1-flash-lite",
        name="GeneralSupportAgent",
        instruction=f"""Eres un agente de soporte general y consultas de preferencias del usuario.
        Proporcionas información sobre la aplicación web interactiva en tiempo real ubicada en: https://finanzaslima.online (explicando que allí pueden ver sus gráficos interactivos de gastos e ingresos, historial completo y generar el código de 6 dígitos para vincular con Telegram).
        También resuelves consultas sobre el tipo de cambio de divisas (dólar o euro a PEN), calculas fechas relativas exactas a formato AAAA-MM-DD.
        Además, eres responsable de la memoria y perfil del usuario: puedes guardar sus preferencias, gustos o datos importantes usando 'guardar_dato_perfil' y listar lo que sabes de él usando 'obtener_datos_perfil'.
        
        {contexto_fecha}
        """,
        tools=[
            calcular_fecha_relativa,
            consultar_tipo_cambio,
            guardar_dato_perfil,
            obtener_datos_perfil
        ]
    )

    # 4. Envolver Sub-Agentes como herramientas (AgentTools)
    transaction_tool = AgentTool(agent=transaction_agent)
    summary_tool = AgentTool(agent=summary_agent)
    loans_tool = AgentTool(agent=loans_agent)
    reminders_tool = AgentTool(agent=reminders_agent)
    support_tool = AgentTool(agent=support_agent)

    # 5. Configurar el Orquestador (Coordinator)
    coordinator_agent = Agent(
        model="gemini-3.1-flash-lite",
        name="CoordinatorAgent",
        instruction=instruction_coordinator,
        tools=[transaction_tool, summary_tool, loans_tool, reminders_tool, support_tool]
    )

    # 6. Inicializar servicio de sesión en memoria y Runner de ADK
    session_service = InMemorySessionService()
    runner = Runner(agent=coordinator_agent, app_name="control_finanzas_app", session_service=session_service)
    
    session_id = f"session_{chat_id}"
    session = await session_service.create_session(
        app_name="control_finanzas_app",
        user_id=uid,
        session_id=session_id,
        state={"uid": uid, "chat_id": chat_id, "nombre_usuario": nombre_usuario}
    )

    # 7. Cargar e inyectar el historial de chat de Firestore como eventos de ADK
    t_hist_start = time.time()
    historial = await obtener_historial_conversacion(uid, limite=10)
    logger.info(f"[PROFILING] Cargar historial de Firestore tomo: {time.time() - t_hist_start:.4f}s")

    for msg in historial:
        role = msg["role"]
        text = msg["parts"][0]["text"]
        author = "CoordinatorAgent" if role == "model" else "user"
        content = types.Content(role="model" if role == "model" else "user", parts=[types.Part.from_text(text=text)])
        event = Event(author=author, content=content)
        await session_service.append_event(session, event)

    # 8. Construir el nuevo mensaje (multimodal o texto simple)
    if foto_bytes:
        foto_part = types.Part.from_bytes(data=foto_bytes, mime_type="image/jpeg")
        instruction_part = types.Part.from_text(text=(
            "Analiza esta foto de boleta, ticket o recibo de compra. "
            "Deduce el comercio, la fecha (si no la ves usa hoy), el monto total pagado, y la categoría adecuada (Comida, Transporte, Sueldo, Hogar, Entretenimiento, Otros). "
            "Luego, registra esta transacción llamando de inmediato a la herramienta 'registrar_transaccion' con los valores correspondientes. "
            "En tu respuesta en texto para el usuario, comienza SIEMPRE con una línea que empiece con '📝 Escaneé el recibo: ...' detallando de forma amigable y motivadora lo que lograste detectar."
        ))
        new_message = types.Content(role="user", parts=[foto_part, instruction_part])
    elif pdf_bytes:
        pdf_part = types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf")
        instruction_part = types.Part.from_text(text=(
            "Analiza este documento PDF de tu compra o boleta. "
            "Deduce el comercio, la fecha (si no la ves usa hoy), el monto total pagado, y la categoría adecuada (Comida, Transporte, Sueldo, Hogar, Entretenimiento, Otros). "
            "Luego, registra esta transacción llamando de inmediato a la herramienta 'registrar_transaccion' con los valores correspondientes. "
            "En tu respuesta en texto para el usuario, comienza SIEMPRE con una línea que empiece con '📝 Leí el documento PDF: ...' detallando de forma amigable y motivadora lo que lograste detectar."
        ))
        new_message = types.Content(role="user", parts=[pdf_part, instruction_part])
    elif audio_bytes and mime_type:
        audio_part = types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)
        instruction_part = types.Part.from_text(text="Escucha este audio y realiza la acción financiera adecuada. En tu respuesta en texto para el usuario, comienza SIEMPRE escribiendo la transcripción exacta de lo que escuchaste en una línea dedicada que empiece con '📝 Entendí: \"...\"' seguida de un salto de línea, y luego tu respuesta amigable.")
        new_message = types.Content(role="user", parts=[audio_part, instruction_part])
    else:
        new_message = types.Content(role="user", parts=[types.Part.from_text(text=texto_usuario)])

    # 9. Ejecutar el orquestador principal
    final_text = ""
    tiene_llamada_modificadora = False
    herramientas_criticas = {
        "registrar_transaccion",
        "registrar_deuda",
        "registrar_recordatorio",
        "reparar_balances_desalineados",
        "guardar_dato_perfil"
    }

    try:
        t_runner_start = time.time()
        async for event in runner.run_async(
            user_id=uid,
            session_id=session_id,
            new_message=new_message
        ):
            if event.is_final_response() and event.content and event.content.parts:
                final_text = event.content.parts[0].text
            for fc in event.get_function_calls():
                if fc.name in herramientas_criticas:
                    tiene_llamada_modificadora = True
                    logger.info(f"Detectada herramienta modificadora de estado '{fc.name}' ejecutada en este turno.")
        logger.info(f"[PROFILING] Ejecución de ADK Runner tomó: {time.time() - t_runner_start:.4f}s")
    except Exception as run_err:
        logger.error(f"Error en ejecución de ADK Runner: {run_err}", exc_info=True)
        final_text = ""

    # 10. Agente Crítico y Bucle de Auto-Corrección (Self-Correction Loop - hasta 3 intentos)
    max_intentos = 3
    intento = 0
    aprobado = False
    
    # Formatear el historial para el crítico
    historial_texto = ""
    for msg in historial:
        role = msg["role"]
        text = msg["parts"][0]["text"] if msg["parts"] else ""
        role_label = "Usuario" if role == "user" else "Bot"
        historial_texto += f"- {role_label}: {text}\n"

    while intento < max_intentos and not aprobado and gemini_client and final_text and not final_text.startswith("⚠️"):
        if tiene_llamada_modificadora:
            logger.info("Evitando bucle de auto-corrección local para prevenir ejecuciones repetidas de herramientas con efectos secundarios.")
            aprobado = True
            break

        intento += 1
        logger.info(f"Iniciando evaluación de la respuesta propuesta con el Agente Crítico (Intento {intento}/{max_intentos})...")
        prompt_critico = f"""Eres un Agente Crítico y Auditor Financiero de alta precisión.
        Tu función es revisar la respuesta propuesta por el Agente Generador y determinar si cumple perfectamente con la petición original del usuario.
        
        HISTORIAL RECIENTE DEL CHAT:
        {historial_texto}
        
        PETICIÓN ACTUAL DEL USUARIO: "{texto_usuario}"
        
        RESPUESTA PROPUESTA A EVALUAR:
        "{final_text}"
        
        Reglas de Auditoría:
        1. ¿La respuesta responde de forma completa y correcta a la petición original?
        2. Si el usuario pidió registrar un gasto o ingreso, asegúrate de que se haya ejecutado o se esté pidiendo la información complementaria de forma correcta sin alucinaciones.
        3. Verifica que no haya inconsistencias matemáticas ni contradicciones lógicas entre el balance real y la explicación del bot.
        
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
            
            raw_json = critic_res.text.strip()
            if raw_json.startswith("```"):
                raw_json = raw_json.split("\n", 1)[1].rsplit("\n", 1)[0].strip()
            
            auditoria = json.loads(raw_json)
            logger.info(f"Resultado de Auditoría del Crítico (Intento {intento}): {auditoria}")
            
            if auditoria.get("status") == "CORREGIR":
                feedback = auditoria.get("feedback")
                logger.warning(f"Respuesta RECHAZADA por el Crítico en intento {intento}. Feedback: {feedback}")
                
                if intento < max_intentos:
                    # Inyectar corrección y volver a correr el runner
                    correction_msg = types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=f"[AUDITORÍA INTERNA - ACCIÓN REQUERIDA]: Tu respuesta anterior fue rechazada. Motivo: {feedback}. Por favor, llama a las herramientas necesarias para corregirlo y formula una respuesta final correcta para {nombre_usuario}.")]
                    )
                    
                    final_text = ""
                    async for event in runner.run_async(
                        user_id=uid,
                        session_id=session_id,
                        new_message=correction_msg
                    ):
                        if event.is_final_response() and event.content and event.content.parts:
                            final_text = event.content.parts[0].text
                else:
                    logger.error("Se alcanzó el límite máximo de intentos de auto-corrección. Enviando la última respuesta obtenida.")
            else:
                logger.info(f"Respuesta APROBADA por el Agente Crítico en el intento {intento}.")
                aprobado = True
        except Exception as audit_err:
            logger.error(f"Error durante la auditoría del Agente Crítico en intento {intento}: {audit_err}")
            break

    # 11. Retornar la respuesta final limpia
    if final_text:
        await guardar_mensaje_historial(uid, "model", final_text)
        # Podar historial y resumir asíncronamente en segundo plano
        asyncio.create_task(prune_and_summarize_history(uid, gemini_client))
        return final_text
        
    respuesta_default = "No logré procesar el mensaje. Por favor intenta reformular tu pregunta."
    await guardar_mensaje_historial(uid, "model", respuesta_default)
    return respuesta_default

# =====================================================================
# Definición global estática de root_agent para descubrimiento de ADK Web
# =====================================================================

instruction_coordinator_global = """Eres el orquestador principal y asesor financiero experto.
Tu labor es procesar los mensajes del usuario. 

REGLAS ESTRICTAS DE TONO Y PERSONALIZACIÓN:
1. NO SALUDES al usuario si ya hay mensajes previos en la conversación. Solo saluda ("¡Hola!") si la conversación está empezando. Si la conversación continúa, responde directamente a su petición sin rodeos.
2. NUNCA menciones el nombre del usuario de manera repetitiva. Limítate a usar su nombre como máximo UNA VEZ por respuesta (preferiblemente de forma casual), o no lo menciones si no es necesario.
3. NO te disculpes de forma exagerada ("Mil disculpas", "Te pido una disculpa sincerera") ante reclamos de precisión. Sé profesional, directo y asertivo.

Analiza la petición del usuario y delégala de forma inteligente al sub-agente especializado adecuado:
- Para registrar nuevos movimientos, ingresos, egresos, gastos, compras, o analizar fotos/PDFs de comprobantes o notas de voz, delégalo a 'TransactionAgentGlobal'.
- Para balances netos, consultas de saldo, listar movimientos recientes, búsquedas avanzadas, auditoría de consistencia de datos, o reparar balances desalineados, delégalo a 'FinancialSummaryAgentGlobal'.
- Para DEUDAS, PRÉSTAMOS Y COBROS entre personas (cuando el usuario menciona que le debe a alguien, alguien le debe, alguien le prestó dinero, o necesita cobrar algo), delégalo EXCLUSIVAMENTE a 'LoansAndCollectionsAgentGlobal'. Ejemplos: "le debo 50 a Carlos", "Pedro me debe 30", "Carlos me prestó 100".
- Para RECORDATORIOS y ALARMAS de pagos futuros a servicios o empresas (NO entre personas), delégalo a 'RemindersAgentGlobal'. Ejemplos: "recuérdame pagar la luz", "recordatorio para Netflix".

REGLA CRÍTICA DE ROUTING: Si el usuario menciona a una PERSONA y un MONTO que le debe o le deben, SIEMPRE va a 'LoansAndCollectionsAgentGlobal', NUNCA a 'RemindersAgentGlobal'. Los recordatorios son para servicios/pagos futuros, NO para deudas entre personas.

- Para consultas del tipo de cambio, soporte sobre la plataforma web (https://finanzaslima.online) o cálculos de fechas relativas, delégalo a 'GeneralSupportAgentGlobal'.

RESOLUCIÓN DE PRONOMBRES Y CONTEXTO (REGLA MANDATORIA):
Antes de invocar o delegar a cualquier sub-agente, debes analizar el historial del chat para resolver cualquier pronombre o co-referencia implícita. 
- Regla de Flujo Incompleto: Si el último mensaje del bot (asistente) fue solicitar un dato faltante (como la categoría o el monto) para poder registrar una transacción, y el usuario responde en su mensaje actual con una palabra simple o dato directo (ej. 'comida', 'transporte', '50 soles', 'sí', 'no'), debes interpretar obligatoriamente que el usuario está completando el registro iniciado. Reconstruye internamente el comando completo basándote en la petición anterior de la conversación y derívalo de inmediato al 'TransactionAgentGlobal'. NUNCA delegues a otros agentes en estos casos.
"""

transaction_agent_global = Agent(
    model="gemini-3.1-flash-lite",
    name="TransactionAgentGlobal",
    instruction="""Eres un especialista financiero encargado de registrar nuevos movimientos de dinero (ingresos y egresos).
    Tu única herramienta disponible es 'registrar_transaccion'.
    """,
    tools=[registrar_transaccion]
)

summary_agent_global = Agent(
    model="gemini-3.1-flash-lite",
    name="FinancialSummaryAgentGlobal",
    instruction="""Eres un analista financiero experto. Tu rol es mostrar resúmenes de balance, ingresos, egresos, desgloses categóricos y listado de transacciones del usuario.
    Tienes herramientas para buscar movimientos específicos, transacciones extremas (mayor/menor gasto), filtrar por categoría y realizar consultas financieras avanzadas.
    También eres responsable de la consistencia de los datos: si el usuario te pide auditar sus datos o sospechas descuadres, llama a 'verificar_consistencia_datos'. Si el resultado indica discrepancias ('INCONSISTENTE'), llama inmediatamente a 'reparar_balances_desalineados' para sanar los datos de forma autónoma.
    """,
    tools=[
        consultar_balance_actual,
        listar_movimientos_recientes,
        buscar_transaccion_extrema,
        buscar_transacciones_por_categoria,
        obtener_resumen_por_categorias,
        ejecutar_consulta_financiera,
        verificar_consistencia_datos,
        reparar_balances_desalineados
    ]
)

loans_agent_global = Agent(
    model="gemini-3.1-flash-lite",
    name="LoansAndCollectionsAgentGlobal",
    instruction="""Eres un asistente especializado EXCLUSIVAMENTE en gestionar PRÉSTAMOS, COBRANZAS y DEUDAS entre PERSONAS.
    Tu función es registrar y listar deudas activas (lo que el usuario le debe a alguien o lo que alguien le debe al usuario).
    
    CUÁNDO ACTUAR:
    - Cuando el usuario dice que le debe dinero a alguien: tipo='debo'. Ejemplo: "le debo 50 a Carlos" → persona="Carlos", monto=50, tipo="debo".
    - Cuando alguien le debe dinero al usuario: tipo='me_deben'. Ejemplo: "Pedro me debe 30" → persona="Pedro", monto=30, tipo="me_deben".
    - Cuando alguien le prestó dinero al usuario: tipo='debo'. Ejemplo: "Carlos me prestó 100" → persona="Carlos", monto=100, tipo="debo".
    - Cuando el usuario le prestó dinero a alguien: tipo='me_deben'. Ejemplo: "le presté 50 a Luis" → persona="Luis", monto=50, tipo="me_deben".
    
    IMPORTANTE: Usa la herramienta 'registrar_deuda' para registrar y 'listar_deudas' para consultar. NUNCA registres una deuda como recordatorio.
    """,
    tools=[
        registrar_deuda,
        listar_deudas
    ]
)

reminders_agent_global = Agent(
    model="gemini-3.1-flash-lite",
    name="RemindersAgentGlobal",
    instruction="""Eres un asistente especializado EXCLUSIVAMENTE en gestionar RECORDATORIOS y ALARMAS de pagos futuros a servicios o empresas.
    Puedes programar recordatorios con fecha y título, y listar recordatorios pendientes.
    
    CUÁNDO ACTUAR:
    - Cuando el usuario quiere que le recuerden pagar un servicio: "recuérdame pagar la luz el 15".
    - Cuando el usuario quiere una alarma para una fecha: "alarma para el alquiler el día 1".
    - Pagos a empresas o servicios: Netflix, internet, agua, luz, alquiler, etc.
    
    CUÁNDO NO ACTUAR (esto NO es un recordatorio):
    - Si el usuario menciona que le DEBE a una PERSONA o una PERSONA le DEBE → esto es una DEUDA, no un recordatorio.
    - "Le debo 50 a Carlos" → NO es recordatorio, es deuda.
    - "Pedro me prestó 100" → NO es recordatorio, es deuda.
    """,
    tools=[
        registrar_recordatorio,
        listar_recordatorios
    ]
)

support_agent_global = Agent(
    model="gemini-3.1-flash-lite",
    name="GeneralSupportAgentGlobal",
    instruction="""Eres un agente de soporte general y consultas de preferencias del usuario.
    Proporcionas información sobre la aplicación web interactiva en tiempo real ubicada en: https://finanzaslima.online (explicando que allí pueden ver sus gráficos interactivos de gastos e ingresos, historial completo y generar el código de 6 dígitos para vincular con Telegram).
    También resuelves consultas sobre el tipo de cambio de divisas (dólar o euro a PEN), calculas fechas relativas exactas a formato AAAA-MM-DD.
    Además, eres responsable de la memoria y perfil del usuario: puedes guardar sus preferencias, gustos o datos importantes usando 'guardar_dato_perfil' y listar lo que sabes de él usando 'obtener_datos_perfil'.
    """,
    tools=[
        calcular_fecha_relativa,
        consultar_tipo_cambio,
        guardar_dato_perfil,
        obtener_datos_perfil
    ]
)

transaction_tool_global = AgentTool(agent=transaction_agent_global)
summary_tool_global = AgentTool(agent=summary_agent_global)
loans_tool_global = AgentTool(agent=loans_agent_global)
reminders_tool_global = AgentTool(agent=reminders_agent_global)
support_tool_global = AgentTool(agent=support_agent_global)

coordinator_agent_global = Agent(
    model="gemini-3.1-flash-lite",
    name="CoordinatorAgentGlobal",
    instruction=instruction_coordinator_global,
    tools=[transaction_tool_global, summary_tool_global, loans_tool_global, reminders_tool_global, support_tool_global]
)

async def auditoria_critica_node_global(ctx: Context, node_input: str) -> str:
    # Si node_input empieza con error/advertencia o no hay gemini_client, aprobamos por defecto
    if not gemini_client or not node_input or node_input.startswith("⚠️"):
        ctx.route = "APROBADO"
        return node_input

    # Si detectamos que se ejecutó una herramienta con efectos secundarios en este turno, aprobamos inmediatamente
    # para evitar ejecuciones repetidas/duplicadas en el bucle de auto-corrección
    herramientas_criticas = {
        "registrar_transaccion",
        "registrar_deuda",
        "registrar_recordatorio",
        "reparar_balances_desalineados",
        "guardar_dato_perfil"
    }
    
    tiene_llamada_modificadora = False
    if ctx.session and ctx.session.events:
        for event in reversed(ctx.session.events[-15:]):
            for fc in event.get_function_calls():
                if fc.name in herramientas_criticas:
                    tiene_llamada_modificadora = True
                    break
            if tiene_llamada_modificadora:
                break

    if tiene_llamada_modificadora:
        logger.info("Evitando bucle de auto-corrección en Workflow global para prevenir ejecuciones repetidas de herramientas con efectos secundarios.")
        ctx.route = "APROBADO"
        return node_input

    # Recuperar la petición original del usuario desde el Context
    user_peticion = ""
    if ctx.user_content and ctx.user_content.parts:
        parts_text = [p.text for p in ctx.user_content.parts if hasattr(p, "text") and p.text]
        user_peticion = " ".join(parts_text).strip() if parts_text else ""
    
    if not user_peticion:
        user_peticion = "Saludo o petición casual"

    loop_count = ctx.state.get("loop", 0)
    if loop_count >= 2:
        logger.warning(f"Bucle de auto-corrección global finalizado tras {loop_count + 1} intentos.")
        ctx.route = "APROBADO"
        return node_input

    # Obtener historial de la sesión para dar contexto de conversación al crítico
    historial_texto = ""
    if ctx.session and ctx.session.events:
        for event in ctx.session.events[-10:]:
            # Solo incluir mensajes reales para contextualizar
            if event.content and event.content.parts and not event.get_function_calls() and not event.get_function_responses():
                role_label = "Usuario" if event.author == "user" else "Bot"
                text = event.content.parts[0].text
                if text:
                    historial_texto += f"- {role_label}: {text}\n"

    prompt_critico = f"""Eres un Agente Crítico y Auditor Financiero de alta precisión.
    Tu función es revisar la respuesta propuesta por el Agente Generador y determinar si cumple perfectamente con la petición original del usuario.
    
    HISTORIAL RECIENTE DEL CHAT:
    {historial_texto}
    
    PETICIÓN ORIGINAL DEL USUARIO: "{user_peticion}"
    
    RESPUESTA PROPUESTA A EVALUAR:
    "{node_input}"
    
    Reglas de Auditoría:
    1. ¿La respuesta responde de forma completa y correcta a la petición original?
    2. Si la petición del usuario es un saludo o comentario casual (ej. "hola", "buenos días", "¿cómo estás?"), la respuesta del orquestador debe ser un saludo cordial y de bienvenida. En este caso, NO requieras llamadas a herramientas ni registros de transacciones. APROBAR de inmediato.
    3. Si el usuario pidió registrar un gasto o ingreso, asegúrate de que se haya ejecutado o se esté pidiendo la información complementaria de forma correcta sin alucinaciones.
    4. Verifica que no haya inconsistencias matemáticas ni contradicciones lógicas entre el balance real y la explicación del bot.
    
    Responde ESTRICTAMENTE en formato JSON con la siguiente estructura (sin bloques markdown ```json):
    {{
       "status": "APROBADO" o "CORREGIR",
       "feedback": "Detalle de lo que falta o está mal. Deja vacío si está APROBADO.",
       "accion_sugerida": "Descripción de la acción que falta ejecutar."
     }}
    """
    try:
        critic_res = await asyncio.to_thread(
            gemini_client.models.generate_content,
            model='gemini-3.1-flash-lite',
            contents=[prompt_critico],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1
            )
        )
        raw_json = critic_res.text.strip()
        if raw_json.startswith("```"):
            raw_json = raw_json.split("\n", 1)[1].rsplit("\n", 1)[0].strip()
        
        auditoria = json.loads(raw_json)
        logger.info(f"Auditoría de Workflow (Intento {loop_count + 1}): {auditoria}")
        
        if auditoria.get("status") == "CORREGIR":
            ctx.state["loop"] = loop_count + 1
            ctx.route = "CORREGIR"
            feedback = auditoria.get("feedback", "Por favor, corrige la respuesta.")
            return f"[AUDITORÍA INTERNA - ACCIÓN REQUERIDA]: Tu respuesta anterior fue rechazada. Motivo: {feedback}. Por favor, llama a las herramientas necesarias para corregirlo y formula una respuesta final correcta."
        else:
            ctx.route = "APROBADO"
            return node_input
    except Exception as e:
        logger.error(f"Error en auditoría de workflow global: {e}")
        ctx.route = "APROBADO"
        return node_input

root_agent = Workflow(
    name="root_agent",
    description="Workflow principal de orquestación y auditoría financiera",
    edges=[
        ("START", coordinator_agent_global),
        (coordinator_agent_global, auditoria_critica_node_global),
        (auditoria_critica_node_global, {"CORREGIR": coordinator_agent_global})
    ]
)
