import base64
from functools import lru_cache
import io
import time
from typing import Any, Dict, Optional

from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI
from pypdf import PdfReader

from config import logger, obtener_fecha_hora_lima, settings
from models import ExtractedTransaction
from services.currency import consultar_tipo_cambio
from services.ledger import (
    buscar_duplicado_media,
    buscar_duplicado_reciente,
    calcular_sha256,
    normalizar_categoria,
)


@lru_cache(maxsize=4)
def _build_vision_structured_llm(model: str, api_key: str):
    llm = ChatOpenAI(model=model, api_key=api_key, temperature=0.1)
    return llm.with_structured_output(ExtractedTransaction)


def _get_vision_llm():
    if not settings.openai_api_key or settings.openai_api_key.startswith("PEGA_AQUI"):
        raise ValueError("OPENAI_API_KEY no está configurada en .env")
    return _build_vision_structured_llm(settings.openai_model, settings.openai_api_key)


def extraer_texto_pdf(pdf_bytes: bytes) -> str:
    """Extrae texto legible de un PDF local usando pypdf."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    chunks = []
    for page in reader.pages[:5]:
        txt = page.extract_text() or ""
        if txt.strip():
            chunks.append(txt.strip())
    return "\n\n".join(chunks).strip()


async def analizar_recibo_con_ia(
    content: bytes,
    content_type: str = "image/jpeg",
    caption: str = "",
) -> Dict[str, Any]:
    """
    Analiza una captura o boleta (imagen o PDF) con OpenAI + LangChain.
    Detecta si es 'ingreso' o 'egreso', normaliza la moneda a PEN y advierte duplicados.
    """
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

    mime = (content_type or "image/jpeg").lower()
    if mime == "application/pdf":
        texto_pdf = extraer_texto_pdf(content)
        if not texto_pdf:
            raise ValueError("El PDF no contiene texto legible para extraer (puede ser un PDF escaneado sin OCR).")
        msg = HumanMessage(content=f"{instrucciones}\n\nCONTENIDO DEL PDF:\n{texto_pdf[:12000]}")
    else:
        b64 = base64.b64encode(content).decode("ascii")
        img_mime = mime if mime.startswith("image/") else "image/jpeg"
        msg = HumanMessage(
            content=[
                {"type": "text", "text": instrucciones},
                {"type": "image_url", "image_url": {"url": f"data:{img_mime};base64,{b64}"}},
            ]
        )

    t_llm0 = time.perf_counter()
    extracted: ExtractedTransaction = await llm.ainvoke([msg])
    llm_ms = (time.perf_counter() - t_llm0) * 1000
    total_ms = (time.perf_counter() - t0) * 1000
    logger.info(f"[PROFILING] Vision ({mime}, {len(content)} bytes): openai={llm_ms:.0f}ms total={total_ms:.0f}ms")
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
