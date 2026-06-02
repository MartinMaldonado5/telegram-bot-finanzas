from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter(tags=["Interfaz Gráfica"])

@router.get("/")
async def index():
    return FileResponse("templates/index.html")
