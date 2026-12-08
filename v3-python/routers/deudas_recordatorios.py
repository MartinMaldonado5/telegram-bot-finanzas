import uuid
from fastapi import APIRouter, Depends, HTTPException

from config import obtener_fecha_hora_lima
from database import get_db
from models import Deuda, Recordatorio
from services.web_auth import require_web_auth
from services.ws_manager import ws_manager

router = APIRouter(tags=["Deudas y Recordatorios"], dependencies=[Depends(require_web_auth)])


@router.post("/deudas", status_code=201)
async def crear_deuda(deuda: Deuda):
    debt_id = uuid.uuid4().hex[:16]
    fecha_reg = obtener_fecha_hora_lima().isoformat()
    doc_data = {
        "id": debt_id,
        "persona": deuda.persona.strip(),
        "monto": float(deuda.monto),
        "tipo": deuda.tipo,
        "descripcion": (deuda.descripcion or "").strip(),
        "fecha_registro": fecha_reg,
        "activo": True,
    }
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO debts (id, persona, monto, tipo, descripcion, fecha_registro, activo)
            VALUES (?, ?, ?, ?, ?, ?, 1)
            """,
            (
                debt_id,
                doc_data["persona"],
                doc_data["monto"],
                doc_data["tipo"],
                doc_data["descripcion"],
                fecha_reg,
            ),
        )
        await db.commit()
    await ws_manager.broadcast("debts_updated", doc_data)
    return doc_data


@router.get("/deudas")
async def listar_deudas_api():
    async with get_db() as db:
        cur = await db.execute(
            "SELECT id, persona, monto, tipo, descripcion, fecha_registro "
            "FROM debts WHERE activo = 1 ORDER BY fecha_registro DESC"
        )
        rows = await cur.fetchall()
    return [{**dict(r), "activo": True} for r in rows]


@router.delete("/deudas/{debt_id}")
async def desactivar_deuda(debt_id: str):
    async with get_db() as db:
        cur = await db.execute("SELECT id FROM debts WHERE id = ?", (debt_id,))
        if not await cur.fetchone():
            raise HTTPException(status_code=404, detail="Deuda no encontrada.")
        await db.execute("UPDATE debts SET activo = 0 WHERE id = ?", (debt_id,))
        await db.commit()
    await ws_manager.broadcast("debts_updated", {"id": debt_id})
    return {"resultado": "deuda_pagada", "id": debt_id}


@router.post("/recordatorios", status_code=201)
async def crear_recordatorio(rec: Recordatorio):
    rec_id = uuid.uuid4().hex[:16]
    fecha_reg = obtener_fecha_hora_lima().isoformat()
    doc_data = {
        "id": rec_id,
        "titulo": rec.titulo.strip(),
        "fecha": rec.fecha.strip(),
        "descripcion": (rec.descripcion or "").strip(),
        "fecha_registro": fecha_reg,
        "activo": True,
    }
    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO reminders (id, titulo, fecha, descripcion, fecha_registro, activo, notificado)
            VALUES (?, ?, ?, ?, ?, 1, 0)
            """,
            (rec_id, doc_data["titulo"], doc_data["fecha"], doc_data["descripcion"], fecha_reg),
        )
        await db.commit()
    await ws_manager.broadcast("reminders_updated", doc_data)
    return doc_data


@router.get("/recordatorios")
async def listar_recordatorios_api():
    async with get_db() as db:
        cur = await db.execute(
            "SELECT id, titulo, fecha, descripcion, fecha_registro, notificado "
            "FROM reminders WHERE activo = 1 ORDER BY fecha ASC"
        )
        rows = await cur.fetchall()
    return [{**dict(r), "activo": True, "notificado": bool(r["notificado"])} for r in rows]


@router.delete("/recordatorios/{rec_id}")
async def desactivar_recordatorio(rec_id: str):
    async with get_db() as db:
        cur = await db.execute("SELECT id FROM reminders WHERE id = ?", (rec_id,))
        if not await cur.fetchone():
            raise HTTPException(status_code=404, detail="Recordatorio no encontrado.")
        await db.execute("UPDATE reminders SET activo = 0 WHERE id = ?", (rec_id,))
        await db.commit()
    await ws_manager.broadcast("reminders_updated", {"id": rec_id})
    return {"resultado": "recordatorio_completado", "id": rec_id}
