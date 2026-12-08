from pathlib import Path
from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter(tags=["Interfaz Gráfica"])
TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "templates" / "index.html"


@router.get("/")
async def index():
    return FileResponse(str(TEMPLATE_PATH))
