# Bot de Finanzas Personal + Panel Web en Vivo

Aplicación de finanzas personales con **Bot de Telegram inteligente** (texto, voz, capturas Yape/Plin y PDFs con OpenAI Vision), **Panel Web PWA en tiempo real estilo iOS** y almacenamiento local privado en **SQLite WAL**.

El proyecto completo en producción corre sobre **`v1-go/` (Go 1.23)**: menor latencia de respuesta en Telegram, concurrencia real con goroutines, menor consumo de RAM (~3–10 MiB) y binario estático en Alpine Linux (~60 MB de imagen).

## Estructura del repositorio

- **`v1-go/` (Producción activa):** Servidor Go 1.23 (`chi`, `coder/websocket`, `modernc.org/sqlite`), Telegram Bot Long Polling, Scheduler de avisos, backup en caliente (`cmd/backup`), Dockerfile + Compose + Caddyfile y Panel Web PWA (`templates/` + `static/`).
- **`v2-rust/` (Implementación de referencia/benchmark en Rust):** Versión comparativa escrita en Axum + SQLite (`tokio`).
- **`v3-python/` (Implementación histórica/referencia en Python):** Versión original en FastAPI + LangChain.
- **`benchmarks/`:** Suite de contrato y pruebas comparativas reproducibles de los 3 lenguajes (`contract_suite.py`, `bench_runner.py`).

## Funciones principales

- **Telegram Bot con vista previa interactiva:** Envía texto, notas de voz o comprobantes (imagen/PDF) con detección de duplicados, indicador *"escribiendo..."* en vivo y confirmación por botones antes de guardar.
- **Panel Web PWA adaptable (iOS / Android / macOS / Windows / Linux):** Barra inferior flotante tipo iPhone, barra lateral en escritorio, hoja rápida (`+`), filtros por periodo, gráficas interactivas (ApexCharts), exportación CSV/XLSX, papelera restaurable y sincronización instantánea por WebSocket.
- **Deudas, Recordatorios y Suscripciones:** Seguimiento de cuotas periódicas con anclaje de fechas (fin de mes / bisiestos), proyección mensual/anual y registro idempotente «Ya pagué».
- **Seguridad:** Auth web opcional PBKDF2-SHA256 + cookie `HttpOnly` firmada con HMAC, rate limiting contra fuerza bruta, protección CSRF por `Origin`, cabeceras CSP estrictas y sanitización contra CSV injection.

## Inicio rápido con Go

```bash
cp .env.example .env   # Configura TELEGRAM_BOT_TOKEN, OPENAI_API_KEY y WEB_AUTH_*
cd v1-go
go test -v ./...
docker compose --profile domain up -d --build
```
