# Arquitectura actual

## Componentes

- **FastAPI** expone el panel, autenticación, API REST y WebSocket.
- **SQLite + aiosqlite** conserva transacciones, deudas, recordatorios, perfil, suscripciones e historial de pagos.
- **Telegram Long Polling** procesa mensajes, callbacks de botones y notificaciones; requiere una sola instancia activa por token.
- **LangChain + OpenAI** interpreta texto y herramientas; `OPENAI_VISION_MODEL` (GPT-6 Luna por defecto) analiza imágenes y PDFs mediante Responses API, incluyendo páginas escaneadas. OpenAI Transcriptions procesa las notas de voz.
- **Scheduler asíncrono** revisa recordatorios y avisos de renovación cada minuto.
- **Caddy opcional** termina HTTPS y reenvía al contenedor FastAPI.

## Flujo de suscripciones

1. El usuario crea una suscripción desde el panel o pide al bot que la prepare. El bot conserva la acción como borrador hasta que se pulse **Confirmar suscripción**.
2. SQLite mantiene el importe y moneda originales, frecuencia, estado y próxima fecha de cobro.
3. El scheduler envía un aviso configurable (por defecto, 3 días antes) y otro el día del cobro. Los avisos son por ciclo y etapa.
4. Al pulsar **Ya pagué**, una operación SQLite registra el pago, crea el egreso, relaciona ambos registros y avanza la fecha. Una clave única por suscripción y ciclo evita egresos duplicados al reintentar callbacks.
5. FastAPI publica `subscriptions_updated` y `transactions_updated`; el panel recarga sus listas mediante WebSocket.

El bot solo lleva el control: no inicia pagos ni accede a credenciales de los servicios. Los endpoints de datos están protegidos con la autenticación web configurada.
