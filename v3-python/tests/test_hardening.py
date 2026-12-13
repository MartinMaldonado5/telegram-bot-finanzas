import asyncio
import json
from pathlib import Path

import aiosqlite
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
import pytest

from bot import telegram_client
from bot.agent import ejecutar_agente_texto
from bot.tools import crear_borrador_transaccion
from config import settings
from database import backup_db, get_db, http_client
from main import app
from services.currency import consultar_tipo_cambio
from services.exporter import generar_csv_transacciones
from services.ledger import listar_transacciones_db
from services.web_auth import hash_password


@pytest.mark.asyncio
async def test_concurrent_confirm_callback_creates_only_one_transaction(monkeypatch: pytest.MonkeyPatch):
    async def fake_answer(_cb_id, _text=""):
        return None

    async def fake_edit_msg(*_args, **_kwargs):
        return None

    monkeypatch.setattr(telegram_client, "responder_callback", fake_answer)
    monkeypatch.setattr(telegram_client, "editar_mensaje_telegram", fake_edit_msg)

    chat_id = 445566
    draft = await crear_borrador_transaccion(
        chat_id=chat_id,
        monto=49.9,
        tipo="egreso",
        categoria="Comida",
        descripcion="Menu ejecutivo",
        fecha="2026-12-10",
    )

    cb1 = {
        "id": "race_1",
        "data": f"cb:confirm:{draft['id']}",
        "message": {"chat": {"id": chat_id}, "message_id": 100},
    }
    cb2 = {
        "id": "race_2",
        "data": f"cb:confirm:{draft['id']}",
        "message": {"chat": {"id": chat_id}, "message_id": 100},
    }
    res1, res2 = await asyncio.gather(
        telegram_client.manejar_callback_query(cb1),
        telegram_client.manejar_callback_query(cb2),
    )

    statuses = sorted([res1["status"], res2["status"]])
    assert statuses == ["already_processed", "confirmed"]
    txs = await listar_transacciones_db()
    assert len(txs) == 1
    assert txs[0]["monto"] == pytest.approx(49.9)


@pytest.mark.asyncio
async def test_replayed_transaction_message_does_not_create_duplicate_draft():
    class _TxBoundLLM:
        async def ainvoke(self, _messages):
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "tc_dup",
                        "name": "proponer_transaccion",
                        "args": {
                            "monto": 18.0,
                            "tipo": "egreso",
                            "categoria": "Transporte",
                            "descripcion": "Taxi",
                            "fecha": "2026-12-10",
                        },
                    }
                ],
            )

    class _TxChatLLM:
        def bind_tools(self, _tools):
            return _TxBoundLLM()

    _, drafts1 = await ejecutar_agente_texto(
        chat_id=8881,
        texto_usuario="gasté 18 en taxi",
        llm_override=_TxChatLLM(),
        source_message_id="msg-999",
    )
    _, drafts2 = await ejecutar_agente_texto(
        chat_id=8881,
        texto_usuario="gasté 18 en taxi",
        llm_override=_TxChatLLM(),
        source_message_id="msg-999",
    )

    assert len(drafts1) == 1
    assert len(drafts2) == 0


def test_validation_limit_bounds_and_put_currency_sync():
    with TestClient(app) as client:
        bad_tx = client.post(
            "/transacciones",
            json={"monto": 10, "tipo": "egreso", "categoria": "Comida", "fecha": "12-12-2026"},
        )
        assert bad_tx.status_code == 422

        bad_rec = client.post(
            "/recordatorios",
            json={"titulo": "Luz", "fecha": "not-a-date"},
        )
        assert bad_rec.status_code == 422

        assert client.get("/transacciones?limit=0").status_code == 422
        assert client.get("/transacciones?limit=501").status_code == 422

        created = client.post(
            "/transacciones",
            json={"monto": 50, "tipo": "egreso", "categoria": "Comida", "descripcion": "Cena", "fecha": "2026-12-10"},
        )
        assert created.status_code == 201
        tx_id = created.json()["id"]

        updated = client.put(
            f"/transacciones/{tx_id}",
            json={"monto": 75, "tipo": "egreso", "categoria": "Hogar", "descripcion": "Compra", "fecha": "2026-12-11", "moneda": "PEN"},
        )
        assert updated.status_code == 200
        assert updated.json()["monto"] == pytest.approx(75.0)


