from pathlib import Path
from fastapi import APIRouter, Response
from fastapi.responses import FileResponse

router = APIRouter(tags=["Interfaz Gráfica"])
TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "templates" / "index.html"

FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="16" fill="#8b5cf6"/>'
    '<path d="M18 24h28a4 4 0 0 1 4 4v14a4 4 0 0 1-4 4H18a4 4 0 0 1-4-4V24a4 4 0 0 1 4-4zm0-6h24v4H18z" fill="#fff"/>'
    '<circle cx="42" cy="35" r="3" fill="#8b5cf6"/>'
    '</svg>'
)


@router.get("/")
async def index():
    return FileResponse(str(TEMPLATE_PATH))


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(content=FAVICON_SVG, media_type="image/svg+xml")


@router.get("/health", include_in_schema=False)
async def health():
    return {"status": "ok"}
