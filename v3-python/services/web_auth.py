import base64
from collections import defaultdict, deque
import hashlib
import hmac
import json
import secrets
import time
from typing import Deque, Dict, Optional

from fastapi import HTTPException, Request, WebSocket

from config import logger, settings

SESSION_COOKIE_NAME = "finanzas_session"
PBKDF2_ITERATIONS = 200_000
LOGIN_RATE_LIMIT_ATTEMPTS = 5
LOGIN_RATE_LIMIT_WINDOW_SECONDS = 60
_SECRET_WARNING_LOGGED = False


class LoginRateLimiter:
    """Limitador en memoria por ventana deslizante para proteger /auth/login contra fuerza bruta."""

    def __init__(self, max_attempts: int = LOGIN_RATE_LIMIT_ATTEMPTS, window_seconds: int = LOGIN_RATE_LIMIT_WINDOW_SECONDS) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._failures: Dict[str, Deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> Deque[float]:
        bucket = self._failures[key]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            self._failures.pop(key, None)
        return bucket

    def is_blocked(self, keys: list[str]) -> int:
        now = time.monotonic()
        retry_after = 0
        for key in keys:
            bucket = self._prune(key, now)
            if len(bucket) >= self.max_attempts:
                remaining = int(self.window_seconds - (now - bucket[0])) + 1
                retry_after = max(retry_after, max(1, remaining))
        return retry_after

    def record_failure(self, keys: list[str]) -> None:
        now = time.monotonic()
        for key in keys:
            bucket = self._failures[key]
            cutoff = now - self.window_seconds
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            bucket.append(now)

    def reset(self, keys: list[str]) -> None:
        for key in keys:
            self._failures.pop(key, None)

    def clear(self) -> None:
        self._failures.clear()


login_rate_limiter = LoginRateLimiter()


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
    global _SECRET_WARNING_LOGGED
    raw = settings.web_auth_secret
    if not raw:
        if is_web_auth_enabled() and not _SECRET_WARNING_LOGGED:
            _SECRET_WARNING_LOGGED = True
            logger.warning(
                "WEB_AUTH_SECRET no está configurado; define un secreto aleatorio propio en .env para firmar sesiones web."
            )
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
