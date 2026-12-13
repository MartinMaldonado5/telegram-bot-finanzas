package services

import (
	"bytes"
	"encoding/csv"
	"fmt"
	"strings"

	"finanzas-bot/internal/models"
	"github.com/xuri/excelize/v2"
)

func sanitizeCSVCell(v string) string {
	if v == "" {
		return ""
	}
	switch v[0] {
	case '=', '+', '-', '@', '\t', '\r':
		return "'" + v
	default:
		return v
	}
}

func GenerarCSVTransacciones(transacciones []models.TransactionResponse) []byte {
	var buf bytes.Buffer
	buf.Write([]byte{0xEF, 0xBB, 0xBF}) // UTF-8 BOM
	w := csv.NewWriter(&buf)
	_ = w.Write([]string{"ID", "Fecha", "Tipo", "Categoría", "Medio de Pago", "Descripción", "Monto (PEN)", "Fecha Registro"})
	for _, tx := range transacciones {
		mp := tx.MedioPago
		if mp == "" {
			mp = "Efectivo"
		}
		_ = w.Write([]string{
			sanitizeCSVCell(tx.ID),
			sanitizeCSVCell(tx.Fecha),
			sanitizeCSVCell(tx.Tipo),
			sanitizeCSVCell(tx.Categoria),
			sanitizeCSVCell(mp),
			sanitizeCSVCell(tx.Descripcion),
			fmt.Sprintf("%.2f", tx.Monto),
			sanitizeCSVCell(tx.FechaRegistro),
		})
	}
	w.Flush()
	return buf.Bytes()
}

func GenerarXLSXTransacciones(transacciones []models.TransactionResponse) ([]byte, error) {
	f := excelize.NewFile()
	defer f.Close()

	sheetTx := "Transacciones"
	idx, err := f.GetSheetIndex("Sheet1")
	if err == nil && idx >= 0 {
		_ = f.SetSheetName("Sheet1", sheetTx)
	} else {
		_, _ = f.NewSheet(sheetTx)
	}

	headerStyle, _ := f.NewStyle(&excelize.Style{
		Fill: excelize.Fill{Type: "pattern", Color: []string{"#1E293B"}, Pattern: 1},
		Font: &excelize.Font{Color: "#FFFFFF", Bold: true},
	})
	numStyle, _ := f.NewStyle(&excelize.Style{NumFmt: 4}) // #,##0.00

	headers := []string{"ID", "Fecha", "Tipo", "Categoría", "Medio de Pago", "Descripción", "Monto (PEN)", "Fecha Registro"}
	for i, h := range headers {
		cell, _ := excelize.CoordinatesToCellName(i+1, 1)
		_ = f.SetCellValue(sheetTx, cell, h)
		_ = f.SetCellStyle(sheetTx, cell, cell, headerStyle)
	}

	totalIngresos := 0.0
	totalEgresos := 0.0
	for i, tx := range transacciones {
		row := i + 2
		tipo := strings.ToLower(tx.Tipo)
		if tipo == "ingreso" {
			totalIngresos += tx.Monto
		} else if tipo == "egreso" {
			totalEgresos += tx.Monto
		}
		mp := tx.MedioPago
		if mp == "" {
			mp = "Efectivo"
		}
		_ = f.SetCellValue(sheetTx, fmt.Sprintf("A%d", row), tx.ID)
		_ = f.SetCellValue(sheetTx, fmt.Sprintf("B%d", row), tx.Fecha)
		_ = f.SetCellValue(sheetTx, fmt.Sprintf("C%d", row), tipo)
		_ = f.SetCellValue(sheetTx, fmt.Sprintf("D%d", row), tx.Categoria)
		_ = f.SetCellValue(sheetTx, fmt.Sprintf("E%d", row), mp)
		_ = f.SetCellValue(sheetTx, fmt.Sprintf("F%d", row), tx.Descripcion)
		mCell := fmt.Sprintf("G%d", row)
		_ = f.SetCellValue(sheetTx, mCell, tx.Monto)
		_ = f.SetCellStyle(sheetTx, mCell, mCell, numStyle)
		_ = f.SetCellValue(sheetTx, fmt.Sprintf("H%d", row), tx.FechaRegistro)
	}

	_ = f.SetColWidth(sheetTx, "A", "A", 18)
	_ = f.SetColWidth(sheetTx, "B", "B", 13)
	_ = f.SetColWidth(sheetTx, "C", "C", 11)
	_ = f.SetColWidth(sheetTx, "D", "D", 18)
	_ = f.SetColWidth(sheetTx, "E", "E", 16)
	_ = f.SetColWidth(sheetTx, "F", "F", 40)
	_ = f.SetColWidth(sheetTx, "G", "G", 15)
	_ = f.SetColWidth(sheetTx, "H", "H", 26)

	sheetRes := "Resumen"
	_, _ = f.NewSheet(sheetRes)
	_ = f.SetCellValue(sheetRes, "A1", "Concepto")
	_ = f.SetCellValue(sheetRes, "B1", "Monto (PEN)")
	_ = f.SetCellStyle(sheetRes, "A1", "B1", headerStyle)
	_ = f.SetCellValue(sheetRes, "A2", "Total Ingresos")
	_ = f.SetCellValue(sheetRes, "B2", totalIngresos)
	_ = f.SetCellValue(sheetRes, "A3", "Total Egresos")
	_ = f.SetCellValue(sheetRes, "B3", totalEgresos)
	_ = f.SetCellValue(sheetRes, "A4", "Balance Neto")
	_ = f.SetCellValue(sheetRes, "B4", totalIngresos-totalEgresos)
	_ = f.SetCellStyle(sheetRes, "B2", "B4", numStyle)
	_ = f.SetColWidth(sheetRes, "A", "A", 22)
	_ = f.SetColWidth(sheetRes, "B", "B", 18)

	var out bytes.Buffer
	if err := f.Write(&out); err != nil {
		return nil, err
	}
	return out.Bytes(), nil
}
