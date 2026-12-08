import json
from typing import Any, Dict, Optional, Set
from fastapi import WebSocket

from config import logger


class WebSocketManager:
    """Administra conexiones WebSocket activas del panel web local."""

    def __init__(self) -> None:
        self._connections: Set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)

    async def broadcast(self, event: str, data: Optional[Dict[str, Any]] = None) -> None:
        if not self._connections:
            return
        payload = json.dumps({"event": event, "data": data or {}}, ensure_ascii=False)
        stale = []
        for ws in list(self._connections):
            try:
                await ws.send_text(payload)
            except Exception as exc:
                logger.debug(f"WebSocket cerrado o inválido: {exc}")
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws)


ws_manager = WebSocketManager()
