import sqlite3
from pathlib import Path

import pytest

from config import settings
from database import get_db, init_db
from services.ledger import listar_transacciones_db, obtener_resumen_general


@pytest.mark.asyncio
async def test_init_db_adds_archive_schema_without_losing_legacy_transactions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    legacy_path = tmp_path / "legacy_finanzas.db"
    conn = sqlite3.connect(legacy_path)
    conn.execute(
        """
        CREATE TABLE transactions (
            id TEXT PRIMARY KEY,
            monto REAL NOT NULL,
            tipo TEXT NOT NULL,
            categoria TEXT NOT NULL,
            descripcion TEXT NOT NULL DEFAULT '',
            fecha TEXT NOT NULL,
            fecha_registro TEXT NOT NULL,
            moneda_original TEXT NOT NULL DEFAULT 'PEN',
            monto_original REAL,
            media_hash TEXT
        )
        """
    )
    conn.execute(
        """
        INSERT INTO transactions
            (id, monto, tipo, categoria, descripcion, fecha, fecha_registro)
        VALUES ('legacy-tx', 18.5, 'egreso', 'Comida', 'Almuerzo', '2026-12-09', '2026-12-09T12:00:00')
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(settings, "db_path", legacy_path)
    await init_db()

    async with get_db() as db:
        cur = await db.execute("PRAGMA table_info(transactions)")
        columns = {row["name"] for row in await cur.fetchall()}
        assert "deleted_at" in columns
        cur = await db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'deleted_transactions'"
        )
        assert await cur.fetchone()

    assert len(await listar_transacciones_db()) == 1
    summary = await obtener_resumen_general()
    assert summary["total_egresos"] == pytest.approx(18.5)
