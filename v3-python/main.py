"""
Control de Finanzas Personal (Local: SQLite + LangChain/OpenAI + Telegram Long Polling + Panel WebSocket)
"""

import asyncio
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from bot.telegram_client import enviar_mensaje_telegram, run_telegram_polling
from database import http_client, init_db
from routers.auth import router as auth_router
from routers.deudas_recordatorios import router as deudas_recordatorios_router
from routers.suscripciones import router as suscripciones_router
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
        polling_task.cancel()
        try:
            await polling_task
        except asyncio.CancelledError:
            pass
        # Let any in-flight scheduler DB operation finish before closing the app loop.
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
        await http_client.aclose()


app = FastAPI(
    title="Finanzas Personales IA (Local)",
    description="Bot de Telegram con LangChain + OpenAI API, SQLite local y panel web en tiempo real por WebSockets.",
    version="3.0.0",
    lifespan=lifespan,
)

_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com; "
    "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com; "
    "img-src 'self' data: blob:; "
    "connect-src 'self' ws: wss:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


@app.middleware("http")
async def security_and_origin_middleware(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin:
            origin_host = urlparse(origin).netloc.lower()
            expected_host = (
                request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
            ).split(",")[0].strip().lower()
            if expected_host and origin_host != expected_host:
                return JSONResponse(status_code=403, content={"detail": "Origen no permitido."})

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Content-Security-Policy", _CSP_POLICY)
    return response

app.include_router(web_ui_router)
app.include_router(auth_router)
app.include_router(transacciones_router)
app.include_router(deudas_recordatorios_router)
app.include_router(suscripciones_router)
app.include_router(ws_router)
