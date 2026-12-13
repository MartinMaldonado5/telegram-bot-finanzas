import io
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from openpyxl import load_workbook

from bot.agent import ejecutar_agente_texto
from main import app
from services.scheduler import verificar_y_enviar_recordatorios


class _FakeBoundLLM:
    def __init__(self):
        self.calls = 0

    async def ainvoke(self, _messages):
        self.calls += 1
        if self.calls == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "tc_1",
                        "name": "proponer_transaccion",
                        "args": {
                            "monto": 32.5,
                            "tipo": "egreso",
                            "categoria": "Comida",
                            "descripcion": "Pollo a la brasa",
                        },
                    }
                ],
            )
        return AIMessage(content="Preparé la vista previa de tu gasto.")


class _FakeChatLLM:
    def bind_tools(self, _tools):
        return _FakeBoundLLM()


@pytest.mark.asyncio
async def test_langchain_agent_proposes_transaction_draft():
    reply, drafts = await ejecutar_agente_texto(
        chat_id=5555,
        texto_usuario="gasté 32.50 en pollo a la brasa",
        llm_override=_FakeChatLLM(),
    )
    assert "vista previa" in reply.lower()
    assert len(drafts) == 1
    assert drafts[0]["payload"]["monto"] == pytest.approx(32.5)
    assert drafts[0]["payload"]["categoria"] == "Comida"


@pytest.mark.asyncio
async def test_reminder_scheduler_notifies_once(monkeypatch: pytest.MonkeyPatch):
    from bot import telegram_client

    ok, _ = await telegram_client.verificar_autorizacion_chat(7777)
    assert ok is True

    with TestClient(app) as client:
        r = client.post(
            "/recordatorios",
            json={"titulo": "Pagar Internet", "fecha": "2020-01-01", "descripcion": "Movistar"},
        )
        assert r.status_code == 201

    sent = []

    async def fake_send(chat_id, text):
        sent.append((chat_id, text))
        return {"message_id": len(sent)}

    count1 = await verificar_y_enviar_recordatorios(fake_send)
    assert count1 == 1
    assert sent[0][0] == 7777
    assert "Pagar Internet" in sent[0][1]

    # No debe volver a notificar el mismo recordatorio
    count2 = await verificar_y_enviar_recordatorios(fake_send)
    assert count2 == 0


def test_api_crud_and_csv_xlsx_export():
    with TestClient(app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert "Modo Local" in home.text

        fav = client.get("/favicon.ico")
        assert fav.status_code == 200

        res_tx = client.post(
            "/transacciones",
            json={
                "monto": 250.0,
                "tipo": "ingreso",
                "categoria": "Sueldo",
                "descripcion": "Bono local",
                "fecha": "2026-12-08",
            },
        )
        assert res_tx.status_code == 201
        tx_id = res_tx.json()["id"]

        res_sum = client.get("/resumen")
        assert res_sum.status_code == 200
        assert res_sum.json()["balance_neto"] == pytest.approx(250.0)

        res_csv = client.get("/transacciones/exportar?formato=csv")
        assert res_csv.status_code == 200
        csv_text = res_csv.content.decode("utf-8-sig")
        assert "Bono local" in csv_text

        res_xlsx = client.get("/transacciones/exportar?formato=xlsx")
        assert res_xlsx.status_code == 200
        wb = load_workbook(io.BytesIO(res_xlsx.content))
        assert "Transacciones" in wb.sheetnames
        assert "Resumen" in wb.sheetnames

        res_del = client.delete(f"/transacciones/{tx_id}")
        assert res_del.status_code == 200
