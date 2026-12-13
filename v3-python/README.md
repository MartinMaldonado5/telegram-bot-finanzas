# Finanzas Personales: Telegram y panel web

Aplicación personal de finanzas con un bot de Telegram y un panel web. La versión actual usa **FastAPI, SQLite, LangChain/OpenAI, Telegram Long Polling y WebSockets**. No depende de Firebase, Firestore, Cloud Run ni Pub/Sub.

## Funciones

- Registrar y consultar ingresos, egresos, deudas y recordatorios.
- Analizar imágenes y PDFs de Telegram con **GPT-6 Luna Vision**; analizar recibos escaneados en PDF directamente, sin OCR local. Las notas de voz usan OpenAI Transcriptions.
- Crear una vista previa de transacciones en Telegram para confirmar antes de guardarlas.
- Administrar suscripciones personales: servicio, plan, importe, moneda, frecuencia, próxima fecha, estado y avisos.
- Recibir avisos de suscripciones 3 días antes y en la fecha de cobro. **No se realizan cargos automáticos.**
- Al pulsar **Ya pagué**, registrar el pago en el historial y crear un único egreso ligado a ese ciclo.
- Archivar y restaurar movimientos desde la papelera sin romper suscripciones ni incluir los archivados en balances/reportes.
- Ver movimientos, resúmenes, deudas, recordatorios y suscripciones en el panel; exportar transacciones a CSV o Excel.

## Ejecución local

1. Crea `../.env` desde el archivo `.env.example` y configura `TELEGRAM_BOT_TOKEN`, `OPENAI_API_KEY` y `OPENAI_VISION_MODEL` (por defecto `gpt-6-luna`). Para proteger el panel, configura también `WEB_AUTH_USERNAME`, `WEB_AUTH_PASSWORD_HASH` y `WEB_AUTH_SECRET`.
2. Instala dependencias en Python 3.10 o superior:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   ```

3. Desde `v3-python/`, inicia FastAPI:

   ```powershell
   .\.venv\Scripts\uvicorn main:app --host 127.0.0.1 --port 8001
   ```

La base se crea en `v3-python/data/finanzas.db`. Usa un solo proceso de Long Polling por token de Telegram.

## Docker Compose / VPS

Compose espera `v3-python/.env`; crea ese archivo con las variables de entorno necesarias antes de iniciar los servicios. El servicio de la app escucha en el puerto 8001 y se publica solo en `127.0.0.1`; Caddy es opcional mediante el perfil `domain`. Consulta [`docs/deployment.md`](docs/deployment.md).

```bash
docker compose up -d --build
```

## Pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```
