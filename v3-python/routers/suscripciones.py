from fastapi import APIRouter, Depends, HTTPException

from models import SuscripcionEstado, SuscripcionInput, SuscripcionPagoInput
from services.subscriptions import (
    SubscriptionError,
    actualizar_suscripcion,
    cambiar_estado_suscripcion,
    crear_suscripcion,
    historial_pagos,
    listar_suscripciones,
    marcar_suscripcion_pagada,
    resumen_suscripciones,
)
from services.web_auth import require_web_auth
from services.ws_manager import ws_manager

router = APIRouter(tags=["Suscripciones"], dependencies=[Depends(require_web_auth)])


@router.get("/suscripciones/resumen")
async def obtener_resumen_suscripciones():
    return await resumen_suscripciones()


@router.get("/suscripciones")
async def obtener_suscripciones():
    return await listar_suscripciones()


@router.post("/suscripciones", status_code=201)
async def crear_suscripcion_api(body: SuscripcionInput):
    try:
        subscription = await crear_suscripcion(body.model_dump())
    except SubscriptionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await ws_manager.broadcast("subscriptions_updated", subscription)
    return subscription


@router.get("/suscripciones/{subscription_id}/pagos")
async def obtener_historial_pagos(subscription_id: str, limit: int = 100):
    try:
        return await historial_pagos(subscription_id, limit=limit)
    except SubscriptionError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/suscripciones/{subscription_id}/pagar")
async def marcar_suscripcion_pagada_api(subscription_id: str, body: SuscripcionPagoInput):
    try:
        result = await marcar_suscripcion_pagada(subscription_id, **body.model_dump(exclude_none=True))
    except SubscriptionError as exc:
        status_code = 404 if "No se encontró" in str(exc) else 409
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    if result["status"] == "paid":
        await ws_manager.broadcast("transactions_updated", result["transaction"])
        await ws_manager.broadcast("subscriptions_updated", result["subscription"])
    return result


@router.put("/suscripciones/{subscription_id}")
async def editar_suscripcion_api(subscription_id: str, body: SuscripcionInput):
    try:
        subscription = await actualizar_suscripcion(subscription_id, body.model_dump())
    except SubscriptionError as exc:
        status_code = 404 if "No se encontró" in str(exc) else 422
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    await ws_manager.broadcast("subscriptions_updated", subscription)
    return subscription


@router.patch("/suscripciones/{subscription_id}/estado")
async def cambiar_estado_suscripcion_api(subscription_id: str, body: SuscripcionEstado):
    try:
        subscription = await cambiar_estado_suscripcion(subscription_id, body.status)
    except SubscriptionError as exc:
        status_code = 404 if "No se encontró" in str(exc) else 422
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    await ws_manager.broadcast("subscriptions_updated", subscription)
    return subscription
