package bot

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"time"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/models"
	"finanzas-bot/internal/services"
)

var (
	botMsgTrackerMu sync.RWMutex
	botMsgTrackerFn func(chatID, messageID int64)
)

func setBotMessageTracker(fn func(chatID, messageID int64)) {
	botMsgTrackerMu.Lock()
	botMsgTrackerFn = fn
	botMsgTrackerMu.Unlock()
}

func trackSentBotMessage(chatID, messageID int64) {
	if chatID == 0 || messageID <= 0 {
		return
	}
	botMsgTrackerMu.RLock()
	fn := botMsgTrackerFn
	botMsgTrackerMu.RUnlock()
	if fn != nil {
		fn(chatID, messageID)
	}
}

func SplitTelegramMessage(text string, maxLen int) []string {
	runes := []rune(text)
	if len(runes) <= maxLen {
		return []string{text}
	}
	var chunks []string
	var cur strings.Builder
	for _, line := range strings.Split(text, "\n") {
		if cur.Len() > 0 && len([]rune(cur.String()))+len([]rune(line))+1 > maxLen {
			chunks = append(chunks, strings.TrimRight(cur.String(), "\n"))
			cur.Reset()
		}
		if cur.Len() > 0 {
			cur.WriteByte('\n')
		}
		cur.WriteString(line)
	}
	if cur.Len() > 0 {
		chunks = append(chunks, cur.String())
	}
	return chunks
}

// EnviarMensajeTelegram envía un texto largo dividido en bloques compatibles con Telegram.
func EnviarMensajeTelegram(s config.Settings, client *http.Client, chatID int64, text string, replyMarkup any) bool {
	_, ok := EnviarMensajeTelegramMsgID(s, client, chatID, text, replyMarkup)
	return ok
}

// EnviarMensajeTelegramMsgID envía un mensaje y devuelve el message_id del último bloque enviado.
func EnviarMensajeTelegramMsgID(s config.Settings, client *http.Client, chatID int64, text string, replyMarkup any) (int64, bool) {
	if !s.TelegramConfigured() {
		return 0, false
	}
	url := s.TelegramAPIURL() + "/sendMessage"
	chunks := SplitTelegramMessage(text, 4000)
	var lastMsgID int64
	for i, chunk := range chunks {
		payload := map[string]any{
			"chat_id":    chatID,
			"text":       chunk,
			"parse_mode": "Markdown",
		}
		if replyMarkup != nil && i == len(chunks)-1 {
			payload["reply_markup"] = replyMarkup
		}
		b, _ := json.Marshal(payload)
		resp, err := client.Post(url, "application/json", bytes.NewReader(b))
		if err == nil {
			var parsed struct {
				OK     bool `json:"ok"`
				Result struct {
					MessageID int64 `json:"message_id"`
				} `json:"result"`
			}
			_ = json.NewDecoder(resp.Body).Decode(&parsed)
			_ = resp.Body.Close()
			if resp.StatusCode == 200 {
				if parsed.Result.MessageID > 0 {
					lastMsgID = parsed.Result.MessageID
					trackSentBotMessage(chatID, parsed.Result.MessageID)
				}
				continue
			}
		}
		delete(payload, "parse_mode")
		b2, _ := json.Marshal(payload)
		resp2, err2 := client.Post(url, "application/json", bytes.NewReader(b2))
		if err2 != nil {
			return lastMsgID, false
		}
		var parsed2 struct {
			Result struct {
				MessageID int64 `json:"message_id"`
			} `json:"result"`
		}
		_ = json.NewDecoder(resp2.Body).Decode(&parsed2)
		_ = resp2.Body.Close()
		if resp2.StatusCode != 200 {
			return lastMsgID, false
		}
		if parsed2.Result.MessageID > 0 {
			lastMsgID = parsed2.Result.MessageID
			trackSentBotMessage(chatID, parsed2.Result.MessageID)
		}
	}
	return lastMsgID, true
}

// EnviarChatAction notifica a Telegram acciones en curso (p. ej. "typing").
func EnviarChatAction(s config.Settings, client *http.Client, chatID int64, action string) {
	if !s.TelegramConfigured() {
		return
	}
	if action == "" {
		action = "typing"
	}
	b, _ := json.Marshal(map[string]any{"chat_id": chatID, "action": action})
	if resp, err := client.Post(s.TelegramAPIURL()+"/sendChatAction", "application/json", bytes.NewReader(b)); err == nil {
		_, _ = io.Copy(io.Discard, resp.Body)
		_ = resp.Body.Close()
	}
}

func iniciarTypingLoop(s config.Settings, client *http.Client, chatID int64) context.CancelFunc {
	ctx, cancel := context.WithCancel(context.Background())
	EnviarChatAction(s, client, chatID, "typing")
	go func() {
		ticker := time.NewTicker(4 * time.Second)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
				EnviarChatAction(s, client, chatID, "typing")
			}
		}
	}()
	return cancel
}

func responderStatusOEnviar(s config.Settings, client *http.Client, chatID, statusMsgID int64, text string, replyMarkup any) {
	if statusMsgID > 0 && len([]rune(text)) <= 4000 {
		editarMensajeTelegram(s, client, chatID, statusMsgID, text, replyMarkup)
		return
	}
	chunks := SplitTelegramMessage(text, 4000)
	for i, chunk := range chunks {
		var kb any
		if i == len(chunks)-1 {
			kb = replyMarkup
		}
		if i == 0 && statusMsgID > 0 {
			editarMensajeTelegram(s, client, chatID, statusMsgID, chunk, kb)
		} else {
			EnviarMensajeTelegram(s, client, chatID, chunk, kb)
		}
	}
}

func editarMensajeTelegram(s config.Settings, client *http.Client, chatID, messageID int64, text string, replyMarkup any) {
	if !s.TelegramConfigured() {
		return
	}
	url := s.TelegramAPIURL() + "/editMessageText"
	payload := map[string]any{"chat_id": chatID, "message_id": messageID, "text": text, "parse_mode": "Markdown"}
	if replyMarkup != nil {
		payload["reply_markup"] = replyMarkup
	}
	b, _ := json.Marshal(payload)
	resp, err := client.Post(url, "application/json", bytes.NewReader(b))
	if err == nil {
		_, _ = io.Copy(io.Discard, resp.Body)
		_ = resp.Body.Close()
		if resp.StatusCode == 200 {
			return
		}
	}
	delete(payload, "parse_mode")
	b2, _ := json.Marshal(payload)
	if resp2, err2 := client.Post(url, "application/json", bytes.NewReader(b2)); err2 == nil {
		_, _ = io.Copy(io.Discard, resp2.Body)
		_ = resp2.Body.Close()
	}
}

func editarTecladoTelegram(s config.Settings, client *http.Client, chatID, messageID int64, replyMarkup any) {
	if !s.TelegramConfigured() {
		return
	}
	b, _ := json.Marshal(map[string]any{"chat_id": chatID, "message_id": messageID, "reply_markup": replyMarkup})
	if resp, err := client.Post(s.TelegramAPIURL()+"/editMessageReplyMarkup", "application/json", bytes.NewReader(b)); err == nil {
		_, _ = io.Copy(io.Discard, resp.Body)
		_ = resp.Body.Close()
	}
}

func responderCallback(s config.Settings, client *http.Client, cbID, text string) {
	if !s.TelegramConfigured() {
		return
	}
	b, _ := json.Marshal(map[string]any{"callback_query_id": cbID, "text": text})
	if resp, err := client.Post(s.TelegramAPIURL()+"/answerCallbackQuery", "application/json", bytes.NewReader(b)); err == nil {
		_, _ = io.Copy(io.Discard, resp.Body)
		_ = resp.Body.Close()
	}
}

