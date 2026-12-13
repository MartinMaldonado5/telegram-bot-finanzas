# Despliegue con Docker Compose

## Requisitos

- Docker Engine y Docker Compose.
- Token de Telegram y clave de OpenAI.
- Para HTTPS, un dominio apuntado al VPS y Caddy.

## Preparar variables

Compose carga `v3-python/.env` (no el `.env` de la raíz). Crea el archivo localmente y define al menos:

```env
TELEGRAM_BOT_TOKEN=...
OPENAI_API_KEY=...
OPENAI_MODEL=gpt-4o-mini
OPENAI_VISION_MODEL=gpt-6-luna
OPENAI_TRANSCRIBE_MODEL=whisper-1
TELEGRAM_ALLOWED_CHAT_ID=...
WEB_AUTH_USERNAME=...
WEB_AUTH_PASSWORD_HASH=...
WEB_AUTH_SECRET=...
```

No subas `.env` al repositorio. Para habilitar autenticación web, configura usuario, hash PBKDF2 generado con `services.web_auth.hash_password` y un secreto aleatorio propio.

## Levantar la aplicación

Desde `v3-python/`:

```bash
docker compose up -d --build
docker compose ps
```

FastAPI se publica solo en `127.0.0.1:8001`; el healthcheck es `/health`. Los datos persisten en el volumen `./data`.

## HTTPS opcional con Caddy

1. Copia `Caddyfile.example` como `Caddyfile` y cambia el dominio por el tuyo.
2. Comprueba que DNS apunte al VPS y que los puertos 80 y 443 estén disponibles.
3. Inicia el perfil de dominio:

   ```bash
   docker compose --profile domain up -d
   ```

## Operación y respaldos

- Ejecuta una sola instancia del polling de Telegram por token.
- Haz una copia consistente de `data/finanzas.db` antes de actualizar usando `python scripts/backup_db.py` (utiliza la API online backup de SQLite compatible con WAL).
- Revisa `docker compose logs --tail=100 finanzas-bot` para diagnosticar el servicio, evitando compartir logs que puedan contener datos personales.
- Las renovaciones crean transacciones solo cuando se confirma **Ya pagué**; no se procesan cargos.
