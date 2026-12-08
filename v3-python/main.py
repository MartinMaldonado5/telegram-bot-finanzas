"""
Control de Finanzas Personal (Local: SQLite + LangChain/OpenAI + Telegram Long Polling + Panel WebSocket)
"""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from bot.telegram_client import enviar_mensaje_telegram, run_telegram_polling
from database import http_client, init_db
from routers.auth import router as auth_router
from routers.deudas_recordatorios import router as deudas_recordatorios_router
from routers.transacciones import router as transacciones_router
from routers.web_ui import router as web_ui_router
from routers.ws import router as ws_router
from services.scheduler import run_reminder_scheduler


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    stop_event = asyncio.Event()
    polling_task = asyncio.create_task(run_telegram_polling(stop_event))
    scheduler_task = asyncio.create_task(
        run_reminder_scheduler(enviar_mensaje_telegram, stop_event, interval_seconds=60)
    )
    try:
        yield
    finally:
        stop_event.set()
        for task in (polling_task, scheduler_task):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        await http_client.aclose()


app = FastAPI(
    title="Finanzas Personales IA (Local)",
    description="Bot de Telegram con LangChain + OpenAI API, SQLite local y panel web en tiempo real por WebSockets.",
    version="3.0.0",
    lifespan=lifespan,
)

app.include_router(web_ui_router)
app.include_router(auth_router)
app.include_router(transacciones_router)
app.include_router(deudas_recordatorios_router)
app.include_router(ws_router)
