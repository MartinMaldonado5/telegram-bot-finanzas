package services

import (
	"database/sql"
	"errors"
	"fmt"
	"math"
	"net/http"
	"sort"
	"strings"
	"time"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/models"
)

const GastoHormigaUmbralPEN = 20.0

func round2(v float64) float64 {
	return math.Round(v*100) / 100
}

func ScopeDateRangeLima(scope string) (start, end, label string) {
	now := config.LimaNow()
	y, m, d := now.Date()
	loc := now.Location()
	switch strings.ToLower(strings.TrimSpace(scope)) {
	case "week", "semanal":
		wd := int(now.Weekday())
		if wd == 0 {
			wd = 7 // Lunes = 1 ... Domingo = 7
		}
		mon := time.Date(y, m, d-(wd-1), 0, 0, 0, 0, loc)
		sun := mon.AddDate(0, 0, 6)
		return mon.Format("2006-01-02"), sun.Format("2006-01-02"), "Esta semana"
	case "quincena", "quincenal":
		if d <= 15 {
			s := time.Date(y, m, 1, 0, 0, 0, 0, loc)
			e := time.Date(y, m, 15, 0, 0, 0, 0, loc)
			return s.Format("2006-01-02"), e.Format("2006-01-02"), "1ra quincena (1–15)"
		}
		s := time.Date(y, m, 16, 0, 0, 0, 0, loc)
		e := time.Date(y, m+1, 0, 0, 0, 0, 0, loc)
		return s.Format("2006-01-02"), e.Format("2006-01-02"), "2da quincena (16–fin)"
	case "this_month", "mensual":
		s := time.Date(y, m, 1, 0, 0, 0, 0, loc)
		e := time.Date(y, m+1, 0, 0, 0, 0, 0, loc)
		return s.Format("2006-01-02"), e.Format("2006-01-02"), "Este mes"
	case "last_month":
		s := time.Date(y, m-1, 1, 0, 0, 0, 0, loc)
		e := time.Date(y, m, 0, 0, 0, 0, 0, loc)
		return s.Format("2006-01-02"), e.Format("2006-01-02"), "Mes pasado"
	default:
		return "", "", "Histórico"
	}
}

func bucket503020(cat string) string {
	switch cat {
	case "Comida", "Mercado", "Transporte", "Hogar", "Servicios", "Salud", "Educación":
		return "necesidades"
	case "Ahorro", "Tarjetas":
		return "ahorro_deudas"
	default:
		return "gustos"
	}
}

/* =====================================================
   PACK 1: INSIGHTS PERÚ (HORMIGA, YAPE/PLIN, 50/30/20)
   ===================================================== */

