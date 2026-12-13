from datetime import date, timedelta
import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from bot import telegram_client
from bot.agent import ejecutar_agente_texto
from bot.tools import (
    created_drafts_var,
    current_chat_id_var,
    current_source_message_id_var,
    proponer_suscripcion,
    suppress_agent_reply_var,
)
from config import obtener_fecha_hora_lima
from database import get_db
from main import app
from services.scheduler import verificar_y_enviar_recordatorios
from services.subscriptions import (
    SubscriptionError,
    crear_suscripcion,
    listar_suscripciones,
    marcar_suscripcion_pagada,
    siguiente_fecha_cobro,
)
from services.ledger import listar_transacciones_db


def _subscription_payload(**changes):
    payload = {
        "service_name": "Netflix",
        "plan_name": "Estándar",
        "amount": 39.90,
        "currency": "PEN",
        "billing_interval": 1,
        "billing_unit": "month",
        "start_date": "2026-01-31",
        "next_due": "2026-01-31",
        "category": "Entretenimiento",
        "reminder_days_before": 3,
        "notes": "Cuenta personal",
    }
    payload.update(changes)
    return payload


def test_subscription_recurrence_keeps_month_end_anchor():
    february = siguiente_fecha_cobro("2026-01-31", 1, "month", 31, True)
    march = siguiente_fecha_cobro(february, 1, "month", 31, True)
    assert february.isoformat() == "2026-02-28"
    assert march.isoformat() == "2026-03-31"

    leap_day = siguiente_fecha_cobro("2024-02-29", 1, "year", 29, True)
    next_leap_day = siguiente_fecha_cobro(leap_day, 3, "year", 29, True)
    assert leap_day.isoformat() == "2025-02-28"
    assert next_leap_day.isoformat() == "2028-02-29"


@pytest.mark.asyncio
async def test_mark_subscription_paid_creates_one_linked_expense_and_advances_cycle():
    subscription = await crear_suscripcion(_subscription_payload())
    cycle = subscription["next_due"]

    first = await marcar_suscripcion_pagada(
        subscription["id"], amount=42.50, paid_date="2026-01-31",
        cycle_due_date=cycle, source_message_id="telegram-payment-1",
    )
    retry = await marcar_suscripcion_pagada(
        subscription["id"], amount=42.50, paid_date="2026-01-31",
        source_message_id="telegram-payment-1",
    )

    assert first["status"] == "paid"
    assert first["transaction"]["tipo"] == "egreso"
    assert first["transaction"]["monto"] == pytest.approx(42.50)
    assert first["transaction"]["fecha"] == "2026-01-31"
    assert retry["status"] == "already_paid"
    assert retry["transaction"]["id"] == first["transaction"]["id"]
    assert len(await listar_transacciones_db()) == 1

    updated = (await listar_suscripciones())[0]
    assert updated["next_due"] == "2026-02-28"
    async with get_db() as db:
        cur = await db.execute("SELECT COUNT(*) AS count FROM subscription_payments")
        assert (await cur.fetchone())["count"] == 1


@pytest.mark.asyncio
async def test_paused_subscription_cannot_create_payment():
    subscription = await crear_suscripcion(_subscription_payload())
    from services.subscriptions import cambiar_estado_suscripcion

    await cambiar_estado_suscripcion(subscription["id"], "paused")
    with pytest.raises(SubscriptionError, match="activa"):
        await marcar_suscripcion_pagada(subscription["id"])
    assert await listar_transacciones_db() == []


def test_subscription_api_crud_payment_auth_and_summary():
    with TestClient(app) as client:
        payload = _subscription_payload(next_due=obtener_fecha_hora_lima().date().isoformat())
        created = client.post("/suscripciones", json=payload)
        assert created.status_code == 201, created.text
        subscription = created.json()
        assert subscription["status"] == "active"

        summary = client.get("/suscripciones/resumen")
        assert summary.status_code == 200
        assert summary.json()["active_count"] == 1
        assert summary.json()["monthly_totals"]["PEN"] == pytest.approx(39.90)

        paused = client.patch(
            f"/suscripciones/{subscription['id']}/estado", json={"status": "paused"}
        )
        assert paused.status_code == 200
        blocked_payment = client.post(
            f"/suscripciones/{subscription['id']}/pagar", json={}
        )
        assert blocked_payment.status_code == 409

        resumed = client.patch(
            f"/suscripciones/{subscription['id']}/estado", json={"status": "active"}
        )
        assert resumed.status_code == 200
        paid = client.post(
            f"/suscripciones/{subscription['id']}/pagar",
            json={"cycle_due_date": subscription["next_due"]},
        )
        assert paid.status_code == 200, paid.text
        assert paid.json()["status"] == "paid"

        retry = client.post(
            f"/suscripciones/{subscription['id']}/pagar",
            json={"cycle_due_date": subscription["next_due"]},
        )
        assert retry.status_code == 200
        assert retry.json()["status"] == "already_paid"
        assert len(client.get("/transacciones").json()) == 1


