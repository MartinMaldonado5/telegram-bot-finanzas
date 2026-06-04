"""
Control de Finanzas Inteligente - Punto de Entrada Principal
=============================================================
Este archivo es el punto de entrada de la aplicación FastAPI.
Toda la lógica de negocio, herramientas y endpoints se encuentran
organizados en módulos separados bajo los paquetes:
- config.py: Configuración, logging y zona horaria
- database.py: Clientes Firestore, httpx y Pub/Sub
- models.py: Modelos Pydantic (Transaction, etc.)
- services/: Lógica de negocio (currency, ledger, vision)
- bot/: Agente Gemini y herramientas del bot de Telegram
- routers/: Endpoints HTTP agrupados por dominio
"""

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
import firebase_admin

from config import logger
from database import http_client

# Inicializar Firebase Admin SDK
try:
    firebase_admin.initialize_app()
except Exception as e:
    logger.warning(f"No se pudo inicializar Firebase Admin: {e}")

# Crear la instancia FastAPI
app = FastAPI(
    title="Plataforma de Control de Finanzas Premium",
    description="Una interfaz web ultra fluida con Google Sign-In, transiciones suaves y cero lag.",
    version="2.0.0"
)

# Importar y registrar routers
from routers.web_ui import router as web_ui_router
from routers.transacciones import router as transacciones_router
from routers.deudas_recordatorios import router as deudas_recordatorios_router
from routers.vinculacion import router as vinculacion_router
from routers.telegram_webhook import router as telegram_webhook_router

app.include_router(web_ui_router)
app.include_router(transacciones_router)
app.include_router(deudas_recordatorios_router)
app.include_router(vinculacion_router)
app.include_router(telegram_webhook_router)

# Cerrar el cliente HTTP persistente al apagar la aplicación
@app.on_event("shutdown")
async def shutdown_event():
    await http_client.aclose()
