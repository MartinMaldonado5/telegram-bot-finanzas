package services

import (
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"errors"
	"fmt"
	"math"
	"strings"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/models"
	"github.com/google/uuid"
)

var ErrNotFound = errors.New("not found")

func NewShortID(n int) string {
	raw := strings.ReplaceAll(uuid.NewString(), "-", "")
	if n > len(raw) {
		return raw
	}
	return raw[:n]
}

func CalcularSHA256(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func NormalizarMedioPago(raw string) string {
	v := strings.ToLower(strings.TrimSpace(raw))
	if v == "" {
		return "Efectivo"
	}
	switch {
	case strings.Contains(v, "yape"):
		return "Yape"
	case strings.Contains(v, "plin"):
		return "Plin"
	case strings.Contains(v, "crédito") || strings.Contains(v, "credito") || strings.Contains(v, "cmr") || strings.Contains(v, "amex") || strings.Contains(v, "cuota") || strings.Contains(v, "tc"):
		return "Crédito"
	case strings.Contains(v, "débito") || strings.Contains(v, "debito") || strings.Contains(v, "tarjeta") || strings.Contains(v, "visa") || strings.Contains(v, "mastercard") || strings.Contains(v, "pos"):
		return "Débito"
	case strings.Contains(v, "transfer") || strings.Contains(v, "cci") || strings.Contains(v, "bcp") || strings.Contains(v, "interbank") || strings.Contains(v, "bbva") || strings.Contains(v, "scotiabank") || strings.Contains(v, "banco"):
		return "Transferencia"
	case strings.Contains(v, "efectivo") || strings.Contains(v, "cash") || strings.Contains(v, "billete") || strings.Contains(v, "sencillo"):
		return "Efectivo"
	default:
		for _, allowed := range models.MediosPagoPermitidos {
			if strings.EqualFold(allowed, v) {
				return allowed
			}
		}
		return "Efectivo"
	}
}

func NormalizarCategoria(categoria, tipo string) string {
	catInput := strings.ToLower(strings.TrimSpace(categoria))
	catMap := map[string]string{
		"comida": "Comida", "comidas": "Comida", "alimento": "Comida", "alimentos": "Comida",
		"restaurante": "Comida", "restaurantes": "Comida", "supermercado": "Comida",
		"menu": "Comida", "menú": "Comida", "almuerzo": "Comida", "desayuno": "Comida",
		"cena": "Comida", "polleria": "Comida", "pollería": "Comida", "cevicheria": "Comida",
		"cevichería": "Comida", "chifa": "Comida", "delivery": "Comida", "rappi": "Comida", "pedidosya": "Comida",
		"mercado": "Mercado", "bodega": "Mercado", "tambo": "Mercado", "mass": "Mercado",
		"abarrotes": "Mercado", "minimarket": "Mercado", "plaza vea": "Mercado", "metro": "Mercado", "tottus": "Mercado", "wong": "Mercado",
		"transporte": "Transporte", "transportes": "Transporte", "taxi": "Transporte",
		"taxis": "Transporte", "uber": "Transporte", "indrive": "Transporte", "cabify": "Transporte", "didi": "Transporte",
		"bus": "Transporte", "combi": "Transporte", "micro": "Transporte", "corredor": "Transporte",
		"metropolitano": "Transporte", "tren": "Transporte", "mototaxi": "Transporte",
		"pasaje": "Transporte", "pasajes": "Transporte", "combustible": "Transporte", "gasolina": "Transporte", "peaje": "Transporte", "soat": "Transporte",
		"hogar": "Hogar", "casa": "Hogar", "alquiler": "Hogar", "depa": "Hogar", "departamento": "Hogar", "mantenimiento": "Hogar",
		"servicios": "Servicios", "recibo": "Servicios", "recibos": "Servicios",
		"luz": "Servicios", "luz del sur": "Servicios", "enel": "Servicios", "pluz": "Servicios",
		"agua": "Servicios", "sedapal": "Servicios", "gas": "Servicios", "calidda": "Servicios", "cálidda": "Servicios",
		"internet": "Servicios", "win": "Servicios", "movistar": "Servicios", "claro": "Servicios", "entel": "Servicios", "bitel": "Servicios", "celular": "Servicios", "recarga": "Servicios",
		"salud": "Salud", "farmacia": "Salud", "botica": "Salud", "inkafarma": "Salud", "mifarma": "Salud", "medico": "Salud", "médico": "Salud", "clinica": "Salud", "clínica": "Salud", "eps": "Salud",
		"educacion": "Educación", "educación": "Educación", "universidad": "Educación", "instituto": "Educación", "colegio": "Educación", "curso": "Educación", "matricula": "Educación", "matrícula": "Educación", "pension": "Educación", "pensión": "Educación",
		"salidas": "Salidas", "salida": "Salidas", "amigos": "Salidas", "chelas": "Salidas", "bar": "Salidas", "tono": "Salidas", "fiesta": "Salidas", "pichanga": "Salidas", "chanchita": "Salidas", "cumpleaños": "Salidas", "regalo": "Salidas",
		"compras": "Compras", "ropa": "Compras", "zapatillas": "Compras", "tecnologia": "Compras", "tecnología": "Compras", "tienda": "Compras", "shopping": "Compras",
		"entretenimiento": "Entretenimiento", "diversion": "Entretenimiento", "diversión": "Entretenimiento",
		"cine": "Entretenimiento", "ocio": "Entretenimiento", "suscripcion": "Entretenimiento", "suscripción": "Entretenimiento", "streaming": "Entretenimiento", "netflix": "Entretenimiento", "spotify": "Entretenimiento",
		"tarjetas": "Tarjetas", "tarjeta": "Tarjetas", "cuota": "Tarjetas", "cuotas": "Tarjetas", "prestamo": "Tarjetas", "préstamo": "Tarjetas", "banco": "Tarjetas", "deuda": "Tarjetas",
		"ahorro": "Ahorro", "ahorros": "Ahorro", "junta": "Ahorro", "pandero": "Ahorro", "meta": "Ahorro", "inversion": "Ahorro", "inversión": "Ahorro", "fondo": "Ahorro",
		"sueldo": "Sueldo", "sueldos": "Sueldo", "salario": "Sueldo", "quincena": "Sueldo", "planilla": "Sueldo",
		"ingreso": "Sueldo", "honorarios": "Sueldo", "pago": "Sueldo", "abono": "Sueldo",
		"extras": "Extras", "cachuelo": "Extras", "cachuelos": "Extras", "grati": "Extras", "gratificacion": "Extras", "gratificación": "Extras", "cts": "Extras", "bono": "Extras", "comision": "Extras", "comisión": "Extras", "venta": "Extras", "reembolso": "Extras",
		"otros": "Otros", "otro": "Otros", "varios": "Otros",
	}
	if mapped, ok := catMap[catInput]; ok {
		return mapped
	}
	for _, allowed := range models.CategoriasPermitidas {
		if strings.EqualFold(allowed, catInput) {
			return allowed
		}
	}
	if tipo == "ingreso" && (catInput == "yape" || catInput == "plin" || catInput == "transferencia" || catInput == "deposito" || catInput == "depósito") {
		return "Otros"
	}
	return "Otros"
}

func BuscarDuplicadoMedia(db *sql.DB, userID, mediaHash string) (map[string]any, error) {
	if mediaHash == "" || userID == "" {
		return nil, nil
	}
	var mh, desc, createdAt string
	var txID, fecha sql.NullString
	var monto sql.NullFloat64
	err := db.QueryRow(
		"SELECT media_hash, transaction_id, descripcion, monto, fecha, created_at FROM processed_media WHERE user_id = ? AND media_hash = ?",
		userID, mediaHash,
	).Scan(&mh, &txID, &desc, &monto, &fecha, &createdAt)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return map[string]any{
		"media_hash":     mh,
		"transaction_id": txID.String,
		"descripcion":    desc,
		"monto":          monto.Float64,
		"fecha":          fecha.String,
		"created_at":     createdAt,
	}, nil
}

func BuscarDuplicadoReciente(db *sql.DB, userID string, monto float64, tipo, fecha string) (map[string]any, error) {
	var id, t, cat, desc, f string
	var m float64
	err := db.QueryRow(
		"SELECT id, monto, tipo, categoria, descripcion, fecha FROM transactions WHERE user_id = ? AND deleted_at IS NULL AND ABS(monto - ?) < 0.01 AND tipo = ? AND fecha = ? ORDER BY fecha_registro DESC LIMIT 1",
		userID, monto, strings.ToLower(tipo), fecha,
	).Scan(&id, &m, &t, &cat, &desc, &f)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return map[string]any{
		"id": id, "monto": m, "tipo": t, "categoria": cat, "descripcion": desc, "fecha": f,
	}, nil
}

type sqlExecutor interface {
	Exec(query string, args ...any) (sql.Result, error)
}

func InsertarTransaccionExec(
	exec sqlExecutor,
	userID string,
	monto float64,
	tipo, categoria, descripcion, fecha, monedaOriginal string,
	montoOriginal *float64,
	mediaHash *string,
	medioPagoOpt ...string,
) (models.TransactionResponse, error) {
	if strings.TrimSpace(userID) == "" {
		return models.TransactionResponse{}, fmt.Errorf("Usuario requerido.")
	}
	tipoClean := strings.ToLower(strings.TrimSpace(tipo))
	if tipoClean != "ingreso" && tipoClean != "egreso" {
		return models.TransactionResponse{}, fmt.Errorf("El tipo debe ser 'ingreso' o 'egreso'.")
	}
	if math.IsNaN(monto) || math.IsInf(monto, 0) || monto <= 0 {
		return models.TransactionResponse{}, fmt.Errorf("El monto debe ser positivo.")
	}
	catClean := NormalizarCategoria(categoria, tipoClean)
	fechaStr := strings.TrimSpace(fecha)
	if fechaStr == "" {
		fechaStr = config.LimaTodayStr()
	}
	fechaReg := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	txID := NewShortID(16)
	descClean := strings.TrimSpace(descripcion)
	monOrig := strings.ToUpper(strings.TrimSpace(monedaOriginal))
	if monOrig == "" {
		monOrig = "PEN"
	}
	mOrig := monto
	if montoOriginal != nil {
		mOrig = *montoOriginal
	}
	rawMP := ""
	if len(medioPagoOpt) > 0 {
		rawMP = medioPagoOpt[0]
	}
	medioPago := NormalizarMedioPago(rawMP)

	var mhArg any
	if mediaHash != nil && *mediaHash != "" {
		mhArg = *mediaHash
	}

	_, err := exec.Exec(
		`INSERT INTO transactions (id, user_id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, medio_pago, media_hash)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		txID, userID, monto, tipoClean, catClean, descClean, fechaStr, fechaReg, monOrig, mOrig, medioPago, mhArg,
	)
	if err != nil {
		return models.TransactionResponse{}, err
	}
	if mediaHash != nil && *mediaHash != "" {
		_, err = exec.Exec(
			`INSERT OR REPLACE INTO processed_media (user_id, media_hash, transaction_id, descripcion, monto, fecha, created_at)
			 VALUES (?, ?, ?, ?, ?, ?, ?)`,
			userID, *mediaHash, txID, descClean, monto, fechaStr, fechaReg,
		)
		if err != nil {
			return models.TransactionResponse{}, err
		}
	}

	return models.TransactionResponse{
		ID:            txID,
		Monto:         monto,
		Tipo:          tipoClean,
		Categoria:     catClean,
		Descripcion:   descClean,
		Fecha:         fechaStr,
		FechaRegistro: fechaReg,
		Moneda:        "PEN",
		MedioPago:     medioPago,
	}, nil
}

func InsertarTransaccion(
	db *sql.DB,
	userID string,
	monto float64,
	tipo, categoria, descripcion, fecha, monedaOriginal string,
	montoOriginal *float64,
	mediaHash *string,
	medioPagoOpt ...string,
) (models.TransactionResponse, error) {
	tx, err := db.Begin()
	if err != nil {
		return models.TransactionResponse{}, err
	}
	res, err := InsertarTransaccionExec(tx, userID, monto, tipo, categoria, descripcion, fecha, monedaOriginal, montoOriginal, mediaHash, medioPagoOpt...)
	if err != nil {
		_ = tx.Rollback()
		return models.TransactionResponse{}, err
	}
	if err := tx.Commit(); err != nil {
		return models.TransactionResponse{}, err
	}
	return res, nil
}

func ObtenerResumenGeneral(db *sql.DB, userID string) (map[string]any, error) {
	var totalIngresos, totalEgresos float64
	err := db.QueryRow(
		`SELECT COALESCE(SUM(CASE WHEN tipo = 'ingreso' THEN monto ELSE 0 END), 0.0),
		        COALESCE(SUM(CASE WHEN tipo = 'egreso' THEN monto ELSE 0 END), 0.0)
		 FROM transactions WHERE user_id = ? AND deleted_at IS NULL`,
		userID,
	).Scan(&totalIngresos, &totalEgresos)
	if err != nil {
		return nil, err
	}

	rows, err := db.Query(
		`SELECT categoria,
		        COALESCE(SUM(CASE WHEN tipo = 'ingreso' THEN monto ELSE 0 END), 0.0),
		        COALESCE(SUM(CASE WHEN tipo = 'egreso' THEN monto ELSE 0 END), 0.0),
		        COUNT(*)
		 FROM transactions WHERE user_id = ? AND deleted_at IS NULL GROUP BY categoria`,
		userID,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	cats := map[string]map[string]any{}
	for rows.Next() {
		var cat string
		var ing, egr float64
		var cnt int64
		if err := rows.Scan(&cat, &ing, &egr, &cnt); err == nil {
			cats[cat] = map[string]any{"ingresos": ing, "egresos": egr, "count": cnt}
		}
	}

	return map[string]any{
		"total_ingresos": totalIngresos,
		"total_egresos":  totalEgresos,
		"balance_neto":   totalIngresos - totalEgresos,
		"categorias":     cats,
	}, nil
}

func ListarTransaccionesDB(db *sql.DB, userID string, limit int) ([]models.TransactionResponse, error) {
	rows, err := db.Query(
		`SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro, COALESCE(NULLIF(medio_pago, ''), 'Efectivo')
		 FROM transactions WHERE user_id = ? AND deleted_at IS NULL
		 ORDER BY fecha DESC, fecha_registro DESC LIMIT ?`,
		userID, limit,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []models.TransactionResponse{}
	for rows.Next() {
		var t models.TransactionResponse
		if err := rows.Scan(&t.ID, &t.Monto, &t.Tipo, &t.Categoria, &t.Descripcion, &t.Fecha, &t.FechaRegistro, &t.MedioPago); err == nil {
			t.Moneda = "PEN"
			out = append(out, t)
		}
	}
	return out, nil
}

func BuscarTransaccionesDB(
	db *sql.DB,
	userID string,
	fechaInicio, fechaFin, categoria string,
	montoMin, montoMax *float64,
	tipo, textoBuscar string,
	limit int,
) ([]models.TransactionResponse, error) {
	clauses := []string{"user_id = ?", "deleted_at IS NULL"}
	args := []any{userID}

	if t := strings.TrimSpace(tipo); t != "" {
		clauses = append(clauses, "LOWER(tipo) = LOWER(?)")
		args = append(args, t)
	}
	if c := strings.TrimSpace(categoria); c != "" {
		clauses = append(clauses, "LOWER(categoria) = LOWER(?)")
		args = append(args, c)
	}
	if montoMin != nil {
		clauses = append(clauses, "monto >= ?")
		args = append(args, *montoMin)
	}
	if montoMax != nil {
		clauses = append(clauses, "monto <= ?")
		args = append(args, *montoMax)
	}
	if fi := strings.TrimSpace(fechaInicio); fi != "" {
		clauses = append(clauses, "fecha >= ?")
		args = append(args, fi)
	}
	if ff := strings.TrimSpace(fechaFin); ff != "" {
		clauses = append(clauses, "fecha <= ?")
		args = append(args, ff)
	}
	if q := strings.TrimSpace(textoBuscar); q != "" {
		like := "%" + strings.ToLower(q) + "%"
		clauses = append(clauses, "(LOWER(descripcion) LIKE ? OR LOWER(categoria) LIKE ?)")
		args = append(args, like, like)
	}
	args = append(args, limit)
	query := fmt.Sprintf(
		"SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro, COALESCE(NULLIF(medio_pago, ''), 'Efectivo') FROM transactions WHERE %s ORDER BY fecha DESC, fecha_registro DESC LIMIT ?",
		strings.Join(clauses, " AND "),
	)
	rows, err := db.Query(query, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []models.TransactionResponse{}
	for rows.Next() {
		var t models.TransactionResponse
		if err := rows.Scan(&t.ID, &t.Monto, &t.Tipo, &t.Categoria, &t.Descripcion, &t.Fecha, &t.FechaRegistro, &t.MedioPago); err == nil {
			t.Moneda = "PEN"
			out = append(out, t)
		}
	}
	return out, nil
}

func ArchivarTransaccion(db *sql.DB, userID, txID string) (string, map[string]any, error) {
	deletedAt := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	tx, err := db.Begin()
	if err != nil {
		return "", nil, err
	}
	defer func() { _ = tx.Rollback() }()

	var id, tipo, cat, desc, fecha, fechaReg, monOrig, medioPago string
	var monto float64
	var montoOrig sql.NullFloat64
	var mediaHash sql.NullString
	err = tx.QueryRow(
		"SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, COALESCE(NULLIF(medio_pago, ''), 'Efectivo'), media_hash FROM transactions WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
		txID, userID,
	).Scan(&id, &monto, &tipo, &cat, &desc, &fecha, &fechaReg, &monOrig, &montoOrig, &medioPago, &mediaHash)

	if errors.Is(err, sql.ErrNoRows) {
		var archID, archAt string
		err2 := tx.QueryRow("SELECT id, deleted_at FROM deleted_transactions WHERE id = ? AND user_id = ?", txID, userID).Scan(&archID, &archAt)
		if err2 == nil {
			return "already_archived", map[string]any{"id": archID, "deleted_at": archAt}, nil
		}
		return "", nil, fmt.Errorf("%w: La transacción no existe.", ErrNotFound)
	}
	if err != nil {
		return "", nil, err
	}

	_, err = tx.Exec(
		`INSERT INTO deleted_transactions (id, user_id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, medio_pago, media_hash, deleted_at, deletion_reason)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user')`,
		id, userID, monto, tipo, cat, desc, fecha, fechaReg, monOrig, montoOrig, medioPago, mediaHash, deletedAt,
	)
	if err != nil {
		return "", nil, err
	}
	_, err = tx.Exec("UPDATE transactions SET deleted_at = ? WHERE id = ? AND user_id = ? AND deleted_at IS NULL", deletedAt, txID, userID)
	if err != nil {
		return "", nil, err
	}
	if err := tx.Commit(); err != nil {
		return "", nil, err
	}
	return "archived", map[string]any{
		"id": id, "monto": monto, "tipo": tipo, "categoria": cat,
		"descripcion": desc, "fecha": fecha, "fecha_registro": fechaReg,
		"deleted_at": deletedAt, "moneda": "PEN",
	}, nil
}

func ListarTransaccionesEliminadas(db *sql.DB, userID string, limit int) ([]map[string]any, error) {
	if limit < 1 {
		limit = 1
	} else if limit > 500 {
		limit = 500
	}
	rows, err := db.Query(
		`SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, media_hash, deleted_at, deletion_reason
		 FROM deleted_transactions WHERE user_id = ? ORDER BY deleted_at DESC LIMIT ?`,
		userID, limit,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []map[string]any{}
	for rows.Next() {
		var id, tipo, cat, desc, fecha, fechaReg, monOrig, delAt, reason string
		var monto float64
		var montoOrig sql.NullFloat64
		var mediaHash sql.NullString
		if err := rows.Scan(&id, &monto, &tipo, &cat, &desc, &fecha, &fechaReg, &monOrig, &montoOrig, &mediaHash, &delAt, &reason); err == nil {
			var mOrig any
			if montoOrig.Valid {
				mOrig = montoOrig.Float64
			}
			var mh any
			if mediaHash.Valid {
				mh = mediaHash.String
			}
			out = append(out, map[string]any{
				"id": id, "monto": monto, "tipo": tipo, "categoria": cat,
				"descripcion": desc, "fecha": fecha, "fecha_registro": fechaReg,
				"moneda_original": monOrig, "monto_original": mOrig, "media_hash": mh,
				"deleted_at": delAt, "deletion_reason": reason, "moneda": "PEN",
			})
		}
	}
	return out, nil
}

func RestaurarTransaccion(db *sql.DB, userID, txID string) (models.TransactionResponse, error) {
	tx, err := db.Begin()
	if err != nil {
		return models.TransactionResponse{}, err
	}
	defer func() { _ = tx.Rollback() }()

	var id, tipo, cat, desc, fecha, fechaReg, monOrig, medioPago string
	var monto float64
	var montoOrig sql.NullFloat64
	var mediaHash sql.NullString
	err = tx.QueryRow(
		"SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, COALESCE(NULLIF(medio_pago, ''), 'Efectivo'), media_hash FROM deleted_transactions WHERE id = ? AND user_id = ?",
		txID, userID,
	).Scan(&id, &monto, &tipo, &cat, &desc, &fecha, &fechaReg, &monOrig, &montoOrig, &medioPago, &mediaHash)
	if errors.Is(err, sql.ErrNoRows) {
		return models.TransactionResponse{}, fmt.Errorf("%w: No se encontró la transacción en la papelera.", ErrNotFound)
	}
	if err != nil {
		return models.TransactionResponse{}, err
	}

	var existingID string
	errExists := tx.QueryRow("SELECT id FROM transactions WHERE id = ? AND user_id = ?", txID, userID).Scan(&existingID)
	if errExists == nil {
		_, err = tx.Exec("UPDATE transactions SET deleted_at = NULL WHERE id = ? AND user_id = ?", txID, userID)
	} else {
		_, err = tx.Exec(
			`INSERT INTO transactions (id, user_id, monto, tipo, categoria, descripcion, fecha, fecha_registro, moneda_original, monto_original, medio_pago, media_hash, deleted_at)
			 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)`,
			id, userID, monto, tipo, cat, desc, fecha, fechaReg, monOrig, montoOrig, medioPago, mediaHash,
		)
	}
	if err != nil {
		return models.TransactionResponse{}, err
	}
	if _, err := tx.Exec("DELETE FROM deleted_transactions WHERE id = ? AND user_id = ?", txID, userID); err != nil {
		return models.TransactionResponse{}, err
	}
	if err := tx.Commit(); err != nil {
		return models.TransactionResponse{}, err
	}
	return models.TransactionResponse{
		ID: id, Monto: monto, Tipo: tipo, Categoria: cat,
		Descripcion: desc, Fecha: fecha, FechaRegistro: fechaReg, Moneda: "PEN", MedioPago: medioPago,
	}, nil
}
