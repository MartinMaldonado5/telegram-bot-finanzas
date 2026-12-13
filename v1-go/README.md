# Bot de Finanzas Personal + Panel Web (Go 1.23 + SQLite WAL)

Aplicación principal de producción escrita en **Go 1.23** con servidor HTTP/WebSocket integrado (`chi` + `coder/websocket`), base de datos **SQLite WAL** (`modernc.org/sqlite` en Go puro, sin CGO), **Bot de Telegram** por Long Polling y un **Panel Web PWA fluido estilo iOS / iPhone** adaptable a iOS, Android, macOS, Windows y Linux.

## Estructura

- `cmd/server/`: Punto de entrada principal (API REST, WebSocket `/ws`, Telegram Long Polling y Scheduler de recordatorios/suscripciones).
- `cmd/backup/`: Utilidad de respaldo consistente en caliente (`VACUUM INTO`).
- `internal/bot/`: Agente conversacional (OpenAI Chat Completions + Tool Calling + Whisper), vista previa con botones inline y estado en vivo (`typing` + edición de mensajes).
- `internal/services/`: Ledger, conversión de divisas (BCRP / er-api / Frankfurter), Auth PBKDF2-SHA256 + Rate Limiter, Vision AI (recibos/PDFs), Suscripciones recurrentes y exportación CSV/XLSX.
- `templates/` y `static/`: Interfaz web PWA moderna (`styles.css`, `app.js`, `manifest.webmanifest`, `sw.js`) con barra inferior iOS, hoja rápida modal (`+`), controles segmentados y actualización en tiempo real vía `/ws`.

## Ejecución local o con Docker Compose

```bash
cd v1-go
go run ./cmd/server
```

Con Docker (producción):

```bash
docker compose up -d --build
# Con Caddy TLS automático:
docker compose --profile domain up -d --build
```

## Pruebas y respaldo en caliente

```bash
go test -v ./...
docker compose exec -T finanzas-bot /app/finanzas-backup /app/data/backup.db
```