func descargarArchivoTelegram(s config.Settings, client *http.Client, fileID string) ([]byte, error) {
	resp, err := client.Get(fmt.Sprintf("%s/getFile?file_id=%s", s.TelegramAPIURL(), fileID))
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return nil, fmt.Errorf("getFile HTTP %d", resp.StatusCode)
	}
	var res struct {
		Result struct {
			FilePath string `json:"file_path"`
		} `json:"result"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&res); err != nil || res.Result.FilePath == "" {
		return nil, fmt.Errorf("missing file_path")
	}
	dl, err := client.Get(s.TelegramFileURL() + "/" + res.Result.FilePath)
	if err != nil {
		return nil, err
	}
	defer dl.Body.Close()
	if dl.StatusCode != 200 {
		return nil, fmt.Errorf("file download HTTP %d", dl.StatusCode)
	}
	return io.ReadAll(dl.Body)
}

func consumeTelegramAIQuota(s config.Settings, db *sql.DB, client *http.Client, userID string, chatID, statusMsgID int64) bool {
	_, _, ok, err := services.ConsumeAIQuota(db, userID, s.AIDailyLimitPerUser)
	if err != nil {
		responderStatusOEnviar(s, client, chatID, statusMsgID, "⚠️ No pude verificar tu cuota diaria. Intenta de nuevo en un momento.", nil)
		return false
	}
	if !ok {
		responderStatusOEnviar(
			s, client, chatID, statusMsgID,
			fmt.Sprintf("⏳ *Límite diario de IA alcanzado (%d/%d)*\nYa usaste todas tus consultas inteligentes por hoy. Puedes registrar movimientos manualmente desde tu panel web o volver mañana.", s.AIDailyLimitPerUser, s.AIDailyLimitPerUser),
			nil,
		)
		return false
	}
	return true
}

func formatearPreviewBorrador(payload map[string]any, warn string) string {
	tipo, _ := payload["tipo"].(string)
	tipoTxt := "💸 *Egreso*"
	if tipo == "ingreso" {
		tipoTxt = "💰 *Ingreso*"
	}
	desc, _ := payload["descripcion"].(string)
	if desc == "" {
		desc = "Sin descripción"
	}
	mp, _ := payload["medio_pago"].(string)
	if mp == "" {
		mp = "Efectivo"
	}
	warnBlock := ""
	if warn != "" {
		warnBlock = fmt.Sprintf("\n\n⚠️ _%s_", warn)
	}
	return fmt.Sprintf(
		"🧾 *Vista previa del movimiento*\n• Tipo: %s\n• Monto: *S/ %.2f*\n• Categoría: *%v*\n• Medio: *%s*\n• Descripción: %s\n• Fecha: `%v`%s\n\n¿Confirmas guardarlo en tu registro?",
		tipoTxt, payload["monto"], payload["categoria"], mp, desc, payload["fecha"], warnBlock,
	)
}

func construirTecladoPreview(draftID, tipoActual string) map[string]any {
	otro := "Ingreso"
	if tipoActual == "ingreso" {
		otro = "Egreso"
	}
	return map[string]any{
		"inline_keyboard": [][]map[string]any{
			{{"text": "✅ Confirmar", "callback_data": "cb:confirm:" + draftID}, {"text": "❌ Cancelar", "callback_data": "cb:cancel:" + draftID}},
			{{"text": "🔄 " + otro, "callback_data": "cb:toggle:" + draftID}, {"text": "🏷️ Categoría", "callback_data": "cb:cats:" + draftID}, {"text": "💳 Medio", "callback_data": "cb:mps:" + draftID}},
		},
	}
}

func construirTecladoMediosPago(draftID string) map[string]any {
	var rows [][]map[string]any
	for i := 0; i < len(models.MediosPagoPermitidos); i += 3 {
		end := i + 3
		if end > len(models.MediosPagoPermitidos) {
			end = len(models.MediosPagoPermitidos)
		}
		var row []map[string]any
		for _, m := range models.MediosPagoPermitidos[i:end] {
			row = append(row, map[string]any{"text": m, "callback_data": "cb:setmp:" + draftID + ":" + m})
		}
		rows = append(rows, row)
	}
	rows = append(rows, []map[string]any{{"text": "⬅️ Volver", "callback_data": "cb:back:" + draftID}})
	return map[string]any{"inline_keyboard": rows}
}

func construirMenuRapidoPeru() map[string]any {
	return map[string]any{
		"inline_keyboard": [][]map[string]any{
			{{"text": "📅 Quincena", "callback_data": "menu:quincena"}, {"text": "🐜 Gasto Hormiga", "callback_data": "menu:hormiga"}},
			{{"text": "🤝 Deudas y Amigos", "callback_data": "menu:deudas"}, {"text": "📊 Topes", "callback_data": "menu:presupuestos"}},
			{{"text": "🎯 Metas y Juntas", "callback_data": "menu:metas"}, {"text": "💳 Tarjetas/Cuotas", "callback_data": "menu:tarjetas"}},
		},
	}
}

func formatearResumenMenuPeru(db *sql.DB, user services.UserRecord, topic string) string {
	switch topic {
	case "quincena":
		ins, err := services.ObtenerInsightsPeru(db, user.ID, "quincena")
		if err != nil {
			return "⚠️ No pude calcular tu balance de quincena."
		}
		mpMap, _ := ins["medios_pago"].(map[string]float64)
		var mpParts []string
		for k, v := range mpMap {
			mpParts = append(mpParts, fmt.Sprintf("%s S/ %.2f", k, v))
		}
		mpLine := "Sin egresos aún"
		if len(mpParts) > 0 {
			mpLine = strings.Join(mpParts, " · ")
		}
		return fmt.Sprintf("📅 *%v* (`%v` al `%v`)\n• Ingresos: *S/ %.2f*\n• Egresos: *S/ %.2f*\n• Balance: *S/ %.2f*\n• Medios: %s",
			ins["label"], ins["start_date"], ins["end_date"], ins["total_ingresos"], ins["total_egresos"], ins["balance_neto"], mpLine)
	case "hormiga":
		insW, _ := services.ObtenerInsightsPeru(db, user.ID, "week")
		insM, _ := services.ObtenerInsightsPeru(db, user.ID, "this_month")
		ghW := insW["gasto_hormiga"].(map[string]any)
		ghM := insM["gasto_hormiga"].(map[string]any)
		return fmt.Sprintf(
			"🐜 *Radar Gasto Hormiga (consumos ≤ S/ 20)*\n\n*Esta semana:*\n• %v microgastos = *S/ %.2f* (%.0f%% por Yape/Plin)\n\n*Este mes:*\n• %v microgastos = *S/ %.2f* (%.0f%% por Yape/Plin)\n• Representa el *%.1f%%* de tus egresos del mes.",
			ghW["count"], ghW["total"], ghW["digital_pct"],
			ghM["count"], ghM["total"], ghM["digital_pct"], ghM["pct_de_egresos"],
		)
	case "deudas":
		bal, _ := services.ObtenerBalancePorAmigo(db, user.ID)
		if len(bal) == 0 {
			return "🤝 No tienes deudas activas pendientes. Para dividir una salida dime: _'Pagué 160 de pollería con Carlos, Ana y Luis'_."
		}
		lines := []string{"🤝 *Balance neto con amigos y deudas:*"}
		for _, b := range bal {
			neto := b["neto"].(float64)
			if neto > 0 {
				lines = append(lines, fmt.Sprintf("• *%v* te debe *%v %.2f*", b["persona"], b["moneda"], neto))
			} else if neto < 0 {
				lines = append(lines, fmt.Sprintf("• Le debes a *%v* *%v %.2f*", b["persona"], b["moneda"], -neto))
			} else {
				lines = append(lines, fmt.Sprintf("• *%v* están a mano (S/ 0.00)", b["persona"]))
			}
		}
		return strings.Join(lines, "\n")
	case "presupuestos":
		list, _ := services.ListarPresupuestosConUso(db, user.ID)
		if len(list) == 0 {
			return "📊 Aún no defines topes de gasto. Dime por ejemplo: _'Ponme tope de 400 soles en salidas al mes'_."
		}
		lines := []string{"📊 *Tus topes de presupuesto:*"}
		for _, b := range list {
			icon := "🟢"
			if b["estado"] == "exceeded" {
				icon = "🔴"
			} else if b["estado"] == "warning" {
				icon = "🟡"
			}
			lines = append(lines, fmt.Sprintf("%s *%v* (%v): S/ %.2f / S/ %.2f (%.0f%%)", icon, b["categoria"], b["periodo"], b["gastado"], b["monto_limite"], b["porcentaje"]))
		}
		return strings.Join(lines, "\n")
	case "metas":
		list, _ := services.ListarMetasYJuntas(db, user.ID)
		if len(list) == 0 {
			return "🎯 No tienes metas ni juntas activas. Puedes crear tus alcancías o panderos en la pestaña *Fijos y Metas* de la web."
		}
		lines := []string{"🎯 *Metas de ahorro y Juntas:*"}
		for _, g := range list {
			icon := "🐷"
			extra := ""
			if g["kind"] == "junta" {
				icon = "🤝"
				if t, ok := g["turno_junta"].(int); ok && t > 0 {
					extra = fmt.Sprintf(" · Turno #%d", t)
				}
			}
			lines = append(lines, fmt.Sprintf("%s *%v*%s: %v %.2f / %.2f (%.0f%%)", icon, g["nombre"], extra, g["moneda"], g["monto_actual"], g["monto_objetivo"], g["porcentaje"]))
		}
		return strings.Join(lines, "\n")
	case "tarjetas":
		res, _ := services.ListarTarjetasConCuotas(db, user.ID)
		cards, _ := res["tarjetas"].([]map[string]any)
		if len(cards) == 0 {
			return "💳 No tienes tarjetas registradas. Agrégalas en *Fijos y Metas → Tarjetas* (sin números ni CVV) para recibir alertas de pago."
		}
		lines := []string{fmt.Sprintf("💳 *Tarjetas y Cuotas*\n• Cuotas/mes: *S/ %.2f* · *$ %.2f*", res["cuota_mensual_pen"], res["cuota_mensual_usd"])}
		for _, c := range cards {
			lines = append(lines, fmt.Sprintf("• *%v* (%v): pago `%v` (en %v d) · mensual S/ %.2f", c["nombre"], c["banco"], c["proximo_pago"], c["dias_para_pago"], c["cuota_mensual_pen"]))
		}
		return strings.Join(lines, "\n")
	default:
		return "Selecciona una opción del menú."
	}
}

func construirTecladoCategorias(draftID string) map[string]any {
	var rows [][]map[string]any
	for i := 0; i < len(models.CategoriasPermitidas); i += 3 {
		end := i + 3
		if end > len(models.CategoriasPermitidas) {
			end = len(models.CategoriasPermitidas)
		}
		var row []map[string]any
		for _, c := range models.CategoriasPermitidas[i:end] {
			row = append(row, map[string]any{"text": c, "callback_data": "cb:setcat:" + draftID + ":" + c})
		}
		rows = append(rows, row)
	}
	rows = append(rows, []map[string]any{{"text": "⬅️ Volver", "callback_data": "cb:back:" + draftID}})
	return map[string]any{"inline_keyboard": rows}
}

func manejarCallbackQuery(s config.Settings, db *sql.DB, client *http.Client, cache *services.CurrencyCache, ws *services.WsManager, cb map[string]any) {
	cbID, _ := cb["id"].(string)
	data, _ := cb["data"].(string)
	msg, _ := cb["message"].(map[string]any)
	chatObj, _ := msg["chat"].(map[string]any)
	chatFloat, okChat := chatObj["id"].(float64)
	if !okChat || (!strings.HasPrefix(data, "cb:") && !strings.HasPrefix(data, "sub:") && !strings.HasPrefix(data, "menu:") && !strings.HasPrefix(data, "acct:")) {
		responderCallback(s, client, cbID, "")
		return
	}
	chatID := int64(chatFloat)
	var messageID int64
	if mf, ok := msg["message_id"].(float64); ok {
		messageID = int64(mf)
	}
	user, authOK := services.GetUserByTelegramChatID(db, chatID)
	if !authOK {
		responderCallback(s, client, cbID, "Vincula tu cuenta web primero con /vincular CODIGO")
		return
	}

	if strings.HasPrefix(data, "acct:") {
		parts := strings.Split(data, ":")
		if len(parts) != 4 {
			responderCallback(s, client, cbID, "")
			return
		}
		kind, decision, tokenID := parts[1], parts[2], parts[3]
		var actionType, status, createdAt string
		err := db.QueryRow(
			"SELECT action_type, status, created_at FROM pending_actions WHERE id = ? AND user_id = ? AND chat_id = ?",
			tokenID, user.ID, chatID,
		).Scan(&actionType, &status, &createdAt)
		if err != nil || status != "pending" {
			responderCallback(s, client, cbID, "Esta confirmación ya fue procesada o expiró.")
			return
		}
		if decision == "cancel" {
			_, _ = db.Exec("UPDATE pending_actions SET status = 'cancelled' WHERE id = ? AND user_id = ?", tokenID, user.ID)
			responderCallback(s, client, cbID, "Acción cancelada.")
			if messageID > 0 {
				editarMensajeTelegram(s, client, chatID, messageID, "✅ *Operación cancelada.* Tus datos siguen intactos.", map[string]any{"inline_keyboard": []any{}})
			}
			return
		}
		// Validar ventana de 2 minutos para acciones destructivas
		if tCreated, perr := time.Parse("2006-01-02T15:04:05.000000-05:00", createdAt); perr == nil && time.Since(tCreated) > 2*time.Minute {
			_, _ = db.Exec("UPDATE pending_actions SET status = 'expired' WHERE id = ? AND user_id = ?", tokenID, user.ID)
			responderCallback(s, client, cbID, "La confirmación expiró (2 min). Vuelve a escribir el comando.")
			if messageID > 0 {
				editarMensajeTelegram(s, client, chatID, messageID, "⏳ *Confirmación expirada.* Si aún deseas continuar, ejecuta el comando nuevamente.", map[string]any{"inline_keyboard": []any{}})
			}
			return
		}
		if kind == "reset" && actionType == "reset_data" && decision == "confirm" {
			recentIDs := services.GetRecentTelegramBotMessages(db, user.ID, chatID)
			if err := services.ResetUserData(db, user.ID); err != nil {
				responderCallback(s, client, cbID, "Error reiniciando datos.")
				return
			}
			ws.BroadcastToUser(user.ID, "transactions_updated", map[string]any{"reset": true})
			responderCallback(s, client, cbID, "Datos reiniciados.")
			deleted := services.BorrarMensajesTelegramRecientes(s, client, chatID, recentIDs)
			services.EnviarAvisoDespedidaTelegram(s, client, chatID, fmt.Sprintf(
				"🧹 *Datos reiniciados correctamente*\n• Se borraron todos tus movimientos, deudas, topes, metas, tarjetas e historial de IA.\n• Se limpiaron *%d* mensajes recientes del bot (< 48h).\n• Tu cuenta y vinculación siguen activas.", deleted,
			))
			return
		}
		if kind == "delete" && actionType == "delete_account" && decision == "confirm" {
			_, recentIDs, err := services.DeleteUserAccount(db, user.ID)
			if err != nil {
				responderCallback(s, client, cbID, "Error eliminando la cuenta.")
				return
			}
			if messageID > 0 {
				recentIDs = append(recentIDs, messageID)
			}
			ws.BroadcastToUser(user.ID, "account_deleted", map[string]any{"deleted": true})
			responderCallback(s, client, cbID, "Cuenta eliminada.")
			deleted := services.BorrarMensajesTelegramRecientes(s, client, chatID, recentIDs)
			services.EnviarAvisoDespedidaTelegram(s, client, chatID, fmt.Sprintf(
				"🗑️ *Cuenta y datos eliminados definitivamente*\n• Se borró el 100%% de tu información en el servidor.\n• Se eliminaron *%d* mensajes recientes del bot (< 48h).\n\nℹ️ Por seguridad de Telegram, para borrar mensajes antiguos (> 48h) o tus propios mensajes toca *⋮ → Vaciar historial* (o *Eliminar chat*) aquí en Telegram.", deleted,
			))
			return
		}
		responderCallback(s, client, cbID, "")
		return
	}

	if strings.HasPrefix(data, "menu:") {
		topic := strings.TrimPrefix(data, "menu:")
		responderCallback(s, client, cbID, "")
		txt := formatearResumenMenuPeru(db, user, topic)
		EnviarMensajeTelegram(s, client, chatID, txt, construirMenuRapidoPeru())
		return
	}

	if strings.HasPrefix(data, "sub:") {
		parts := strings.Split(data, ":")
		if len(parts) == 4 && parts[1] == "create" && (parts[2] == "confirm" || parts[2] == "cancel") {
			draftID := parts[3]
			tx, err := db.Begin()
			if err != nil {
				return
			}
			var payloadStr, status string
			err = tx.QueryRow("SELECT payload_json, status FROM pending_actions WHERE id = ? AND user_id = ? AND chat_id = ? AND action_type = 'subscription_create'", draftID, user.ID, chatID).Scan(&payloadStr, &status)
			if err != nil {
				_ = tx.Rollback()
				responderCallback(s, client, cbID, "Vista previa de suscripción no encontrada.")
				return
			}
			if status != "pending" {
				_ = tx.Rollback()
				responderCallback(s, client, cbID, "Esta vista previa ya fue procesada.")
				return
			}
			if parts[2] == "cancel" {
				_, _ = tx.Exec("UPDATE pending_actions SET status = 'cancelled' WHERE id = ? AND user_id = ? AND status = 'pending'", draftID, user.ID)
				_ = tx.Commit()
				responderCallback(s, client, cbID, "Suscripción descartada.")
				if messageID > 0 {
					editarMensajeTelegram(s, client, chatID, messageID, "❌ *Registro de suscripción cancelado.*", map[string]any{"inline_keyboard": []any{}})
				}
				return
			}
			var in models.SuscripcionInput
			_ = json.Unmarshal([]byte(payloadStr), &in)
			prep, err := services.PrepareSubscription(in)
			if err != nil {
				_ = tx.Rollback()
				responderCallback(s, client, cbID, "No pude guardar la suscripción.")
				return
			}
			sub, err := services.InsertSubscriptionExec(tx, tx.QueryRow, user.ID, prep)
			if err != nil {
				_ = tx.Rollback()
				responderCallback(s, client, cbID, "No pude guardar la suscripción.")
				return
			}
			_, _ = tx.Exec("UPDATE pending_actions SET status = 'confirmed' WHERE id = ? AND user_id = ? AND status = 'pending'", draftID, user.ID)
			_ = tx.Commit()
			ws.BroadcastToUser(user.ID, "subscriptions_updated", sub)
			responderCallback(s, client, cbID, "Suscripción guardada.")
			if messageID > 0 {
				editarMensajeTelegram(s, client, chatID, messageID, fmt.Sprintf("✅ *Suscripción guardada*\n• %v\n• Próximo cobro: `%v`", sub["service_name"], sub["next_due"]), map[string]any{"inline_keyboard": []any{}})
			}
			return
		}
		if len(parts) == 4 && parts[1] == "paid" {
			cycle := parts[3]
			res, err := services.MarcarSuscripcionPagada(db, client, cache, user.ID, parts[2], nil, nil, nil, &cycle, "")
			if err != nil {
				responderCallback(s, client, cbID, err.Error())
				return
			}
			if res["status"] == "already_paid" {
				responderCallback(s, client, cbID, "Ese ciclo ya estaba registrado; no se duplicó el egreso.")
				return
			}
			ws.BroadcastToUser(user.ID, "transactions_updated", res["transaction"])
			ws.BroadcastToUser(user.ID, "subscriptions_updated", res["subscription"])
			responderCallback(s, client, cbID, "Pago y egreso registrados.")
			if messageID > 0 {
				txObj := res["transaction"].(models.TransactionResponse)
				subObj := res["subscription"].(map[string]any)
				editarMensajeTelegram(s, client, chatID, messageID, fmt.Sprintf("✅ *Pago registrado*\n• %v: S/ %.2f\n• Próxima fecha: `%v`", subObj["service_name"], txObj.Monto, subObj["next_due"]), map[string]any{"inline_keyboard": []any{}})
			}
		}
		return
	}

	parts := strings.SplitN(data, ":", 4)
	if len(parts) < 3 {
		responderCallback(s, client, cbID, "")
		return
	}
	action, draftID := parts[1], parts[2]
	switch action {
	case "chanchita":
		// cb:chanchita:confirm:<id> o cb:chanchita:cancel:<id>
		subParts := strings.Split(data, ":")
		if len(subParts) != 4 {
			responderCallback(s, client, cbID, "")
			return
		}
		decision, cDraftID := subParts[2], subParts[3]
		var pStr, status string
		err := db.QueryRow("SELECT payload_json, status FROM pending_actions WHERE id = ? AND user_id = ? AND chat_id = ? AND action_type = 'chanchita'", cDraftID, user.ID, chatID).Scan(&pStr, &status)
		if err != nil || status != "pending" {
			responderCallback(s, client, cbID, "Esta chanchita ya fue procesada.")
			return
		}
		if decision == "cancel" {
			_, _ = db.Exec("UPDATE pending_actions SET status = 'cancelled' WHERE id = ? AND user_id = ?", cDraftID, user.ID)
			responderCallback(s, client, cbID, "Chanchita cancelada.")
			if messageID > 0 {
				editarMensajeTelegram(s, client, chatID, messageID, "❌ *Chanchita cancelada.*", map[string]any{"inline_keyboard": []any{}})
			}
			return
		}
		var p map[string]any
		_ = json.Unmarshal([]byte(pStr), &p)
		concepto, _ := p["concepto"].(string)
		montoTotal, _ := p["monto_total"].(float64)
		mp, _ := p["medio_pago"].(string)
		cat, _ := p["categoria"].(string)
		incluyeYo, _ := p["incluye_yo"].(bool)
		rawAmigos, _ := p["amigos"].([]any)
		var partsIn []models.ChanchitaParticipant
		for _, a := range rawAmigos {
			partsIn = append(partsIn, models.ChanchitaParticipant{Persona: fmt.Sprint(a)})
		}
		regGasto := true
		res, err := services.CrearChanchita(db, user.ID, models.ChanchitaInput{
			Concepto: concepto, MontoTotal: montoTotal, Categoria: cat, MedioPago: mp,
			IncluyeYo: &incluyeYo, RegistrarMiGasto: &regGasto, Participantes: partsIn,
		})
		if err != nil {
			responderCallback(s, client, cbID, "Error: "+err.Error())
			return
		}
		_, _ = db.Exec("UPDATE pending_actions SET status = 'confirmed' WHERE id = ? AND user_id = ?", cDraftID, user.ID)
		ws.BroadcastToUser(user.ID, "debts_updated", res)
		if txObj, ok := res["transaction"]; ok {
			ws.BroadcastToUser(user.ID, "transactions_updated", txObj)
		}
		responderCallback(s, client, cbID, "Chanchita registrada.")
		if messageID > 0 {
			editarMensajeTelegram(s, client, chatID, messageID, fmt.Sprintf("✅ *Chanchita guardada: %s*\n• Total: *S/ %.2f* (%s)\n• Tu parte registrada: *S/ %.2f*\n• Deudas creadas para *%d* amigo/s en tu panel.", concepto, montoTotal, mp, res["mi_parte"], len(partsIn)), map[string]any{"inline_keyboard": []any{}})
		}
	case "confirm":
		txSQL, err := db.Begin()
		if err != nil {
			return
		}
		var pStr, status string
		var mh sql.NullString
		err = txSQL.QueryRow("SELECT payload_json, media_hash, status FROM pending_actions WHERE id = ? AND user_id = ? AND chat_id = ? AND action_type = 'transaction'", draftID, user.ID, chatID).Scan(&pStr, &mh, &status)
		if err != nil {
			_ = txSQL.Rollback()
			responderCallback(s, client, cbID, "Vista previa no encontrada.")
			return
		}
		if status != "pending" {
			_ = txSQL.Rollback()
			responderCallback(s, client, cbID, fmt.Sprintf("Ya procesado (%s).", status))
			return
		}
		var payload map[string]any
		_ = json.Unmarshal([]byte(pStr), &payload)
		monto, _ := payload["monto"].(float64)
		tipo, _ := payload["tipo"].(string)
		cat, _ := payload["categoria"].(string)
		mp, _ := payload["medio_pago"].(string)
		desc, _ := payload["descripcion"].(string)
		fecha, _ := payload["fecha"].(string)
		monOrig, _ := payload["moneda_original"].(string)
		var mOrigPtr *float64
		if m, ok := payload["monto_original"].(float64); ok {
			mOrigPtr = &m
		}
		var mhPtr *string
		if mh.Valid {
			mhPtr = &mh.String
		}
		txCreated, err := services.InsertarTransaccionExec(txSQL, user.ID, monto, tipo, cat, desc, fecha, monOrig, mOrigPtr, mhPtr, mp)
		if err != nil {
			_ = txSQL.Rollback()
			responderCallback(s, client, cbID, "No pude guardar el movimiento.")
			return
		}
		resUpd, _ := txSQL.Exec("UPDATE pending_actions SET status = 'confirmed' WHERE id = ? AND user_id = ? AND status = 'pending'", draftID, user.ID)
		if n, _ := resUpd.RowsAffected(); n != 1 {
			_ = txSQL.Rollback()
			responderCallback(s, client, cbID, "Esta vista previa ya fue procesada.")
			return
		}
		_ = txSQL.Commit()
		ws.BroadcastToUser(user.ID, "transactions_updated", txCreated)
		resumen, _ := services.ObtenerResumenGeneral(db, user.ID)
		budgetAlert := ""
		if txCreated.Tipo == "egreso" {
			budgetAlert = services.EvaluarAlertaPresupuesto(db, user.ID, txCreated.Categoria)
		}
		emoji := "💸"
		if txCreated.Tipo == "ingreso" {
			emoji = "💰"
		}
		dTxt := txCreated.Descripcion
		if dTxt == "" {
			dTxt = "Sin descripción"
		}
		txt := fmt.Sprintf("✅ *Movimiento guardado*\n• %s *%s*: *S/ %.2f* (%s · %s)\n• %s | `%s`\n\n💼 Balance neto actual: *S/ %.2f*", emoji, txCreated.Tipo, txCreated.Monto, txCreated.Categoria, txCreated.MedioPago, dTxt, txCreated.Fecha, resumen["balance_neto"])
		if budgetAlert != "" {
			txt += "\n\n" + budgetAlert
		}
		responderCallback(s, client, cbID, "Guardado")
		if messageID > 0 {
			editarMensajeTelegram(s, client, chatID, messageID, txt, map[string]any{"inline_keyboard": []any{}})
		}
		GuardarMensajeHistorial(db, user.ID, chatID, "assistant", fmt.Sprintf("Confirmado %s S/ %.2f (%s · %s)", txCreated.Tipo, txCreated.Monto, txCreated.Categoria, txCreated.MedioPago))
	case "cancel":
		_, _ = db.Exec("UPDATE pending_actions SET status = 'cancelled' WHERE id = ? AND user_id = ? AND chat_id = ? AND status = 'pending'", draftID, user.ID, chatID)
		responderCallback(s, client, cbID, "Cancelado")
		if messageID > 0 {
			editarMensajeTelegram(s, client, chatID, messageID, "❌ *Registro cancelado.*", map[string]any{"inline_keyboard": []any{}})
		}
	case "toggle", "setcat", "setmp":
		var pStr, warn, status string
		if err := db.QueryRow("SELECT payload_json, duplicate_warning, status FROM pending_actions WHERE id = ? AND user_id = ? AND chat_id = ? AND action_type = 'transaction'", draftID, user.ID, chatID).Scan(&pStr, &warn, &status); err != nil || status != "pending" {
			return
		}
		var payload map[string]any
		_ = json.Unmarshal([]byte(pStr), &payload)
		if action == "toggle" {
			if payload["tipo"] == "egreso" {
				payload["tipo"] = "ingreso"
			} else {
				payload["tipo"] = "egreso"
			}
		} else if action == "setcat" && len(parts) == 4 {
			for _, c := range models.CategoriasPermitidas {
				if c == parts[3] {
					payload["categoria"] = c
					break
				}
			}
		} else if action == "setmp" && len(parts) == 4 {
			payload["medio_pago"] = services.NormalizarMedioPago(parts[3])
		}
		b, _ := json.Marshal(payload)
		_, _ = db.Exec("UPDATE pending_actions SET payload_json = ? WHERE id = ? AND user_id = ? AND status = 'pending'", string(b), draftID, user.ID)
		tipoNow, _ := payload["tipo"].(string)
		cbTxt := "Cambiado a " + tipoNow
		if action == "setcat" {
			cbTxt = fmt.Sprintf("Categoría: %v", payload["categoria"])
		} else if action == "setmp" {
			cbTxt = fmt.Sprintf("Medio: %v", payload["medio_pago"])
		}
		responderCallback(s, client, cbID, cbTxt)
		if messageID > 0 {
			editarMensajeTelegram(s, client, chatID, messageID, formatearPreviewBorrador(payload, warn), construirTecladoPreview(draftID, tipoNow))
		}
	case "cats", "mps", "back":
		var pStr, status string
		if err := db.QueryRow("SELECT payload_json, status FROM pending_actions WHERE id = ? AND user_id = ? AND chat_id = ?", draftID, user.ID, chatID).Scan(&pStr, &status); err != nil || status != "pending" {
			return
		}
		var payload map[string]any
		_ = json.Unmarshal([]byte(pStr), &payload)
		responderCallback(s, client, cbID, "")
		if messageID > 0 {
			if action == "cats" {
				editarTecladoTelegram(s, client, chatID, messageID, construirTecladoCategorias(draftID))
			} else if action == "mps" {
				editarTecladoTelegram(s, client, chatID, messageID, construirTecladoMediosPago(draftID))
			} else {
				tipoNow, _ := payload["tipo"].(string)
				editarTecladoTelegram(s, client, chatID, messageID, construirTecladoPreview(draftID, tipoNow))
			}
		}
	default:
		responderCallback(s, client, cbID, "")
	}
}

func unlinkedInlineKeyboard(s config.Settings) map[string]any {
	url := strings.TrimSpace(s.WebAppURL)
	if url == "" {
		url = "https://botfinanzaslima.tech"
	}
	return map[string]any{
		"inline_keyboard": [][]map[string]any{{
			{"text": "🌐 Crear cuenta en la web", "url": url},
		}},
	}
}

func manejarMensajeTelegram(s config.Settings, db *sql.DB, client *http.Client, cache *services.CurrencyCache, ws *services.WsManager, msg map[string]any) {
	chatObj, _ := msg["chat"].(map[string]any)
	chatFloat, ok := chatObj["id"].(float64)
	if !ok {
		return
	}
	chatID := int64(chatFloat)

	rawText, _ := msg["text"].(string)
	rawText = strings.TrimSpace(rawText)
	_, hasPhoto := msg["photo"]
	_, hasDoc := msg["document"]
	_, hasVoice := msg["voice"]

	user, linked := services.GetUserByTelegramChatID(db, chatID)

	if rawText != "" && !hasPhoto && !hasDoc && !hasVoice {
		fields := strings.Fields(rawText)
		cmd := strings.SplitN(strings.ToLower(fields[0]), "@", 2)[0]
		if strings.HasPrefix(cmd, "/vincular") {
			codeArg := ""
			if len(fields) > 1 {
				codeArg = strings.Join(fields[1:], "")
			}
			if codeArg == "" {
				EnviarMensajeTelegram(s, client, chatID, "🔗 Escribe tu código después del comando, por ejemplo:\n`/vincular MK-AB12CD`\n\nPuedes generarlo en la pestaña *Configuración* dentro de tu panel web.", nil)
				return
			}
			linkedUser, err := services.RedeemTelegramLinkCode(db, codeArg, chatID)
			if err != nil {
				EnviarMensajeTelegram(s, client, chatID, "⚠️ "+err.Error(), nil)
				return
			}
			ws.BroadcastToUser(linkedUser.ID, "account_updated", map[string]any{"telegram_linked": true})
			EnviarMensajeTelegram(
				s, client, chatID,
				fmt.Sprintf("✅ *¡Cuenta vinculada con @MistikitoBot!*\n\nHola *%s* (`%s`). Todo lo que envíes por aquí irá directo a tu panel privado.\n\n• Envía texto, audio o capturas Yape/Plin/PDF.\n• Comandos: `/balance`, `/cuota`, `/desvincular`", linkedUser.DisplayName, linkedUser.Email),
				nil,
			)
			return
		}

		if cmd == "/start" || cmd == "/ayuda" || cmd == "/help" {
			if !linked {
				EnviarMensajeTelegram(
					s, client, chatID,
					fmt.Sprintf("👋 *¡Bienvenido a @MistikitoBot!*\n\nPara empezar a registrar tus finanzas privadas:\n1. Crea tu cuenta o inicia sesión en:\n%s\n2. Entra a *Configuración* → toca *Generar código de vinculación*.\n3. Envíame `/vincular TU_CODIGO` aquí mismo.", s.WebAppURL),
					unlinkedInlineKeyboard(s),
				)
				return
			}
			EnviarMensajeTelegram(
				s, client, chatID,
				fmt.Sprintf("👋 *Hola %s · @MistikitoBot Perú*\n\n• Mándame capturas de *Yape, Plin, banco o PDF* y detecto el medio de pago automáticamente.\n• Escríbeme o manda audio: _'yapeé 14 de menú'_, _'pagué 160 de pollería con Carlos y Ana'_, _'Carlos me yapeó 40'_.\n• Comandos rápidos (sin gastar cuota IA): `/menu`, `/balance`, `/quincena`, `/hormiga`, `/deudas`, `/presupuestos`, `/metas`, `/tarjetas`, `/grati 2000`, `/cuota`", user.DisplayName),
				construirMenuRapidoPeru(),
			)
			return
		}
	}

	if !linked {
		EnviarMensajeTelegram(
			s, client, chatID,
			fmt.Sprintf("🔐 Tu Telegram aún no está vinculado a ninguna cuenta.\n\nCrea tu cuenta en:\n%s\nGenera tu código en *Configuración* y envíame `/vincular TU_CODIGO`.", s.WebAppURL),
			unlinkedInlineKeyboard(s),
		)
		return
	}

	if rawText != "" && !hasPhoto && !hasDoc && !hasVoice {
		cmd := strings.SplitN(strings.ToLower(strings.Fields(rawText)[0]), "@", 2)[0]
		if cmd == "/" || cmd == "/menu" {
			EnviarMensajeTelegram(s, client, chatID, "🇵🇪 *Menú rápido de @MistikitoBot*\nElige una consulta instantánea (no consume cuota IA):", construirMenuRapidoPeru())
			return
		}
		if cmd == "/borrardatos" {
			tokenID := services.NewShortID(12)
			nowIso := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
			_, _ = db.Exec(
				"INSERT INTO pending_actions (id, user_id, chat_id, action_type, payload_json, status, created_at) VALUES (?, ?, ?, 'reset_data', '{}', 'pending', ?)",
				tokenID, user.ID, chatID, nowIso,
			)
			kb := map[string]any{
				"inline_keyboard": [][]map[string]any{
					{{"text": "⚠️ Sí, reiniciar todos mis datos", "callback_data": "acct:reset:confirm:" + tokenID}},
					{{"text": "❌ Cancelar", "callback_data": "acct:reset:cancel:" + tokenID}},
				},
			}
			EnviarMensajeTelegram(s, client, chatID, "⚠️ *¿Reiniciar todos tus datos financieros?*\n\nEsto borrará de forma irreversible tus movimientos, papelera, deudas, chanchitas, topes, metas/juntas, tarjetas, suscripciones, historial IA y mensajes recientes del bot (< 48h).\n\n✅ *Tu cuenta web y vinculación con Telegram se conservarán.*\n⏳ Esta confirmación expira en 2 minutos.", kb)
			return
		}
		if cmd == "/eliminarcuenta" {
			tokenID := services.NewShortID(12)
			nowIso := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
			_, _ = db.Exec(
				"INSERT INTO pending_actions (id, user_id, chat_id, action_type, payload_json, status, created_at) VALUES (?, ?, ?, 'delete_account', '{}', 'pending', ?)",
				tokenID, user.ID, chatID, nowIso,
			)
			kb := map[string]any{
				"inline_keyboard": [][]map[string]any{
					{{"text": "🗑️ Sí, eliminar mi cuenta definitivamente", "callback_data": "acct:delete:confirm:" + tokenID}},
					{{"text": "❌ Cancelar", "callback_data": "acct:delete:cancel:" + tokenID}},
				},
			}
			EnviarMensajeTelegram(s, client, chatID, "🚨 *¿Eliminar tu cuenta y todos tus datos definitivamente?*\n\n• Se borrará el 100% de tu cuenta y datos del servidor (irreversible).\n• El bot eliminará automáticamente sus mensajes de las últimas 48h.\n• Para mensajes más antiguos (> 48h) o tus propios mensajes podrás usar *⋮ → Vaciar historial* en Telegram.\n\n⏳ Esta confirmación expira en 2 minutos.", kb)
			return
		}
		if cmd == "/desvincular" {
			if uid, ok := services.UnlinkTelegramByChatID(db, chatID); ok {
				ws.BroadcastToUser(uid, "account_updated", map[string]any{"telegram_linked": false})
				EnviarMensajeTelegram(s, client, chatID, "🔓 Telegram desvinculado de tu cuenta correctamente. Para conectarlo de nuevo usa `/vincular CODIGO`.", nil)
			}
			return
		}
		if cmd == "/cuota" {
			used, rem, err := services.GetAIQuotaStatus(db, user.ID, s.AIDailyLimitPerUser)
			if err == nil {
				if s.AIDailyLimitPerUser <= 0 {
					EnviarMensajeTelegram(s, client, chatID, fmt.Sprintf("🤖 Consultas IA usadas hoy: *%d* (sin límite diario).", used), nil)
				} else {
					EnviarMensajeTelegram(s, client, chatID, fmt.Sprintf("🤖 *Cuota diaria de IA (%s)*\n• Usadas hoy: *%d / %d*\n• Restantes: *%d*", user.DisplayName, used, s.AIDailyLimitPerUser, rem), nil)
				}
			}
			return
		}
		if cmd == "/balance" {
			if r, err := services.ObtenerResumenGeneral(db, user.ID); err == nil {
				EnviarMensajeTelegram(s, client, chatID, fmt.Sprintf("💼 *Resumen actual (%s)*\n• Ingresos: *S/ %.2f*\n• Egresos: *S/ %.2f*\n• Balance Neto: *S/ %.2f*", user.DisplayName, r["total_ingresos"], r["total_egresos"], r["balance_neto"]), construirMenuRapidoPeru())
			}
			return
		}
		if cmd == "/quincena" || cmd == "/hormiga" || cmd == "/deudas" || cmd == "/presupuestos" || cmd == "/metas" || cmd == "/tarjetas" {
			topic := strings.TrimPrefix(cmd, "/")
			EnviarMensajeTelegram(s, client, chatID, formatearResumenMenuPeru(db, user, topic), construirMenuRapidoPeru())
			return
		}
		if cmd == "/grati" {
			fields := strings.Fields(rawText)
			if len(fields) < 2 {
				EnviarMensajeTelegram(s, client, chatID, "🎁 Escribe el monto de tu gratificación o CTS, por ejemplo:\n`/grati 2500`", nil)
				return
			}
			val, err := strconv.ParseFloat(strings.ReplaceAll(fields[1], ",", ""), 64)
			if err != nil || val <= 0 {
				EnviarMensajeTelegram(s, client, chatID, "⚠️ Monto inválido. Ejemplo: `/grati 2500`", nil)
				return
			}
			r := services.CalcularRepartoGrati(val)
			EnviarMensajeTelegram(s, client, chatID, fmt.Sprintf(
				"🎁 *Plan sugerido para tu Grati / CTS (S/ %.2f)*\n• 💳 *40%% Deudas y tarjetas:* S/ %.2f\n• 🛡️ *30%% Fondo de emergencia:* S/ %.2f\n• 🎯 *20%% Metas / Junta / Ahorro:* S/ %.2f\n• 🎉 *10%% Gustos y celebrar:* S/ %.2f",
				r["monto"], r["deudas_tarjetas"], r["fondo_emergencia"], r["metas_inversion"], r["gustos_celebrar"],
			), nil)
			return
		}
	}

	srcMsgID := ""
	if mf, ok := msg["message_id"].(float64); ok {
		srcMsgID = fmt.Sprintf("%d", int64(mf))
	}

	if hasPhoto {
		photos, _ := msg["photo"].([]any)
		if len(photos) == 0 {
			return
		}
		stopTyping := iniciarTypingLoop(s, client, chatID)
		defer stopTyping()
		statusMsgID, _ := EnviarMensajeTelegramMsgID(s, client, chatID, "📸 _Analizando captura..._", nil)
		if !consumeTelegramAIQuota(s, db, client, user.ID, chatID, statusMsgID) {
			return
		}

		pick := photos[len(photos)-1].(map[string]any)
		if len(photos) >= 2 {
			pick = photos[len(photos)-2].(map[string]any)
		}
		bytesData, err := descargarArchivoTelegram(s, client, fmt.Sprint(pick["file_id"]))
		if err != nil {
			responderStatusOEnviar(s, client, chatID, statusMsgID, "⚠️ No pude descargar la imagen de Telegram.", nil)
			return
		}
		caption, _ := msg["caption"].(string)
		ext, err := services.AnalizarReciboConIA(s, db, client, cache, user.ID, bytesData, "image/jpeg", caption, "")
		if err != nil {
			responderStatusOEnviar(s, client, chatID, statusMsgID, "⚠️ No pude analizar la captura. Intenta con otra imagen más clara.", nil)
			return
		}
		var mOrig *float64
		if f, ok := ext["monto_original"].(float64); ok {
			mOrig = &f
		}
		mpStr, _ := ext["medio_pago"].(string)
		draft, err := CrearBorradorTransaccion(
			db, user.ID, chatID, ext["monto"].(float64), ext["tipo"].(string), ext["categoria"].(string),
			ext["descripcion"].(string), ext["fecha"].(string), ext["moneda_original"].(string),
			mOrig, ext["media_hash"].(string), ext["duplicate_warning"].(string), srcMsgID, ext["media_hash"].(string), mpStr,
		)
		if err != nil {
			responderStatusOEnviar(s, client, chatID, statusMsgID, "⚠️ No pude preparar la vista previa de la captura.", nil)
			return
		}
		if exists, _ := draft["already_exists"].(bool); exists {
			responderStatusOEnviar(s, client, chatID, statusMsgID, "ℹ️ Esta captura ya tiene una vista previa activa o procesada.", nil)
			return
		}
		GuardarMensajeHistorial(db, user.ID, chatID, "user", strings.TrimSpace("[Captura] "+caption))
		p := draft["payload"].(map[string]any)
		responderStatusOEnviar(s, client, chatID, statusMsgID, formatearPreviewBorrador(p, fmt.Sprint(draft["duplicate_warning"])), construirTecladoPreview(fmt.Sprint(draft["id"]), fmt.Sprint(p["tipo"])))
		return
	}

	if hasDoc {
		doc, _ := msg["document"].(map[string]any)
		fname, _ := doc["file_name"].(string)
		if fname == "" {
			fname = "comprobante.pdf"
		}
		mime, _ := doc["mime_type"].(string)
		if strings.ToLower(mime) != "application/pdf" && !strings.HasSuffix(strings.ToLower(fname), ".pdf") {
			EnviarMensajeTelegram(s, client, chatID, "📄 Por ahora solo proceso documentos PDF o imágenes.", nil)
			return
		}
		stopTyping := iniciarTypingLoop(s, client, chatID)
		defer stopTyping()
		statusMsgID, _ := EnviarMensajeTelegramMsgID(s, client, chatID, "📄 _Analizando el documento PDF..._", nil)
		if !consumeTelegramAIQuota(s, db, client, user.ID, chatID, statusMsgID) {
			return
		}

		bytesData, err := descargarArchivoTelegram(s, client, fmt.Sprint(doc["file_id"]))
		if err != nil {
			responderStatusOEnviar(s, client, chatID, statusMsgID, "⚠️ No pude descargar el PDF.", nil)
			return
		}
		caption, _ := msg["caption"].(string)
		ext, err := services.AnalizarReciboConIA(s, db, client, cache, user.ID, bytesData, "application/pdf", caption, fname)
		if err != nil {
			responderStatusOEnviar(s, client, chatID, statusMsgID, "⚠️ No pude procesar el PDF.", nil)
			return
		}
		var mOrig *float64
		if f, ok := ext["monto_original"].(float64); ok {
			mOrig = &f
		}
		mpStr, _ := ext["medio_pago"].(string)
		draft, err := CrearBorradorTransaccion(
			db, user.ID, chatID, ext["monto"].(float64), ext["tipo"].(string), ext["categoria"].(string),
			ext["descripcion"].(string), ext["fecha"].(string), ext["moneda_original"].(string),
			mOrig, ext["media_hash"].(string), ext["duplicate_warning"].(string), srcMsgID, ext["media_hash"].(string), mpStr,
		)
		if err != nil {
			responderStatusOEnviar(s, client, chatID, statusMsgID, "⚠️ No pude preparar la vista previa del PDF.", nil)
			return
		}
		if exists, _ := draft["already_exists"].(bool); exists {
			responderStatusOEnviar(s, client, chatID, statusMsgID, "ℹ️ Este documento ya tiene una vista previa activa o procesada.", nil)
			return
		}
		GuardarMensajeHistorial(db, user.ID, chatID, "user", fmt.Sprintf("[PDF: %s]", fname))
		p := draft["payload"].(map[string]any)
		responderStatusOEnviar(s, client, chatID, statusMsgID, formatearPreviewBorrador(p, fmt.Sprint(draft["duplicate_warning"])), construirTecladoPreview(fmt.Sprint(draft["id"]), fmt.Sprint(p["tipo"])))
		return
	}

	texto := rawText
	prefixVoz := ""
	var statusMsgID int64
	var stopTyping context.CancelFunc
	if hasVoice {
		stopTyping = iniciarTypingLoop(s, client, chatID)
		defer func() {
			if stopTyping != nil {
				stopTyping()
			}
		}()
		statusMsgID, _ = EnviarMensajeTelegramMsgID(s, client, chatID, "🎙️ _Escuchando nota de voz..._", nil)
		if !consumeTelegramAIQuota(s, db, client, user.ID, chatID, statusMsgID) {
			return
		}

		voice, _ := msg["voice"].(map[string]any)
		audioBytes, err := descargarArchivoTelegram(s, client, fmt.Sprint(voice["file_id"]))
		if err != nil {
			responderStatusOEnviar(s, client, chatID, statusMsgID, "⚠️ No pude descargar la nota de voz.", nil)
			return
		}
		mime, _ := voice["mime_type"].(string)
		if mime == "" {
			mime = "audio/ogg"
		}
		tr, err := TranscribirAudioOpenAI(s, client, audioBytes, mime)
		if err != nil || tr == "" {
			responderStatusOEnviar(s, client, chatID, statusMsgID, "🎙️ No logré entender el audio.", nil)
			return
		}
		prefixVoz = fmt.Sprintf("🎙️ *Entendí:* \"%s\"\n\n", tr)
		texto = tr
	}

	if texto == "" {
		EnviarMensajeTelegram(s, client, chatID, "Envíame un texto, nota de voz, foto/captura o PDF.", nil)
		return
	}

	if stopTyping == nil {
		stopTyping = iniciarTypingLoop(s, client, chatID)
		defer stopTyping()
		statusMsgID, _ = EnviarMensajeTelegramMsgID(s, client, chatID, "💭 _Procesando..._", nil)
		if !consumeTelegramAIQuota(s, db, client, user.ID, chatID, statusMsgID) {
			return
		}
	}

	reply, drafts, suppress, err := EjecutarAgenteTexto(s, db, client, cache, ws, user, chatID, texto, srcMsgID)
	if err != nil {
		responderStatusOEnviar(s, client, chatID, statusMsgID, "⚠️ Ocurrió un error al procesar tu mensaje. Intenta de nuevo en unos segundos.", nil)
		return
	}
	if suppress && len(drafts) == 0 {
		responderStatusOEnviar(s, client, chatID, statusMsgID, "ℹ️ Esta solicitud ya tiene una vista previa; no se creó otra.", nil)
		return
	}
	GuardarMensajeHistorial(db, user.ID, chatID, "user", texto)
	if len(drafts) > 0 {
		for i, d := range drafts {
			if d["kind"] == "chanchita" {
				p := d["payload"].(map[string]any)
				did := fmt.Sprint(d["id"])
				amigosRaw, _ := p["amigos"].([]string)
				amigosTxt := strings.Join(amigosRaw, ", ")
				txt := fmt.Sprintf("🍕 *Vista previa de Chanchita*\n• Concepto: *%v*\n• Total pagado: *S/ %.2f* (%v)\n• Tu parte (egreso): *S/ %.2f*\n• Por cobrar a (%s): *S/ %.2f c/u*\n\n¿Registro tu parte y las deudas de tus amigos?", p["concepto"], p["monto_total"], p["medio_pago"], p["mi_parte"], amigosTxt, p["cuota"])
				kb := map[string]any{"inline_keyboard": [][]map[string]any{{{"text": "✅ Confirmar Chanchita", "callback_data": "cb:chanchita:confirm:" + did}, {"text": "❌ Cancelar", "callback_data": "cb:chanchita:cancel:" + did}}}}
				if i == 0 {
					responderStatusOEnviar(s, client, chatID, statusMsgID, txt, kb)
				} else {
					EnviarMensajeTelegram(s, client, chatID, txt, kb)
				}
			} else if d["kind"] == "subscription" {
				p := d["payload"].(map[string]any)
				did := fmt.Sprint(d["id"])
				txt := fmt.Sprintf("🧾 *Vista previa de suscripción*\n• Servicio: *%v*\n• Importe: *%v %.2f*\n• Próximo cobro: `%v`\n\nNo se realizará ningún cargo automático. ¿La guardo?", p["service_name"], p["currency"], p["amount"], p["next_due"])
				kb := map[string]any{"inline_keyboard": [][]map[string]any{{{"text": "✅ Confirmar suscripción", "callback_data": "sub:create:confirm:" + did}, {"text": "❌ Cancelar", "callback_data": "sub:create:cancel:" + did}}}}
				if i == 0 {
					responderStatusOEnviar(s, client, chatID, statusMsgID, txt, kb)
				} else {
					EnviarMensajeTelegram(s, client, chatID, txt, kb)
				}
			} else {
				p := d["payload"].(map[string]any)
				pfx := ""
				if i == 0 {
					pfx = prefixVoz
				}
				txt := pfx + formatearPreviewBorrador(p, fmt.Sprint(d["duplicate_warning"]))
				kb := construirTecladoPreview(fmt.Sprint(d["id"]), fmt.Sprint(p["tipo"]))
				if i == 0 {
					responderStatusOEnviar(s, client, chatID, statusMsgID, txt, kb)
				} else {
					EnviarMensajeTelegram(s, client, chatID, txt, kb)
				}
			}
		}
		GuardarMensajeHistorial(db, user.ID, chatID, "assistant", fmt.Sprintf("Vista previa enviada (%d acción/acciones).", len(drafts)))
		return
	}
	if reply == "" {
		reply = "Listo."
	}
	GuardarMensajeHistorial(db, user.ID, chatID, "assistant", reply)
	responderStatusOEnviar(s, client, chatID, statusMsgID, prefixVoz+reply, nil)
}

func RegistrarComandosTelegram(s config.Settings, client *http.Client) {
	if !s.TelegramConfigured() {
		return
	}
	commands := []map[string]string{
		{"command": "menu", "description": "Abrir menú rápido con botones"},
		{"command": "balance", "description": "Ver ingresos, egresos y saldo neto"},
		{"command": "quincena", "description": "Balance de la quincena actual"},
		{"command": "hormiga", "description": "Radar de gastos hormiga (<= S/ 20)"},
		{"command": "deudas", "description": "Ver deudas y balance neto con amigos"},
		{"command": "presupuestos", "description": "Ver avance de tus topes de gasto"},
		{"command": "metas", "description": "Ver metas de ahorro y juntas"},
		{"command": "tarjetas", "description": "Ver fechas de pago y cuotas de tarjetas"},
		{"command": "grati", "description": "Calcular reparto de Grati o CTS (ej: /grati 2500)"},
		{"command": "cuota", "description": "Ver tus consultas IA disponibles hoy"},
		{"command": "vincular", "description": "Vincular cuenta web (/vincular CODIGO)"},
		{"command": "desvincular", "description": "Desvincular tu cuenta de Telegram"},
		{"command": "borrardatos", "description": "Reiniciar tus datos (conservando la cuenta)"},
		{"command": "eliminarcuenta", "description": "Eliminar tu cuenta y todos tus datos"},
		{"command": "ayuda", "description": "Ver guía rápida de uso"},
	}
	b, _ := json.Marshal(map[string]any{"commands": commands})
	if resp, err := client.Post(s.TelegramAPIURL()+"/setMyCommands", "application/json", bytes.NewReader(b)); err == nil {
		raw, _ := io.ReadAll(resp.Body)
		_ = resp.Body.Close()
		if resp.StatusCode == 200 {
			log.Printf("Comandos de Telegram registrados (%d comandos).", len(commands))
		} else {
			log.Printf("Error registrando comandos Telegram HTTP %d: %s", resp.StatusCode, string(raw))
		}
	}
	mb, _ := json.Marshal(map[string]any{"menu_button": map[string]string{"type": "commands"}})
	if resp, err := client.Post(s.TelegramAPIURL()+"/setChatMenuButton", "application/json", bytes.NewReader(mb)); err == nil {
		_, _ = io.Copy(io.Discard, resp.Body)
		_ = resp.Body.Close()
	}
}

func RunTelegramPolling(ctx context.Context, s config.Settings, db *sql.DB, client *http.Client, cache *services.CurrencyCache, ws *services.WsManager) {
	if !s.TelegramConfigured() {
		log.Println("Polling de Telegram omitido: falta TELEGRAM_BOT_TOKEN en .env")
		return
	}
	_, _ = client.Post(s.TelegramAPIURL()+"/deleteWebhook", "application/json", strings.NewReader(`{"drop_pending_updates":false}`))
	setBotMessageTracker(func(chatID, msgID int64) {
		services.TrackTelegramBotMessage(db, chatID, msgID)
	})
	defer setBotMessageTracker(nil)
	RegistrarComandosTelegram(s, client)
	log.Println("Telegram Long Polling iniciado (Go).")
	var offset int64 = 0
	var wg sync.WaitGroup
	defer wg.Wait()

	for {
		select {
		case <-ctx.Done():
			log.Println("Telegram Long Polling detenido (Go).")
			return
		default:
		}
		url := fmt.Sprintf("%s/getUpdates?offset=%d&timeout=25&allowed_updates=%%5B%%22message%%22,%%22callback_query%%22%%5D", s.TelegramAPIURL(), offset)
		req, _ := http.NewRequestWithContext(ctx, "GET", url, nil)
		resp, err := client.Do(req)
		if err != nil {
			if ctx.Err() != nil {
				return
			}
			time.Sleep(3 * time.Second)
			continue
		}
		var body struct {
			Result []map[string]any `json:"result"`
		}
		_ = json.NewDecoder(resp.Body).Decode(&body)
		_ = resp.Body.Close()

		for _, upd := range body.Result {
			if uid, ok := upd["update_id"].(float64); ok && int64(uid)+1 > offset {
				offset = int64(uid) + 1
			}
			u := upd
			if cb, ok := u["callback_query"].(map[string]any); ok {
				wg.Add(1)
				go func(c map[string]any) {
					defer wg.Done()
					manejarCallbackQuery(s, db, client, cache, ws, c)
				}(cb)
			} else if msg, ok := u["message"].(map[string]any); ok {
				wg.Add(1)
				go func(m map[string]any) {
					defer wg.Done()
					manejarMensajeTelegram(s, db, client, cache, ws, m)
				}(msg)
			}
		}
	}
}
