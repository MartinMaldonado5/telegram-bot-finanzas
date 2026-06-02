import os
import logging
from datetime import datetime, timezone, timedelta

# Zona horaria de Lima, Perú (UTC-5)
TZ_LIMA = timezone(timedelta(hours=-5))

def obtener_fecha_hora_lima() -> datetime:
    return datetime.now(TZ_LIMA)

from typing import Optional, List
import httpx
import random
import string
import base64
import json
import hashlib
from fastapi import FastAPI, HTTPException, Depends, Request, BackgroundTasks, UploadFile, File
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from google.cloud import firestore
from google.cloud import pubsub_v1
from google import genai
from google.genai import types
import firebase_admin
from firebase_admin import credentials, auth
import asyncio

# Configurar logging estructurado para Google Cloud Run (severidades automáticas en stdout)
logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s: %(message)s"
)
logger = logging.getLogger("control-finanzas")

# Cargar variables del archivo .env si existe
if os.path.exists(".env"):
    try:
        with open(".env", "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ[k.strip()] = v.strip()
    except Exception as e:
        logger.warning(f"No se pudo cargar el archivo .env: {e}")

# Patrón de Configuración Centralizada (Pydantic Settings)
class Settings(BaseModel):
    telegram_bot_token: str = Field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", "").strip('\'" '))
    gemini_api_key: str = Field(default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip('\'" '))

    @property
    def telegram_api_url(self) -> str:
        return f"https://api.telegram.org/bot{self.telegram_bot_token}"

settings = Settings()

# Validaciones obligatorias de seguridad en el arranque
if not settings.telegram_bot_token:
    logger.critical("🚨 SEGURIDAD: Falta la variable de entorno obligatoria TELEGRAM_BOT_TOKEN. El bot no funcionará.")
if not settings.gemini_api_key:
    logger.warning("🚨 ADVERTENCIA: Falta la variable de entorno GEMINI_API_KEY. Las llamadas de IA fallarán.")

# Determinar ID de Proyecto GCP
project_id = os.getenv("GOOGLE_CLOUD_PROJECT", "proyecto1-497920")

# Inicializar el PublisherClient de Pub/Sub oficial una sola vez a nivel global
try:
    publisher_client = pubsub_v1.PublisherClient()
    topic_path = publisher_client.topic_path(project_id, "telegram-updates-topic")
except Exception as e:
    publisher_client = None
    topic_path = None
    logger.error(f"Error al inicializar PublisherClient oficial de Pub/Sub: {e}")

# Token Secreto dinámico para proteger el worker
SECRET_TOKEN = hashlib.sha256(settings.telegram_bot_token.encode()).hexdigest() if settings.telegram_bot_token else "INSECURE_DEFAULT"

# Inicializar el cliente oficial de Google GenAI
try:
    gemini_client = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else None
except Exception as e:
    gemini_client = None
    logger.error(f"Error al inicializar el cliente oficial Google GenAI: {e}")

async def publicar_en_pubsub(payload: dict) -> bool:
    if not publisher_client or not topic_path:
        logger.error("PublisherClient de Pub/Sub no está disponible. No se pudo publicar el mensaje.")
        return False
    try:
        payload_bytes = json.dumps(payload).encode("utf-8")
        # Publicar asíncronamente en el pool de hilos optimizado de gRPC de la librería oficial
        future = publisher_client.publish(topic_path, payload_bytes)
        # Esperar la confirmación sin bloquear el bucle principal de FastAPI
        message_id = await asyncio.to_thread(future.result)
        logger.info(f"Mensaje publicado exitosamente en Pub/Sub con ID oficial: {message_id}")
        return True
    except Exception as e:
        logger.error(f"Error al publicar en Pub/Sub usando SDK oficial: {e}")
        return False

app = FastAPI(
    title="Plataforma de Control de Finanzas Premium",
    description="Una interfaz web ultra fluida con Google Sign-In, transiciones suaves y cero lag.",
    version="1.5.0"
)

# Inicializar cliente asíncrono de Firestore.
try:
    db = firestore.AsyncClient()
except Exception as e:
    db = None
    logger.error(f"No se pudo conectar a Firestore: {e}")

async def obtener_o_inicializar_resumen(uid: str) -> dict:
    """
    Obtiene el resumen consolidado en O(1) lecturas.
    Si no existe, se calcula en caliente (migración auto-healing para retrocompatibilidad)
    y se guarda en la base de datos de forma permanente.
    """
    if not db:
        return {}
    try:
        ref_resumen = db.collection("usuarios").document(uid).collection("resumen").document("general")
        doc_snap = await ref_resumen.get()
        if doc_snap.exists:
            return doc_snap.to_dict()
            
        # MIGRACIÓN AUTO-HEALING: Calcular a partir de las transacciones existentes
        logger.info(f"⚡ MIGRACIÓN: Inicializando en caliente resumen consolidado para el usuario: {uid}")
        total_ingresos = 0.0
        total_egresos = 0.0
        categorias = {}
        
        docs = db.collection("usuarios").document(uid).collection("transacciones").select(["monto", "tipo", "categoria"]).stream()
        async for doc in docs:
            data = doc.to_dict()
            monto = float(data.get("monto", 0.0))
            tipo = data.get("tipo", "").lower()
            categoria = data.get("categoria", "Otros").strip()
            
            if not categoria:
                categoria = "Otros"
                
            if categoria not in categorias:
                categorias[categoria] = {"ingresos": 0.0, "egresos": 0.0, "count": 0}
                
            categorias[categoria]["count"] += 1
            if tipo == "ingreso":
                total_ingresos += monto
                categorias[categoria]["ingresos"] += monto
            elif tipo == "egreso":
                total_egresos += monto
                categorias[categoria]["egresos"] += monto
                
        balance_neto = total_ingresos - total_egresos
        resumen_data = {
            "total_ingresos": total_ingresos,
            "total_egresos": total_egresos,
            "balance_neto": balance_neto,
            "categorias": categorias
        }
        
        await ref_resumen.set(resumen_data)
        logger.info(f"✨ MIGRACIÓN EXITOSA: Resumen general creado para {uid}.")
        return resumen_data
    except Exception as e:
        logger.error(f"Error al obtener o inicializar resumen para {uid}: {e}")
        return {}

async def actualizar_resumen_consolidado(uid: str, monto: float, tipo: str, categoria: str, operacion: str = "adicionar"):
    """
    Actualiza de forma incremental e incrementalmente en O(1) el resumen consolidado del usuario.
    operacion: 'adicionar' (al registrar) o 'eliminar' (al borrar)
    """
    if not db:
        return
    try:
        signo = 1 if operacion == "adicionar" else -1
        monto_ajustado = float(monto) * signo
        
        inc_ingresos = monto_ajustado if tipo == "ingreso" else 0.0
        inc_egresos = monto_ajustado if tipo == "egreso" else 0.0
        inc_neto = inc_ingresos - inc_egresos
        
        # Asegurarse de que el resumen exista (si no, se inicializa primero)
        await obtener_o_inicializar_resumen(uid)
        
        ref_resumen = db.collection("usuarios").document(uid).collection("resumen").document("general")
        
        categoria_clean = categoria.strip() if categoria else "Otros"
        if not categoria_clean:
            categoria_clean = "Otros"
            
        data_update = {
            "total_ingresos": firestore.Increment(inc_ingresos),
            "total_egresos": firestore.Increment(inc_egresos),
            "balance_neto": firestore.Increment(inc_neto),
            f"categorias.{categoria_clean}.ingresos": firestore.Increment(inc_ingresos),
            f"categorias.{categoria_clean}.egresos": firestore.Increment(inc_egresos),
            f"categorias.{categoria_clean}.count": firestore.Increment(1 * signo)
        }
        
        await ref_resumen.set(data_update, merge=True)
        logger.info(f"📊 Resumen consolidado {operacion} exitosamente para {uid}. Cambio Neto: S/. {inc_neto:.2f}")
    except Exception as e:
        logger.error(f"Error al actualizar de forma incremental el resumen para {uid}: {e}")

async def consultar_tipo_cambio(moneda_origen: str, moneda_destino: str = "PEN", fecha: Optional[str] = None) -> float:
    """
    Consulta el tipo de cambio oficial (en tiempo real o histórico) entre dos monedas.
    Retorna el factor de conversión (ej. cuántos Soles es 1 Dólar).
    """
    origen = moneda_origen.upper().strip()
    destino = moneda_destino.upper().strip()
    
    if origen == destino:
        return 1.0
        
    today_str = obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    is_historical = False
    
    if fecha:
        try:
            if fecha < today_str:
                is_historical = True
        except Exception:
            pass
            
    if not is_historical:
        # 1. Consulta en tiempo real con open.er-api.com
        try:
            res = await http_client.get(f"https://open.er-api.com/v6/latest/{origen}", timeout=10.0)
            if res.status_code == 200:
                data = res.json()
                if data.get("result") == "success":
                    rates = data.get("rates", {})
                    rate = rates.get(destino)
                    if rate:
                        return float(rate)
        except Exception as e:
            logger.error(f"Error al consultar API de tipo de cambio en tiempo real: {e}")
    else:
        # 2. Consulta histórica
        # Para USD/PEN y EUR/PEN, usamos el API oficial y gratuito del Banco Central de Reserva del Perú (BCRP)
        series_map = {
            ("USD", "PEN"): "PD04637PD",
            ("EUR", "PEN"): "PD04647PD"
        }
        serie = series_map.get((origen, destino))
        if serie:
            try:
                # El BCRP no publica fines de semana ni feriados. Consultamos un rango de 7 días hacia atrás
                fecha_dt = datetime.strptime(fecha, "%Y-%m-%d")
                fecha_ini_dt = fecha_dt - timedelta(days=7)
                fecha_ini_str = fecha_ini_dt.strftime("%Y-%m-%d")
                
                url = f"https://estadisticas.bcrp.gob.pe/estadisticas/series/api/{serie}/json/{fecha_ini_str}/{fecha}/esp"
                headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
                res = await http_client.get(url, headers=headers, timeout=10.0)
                if res.status_code == 200:
                    data = res.json()
                    periods = data.get("periods", [])
                    if periods:
                        # Obtener el último período con un valor válido (no "n.d.")
                        for period in reversed(periods):
                            values = period.get("values", [])
                            if values and values[0] != "n.d.":
                                return float(values[0])
            except Exception as e:
                logger.error(f"Error al consultar API histórica del BCRP para {origen}->{destino} en fecha {fecha}: {e}")
                
        # Fallback histórico secundario: Frankfurter API (para otras combinaciones de monedas)
        # Nota: Frankfurter no soporta PEN, pero sí USD/EUR etc.
        try:
            url = f"https://api.frankfurter.app/{fecha}?from={origen}&to={destino}"
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            res = await http_client.get(url, headers=headers, timeout=10.0)
            if res.status_code == 200:
                data = res.json()
                rates = data.get("rates", {})
                rate = rates.get(destino)
                if rate:
                    return float(rate)
        except Exception as e:
            logger.error(f"Error al consultar API histórica Frankfurter para {origen}->{destino} en fecha {fecha}: {e}")
            
    # Fallback estático estructurado para resiliencia offline/local
    fallbacks = {
        ("USD", "PEN"): 3.75,
        ("EUR", "PEN"): 4.05,
        ("USD", "EUR"): 0.92,
        ("PEN", "USD"): 0.27,
    }
    return fallbacks.get((origen, destino), 1.0)



# Cliente HTTP persistente para reutilización de conexiones con Gemini y Telegram (Socket Keep-Alive)
http_client = httpx.AsyncClient(timeout=90.0)

@app.on_event("shutdown")
async def shutdown_event():
    await http_client.aclose()

# Inicializar Firebase Admin SDK.
try:
    firebase_admin.initialize_app()
except Exception as e:
    logger.warning(f"No se pudo inicializar Firebase Admin: {e}")

# Dependencia de Autenticación mediante Portador de Tokens JWT
security = HTTPBearer()

def obtener_usuario_actual(credenciales: HTTPAuthorizationCredentials = Depends(security)):
    token = credenciales.credentials
    try:
        decoded_token = auth.verify_id_token(token)
        return decoded_token
    except Exception as e:
        raise HTTPException(
            status_code=401,
            detail="Sesión inválida o expirada. Por favor, inicia sesión de nuevo."
        )

# Modelo de datos para las transacciones
class Transaction(BaseModel):
    monto: float = Field(..., gt=0, description="El monto de la transacción")
    tipo: str = Field(..., description="Tipo: 'ingreso' o 'egreso'")
    categoria: str = Field(..., description="Categoría (ej: Comida, Sueldo, etc.)")
    descripcion: Optional[str] = Field("", description="Descripción opcional")
    fecha: Optional[str] = Field(None, description="Fecha (AAAA-MM-DD)")
    moneda: Optional[str] = Field("PEN", description="Moneda de transacción")

class TransactionResponse(Transaction):
    id: str
    fecha_registro: str

# 1. Endpoint Principal: Sirve la Interfaz Gráfica Web Ultra Pulida y Fluida
@app.get("/", tags=["Interfaz Gráfica"])
async def index():
    return FileResponse("templates/index.html")

# 2. Endpoint POST: Crear Transacción (Aislada por UID de usuario)
@app.post("/transacciones", response_model=TransactionResponse, status_code=201, tags=["Transacciones"])
async def crear_transaccion(trans: Transaction, usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    
    if trans.tipo.lower() not in ["ingreso", "egreso"]:
        raise HTTPException(status_code=400, detail="Tipo de transacción inválido.")
    
    uid = usuario["uid"]
    fecha_str = trans.fecha
    if not fecha_str:
        fecha_str = obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    
    moneda = trans.moneda or "PEN"
    monto_final = trans.monto
    original_monto_str = ""
    
    if moneda.upper() != "PEN":
        tasa = await consultar_tipo_cambio(moneda, "PEN", fecha=fecha_str)
        monto_final = trans.monto * tasa
        original_monto_str = f" [Equiv. a {moneda.upper()} {trans.monto:.2f} con T.C. {tasa:.4f}]"
        
    doc_data = {
        "monto": float(monto_final),
        "tipo": trans.tipo.lower(),
        "categoria": trans.categoria,
        "descripcion": f"{trans.descripcion or ''}{original_monto_str}".strip(),
        "fecha": fecha_str,
        "fecha_registro": obtener_fecha_hora_lima().isoformat()
    }
    try:
        ref = db.collection("usuarios").document(uid).collection("transacciones").document()
        await ref.set(doc_data)
        await actualizar_resumen_consolidado(uid, doc_data["monto"], doc_data["tipo"], doc_data["categoria"], "adicionar")
        return {
            "id": ref.id,
            "monto": doc_data["monto"],
            "tipo": doc_data["tipo"],
            "categoria": doc_data["categoria"],
            "descripcion": doc_data["descripcion"],
            "fecha": doc_data["fecha"],
            "fecha_registro": doc_data["fecha_registro"],
            "moneda": "PEN"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al guardar: {e}")

# 2b. Endpoint POST: Escanear y registrar recibo por IA (multimodal Gemini 3.1 Flash Lite)
@app.post("/transacciones/escanear-recibo", status_code=201, tags=["Transacciones"])
async def escanear_recibo(file: UploadFile = File(...), usuario=Depends(obtener_usuario_actual)):
    if not gemini_client:
        raise HTTPException(status_code=500, detail="Motor de IA (Gemini) no configurado en el servidor.")
    
    uid = usuario["uid"]
    
    try:
        content = await file.read()
        # Enviar bytes directamente a Gemini
        image_part = types.Part.from_bytes(data=content, mime_type=file.content_type or "image/jpeg")
        
        # Le pedimos a Gemini 3.1 Flash Lite que extraiga la información estructurada en formato JSON
        prompt = f"""Analiza esta imagen de boleta, ticket o recibo de compra.
        Extrae la información estructurada correspondiente a:
        - monto (float, debe ser el total del recibo)
        - tipo (debe ser estrictamente 'egreso')
        - categoria (estrictamente una de: 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros')
        - descripcion (comercio o detalle corto)
        - fecha (formato AAAA-MM-DD, si no se ve usa la fecha de hoy: {obtener_fecha_hora_lima().strftime('%Y-%m-%d')})
        """
        
        class ExtractedTransaction(BaseModel):
            monto: float
            tipo: str
            categoria: str
            descripcion: str
            fecha: str
            
        response = await asyncio.to_thread(
            gemini_client.models.generate_content,
            model='gemini-3.1-flash-lite',
            contents=[image_part, prompt],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=ExtractedTransaction,
                temperature=0.1
            )
        )
        
        extracted_data = json.loads(response.text)
        
        # Registrar la transacción en base de datos
        doc_data = {
            "monto": float(extracted_data["monto"]),
            "tipo": "egreso",
            "categoria": extracted_data["categoria"],
            "descripcion": extracted_data["descripcion"],
            "fecha": extracted_data["fecha"],
            "fecha_registro": obtener_fecha_hora_lima().isoformat()
        }
        
        ref = db.collection("usuarios").document(uid).collection("transacciones").document()
        await ref.set(doc_data)
        
        # Actualizar acumulado
        await actualizar_resumen_consolidado(uid, doc_data["monto"], doc_data["tipo"], doc_data["categoria"], "adicionar")
        
        return {
            "id": ref.id,
            "monto": doc_data["monto"],
            "tipo": doc_data["tipo"],
            "categoria": doc_data["categoria"],
            "descripcion": doc_data["descripcion"],
            "fecha": doc_data["fecha"],
            "fecha_registro": doc_data["fecha_registro"]
        }
    except Exception as e:
        logger.error(f"Error al escanear recibo en la web: {e}")
        raise HTTPException(status_code=500, detail=f"Error al analizar el recibo con IA: {e}")

# 3. Endpoint GET: Listar Transacciones (Aislada por UID de usuario)
@app.get("/transacciones", response_model=List[TransactionResponse], tags=["Transacciones"])
async def listar_transacciones(limit: int = 100, usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    
    uid = usuario["uid"]
    try:
        docs = db.collection("usuarios").document(uid).collection("transacciones").order_by("fecha", direction=firestore.Query.DESCENDING).limit(limit).stream()
        resultados = []
        async for doc in docs:
            data = doc.to_dict()
            resultados.append({
                "id": doc.id,
                "monto": data.get("monto"),
                "tipo": data.get("tipo"),
                "categoria": data.get("categoria"),
                "descripcion": data.get("descripcion", ""),
                "fecha": data.get("fecha"),
                "fecha_registro": data.get("fecha_registro", "")
            })
        return resultados
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al listar: {e}")

# 3b. Endpoint GET: Búsqueda avanzada multivariable (súper resiliente en memoria)
@app.get("/transacciones/buscar", response_model=List[TransactionResponse], tags=["Transacciones"])
async def buscar_transacciones_api(
    fecha_inicio: Optional[str] = None,
    fecha_fin: Optional[str] = None,
    categoria: Optional[str] = None,
    monto_minimo: Optional[float] = None,
    monto_maximo: Optional[float] = None,
    tipo: Optional[str] = None,
    limit: int = 100,
    usuario=Depends(obtener_usuario_actual)
):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
        
    uid = usuario["uid"]
    try:
        # Optimización: Proyección de campos en memoria, cargando solo los campos requeridos
        docs = db.collection("usuarios").document(uid).collection("transacciones").select(["monto", "tipo", "categoria", "descripcion", "fecha", "fecha_registro"]).stream()
        resultados = []
        async for doc in docs:
            data = doc.to_dict()
            
            # Filtros en memoria
            if tipo and data.get("tipo", "").lower() != tipo.lower():
                continue
            if categoria and data.get("categoria", "").lower() != categoria.lower():
                continue
            if monto_minimo and float(data.get("monto", 0.0)) < float(monto_minimo):
                continue
            if monto_maximo and float(data.get("monto", 0.0)) > float(monto_maximo):
                continue
            if fecha_inicio and data.get("fecha", "") < fecha_inicio:
                continue
            if fecha_fin and data.get("fecha", "") > fecha_fin:
                continue
                
            resultados.append({
                "id": doc.id,
                "monto": data.get("monto"),
                "tipo": data.get("tipo"),
                "categoria": data.get("categoria"),
                "descripcion": data.get("descripcion", ""),
                "fecha": data.get("fecha"),
                "fecha_registro": data.get("fecha_registro", "")
            })
            
        resultados.sort(key=lambda x: x["fecha"], reverse=True)
        return resultados[:limit]
    except Exception as e:
        logger.error(f"Error al buscar transacciones: {e}")
        raise HTTPException(status_code=500, detail=f"Error al buscar transacciones: {e}")

# 4. Endpoint DELETE: Eliminar una Transacción Privada
@app.delete("/transacciones/{id}", status_code=200, tags=["Transacciones"])
async def eliminar_transaccion(id: str, usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    
    uid = usuario["uid"]
    try:
        ref = db.collection("usuarios").document(uid).collection("transacciones").document(id)
        doc_snap = await ref.get()
        if not doc_snap.exists:
            raise HTTPException(status_code=404, detail="La transacción no existe en tu cuenta.")
        
        data = doc_snap.to_dict()
        monto = float(data.get("monto", 0.0))
        tipo = data.get("tipo", "").lower()
        categoria = data.get("categoria", "Otros")
        
        await ref.delete()
        await actualizar_resumen_consolidado(uid, monto, tipo, categoria, "eliminar")
        return {"resultado": "eliminado", "id": id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al borrar: {e}")

# 5. Endpoint GET: Obtener Resumen y Balance Financiero de tu Cuenta
@app.get("/resumen", tags=["General"])
async def obtener_resumen(usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    
    uid = usuario["uid"]
    try:
        # Carga el resumen consolidado en O(1) lecturas utilizando el helper auto-healing
        resumen_data = await obtener_o_inicializar_resumen(uid)
        total_ingresos = float(resumen_data.get("total_ingresos", 0.0))
        total_egresos = float(resumen_data.get("total_egresos", 0.0))
        balance_neto = float(resumen_data.get("balance_neto", 0.0))
        
        nombre = usuario.get("name", "Usuario")
        if balance_neto < 0:
            alerta = f"¡Cuidado {nombre}! Tu balance neto es negativo. Estás gastando de más."
        else:
            alerta = f"¡Excelente {nombre}! Tu balance financiero está saludable."
            
        return {
            "total_ingresos": total_ingresos,
            "total_egresos": total_egresos,
            "balance_neto": balance_neto,
            "alerta": alerta
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al calcular resumen: {e}")

# 6. Endpoint GET: Generar un código temporal de vinculación para Telegram
@app.get("/vincular/telegram/codigo", tags=["Telegram"])
async def generar_codigo_telegram(usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    
    uid = usuario["uid"]
    codigo = "".join(random.choices(string.digits, k=6))
    
    try:
        await db.collection("codigos_telegram").document(codigo).set({
            "uid": uid,
            "creado": obtener_fecha_hora_lima().isoformat(),
            "displayName": usuario.get("name", "Usuario")
        })
        return {"codigo": codigo}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al generar código: {e}")

# Helpers para el procesamiento del Bot de Telegram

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
    import time
    t0 = time.time()
    # 1. Definición de herramientas dinámicas (Tools) contextualizadas al UID
    async def registrar_transaccion(monto: float, tipo: str, categoria: str, descripcion: str = "", fecha: str = None, moneda: str = "PEN") -> str:
        """Registra un nuevo movimiento (ingreso o egreso) en la cuenta de finanzas del usuario.
        
        Args:
            monto: El monto de dinero (ej: 45.50). Debe ser positivo.
            tipo: Debe ser estrictamente 'ingreso' o 'egreso'.
            categoria: Clasificación estricta. Elegir estrictamente entre: 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros'.
            descripcion: Detalle opcional del movimiento (ej: Almuerzo de trabajo).
            fecha: Fecha en formato AAAA-MM-DD. Si no se especifica, se usará la de hoy.
            moneda: Código de la moneda (PEN, USD, EUR). Por defecto PEN.
        """
        if monto <= 0:
            return "Error: El monto debe ser positivo."
        
        tipo_clean = tipo.lower().strip()
        if tipo_clean not in ["ingreso", "egreso"]:
            return "Error: El tipo debe ser 'ingreso' o 'egreso'."
            
        cat_clean = categoria.strip()
        categorias_permitidas = ["Comida", "Transporte", "Sueldo", "Hogar", "Entretenimiento", "Otros"]
        if cat_clean not in categorias_permitidas:
            return f"Error: Categoría inválida. Debe ser una de: {', '.join(categorias_permitidas)}"
            
        fecha_str = fecha
        if not fecha_str:
            fecha_str = obtener_fecha_hora_lima().strftime("%Y-%m-%d")
            
        moneda_clean = moneda.upper().strip() if moneda else "PEN"
        monto_final = monto
        tc_info = ""
        
        if moneda_clean != "PEN":
            try:
                tasa = await consultar_tipo_cambio(moneda_clean, "PEN", fecha=fecha_str)
                monto_final = monto * tasa
                tc_info = f" [Equiv. a {moneda_clean} {monto:.2f} con T.C. {tasa:.4f}]"
            except Exception as e:
                logger.error(f"Error al convertir moneda en bot registrar_transaccion: {e}")
            
        doc_data = {
            "monto": float(monto_final),
            "tipo": tipo_clean,
            "categoria": cat_clean,
            "descripcion": f"{descripcion or ''}{tc_info}".strip(),
            "fecha": fecha_str,
            "fecha_registro": obtener_fecha_hora_lima().isoformat()
        }
        
        try:
            ref = db.collection("usuarios").document(uid).collection("transacciones").document()
            await ref.set(doc_data)
            await actualizar_resumen_consolidado(uid, doc_data["monto"], tipo_clean, cat_clean, "adicionar")
            return f"Éxito: Transacción de {tipo_clean} registrada por S/. {monto_final:.2f} en '{cat_clean}' ({doc_data['descripcion'] or 'Sin descripción'}) con fecha {fecha_str}."
        except Exception as e:
            return f"Error al guardar en base de datos: {e}"

    async def consultar_balance_actual() -> str:
        """Consulta el saldo neto, ingresos totales y egresos totales acumulados del usuario en Firestore."""
        try:
            resumen_data = await obtener_o_inicializar_resumen(uid)
            total_ingresos = float(resumen_data.get("total_ingresos", 0.0))
            total_egresos = float(resumen_data.get("total_egresos", 0.0))
            balance_neto = float(resumen_data.get("balance_neto", 0.0))
            return f"Balance Neto: S/. {balance_neto:.2f} | Ingresos Totales: S/. {total_ingresos:.2f} | Egresos Totales: S/. {total_egresos:.2f}"
        except Exception as e:
            return f"Error al consultar balance: {e}"

    async def listar_movimientos_recientes(limite: int = 5) -> str:
        """Retorna una lista de las transacciones financieras más recientes del usuario, ordenadas por fecha."""
        try:
            docs = db.collection("usuarios").document(uid).collection("transacciones").order_by("fecha", direction=firestore.Query.DESCENDING).limit(limite).stream()
            lines = []
            async for doc in docs:
                data = doc.to_dict()
                lines.append(f"- [{data.get('fecha')}] {data.get('tipo').upper()} S/. {data.get('monto'):.2f} en '{data.get('categoria')}' - {data.get('descripcion') or 'Sin descripción'}")
            
            if not lines:
                return "No hay transacciones registradas."
            return "\n".join(lines)
        except Exception as e:
            return f"Error al obtener movimientos: {e}"

    async def buscar_transaccion_extrema(tipo_filtro: str = "todos", orden: str = "mayor") -> str:
        """Busca la transacción más alta o más baja del usuario, con filtro opcional por tipo (ingreso/egreso/todos).
        
        Args:
            tipo_filtro: Filtrar por 'ingreso', 'egreso' o 'todos'.
            orden: 'mayor' para la más alta, 'menor' para la más baja.
        """
        try:
            # Estrategia O(1): Intentar ordenar directamente a nivel de base de datos usando índices compuestos
            direction = firestore.Query.DESCENDING if orden == "mayor" else firestore.Query.ASCENDING
            query = db.collection("usuarios").document(uid).collection("transacciones")
            
            if tipo_filtro != "todos":
                query = query.where("tipo", "==", tipo_filtro.lower())
                
            query = query.order_by("monto", direction=direction).limit(1)
            docs = query.stream()
            
            elegida = None
            async for doc in docs:
                elegida = doc.to_dict()
                elegida["id"] = doc.id
                break
                
            if not elegida:
                return "VACIO|No se encontraron transacciones con ese filtro."
                
            return f"ENCONTRADA|{elegida.get('tipo','').upper()}|S/. {float(elegida.get('monto',0)):.2f}|{elegida.get('categoria','')}|{elegida.get('descripcion','Sin descripción')}|{elegida.get('fecha','')}"
            
        except Exception as err:
            logger.info(f"Índice compuesto no disponible, utilizando fallback de proyección en memoria: {err}")
            # Fallback seguro: Proyección de campos en memoria, cargando solo los campos requeridos
            try:
                docs = db.collection("usuarios").document(uid).collection("transacciones").select(["monto", "tipo", "categoria", "descripcion", "fecha"]).stream()
                todas = []
                async for doc in docs:
                    data = doc.to_dict()
                    data["id"] = doc.id
                    if tipo_filtro != "todos" and data.get("tipo", "").lower() != tipo_filtro.lower():
                        continue
                    todas.append(data)
                
                if not todas:
                    return "VACIO|No se encontraron transacciones con ese filtro."
                
                if orden == "mayor":
                    elegida = max(todas, key=lambda x: float(x.get("monto", 0)))
                else:
                    elegida = min(todas, key=lambda x: float(x.get("monto", 0)))
                
                return f"ENCONTRADA|{elegida.get('tipo','').upper()}|S/. {float(elegida.get('monto',0)):.2f}|{elegida.get('categoria','')}|{elegida.get('descripcion','Sin descripción')}|{elegida.get('fecha','')}"
            except Exception as e:
                return f"ERROR|Error al buscar transacción: {e}"

    async def buscar_transacciones_por_categoria(categoria: str, limite: int = 5) -> str:
        """Busca las transacciones del usuario filtradas por una categoría específica.
        
        Args:
            categoria: La categoría a filtrar. Debe ser una de: 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros'.
            limite: Cantidad máxima de resultados (por defecto 5).
        """
        try:
            docs = db.collection("usuarios").document(uid).collection("transacciones").where("categoria", "==", categoria).order_by("fecha", direction=firestore.Query.DESCENDING).limit(limite).stream()
            lines = []
            total = 0.0
            async for doc in docs:
                data = doc.to_dict()
                monto = float(data.get("monto", 0))
                total += monto
                lines.append(f"- [{data.get('fecha')}] {data.get('tipo','').upper()} S/. {monto:.2f} - {data.get('descripcion') or 'Sin descripción'}")
            
            if not lines:
                return f"VACIO|No hay transacciones en la categoría '{categoria}'."
            return f"DATOS|{categoria}|{len(lines)}|S/. {total:.2f}|\n" + "\n".join(lines)
        except Exception as e:
            return f"ERROR|Error al buscar por categoría: {e}"

    async def obtener_resumen_por_categorias() -> str:
        """Genera un desglose detallado de los gastos e ingresos del usuario agrupados por cada categoría."""
        try:
            resumen_data = await obtener_o_inicializar_resumen(uid)
            categorias = resumen_data.get("categorias", {})
            if not categorias:
                return "VACIO|No hay transacciones registradas."
            
            lines = []
            for cat, vals in sorted(categorias.items(), key=lambda x: float(x[1].get("egresos", 0.0)), reverse=True):
                count = vals.get("count", 0)
                if count <= 0:
                    continue
                ing = float(vals.get("ingresos", 0.0))
                egr = float(vals.get("egresos", 0.0))
                neto = ing - egr
                lines.append(f"{cat}|{count}|{ing:.2f}|{egr:.2f}|{neto:.2f}")
            
            if not lines:
                return "VACIO|No hay transacciones registradas."
            return "RESUMEN|" + ";".join(lines)
        except Exception as e:
            return f"ERROR|Error al generar resumen: {e}"

    async def ejecutar_consulta_financiera(
        fecha_inicio: Optional[str] = None,
        fecha_fin: Optional[str] = None,
        categoria: Optional[str] = None,
        monto_minimo: Optional[float] = None,
        monto_maximo: Optional[float] = None,
        tipo: Optional[str] = None,
        limite: int = 10
    ) -> str:
        """Busca y filtra transacciones del usuario de manera avanzada y flexible.
        
        Args:
            fecha_inicio: Fecha de inicio en formato AAAA-MM-DD (opcional).
            fecha_fin: Fecha de fin en formato AAAA-MM-DD (opcional).
            categoria: Categoría exacta (opcional): 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros'.
            monto_minimo: Monto mínimo de la transacción (opcional).
            monto_maximo: Monto máximo de la transacción (opcional).
            tipo: Filtrar por 'ingreso' o 'egreso' (opcional).
            limite: Límite de resultados (por defecto 10).
        """
        try:
            docs = db.collection("usuarios").document(uid).collection("transacciones").select(["monto", "tipo", "categoria", "descripcion", "fecha", "fecha_registro"]).stream()
            resultados = []
            async for doc in docs:
                data = doc.to_dict()
                
                # Filtros en memoria
                if tipo and data.get("tipo", "").lower() != tipo.lower():
                    continue
                if categoria and data.get("categoria", "").lower() != categoria.lower():
                    continue
                if monto_minimo and float(data.get("monto", 0.0)) < float(monto_minimo):
                    continue
                if monto_maximo and float(data.get("monto", 0.0)) > float(monto_maximo):
                    continue
                if fecha_inicio and data.get("fecha", "") < fecha_inicio:
                    continue
                if fecha_fin and data.get("fecha", "") > fecha_fin:
                    continue
                    
                resultados.append(data)
                
            resultados.sort(key=lambda x: x.get("fecha", ""), reverse=True)
            subset = resultados[:limite]
            
            if not subset:
                return "VACIO|No se encontraron transacciones con los criterios especificados."
                
            lines = []
            total_monto = 0.0
            for r in subset:
                m = float(r.get("monto", 0.0))
                total_monto += m
                lines.append(f"- [{r.get('fecha')}] {r.get('tipo','').upper()} S/. {m:.2f} en '{r.get('categoria')}' - {r.get('descripcion') or 'Sin descripción'}")
                
            return f"DATOS|{len(resultados)}|S/. {total_monto:.2f}|" + "\n".join(lines)
        except Exception as e:
            return f"ERROR|Error al ejecutar consulta: {e}"

    # 2. Configurar la llamada HTTP a Gemini con soporte de Tools
    # Usar Gemini 1.5 Flash para soporte multimodal premium de audio
    gemini_key = settings.gemini_api_key
    if not gemini_key:
        return "⚠️ Error de configuración: La clave GEMINI_API_KEY no está configurada en el servidor. Por favor añádela en Google Cloud Run."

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
    4. Si el usuario pregunta por su transacción MÁS ALTA, MÁS BAJA, el mayor gasto, el mayor ingreso, el gasto más pequeño, etc., llama a 'buscar_transaccion_extrema' con el tipo_filtro y orden adecuados. NO uses listar_movimientos_recientes para esto.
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
        
        # Si ya existe un historial, buscamos la última interacción del usuario y le agregamos la foto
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
    # Si hay audio, necesitamos inyectar los bytes de audio en la última interacción del usuario usando tipos del SDK
    elif audio_bytes and mime_type:
        audio_part = types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)
        instruction_part = types.Part.from_text(text="Escucha este audio y realiza la acción financiera adecuada. En tu respuesta en texto para el usuario, comienza SIEMPRE escribiendo la transcripción exacta de lo que escuchaste en una línea dedicada que empiece con '📝 Entendí: \"...\"' seguida de un salto de línea, y luego tu respuesta amigable.")
        
        # Si ya existe un historial, buscamos la última interacción del usuario (que será "[Nota de voz]") y le agregamos el audio
        inyectado = False
        if historial:
            # Buscar el último mensaje del usuario para adjuntarle el audio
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
        # Petición principal a Gemini usando el SDK oficial en un pool de hilos no bloqueante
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
        
        # Buscar llamadas a funciones (Function Callings) desde el SDK
        function_calls = response.function_calls
        
        if function_calls:
            for call in function_calls:
                name = call.name
                args = call.args  # El SDK entrega directamente un diccionario Python limpio
                
                t_tool_start = time.time()
                # Ejecutar herramienta local asíncronamente
                result = None
                if name == "registrar_transaccion":
                    result = await registrar_transaccion(**args)
                elif name == "consultar_balance_actual":
                    result = await consultar_balance_actual()
                elif name == "listar_movimientos_recientes":
                    result = await listar_movimientos_recientes(**args)
                elif name == "buscar_transaccion_extrema":
                    result = await buscar_transaccion_extrema(**args)
                elif name == "buscar_transacciones_por_categoria":
                    result = await buscar_transacciones_por_categoria(**args)
                elif name == "obtener_resumen_por_categorias":
                    result = await obtener_resumen_por_categorias()
                elif name == "ejecutar_consulta_financiera":
                    result = await ejecutar_consulta_financiera(**args)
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
                            # Parsear: Balance Neto: S/. X | Ingresos Totales: S/. Y | Egresos Totales: S/. Z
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
                        tipo_label_ext = args.get("tipo_filtro", "todos")
                        if result.startswith("ENCONTRADA|"):
                            partes = result.split("|")
                            # ENCONTRADA|TIPO|MONTO|CATEGORIA|DESCRIPCION|FECHA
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
                            # DATOS|CATEGORIA|COUNT|TOTAL|LINEAS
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
                    logger.info(f"[PROFILING] Tiempo TOTAL en procesar_agente_inteligente (instant template): {time.time() - t0:.4f}s")
                    return friendly_msg
        
        # Si no hay llamadas a funciones, simplemente retornar la respuesta de texto normal del SDK
        if response.text:
            respuesta_texto = response.text
            await guardar_mensaje_historial(uid, "model", respuesta_texto)
            logger.info(f"[PROFILING] Tiempo TOTAL en procesar_agente_inteligente (text ok): {time.time() - t0:.4f}s")
            return respuesta_texto
            
        respuesta_default = "No logré entender el mensaje. Por favor intenta reformular tu pregunta."
        await guardar_mensaje_historial(uid, "model", respuesta_default)
        logger.info(f"[PROFILING] Tiempo TOTAL en procesar_agente_inteligente (default): {time.time() - t0:.4f}s")
        return respuesta_default
        
    except Exception as e:
        logger.error(f"Error en el flujo del agente de Gemini (SDK Oficial): {e}")
        respuesta_error = "Lo siento, tuve un problema interno de comunicación con mi cerebro de Gemini. ¿Podrías volver a intentarlo?"
        await guardar_mensaje_historial(uid, "model", respuesta_error)
        logger.info(f"[PROFILING] Tiempo TOTAL en procesar_agente_inteligente: {time.time() - t0:.4f}s")
        return respuesta_error

async def procesar_webhook_en_segundo_plano(chat_id: int, msg: dict):
    # Todo el procesamiento pesado se mueve aquí en segundo plano
    
    # Enviar acción "escribiendo..." de inmediato para dar feedback rápido de recepción
    await enviar_accion_chat_telegram(chat_id, "typing")
    
    # Obtener UID y nombre del usuario asíncronamente
    user_info = await obtener_datos_usuario_telegram(chat_id)
    if not user_info:
        # Si el usuario envía comandos de vinculación o start, manejarlos sin estar vinculados aún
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

    # Si ya está vinculado, procesamos el mensaje normal (texto, voz o foto)
    audio_bytes = None
    mime_type = None
    foto_bytes = None
    texto_usuario = ""

    uid = user_info["uid"]
    nombre_usuario = user_info["name"]

    if "photo" in msg:
        # Obtener la foto de mayor resolución (último elemento)
        file_id = msg["photo"][-1]["file_id"]
        await enviar_mensaje_telegram(chat_id, "📸 _Analizando imagen del recibo..._")
        await enviar_accion_chat_telegram(chat_id, "typing")
        
        foto_bytes = await descargar_foto_telegram(file_id)
        if not foto_bytes:
            await enviar_mensaje_telegram(chat_id, "⚠️ No logré descargar la foto del recibo. Por favor intenta de nuevo.")
            return
            
            # Extraer texto acompañante (caption) si el usuario lo envió junto a la foto
        caption = msg.get("caption", "").strip()
        hist_text = f"[Foto de recibo] {caption}".strip() if caption else "[Foto de recibo]"
        await guardar_mensaje_historial(uid, "user", hist_text)
        texto_usuario = caption
    elif "voice" in msg:
        file_id = msg["voice"]["file_id"]
        # Informar que estamos procesando el audio
        await enviar_mensaje_telegram(chat_id, "🎙️ _Escuchando nota de voz..._")
        # Mostrar de nuevo que está escribiendo
        await enviar_accion_chat_telegram(chat_id, "typing")
        
        audio_data = await descargar_audio_telegram(file_id)
        if not audio_data:
            await enviar_mensaje_telegram(chat_id, "⚠️ No logré descargar el audio de los servidores de Telegram. Por favor intenta nuevamente o envíame un texto.")
            return
            
        audio_bytes, mime_type = audio_data
        
        # Guardamos en el historial un marcador temporal
        await guardar_mensaje_historial(uid, "user", "[Nota de voz]")
        texto_usuario = "" 
    elif "text" in msg:
        texto_usuario = msg["text"]
        # Guardar el mensaje del usuario en el historial antes de procesar
        await guardar_mensaje_historial(uid, "user", texto_usuario)
    else:
        # Mensajes de tipo sticker, foto, etc.
        await enviar_mensaje_telegram(chat_id, "🤖 Por el momento solo puedo entender tus mensajes de texto, fotos de recibos y notas de voz.")
        return

    # Enviar acción "escribiendo..." de nuevo antes del procesamiento pesado
    await enviar_accion_chat_telegram(chat_id, "typing")
        
    # Procesar con el Agente Inteligente de Gemini (soporta audio, texto y fotos)
    respuesta_agente = await procesar_agente_inteligente(chat_id, texto_usuario, uid, nombre_usuario, audio_bytes, mime_type, foto_bytes)
    
    # Si fue audio, intentamos extraer la transcripción y actualizar el historial en Firestore
    if audio_bytes and mime_type:
        transcripcion = ""
        if "📝 Entendí: \"" in respuesta_agente:
            try:
                start = respuesta_agente.find("📝 Entendí: \"") + len("📝 Entendí: \"")
                end = respuesta_agente.find("\"", start)
                if start != -1 and end != -1:
                    transcripcion = respuesta_agente[start:end]
            except Exception:
                pass
        
        if transcripcion:
            await actualizar_ultimo_mensaje_voz_historial(uid, transcripcion)
            
    await enviar_mensaje_telegram(chat_id, respuesta_agente)

# 7. Endpoint POST: Recibir Webhooks de Telegram (Recepción ultra-rápida y fallback local)
@app.post("/telegram-webhook", tags=["Telegram"])
async def telegram_webhook(request: Request, background_tasks: BackgroundTasks):
    try:
        payload = await request.json()
    except Exception:
        return {"status": "bad_request"}
        
    if "message" not in payload:
        return {"status": "ignored"}
        
    # Encolar en Pub/Sub de forma asíncrona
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
    
    # Procesar asíncronamente
    background_tasks.add_task(procesar_webhook_en_segundo_plano, chat_id, msg)
    
    return {"status": "processed"}

# 8. Endpoint POST Worker Seguro: Validado mediante cabecera HTTP 'X-Webhook-Secret'
@app.post("/telegram-webhook-worker", tags=["Telegram"])
async def telegram_webhook_worker_secure(request: Request, background_tasks: BackgroundTasks):
    secret_header = request.headers.get("X-Webhook-Secret")
    if not secret_header or secret_header != SECRET_TOKEN:
        logger.error("Acceso denegado: Token secreto no provisto o inválido en cabecera 'X-Webhook-Secret'.")
        raise HTTPException(status_code=401, detail="No autorizado.")
        
    return await procesar_webhook_worker_core(request, background_tasks)

# 8b. Endpoint POST Worker Legado: Invocado asíncronamente por GCP Pub/Sub (Deprecado)
@app.post("/telegram-webhook-worker/{secret}", tags=["Telegram"])
async def telegram_webhook_worker_legacy(secret: str, request: Request, background_tasks: BackgroundTasks):
    if secret != SECRET_TOKEN:
        logger.error("Intento de acceso no autorizado al worker legado con token secreto inválido.")
        raise HTTPException(status_code=401, detail="No autorizado.")
        
    logger.warning("Uso de endpoint legado para el worker. Por favor, actualiza la suscripción push para usar el header 'X-Webhook-Secret'.")
    return await procesar_webhook_worker_core(request, background_tasks)



