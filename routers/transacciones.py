from typing import Optional, List
from fastapi import APIRouter, HTTPException, Depends, UploadFile, File
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from firebase_admin import auth

from config import logger, obtener_fecha_hora_lima
from database import db
from models import Transaction, TransactionResponse
from services.currency import consultar_tipo_cambio
from services.ledger import obtener_o_inicializar_resumen, actualizar_resumen_consolidado, forzar_recalculo_resumen
from services.vision import analizar_recibo_con_ia

router = APIRouter(tags=["Transacciones"])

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

# POST: Crear Transacción
@router.post("/transacciones", response_model=TransactionResponse, status_code=201)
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

# POST: Escanear y registrar recibo por IA (multimodal Gemini 3.1 Flash Lite)
@router.post("/transacciones/escanear-recibo", status_code=201)
async def escanear_recibo(file: UploadFile = File(...), usuario=Depends(obtener_usuario_actual)):
    uid = usuario["uid"]
    
    try:
        content = await file.read()
        extracted_data = await analizar_recibo_con_ia(content, file.content_type)
        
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

# GET: Listar Transacciones
@router.get("/transacciones", response_model=List[TransactionResponse])
async def listar_transacciones(limit: int = 100, usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    
    uid = usuario["uid"]
    try:
        from google.cloud import firestore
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

# GET: Búsqueda avanzada multivariable (súper resiliente en memoria)
@router.get("/transacciones/buscar", response_model=List[TransactionResponse])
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
        docs = db.collection("usuarios").document(uid).collection("transacciones").select(["monto", "tipo", "categoria", "descripcion", "fecha", "fecha_registro"]).stream()
        resultados = []
        async for doc in docs:
            data = doc.to_dict()
            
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

# PUT: Editar Transacción
@router.put("/transacciones/{id}", response_model=TransactionResponse)
async def editar_transaccion(id: str, trans: Transaction, usuario=Depends(obtener_usuario_actual)):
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
        
    try:
        ref = db.collection("usuarios").document(uid).collection("transacciones").document(id)
        doc_snap = await ref.get()
        if not doc_snap.exists:
            raise HTTPException(status_code=404, detail="La transacción no existe.")
            
        doc_data = {
            "monto": float(monto_final),
            "tipo": trans.tipo.lower(),
            "categoria": trans.categoria,
            "descripcion": f"{trans.descripcion or ''}{original_monto_str}".strip(),
            "fecha": fecha_str
        }
        
        await ref.update(doc_data)
        
        # Recalcular el resumen consolidado
        await forzar_recalculo_resumen(uid)
        
        # Retornar la transacción actualizada
        updated_snap = await ref.get()
        updated_data = updated_snap.to_dict()
        
        return {
            "id": id,
            "monto": updated_data.get("monto"),
            "tipo": updated_data.get("tipo"),
            "categoria": updated_data.get("categoria"),
            "descripcion": updated_data.get("descripcion", ""),
            "fecha": updated_data.get("fecha"),
            "fecha_registro": updated_data.get("fecha_registro", ""),
            "moneda": "PEN"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al actualizar la transacción: {e}")

# DELETE: Eliminar una Transacción Privada
@router.delete("/transacciones/{id}", status_code=200)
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
        tipo_trans = data.get("tipo", "").lower()
        categoria = data.get("categoria", "Otros")
        
        await ref.delete()
        await actualizar_resumen_consolidado(uid, monto, tipo_trans, categoria, "eliminar")
        return {"resultado": "eliminado", "id": id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al borrar: {e}")

# GET: Obtener Resumen y Balance Financiero
@router.get("/resumen", tags=["General"])
async def obtener_resumen(usuario=Depends(obtener_usuario_actual)):
    if not db:
        raise HTTPException(status_code=500, detail="Base de datos Firestore no inicializada.")
    
    uid = usuario["uid"]
    try:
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
