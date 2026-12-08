import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Optional

from fastapi import HTTPException, Request, WebSocket

from config import settings

SESSION_COOKIE_NAME = "finanzas_session"
PBKDF2_ITERATIONS = 200_000


def hash_password(password: str, salt_hex: Optional[str] = None) -> str:
    """Genera un hash PBKDF2-HMAC-SHA256 con salt aleatorio."""
    salt = salt_hex or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verifica una contraseña contra un hash PBKDF2-HMAC-SHA256 en tiempo constante."""
    try:
        scheme, salt, expected_hex = stored_hash.split("$", 2)
        if scheme != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            PBKDF2_ITERATIONS,
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def is_web_auth_enabled() -> bool:
    return bool(settings.web_auth_username and settings.web_auth_password_hash)


def _get_signing_key() -> bytes:
    raw = settings.web_auth_secret
    if not raw:
        raw = f"{settings.web_auth_username}:{settings.web_auth_password_hash}:{settings.telegram_bot_token}"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def create_session_token(username: str, ttl_seconds: int = 86400) -> str:
    payload = {"u": username, "exp": int(time.time()) + ttl_seconds}
    payload_b64 = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
    sig = hmac.new(_get_signing_key(), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_session_token(token: Optional[str]) -> Optional[str]:
    if not token or "." not in token:
        return None
    try:
        payload_b64, sig = token.rsplit(".", 1)
        expected_sig = hmac.new(_get_signing_key(), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        username = data.get("u")
        if username != settings.web_auth_username:
            return None
        return username
    except Exception:
        return None


def require_web_auth(request: Request) -> Optional[str]:
    if not is_web_auth_enabled():
        return settings.user_display_name
    token = request.cookies.get(SESSION_COOKIE_NAME)
    username = verify_session_token(token)
    if not username:
        raise HTTPException(status_code=401, detail="Sesión requerida. Inicia sesión en el panel web.")
    return username


def is_websocket_authenticated(websocket: WebSocket) -> bool:
    if not is_web_auth_enabled():
        return True
    token = websocket.cookies.get(SESSION_COOKIE_NAME)
    return verify_session_token(token) is not None
