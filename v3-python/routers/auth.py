import hmac
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from config import settings
from services.web_auth import (
    SESSION_COOKIE_NAME,
    create_session_token,
    is_web_auth_enabled,
    login_rate_limiter,
    verify_password,
    verify_session_token,
)

router = APIRouter(prefix="/auth", tags=["Autenticación Web"])


class LoginRequest(BaseModel):
    username: str
    password: str
    remember: bool = True


@router.get("/me")
async def auth_status(request: Request):
    enabled = is_web_auth_enabled()
    if not enabled:
        return {
            "auth_enabled": False,
            "authenticated": True,
            "username": settings.user_display_name,
        }
    token = request.cookies.get(SESSION_COOKIE_NAME)
    username: Optional[str] = verify_session_token(token)
    return {
        "auth_enabled": True,
        "authenticated": username is not None,
        "username": username,
    }


def _login_rate_keys(request: Request, username: str) -> list[str]:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    client_ip = forwarded or (request.client.host if request.client else "unknown")
    return [f"ip:{client_ip}", f"user:{username.strip().lower()}"]


@router.post("/login")
async def login(body: LoginRequest, request: Request, response: Response):
    if not is_web_auth_enabled():
        return {"ok": True, "username": settings.user_display_name}

    rate_keys = _login_rate_keys(request, body.username)
    retry_after = login_rate_limiter.is_blocked(rate_keys)
    if retry_after > 0:
        raise HTTPException(
            status_code=429,
            detail="Demasiados intentos fallidos. Espera un minuto antes de volver a intentar.",
            headers={"Retry-After": str(retry_after)},
        )

    user_ok = hmac.compare_digest(body.username.strip(), settings.web_auth_username)
    pass_ok = verify_password(body.password, settings.web_auth_password_hash)
    if not (user_ok and pass_ok):
        login_rate_limiter.record_failure(rate_keys)
        raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos.")

    login_rate_limiter.reset(rate_keys)
    ttl = 7 * 86400 if body.remember else 86400
    token = create_session_token(settings.web_auth_username, ttl_seconds=ttl)
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=ttl if body.remember else None,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return {"ok": True, "username": settings.web_auth_username}


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}
