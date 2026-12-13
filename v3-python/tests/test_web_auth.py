import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from config import settings
from main import app
from services.web_auth import hash_password


def test_web_auth_disabled_in_local_mode():
    with TestClient(app) as client:
        me = client.get("/auth/me")
        assert me.status_code == 200
        assert me.json()["auth_enabled"] is False
        assert me.json()["authenticated"] is True

        res = client.get("/resumen")
        assert res.status_code == 200


def test_web_auth_enabled_protects_api_and_websocket(monkeypatch: pytest.MonkeyPatch):
    pwd_hash = hash_password("123-123-123")
    monkeypatch.setattr(settings, "web_auth_username", "martin")
    monkeypatch.setattr(settings, "web_auth_password_hash", pwd_hash)
    monkeypatch.setattr(settings, "web_auth_secret", "test_secret_key_for_hmac")

    with TestClient(app) as client:
        # Health endpoint sigue abierto para Docker healthcheck
        assert client.get("/health").status_code == 200

        # Página raíz siempre carga para mostrar el login web
        root = client.get("/")
        assert root.status_code == 200
        assert "web-login-form" in root.text

        me = client.get("/auth/me")
        assert me.status_code == 200
        assert me.json() == {"auth_enabled": True, "authenticated": False, "username": None}

        # Endpoints protegidos devuelven 401 sin sesión
        assert client.get("/resumen").status_code == 401
        assert client.get("/transacciones").status_code == 401
        assert client.get("/transacciones/eliminadas").status_code == 401
        assert client.get("/deudas").status_code == 401
        assert client.get("/recordatorios").status_code == 401

        # WebSocket rechaza sin cookie
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws"):
                pass

        # Credenciales incorrectas -> 401
        bad = client.post("/auth/login", json={"username": "martin", "password": "wrong"})
        assert bad.status_code == 401

        # Login válido -> setea cookie HttpOnly y habilita API + WebSocket
        ok = client.post("/auth/login", json={"username": "martin", "password": "123-123-123", "remember": True})
        assert ok.status_code == 200
        assert ok.json() == {"ok": True, "username": "martin"}

        me2 = client.get("/auth/me")
        assert me2.json() == {"auth_enabled": True, "authenticated": True, "username": "martin"}
        assert client.get("/resumen").status_code == 200

        with client.websocket_connect("/ws") as ws:
            assert ws is not None

        # Logout revoca sesión
        out = client.post("/auth/logout")
        assert out.status_code == 200
        assert client.get("/resumen").status_code == 401