def test_subscription_payment_can_be_archived_without_breaking_its_link_or_summary():
    with TestClient(app) as client:
        created = client.post("/suscripciones", json=_subscription_payload())
        assert created.status_code == 201, created.text
        subscription = created.json()
        paid = client.post(
            f"/suscripciones/{subscription['id']}/pagar",
            json={"cycle_due_date": subscription["next_due"]},
        )
        assert paid.status_code == 200, paid.text
        transaction_id = paid.json()["transaction"]["id"]
        assert client.get("/resumen").json()["total_egresos"] == pytest.approx(39.90)

        archived = client.delete(f"/transacciones/{transaction_id}")
        assert archived.status_code == 200, archived.text
        assert archived.json()["resultado"] == "archived"
        repeated_delete = client.delete(f"/transacciones/{transaction_id}")
        assert repeated_delete.status_code == 200
        assert repeated_delete.json()["resultado"] == "already_archived"
        assert client.get("/transacciones").json() == []
        assert client.get("/resumen").json()["total_egresos"] == pytest.approx(0)

        trash = client.get("/transacciones/eliminadas")
        assert trash.status_code == 200
        assert len(trash.json()) == 1
        assert trash.json()[0]["id"] == transaction_id
        assert "Suscripción Netflix" in client.get(
            f"/suscripciones/{subscription['id']}/pagos"
        ).json()[0]["descripcion"]
        exported = client.get("/transacciones/exportar?formato=csv").content.decode("utf-8-sig")
        assert "Suscripción Netflix" not in exported

        restored = client.post(f"/transacciones/eliminadas/{transaction_id}/restaurar")
        assert restored.status_code == 200, restored.text
        assert restored.json()["resultado"] == "restaurado"
        assert len(client.get("/transacciones").json()) == 1
        assert client.get("/resumen").json()["total_egresos"] == pytest.approx(39.90)
        assert client.get("/transacciones/eliminadas").json() == []


@pytest.mark.asyncio
async def test_telegram_subscription_preview_confirm_and_payment_callback(monkeypatch: pytest.MonkeyPatch):
    chat_id = 456789
    drafts = []
    chat_token = current_chat_id_var.set(chat_id)
    drafts_token = created_drafts_var.set(drafts)
    try:
        result = await proponer_suscripcion.ainvoke(
            {
                "service_name": "Spotify",
                "amount": 21.90,
                "currency": "PEN",
                "billing_unit": "month",
                "billing_interval": 1,
                "next_due": "2026-12-31",
            }
        )
    finally:
        current_chat_id_var.reset(chat_token)
        created_drafts_var.reset(drafts_token)
    assert json.loads(result)["estado"] == "vista_previa_suscripcion"
    draft_id = drafts[0]["id"]

    async def fake_answer(*_args, **_kwargs):
        return None

    async def fake_edit(*_args, **_kwargs):
        return None

    monkeypatch.setattr(telegram_client, "responder_callback", fake_answer)
    monkeypatch.setattr(telegram_client, "editar_mensaje_telegram", fake_edit)
    confirmed = await telegram_client.manejar_callback_query(
        {
            "id": "sub-create-confirm",
            "data": f"sub:create:confirm:{draft_id}",
            "message": {"chat": {"id": chat_id}, "message_id": 1},
        }
    )
    assert confirmed["status"] == "confirmed"

    subscriptions = await listar_suscripciones()
    subscription = next(item for item in subscriptions if item["service_name"] == "Spotify")
    paid = await telegram_client.manejar_callback_query(
        {
            "id": "sub-paid",
            "data": f"sub:paid:{subscription['id']}:{subscription['next_due']}",
            "message": {"chat": {"id": chat_id}, "message_id": 2},
        }
    )
    assert paid["status"] == "paid"
    assert len(await listar_transacciones_db()) == 1


