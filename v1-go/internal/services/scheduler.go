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
