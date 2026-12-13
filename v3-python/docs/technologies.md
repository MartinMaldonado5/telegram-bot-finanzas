# Tecnologías

- Python 3.10+ y FastAPI/Uvicorn para la API y el panel.
- SQLite, aiosqlite y WAL para persistencia local.
- LangChain y LangChain OpenAI para tool calling; OpenAI API para texto y transcripción. Las imágenes y PDFs se analizan con `OPENAI_VISION_MODEL` (por defecto `gpt-6-luna`) mediante Responses API.
- HTTPX para llamadas asíncronas a Telegram y proveedores de tipo de cambio.
- WebSocket nativo de FastAPI para refrescar el panel.
- Docker Compose para despliegue; Caddy 2 opcional para HTTPS y proxy inverso.
- Pytest y pytest-asyncio para pruebas.

Telegram se integra mediante **Long Polling**. La versión actual no usa Google ADK, Gemini, Firestore, Firebase, Pub/Sub ni Cloud Run.
