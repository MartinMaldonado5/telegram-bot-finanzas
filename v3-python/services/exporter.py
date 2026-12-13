import csv
import io
from typing import Any, Dict, List
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill


_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_csv_cell(value: Any) -> str:
    """Neutraliza prefijos de fórmulas para evitar CSV Formula Injection al abrir en Excel."""
    text = str(value or "")
    if text and text[0] in _CSV_FORMULA_PREFIXES:
        return f"'{text}"
    return text


def generar_csv_transacciones(transacciones: List[Dict[str, Any]]) -> bytes:
    """Genera un archivo CSV con BOM UTF-8 compatible con Excel en Windows."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["ID", "Fecha", "Tipo", "Categoría", "Descripción", "Monto (PEN)", "Fecha Registro"])
    for tx in transacciones:
        writer.writerow([
            _sanitize_csv_cell(tx.get("id", "")),
            _sanitize_csv_cell(tx.get("fecha", "")),
            _sanitize_csv_cell(tx.get("tipo", "")),
            _sanitize_csv_cell(tx.get("categoria", "")),
            _sanitize_csv_cell(tx.get("descripcion", "")),
            f"{float(tx.get('monto', 0.0)):.2f}",
            _sanitize_csv_cell(tx.get("fecha_registro", "")),
        ])
    return buf.getvalue().encode("utf-8-sig")


def generar_xlsx_transacciones(transacciones: List[Dict[str, Any]]) -> bytes:
    """Genera un libro Excel (.xlsx) formateado con resumen e historial de transacciones."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Transacciones"

    headers = ["ID", "Fecha", "Tipo", "Categoría", "Descripción", "Monto (PEN)", "Fecha Registro"]
    ws.append(headers)

    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font

    total_ingresos = 0.0
    total_egresos = 0.0
    for tx in transacciones:
        monto = float(tx.get("monto", 0.0))
        tipo = str(tx.get("tipo", "")).lower()
        if tipo == "ingreso":
            total_ingresos += monto
        elif tipo == "egreso":
            total_egresos += monto
        ws.append([
            tx.get("id", ""),
            tx.get("fecha", ""),
            tipo,
            tx.get("categoria", ""),
            tx.get("descripcion", ""),
            monto,
            tx.get("fecha_registro", ""),
        ])

    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, min_col=6, max_col=6):
        for cell in row:
            cell.number_format = '#,##0.00'

    widths = {"A": 18, "B": 13, "C": 11, "D": 18, "E": 42, "F": 15, "G": 26}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w

    ws_res = wb.create_sheet("Resumen")
    ws_res.append(["Concepto", "Monto (PEN)"])
    for cell in ws_res[1]:
        cell.fill = header_fill
        cell.font = header_font
    ws_res.append(["Total Ingresos", total_ingresos])
    ws_res.append(["Total Egresos", total_egresos])
    ws_res.append(["Balance Neto", total_ingresos - total_egresos])
    for r in range(2, 5):
        ws_res.cell(row=r, column=2).number_format = '#,##0.00'
    ws_res.column_dimensions["A"].width = 22
    ws_res.column_dimensions["B"].width = 18

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
