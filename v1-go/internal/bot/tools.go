package bot

import (
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/http"
	"strings"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/models"
	"finanzas-bot/internal/services"
)

func sha256Str(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

func SubscriptionActionKey(serviceName, planName string) string {
	return sha256Str(strings.ToLower(strings.TrimSpace(serviceName)) + "\x1f" + strings.ToLower(strings.TrimSpace(planName)))
}

func TransactionActionKey(tipo string, monto float64, categoria, descripcion, fecha string) string {
	return sha256Str(fmt.Sprintf(
		"%s\x1f%.2f\x1f%s\x1f%s\x1f%s",
		strings.ToLower(strings.TrimSpace(tipo)),
		math.Round(monto*100)/100,
		strings.ToLower(strings.TrimSpace(categoria)),
		strings.ToLower(strings.TrimSpace(descripcion)),
		strings.TrimSpace(fecha),
	))
}

func CrearBorradorTransaccion(
	db *sql.DB,
	userID string,
	chatID int64,
	monto float64,
	tipo, categoria, descripcion, fecha, monedaOriginal string,
	montoOriginal *float64,
	mediaHash, duplicateWarning, sourceMessageID, sourceActionKey string,
	medioPagoOpt ...string,
) (map[string]any, error) {
	tipoClean := strings.ToLower(strings.TrimSpace(tipo))
	catClean := services.NormalizarCategoria(categoria, tipoClean)
	fechaStr := strings.TrimSpace(fecha)
	if fechaStr == "" {
		fechaStr = config.LimaTodayStr()
	}
	montoR := math.Round(monto*100) / 100
	mOrig := montoR
	if montoOriginal != nil {
		mOrig = *montoOriginal
	}
	rawMP := ""
	if len(medioPagoOpt) > 0 {
		rawMP = medioPagoOpt[0]
	}
	medioPago := services.NormalizarMedioPago(rawMP)
	payload := map[string]any{
		"monto":           montoR,
		"tipo":            tipoClean,
		"categoria":       catClean,
		"medio_pago":      medioPago,
		"descripcion":     strings.TrimSpace(descripcion),
		"fecha":           fechaStr,
		"moneda_original": strings.ToUpper(strings.TrimSpace(monedaOriginal)),
		"monto_original":  mOrig,
	}

	tx, err := db.Begin()
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback() }()

	if sourceMessageID != "" && sourceActionKey != "" {
		var eid, payloadStr, dupW, status string
		var mh sql.NullString
		err := tx.QueryRow(
			`SELECT id, payload_json, media_hash, duplicate_warning, status
			 FROM pending_actions
			 WHERE user_id = ? AND chat_id = ? AND action_type = 'transaction'
			   AND source_message_id = ? AND source_action_key = ?`,
			userID, chatID, sourceMessageID, sourceActionKey,
		).Scan(&eid, &payloadStr, &mh, &dupW, &status)
		if err == nil {
			_ = tx.Commit()
			var pMap map[string]any
			_ = json.Unmarshal([]byte(payloadStr), &pMap)
			return map[string]any{
				"id": eid, "chat_id": chatID, "kind": "transaction",
				"payload": pMap, "media_hash": mh.String,
				"duplicate_warning": dupW, "status": status, "already_exists": true,
			}, nil
		}
	}

	draftID := services.NewShortID(12)
	nowIso := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	pBytes, _ := json.Marshal(payload)
	var mhArg, smArg, akArg any
	if mediaHash != "" {
		mhArg = mediaHash
	}
	if sourceMessageID != "" {
		smArg = sourceMessageID
	}
	if sourceActionKey != "" {
		akArg = sourceActionKey
	}
	_, err = tx.Exec(
		`INSERT INTO pending_actions (id, user_id, chat_id, action_type, payload_json, media_hash, duplicate_warning, status, created_at, source_message_id, source_action_key)
		 VALUES (?, ?, ?, 'transaction', ?, ?, ?, 'pending', ?, ?, ?)`,
		draftID, userID, chatID, string(pBytes), mhArg, duplicateWarning, nowIso, smArg, akArg,
	)
	if err != nil {
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}

	return map[string]any{
		"id": draftID, "chat_id": chatID, "kind": "transaction",
		"payload": payload, "media_hash": mediaHash,
		"duplicate_warning": duplicateWarning, "status": "pending",
	}, nil
}

