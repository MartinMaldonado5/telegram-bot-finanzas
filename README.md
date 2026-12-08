# Telegram Bot de Finanzas Personales (Local · Multi-versión)

Bot de Telegram y Panel Web en tiempo real para registrar ingresos, egresos, deudas y recordatorios de forma **100% local** (sin Firebase ni Google Cloud).

## Estructura del proyecto
- `v3-python/` — **Versión principal** en Python (FastAPI + SQLite + LangChain + OpenAI API + Telegram Long Polling + Panel WebSocket).
- `v1-go/` — Espacio reservado para versión experimental en Go.
- `v2-rust/` — Espacio reservado para versión experimental en Rust.
- `.env` — Variables de entorno locales (copiar desde `.env.example`, ignorado por Git).

## Qué incluye `v3-python/`
- **Base de datos SQLite local** (`v3-python/data/finanzas.db`), sin dependencia de Firestore ni Firebase Auth.
- **Motor IA optimizado con LangChain + OpenAI API**: un único agente directo con *tool calling*, visión multimodal (detecta **ingreso o egreso** en capturas de Yape, Plin, bancos, boletas y PDFs) y transcripción de notas de voz.
- **Vista previa con botones inline en Telegram**: antes de guardar un movimiento en SQLite, puedes pulsar `Confirmar`, `Cambiar Ingreso/Egreso`, `Categoría` o `Cancelar`.
- **Detección de duplicados**: verifica hash SHA-256 de capturas/PDFs y coincidencias recientes por monto/fecha.
- **Recordatorios automáticos**: notifica por Telegram cuando llega la fecha programada.
- **Panel Web en tiempo real (`/`)**: actualizado vía WebSocket (`/ws`), con gráficos ApexCharts, filtros y exportación **CSV / Excel (`.xlsx`)**.

## Arranque rápido en local (`v3-python`)

1. Copia `.env.example` a `.env` en la raíz del proyecto y completa:
   - `TELEGRAM_BOT_TOKEN`
   - `OPENAI_API_KEY`
   - *(Opcional)* `TELEGRAM_ALLOWED_CHAT_ID` (si lo dejas vacío, el primer `/start` en Telegram quedará autorizado automáticamente).
2. Instala dependencias (o usa el entorno virtual `v3-python/.venv`):
   ```powershell
   cd v3-python
   python -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   ```
3. Inicia la aplicación (levanta el panel web y el polling de Telegram juntos):
   ```powershell
   .\.venv\Scripts\uvicorn main:app --host 127.0.0.1 --port 8000
   ```
4. Abre `http://127.0.0.1:8000` en tu navegador y escribe `/start` a tu bot en Telegram.

> **Nota sobre versiones paralelas:** Telegram no permite dos procesos haciendo *polling* simultáneo con el mismo `TELEGRAM_BOT_TOKEN` (`409 Conflict`). Detén una versión antes de arrancar otra, o usa un token distinto para pruebas.
