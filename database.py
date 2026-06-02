import httpx
from google.cloud import firestore
from google.cloud import pubsub_v1
from config import logger, project_id

# Inicializar cliente asíncrono de Firestore
try:
    db = firestore.AsyncClient()
except Exception as e:
    db = None
    logger.error(f"No se pudo conectar a Firestore: {e}")

# Inicializar el PublisherClient de Pub/Sub oficial una sola vez a nivel global
try:
    publisher_client = pubsub_v1.PublisherClient()
    topic_path = publisher_client.topic_path(project_id, "telegram-updates-topic")
except Exception as e:
    publisher_client = None
    topic_path = None
    logger.error(f"Error al inicializar PublisherClient oficial de Pub/Sub: {e}")

# Cliente HTTP persistente para reutilización de conexiones con Gemini y Telegram (Socket Keep-Alive)
http_client = httpx.AsyncClient(timeout=90.0)
