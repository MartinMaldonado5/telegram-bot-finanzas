import json
import pytest

from bot import telegram_client
from bot.tools import crear_borrador_transaccion
from services.ledger import listar_transacciones_db


@pytest.mark.asyncio
async def test_preview_toggle_category_and_confirm_flow(monkeypatch: pytest.MonkeyPatch):
    edited_messages = []

    async def fake_answer(_cb_id, _text=""):
        return None

    async def fake_edit_msg(chat_id, message_id, text, reply_markup=None):
        edited_messages.append({"chat_id": chat_id, "message_id": message_id, "text": text, "reply_markup": reply_markup})

    monkeypatch.setattr(telegram_client, "responder_callback", fake_answer)
    monkeypatch.setattr(telegram_client, "editar_mensaje_telegram", fake_edit_msg)

    chat_id = 123456789
    draft = await crear_borrador_transaccion(
        chat_id=chat_id,
        monto=75.0,
        tipo="egreso",
        categoria="Otros",
        descripcion="Yape de prueba",
        fecha="2026-12-08",
        media_hash="hash_abc_123",
    )
    draft_id = draft["id"]

    # Todavía NO debe estar guardado en transactions
    assert await listar_transacciones_db() == []

    # 1. Cambiar de egreso -> ingreso
    res_toggle = await telegram_client.manejar_callback_query(
        {
            "id": "cb1",
            "data": f"cb:toggle:{draft_id}",
            "message": {"chat": {"id": chat_id}, "message_id": 10},
        }
    )
    assert res_toggle["status"] == "toggled"

    # 2. Cambiar categoría -> Sueldo
    res_cat = await telegram_client.manejar_callback_query(
        {
            "id": "cb2",
            "data": f"cb:setcat:{draft_id}:Sueldo",
            "message": {"chat": {"id": chat_id}, "message_id": 10},
        }
    )
    assert res_cat["status"] == "cat_updated"

    # 3. Confirmar registro
    res_confirm = await telegram_client.manejar_callback_query(
        {
            "id": "cb3",
            "data": f"cb:confirm:{draft_id}",
            "message": {"chat": {"id": chat_id}, "message_id": 10},
        }
    )
    assert res_confirm["status"] == "confirmed"

    txs = await listar_transacciones_db()
    assert len(txs) == 1
    assert txs[0]["tipo"] == "ingreso"
    assert txs[0]["categoria"] == "Sueldo"
    assert txs[0]["monto"] == pytest.approx(75.0)

    # 4. Reintentar confirmación no debe duplicar
    res_repeat = await telegram_client.manejar_callback_query(
        {
            "id": "cb4",
            "data": f"cb:confirm:{draft_id}",
            "message": {"chat": {"id": chat_id}, "message_id": 10},
        }
    )
    assert res_repeat["status"] == "already_processed"
    assert len(await listar_transacciones_db()) == 1


@pytest.mark.asyncio
async def test_preview_cancel_does_not_save_and_chat_auth_blocks_stranger(monkeypatch: pytest.MonkeyPatch):
    async def fake_answer(_cb_id, _text=""):
        return None

    async def fake_edit_msg(*_args, **_kwargs):
        return None

    monkeypatch.setattr(telegram_client, "responder_callback", fake_answer)
    monkeypatch.setattr(telegram_client, "editar_mensaje_telegram", fake_edit_msg)

    ok_owner, linked = await telegram_client.verificar_autorizacion_chat(1111)
    assert ok_owner is True
    assert linked is True

    ok_stranger, _ = await telegram_client.verificar_autorizacion_chat(9999)
    assert ok_stranger is False

    draft = await crear_borrador_transaccion(
        chat_id=1111,
        monto=20.0,
        tipo="egreso",
        categoria="Comida",
        descripcion="Café",
        fecha="2026-12-08",
    )

    # Otro chat no puede cancelar el borrador
    unauth = await telegram_client.manejar_callback_query(
        {
            "id": "cb_unauth",
            "data": f"cb:cancel:{draft['id']}",
            "message": {"chat": {"id": 9999}, "message_id": 20},
        }
    )
    assert unauth["status"] == "unauthorized"

    # El dueño sí puede cancelar
    cancelled = await telegram_client.manejar_callback_query(
        {
            "id": "cb_cancel",
            "data": f"cb:cancel:{draft['id']}",
            "message": {"chat": {"id": 1111}, "message_id": 20},
        }
    )
    assert cancelled["status"] == "cancelled"
    assert await listar_transacciones_db() == []
