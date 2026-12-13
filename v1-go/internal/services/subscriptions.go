package services

import (
	"database/sql"
	"errors"
	"fmt"
	"math"
	"net/http"
	"strings"
	"time"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/models"
)

func daysInMonth(year int, month time.Month) int {
	return time.Date(year, month+1, 0, 0, 0, 0, 0, time.UTC).Day()
}

func EquivalentMonthlyAmount(amount float64, interval int, unit string) float64 {
	if interval < 1 {
		interval = 1
	}
	switch unit {
	case "week":
		return amount * 52.0 / (float64(interval) * 12.0)
	case "month":
		return amount / float64(interval)
	case "year":
		return amount / (float64(interval) * 12.0)
	default:
		return amount
	}
}

func SiguienteFechaCobro(dueDate string, interval int, unit string, anchorDay int, anchorIsMonthEnd bool) (time.Time, error) {
	current, err := models.ParseISODate(dueDate)
	if err != nil {
		return time.Time{}, err
	}
	if unit == "week" {
		return current.AddDate(0, 0, 7*interval), nil
	}
	var year int
	var month time.Month
	if unit == "month" {
		idx := current.Year()*12 + (int(current.Month()) - 1) + interval
		year = idx / 12
		if idx < 0 && idx%12 != 0 {
			year--
		}
		month = time.Month(idx - year*12 + 1)
	} else if unit == "year" {
		year = current.Year() + interval
		month = current.Month()
	} else {
		return time.Time{}, fmt.Errorf("La frecuencia guardada no es válida.")
	}
	lastDay := daysInMonth(year, month)
	day := anchorDay
	if anchorIsMonthEnd || day > lastDay {
		if anchorIsMonthEnd {
			day = lastDay
		} else {
			day = lastDay
		}
	}
	return time.Date(year, month, day, 0, 0, 0, 0, time.UTC), nil
}

type PreparedSubscription struct {
	ServiceName        string `json:"service_name"`
	PlanName           string `json:"plan_name"`
	Amount             float64 `json:"amount"`
	Currency           string `json:"currency"`
	BillingInterval    int    `json:"billing_interval"`
	BillingUnit        string `json:"billing_unit"`
	NextDue            string `json:"next_due"`
	StartDate          string `json:"start_date"`
	AnchorDay          int    `json:"anchor_day"`
	AnchorIsMonthEnd   int    `json:"anchor_is_month_end"`
	Category           string `json:"category"`
	ReminderDaysBefore int    `json:"reminder_days_before"`
	Notes              string `json:"notes"`
}