@pytest.mark.asyncio
async def test_put_transaction_updates_original_currency_fields():
    with TestClient(app) as client:
        created = client.post(
            "/transacciones",
            json={"monto": 20, "tipo": "egreso", "categoria": "Comida", "fecha": "2026-12-10", "moneda": "PEN"},
        )
        tx_id = created.json()["id"]

        res = client.put(
            f"/transacciones/{tx_id}",
            json={"monto": 35.5, "tipo": "egreso", "categoria": "Hogar", "fecha": "2026-12-11", "moneda": "PEN"},
        )
        assert res.status_code == 200

    async with get_db() as db:
        cur = await db.execute("SELECT moneda_original, monto_original FROM transactions WHERE id = ?", (tx_id,))
        row = await cur.fetchone()
    assert row["moneda_original"] == "PEN"
    assert float(row["monto_original"]) == pytest.approx(35.5)


def test_csv_formula_injection_is_neutralized():
    csv_bytes = generar_csv_transacciones(
        [
            {
                "id": "tx1",
                "fecha": "2026-12-10",
                "tipo": "egreso",
                "categoria": "Otros",
                "descripcion": "=CMD|'/C calc'!A0",
                "monto": 15.0,
                "fecha_registro": "2026-12-10T10:00:00-05:00",
            },
            {
                "id": "tx2",
                "fecha": "2026-12-10",
                "tipo": "egreso",
                "categoria": "Comida",
                "descripcion": "+SUM(A1:A2)",
                "monto": 25.0,
                "fecha_registro": "2026-12-10T11:00:00-05:00",
            },
        ]
    )
    text = csv_bytes.decode("utf-8-sig")
    assert "'=CMD" in text
    assert "'+SUM" in text


def test_auth_rate_limit_security_headers_and_origin_check(monkeypatch: pytest.MonkeyPatch):
    pwd_hash = hash_password("super-secret-pass")
    monkeypatch.setattr(settings, "web_auth_username", "martin")
    monkeypatch.setattr(settings, "web_auth_password_hash", pwd_hash)
    monkeypatch.setattr(settings, "web_auth_secret", "test_secret_rate_limit")

    with TestClient(app) as client:
        home = client.get("/")
        assert home.headers.get("X-Content-Type-Options") == "nosniff"
        assert home.headers.get("X-Frame-Options") == "DENY"
        assert "Content-Security-Policy" in home.headers

        cross_origin = client.post(
            "/auth/login",
            json={"username": "martin", "password": "wrong"},
            headers={"Origin": "https://evil.example"},
        )
        assert cross_origin.status_code == 403

        for _ in range(5):
            r = client.post("/auth/login", json={"username": "martin", "password": "wrong"})
            assert r.status_code == 401

        blocked = client.post("/auth/login", json={"username": "martin", "password": "super-secret-pass"})
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers


@pytest.mark.asyncio
async def test_long_telegram_message_is_split(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "telegram_bot_token", "123456:fake-token")
    sent_payloads = []

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"result": {"message_id": len(sent_payloads)}}

    async def fake_post(url, json=None, timeout=None):
        sent_payloads.append({"url": url, "json": json})
        return _FakeResp()

    monkeypatch.setattr(http_client, "post", fake_post)
    long_text = "\n".join(f"Linea {i}: movimiento de prueba" for i in range(300))
    assert len(long_text) > 4096

    res = await telegram_client.enviar_mensaje_telegram(1234, long_text, reply_markup={"inline_keyboard": []})
    assert res is not None
    assert len(sent_payloads) >= 2
    assert all(len(p["json"]["text"]) <= 4000 for p in sent_payloads)
    assert "reply_markup" not in sent_payloads[0]["json"]
    assert "reply_markup" in sent_payloads[-1]["json"]


@pytest.mark.asyncio
async def test_sqlite_busy_timeout_and_online_backup(tmp_path: Path):
    async with get_db() as db:
        cur = await db.execute("PRAGMA busy_timeout;")
        row = await cur.fetchone()
        assert row[0] >= 5000

    backup_path = tmp_path / "backups" / "finanzas_backup.db"
    out = await backup_db(backup_path)
    assert out.exists()

    async with aiosqlite.connect(str(out)) as conn:
        cur = await conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='transactions'")
        assert await cur.fetchone() is not None


@pytest.mark.asyncio
async def test_currency_rate_ttl_cache(monkeypatch: pytest.MonkeyPatch):
    calls = 0

    class _FakeRateResp:
        status_code = 200

        def json(self):
            return {"result": "success", "rates": {"PEN": 3.72}}

    async def fake_get(_url, timeout=None):
        nonlocal calls
        calls += 1
        return _FakeRateResp()

    monkeypatch.setattr(http_client, "get", fake_get)
    r1 = await consultar_tipo_cambio("USD", "PEN")
    r2 = await consultar_tipo_cambio("USD", "PEN")
    assert r1 == pytest.approx(3.72)
    assert r2 == pytest.approx(3.72)
    assert calls == 1
