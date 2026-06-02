import random
import string
from fastapi import APIRouter, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from firebase_admin import auth

from config import obtener_fecha_hora_lima
from database import db

router = APIRouter(tags=["Telegram"])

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

# GET: Generar un código temporal de vinculación para Telegram
@router.get("/vincular/telegram/codigo")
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
