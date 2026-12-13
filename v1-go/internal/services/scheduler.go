package services

import (
	"context"
	"database/sql"
	"fmt"
	"log"
	"math"
	"net/http"
	"time"

	"finanzas-bot/internal/config"
)

type TelegramSenderFunc func(chatID int64, text string, replyMarkup any) bool

func VerificarYEnviarRecordatorios(_ config.Settings, db *sql.DB, _ *http.Client, sendFn TelegramSenderFunc) int {
	hoy := config.LimaTodayStr()
	enviados := 0

	rows, err := db.Query(
		`SELECT r.id, r.user_id, r.titulo, r.fecha, r.descripcion, u.telegram_chat_id
		 FROM reminders r
		 JOIN users u ON u.id = r.user_id
		 WHERE r.activo = 1 AND r.notificado = 0 AND u.telegram_chat_id IS NOT NULL AND r.fecha <= ?
		 ORDER BY r.fecha ASC`,
		hoy,
	)
	if err == nil {
		type rem struct {
			id, userID, titulo, fecha, desc string
			chatID                          int64
		}
		var items []rem
		for rows.Next() {
			var it rem
			if rows.Scan(&it.id, &it.userID, &it.titulo, &it.fecha, &it.desc, &it.chatID) == nil {
				items = append(items, it)
			}
		}
		_ = rows.Close()
		for _, it := range items {
			detalle := ""
			if it.desc != "" {
				detalle = "\n📝 " + it.desc
			}
			msg := fmt.Sprintf("⏰ *Recordatorio de pago*\n• *%s*\n• Fecha programada: `%s`%s", it.titulo, it.fecha, detalle)
			if sendFn(it.chatID, msg, nil) {
				_, _ = db.Exec("UPDATE reminders SET notificado = 1 WHERE id = ? AND user_id = ?", it.id, it.userID)
				enviados++
			}
		}
	}

	subs, err := SuscripcionesPorNotificar(db)
	if err == nil {
		for _, sub := range subs {
			chatID, _ := sub["telegram_chat_id"].(int64)
			userID, _ := sub["user_id"].(string)
			if chatID == 0 || userID == "" {
				continue
			}
			daysUntil, _ := sub["days_until_due"].(int)
			stage, _ := sub["notification_stage"].(string)
			timing := "hoy"
			if stage == "upcoming" {
				timing = fmt.Sprintf("en %d día/s", daysUntil)
			} else if daysUntil < 0 {
				timing = fmt.Sprintf("venció hace %d día/s", int(math.Abs(float64(daysUntil))))
			}
			plan := ""
			if p, _ := sub["plan_name"].(string); p != "" {
				plan = " · " + p
			}
			subID, _ := sub["id"].(string)
			nextDue, _ := sub["next_due"].(string)
			msg := fmt.Sprintf(
				"🔔 *Suscripción: %s%s*\n• Cobro: %s %.2f\n• Fecha: `%s` (%s)\n\nPulsa *Ya pagué* cuando se haya realizado el cobro.",
				sub["service_name"], plan, sub["currency"], sub["amount"], nextDue, timing,
			)
			markup := map[string]any{
				"inline_keyboard": [][]map[string]any{{
					{"text": "✅ Ya pagué", "callback_data": fmt.Sprintf("sub:paid:%s:%s", subID, nextDue)},
				}},
			}
			if sendFn(chatID, msg, markup) {
				_ = MarcarAvisoSuscripcionEnviado(db, userID, subID, nextDue, stage)
				enviados++
			}
		}
	}

	if sendFn != nil {
		// Recordatorios de Juntas / Metas con próxima fecha dentro de 2 días
		in2Days := config.LimaNow().AddDate(0, 0, 2).Format("2006-01-02")
		gRows, gErr := db.Query(
			`SELECT g.id, g.user_id, g.kind, g.nombre, g.cuota_periodica, g.moneda, g.proxima_fecha, g.turno_junta, u.telegram_chat_id
			 FROM savings_goals g
			 JOIN users u ON u.id = g.user_id
			 WHERE g.activo = 1 AND g.proxima_fecha <> '' AND g.proxima_fecha <= ?
			   AND g.ultimo_aviso <> g.proxima_fecha AND u.telegram_chat_id IS NOT NULL`,
			in2Days,
		)
		if gErr == nil {
			type gItem struct {
				id, userID, kind, nombre, mon, prox string
				cuota                               float64
				turno                               int
				chatID                              int64
			}
			var gList []gItem
			for gRows.Next() {
				var it gItem
				if gRows.Scan(&it.id, &it.userID, &it.kind, &it.nombre, &it.cuota, &it.mon, &it.prox, &it.turno, &it.chatID) == nil {
					gList = append(gList, it)
				}
			}
			_ = gRows.Close()
			for _, it := range gList {
				titulo := "🎯 *Meta de ahorro*"
				if it.kind == "junta" {
					titulo = "🤝 *Cuota de Junta / Pandero*"
				}
				extra := ""
				if it.kind == "junta" && it.turno > 0 {
					extra = fmt.Sprintf("\n• Tu turno de cobro: #%d", it.turno)
				}
				msg := fmt.Sprintf("%s\n• *%s*\n• Aporte sugerido: *%s %.2f*\n• Fecha: `%s`%s", titulo, it.nombre, it.mon, it.cuota, it.prox, extra)
				if sendFn(it.chatID, msg, nil) {
					_, _ = db.Exec("UPDATE savings_goals SET ultimo_aviso = ? WHERE id = ? AND user_id = ?", it.prox, it.id, it.userID)
					enviados++
				}
			}
		}

		// Alertas de fecha límite de pago de Tarjetas de Crédito (hasta 3 días antes)
		cRows, cErr := db.Query(
			`SELECT c.id, c.user_id, c.nombre, c.banco, c.dia_pago, c.ultimo_aviso_pago, u.telegram_chat_id
			 FROM credit_cards c
			 JOIN users u ON u.id = c.user_id
			 WHERE c.activo = 1 AND u.telegram_chat_id IS NOT NULL`,
		)
		if cErr == nil {
			type cItem struct {
				id, userID, nombre, banco, lastSent string
				diaPago                             int
				chatID                              int64
			}
			var cList []cItem
			for cRows.Next() {
				var it cItem
				if cRows.Scan(&it.id, &it.userID, &it.nombre, &it.banco, &it.diaPago, &it.lastSent, &it.chatID) == nil {
					cList = append(cList, it)
				}
			}
			_ = cRows.Close()
			for _, it := range cList {
				proxPago, dias := nextDayOfMonthLima(it.diaPago)
				if dias <= 3 && it.lastSent != proxPago {
					bancoTxt := ""
					if it.banco != "" {
						bancoTxt = " (" + it.banco + ")"
					}
					msg := fmt.Sprintf("💳 *Aviso de Tarjeta de Crédito*\n• *%s%s*\n• Fecha límite de pago: `%s` (en %d día/s)\n\nEvita intereses moratorios pagando antes del vencimiento.", it.nombre, bancoTxt, proxPago, dias)
					if sendFn(it.chatID, msg, nil) {
						_, _ = db.Exec("UPDATE credit_cards SET ultimo_aviso_pago = ? WHERE id = ? AND user_id = ?", proxPago, it.id, it.userID)
						enviados++
					}
				}
			}
		}

		// Alertas de deudas con fecha compromiso vencida o de hoy
		dRows, dErr := db.Query(
			`SELECT d.id, d.user_id, d.persona, d.monto, COALESCE(NULLIF(d.moneda, ''), 'PEN'), d.tipo, d.descripcion, d.fecha_limite, u.telegram_chat_id
			 FROM debts d
			 JOIN users u ON u.id = d.user_id
			 WHERE d.activo = 1 AND d.fecha_limite <> '' AND d.fecha_limite <= ?
			   AND d.ultimo_aviso <> d.fecha_limite AND u.telegram_chat_id IS NOT NULL`,
			hoy,
		)
		if dErr == nil {
			type dItem struct {
				id, userID, persona, mon, tipo, desc, flim string
				monto                                      float64
				chatID                                     int64
			}
			var dList []dItem
			for dRows.Next() {
				var it dItem
				if dRows.Scan(&it.id, &it.userID, &it.persona, &it.monto, &it.mon, &it.tipo, &it.desc, &it.flim, &it.chatID) == nil {
					dList = append(dList, it)
				}
			}
			_ = dRows.Close()
			for _, it := range dList {
				accion := "Te prometió pagar"
				if it.tipo == "debo" {
					accion = "Prometiste pagarle a"
				}
				msg := fmt.Sprintf("🤝 *Recordatorio de deuda*\n• %s *%s*: *%s %.2f*\n• Fecha acordada: `%s`", accion, it.persona, it.mon, it.monto, it.flim)
				if it.desc != "" {
					msg += "\n• Motivo: " + it.desc
				}
				if sendFn(it.chatID, msg, nil) {
					_, _ = db.Exec("UPDATE debts SET ultimo_aviso = ? WHERE id = ? AND user_id = ?", it.flim, it.id, it.userID)
					enviados++
				}
			}
		}
	}

	return enviados
}

func RunReminderScheduler(ctx context.Context, s config.Settings, db *sql.DB, client *http.Client, sendFn TelegramSenderFunc) {
	log.Println("Scheduler local de recordatorios iniciado (Go).")
	VerificarYEnviarRecordatorios(s, db, client, sendFn)
	ticker := time.NewTicker(60 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			log.Println("Scheduler local detenido (Go).")
			return
		case <-ticker.C:
			VerificarYEnviarRecordatorios(s, db, client, sendFn)
		}
	}
}
