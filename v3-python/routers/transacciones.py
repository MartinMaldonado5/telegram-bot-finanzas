from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile

from config import logger, obtener_fecha_hora_lima, settings
from database import get_db
from models import Transaction, TransactionResponse
from services.currency import consultar_tipo_cambio
from services.exporter import generar_csv_transacciones, generar_xlsx_transacciones
from services.ledger import (
    TransactionNotFoundError,
    archivar_transaccion,
    buscar_transacciones_db,
    insertar_transaccion,
    listar_transacciones_eliminadas,
    listar_transacciones_db,
    normalizar_categoria,
    obtener_resumen_general,
    restaurar_transaccion,
)
from services.vision import MAX_RECEIPT_BYTES, analizar_recibo_con_ia
from services.web_auth import require_web_auth
from services.ws_manager import ws_manager

router = APIRouter(tags=["Transacciones"], dependencies=[Depends(require_web_auth)])


@router.post("/transacciones", response_model=TransactionResponse, status_code=201)
async def crear_transaccion(trans: Transaction):
    tipo_clean = trans.tipo.lower().strip()
    if tipo_clean not in ("ingreso", "egreso"):
        raise HTTPException(status_code=400, detail="Tipo de transacción inválido.")

    fecha_str = trans.fecha or obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    moneda = (trans.moneda or "PEN").upper().strip()
    monto_final = float(trans.monto)
    desc = (trans.descripcion or "").strip()

    if moneda != "PEN":
        tasa = await consultar_tipo_cambio(moneda, "PEN", fecha=fecha_str)
        monto_final = round(float(trans.monto) * tasa, 2)
        desc = f"{desc} [Equiv. a {moneda} {trans.monto:.2f} con T.C. {tasa:.4f}]".strip()

    try:
        tx = await insertar_transaccion(
            monto=monto_final,
            tipo=tipo_clean,
            categoria=trans.categoria,
            descripcion=desc,
            fecha=fecha_str,
            moneda_original=moneda,
            monto_original=float(trans.monto),
        )
        await ws_manager.broadcast("transactions_updated", tx)
        return tx
    except Exception as exc:
        logger.error(f"Error al guardar transacción: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail="No se pudo guardar la transacción.")


@router.post("/transacciones/escanear-recibo", status_code=201)
async def escanear_recibo(file: UploadFile = File(...)):
    try:
        content = await file.read(MAX_RECEIPT_BYTES + 1)
        if len(content) > MAX_RECEIPT_BYTES:
            raise HTTPException(status_code=413, detail="El archivo supera el límite de 20 MB.")
        extracted = await analizar_recibo_con_ia(
            content,
            file.content_type or "image/jpeg",
            filename=file.filename,
        )
        tx = await insertar_transaccion(
            monto=float(extracted["monto"]),
            tipo=extracted["tipo"],
            categoria=extracted["categoria"],
            descripcion=extracted["descripcion"],
            fecha=extracted["fecha"],
            moneda_original=extracted.get("moneda_original", "PEN"),
            monto_original=extracted.get("monto_original"),
            media_hash=extracted.get("media_hash"),
        )
        await ws_manager.broadcast("transactions_updated", tx)
        return {**tx, "duplicate_warning": extracted.get("duplicate_warning", "")}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error(f"Error al escanear recibo en la web: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail="No se pudo analizar el recibo con IA.")


@router.get("/transacciones", response_model=List[TransactionResponse])
async def listar_transacciones(limit: int = Query(100, ge=1, le=500)):
    return await listar_transacciones_db(limit=limit)


@router.get("/transacciones/buscar", response_model=List[TransactionResponse])
async def buscar_transacciones_api(
    fecha_inicio: Optional[str] = None,
    fecha_fin: Optional[str] = None,
    categoria: Optional[str] = None,
    monto_minimo: Optional[float] = None,
    monto_maximo: Optional[float] = None,
    tipo: Optional[str] = None,
    texto: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
):
    return await buscar_transacciones_db(
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        categoria=categoria,
        monto_minimo=monto_minimo,
        monto_maximo=monto_maximo,
        tipo=tipo,
        texto_buscar=texto,
        limit=limit,
    )


@router.get("/transacciones/exportar")
async def exportar_transacciones(
    formato: str = "csv",
    fecha_inicio: Optional[str] = None,
    fecha_fin: Optional[str] = None,
    tipo: Optional[str] = None,
    categoria: Optional[str] = None,
):
    rows = await buscar_transacciones_db(
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        tipo=tipo,
        categoria=categoria,
        limit=5000,
    )
    fmt = formato.lower().strip()
    hoy = obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    if fmt == "xlsx":
        data = generar_xlsx_transacciones(rows)
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="finanzas_{hoy}.xlsx"'},
        )
    if fmt == "csv":
        data = generar_csv_transacciones(rows)
        return Response(
            content=data,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="finanzas_{hoy}.csv"'},
        )
    raise HTTPException(status_code=400, detail="Formato inválido. Usa 'csv' o 'xlsx'.")


@router.put("/transacciones/{tx_id}", response_model=TransactionResponse)
async def editar_transaccion(tx_id: str, trans: Transaction):
    tipo_clean = trans.tipo.lower().strip()
    if tipo_clean not in ("ingreso", "egreso"):
        raise HTTPException(status_code=400, detail="Tipo de transacción inválido.")

    fecha_str = trans.fecha or obtener_fecha_hora_lima().strftime("%Y-%m-%d")
    moneda = (trans.moneda or "PEN").upper().strip()
    monto_final = float(trans.monto)
    desc = (trans.descripcion or "").strip()

    if moneda != "PEN":
        tasa = await consultar_tipo_cambio(moneda, "PEN", fecha=fecha_str)
        monto_final = round(float(trans.monto) * tasa, 2)
        desc = f"{desc} [Equiv. a {moneda} {trans.monto:.2f} con T.C. {tasa:.4f}]".strip()

    cat_clean = normalizar_categoria(trans.categoria, tipo_clean)
    async with get_db() as db:
        cur = await db.execute(
            "SELECT fecha_registro FROM transactions WHERE id = ? AND deleted_at IS NULL", (tx_id,)
        )
        row = await cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="La transacción no existe.")
        await db.execute(
            """
            UPDATE transactions
            SET monto = ?, tipo = ?, categoria = ?, descripcion = ?, fecha = ?,
                moneda_original = ?, monto_original = ?
            WHERE id = ? AND deleted_at IS NULL
            """,
            (
                monto_final,
                tipo_clean,
                cat_clean,
                desc,
                fecha_str,
                moneda,
                float(trans.monto),
                tx_id,
            ),
        )
        await db.commit()
        fecha_reg = row["fecha_registro"]

    tx_updated = {
        "id": tx_id,
        "monto": monto_final,
        "tipo": tipo_clean,
        "categoria": cat_clean,
        "descripcion": desc,
        "fecha": fecha_str,
        "fecha_registro": fecha_reg,
        "moneda": "PEN",
    }
    await ws_manager.broadcast("transactions_updated", tx_updated)
    return tx_updated