func PrepareSubscription(in models.SuscripcionInput) (PreparedSubscription, error) {
	serviceName := strings.TrimSpace(in.ServiceName)
	if serviceName == "" {
		return PreparedSubscription{}, fmt.Errorf("Indica el nombre del servicio.")
	}
	if len([]rune(serviceName)) > 80 {
		return PreparedSubscription{}, fmt.Errorf("El nombre del servicio no puede superar 80 caracteres.")
	}
	planName := strings.TrimSpace(in.PlanName)
	notes := strings.TrimSpace(in.Notes)
	if len([]rune(planName)) > 80 || len([]rune(notes)) > 500 {
		return PreparedSubscription{}, fmt.Errorf("El plan admite hasta 80 caracteres y las notas hasta 500.")
	}
	amount := math.Round(in.Amount*100) / 100
	if math.IsNaN(amount) || amount <= 0 {
		return PreparedSubscription{}, fmt.Errorf("El importe debe ser mayor que cero.")
	}
	currency := strings.ToUpper(strings.TrimSpace(in.Currency))
	if currency == "" {
		currency = "PEN"
	}
	if currency != "PEN" && currency != "USD" && currency != "EUR" {
		return PreparedSubscription{}, fmt.Errorf("La moneda debe ser PEN, USD o EUR.")
	}

	unit := strings.ToLower(strings.TrimSpace(in.BillingUnit))
	if unit == "" {
		unit = "month"
	}
	aliases := map[string]string{
		"weekly": "week", "semanal": "week", "semanalmente": "week",
		"monthly": "month", "mensual": "month", "mensualmente": "month",
		"quarterly": "quarter", "trimestral": "quarter", "trimestralmente": "quarter",
		"yearly": "year", "annual": "year", "anual": "year", "anualmente": "year",
	}
	if mapped, ok := aliases[unit]; ok {
		unit = mapped
	}
	interval := in.BillingInterval
	if interval == 0 {
		interval = 1
	}
	if unit == "quarter" {
		unit = "month"
		if interval == 1 {
			interval = 3
		}
	}
	if unit != "week" && unit != "month" && unit != "year" {
		return PreparedSubscription{}, fmt.Errorf("La frecuencia debe ser semanal, mensual o anual.")
	}
	maxInt := 52
	if unit == "month" {
		maxInt = 12
	} else if unit == "year" {
		maxInt = 5
	}
	if interval < 1 || interval > maxInt {
		return PreparedSubscription{}, fmt.Errorf("El intervalo debe estar entre 1 y %d.", maxInt)
	}

	nextDue, err := models.ParseISODate(in.NextDue)
	if err != nil {
		return PreparedSubscription{}, err
	}
	startDateStr := strings.TrimSpace(in.StartDate)
	if startDateStr == "" {
		startDateStr = config.LimaTodayStr()
	}
	startDate, err := models.ParseISODate(startDateStr)
	if err != nil {
		return PreparedSubscription{}, err
	}

	category := strings.TrimSpace(in.Category)
	if category == "" {
		category = "Entretenimiento"
	}
	validCat := false
	for _, c := range models.CategoriasPermitidas {
		if c == category {
			validCat = true
			break
		}
	}
	if !validCat {
		return PreparedSubscription{}, fmt.Errorf("La categoría seleccionada no es válida.")
	}
	remDays := 3
	if in.ReminderDaysBefore != nil {
		remDays = *in.ReminderDaysBefore
	}
	if remDays < 0 || remDays > 30 {
		return PreparedSubscription{}, fmt.Errorf("El aviso puede programarse entre 0 y 30 días antes.")
	}

	lastDay := daysInMonth(nextDue.Year(), nextDue.Month())
	isMonthEnd := 0
	if nextDue.Day() == lastDay {
		isMonthEnd = 1
	}
	return PreparedSubscription{
		ServiceName:        serviceName,
		PlanName:           planName,
		Amount:             amount,
		Currency:           currency,
		BillingInterval:    interval,
		BillingUnit:        unit,
		NextDue:            nextDue.Format("2006-01-02"),
		StartDate:          startDate.Format("2006-01-02"),
		AnchorDay:          nextDue.Day(),
		AnchorIsMonthEnd:   isMonthEnd,
		Category:           category,
		ReminderDaysBefore: remDays,
		Notes:              notes,
	}, nil
}

func scanSubscription(scanner interface{ Scan(...any) error }) (map[string]any, error) {
	var id, userID, service, plan, curr, unit, nextDue, startDate, cat, status, notes, createdAt, updatedAt string
	var amount float64
	var interval, anchorDay, anchorEnd, remDays int
	if err := scanner.Scan(
		&id, &userID, &service, &plan, &amount, &curr, &interval, &unit, &nextDue, &startDate,
		&anchorDay, &anchorEnd, &cat, &remDays, &status, &notes, &createdAt, &updatedAt,
	); err != nil {
		return nil, err
	}
	monthlyEq := math.Round(EquivalentMonthlyAmount(amount, interval, unit)*100) / 100
	return map[string]any{
		"id": id, "user_id": userID, "service_name": service, "plan_name": plan, "amount": amount,
		"currency": curr, "billing_interval": interval, "billing_unit": unit,
		"next_due": nextDue, "start_date": startDate, "anchor_day": anchorDay,
		"anchor_is_month_end": anchorEnd, "category": cat,
		"reminder_days_before": remDays, "status": status, "notes": notes,
		"created_at": createdAt, "updated_at": updatedAt, "monthly_equivalent": monthlyEq,
	}, nil
}