func OpenAIToolDefinitions() []map[string]any {
	return []map[string]any{
		{"type": "function", "function": map[string]any{"name": "proponer_transaccion", "description": "Prepara una vista previa de transacción para confirmar en Telegram.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"monto": map[string]any{"type": "number"}, "tipo": map[string]any{"type": "string", "enum": []string{"ingreso", "egreso"}}, "categoria": map[string]any{"type": "string"}, "medio_pago": map[string]any{"type": "string", "enum": models.MediosPagoPermitidos}, "descripcion": map[string]any{"type": "string"}, "fecha": map[string]any{"type": "string"}, "moneda": map[string]any{"type": "string"}}, "required": []string{"monto", "tipo", "categoria"}}}},
		{"type": "function", "function": map[string]any{"name": "consultar_balance_actual", "description": "Consulta el balance general.", "parameters": map[string]any{"type": "object", "properties": map[string]any{}}}},
		{"type": "function", "function": map[string]any{"name": "listar_movimientos_recientes", "description": "Lista movimientos recientes.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"limite": map[string]any{"type": "integer"}}}}},
		{"type": "function", "function": map[string]any{"name": "buscar_transaccion_extrema", "description": "Encuentra el ingreso o egreso mayor o menor.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"tipo": map[string]any{"type": "string"}, "orden": map[string]any{"type": "string"}}}}},
		{"type": "function", "function": map[string]any{"name": "obtener_resumen_por_categorias", "description": "Desglose por categoría.", "parameters": map[string]any{"type": "object", "properties": map[string]any{}}}},
		{"type": "function", "function": map[string]any{"name": "ejecutar_consulta_financiera", "description": "Búsqueda filtrada de transacciones.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"fecha_inicio": map[string]any{"type": "string"}, "fecha_fin": map[string]any{"type": "string"}, "tipo": map[string]any{"type": "string"}, "categoria": map[string]any{"type": "string"}, "texto_buscar": map[string]any{"type": "string"}, "monto_minimo": map[string]any{"type": "number"}, "monto_maximo": map[string]any{"type": "number"}}}}},
		{"type": "function", "function": map[string]any{"name": "registrar_deuda", "description": "Registra deuda ('debo' o 'me_deben') con moneda y fecha límite opcional.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"persona": map[string]any{"type": "string"}, "monto": map[string]any{"type": "number"}, "tipo": map[string]any{"type": "string"}, "descripcion": map[string]any{"type": "string"}, "moneda": map[string]any{"type": "string"}, "fecha_limite": map[string]any{"type": "string"}}, "required": []string{"persona", "monto", "tipo"}}}},
		{"type": "function", "function": map[string]any{"name": "registrar_abono_deuda", "description": "Registra un abono parcial o total de una deuda existente buscando por nombre de persona.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"persona": map[string]any{"type": "string"}, "monto": map[string]any{"type": "number"}, "medio_pago": map[string]any{"type": "string"}, "registrar_en_flujo": map[string]any{"type": "boolean"}}, "required": []string{"persona", "monto"}}}},
		{"type": "function", "function": map[string]any{"name": "proponer_chanchita", "description": "Prepara una vista previa para dividir un gasto compartido (chanchita) entre el usuario y sus amigos.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"concepto": map[string]any{"type": "string"}, "monto_total": map[string]any{"type": "number"}, "amigos": map[string]any{"type": "array", "items": map[string]any{"type": "string"}}, "medio_pago": map[string]any{"type": "string"}, "categoria": map[string]any{"type": "string"}, "incluye_yo": map[string]any{"type": "boolean"}}, "required": []string{"concepto", "monto_total", "amigos"}}}},
		{"type": "function", "function": map[string]any{"name": "consultar_gasto_hormiga", "description": "Consulta gastos hormiga (<= S/ 20), uso de Yape/Plin y balance de semana/quincena/mes.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"periodo": map[string]any{"type": "string", "enum": []string{"week", "quincena", "this_month", "last_month"}}}}}},
		{"type": "function", "function": map[string]any{"name": "definir_presupuesto", "description": "Define o actualiza un tope de gasto por categoría (mensual, quincenal o semanal).", "parameters": map[string]any{"type": "object", "properties": map[string]any{"categoria": map[string]any{"type": "string"}, "monto_limite": map[string]any{"type": "number"}, "periodo": map[string]any{"type": "string", "enum": []string{"mensual", "quincenal", "semanal"}}}, "required": []string{"categoria", "monto_limite"}}}},
		{"type": "function", "function": map[string]any{"name": "consultar_presupuestos", "description": "Lista topes de presupuesto activos y cuánto se lleva gastado.", "parameters": map[string]any{"type": "object", "properties": map[string]any{}}}},
		{"type": "function", "function": map[string]any{"name": "consultar_metas_juntas", "description": "Lista metas de ahorro y juntas (panderos) activas.", "parameters": map[string]any{"type": "object", "properties": map[string]any{}}}},
		{"type": "function", "function": map[string]any{"name": "aportar_meta_junta", "description": "Registra un aporte a una meta de ahorro o cuota de junta buscando por nombre.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"nombre": map[string]any{"type": "string"}, "monto": map[string]any{"type": "number"}, "medio_pago": map[string]any{"type": "string"}, "registrar_en_flujo": map[string]any{"type": "boolean"}}, "required": []string{"nombre", "monto"}}}},
		{"type": "function", "function": map[string]any{"name": "consultar_tarjetas", "description": "Lista tarjetas de crédito, fechas límite de pago y cuotas comprometidas.", "parameters": map[string]any{"type": "object", "properties": map[string]any{}}}},
		{"type": "function", "function": map[string]any{"name": "planificar_grati", "description": "Sugiere un reparto financiero saludable para gratificación o CTS.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"monto": map[string]any{"type": "number"}}, "required": []string{"monto"}}}},
		{"type": "function", "function": map[string]any{"name": "listar_deudas", "description": "Lista deudas activas.", "parameters": map[string]any{"type": "object", "properties": map[string]any{}}}},
		{"type": "function", "function": map[string]any{"name": "registrar_recordatorio", "description": "Programa un recordatorio YYYY-MM-DD.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"titulo": map[string]any{"type": "string"}, "fecha": map[string]any{"type": "string"}, "descripcion": map[string]any{"type": "string"}}, "required": []string{"titulo", "fecha"}}}},
		{"type": "function", "function": map[string]any{"name": "listar_recordatorios", "description": "Lista recordatorios pendientes.", "parameters": map[string]any{"type": "object", "properties": map[string]any{}}}},
		{"type": "function", "function": map[string]any{"name": "calcular_fecha_relativa", "description": "Calcula fecha YYYY-MM-DD relativa a hoy en Lima.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"dias_diferencia": map[string]any{"type": "integer"}}}}},
		{"type": "function", "function": map[string]any{"name": "obtener_tipo_cambio", "description": "Consulta tipo de cambio.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"moneda_origen": map[string]any{"type": "string"}, "moneda_destino": map[string]any{"type": "string"}, "fecha": map[string]any{"type": "string"}}}}},
		{"type": "function", "function": map[string]any{"name": "guardar_dato_perfil", "description": "Guarda preferencia del usuario.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"clave": map[string]any{"type": "string"}, "valor": map[string]any{"type": "string"}}, "required": []string{"clave", "valor"}}}},
		{"type": "function", "function": map[string]any{"name": "obtener_datos_perfil", "description": "Lista preferencias guardadas.", "parameters": map[string]any{"type": "object", "properties": map[string]any{}}}},
		{"type": "function", "function": map[string]any{"name": "proponer_suscripcion", "description": "Prepara vista previa de suscripción.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"service_name": map[string]any{"type": "string"}, "amount": map[string]any{"type": "number"}, "next_due": map[string]any{"type": "string"}, "currency": map[string]any{"type": "string"}, "billing_interval": map[string]any{"type": "integer"}, "billing_unit": map[string]any{"type": "string"}, "plan_name": map[string]any{"type": "string"}, "category": map[string]any{"type": "string"}, "reminder_days_before": map[string]any{"type": "integer"}, "notes": map[string]any{"type": "string"}}, "required": []string{"service_name", "amount"}}}},
		{"type": "function", "function": map[string]any{"name": "consultar_suscripciones", "description": "Lista servicios suscritos.", "parameters": map[string]any{"type": "object", "properties": map[string]any{}}}},
		{"type": "function", "function": map[string]any{"name": "resumen_gasto_suscripciones", "description": "Equivalente mensual y próximos cobros.", "parameters": map[string]any{"type": "object", "properties": map[string]any{}}}},
		{"type": "function", "function": map[string]any{"name": "actualizar_estado_suscripcion", "description": "Pausa, reactiva o cancela una suscripción.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"service_name": map[string]any{"type": "string"}, "status": map[string]any{"type": "string"}}, "required": []string{"service_name", "status"}}}},
		{"type": "function", "function": map[string]any{"name": "confirmar_pago_suscripcion", "description": "Registra un pago confirmado de suscripción.", "parameters": map[string]any{"type": "object", "properties": map[string]any{"service_name": map[string]any{"type": "string"}, "amount": map[string]any{"type": "number"}, "currency": map[string]any{"type": "string"}}, "required": []string{"service_name"}}}},
	}
}

type ToolContext struct {
	Settings              config.Settings
	DB                    *sql.DB
	HTTPClient            *http.Client
	CurrencyCache         *services.CurrencyCache
	WsManager             *services.WsManager
	UserID                string
	UserDisplayName       string
	ChatID                int64
	SourceMessageID       string
	Drafts                []map[string]any
	ConfirmationRequested bool
	SuppressReply         bool
	DirectActionResults   []string
}

func argStr(args map[string]any, key, def string) string {
	if v, ok := args[key].(string); ok {
		return v
	}
	return def
}

func argFloat(args map[string]any, key float64Key) (float64, bool) {
	v, ok := args[string(key)].(float64)
	return v, ok
}

type float64Key string

func findSubscriptionByService(db *sql.DB, userID, serviceName string) (map[string]any, []map[string]any, error) {
	q := strings.ToLower(strings.TrimSpace(serviceName))
	all, err := services.ListarSuscripciones(db, userID)
	if err != nil {
		return nil, nil, err
	}
	var active []map[string]any
	for _, r := range all {
		if r["status"] != "cancelled" {
			active = append(active, r)
		}
	}
	var matches []map[string]any
	for _, r := range active {
		if strings.ToLower(fmt.Sprint(r["service_name"])) == q {
			matches = append(matches, r)
		}
	}
	if len(matches) == 0 {
		for _, r := range active {
			if strings.Contains(strings.ToLower(fmt.Sprint(r["service_name"])), q) {
				matches = append(matches, r)
			}
		}
	}
	if len(matches) == 1 {
		return matches[0], matches, nil
	}
	return nil, matches, nil
}

func ExecuteTool(name string, args map[string]any, ctx *ToolContext) string {
	switch name {
	case "proponer_transaccion":
		monto, _ := argFloat(args, "monto")
		if monto <= 0 {
			return "Error: El monto debe ser mayor a cero."
		}
		tipoClean := strings.ToLower(strings.TrimSpace(argStr(args, "tipo", "")))
		if tipoClean != "ingreso" && tipoClean != "egreso" {
			return "Error: El tipo debe ser 'ingreso' o 'egreso'."
		}
		fechaStr := strings.TrimSpace(argStr(args, "fecha", ""))
		if fechaStr == "" {
			fechaStr = config.LimaTodayStr()
		}
		if _, err := models.ParseISODate(fechaStr); err != nil {
			return "Error: La fecha debe tener formato YYYY-MM-DD."
		}
		categoria := argStr(args, "categoria", "Otros")
		medioPago := services.NormalizarMedioPago(argStr(args, "medio_pago", ""))
		monedaClean := strings.ToUpper(strings.TrimSpace(argStr(args, "moneda", "PEN")))
		if monedaClean == "" {
			monedaClean = "PEN"
		}
		descClean := strings.TrimSpace(argStr(args, "descripcion", ""))
		montoPen := monto
		if monedaClean != "PEN" {
			tasa := services.ConsultarTipoCambio(ctx.HTTPClient, ctx.CurrencyCache, monedaClean, "PEN", fechaStr)
			montoPen = math.Round(monto*tasa*100) / 100
			descClean = strings.TrimSpace(fmt.Sprintf("%s [Equiv. a %s %.2f T.C. %.4f]", descClean, monedaClean, monto, tasa))
		}
		dupMsg := ""
		if dup, _ := services.BuscarDuplicadoReciente(ctx.DB, ctx.UserID, montoPen, tipoClean, fechaStr); dup != nil {
			dupMsg = fmt.Sprintf("Ya existe un %v el %v por S/ %.2f (%v).", dup["tipo"], dup["fecha"], dup["monto"], dup["descripcion"])
		}
		actKey := TransactionActionKey(tipoClean, montoPen, categoria, descClean, fechaStr)
		draft, err := CrearBorradorTransaccion(
			ctx.DB, ctx.UserID, ctx.ChatID, montoPen, tipoClean, categoria, descClean, fechaStr,
			monedaClean, &monto, "", dupMsg, ctx.SourceMessageID, actKey, medioPago,
		)
		if err != nil {
			return fmt.Sprintf("Error creando vista previa: %v", err)
		}
		if draft["already_exists"] == true {
			ctx.ConfirmationRequested = true
			ctx.SuppressReply = true
			b, _ := json.Marshal(map[string]any{"estado": "accion_ya_procesada", "draft_id": draft["id"], "status": draft["status"]})
			return string(b)
		}
		ctx.Drafts = append(ctx.Drafts, draft)
		p := draft["payload"].(map[string]any)
		b, _ := json.Marshal(map[string]any{
			"estado": "vista_previa_creada", "draft_id": draft["id"],
			"monto": p["monto"], "tipo": p["tipo"], "categoria": p["categoria"],
			"medio_pago": p["medio_pago"], "descripcion": p["descripcion"], "fecha": p["fecha"], "duplicate_warning": dupMsg,
		})
		return string(b)

	case "consultar_balance_actual":
		res, err := services.ObtenerResumenGeneral(ctx.DB, ctx.UserID)
		if err != nil {
			return fmt.Sprintf("Error: %v", err)
		}
		return fmt.Sprintf("Balance Actual:\n- Total Ingresos: S/ %.2f\n- Total Egresos: S/ %.2f\n- Balance Neto: S/ %.2f",
			res["total_ingresos"], res["total_egresos"], res["balance_neto"])

	case "listar_movimientos_recientes":
		limite := 5
		if l, ok := argFloat(args, "limite"); ok {
			limite = int(l)
		}
		if limite < 1 {
			limite = 1
		} else if limite > 25 {
			limite = 25
		}
		rows, err := services.ListarTransaccionesDB(ctx.DB, ctx.UserID, limite)
		if err != nil || len(rows) == 0 {
			return "No tienes movimientos registrados todavía."
		}
		var lines []string
		for _, r := range rows {
			s := "-"
			if r.Tipo == "ingreso" {
				s = "+"
			}
			d := ""
			if r.Descripcion != "" {
				d = " (" + r.Descripcion + ")"
			}
			lines = append(lines, fmt.Sprintf("- [%s] %sS/ %.2f | %s%s", r.Fecha, s, r.Monto, r.Categoria, d))
		}
		return strings.Join(lines, "\n")

	case "buscar_transaccion_extrema":
		tipo := strings.ToLower(strings.TrimSpace(argStr(args, "tipo", "egreso")))
		if tipo != "ingreso" && tipo != "egreso" {
			return "Error: tipo debe ser 'ingreso' o 'egreso'."
		}
		orden := strings.ToLower(strings.TrimSpace(argStr(args, "orden", "mayor")))
		ordSQL := "DESC"
		if orden == "menor" {
			ordSQL = "ASC"
		}
		var f, c, d string
		var m float64
		err := ctx.DB.QueryRow(
			fmt.Sprintf("SELECT fecha, categoria, monto, descripcion FROM transactions WHERE user_id = ? AND deleted_at IS NULL AND tipo = ? ORDER BY monto %s LIMIT 1", ordSQL),
			ctx.UserID, tipo,
		).Scan(&f, &c, &m, &d)
		if errors.Is(err, sql.ErrNoRows) {
			return fmt.Sprintf("No hay transacciones de tipo %s registradas.", tipo)
		}
		if d == "" {
			d = "Sin descripción"
		}
		return fmt.Sprintf("El %s %s fue el %s en '%s' por S/ %.2f (%s).", tipo, orden, f, c, m, d)

	case "obtener_resumen_por_categorias":
		res, err := services.ObtenerResumenGeneral(ctx.DB, ctx.UserID)
		if err != nil {
			return "No hay datos categorizados aún."
		}
		cats, _ := res["categorias"].(map[string]map[string]any)
		if len(cats) == 0 {
			return "No hay datos categorizados aún."
		}
		lines := []string{"Desglose por categorías:"}
		for cat, info := range cats {
			lines = append(lines, fmt.Sprintf("- %s: Ingresos S/ %.2f | Egresos S/ %.2f (%v mov.)", cat, info["ingresos"], info["egresos"], info["count"]))
		}
		return strings.Join(lines, "\n")

	case "ejecutar_consulta_financiera":
		var minP, maxP *float64
		if v, ok := argFloat(args, "monto_minimo"); ok {
			minP = &v
		}
		if v, ok := argFloat(args, "monto_maximo"); ok {
			maxP = &v
		}
		rows, err := services.BuscarTransaccionesDB(
			ctx.DB, ctx.UserID,
			argStr(args, "fecha_inicio", ""), argStr(args, "fecha_fin", ""),
			argStr(args, "categoria", ""), minP, maxP,
			argStr(args, "tipo", ""), argStr(args, "texto_buscar", ""), 25,
		)
		if err != nil || len(rows) == 0 {
			return "No se encontraron transacciones con esos filtros."
		}
		total := 0.0
		for _, r := range rows {
			total += r.Monto
		}
		lines := []string{fmt.Sprintf("Encontrados %d movimientos (Suma: S/ %.2f):", len(rows), total)}
		for i, r := range rows {
			if i >= 15 {
				break
			}
			s := "-"
			if r.Tipo == "ingreso" {
				s = "+"
			}
			lines = append(lines, fmt.Sprintf("- [%s] %sS/ %.2f | %s - %s", r.Fecha, s, r.Monto, r.Categoria, r.Descripcion))
		}
		return strings.Join(lines, "\n")

	case "registrar_deuda":
		monto, _ := argFloat(args, "monto")
		tipo := strings.ToLower(strings.TrimSpace(argStr(args, "tipo", "")))
		persona := strings.TrimSpace(argStr(args, "persona", ""))
		desc := strings.TrimSpace(argStr(args, "descripcion", ""))
		mon := argStr(args, "moneda", "PEN")
		flim := argStr(args, "fecha_limite", "")
		doc, err := services.CrearDeudaDetallada(ctx.DB, ctx.UserID, models.DeudaInput{
			Persona: persona, Monto: monto, Tipo: tipo, Descripcion: desc, Moneda: mon, FechaLimite: flim,
		})
		if err != nil {
			return "Error: " + err.Error()
		}
		ctx.WsManager.BroadcastToUser(ctx.UserID, "debts_updated", doc)
		lbl := persona + " te debe"
		if tipo == "debo" {
			lbl = "Le debes a " + persona
		}
		if desc == "" {
			desc = "Sin detalle"
		}
		return fmt.Sprintf("Deuda registrada: %s %v %.2f (%s).", lbl, doc["moneda"], monto, desc)

	case "registrar_abono_deuda":
		persona := strings.ToLower(strings.TrimSpace(argStr(args, "persona", "")))
		monto, _ := argFloat(args, "monto")
		if persona == "" || monto <= 0 {
			return "Error: Indica la persona y el monto del abono."
		}
		mp := services.NormalizarMedioPago(argStr(args, "medio_pago", "Yape"))
		regFlujo := true
		if rf, ok := args["registrar_en_flujo"].(bool); ok {
			regFlujo = rf
		}
		deudas, _ := services.ListarDeudasDetalladas(ctx.DB, ctx.UserID)
		var match map[string]any
		for _, d := range deudas {
			if strings.Contains(strings.ToLower(fmt.Sprint(d["persona"])), persona) {
				match = d
				break
			}
		}
		if match == nil {
			return fmt.Sprintf("No encontré ninguna deuda activa con '%s'.", persona)
		}
		res, err := services.RegistrarAbonoDeuda(ctx.DB, ctx.UserID, fmt.Sprint(match["id"]), models.DeudaAbonoInput{
			Monto: monto, MedioPago: mp, RegistrarEnFlujo: regFlujo,
		})
		if err != nil {
			return "Error: " + err.Error()
		}
		ctx.WsManager.BroadcastToUser(ctx.UserID, "debts_updated", res)
		if txObj, ok := res["transaction"]; ok {
			ctx.WsManager.BroadcastToUser(ctx.UserID, "transactions_updated", txObj)
		}
		estado := fmt.Sprintf("Queda pendiente S/ %.2f.", res["nuevo_saldo"])
		if sald, _ := res["saldada"].(bool); sald {
			estado = "¡Deuda saldada por completo!"
		}
		msg := fmt.Sprintf("Abono registrado con %v: S/ %.2f vía %v. %s", res["persona"], res["abono"], res["medio_pago"], estado)
		ctx.DirectActionResults = append(ctx.DirectActionResults, msg)
		return msg

	case "proponer_chanchita":
		concepto := strings.TrimSpace(argStr(args, "concepto", ""))
		montoTotal, _ := argFloat(args, "monto_total")
		rawAmigos, _ := args["amigos"].([]any)
		var amigos []string
		for _, a := range rawAmigos {
			if s := strings.TrimSpace(fmt.Sprint(a)); s != "" {
				amigos = append(amigos, s)
			}
		}
		if concepto == "" || montoTotal <= 0 || len(amigos) == 0 {
			return "Error: Necesito el concepto, monto total y los nombres de tus amigos para armar la chanchita."
		}
		incluyeYo := true
		if v, ok := args["incluye_yo"].(bool); ok {
			incluyeYo = v
		}
		mp := services.NormalizarMedioPago(argStr(args, "medio_pago", "Yape"))
		cat := services.NormalizarCategoria(argStr(args, "categoria", "Salidas"), "egreso")
		divisor := float64(len(amigos))
		if incluyeYo {
			divisor += 1
		}
		cuota := math.Round((montoTotal/divisor)*100) / 100
		miParte := 0.0
		if incluyeYo {
			miParte = math.Round((montoTotal-cuota*float64(len(amigos)))*100) / 100
			if miParte <= 0 {
				miParte = cuota
			}
		}
		payload := map[string]any{
			"concepto":    concepto,
			"monto_total": math.Round(montoTotal*100) / 100,
			"amigos":      amigos,
			"cuota":       cuota,
			"mi_parte":    miParte,
			"incluye_yo":  incluyeYo,
			"medio_pago":  mp,
			"categoria":   cat,
		}
		pBytes, _ := json.Marshal(payload)
		draftID := services.NewShortID(12)
		now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
		_, err := ctx.DB.Exec(
			"INSERT INTO pending_actions (id, user_id, chat_id, action_type, payload_json, status, created_at) VALUES (?, ?, ?, 'chanchita', ?, 'pending', ?)",
			draftID, ctx.UserID, ctx.ChatID, string(pBytes), now,
		)
		if err != nil {
			return "Error preparando la chanchita."
		}
		ctx.ConfirmationRequested = true
		ctx.Drafts = append(ctx.Drafts, map[string]any{
			"id": draftID, "chat_id": ctx.ChatID, "kind": "chanchita", "payload": payload, "status": "pending",
		})
		return string(pBytes)

	case "consultar_gasto_hormiga":
		per := argStr(args, "periodo", "this_month")
		ins, err := services.ObtenerInsightsPeru(ctx.DB, ctx.UserID, per)
		if err != nil {
			return "No pude calcular los insights."
		}
		gh := ins["gasto_hormiga"].(map[string]any)
		return fmt.Sprintf(
			"Periodo: %v (%v a %v)\nIngresos: S/ %.2f | Egresos: S/ %.2f | Balance: S/ %.2f\nGasto Hormiga (<= S/ 20): %v consumos por S/ %.2f (%.1f%% por Yape/Plin).",
			ins["label"], ins["start_date"], ins["end_date"], ins["total_ingresos"], ins["total_egresos"], ins["balance_neto"],
			gh["count"], gh["total"], gh["digital_pct"],
		)

	case "definir_presupuesto":
		cat := argStr(args, "categoria", "Otros")
		lim, _ := argFloat(args, "monto_limite")
		per := argStr(args, "periodo", "mensual")
		res, err := services.GuardarPresupuesto(ctx.DB, ctx.UserID, models.PresupuestoInput{
			Categoria: cat, MontoLimite: lim, Periodo: per,
		})
		if err != nil {
			return "Error: " + err.Error()
		}
		ctx.WsManager.BroadcastToUser(ctx.UserID, "budgets_updated", res)
		msg := fmt.Sprintf("Tope guardado: %v máximo S/ %.2f (%v).", res["categoria"], res["monto_limite"], res["periodo"])
		ctx.DirectActionResults = append(ctx.DirectActionResults, msg)
		return msg

	case "consultar_presupuestos":
		list, err := services.ListarPresupuestosConUso(ctx.DB, ctx.UserID)
		if err != nil || len(list) == 0 {
			return "Aún no tienes topes de presupuesto configurados."
		}
		var lines []string
		for _, b := range list {
			lines = append(lines, fmt.Sprintf("- %v (%v): S/ %.2f / S/ %.2f (%.0f%%)", b["categoria"], b["periodo"], b["gastado"], b["monto_limite"], b["porcentaje"]))
		}
		return strings.Join(lines, "\n")

	case "consultar_metas_juntas":
		list, err := services.ListarMetasYJuntas(ctx.DB, ctx.UserID)
		if err != nil || len(list) == 0 {
			return "No tienes metas de ahorro ni juntas registradas."
		}
		var lines []string
		for _, g := range list {
			tag := "Meta"
			if g["kind"] == "junta" {
				tag = fmt.Sprintf("Junta (Turno #%v)", g["turno_junta"])
			}
			lines = append(lines, fmt.Sprintf("- [%s] %v: %v %.2f / %.2f (%.0f%%)", tag, g["nombre"], g["moneda"], g["monto_actual"], g["monto_objetivo"], g["porcentaje"]))
		}
		return strings.Join(lines, "\n")

	case "aportar_meta_junta":
		nombre := strings.ToLower(strings.TrimSpace(argStr(args, "nombre", "")))
		monto, _ := argFloat(args, "monto")
		if nombre == "" || monto <= 0 {
			return "Error: Indica el nombre de la meta o junta y el monto a aportar."
		}
		mp := services.NormalizarMedioPago(argStr(args, "medio_pago", "Yape"))
		regFlujo := true
		if rf, ok := args["registrar_en_flujo"].(bool); ok {
			regFlujo = rf
		}
		list, _ := services.ListarMetasYJuntas(ctx.DB, ctx.UserID)
		var match map[string]any
		for _, g := range list {
			if strings.Contains(strings.ToLower(fmt.Sprint(g["nombre"])), nombre) {
				match = g
				break
			}
		}
		if match == nil {
			return fmt.Sprintf("No encontré ninguna meta o junta llamada '%s'.", nombre)
		}
		res, err := services.AportarMetaOJunta(ctx.DB, ctx.UserID, fmt.Sprint(match["id"]), models.MetaAporteInput{
			Monto: monto, MedioPago: mp, RegistrarEnFlujo: regFlujo, AvanzarFecha: match["kind"] == "junta",
		})
		if err != nil {
			return "Error: " + err.Error()
		}
		ctx.WsManager.BroadcastToUser(ctx.UserID, "goals_updated", res)
		if txObj, ok := res["transaction"]; ok {
			ctx.WsManager.BroadcastToUser(ctx.UserID, "transactions_updated", txObj)
		}
		msg := fmt.Sprintf("Aporte de S/ %.2f registrado en '%v' (avance: %.0f%%).", monto, res["nombre"], res["porcentaje"])
		ctx.DirectActionResults = append(ctx.DirectActionResults, msg)
		return msg

	case "consultar_tarjetas":
		res, err := services.ListarTarjetasConCuotas(ctx.DB, ctx.UserID)
		if err != nil {
			return "Error consultando tarjetas."
		}
		cards, _ := res["tarjetas"].([]map[string]any)
		if len(cards) == 0 {
			return "No tienes tarjetas de crédito registradas."
		}
		lines := []string{fmt.Sprintf("Cuota mensual comprometida: S/ %.2f · USD %.2f", res["cuota_mensual_pen"], res["cuota_mensual_usd"])}
		for _, c := range cards {
			lines = append(lines, fmt.Sprintf("- %v (%v): pago día %v (próx. %v) | mensual S/ %.2f / $ %.2f", c["nombre"], c["banco"], c["dia_pago"], c["proximo_pago"], c["cuota_mensual_pen"], c["cuota_mensual_usd"]))
		}
		return strings.Join(lines, "\n")

	case "planificar_grati":
		monto, _ := argFloat(args, "monto")
		if monto <= 0 {
			return "Error: Indica el monto de tu gratificación o CTS."
		}
		r := services.CalcularRepartoGrati(monto)
		return fmt.Sprintf(
			"Plan sugerido para S/ %.2f (Grati / CTS):\n- 40%% Deudas/Tarjetas: S/ %.2f\n- 30%% Fondo de emergencia: S/ %.2f\n- 20%% Metas/Junta/Inversión: S/ %.2f\n- 10%% Gustos/Celebrar: S/ %.2f",
			r["monto"], r["deudas_tarjetas"], r["fondo_emergencia"], r["metas_inversion"], r["gustos_celebrar"],
		)

	case "listar_deudas":
		rows, err := ctx.DB.Query("SELECT persona, monto, tipo, descripcion FROM debts WHERE user_id = ? AND activo = 1 ORDER BY fecha_registro DESC", ctx.UserID)
		if err != nil {
			return "Error consultando deudas."
		}
		defer rows.Close()
		var lines []string
		for rows.Next() {
			var p, t, d string
			var m float64
			if rows.Scan(&p, &m, &t, &d) == nil {
				lbl := "Te debe"
				if t == "debo" {
					lbl = "Debes a"
				}
				desc := ""
				if d != "" {
					desc = " (" + d + ")"
				}
				lines = append(lines, fmt.Sprintf("- %s %s: S/ %.2f%s", lbl, p, m, desc))
			}
		}
		if len(lines) == 0 {
			return "No tienes deudas activas registradas."
		}
		return strings.Join(lines, "\n")

	case "registrar_recordatorio":
		fecha := strings.TrimSpace(argStr(args, "fecha", ""))
		if _, err := models.ParseISODate(fecha); err != nil {
			return "Error: La fecha del recordatorio debe tener formato YYYY-MM-DD."
		}
		titulo := strings.TrimSpace(argStr(args, "titulo", ""))
		desc := strings.TrimSpace(argStr(args, "descripcion", ""))
		id := services.NewShortID(16)
		now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
		_, _ = ctx.DB.Exec("INSERT INTO reminders (id, user_id, titulo, fecha, descripcion, fecha_registro, activo, notificado) VALUES (?, ?, ?, ?, ?, ?, 1, 0)", id, ctx.UserID, titulo, fecha, desc, now)
		ctx.WsManager.BroadcastToUser(ctx.UserID, "reminders_updated", map[string]any{"id": id})
		return fmt.Sprintf("Recordatorio programado: '%s' para el %s.", titulo, fecha)

	case "listar_recordatorios":
		rows, err := ctx.DB.Query("SELECT titulo, fecha, descripcion FROM reminders WHERE user_id = ? AND activo = 1 ORDER BY fecha ASC", ctx.UserID)
		if err != nil {
			return "Error consultando recordatorios."
		}
		defer rows.Close()
		var lines []string
		for rows.Next() {
			var t, f, d string
			if rows.Scan(&t, &f, &d) == nil {
				desc := ""
				if d != "" {
					desc = " (" + d + ")"
				}
				lines = append(lines, fmt.Sprintf("- [%s] %s%s", f, t, desc))
			}
		}
		if len(lines) == 0 {
			return "No tienes recordatorios pendientes."
		}
		return strings.Join(lines, "\n")

	case "calcular_fecha_relativa":
		dias := 0
		if d, ok := argFloat(args, "dias_diferencia"); ok {
			dias = int(d)
		}
		return config.LimaNow().AddDate(0, 0, dias).Format("2006-01-02")

	case "obtener_tipo_cambio":
		orig := argStr(args, "moneda_origen", "USD")
		dest := argStr(args, "moneda_destino", "PEN")
		tasa := services.ConsultarTipoCambio(ctx.HTTPClient, ctx.CurrencyCache, orig, dest, argStr(args, "fecha", ""))
		return fmt.Sprintf("1 %s = %.4f %s", strings.ToUpper(orig), tasa, strings.ToUpper(dest))

	case "guardar_dato_perfil":
		k := strings.TrimSpace(argStr(args, "clave", ""))
		v := strings.TrimSpace(argStr(args, "valor", ""))
		_, _ = ctx.DB.Exec("INSERT OR REPLACE INTO user_profile (user_id, clave, valor, updated_at) VALUES (?, ?, ?, ?)", ctx.UserID, k, v, config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00"))
		return fmt.Sprintf("Preferencia guardada: %s = %s", k, v)

	case "obtener_datos_perfil":
		rows, err := ctx.DB.Query("SELECT clave, valor FROM user_profile WHERE user_id = ? ORDER BY clave ASC", ctx.UserID)
		if err != nil {
			return "Error consultando perfil."
		}
		defer rows.Close()
		var lines []string
		for rows.Next() {
			var k, v string
			if rows.Scan(&k, &v) == nil {
				lines = append(lines, fmt.Sprintf("- %s: %s", k, v))
			}
		}
		if len(lines) == 0 {
			return "No hay preferencias guardadas aún."
		}
		return strings.Join(lines, "\n")

	case "proponer_suscripcion":
		nextDue := strings.TrimSpace(argStr(args, "next_due", ""))
		if nextDue == "" {
			return "Para preparar la suscripción necesito saber la próxima fecha de cobro (YYYY-MM-DD)."
		}
		monto, _ := argFloat(args, "amount")
		iv := 1
		if f, ok := argFloat(args, "billing_interval"); ok {
			iv = int(f)
		}
		rem := 3
		if f, ok := argFloat(args, "reminder_days_before"); ok {
			rem = int(f)
		}
		in := models.SuscripcionInput{
			ServiceName:        argStr(args, "service_name", ""),
			PlanName:           argStr(args, "plan_name", ""),
			Amount:             monto,
			Currency:           argStr(args, "currency", "PEN"),
			BillingInterval:    iv,
			BillingUnit:        argStr(args, "billing_unit", "month"),
			NextDue:            nextDue,
			Category:           argStr(args, "category", "Entretenimiento"),
			ReminderDaysBefore: &rem,
			Notes:              argStr(args, "notes", ""),
		}
		prep, err := services.PrepareSubscription(in)
		if err != nil {
			return fmt.Sprintf("No pude preparar la suscripción: %v", err)
		}
		actKey := SubscriptionActionKey(prep.ServiceName, prep.PlanName)
		prepBytes, _ := json.Marshal(prep)
		now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")

		tx, err := ctx.DB.Begin()
		if err != nil {
			return "Error iniciando transacción."
		}
		var draftID, exStatus string
		if ctx.SourceMessageID != "" {
			_ = tx.QueryRow(
				"SELECT id, status FROM pending_actions WHERE user_id = ? AND chat_id = ? AND action_type = 'subscription_create' AND source_message_id = ? AND source_action_key = ?",
				ctx.UserID, ctx.ChatID, ctx.SourceMessageID, actKey,
			).Scan(&draftID, &exStatus)
		}
		if draftID != "" {
			if exStatus == "pending" {
				_, _ = tx.Exec("UPDATE pending_actions SET payload_json = ? WHERE id = ? AND user_id = ? AND status = 'pending'", string(prepBytes), draftID, ctx.UserID)
			}
		} else {
			draftID = services.NewShortID(12)
			var smArg any
			if ctx.SourceMessageID != "" {
				smArg = ctx.SourceMessageID
			}
			_, _ = tx.Exec(
				"INSERT INTO pending_actions (id, user_id, chat_id, action_type, payload_json, status, created_at, source_message_id, source_action_key) VALUES (?, ?, ?, 'subscription_create', ?, 'pending', ?, ?, ?)",
				draftID, ctx.UserID, ctx.ChatID, string(prepBytes), now, smArg, actKey,
			)
		}
		_ = tx.Commit()
		ctx.ConfirmationRequested = true
		if exStatus == "confirmed" || exStatus == "cancelled" {
			ctx.SuppressReply = true
			b, _ := json.Marshal(map[string]any{"estado": "accion_ya_procesada", "draft_id": draftID, "status": exStatus})
			return string(b)
		}
		if exStatus == "pending" {
			ctx.SuppressReply = true
		} else {
			var pMap map[string]any
			_ = json.Unmarshal(prepBytes, &pMap)
			ctx.Drafts = append(ctx.Drafts, map[string]any{
				"id": draftID, "chat_id": ctx.ChatID, "kind": "subscription",
				"source_action_key": actKey, "payload": pMap, "status": "pending",
			})
		}
		b, _ := json.Marshal(map[string]any{
			"estado": "vista_previa_suscripcion", "draft_id": draftID,
			"service_name": prep.ServiceName, "amount": prep.Amount, "currency": prep.Currency, "next_due": prep.NextDue,
		})
		return string(b)

	case "consultar_suscripciones":
		rows, err := services.ListarSuscripciones(ctx.DB, ctx.UserID)
		if err != nil || len(rows) == 0 {
			return "Todavía no tienes suscripciones registradas."
		}
		var lines []string
		for _, r := range rows {
			if r["status"] == "cancelled" {
				continue
			}
			plan := ""
			if p, _ := r["plan_name"].(string); p != "" {
				plan = " (" + p + ")"
			}
			st := "pausada"
			if r["status"] == "active" {
				st = "activa"
			}
			lines = append(lines, fmt.Sprintf("- %v%s: %v %.2f; próximo cobro %v (%s)", r["service_name"], plan, r["currency"], r["amount"], r["next_due"], st))
		}
		if len(lines) == 0 {
			return "No tienes suscripciones activas o pausadas."
		}
		return strings.Join(lines, "\n")

	case "resumen_gasto_suscripciones":
		s, err := services.ResumenSuscripciones(ctx.DB, ctx.UserID)
		if err != nil {
			return fmt.Sprintf("Error: %v", err)
		}
		cnt, _ := s["active_count"].(int)
		if cnt == 0 {
			return "No tienes suscripciones activas registradas."
		}
		mt, _ := s["monthly_totals"].(map[string]float64)
		var parts []string
		for c, a := range mt {
			parts = append(parts, fmt.Sprintf("%s %.2f/mes", c, a))
		}
		return fmt.Sprintf("Tienes %d suscripciones activas. Equivalente mensual: %s. Próximas en 7 días: %v; en 30 días: %v.",
			cnt, strings.Join(parts, " · "), s["upcoming_7_days"], s["upcoming_30_days"])

	case "actualizar_estado_suscripcion":
		service := argStr(args, "service_name", "")
		single, matches, err := findSubscriptionByService(ctx.DB, ctx.UserID, service)
		if err != nil {
			return "Error consultando suscripciones."
		}
		if single == nil {
			if len(matches) > 0 {
				return "Hay varias coincidencias; indica cuál servicio o plan quieres cambiar."
			}
			return fmt.Sprintf("No encontré una suscripción llamada %s.", service)
		}
		st := strings.ToLower(strings.TrimSpace(argStr(args, "status", "")))
		aliases := map[string]string{"pausada": "paused", "pausar": "paused", "activa": "active", "reanudar": "active", "cancelada": "cancelled", "cancelar": "cancelled"}
		if mapped, ok := aliases[st]; ok {
			st = mapped
		}
		updated, err := services.CambiarEstadoSuscripcion(ctx.DB, ctx.UserID, fmt.Sprint(single["id"]), st)
		if err != nil {
			return err.Error()
		}
		ctx.WsManager.BroadcastToUser(ctx.UserID, "subscriptions_updated", updated)
		labels := map[string]string{"active": "activa", "paused": "pausada", "cancelled": "cancelada"}
		msg := fmt.Sprintf("%v quedó %s.", updated["service_name"], labels[st])
		ctx.DirectActionResults = append(ctx.DirectActionResults, msg)
		return msg

	case "confirmar_pago_suscripcion":
		service := argStr(args, "service_name", "")
		single, matches, err := findSubscriptionByService(ctx.DB, ctx.UserID, service)
		if err != nil {
			return "Error consultando suscripciones."
		}
		if single == nil {
			if len(matches) > 0 {
				return "Hay varias coincidencias; indica el plan exacto antes de registrar el pago."
			}
			return fmt.Sprintf("No encontré una suscripción llamada %s.", service)
		}
		var amtPtr *float64
		if a, ok := argFloat(args, "amount"); ok {
			amtPtr = &a
		}
		var curPtr *string
		if c := argStr(args, "currency", ""); c != "" {
			curPtr = &c
		}
		res, err := services.MarcarSuscripcionPagada(
			ctx.DB, ctx.HTTPClient, ctx.CurrencyCache, ctx.UserID, fmt.Sprint(single["id"]),
			amtPtr, curPtr, nil, nil, ctx.SourceMessageID,
		)
		if err != nil {
			return fmt.Sprintf("No pude registrar el pago: %v", err)
		}
		if res["status"] == "already_paid" {
			pay := res["payment"].(map[string]any)
			msg := fmt.Sprintf("El pago del ciclo %v de %s ya estaba registrado; no se creó otro egreso.", pay["cycle_due_date"], service)
			ctx.DirectActionResults = append(ctx.DirectActionResults, msg)
			return msg
		}
		ctx.WsManager.BroadcastToUser(ctx.UserID, "transactions_updated", res["transaction"])
		ctx.WsManager.BroadcastToUser(ctx.UserID, "subscriptions_updated", res["subscription"])
		txObj := res["transaction"].(models.TransactionResponse)
		subObj := res["subscription"].(map[string]any)
		msg := fmt.Sprintf("Pago de %s registrado: egreso de S/ %.2f el %s. Próximo cobro: %v.", service, txObj.Monto, txObj.Fecha, subObj["next_due"])
		ctx.DirectActionResults = append(ctx.DirectActionResults, msg)
		return msg
	}
	return "Herramienta desconocida: " + name
}