@router.get("/transacciones/eliminadas")
async def listar_transacciones_eliminadas_api(limit: int = Query(100, ge=1, le=500)):
    return await listar_transacciones_eliminadas(limit=limit)


@router.post("/transacciones/eliminadas/{tx_id}/restaurar")
async def restaurar_transaccion_api(tx_id: str):
    try:
        transaction = await restaurar_transaccion(tx_id)
    except TransactionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await ws_manager.broadcast("transactions_updated", transaction)
    await ws_manager.broadcast("deleted_transactions_updated", {"restored_id": tx_id})
    return {"resultado": "restaurado", "transaction": transaction}


@router.delete("/transacciones/{tx_id}", status_code=200)
async def eliminar_transaccion(tx_id: str):
    try:
        result = await archivar_transaccion(tx_id)
    except TransactionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if result["status"] == "archived":
        await ws_manager.broadcast("transactions_updated", {"deleted_id": tx_id})
        await ws_manager.broadcast("deleted_transactions_updated", {"deleted_id": tx_id})
    return {"resultado": result["status"], "id": tx_id}


@router.get("/resumen", tags=["General"])
async def obtener_resumen():
    resumen = await obtener_resumen_general()
    balance = resumen["balance_neto"]
    nombre = settings.user_display_name
    alerta = (
        f"¡Cuidado {nombre}! Tu balance neto es negativo. Estás gastando de más."
        if balance < 0
        else f"¡Excelente {nombre}! Tu balance financiero está saludable."
    )
    return {
        "total_ingresos": resumen["total_ingresos"],
        "total_egresos": resumen["total_egresos"],
        "balance_neto": balance,
        "categorias": resumen["categorias"],
        "alerta": alerta,
    }
