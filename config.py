import os
import logging
from datetime import datetime, timezone, timedelta
import hashlib
from pydantic import BaseModel, Field

# Zona horaria de Lima, Perú (UTC-5)
TZ_LIMA = timezone(timedelta(hours=-5))

def obtener_fecha_hora_lima() -> datetime:
    return datetime.now(TZ_LIMA)

# Configurar logging estructurado para Google Cloud Run (severidades automáticas en stdout)
logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s: %(message)s"
)
logger = logging.getLogger("control-finanzas")

# Cargar variables del archivo .env si existe
if os.path.exists(".env"):
    try:
        with open(".env", "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ[k.strip()] = v.strip()
    except Exception as e:
        logger.warning(f"No se pudo cargar el archivo .env: {e}")

# Patrón de Configuración Centralizada (Pydantic Settings)
class Settings(BaseModel):
    telegram_bot_token: str = Field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", "").strip('\'" '))
    gemini_api_key: str = Field(default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip('\'" '))

    @property
    def telegram_api_url(self) -> str:
        return f"https://api.telegram.org/bot{self.telegram_bot_token}"

settings = Settings()

# Validaciones obligatorias de seguridad en el arranque
if not settings.telegram_bot_token:
    logger.critical("🚨 SEGURIDAD: Falta la variable de entorno obligatoria TELEGRAM_BOT_TOKEN. El bot no funcionará.")
if not settings.gemini_api_key:
    logger.warning("🚨 ADVERTENCIA: Falta la variable de entorno GEMINI_API_KEY. Las llamadas de IA fallarán.")

# Determinar ID de Proyecto GCP
project_id = os.getenv("GOOGLE_CLOUD_PROJECT", "proyecto1-497920")

# Token Secreto dinámico para proteger el worker
SECRET_TOKEN = hashlib.sha256(settings.telegram_bot_token.encode()).hexdigest() if settings.telegram_bot_token else "INSECURE_DEFAULT"