const subCols = "id, user_id, service_name, plan_name, amount, currency, billing_interval, billing_unit, next_due, start_date, anchor_day, anchor_is_month_end, category, reminder_days_before, status, notes, created_at, updated_at"

func InsertSubscriptionExec(exec sqlExecutor, queryRow func(string, ...any) *sql.Row, userID string, p PreparedSubscription) (map[string]any, error) {
	if strings.TrimSpace(userID) == "" {
		return nil, fmt.Errorf("Usuario requerido.")
	}
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	subID := NewShortID(16)
	_, err := exec.Exec(
		`INSERT INTO subscriptions (
			id, user_id, service_name, plan_name, amount, currency, billing_interval,
			billing_unit, next_due, start_date, anchor_day, anchor_is_month_end,
			category, reminder_days_before, status, notes, created_at, updated_at
		) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)`,
		subID, userID, p.ServiceName, p.PlanName, p.Amount, p.Currency, p.BillingInterval,
		p.BillingUnit, p.NextDue, p.StartDate, p.AnchorDay, p.AnchorIsMonthEnd,
		p.Category, p.ReminderDaysBefore, p.Notes, now, now,
	)
	if err != nil {
		return nil, err
	}
	return scanSubscription(queryRow("SELECT "+subCols+" FROM subscriptions WHERE id = ? AND user_id = ?", subID, userID))
}

func CrearSuscripcion(db *sql.DB, userID string, in models.SuscripcionInput) (map[string]any, error) {
	prep, err := PrepareSubscription(in)
	if err != nil {
		return nil, err
	}
	return InsertSubscriptionExec(db, db.QueryRow, userID, prep)
}