func ObtenerInsightsPeru(db *sql.DB, userID, scope string) (map[string]any, error) {
	if scope == "" {
		scope = "this_month"
	}
	start, end, label := ScopeDateRangeLima(scope)

	clauses := []string{"user_id = ?", "deleted_at IS NULL"}
	args := []any{userID}
	if start != "" {
		clauses = append(clauses, "fecha >= ?")
		args = append(args, start)
	}
	if end != "" {
		clauses = append(clauses, "fecha <= ?")
		args = append(args, end)
	}

	q := fmt.Sprintf(
		`SELECT monto, tipo, categoria, COALESCE(NULLIF(medio_pago, ''), 'Efectivo'), descripcion, fecha, COALESCE(NULLIF(moneda_original, ''), 'PEN')
		 FROM transactions WHERE %s ORDER BY fecha DESC`,
		strings.Join(clauses, " AND "),
	)
	rows, err := db.Query(q, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var totalIng, totalEgr float64
	var hormigaTotal, hormigaDigitalTotal float64
	var hormigaCount, hormigaDigitalCount int
	var ingPEN, ingUSD float64

	medios := map[string]float64{}
	buckets := map[string]float64{
		"necesidades":   0,
		"gustos":        0,
		"ahorro_deudas": 0,
	}

	for rows.Next() {
		var monto float64
		var tipo, cat, mp, desc, fecha, monOrig string
		if rows.Scan(&monto, &tipo, &cat, &mp, &desc, &fecha, &monOrig) != nil {
			continue
		}
		if tipo == "ingreso" {
			totalIng += monto
			if strings.EqualFold(monOrig, "USD") {
				ingUSD += monto
			} else {
				ingPEN += monto
			}
			continue
		}
		totalEgr += monto
		medios[mp] = round2(medios[mp] + monto)
		b := bucket503020(cat)
		buckets[b] = round2(buckets[b] + monto)

		if monto <= GastoHormigaUmbralPEN {
			hormigaCount++
			hormigaTotal = round2(hormigaTotal + monto)
			if mp == "Yape" || mp == "Plin" {
				hormigaDigitalCount++
				hormigaDigitalTotal = round2(hormigaDigitalTotal + monto)
			}
		}
	}

	base503020 := totalIng
	if base503020 <= 0 {
		base503020 = totalEgr
	}
	pct := func(v float64) float64 {
		if base503020 <= 0 {
			return 0
		}
		return round2((v / base503020) * 100)
	}

	hormigaDigitalPct := 0.0
	if hormigaTotal > 0 {
		hormigaDigitalPct = round2((hormigaDigitalTotal / hormigaTotal) * 100)
	}

	// Riesgo cambiario USD/PEN (deudas o cuotas activas en USD cuando ingresos son PEN)
	var usdDebts, usdInstallments float64
	_ = db.QueryRow(`SELECT COALESCE(SUM(monto), 0) FROM debts WHERE user_id = ? AND activo = 1 AND tipo = 'debo' AND UPPER(moneda) = 'USD'`, userID).Scan(&usdDebts)
	_ = db.QueryRow(`SELECT COALESCE(SUM((cuotas_totales - cuotas_pagadas) * monto_cuota), 0) FROM card_installments WHERE user_id = ? AND activo = 1 AND UPPER(moneda) = 'USD'`, userID).Scan(&usdInstallments)
	usdComprometido := round2(usdDebts + usdInstallments)
	fxRiskWarning := ""
	if usdComprometido > 0 && ingUSD == 0 {
		fxRiskWarning = fmt.Sprintf("Tienes $ %.2f en compromisos en dólares (deudas/cuotas) mientras tus ingresos están en soles. Vigila el tipo de cambio.", usdComprometido)
	}

	balanceAmigos, _ := ObtenerBalancePorAmigo(db, userID)

	return map[string]any{
		"scope":          scope,
		"label":          label,
		"start_date":     start,
		"end_date":       end,
		"total_ingresos": round2(totalIng),
		"total_egresos":  round2(totalEgr),
		"balance_neto":   round2(totalIng - totalEgr),
		"gasto_hormiga": map[string]any{
			"umbral":           GastoHormigaUmbralPEN,
			"count":            hormigaCount,
			"total":            hormigaTotal,
			"digital_count":    hormigaDigitalCount,
			"digital_total":    hormigaDigitalTotal,
			"digital_pct":      hormigaDigitalPct,
			"pct_de_egresos":   func() float64 { if totalEgr <= 0 { return 0 }; return round2((hormigaTotal / totalEgr) * 100) }(),
		},
		"medios_pago": medios,
		"regla_50_30_20": map[string]any{
			"base":              round2(base503020),
			"necesidades":       buckets["necesidades"],
			"necesidades_pct":   pct(buckets["necesidades"]),
			"gustos":            buckets["gustos"],
			"gustos_pct":        pct(buckets["gustos"]),
			"ahorro_deudas":     buckets["ahorro_deudas"],
			"ahorro_deudas_pct": pct(buckets["ahorro_deudas"]),
		},
		"usd_comprometido": usdComprometido,
		"fx_risk_warning":  fxRiskWarning,
		"balance_amigos":   balanceAmigos,
	}, nil
}

func CalcularRepartoGrati(monto float64) map[string]any {
	m := round2(monto)
	return map[string]any{
		"monto":             m,
		"deudas_tarjetas":   round2(m * 0.40),
		"fondo_emergencia":  round2(m * 0.30),
		"metas_inversion":   round2(m * 0.20),
		"gustos_celebrar":   round2(m * 0.10),
	}
}

/* =====================================================
   PACK 2: DEUDAS CON ABONOS PARCIALES + CHANCHITA
   ===================================================== */

func CrearDeudaDetallada(db *sql.DB, userID string, in models.DeudaInput) (map[string]any, error) {
	if err := in.Validate(); err != nil {
		return nil, err
	}
	id := NewShortID(16)
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	persona := strings.TrimSpace(in.Persona)
	desc := strings.TrimSpace(in.Descripcion)
	mon := strings.ToUpper(strings.TrimSpace(in.Moneda))
	if mon != "USD" && mon != "EUR" {
		mon = "PEN"
	}
	fechaLim := strings.TrimSpace(in.FechaLimite)
	tel := strings.TrimSpace(in.Telefono)
	monto := round2(in.Monto)

	_, err := db.Exec(
		`INSERT INTO debts (id, user_id, persona, monto, monto_inicial, moneda, tipo, descripcion, fecha_limite, telefono, grupo_chanchita, fecha_registro, activo)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, 1)`,
		id, userID, persona, monto, monto, mon, in.Tipo, desc, fechaLim, tel, now,
	)
	if err != nil {
		return nil, err
	}
	return map[string]any{
		"id": id, "persona": persona, "monto": monto, "monto_inicial": monto, "monto_pagado": 0.0,
		"moneda": mon, "tipo": in.Tipo, "descripcion": desc, "fecha_limite": fechaLim,
		"telefono": tel, "grupo_chanchita": "", "fecha_registro": now, "activo": true,
	}, nil
}

func ListarDeudasDetalladas(db *sql.DB, userID string) ([]map[string]any, error) {
	rows, err := db.Query(
		`SELECT id, persona, monto, COALESCE(monto_inicial, monto), COALESCE(NULLIF(moneda, ''), 'PEN'),
		        tipo, descripcion, COALESCE(fecha_limite, ''), COALESCE(telefono, ''), COALESCE(grupo_chanchita, ''), fecha_registro
		 FROM debts WHERE user_id = ? AND activo = 1 ORDER BY fecha_registro DESC`,
		userID,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []map[string]any{}
	for rows.Next() {
		var id, persona, moneda, tipo, desc, fechaLim, tel, grupo, fechaReg string
		var monto, montoIni float64
		if rows.Scan(&id, &persona, &monto, &montoIni, &moneda, &tipo, &desc, &fechaLim, &tel, &grupo, &fechaReg) == nil {
			if montoIni < monto {
				montoIni = monto
			}
			pagado := round2(montoIni - monto)
			if pagado < 0 {
				pagado = 0
			}
			out = append(out, map[string]any{
				"id": id, "persona": persona, "monto": round2(monto), "monto_inicial": round2(montoIni),
				"monto_pagado": pagado, "moneda": moneda, "tipo": tipo, "descripcion": desc,
				"fecha_limite": fechaLim, "telefono": tel, "grupo_chanchita": grupo,
				"fecha_registro": fechaReg, "activo": true,
			})
		}
	}
	return out, nil
}

func ObtenerBalancePorAmigo(db *sql.DB, userID string) ([]map[string]any, error) {
	rows, err := db.Query(
		`SELECT persona, tipo, monto, COALESCE(NULLIF(moneda, ''), 'PEN')
		 FROM debts WHERE user_id = ? AND activo = 1`,
		userID,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	type acc struct {
		display string
		meDeben float64
		debo    float64
		moneda  string
	}
	byKey := map[string]*acc{}
	for rows.Next() {
		var persona, tipo, moneda string
		var monto float64
		if rows.Scan(&persona, &tipo, &monto, &moneda) != nil {
			continue
		}
		key := strings.ToLower(strings.TrimSpace(persona)) + "|" + moneda
		item, ok := byKey[key]
		if !ok {
			item = &acc{display: strings.TrimSpace(persona), moneda: moneda}
			byKey[key] = item
		}
		if tipo == "me_deben" {
			item.meDeben = round2(item.meDeben + monto)
		} else {
			item.debo = round2(item.debo + monto)
		}
	}

	out := []map[string]any{}
	for _, a := range byKey {
		neto := round2(a.meDeben - a.debo)
		out = append(out, map[string]any{
			"persona":  a.display,
			"moneda":   a.moneda,
			"me_deben": a.meDeben,
			"debo":     a.debo,
			"neto":     neto,
		})
	}
	sort.Slice(out, func(i, j int) bool {
		return math.Abs(out[i]["neto"].(float64)) > math.Abs(out[j]["neto"].(float64))
	})
	return out, nil
}

func RegistrarAbonoDeuda(db *sql.DB, userID, debtID string, in models.DeudaAbonoInput) (map[string]any, error) {
	if in.Monto <= 0 || math.IsNaN(in.Monto) || math.IsInf(in.Monto, 0) {
		return nil, fmt.Errorf("El monto del abono debe ser mayor a cero.")
	}
	fecha := strings.TrimSpace(in.Fecha)
	if fecha == "" {
		fecha = config.LimaTodayStr()
	} else if _, err := models.ParseISODate(fecha); err != nil {
		return nil, err
	}
	mp := NormalizarMedioPago(in.MedioPago)
	nota := strings.TrimSpace(in.Nota)

	tx, err := db.Begin()
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()

	var persona, tipo, desc, moneda string
	var montoActual float64
	var activo int
	err = tx.QueryRow(
		`SELECT persona, tipo, descripcion, COALESCE(NULLIF(moneda, ''), 'PEN'), monto, activo
		 FROM debts WHERE id = ? AND user_id = ?`,
		debtID, userID,
	).Scan(&persona, &tipo, &desc, &moneda, &montoActual, &activo)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, fmt.Errorf("%w: Deuda no encontrada.", ErrNotFound)
	}
	if err != nil {
		return nil, err
	}
	if activo == 0 {
		return nil, fmt.Errorf("Esta deuda ya fue saldada.")
	}

	abono := round2(in.Monto)
	if abono > montoActual+0.01 {
		abono = round2(montoActual)
	}
	nuevoSaldo := round2(montoActual - abono)
	saldada := false
	if nuevoSaldo <= 0.009 {
		nuevoSaldo = 0
		saldada = true
	}

	var txIDArg any
	var createdTx *models.TransactionResponse
	if in.RegistrarEnFlujo {
		txTipo := "ingreso"
		txCat := "Extras"
		txDesc := fmt.Sprintf("Cobro de %s", persona)
		if tipo == "debo" {
			txTipo = "egreso"
			txCat = "Tarjetas"
			txDesc = fmt.Sprintf("Pago a %s", persona)
		}
		if desc != "" {
			txDesc += " · " + desc
		}
		if nota != "" {
			txDesc += " (" + nota + ")"
		}
		tr, err := InsertarTransaccionExec(tx, userID, abono, txTipo, txCat, txDesc, fecha, moneda, &abono, nil, mp)
		if err != nil {
			return nil, err
		}
		txIDArg = tr.ID
		createdTx = &tr
	}

	payID := NewShortID(16)
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	_, err = tx.Exec(
		`INSERT INTO debt_payments (id, user_id, debt_id, monto, medio_pago, fecha, nota, transaction_id, created_at)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		payID, userID, debtID, abono, mp, fecha, nota, txIDArg, now,
	)
	if err != nil {
		return nil, err
	}

	nuevoActivo := 1
	if saldada {
		nuevoActivo = 0
	}
	if _, err := tx.Exec("UPDATE debts SET monto = ?, activo = ? WHERE id = ? AND user_id = ?", nuevoSaldo, nuevoActivo, debtID, userID); err != nil {
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}

	out := map[string]any{
		"payment_id":  payID,
		"debt_id":     debtID,
		"persona":     persona,
		"abono":       abono,
		"medio_pago":  mp,
		"nuevo_saldo": nuevoSaldo,
		"saldada":     saldada,
	}
	if createdTx != nil {
		out["transaction"] = *createdTx
	}
	return out, nil
}

func ListarAbonosDeuda(db *sql.DB, userID, debtID string) ([]map[string]any, error) {
	rows, err := db.Query(
		`SELECT id, monto, medio_pago, fecha, nota, created_at
		 FROM debt_payments WHERE user_id = ? AND debt_id = ? ORDER BY fecha DESC, created_at DESC`,
		userID, debtID,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []map[string]any{}
	for rows.Next() {
		var id, mp, fecha, nota, createdAt string
		var monto float64
		if rows.Scan(&id, &monto, &mp, &fecha, &nota, &createdAt) == nil {
			out = append(out, map[string]any{
				"id": id, "monto": monto, "medio_pago": mp, "fecha": fecha, "nota": nota, "created_at": createdAt,
			})
		}
	}
	return out, nil
}

func CrearChanchita(db *sql.DB, userID string, in models.ChanchitaInput) (map[string]any, error) {
	concepto := strings.TrimSpace(in.Concepto)
	if concepto == "" {
		return nil, fmt.Errorf("Ingresa un concepto para la chanchita (ej: Pollería, Pichanga).")
	}
	if in.MontoTotal <= 0 {
		return nil, fmt.Errorf("El monto total debe ser mayor a cero.")
	}
	var validParts []models.ChanchitaParticipant
	for _, p := range in.Participantes {
		name := strings.TrimSpace(p.Persona)
		if name != "" {
			validParts = append(validParts, models.ChanchitaParticipant{
				Persona:  name,
				Monto:    p.Monto,
				Telefono: strings.TrimSpace(p.Telefono),
			})
		}
	}
	if len(validParts) == 0 {
		return nil, fmt.Errorf("Agrega al menos un amigo para dividir la chanchita.")
	}

	incluyeYo := true
	if in.IncluyeYo != nil {
		incluyeYo = *in.IncluyeYo
	}
	registrarMiGasto := true
	if in.RegistrarMiGasto != nil {
		registrarMiGasto = *in.RegistrarMiGasto
	}

	fecha := strings.TrimSpace(in.Fecha)
	if fecha == "" {
		fecha = config.LimaTodayStr()
	} else if _, err := models.ParseISODate(fecha); err != nil {
		return nil, err
	}
	fechaLim := strings.TrimSpace(in.FechaLimite)
	if fechaLim != "" {
		if _, err := models.ParseISODate(fechaLim); err != nil {
			return nil, err
		}
	}

	mp := NormalizarMedioPago(in.MedioPago)
	cat := NormalizarCategoria(in.Categoria, "egreso")
	if strings.TrimSpace(in.Categoria) == "" {
		cat = "Salidas"
	}

	// Determinar si hay montos personalizados o partes iguales
	customSum := 0.0
	hasCustom := false
	for _, p := range validParts {
		if p.Monto > 0 {
			hasCustom = true
			customSum += p.Monto
		}
	}

	var miParte float64
	if !hasCustom {
		divisor := float64(len(validParts))
		if incluyeYo {
			divisor += 1
		}
		cuota := round2(in.MontoTotal / divisor)
		for i := range validParts {
			validParts[i].Monto = cuota
		}
		if incluyeYo {
			miParte = round2(in.MontoTotal - cuota*float64(len(validParts)))
			if miParte <= 0 {
				miParte = cuota
			}
		}
	} else {
		if incluyeYo {
			miParte = round2(in.MontoTotal - customSum)
		}
	}

	tx, err := db.Begin()
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()

	grupoID := NewShortID(10)
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")

	var myTx *models.TransactionResponse
	if incluyeYo && registrarMiGasto && miParte > 0 {
		desc := fmt.Sprintf("Chanchita: %s (mi parte de S/ %.2f)", concepto, in.MontoTotal)
		tr, err := InsertarTransaccionExec(tx, userID, miParte, "egreso", cat, desc, fecha, "PEN", &miParte, nil, mp)
		if err != nil {
			return nil, err
		}
		myTx = &tr
	}

	createdDebts := []map[string]any{}
	for _, p := range validParts {
		if p.Monto <= 0 {
			continue
		}
		did := NewShortID(16)
		desc := fmt.Sprintf("Chanchita: %s", concepto)
		_, err := tx.Exec(
			`INSERT INTO debts (id, user_id, persona, monto, monto_inicial, moneda, tipo, descripcion, fecha_limite, telefono, grupo_chanchita, fecha_registro, activo)
			 VALUES (?, ?, ?, ?, ?, 'PEN', 'me_deben', ?, ?, ?, ?, ?, 1)`,
			did, userID, p.Persona, round2(p.Monto), round2(p.Monto), desc, fechaLim, p.Telefono, grupoID, now,
		)
		if err != nil {
			return nil, err
		}
		createdDebts = append(createdDebts, map[string]any{
			"id": did, "persona": p.Persona, "monto": round2(p.Monto), "tipo": "me_deben",
			"descripcion": desc, "fecha_limite": fechaLim, "telefono": p.Telefono, "grupo_chanchita": grupoID,
		})
	}

	if err := tx.Commit(); err != nil {
		return nil, err
	}

	out := map[string]any{
		"grupo_id":    grupoID,
		"concepto":    concepto,
		"monto_total": round2(in.MontoTotal),
		"mi_parte":    round2(miParte),
		"medio_pago":  mp,
		"deudas":      createdDebts,
	}
	if myTx != nil {
		out["transaction"] = *myTx
	}
	return out, nil
}

/* =====================================================
   PACK 3: PRESUPUESTOS (TOPES), METAS Y JUNTAS
   ===================================================== */

func normalizarPeriodoPresupuesto(p string) string {
	switch strings.ToLower(strings.TrimSpace(p)) {
	case "semanal", "week":
		return "semanal"
	case "quincenal", "quincena":
		return "quincenal"
	default:
		return "mensual"
	}
}

func periodoKeyActual(periodo string) string {
	start, end, _ := ScopeDateRangeLima(periodo)
	return periodo + ":" + start + ":" + end
}

func GuardarPresupuesto(db *sql.DB, userID string, in models.PresupuestoInput) (map[string]any, error) {
	if in.MontoLimite <= 0 {
		return nil, fmt.Errorf("El tope debe ser mayor a cero.")
	}
	cat := NormalizarCategoria(in.Categoria, "egreso")
	per := normalizarPeriodoPresupuesto(in.Periodo)
	id := NewShortID(16)
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	lim := round2(in.MontoLimite)

	_, err := db.Exec(
		`INSERT INTO budgets (id, user_id, categoria, monto_limite, periodo, alerta_enviada_periodo, updated_at)
		 VALUES (?, ?, ?, ?, ?, '', ?)
		 ON CONFLICT(user_id, categoria, periodo)
		 DO UPDATE SET monto_limite = excluded.monto_limite, updated_at = excluded.updated_at`,
		id, userID, cat, lim, per, now,
	)
	if err != nil {
		return nil, err
	}
	var actualID string
	_ = db.QueryRow("SELECT id FROM budgets WHERE user_id = ? AND categoria = ? AND periodo = ?", userID, cat, per).Scan(&actualID)
	return map[string]any{"id": actualID, "categoria": cat, "monto_limite": lim, "periodo": per}, nil
}

func ListarPresupuestosConUso(db *sql.DB, userID string) ([]map[string]any, error) {
	rows, err := db.Query(
		`SELECT id, categoria, monto_limite, periodo FROM budgets WHERE user_id = ? ORDER BY periodo, categoria`,
		userID,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	type brow struct {
		id, cat, per string
		lim          float64
	}
	var list []brow
	for rows.Next() {
		var b brow
		if rows.Scan(&b.id, &b.cat, &b.lim, &b.per) == nil {
			list = append(list, b)
		}
	}
	_ = rows.Close()

	out := []map[string]any{}
	for _, b := range list {
		start, end, label := ScopeDateRangeLima(b.per)
		var gastado float64
		_ = db.QueryRow(
			`SELECT COALESCE(SUM(monto), 0) FROM transactions
			 WHERE user_id = ? AND deleted_at IS NULL AND tipo = 'egreso' AND categoria = ? AND fecha >= ? AND fecha <= ?`,
			userID, b.cat, start, end,
		).Scan(&gastado)
		gastado = round2(gastado)
		pct := 0.0
		if b.lim > 0 {
			pct = round2((gastado / b.lim) * 100)
		}
		estado := "ok"
		if pct >= 100 {
			estado = "exceeded"
		} else if pct >= 80 {
			estado = "warning"
		}
		out = append(out, map[string]any{
			"id":            b.id,
			"categoria":     b.cat,
			"monto_limite":  b.lim,
			"periodo":       b.per,
			"periodo_label": label,
			"gastado":       gastado,
			"restante":      round2(b.lim - gastado),
			"porcentaje":    pct,
			"estado":        estado,
		})
	}
	return out, nil
}

func EliminarPresupuesto(db *sql.DB, userID, budgetID string) error {
	res, err := db.Exec("DELETE FROM budgets WHERE id = ? AND user_id = ?", budgetID, userID)
	if err != nil {
		return err
	}
	if n, _ := res.RowsAffected(); n == 0 {
		return fmt.Errorf("%w: Presupuesto no encontrado.", ErrNotFound)
	}
	return nil
}

// EvaluarAlertaPresupuesto retorna un mensaje si la categoría cruzó 80% o 100% en su periodo vigente.
func EvaluarAlertaPresupuesto(db *sql.DB, userID, categoria string) string {
	rows, err := db.Query("SELECT id, monto_limite, periodo, alerta_enviada_periodo FROM budgets WHERE user_id = ? AND categoria = ?", userID, categoria)
	if err != nil {
		return ""
	}
	defer rows.Close()
	type item struct {
		id, per, sent string
		lim           float64
	}
	var items []item
	for rows.Next() {
		var it item
		if rows.Scan(&it.id, &it.lim, &it.per, &it.sent) == nil {
			items = append(items, it)
		}
	}
	_ = rows.Close()

	var alerts []string
	for _, it := range items {
		start, end, label := ScopeDateRangeLima(it.per)
		var gastado float64
		_ = db.QueryRow(
			`SELECT COALESCE(SUM(monto), 0) FROM transactions
			 WHERE user_id = ? AND deleted_at IS NULL AND tipo = 'egreso' AND categoria = ? AND fecha >= ? AND fecha <= ?`,
			userID, categoria, start, end,
		).Scan(&gastado)
		pct := (gastado / it.lim) * 100
		level := ""
		if pct >= 100 {
			level = "100"
		} else if pct >= 80 {
			level = "80"
		}
		if level == "" {
			continue
		}
		token := periodoKeyActual(it.per) + ":" + level
		if it.sent == token {
			continue
		}
		_, _ = db.Exec("UPDATE budgets SET alerta_enviada_periodo = ? WHERE id = ? AND user_id = ?", token, it.id, userID)
		if level == "100" {
			alerts = append(alerts, fmt.Sprintf("🚨 Superaste tu tope de *%s* (%s): S/ %.2f de S/ %.2f (%.0f%%).", categoria, label, gastado, it.lim, pct))
		} else {
			alerts = append(alerts, fmt.Sprintf("⚠️ Llevas %.0f%% de tu tope de *%s* (%s): S/ %.2f de S/ %.2f.", pct, categoria, label, gastado, it.lim))
		}
	}
	return strings.Join(alerts, "\n")
}

func advanceGoalDate(dateStr, freq string) string {
	t, err := models.ParseISODate(dateStr)
	if err != nil {
		return dateStr
	}
	switch strings.ToLower(strings.TrimSpace(freq)) {
	case "semanal":
		return t.AddDate(0, 0, 7).Format("2006-01-02")
	case "quincenal":
		return t.AddDate(0, 0, 15).Format("2006-01-02")
	default:
		return t.AddDate(0, 1, 0).Format("2006-01-02")
	}
}

func CrearMetaOJunta(db *sql.DB, userID string, in models.MetaAhorroInput) (map[string]any, error) {
	nombre := strings.TrimSpace(in.Nombre)
	if nombre == "" {
		return nil, fmt.Errorf("Ingresa un nombre para la meta o junta.")
	}
	kind := strings.ToLower(strings.TrimSpace(in.Kind))
	if kind != "junta" {
		kind = "meta"
	}
	if in.MontoObjetivo <= 0 {
		return nil, fmt.Errorf("El monto objetivo debe ser mayor a cero.")
	}
	mon := strings.ToUpper(strings.TrimSpace(in.Moneda))
	if mon != "USD" && mon != "EUR" {
		mon = "PEN"
	}
	freq := strings.ToLower(strings.TrimSpace(in.Frecuencia))
	if freq != "semanal" && freq != "quincenal" && freq != "mensual" {
		freq = "mensual"
	}
	fechaObj := strings.TrimSpace(in.FechaObjetivo)
	if fechaObj != "" {
		if _, err := models.ParseISODate(fechaObj); err != nil {
			return nil, err
		}
	}
	proxFecha := strings.TrimSpace(in.ProximaFecha)
	if proxFecha != "" {
		if _, err := models.ParseISODate(proxFecha); err != nil {
			return nil, err
		}
	}
	id := NewShortID(16)
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	actual := round2(math.Max(0, in.MontoActual))
	obj := round2(in.MontoObjetivo)
	cuota := round2(math.Max(0, in.CuotaPeriodica))

	_, err := db.Exec(
		`INSERT INTO savings_goals (id, user_id, kind, nombre, monto_objetivo, monto_actual, cuota_periodica, frecuencia, moneda, fecha_objetivo, proxima_fecha, turno_junta, total_participantes, notas, activo, created_at, updated_at)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)`,
		id, userID, kind, nombre, obj, actual, cuota, freq, mon, fechaObj, proxFecha, in.TurnoJunta, in.TotalParticipantes, strings.TrimSpace(in.Notas), now, now,
	)
	if err != nil {
		return nil, err
	}
	return map[string]any{
		"id": id, "kind": kind, "nombre": nombre, "monto_objetivo": obj, "monto_actual": actual,
		"cuota_periodica": cuota, "frecuencia": freq, "moneda": mon, "fecha_objetivo": fechaObj,
		"proxima_fecha": proxFecha, "turno_junta": in.TurnoJunta, "total_participantes": in.TotalParticipantes,
		"notas": strings.TrimSpace(in.Notas), "porcentaje": round2(math.Min(100, (actual/obj)*100)),
	}, nil
}

func ListarMetasYJuntas(db *sql.DB, userID string) ([]map[string]any, error) {
	rows, err := db.Query(
		`SELECT id, kind, nombre, monto_objetivo, monto_actual, cuota_periodica, frecuencia, moneda,
		        fecha_objetivo, proxima_fecha, turno_junta, total_participantes, notas, created_at
		 FROM savings_goals WHERE user_id = ? AND activo = 1 ORDER BY kind ASC, created_at DESC`,
		userID,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []map[string]any{}
	for rows.Next() {
		var id, kind, nombre, freq, mon, fObj, pFecha, notas, createdAt string
		var obj, act, cuota float64
		var turno, totalP int
		if rows.Scan(&id, &kind, &nombre, &obj, &act, &cuota, &freq, &mon, &fObj, &pFecha, &turno, &totalP, &notas, &createdAt) == nil {
			pct := 0.0
			if obj > 0 {
				pct = round2(math.Min(100, (act/obj)*100))
			}
			out = append(out, map[string]any{
				"id": id, "kind": kind, "nombre": nombre, "monto_objetivo": round2(obj),
				"monto_actual": round2(act), "restante": round2(math.Max(0, obj-act)),
				"cuota_periodica": round2(cuota), "frecuencia": freq, "moneda": mon,
				"fecha_objetivo": fObj, "proxima_fecha": pFecha, "turno_junta": turno,
				"total_participantes": totalP, "notas": notas, "porcentaje": pct, "created_at": createdAt,
			})
		}
	}
	return out, nil
}

func AportarMetaOJunta(db *sql.DB, userID, goalID string, in models.MetaAporteInput) (map[string]any, error) {
	if in.Monto <= 0 {
		return nil, fmt.Errorf("El aporte debe ser mayor a cero.")
	}
	tx, err := db.Begin()
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()

	var kind, nombre, freq, mon, proxFecha string
	var obj, act float64
	err = tx.QueryRow(
		`SELECT kind, nombre, frecuencia, moneda, proxima_fecha, monto_objetivo, monto_actual
		 FROM savings_goals WHERE id = ? AND user_id = ? AND activo = 1`,
		goalID, userID,
	).Scan(&kind, &nombre, &freq, &mon, &proxFecha, &obj, &act)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, fmt.Errorf("%w: Meta o junta no encontrada.", ErrNotFound)
	}
	if err != nil {
		return nil, err
	}

	nuevoActual := round2(act + in.Monto)
	nuevaFecha := proxFecha
	if in.AvanzarFecha && proxFecha != "" {
		nuevaFecha = advanceGoalDate(proxFecha, freq)
	}
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	_, err = tx.Exec(
		"UPDATE savings_goals SET monto_actual = ?, proxima_fecha = ?, updated_at = ? WHERE id = ? AND user_id = ?",
		nuevoActual, nuevaFecha, now, goalID, userID,
	)
	if err != nil {
		return nil, err
	}

	var createdTx *models.TransactionResponse
	if in.RegistrarEnFlujo {
		mp := NormalizarMedioPago(in.MedioPago)
		lbl := "Aporte a meta"
		if kind == "junta" {
			lbl = "Cuota de junta"
		}
		amt := round2(in.Monto)
		tr, err := InsertarTransaccionExec(tx, userID, amt, "egreso", "Ahorro", fmt.Sprintf("%s: %s", lbl, nombre), config.LimaTodayStr(), mon, &amt, nil, mp)
		if err != nil {
			return nil, err
		}
		createdTx = &tr
	}

	if err := tx.Commit(); err != nil {
		return nil, err
	}
	out := map[string]any{
		"id": goalID, "nombre": nombre, "kind": kind, "monto_actual": nuevoActual,
		"monto_objetivo": obj, "proxima_fecha": nuevaFecha,
		"porcentaje": round2(math.Min(100, (nuevoActual/obj)*100)),
	}
	if createdTx != nil {
		out["transaction"] = *createdTx
	}
	return out, nil
}

func EliminarMetaOJunta(db *sql.DB, userID, goalID string) error {
	res, err := db.Exec("UPDATE savings_goals SET activo = 0 WHERE id = ? AND user_id = ? AND activo = 1", goalID, userID)
	if err != nil {
		return err
	}
	if n, _ := res.RowsAffected(); n == 0 {
		return fmt.Errorf("%w: Meta o junta no encontrada.", ErrNotFound)
	}
	return nil
}

/* =====================================================
   PACK 4: TARJETAS DE CRÉDITO Y CUOTAS SIN INTERESES
   ===================================================== */

func nextDayOfMonthLima(day int) (string, int) {
	now := config.LimaNow()
	y, m, d := now.Date()
	loc := now.Location()
	clamp := func(yr int, mo time.Month, dy int) time.Time {
		last := time.Date(yr, mo+1, 0, 0, 0, 0, 0, loc).Day()
		if dy > last {
			dy = last
		}
		return time.Date(yr, mo, dy, 0, 0, 0, 0, loc)
	}
	target := clamp(y, m, day)
	today := time.Date(y, m, d, 0, 0, 0, 0, loc)
	if target.Before(today) {
		target = clamp(y, m+1, day)
	}
	daysLeft := int(target.Sub(today).Hours() / 24)
	return target.Format("2006-01-02"), daysLeft
}

func CrearTarjetaCredito(db *sql.DB, userID string, in models.TarjetaCreditoInput) (map[string]any, error) {
	nombre := strings.TrimSpace(in.Nombre)
	if nombre == "" {
		return nil, fmt.Errorf("Ingresa un alias para la tarjeta (ej: BCP Visa Clásica).")
	}
	if in.DiaCierre < 1 || in.DiaCierre > 31 || in.DiaPago < 1 || in.DiaPago > 31 {
		return nil, fmt.Errorf("Los días de cierre y pago deben estar entre 1 y 31.")
	}
	mon := strings.ToUpper(strings.TrimSpace(in.Moneda))
	if mon != "USD" {
		mon = "PEN"
	}
	id := NewShortID(16)
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	_, err := db.Exec(
		`INSERT INTO credit_cards (id, user_id, nombre, banco, linea_credito, dia_cierre, dia_pago, moneda, activo, created_at)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)`,
		id, userID, nombre, strings.TrimSpace(in.Banco), round2(math.Max(0, in.LineaCredito)), in.DiaCierre, in.DiaPago, mon, now,
	)
	if err != nil {
		return nil, err
	}
	proxPago, dias := nextDayOfMonthLima(in.DiaPago)
	return map[string]any{
		"id": id, "nombre": nombre, "banco": strings.TrimSpace(in.Banco), "linea_credito": round2(math.Max(0, in.LineaCredito)),
		"dia_cierre": in.DiaCierre, "dia_pago": in.DiaPago, "moneda": mon, "proximo_pago": proxPago, "dias_para_pago": dias,
		"cuotas": []map[string]any{}, "cuota_mensual_pen": 0.0, "cuota_mensual_usd": 0.0, "saldo_pendiente_pen": 0.0, "saldo_pendiente_usd": 0.0,
	}, nil
}

func ListarTarjetasConCuotas(db *sql.DB, userID string) (map[string]any, error) {
	rows, err := db.Query(
		`SELECT id, nombre, banco, linea_credito, dia_cierre, dia_pago, moneda
		 FROM credit_cards WHERE user_id = ? AND activo = 1 ORDER BY created_at DESC`,
		userID,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	type cardRow struct {
		id, nombre, banco, moneda string
		linea                     float64
		cierre, pago              int
	}
	var cards []cardRow
	for rows.Next() {
		var c cardRow
		if rows.Scan(&c.id, &c.nombre, &c.banco, &c.linea, &c.cierre, &c.pago, &c.moneda) == nil {
			cards = append(cards, c)
		}
	}
	_ = rows.Close()

	instRows, err := db.Query(
		`SELECT id, card_id, descripcion, monto_total, moneda, cuotas_totales, cuotas_pagadas, monto_cuota, fecha_compra
		 FROM card_installments WHERE user_id = ? AND activo = 1 ORDER BY created_at DESC`,
		userID,
	)
	if err != nil {
		return nil, err
	}
	defer instRows.Close()

	instByCard := map[string][]map[string]any{}
	var totalMensualPEN, totalMensualUSD, totalPendPEN, totalPendUSD float64
	for instRows.Next() {
		var id, cardID, desc, mon, fecha string
		var total, cuota float64
		var totC, pagC int
		if instRows.Scan(&id, &cardID, &desc, &total, &mon, &totC, &pagC, &cuota, &fecha) != nil {
			continue
		}
		restC := totC - pagC
		if restC < 0 {
			restC = 0
		}
		pend := round2(float64(restC) * cuota)
		if mon == "USD" {
			totalMensualUSD = round2(totalMensualUSD + cuota)
			totalPendUSD = round2(totalPendUSD + pend)
		} else {
			totalMensualPEN = round2(totalMensualPEN + cuota)
			totalPendPEN = round2(totalPendPEN + pend)
		}
		instByCard[cardID] = append(instByCard[cardID], map[string]any{
			"id": id, "card_id": cardID, "descripcion": desc, "monto_total": round2(total),
			"moneda": mon, "cuotas_totales": totC, "cuotas_pagadas": pagC, "cuotas_restantes": restC,
			"monto_cuota": round2(cuota), "saldo_pendiente": pend, "fecha_compra": fecha,
		})
	}

	outCards := []map[string]any{}
	for _, c := range cards {
		proxPago, dias := nextDayOfMonthLima(c.pago)
		proxCierre, _ := nextDayOfMonthLima(c.cierre)
		list := instByCard[c.id]
		if list == nil {
			list = []map[string]any{}
		}
		var mPEN, mUSD, pPEN, pUSD float64
		for _, it := range list {
			if it["moneda"] == "USD" {
				mUSD = round2(mUSD + it["monto_cuota"].(float64))
				pUSD = round2(pUSD + it["saldo_pendiente"].(float64))
			} else {
				mPEN = round2(mPEN + it["monto_cuota"].(float64))
				pPEN = round2(pPEN + it["saldo_pendiente"].(float64))
			}
		}
		outCards = append(outCards, map[string]any{
			"id": c.id, "nombre": c.nombre, "banco": c.banco, "linea_credito": round2(c.linea),
			"dia_cierre": c.cierre, "dia_pago": c.pago, "moneda": c.moneda,
			"proximo_cierre": proxCierre, "proximo_pago": proxPago, "dias_para_pago": dias,
			"cuotas": list, "cuota_mensual_pen": mPEN, "cuota_mensual_usd": mUSD,
			"saldo_pendiente_pen": pPEN, "saldo_pendiente_usd": pUSD,
		})
	}

	return map[string]any{
		"tarjetas":            outCards,
		"cuota_mensual_pen":   totalMensualPEN,
		"cuota_mensual_usd":   totalMensualUSD,
		"saldo_pendiente_pen": totalPendPEN,
		"saldo_pendiente_usd": totalPendUSD,
	}, nil
}

func EliminarTarjetaCredito(db *sql.DB, userID, cardID string) error {
	res, err := db.Exec("UPDATE credit_cards SET activo = 0 WHERE id = ? AND user_id = ? AND activo = 1", cardID, userID)
	if err != nil {
		return err
	}
	if n, _ := res.RowsAffected(); n == 0 {
		return fmt.Errorf("%w: Tarjeta no encontrada.", ErrNotFound)
	}
	_, _ = db.Exec("UPDATE card_installments SET activo = 0 WHERE card_id = ? AND user_id = ?", cardID, userID)
	return nil
}

func AgregarCuotaTarjeta(db *sql.DB, userID, cardID string, in models.CuotaTarjetaInput) (map[string]any, error) {
	var exists string
	if err := db.QueryRow("SELECT id FROM credit_cards WHERE id = ? AND user_id = ? AND activo = 1", cardID, userID).Scan(&exists); errors.Is(err, sql.ErrNoRows) {
		return nil, fmt.Errorf("%w: Tarjeta no encontrada.", ErrNotFound)
	}
	desc := strings.TrimSpace(in.Descripcion)
	if desc == "" {
		return nil, fmt.Errorf("Ingresa una descripción de la compra en cuotas.")
	}
	if in.MontoTotal <= 0 {
		return nil, fmt.Errorf("El monto total debe ser mayor a cero.")
	}
	if in.CuotasTotales < 1 || in.CuotasTotales > 60 {
		return nil, fmt.Errorf("El número de cuotas debe estar entre 1 y 60.")
	}
	pagadas := in.CuotasPagadas
	if pagadas < 0 {
		pagadas = 0
	}
	if pagadas >= in.CuotasTotales {
		return nil, fmt.Errorf("Las cuotas pagadas deben ser menores al total de cuotas.")
	}
	mon := strings.ToUpper(strings.TrimSpace(in.Moneda))
	if mon != "USD" {
		mon = "PEN"
	}
	fecha := strings.TrimSpace(in.FechaCompra)
	if fecha == "" {
		fecha = config.LimaTodayStr()
	} else if _, err := models.ParseISODate(fecha); err != nil {
		return nil, err
	}
	cuota := round2(in.MontoTotal / float64(in.CuotasTotales))
	id := NewShortID(16)
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	_, err := db.Exec(
		`INSERT INTO card_installments (id, user_id, card_id, descripcion, monto_total, moneda, cuotas_totales, cuotas_pagadas, monto_cuota, fecha_compra, activo, created_at)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)`,
		id, userID, cardID, desc, round2(in.MontoTotal), mon, in.CuotasTotales, pagadas, cuota, fecha, now,
	)
	if err != nil {
		return nil, err
	}
	return map[string]any{
		"id": id, "card_id": cardID, "descripcion": desc, "monto_total": round2(in.MontoTotal),
		"moneda": mon, "cuotas_totales": in.CuotasTotales, "cuotas_pagadas": pagadas,
		"cuotas_restantes": in.CuotasTotales - pagadas, "monto_cuota": cuota, "fecha_compra": fecha,
	}, nil
}

func PagarCuotaTarjeta(db *sql.DB, httpClient *http.Client, cache *CurrencyCache, userID, instID string, in models.PagarCuotaTarjetaInput) (map[string]any, error) {
	tx, err := db.Begin()
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()

	var cardName, desc, mon string
	var totC, pagC int
	var cuota float64
	err = tx.QueryRow(
		`SELECT c.nombre, i.descripcion, i.moneda, i.cuotas_totales, i.cuotas_pagadas, i.monto_cuota
		 FROM card_installments i
		 JOIN credit_cards c ON c.id = i.card_id
		 WHERE i.id = ? AND i.user_id = ? AND i.activo = 1`,
		instID, userID,
	).Scan(&cardName, &desc, &mon, &totC, &pagC, &cuota)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, fmt.Errorf("%w: Compra en cuotas no encontrada.", ErrNotFound)
	}
	if err != nil {
		return nil, err
	}

	nuevoPag := pagC + 1
	activo := 1
	completado := false
	if nuevoPag >= totC {
		nuevoPag = totC
		activo = 0
		completado = true
	}
	if _, err := tx.Exec("UPDATE card_installments SET cuotas_pagadas = ?, activo = ? WHERE id = ? AND user_id = ?", nuevoPag, activo, instID, userID); err != nil {
		return nil, err
	}

	var createdTx *models.TransactionResponse
	if in.RegistrarEnFlujo {
		mp := NormalizarMedioPago(in.MedioPago)
		if strings.TrimSpace(in.MedioPago) == "" {
			mp = "Transferencia"
		}
		montoPEN := cuota
		txDesc := fmt.Sprintf("Cuota %d/%d · %s (%s)", nuevoPag, totC, desc, cardName)
		if mon == "USD" {
			tasa := ConsultarTipoCambio(httpClient, cache, "USD", "PEN", config.LimaTodayStr())
			montoPEN = round2(cuota * tasa)
			txDesc = fmt.Sprintf("%s [Equiv. a USD %.2f T.C. %.4f]", txDesc, cuota, tasa)
		}
		tr, err := InsertarTransaccionExec(tx, userID, montoPEN, "egreso", "Tarjetas", txDesc, config.LimaTodayStr(), mon, &cuota, nil, mp)
		if err != nil {
			return nil, err
		}
		createdTx = &tr
	}

	if err := tx.Commit(); err != nil {
		return nil, err
	}
	out := map[string]any{
		"id": instID, "cuotas_pagadas": nuevoPag, "cuotas_totales": totC, "completado": completado,
	}
	if createdTx != nil {
		out["transaction"] = *createdTx
	}
	return out, nil
}

func EliminarCuotaTarjeta(db *sql.DB, userID, instID string) error {
	res, err := db.Exec("UPDATE card_installments SET activo = 0 WHERE id = ? AND user_id = ? AND activo = 1", instID, userID)
	if err != nil {
		return err
	}
	if n, _ := res.RowsAffected(); n == 0 {
		return fmt.Errorf("%w: Compra en cuotas no encontrada.", ErrNotFound)
	}
	return nil
}
