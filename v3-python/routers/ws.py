from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from services.web_auth import is_websocket_authenticated
from services.ws_manager import ws_manager

router = APIRouter(tags=["Tiempo Real"])


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    if not is_websocket_authenticated(websocket):
        await websocket.close(code=1008)
        return
    await ws_manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
