from typing import Optional, List
from fastapi import APIRouter, HTTPException, Depends
from firebase_admin import auth
from pydantic import BaseModel

from config import logger, obtener_fecha_hora_lima
from database import db
from routers.transacciones import obtener_usuario_actual

router = APIRouter(tags=["Deudas y Recordatorios"])

class Deuda(BaseModel):
    persona: str
    monto: float
    tipo: str  # 'debo' o 'me_deben'
    descripcion: Optional[str] = ""

class Recordatorio(BaseModel):
    titulo: str
    fecha: str  # YYYY-MM-DD
    descripcion: Optional[str] = ""

@router.post("/deudas", status_code=201)
async def crear_deuda(deuda: Deuda, usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    uid = usuario["uid"]
    if deuda.monto <= 0:
        raise HTTPException(status_code=400, detail="El monto debe ser positivo.")
    if deuda.tipo not in ["debo", "me_deben"]:
        raise HTTPException(status_code=400, detail="Tipo de deuda debe ser 'debo' o 'me_deben'.")
        
    doc_data = {
        "persona": deuda.persona.strip(),
        "monto": float(deuda.monto),
        "tipo": deuda.tipo,
        "descripcion": deuda.descripcion.strip(),
        "fecha_registro": obtener_fecha_hora_lima().isoformat(),
        "activo": True
    }
    try:
        ref = db.collection("usuarios").document(uid).collection("deudas").document()
        await ref.set(doc_data)
        return {"id": ref.id, **doc_data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al guardar deuda: {e}")

@router.get("/deudas")
async def listar_deudas_api(usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    uid = usuario["uid"]
    try:
        docs = db.collection("usuarios").document(uid).collection("deudas").where("activo", "==", True).stream()
        res = []
        async for doc in docs:
            data = doc.to_dict()
            data["id"] = doc.id
            res.append(data)
        return res
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al obtener deudas: {e}")

@router.delete("/deudas/{id}")
async def desactivar_deuda(id: str, usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    uid = usuario["uid"]
    try:
        ref = db.collection("usuarios").document(uid).collection("deudas").document(id)
        await ref.update({"activo": False})
        return {"resultado": "deuda_pagada", "id": id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al actualizar deuda: {e}")

@router.post("/recordatorios", status_code=201)
async def crear_recordatorio(rec: Recordatorio, usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    uid = usuario["uid"]
    doc_data = {
        "titulo": rec.titulo.strip(),
        "fecha": rec.fecha.strip(),
        "descripcion": rec.descripcion.strip(),
        "fecha_registro": obtener_fecha_hora_lima().isoformat(),
        "activo": True
    }
    try:
        ref = db.collection("usuarios").document(uid).collection("recordatorios").document()
        await ref.set(doc_data)
        return {"id": ref.id, **doc_data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al guardar recordatorio: {e}")

@router.get("/recordatorios")
async def listar_recordatorios_api(usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    uid = usuario["uid"]
    try:
        docs = db.collection("usuarios").document(uid).collection("recordatorios").where("activo", "==", True).stream()
        res = []
        async for doc in docs:
            data = doc.to_dict()
            data["id"] = doc.id
            res.append(data)
        return res
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al obtener recordatorios: {e}")

@router.delete("/recordatorios/{id}")
async def desactivar_recordatorio(id: str, usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    uid = usuario["uid"]
    try:
        ref = db.collection("usuarios").document(uid).collection("recordatorios").document(id)
        await ref.update({"activo": False})
        return {"resultado": "recordatorio_completado", "id": id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al desactivar recordatorio: {e}")