func ObtenerSuscripcion(db *sql.DB, userID, id string) (map[string]any, error) {
	m, err := scanSubscription(db.QueryRow("SELECT "+subCols+" FROM subscriptions WHERE id = ? AND user_id = ?", id, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	return m, err
}

func ListarSuscripciones(db *sql.DB, userID string) ([]map[string]any, error) {
	rows, err := db.Query(
		`SELECT ` + subCols + ` FROM subscriptions
		 WHERE user_id = ?
		 ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END,
		          next_due ASC, service_name COLLATE NOCASE ASC`,
		userID,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []map[string]any{}
	for rows.Next() {
		if m, err := scanSubscription(rows); err == nil {
			out = append(out, m)
		}
	}
	return out, nil
}

func ActualizarSuscripcion(db *sql.DB, userID, id string, in models.SuscripcionInput) (map[string]any, error) {
	p, err := PrepareSubscription(in)
	if err != nil {
		return nil, err
	}
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	res, err := db.Exec(
		`UPDATE subscriptions SET
			service_name = ?, plan_name = ?, amount = ?, currency = ?,
			billing_interval = ?, billing_unit = ?, next_due = ?, start_date = ?,
			anchor_day = ?, anchor_is_month_end = ?, category = ?,
			reminder_days_before = ?, notes = ?, updated_at = ?
		 WHERE id = ? AND user_id = ?`,
		p.ServiceName, p.PlanName, p.Amount, p.Currency, p.BillingInterval,
		p.BillingUnit, p.NextDue, p.StartDate, p.AnchorDay, p.AnchorIsMonthEnd,
		p.Category, p.ReminderDaysBefore, p.Notes, now, id, userID,
	)
	if err != nil {
		return nil, err
	}
	if n, _ := res.RowsAffected(); n == 0 {
		return nil, fmt.Errorf("%w: No se encontró esa suscripción.", ErrNotFound)
	}
	return ObtenerSuscripcion(db, userID, id)
}

func CambiarEstadoSuscripcion(db *sql.DB, userID, id, status string) (map[string]any, error) {
	if status != "active" && status != "paused" && status != "cancelled" {
		return nil, fmt.Errorf("El estado debe ser active, paused o cancelled.")
	}
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	res, err := db.Exec("UPDATE subscriptions SET status = ?, updated_at = ? WHERE id = ? AND user_id = ?", status, now, id, userID)
	if err != nil {
		return nil, err
	}
	if n, _ := res.RowsAffected(); n == 0 {
		return nil, fmt.Errorf("%w: No se encontró esa suscripción.", ErrNotFound)
	}
	return ObtenerSuscripcion(db, userID, id)
}

func ResumenSuscripciones(db *sql.DB, userID string) (map[string]any, error) {
	subs, err := ListarSuscripciones(db, userID)
	if err != nil {
		return nil, err
	}
	today, _ := models.ParseISODate(config.LimaTodayStr())
	monthly := map[string]float64{}
	annual := map[string]float64{}
	activeCount := 0
	next7, next30, overdue := 0, 0, 0
	for _, s := range subs {
		if s["status"] != "active" {
			continue
		}
		activeCount++
		curr, _ := s["currency"].(string)
		mEq, _ := s["monthly_equivalent"].(float64)
		monthly[curr] += mEq
		annual[curr] += mEq * 12.0
		if nd, ok := s["next_due"].(string); ok {
			if due, err := models.ParseISODate(nd); err == nil {
				days := int(due.Sub(today).Hours() / 24)
				if days < 0 {
					overdue++
				}
				if days >= 0 && days <= 7 {
					next7++
				}
				if days >= 0 && days <= 30 {
					next30++
				}
			}
		}
	}
	for k, v := range monthly {
		monthly[k] = math.Round(v*100) / 100
	}
	for k, v := range annual {
		annual[k] = math.Round(v*100) / 100
	}
	return map[string]any{
		"active_count":     activeCount,
		"monthly_totals":   monthly,
		"annual_totals":    annual,
		"upcoming_7_days":  next7,
		"upcoming_30_days": next30,
		"overdue":          overdue,
	}, nil
}

func HistorialPagos(db *sql.DB, userID, subscriptionID string, limit int) ([]map[string]any, error) {
	if limit < 1 {
		limit = 1
	} else if limit > 500 {
		limit = 500
	}
	var exists string
	if err := db.QueryRow("SELECT id FROM subscriptions WHERE id = ? AND user_id = ?", subscriptionID, userID).Scan(&exists); errors.Is(err, sql.ErrNoRows) {
		return nil, fmt.Errorf("%w: No se encontró esa suscripción.", ErrNotFound)
	}
	rows, err := db.Query(
		`SELECT p.id, p.subscription_id, p.cycle_due_date, p.paid_date, p.amount_original,
		        p.currency_original, p.amount_pen, p.exchange_rate, p.transaction_id,
		        p.source_message_id, p.created_at, t.categoria, t.descripcion
		 FROM subscription_payments p
		 JOIN transactions t ON t.id = p.transaction_id
		 WHERE p.subscription_id = ? AND p.user_id = ?
		 ORDER BY p.paid_date DESC, p.created_at DESC LIMIT ?`,
		subscriptionID, userID, limit,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []map[string]any{}
	for rows.Next() {
		var id, subID, cycleDue, paidDate, currOrig, txID, createdAt, cat, desc string
		var amtOrig, amtPen, rate float64
		var srcMsg sql.NullString
		if err := rows.Scan(&id, &subID, &cycleDue, &paidDate, &amtOrig, &currOrig, &amtPen, &rate, &txID, &srcMsg, &createdAt, &cat, &desc); err == nil {
			var sm any
			if srcMsg.Valid {
				sm = srcMsg.String
			}
			out = append(out, map[string]any{
				"id": id, "subscription_id": subID, "cycle_due_date": cycleDue,
				"paid_date": paidDate, "amount_original": amtOrig, "currency_original": currOrig,
				"amount_pen": amtPen, "exchange_rate": rate, "transaction_id": txID,
				"source_message_id": sm, "created_at": createdAt, "categoria": cat, "descripcion": desc,
			})
		}
	}
	return out, nil
}

func findExistingPayment(q interface{ QueryRow(string, ...any) *sql.Row }, userID, subID, cycleDue, srcMsg string) (map[string]any, error) {
	var row *sql.Row
	var id, subscriptionID, cycleDueDate, paidDate, currOrig, txID, createdAt string
	var amtOrig, amtPen, rate float64
	var sMsg sql.NullString
	found := false

	const cols = "id, subscription_id, cycle_due_date, paid_date, amount_original, currency_original, amount_pen, exchange_rate, transaction_id, source_message_id, created_at"
	if srcMsg != "" {
		row = q.QueryRow("SELECT "+cols+" FROM subscription_payments WHERE user_id = ? AND subscription_id = ? AND source_message_id = ?", userID, subID, srcMsg)
		if err := row.Scan(&id, &subscriptionID, &cycleDueDate, &paidDate, &amtOrig, &currOrig, &amtPen, &rate, &txID, &sMsg, &createdAt); err == nil {
			found = true
		}
	}
	if !found && cycleDue != "" {
		row = q.QueryRow("SELECT "+cols+" FROM subscription_payments WHERE user_id = ? AND subscription_id = ? AND cycle_due_date = ?", userID, subID, cycleDue)
		if err := row.Scan(&id, &subscriptionID, &cycleDueDate, &paidDate, &amtOrig, &currOrig, &amtPen, &rate, &txID, &sMsg, &createdAt); err == nil {
			found = true
		}
	}
	if !found {
		return nil, nil
	}

	var t models.TransactionResponse
	err := q.QueryRow("SELECT id, monto, tipo, categoria, descripcion, fecha, fecha_registro FROM transactions WHERE id = ? AND user_id = ?", txID, userID).
		Scan(&t.ID, &t.Monto, &t.Tipo, &t.Categoria, &t.Descripcion, &t.Fecha, &t.FechaRegistro)
	var txOut any
	if err == nil {
		t.Moneda = "PEN"
		txOut = t
	}
	subOut, _ := scanSubscription(q.QueryRow("SELECT "+subCols+" FROM subscriptions WHERE id = ? AND user_id = ?", subID, userID))
	var sm any
	if sMsg.Valid {
		sm = sMsg.String
	}
	return map[string]any{
		"status": "already_paid",
		"payment": map[string]any{
			"id": id, "subscription_id": subscriptionID, "cycle_due_date": cycleDueDate,
			"paid_date": paidDate, "amount_original": amtOrig, "currency_original": currOrig,
			"amount_pen": amtPen, "exchange_rate": rate, "transaction_id": txID,
			"source_message_id": sm, "created_at": createdAt,
		},
		"transaction":  txOut,
		"subscription": subOut,
	}, nil
}

func MarcarSuscripcionPagada(
	db *sql.DB,
	httpClient *http.Client,
	cache *CurrencyCache,
	userID, subscriptionID string,
	amount *float64,
	currency *string,
	paidDate *string,
	cycleDueDate *string,
	sourceMessageID string,
) (map[string]any, error) {
	initial, err := ObtenerSuscripcion(db, userID, subscriptionID)
	if err != nil {
		return nil, err
	}
	if initial == nil {
		return nil, fmt.Errorf("%w: No se encontró esa suscripción.", ErrNotFound)
	}
	if initial["status"] != "active" {
		return nil, fmt.Errorf("Solo puedes registrar pagos de una suscripción activa.")
	}
	srcMsg := strings.TrimSpace(sourceMessageID)
	expectedDueRaw, _ := initial["next_due"].(string)
	hasCycleParam := false
	if cycleDueDate != nil && strings.TrimSpace(*cycleDueDate) != "" {
		expectedDueRaw = *cycleDueDate
		hasCycleParam = true
	}
	dtExp, err := models.ParseISODate(expectedDueRaw)
	if err != nil {
		return nil, err
	}
	expectedDue := dtExp.Format("2006-01-02")

	if srcMsg != "" || hasCycleParam {
		cycleCheck := ""
		if hasCycleParam {
			cycleCheck = expectedDue
		}
		if ex, _ := findExistingPayment(db, userID, subscriptionID, cycleCheck, srcMsg); ex != nil {
			return ex, nil
		}
	}

	paidOn := config.LimaTodayStr()
	if paidDate != nil && strings.TrimSpace(*paidDate) != "" {
		dtPaid, err := models.ParseISODate(*paidDate)
		if err != nil {
			return nil, err
		}
		paidOn = dtPaid.Format("2006-01-02")
	}
	initAmt, _ := initial["amount"].(float64)
	initCurr, _ := initial["currency"].(string)

	origAmount := math.Round(initAmt*100) / 100
	if amount != nil {
		origAmount = math.Round(*amount*100) / 100
	}
	origCurr := initCurr
	if currency != nil && strings.TrimSpace(*currency) != "" {
		origCurr = strings.ToUpper(strings.TrimSpace(*currency))
	}
	if origAmount <= 0 {
		return nil, fmt.Errorf("El importe pagado debe ser mayor que cero.")
	}
	if origCurr != "PEN" && origCurr != "USD" && origCurr != "EUR" {
		return nil, fmt.Errorf("La moneda debe ser PEN, USD o EUR.")
	}

	rate := 1.0
	if origCurr != "PEN" {
		rate = ConsultarTipoCambio(httpClient, cache, origCurr, "PEN", paidOn)
	}
	amountPEN := math.Round(origAmount*rate*100) / 100
	if amountPEN <= 0 {
		return nil, fmt.Errorf("No se pudo calcular un importe positivo en soles.")
	}

	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	paymentID := NewShortID(16)

	tx, err := db.Begin()
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()

	if ex, _ := findExistingPayment(tx, userID, subscriptionID, expectedDue, srcMsg); ex != nil {
		return ex, nil
	}

	current, err := scanSubscription(tx.QueryRow("SELECT "+subCols+" FROM subscriptions WHERE id = ? AND user_id = ?", subscriptionID, userID))
	if err != nil || current["status"] != "active" {
		return nil, fmt.Errorf("La suscripción ya no está activa.")
	}
	if current["next_due"] != expectedDue {
		return nil, fmt.Errorf("La próxima fecha de cobro cambió; actualiza y vuelve a intentarlo.")
	}
	if amount == nil && math.Abs(current["amount"].(float64)-initAmt) > 1e-6 {
		return nil, fmt.Errorf("El importe de la suscripción cambió; vuelve a marcar el pago.")
	}
	if currency == nil && current["currency"] != initCurr {
		return nil, fmt.Errorf("La moneda de la suscripción cambió; vuelve a marcar el pago.")
	}

	desc := fmt.Sprintf("Suscripción %s", current["service_name"])
	if pName, _ := current["plan_name"].(string); pName != "" {
		desc += " - " + pName
	}
	if origCurr != "PEN" {
		desc += fmt.Sprintf(" [%s %.2f; T.C. %.4f]", origCurr, origAmount, rate)
	}
	cat, _ := current["category"].(string)
	txCreated, err := InsertarTransaccionExec(tx, userID, amountPEN, "egreso", cat, desc, paidOn, origCurr, &origAmount, nil)
	if err != nil {
		return nil, err
	}

	var srcArg any
	if srcMsg != "" {
		srcArg = srcMsg
	}
	_, err = tx.Exec(
		`INSERT INTO subscription_payments (
			id, user_id, subscription_id, cycle_due_date, paid_date, amount_original,
			currency_original, amount_pen, exchange_rate, transaction_id,
			source_message_id, created_at
		) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
		paymentID, userID, subscriptionID, expectedDue, paidOn, origAmount, origCurr, amountPEN, rate, txCreated.ID, srcArg, now,
	)
	if err != nil {
		return nil, err
	}

	nextDueDt, err := SiguienteFechaCobro(
		current["next_due"].(string),
		current["billing_interval"].(int),
		current["billing_unit"].(string),
		current["anchor_day"].(int),
		current["anchor_is_month_end"].(int) != 0,
	)
	if err != nil {
		return nil, err
	}
	nextDue := nextDueDt.Format("2006-01-02")
	if _, err := tx.Exec("UPDATE subscriptions SET next_due = ?, updated_at = ? WHERE id = ? AND user_id = ?", nextDue, now, subscriptionID, userID); err != nil {
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}

	updatedSub, _ := ObtenerSuscripcion(db, userID, subscriptionID)
	return map[string]any{
		"status": "paid",
		"payment": map[string]any{
			"id": paymentID, "subscription_id": subscriptionID, "cycle_due_date": expectedDue,
			"paid_date": paidOn, "amount_original": origAmount, "currency_original": origCurr,
			"amount_pen": amountPEN, "exchange_rate": rate, "transaction_id": txCreated.ID,
			"source_message_id": srcArg, "created_at": now,
		},
		"transaction":  txCreated,
		"subscription": updatedSub,
	}, nil
}

func SuscripcionesPorNotificar(db *sql.DB) ([]map[string]any, error) {
	today, _ := models.ParseISODate(config.LimaTodayStr())
	horizon := today.AddDate(0, 0, 30).Format("2006-01-02")
	rows, err := db.Query(
		`SELECT s.id, s.user_id, s.service_name, s.plan_name, s.amount, s.currency, s.billing_interval,
		        s.billing_unit, s.next_due, s.start_date, s.anchor_day, s.anchor_is_month_end,
		        s.category, s.reminder_days_before, s.status, s.notes, s.created_at, s.updated_at,
		        u.telegram_chat_id
		 FROM subscriptions s
		 JOIN users u ON u.id = s.user_id
		 WHERE s.status = 'active' AND u.telegram_chat_id IS NOT NULL AND s.next_due <= ?
		 ORDER BY s.next_due ASC`,
		horizon,
	)
	if err != nil {
		return nil, err
	}
	var candidates []map[string]any
	for rows.Next() {
		var id, userID, service, plan, curr, unit, nextDue, startDate, cat, status, notes, createdAt, updatedAt string
		var amount float64
		var interval, anchorDay, anchorEnd, remDays int
		var chatID int64
		if rows.Scan(
			&id, &userID, &service, &plan, &amount, &curr, &interval, &unit, &nextDue, &startDate,
			&anchorDay, &anchorEnd, &cat, &remDays, &status, &notes, &createdAt, &updatedAt, &chatID,
		) == nil {
			monthlyEq := math.Round(EquivalentMonthlyAmount(amount, interval, unit)*100) / 100
			candidates = append(candidates, map[string]any{
				"id": id, "user_id": userID, "telegram_chat_id": chatID,
				"service_name": service, "plan_name": plan, "amount": amount,
				"currency": curr, "billing_interval": interval, "billing_unit": unit,
				"next_due": nextDue, "start_date": startDate, "anchor_day": anchorDay,
				"anchor_is_month_end": anchorEnd, "category": cat,
				"reminder_days_before": remDays, "status": status, "notes": notes,
				"created_at": createdAt, "updated_at": updatedAt, "monthly_equivalent": monthlyEq,
			})
		}
	}
	_ = rows.Close()

	var out []map[string]any
	for _, row := range candidates {
		nd, _ := row["next_due"].(string)
		due, err := models.ParseISODate(nd)
		if err != nil {
			continue
		}
		daysUntil := int(due.Sub(today).Hours() / 24)
		remDays, _ := row["reminder_days_before"].(int)
		stage := ""
		if daysUntil <= 0 {
			stage = "due"
		} else if daysUntil <= remDays {
			stage = "upcoming"
		} else {
			continue
		}
		subID, _ := row["id"].(string)
		var one int
		err = db.QueryRow(
			"SELECT 1 FROM subscription_notifications WHERE subscription_id = ? AND cycle_due_date = ? AND stage = ?",
			subID, nd, stage,
		).Scan(&one)
		if errors.Is(err, sql.ErrNoRows) {
			row["notification_stage"] = stage
			row["days_until_due"] = daysUntil
			out = append(out, row)
		}
	}
	return out, nil
}

func MarcarAvisoSuscripcionEnviado(db *sql.DB, userID, subID, cycleDue, stage string) error {
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	_, err := db.Exec(
		"INSERT OR IGNORE INTO subscription_notifications (id, user_id, subscription_id, cycle_due_date, stage, sent_at) VALUES (?, ?, ?, ?, ?, ?)",
		NewShortID(16), userID, subID, cycleDue, stage, now,
	)
	return err
}
