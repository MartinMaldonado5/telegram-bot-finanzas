import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent

# Zona horaria de Lima, Perú (UTC-5)
TZ_LIMA = timezone(timedelta(hours=-5))


def obtener_fecha_hora_lima() -> datetime:
    """Retorna la fecha y hora actual en zona horaria America/Lima (UTC-5)."""
    return datetime.now(TZ_LIMA)


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
# Evitar que httpx registre URLs con el token de Telegram en logs INFO
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpx2").setLevel(logging.WARNING)
logger = logging.getLogger("finanzas-local")


def _load_env_file(env_path: Path) -> None:
    if not env_path.exists():
        return
    try:
        with env_path.open("r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                key = k.strip()
                val = v.strip().strip("'\"")
                if key and not os.environ.get(key):
                    os.environ[key] = val
    except Exception as exc:
        logger.warning(f"No se pudo cargar {env_path}: {exc}")


# Cargar .env local (v3-python/.env) o raíz (../.env)
_load_env_file(BASE_DIR / ".env")
_load_env_file(ROOT_DIR / ".env")


def _parse_optional_int(val: str) -> Optional[int]:
    val = (val or "").strip()
    if not val:
        return None
    try:
        return int(val)
    except ValueError:
        logger.warning(f"TELEGRAM_ALLOWED_CHAT_ID inválido: {val!r}")
        return None


class Settings(BaseModel):
    telegram_bot_token: str = Field(
        default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", "").strip("'\" ")
    )
    openai_api_key: str = Field(
        default_factory=lambda: os.getenv("OPENAI_API_KEY", "").strip("'\" ")
    )
    openai_model: str = Field(
        default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip("'\" ") or "gpt-4o-mini"
    )
    openai_vision_model: str = Field(
        default_factory=lambda: os.getenv("OPENAI_VISION_MODEL", "gpt-6-luna").strip("'\" ") or "gpt-6-luna"
    )
    openai_transcribe_model: str = Field(
        default_factory=lambda: os.getenv("OPENAI_TRANSCRIBE_MODEL", "whisper-1").strip("'\" ") or "whisper-1"
    )
    telegram_allowed_chat_id: Optional[int] = Field(
        default_factory=lambda: _parse_optional_int(os.getenv("TELEGRAM_ALLOWED_CHAT_ID", ""))
    )
    user_display_name: str = Field(
        default_factory=lambda: os.getenv("USER_DISPLAY_NAME", "Usuario").strip("'\" ") or "Usuario"
    )
    web_auth_username: str = Field(
        default_factory=lambda: os.getenv("WEB_AUTH_USERNAME", "").strip("'\" ")
    )
    web_auth_password_hash: str = Field(
        default_factory=lambda: os.getenv("WEB_AUTH_PASSWORD_HASH", "").strip("'\" ")
    )
    web_auth_secret: str = Field(
        default_factory=lambda: os.getenv("WEB_AUTH_SECRET", "").strip("'\" ")
    )
    db_path: Path = Field(
        default_factory=lambda: Path(
            os.getenv("FINANZAS_DB_PATH", str(BASE_DIR / "data" / "finanzas.db"))
        )
    )

    @property
    def telegram_api_url(self) -> str:
        return f"https://api.telegram.org/bot{self.telegram_bot_token}"

    @property
    def telegram_file_url(self) -> str:
        return f"https://api.telegram.org/file/bot{self.telegram_bot_token}"


settings = Settings()

if not settings.telegram_bot_token or settings.telegram_bot_token.startswith("PEGA_AQUI"):
    logger.warning("Falta TELEGRAM_BOT_TOKEN válido en .env; el polling de Telegram permanecerá desactivado.")
elif ":" not in settings.telegram_bot_token:
    logger.warning("TELEGRAM_BOT_TOKEN parece incompleto (debe incluir el prefijo numérico '<bot_id>:<token>' de @BotFather).")
if not settings.openai_api_key or settings.openai_api_key.startswith("PEGA_AQUI"):
    logger.warning("Falta OPENAI_API_KEY válido en .env; las llamadas de IA fallarán.")