@pytest.mark.asyncio
async def test_subscription_reminder_sends_paid_button_once():
    from bot.telegram_client import verificar_autorizacion_chat

    chat_id = 987654
    await verificar_autorizacion_chat(chat_id)
    due = (obtener_fecha_hora_lima().date() + timedelta(days=2)).isoformat()
    await crear_suscripcion(_subscription_payload(next_due=due, service_name="iCloud"))
    sent = []

    async def fake_send(_chat_id, text, reply_markup=None):
        sent.append((text, reply_markup))
        return {"message_id": len(sent)}

    first = await verificar_y_enviar_recordatorios(fake_send)
    second = await verificar_y_enviar_recordatorios(fake_send)
    assert first == 1
    assert second == 0
    assert "iCloud" in sent[0][0]
    callback_data = sent[0][1]["inline_keyboard"][0][0]["callback_data"]
    assert callback_data.startswith("sub:paid:")


@pytest.mark.asyncio
async def test_duplicate_subscription_tool_calls_in_one_message_update_one_preview():
    class DuplicateProposalModel:
        def __init__(self):
            self.calls = 0

        def bind_tools(self, _tools):
            return self

        async def ainvoke(self, _messages):
            self.calls += 1
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "subscription-call-1",
                        "name": "proponer_suscripcion",
                        "args": {
                            "service_name": "Google Gemini",
                            "plan_name": "Google Gemini AI Pro",
                            "amount": 37.50,
                            "currency": "PEN",
                            "billing_unit": "month",
                            "billing_interval": 1,
                            "next_due": "2026-12-09",
                            "reminder_days_before": 3,
                        },
                    },
                    {
                        "id": "subscription-call-2",
                        "name": "proponer_suscripcion",
                        "args": {
                            "service_name": "Google Gemini",
                            "plan_name": "Google Gemini AI Pro",
                            "amount": 37.50,
                            "currency": "PEN",
                            "billing_unit": "month",
                            "billing_interval": 1,
                            "next_due": "2026-12-09",
                            "reminder_days_before": 7,
                        },
                    },
                ],
            )

    model = DuplicateProposalModel()
    reply, drafts = await ejecutar_agente_texto(
        chat_id=123456,
        texto_usuario="registra mi suscripción a Gemini",
        llm_override=model,
        source_message_id="telegram-message-909",
    )
    assert model.calls == 1
    assert "vista previa" in reply.lower()
    assert len(drafts) == 1
    assert drafts[0]["payload"]["reminder_days_before"] == 7

    async with get_db() as db:
        cur = await db.execute(
            "SELECT COUNT(*) AS count FROM pending_actions WHERE action_type = 'subscription_create'"
        )
        assert (await cur.fetchone())["count"] == 1


@pytest.mark.asyncio
async def test_replayed_telegram_message_does_not_create_or_send_another_preview():
    suppress_state = [False]
    suppress_token = suppress_agent_reply_var.set(suppress_state)

    class OneProposalModel:
        calls = 0

        def bind_tools(self, _tools):
            return self

        async def ainvoke(self, _messages):
            self.calls += 1
            return AIMessage(
                content="",
                tool_calls=[{
                    "id": f"call-{self.calls}",
                    "name": "proponer_suscripcion",
                    "args": {
                        "service_name": "Spotify",
                        "amount": 19.90,
                        "next_due": "2026-12-20",
                        "billing_unit": "month",
                        "reminder_days_before": 4,
                    },
                }],
            )

    try:
        first_model = OneProposalModel()
        _, first_drafts = await ejecutar_agente_texto(
            123456, "agrega Spotify", llm_override=first_model,
            source_message_id="telegram-message-replay",
        )
        assert first_model.calls == 1
        assert len(first_drafts) == 1
        first_draft_id = first_drafts[0]["id"]
        async with get_db() as db:
            cur = await db.execute(
                "SELECT source_message_id FROM pending_actions WHERE id = ?", (first_draft_id,)
            )
            assert (await cur.fetchone())["source_message_id"] == "telegram-message-replay"
        replay_model = OneProposalModel()
        _, replay_drafts = await ejecutar_agente_texto(
            123456, "agrega Spotify", llm_override=replay_model,
            source_message_id="telegram-message-replay",
        )
        assert replay_model.calls == 1
        assert replay_drafts == []
        assert suppress_state[0] is True
    finally:
        suppress_agent_reply_var.reset(suppress_token)

    async with get_db() as db:
        cur = await db.execute(
            "SELECT COUNT(*) AS count FROM pending_actions WHERE action_type = 'subscription_create'"
        )
        assert (await cur.fetchone())["count"] == 1
