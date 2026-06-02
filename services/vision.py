import asyncio
import json
from google.genai import types
from config import logger, obtener_fecha_hora_lima
from models import ExtractedTransaction

async def analizar_recibo_con_ia(content: bytes, content_type: str) -> dict:
    """
    Analiza una imagen de boleta, ticket o recibo de compra con Gemini 3.1 Flash Lite.
    Retorna la información extraída y estructurada como un diccionario.
    """
    # Importar gemini_client desde bot.agent de manera tardía para evitar importaciones circulares
    from bot.agent import gemini_client
    if not gemini_client:
        raise ValueError("El cliente de Gemini no está inicializado.")

    image_part = types.Part.from_bytes(data=content, mime_type=content_type or "image/jpeg")
    
    prompt = f"""Analiza esta imagen de boleta, ticket o recibo de compra.
    Extrae la información estructurada correspondiente a:
    - monto (float, debe ser el total del recibo)
    - tipo (debe ser estrictamente 'egreso')
    - categoria (estrictamente una de: 'Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros')
    - descripcion (comercio o detalle corto)
    - fecha (formato AAAA-MM-DD, si no se ve usa la fecha de hoy: {obtener_fecha_hora_lima().strftime('%Y-%m-%d')})
    """
    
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
    
    return json.loads(response.text)
