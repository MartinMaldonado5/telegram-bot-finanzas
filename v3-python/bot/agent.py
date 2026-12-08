from functools import lru_cache
import io
import json
import time
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from openai import AsyncOpenAI

from bot.tools import ALL_TOOLS, created_drafts_var, current_chat_id_var
from config import logger, obtener_fecha_hora_lima, settings
from database import get_db

TOOLS_BY_NAME = {t.name: t for t in ALL_TOOLS}


@lru_cache(maxsize=4)
def _build_openai_async_client(api_key: str) -> AsyncOpenAI:
    return AsyncOpenAI(api_key=api_key)


@lru_cache(maxsize=4)
def _build_chat_llm_with_tools(model: str, api_key: str):
    return ChatOpenAI(model=model, api_key=api_key, temperature=0.2).bind_tools(ALL_TOOLS)


def _get_openai_async_client() -> AsyncOpenAI:
    if not settings.openai_api_key or settings.openai_api_key.startswith("PEGA_AQUI"):
        raise ValueError("Falta OPENAI_API_KEY válida en .env")
    return _build_openai_async_client(settings.openai_api_key)


def _get_chat_llm_with_tools():
    if not settings.openai_api_key or settings.openai_api_key.startswith("PEGA_AQUI"):
        raise ValueError("Falta OPENAI_API_KEY válida en .env")
    return _build_chat_llm_with_tools(settings.openai_model, settings.openai_api_key)


async def guardar_mensaje_historial(chat_id: int, role: str, text: str) -> None:
    if not text:
        return
    now_iso = obtener_fecha_hora_lima().isoformat()
    async with get_db() as db:
        await db.execute(
            "INSERT INTO chat_history (chat_id, role, text, created_at) VALUES (?, ?, ?, ?)",
            (chat_id, role, text, now_iso),
        )
        # Mantener un historial acotado y rápido (últimos 40 mensajes por chat)
        await db.execute(
            """
            DELETE FROM chat_history
            WHERE chat_id = ? AND id NOT IN (
                SELECT id FROM chat_history WHERE chat_id = ? ORDER BY id DESC LIMIT 40
            )
            """,
            (chat_id, chat_id),
        )
        await db.commit()


async def obtener_historial_reciente(chat_id: int, limite: int = 8) -> List[Dict[str, str]]:
    async with get_db() as db:
        cur = await db.execute(
            "SELECT role, text FROM chat_history WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
            (chat_id, limite),
        )
        rows = await cur.fetchall()
    return [{"role": r["role"], "text": r["text"]} for r in reversed(rows)]


async def transcribir_audio_openai(audio_bytes: bytes, mime_type: str = "audio/ogg") -> str:
    """Transcribe notas de voz de Telegram usando OpenAI Audio Transcriptions."""
    client = _get_openai_async_client()
    ext = "ogg" if "ogg" in mime_type else "mp3"
    bio = io.BytesIO(audio_bytes)
    bio.name = f"voice.{ext}"
    result = await client.audio.transcriptions.create(
        model=settings.openai_transcribe_model,
        file=bio,
        language="es",
    )
    return (getattr(result, "text", "") or "").strip()


def _construir_system_prompt() -> str:
    hoy = obtener_fecha_hora_lima()
    dias_es = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
    fecha_str = hoy.strftime("%Y-%m-%d")
    dia_nombre = dias_es[hoy.weekday()]
    return (
        f"Eres el asistente financiero personal de {settings.user_display_name} en Telegram.\n"
        f"Fecha actual en Lima (UTC-5): {dia_nombre} {fecha_str}.\n\n"
        "REGLAS PRINCIPALES:\n"
        "1. Responde directo, claro y conciso en español (sin saludos repetitivos si ya hay historial).\n"
        "2. Para gastos, compras o ingresos (en Soles PEN por defecto, o USD/EUR), llama a `proponer_transaccion`. "
        "Si falta el monto, pídelo brevemente sin inventar valores.\n"
        "3. `proponer_transaccion` crea una vista previa con botones para que el usuario confirme antes de guardar; "
        "NO digas que ya quedó guardado definitivamente hasta que pulse Confirmar.\n"
        "4. Deudas entre personas ('le debo a X', 'X me debe') -> `registrar_deuda` / `listar_deudas`.\n"
        "5. Recordatorios de pagos futuros a servicios -> `registrar_recordatorio` / `listar_recordatorios`.\n"
        "6. Consultas de saldo, movimientos, máximos o búsquedas -> usa las herramientas de consulta."
    )


async def ejecutar_agente_texto(
    chat_id: int,
    texto_usuario: str,
    llm_override: Any = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """
    Ejecuta un único agente LangChain + OpenAI con tool calling directo (1–2 llamadas máx.).
    Retorna (texto_respuesta, borradores_creados).
    """
    t0 = time.perf_counter()
    llm_with_tools = llm_override.bind_tools(ALL_TOOLS) if llm_override is not None else _get_chat_llm_with_tools()

    historial = await obtener_historial_reciente(chat_id, limite=8)
    messages: List[Any] = [SystemMessage(content=_construir_system_prompt())]
    for h in historial:
        if h["role"] == "user":
            messages.append(HumanMessage(content=h["text"]))
        else:
            messages.append(AIMessage(content=h["text"]))
    messages.append(HumanMessage(content=texto_usuario))

    token_chat = current_chat_id_var.set(chat_id)
    drafts: List[Dict[str, Any]] = []
    token_drafts = created_drafts_var.set(drafts)

    final_text = ""
    try:
        for _ in range(5):
            ai_msg: AIMessage = await llm_with_tools.ainvoke(messages)
            messages.append(ai_msg)
            tool_calls = getattr(ai_msg, "tool_calls", None) or []
            if not tool_calls:
                final_text = ai_msg.content if isinstance(ai_msg.content, str) else str(ai_msg.content)
                break

            for tc in tool_calls:
                name = tc.get("name", "")
                args = tc.get("args", {}) or {}
                call_id = tc.get("id", name)
                tool_fn = TOOLS_BY_NAME.get(name)
                if not tool_fn:
                    result_str = f"Herramienta desconocida: {name}"
                else:
                    try:
                        res = await tool_fn.ainvoke(args)
                        result_str = res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)
                    except Exception as exc:
                        logger.error(f"Error ejecutando herramienta {name}: {exc}", exc_info=True)
                        result_str = f"Error en {name}: {exc}"
                messages.append(ToolMessage(content=result_str, tool_call_id=call_id))
        else:
            final_text = "No logré completar la consulta en el límite de pasos."
    finally:
        current_chat_id_var.reset(token_chat)
        created_drafts_var.reset(token_drafts)
        total_ms = (time.perf_counter() - t0) * 1000
        logger.info(f"[PROFILING] Agente texto: total={total_ms:.0f}ms drafts={len(drafts)}")

    return final_text.strip(), drafts
