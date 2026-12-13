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

func obtenerChatIDAutorizado(s config.Settings, db *sql.DB) (int64, bool) {
	if s.TelegramAllowedChatID != nil {
		return *s.TelegramAllowedChatID, true
	}
	var val string
	if err := db.QueryRow("SELECT value FROM app_settings WHERE key = 'allowed_chat_id'").Scan(&val); err == nil {
		var id int64
		if _, err := fmt.Sscan(val, &id); err == nil {
			return id, true
		}
	}
	return 0, false
}

func VerificarYEnviarRecordatorios(s config.Settings, db *sql.DB, _ *http.Client, sendFn TelegramSenderFunc) int {
	chatID, ok := obtenerChatIDAutorizado(s, db)
	if !ok {
		return 0
	}
	hoy := config.LimaTodayStr()
	enviados := 0

	rows, err := db.Query("SELECT id, titulo, fecha, descripcion FROM reminders WHERE activo = 1 AND notificado = 0 AND fecha <= ? ORDER BY fecha ASC", hoy)
	if err == nil {
		type rem struct{ id, titulo, fecha, desc string }
		var items []rem
		for rows.Next() {
			var it rem
			if rows.Scan(&it.id, &it.titulo, &it.fecha, &it.desc) == nil {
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
			if sendFn(chatID, msg, nil) {
				_, _ = db.Exec("UPDATE reminders SET notificado = 1 WHERE id = ?", it.id)
				enviados++
			}
		}
	}

	subs, err := SuscripcionesPorNotificar(db)
	if err == nil {
		for _, sub := range subs {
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
				_ = MarcarAvisoSuscripcionEnviado(db, subID, nextDue, stage)
				enviados++
			}
		}
	}

	return enviados
}

func RunReminderScheduler(ctx context.Context, s config.Settings, db *sql.DB, client *http.Client, sendFn TelegramSenderFunc) {
	log.Println("Scheduler local de recordatorios iniciado (Go).")
	ticker := time.NewTicker(60 * time.Second)
	defer ticker.Stop()

	VerificarYEnviarRecordatorios(s, db, client, sendFn)
	for {
		select {
		case <-ctx.Done():
			log.Println("Scheduler local de recordatorios detenido (Go).")
			return
		case <-ticker.C:
			VerificarYEnviarRecordatorios(s, db, client, sendFn)
		}
	}
}
