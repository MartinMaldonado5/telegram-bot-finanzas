import pytest

from services.ledger import (
    buscar_duplicado_media,
    buscar_duplicado_reciente,
    buscar_transacciones_db,
    calcular_sha256,
    insertar_transaccion,
    listar_transacciones_db,
    obtener_resumen_general,
)


@pytest.mark.asyncio
async def test_ledger_insert_summary_and_search():
    tx1 = await insertar_transaccion(
        monto=1200.0,
        tipo="ingreso",
        categoria="Sueldo",
        descripcion="Pago quincena",
        fecha="2026-12-01",
    )
    tx2 = await insertar_transaccion(
        monto=45.5,
        tipo="egreso",
        categoria="comida",
        descripcion="Almuerzo menu",
        fecha="2026-12-02",
    )

    assert tx1["tipo"] == "ingreso"
    assert tx2["categoria"] == "Comida"

    resumen = await obtener_resumen_general()
    assert resumen["total_ingresos"] == pytest.approx(1200.0)
    assert resumen["total_egresos"] == pytest.approx(45.5)
    assert resumen["balance_neto"] == pytest.approx(1154.5)
    assert resumen["categorias"]["Comida"]["egresos"] == pytest.approx(45.5)

    lista = await listar_transacciones_db(limit=10)
    assert len(lista) == 2
    assert lista[0]["id"] == tx2["id"]

    filtradas = await buscar_transacciones_db(texto_buscar="almuerzo", tipo="egreso")
    assert len(filtradas) == 1
    assert filtradas[0]["id"] == tx2["id"]


@pytest.mark.asyncio
async def test_duplicate_media_and_recent_transaction_detection():
    img_bytes = b"fake-yape-screenshot-bytes"
    media_hash = calcular_sha256(img_bytes)

    assert await buscar_duplicado_media(media_hash) is None

    tx = await insertar_transaccion(
        monto=38.0,
        tipo="egreso",
        categoria="Transporte",
        descripcion="Taxi aeropuerto",
        fecha="2026-12-08",
        media_hash=media_hash,
    )

    dup_media = await buscar_duplicado_media(media_hash)
    assert dup_media is not None
    assert dup_media["transaction_id"] == tx["id"]

    dup_soft = await buscar_duplicado_reciente(38.0, "egreso", "2026-12-08")
    assert dup_soft is not None
    assert dup_soft["id"] == tx["id"]
