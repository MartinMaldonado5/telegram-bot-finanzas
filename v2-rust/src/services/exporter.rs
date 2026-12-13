use crate::models::TransactionResponse;
use rust_xlsxwriter::{Color, Format, Workbook};

fn sanitize_csv_cell(value: &str) -> String {
    if let Some(first) = value.chars().next() {
        if matches!(first, '=' | '+' | '-' | '@' | '\t' | '\r') {
            return format!("'{value}");
        }
    }
    value.to_string()
}

pub fn generar_csv_transacciones(transacciones: &[TransactionResponse]) -> Vec<u8> {
    let mut wtr = csv::Writer::from_writer(Vec::new());
    let _ = wtr.write_record([
        "ID",
        "Fecha",
        "Tipo",
        "Categoría",
        "Descripción",
        "Monto (PEN)",
        "Fecha Registro",
    ]);
    for tx in transacciones {
        let _ = wtr.write_record([
            sanitize_csv_cell(&tx.id),
            sanitize_csv_cell(&tx.fecha),
            sanitize_csv_cell(&tx.tipo),
            sanitize_csv_cell(&tx.categoria),
            sanitize_csv_cell(&tx.descripcion),
            format!("{:.2}", tx.monto),
            sanitize_csv_cell(&tx.fecha_registro),
        ]);
    }
    let body = wtr.into_inner().unwrap_or_default();
    let mut out = vec![0xEF, 0xBB, 0xBF]; // UTF-8 BOM
    out.extend_from_slice(&body);
    out
}

pub fn generar_xlsx_transacciones(transacciones: &[TransactionResponse]) -> Result<Vec<u8>, String> {
    let mut wb = Workbook::new();
    let header_fmt = Format::new()
        .set_background_color(Color::RGB(0x1E293B))
        .set_font_color(Color::White)
        .set_bold();
    let num_fmt = Format::new().set_num_format("#,##0.00");

    let ws = wb.add_worksheet();
    ws.set_name("Transacciones").map_err(|e| e.to_string())?;
    let headers = [
        "ID",
        "Fecha",
        "Tipo",
        "Categoría",
        "Descripción",
        "Monto (PEN)",
        "Fecha Registro",
    ];
    for (col, h) in headers.iter().enumerate() {
        ws.write_string_with_format(0, col as u16, *h, &header_fmt)
            .map_err(|e| e.to_string())?;
    }

    let mut total_ingresos = 0.0_f64;
    let mut total_egresos = 0.0_f64;
    for (idx, tx) in transacciones.iter().enumerate() {
        let row = (idx + 1) as u32;
        let tipo_lower = tx.tipo.to_lowercase();
        if tipo_lower == "ingreso" {
            total_ingresos += tx.monto;
        } else if tipo_lower == "egreso" {
            total_egresos += tx.monto;
        }
        ws.write_string(row, 0, &tx.id).map_err(|e| e.to_string())?;
        ws.write_string(row, 1, &tx.fecha).map_err(|e| e.to_string())?;
        ws.write_string(row, 2, &tipo_lower).map_err(|e| e.to_string())?;
        ws.write_string(row, 3, &tx.categoria).map_err(|e| e.to_string())?;
        ws.write_string(row, 4, &tx.descripcion).map_err(|e| e.to_string())?;
        ws.write_number_with_format(row, 5, tx.monto, &num_fmt).map_err(|e| e.to_string())?;
        ws.write_string(row, 6, &tx.fecha_registro).map_err(|e| e.to_string())?;
    }
    let _ = ws.set_column_width(0, 18);
    let _ = ws.set_column_width(1, 13);
    let _ = ws.set_column_width(2, 11);
    let _ = ws.set_column_width(3, 18);
    let _ = ws.set_column_width(4, 42);
    let _ = ws.set_column_width(5, 15);
    let _ = ws.set_column_width(6, 26);

    let ws_res = wb.add_worksheet();
    ws_res.set_name("Resumen").map_err(|e| e.to_string())?;
    ws_res.write_string_with_format(0, 0, "Concepto", &header_fmt).map_err(|e| e.to_string())?;
    ws_res.write_string_with_format(0, 1, "Monto (PEN)", &header_fmt).map_err(|e| e.to_string())?;
    ws_res.write_string(1, 0, "Total Ingresos").map_err(|e| e.to_string())?;
    ws_res.write_number_with_format(1, 1, total_ingresos, &num_fmt).map_err(|e| e.to_string())?;
    ws_res.write_string(2, 0, "Total Egresos").map_err(|e| e.to_string())?;
    ws_res.write_number_with_format(2, 1, total_egresos, &num_fmt).map_err(|e| e.to_string())?;
    ws_res.write_string(3, 0, "Balance Neto").map_err(|e| e.to_string())?;
    ws_res.write_number_with_format(3, 1, total_ingresos - total_egresos, &num_fmt).map_err(|e| e.to_string())?;
    let _ = ws_res.set_column_width(0, 22);
    let _ = ws_res.set_column_width(1, 18);

    wb.save_to_buffer().map_err(|e| e.to_string())
}
