"""Utilidad de respaldo consistente en caliente para la base de datos SQLite local."""

import argparse
import asyncio
import sys
from pathlib import Path

V3_DIR = Path(__file__).resolve().parent.parent
if str(V3_DIR) not in sys.path:
    sys.path.insert(0, str(V3_DIR))

from config import obtener_fecha_hora_lima  # noqa: E402
from database import backup_db, get_db_path  # noqa: E402


def _default_backup_path() -> Path:
    stamp = obtener_fecha_hora_lima().strftime("%Y%m%d_%H%M%S")
    return get_db_path().parent / "backups" / f"finanzas_{stamp}.db"


async def main() -> None:
    parser = argparse.ArgumentParser(description="Crea un respaldo online consistente de finanzas.db.")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Ruta del archivo SQLite de respaldo (opcional).",
    )
    args = parser.parse_args()
    dest = args.output or _default_backup_path()
    out = await backup_db(dest)
    print(f"Respaldo creado correctamente en: {out}")


if __name__ == "__main__":
    asyncio.run(main())
