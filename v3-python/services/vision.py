import base64
from functools import lru_cache
import time
from pathlib import Path
from typing import Any, Dict, Optional

from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI

from config import logger, obtener_fecha_hora_lima, settings
from models import ExtractedTransaction
from services.currency import consultar_tipo_cambio
from services.ledger import (
    buscar_duplicado_media,
    buscar_duplicado_reciente,
    calcular_sha256,
    normalizar_categoria,
)

MAX_RECEIPT_BYTES = 20 * 1024 * 1024


@lru_cache(maxsize=4)
def _build_vision_structured_llm(model: str, api_key: str):
    llm = ChatOpenAI(
        model=model,
        api_key=api_key,
        use_responses_api=True,
        reasoning_effort="low",
    )
    return llm.with_structured_output(ExtractedTransaction)


def _get_vision_llm():
    if not settings.openai_api_key or settings.openai_api_key.startswith("PEGA_AQUI"):
        raise ValueError("OPENAI_API_KEY no está configurada en .env")
    return _build_vision_structured_llm(settings.openai_vision_model, settings.openai_api_key)


async def analizar_recibo_con_ia(
    content: bytes,
    content_type: str = "image/jpeg",
    caption: str = "",
    filename: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Analiza recibos enviados por Telegram/web con GPT-6 Luna mediante Responses API.
    Los PDFs se envían como archivos para que el modelo lea texto y páginas escaneadas.
    """
    if not content:
        raise ValueError("El archivo recibido está vacío.")
    if len(content) > MAX_RECEIPT_BYTES:
        raise ValueError("El archivo supera el límite de 20 MB para análisis.")

    t0 = time.perf_counter()
    media_hash = calcular_sha256(content)
    dup_media = await buscar_duplicado_media(media_hash)

    hoy = obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    llm = _get_vision_llm()

    instrucciones = (
        "Analiza este comprobante, captura de pago o transferencia (Yape, Plin, banco, boleta o ticket). "
        "Determina con precisión:\n"
        "- tipo: 'ingreso' si recibiste dinero (ej. 'Te yapeó', 'Recibiste', 'Abono', 'Transferencia recibida', 'Depósito a tu favor') "
        "o 'egreso' si pagaste o gastaste dinero (ej. 'Yapeaste', 'Pagaste', 'Compra', boleta/ticket/factura).\n"
        "- monto: monto total numérico positivo.\n"
        "- moneda: 'PEN', 'USD' o 'EUR' según el símbolo (S/ = PEN, $ o US$ = USD, € = EUR). Por defecto PEN.\n"
        "- categoria: una de ['Comida', 'Transporte', 'Sueldo', 'Hogar', 'Entretenimiento', 'Otros'].\n"
        "- descripcion: comercio, persona o motivo corto y claro.\n"
        f"- fecha: formato AAAA-MM-DD (si no aparece en la captura, usa {hoy}).\n"
        "- confianza: 'alta', 'media' o 'baja'."
    )
    if caption:
        instrucciones += f"\nNota o contexto adicional del usuario: {caption}"

    mime = (content_type or "image/jpeg").lower().split(";", 1)[0].strip()
    if mime == "application/pdf":
        filename_safe = Path(filename or "comprobante.pdf").name
        if not filename_safe.lower().endswith(".pdf"):
            filename_safe = "comprobante.pdf"
        b64 = base64.b64encode(content).decode("ascii")
        msg = HumanMessage(
            content=[
                {"type": "text", "text": instrucciones + "\nAnaliza todas las páginas del PDF, incluidas las escaneadas."},
                {
                    "type": "file",
                    "file": {
                        "filename": filename_safe,
                        "file_data": f"data:application/pdf;base64,{b64}",
                        "detail": "high",
                    },
                },
            ]
        )
    elif mime.startswith("image/"):
        img_mime = mime
        b64 = base64.b64encode(content).decode("ascii")
        msg = HumanMessage(
            content=[
                {"type": "text", "text": instrucciones},
                {"type": "image_url", "image_url": {"url": f"data:{img_mime};base64,{b64}", "detail": "high"}},
            ]
        )
    else:
        raise ValueError("El archivo debe ser una imagen compatible o un PDF.")

    t_llm0 = time.perf_counter()
    extracted: ExtractedTransaction = await llm.ainvoke([msg])
    llm_ms = (time.perf_counter() - t_llm0) * 1000
    total_ms = (time.perf_counter() - t0) * 1000
    logger.info(
        f"[PROFILING] Vision ({mime}, model={settings.openai_vision_model}, "
        f"{len(content)} bytes): openai={llm_ms:.0f}ms total={total_ms:.0f}ms"
    )
    moneda_orig = (extracted.moneda or "PEN").upper().strip()
    monto_orig = float(extracted.monto)
    monto_pen = monto_orig
    descripcion = extracted.descripcion.strip()

    if moneda_orig != "PEN":
        try:
            tasa = await consultar_tipo_cambio(moneda_orig, "PEN", fecha=extracted.fecha)
            monto_pen = round(monto_orig * tasa, 2)
            descripcion = f"{descripcion} [Equiv. a {moneda_orig} {monto_orig:.2f} T.C. {tasa:.4f}]".strip()
        except Exception as exc:
            logger.error(f"Error convirtiendo moneda {moneda_orig}->PEN: {exc}")

    categoria = normalizar_categoria(extracted.categoria, extracted.tipo)
    dup_soft: Optional[Dict[str, Any]] = None
    if not dup_media:
        dup_soft = await buscar_duplicado_reciente(monto_pen, extracted.tipo, extracted.fecha)

    duplicate_warning = ""
    if dup_media:
        duplicate_warning = (
            f"Posible captura duplicada: ya se registró una imagen idéntica el {dup_media.get('fecha')} "
            f"por S/ {float(dup_media.get('monto') or 0):.2f} ({dup_media.get('descripcion', '')})."
        )
    elif dup_soft:
        duplicate_warning = (
            f"Posible movimiento repetido: ya existe un {dup_soft['tipo']} el {dup_soft['fecha']} "
            f"por S/ {float(dup_soft['monto']):.2f} ({dup_soft.get('descripcion', '')})."
        )

    return {
        "monto": round(monto_pen, 2),
        "tipo": extracted.tipo,
        "categoria": categoria,
        "descripcion": descripcion,
        "fecha": extracted.fecha,
        "moneda_original": moneda_orig,
        "monto_original": monto_orig,
        "confianza": extracted.confianza,
        "media_hash": media_hash,
        "duplicate_warning": duplicate_warning,
    }
