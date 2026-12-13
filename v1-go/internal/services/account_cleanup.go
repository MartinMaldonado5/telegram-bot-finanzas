package services

import (
	"bytes"
	"database/sql"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"time"

	"finanzas-bot/internal/config"
)

const telegramDeleteWindowSeconds = 47*3600 + 50*60 // 47h 50m margen seguro frente al límite de 48h de Telegram

// TrackTelegramBotMessage registra un message_id enviado por el bot para poder borrarlo en < 48h si el usuario elimina su cuenta.
func TrackTelegramBotMessage(db *sql.DB, chatID, messageID int64) {
	if db == nil || chatID == 0 || messageID <= 0 {
		return
	}
	nowUnix := time.Now().Unix()
	var userID string
	_ = db.QueryRow("SELECT id FROM users WHERE telegram_chat_id = ?", chatID).Scan(&userID)
	_, _ = db.Exec(
		`INSERT OR REPLACE INTO telegram_bot_messages (chat_id, message_id, user_id, sent_at_unix)
		 VALUES (?, ?, ?, ?)`,
		chatID, messageID, userID, nowUnix,
	)
	// Purga oportunista de registros más antiguos de 48h para no acumular basura
	_, _ = db.Exec("DELETE FROM telegram_bot_messages WHERE chat_id = ? AND sent_at_unix < ?", chatID, nowUnix-48*3600)
}

// GetRecentTelegramBotMessages devuelve los message_id enviados por el bot dentro de la ventana de < 48h.
func GetRecentTelegramBotMessages(db *sql.DB, userID string, chatID int64) []int64 {
	if db == nil {
		return nil
	}
	cutoff := time.Now().Unix() - telegramDeleteWindowSeconds
	var rows *sql.Rows
	var err error
	if chatID != 0 && userID != "" {
		rows, err = db.Query(
			`SELECT DISTINCT message_id FROM telegram_bot_messages
			 WHERE (chat_id = ? OR user_id = ?) AND sent_at_unix >= ?
			 ORDER BY sent_at_unix DESC LIMIT 500`,
			chatID, userID, cutoff,
		)
	} else if chatID != 0 {
		rows, err = db.Query(
			`SELECT DISTINCT message_id FROM telegram_bot_messages
			 WHERE chat_id = ? AND sent_at_unix >= ?
			 ORDER BY sent_at_unix DESC LIMIT 500`,
			chatID, cutoff,
		)
	} else {
		return nil
	}
	if err != nil {
		return nil
	}
	defer rows.Close()
	var ids []int64
	for rows.Next() {
		var mid int64
		if rows.Scan(&mid) == nil && mid > 0 {
			ids = append(ids, mid)
		}
	}
	return ids
}

// BorrarMensajesTelegramRecientes elimina los mensajes del bot en lotes de hasta 100 usando deleteMessages (con fallback por mensaje).
func BorrarMensajesTelegramRecientes(s config.Settings, client *http.Client, chatID int64, messageIDs []int64) int {
	if !s.TelegramConfigured() || client == nil || chatID == 0 || len(messageIDs) == 0 {
		return 0
	}
	deleted := 0
	for i := 0; i < len(messageIDs); i += 100 {
		end := i + 100
		if end > len(messageIDs) {
			end = len(messageIDs)
		}
		batch := messageIDs[i:end]
		payload, _ := json.Marshal(map[string]any{
			"chat_id":     chatID,
			"message_ids": batch,
		})
		resp, err := client.Post(s.TelegramAPIURL()+"/deleteMessages", "application/json", bytes.NewReader(payload))
		okBatch := false
		if err == nil {
			_, _ = io.Copy(io.Discard, resp.Body)
			_ = resp.Body.Close()
			if resp.StatusCode == 200 {
				okBatch = true
				deleted += len(batch)
			}
		}
		if !okBatch {
			for _, mid := range batch {
				p1, _ := json.Marshal(map[string]any{"chat_id": chatID, "message_id": mid})
				if r1, e1 := client.Post(s.TelegramAPIURL()+"/deleteMessage", "application/json", bytes.NewReader(p1)); e1 == nil {
					_, _ = io.Copy(io.Discard, r1.Body)
					_ = r1.Body.Close()
					if r1.StatusCode == 200 {
						deleted++
					}
				}
			}
		}
	}
	return deleted
}

// EnviarAvisoDespedidaTelegram envía un mensaje simple de confirmación usando HTTP directo (sin rastrear para borrado).
func EnviarAvisoDespedidaTelegram(s config.Settings, client *http.Client, chatID int64, text string) {
	if !s.TelegramConfigured() || client == nil || chatID == 0 {
		return
	}
	payload, _ := json.Marshal(map[string]any{
		"chat_id":    chatID,
		"text":       text,
		"parse_mode": "Markdown",
	})
	if resp, err := client.Post(s.TelegramAPIURL()+"/sendMessage", "application/json", bytes.NewReader(payload)); err == nil {
		_, _ = io.Copy(io.Discard, resp.Body)
		_ = resp.Body.Close()
	}
}

func deleteUserDomainTablesTx(tx *sql.Tx, userID string) error {
	// Orden respetando llaves foráneas (hijos antes que padres)
	tables := []string{
		"subscription_payments",
		"subscription_notifications",
		"subscriptions",
		"debt_payments",
		"debts",
		"card_installments",
		"credit_cards",
		"budgets",
		"savings_goals",
		"reminders",
		"deleted_transactions",
		"processed_media",
		"transactions",
		"pending_actions",
		"chat_history",
		"user_profile",
	}
	for _, tbl := range tables {
		if _, err := tx.Exec(fmt.Sprintf("DELETE FROM %s WHERE user_id = ?", tbl), userID); err != nil {
			return fmt.Errorf("error limpiando %s: %w", tbl, err)
		}
	}
	return nil
}

// ResetUserData elimina todos los datos financieros e historial de IA del usuario, conservando su cuenta y vinculación.
func ResetUserData(db *sql.DB, userID string) error {
	if userID == "" {
		return fmt.Errorf("Usuario inválido.")
	}
	tx, err := db.Begin()
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()

	if err := deleteUserDomainTablesTx(tx, userID); err != nil {
		return err
	}
	return tx.Commit()
}

// DeleteUserAccount elimina definitivamente todos los datos del usuario y su registro en `users`,
// devolviendo su telegram_chat_id (si estaba vinculado) y los message_id recientes del bot (< 48h) para limpiar el chat.
func DeleteUserAccount(db *sql.DB, userID string) (*int64, []int64, error) {
	if userID == "" {
		return nil, nil, fmt.Errorf("Usuario inválido.")
	}
	var tgChat sql.NullInt64
	if err := db.QueryRow("SELECT telegram_chat_id FROM users WHERE id = ?", userID).Scan(&tgChat); err != nil {
		if err == sql.ErrNoRows {
			return nil, nil, fmt.Errorf("%w: Cuenta no encontrada.", ErrNotFound)
		}
		return nil, nil, err
	}

	var chatIDPtr *int64
	var recentIDs []int64
	if tgChat.Valid && tgChat.Int64 != 0 {
		v := tgChat.Int64
		chatIDPtr = &v
		recentIDs = GetRecentTelegramBotMessages(db, userID, v)
	}

	tx, err := db.Begin()
	if err != nil {
		return nil, nil, err
	}
	defer func() { _ = tx.Rollback() }()

	if err := deleteUserDomainTablesTx(tx, userID); err != nil {
		return nil, nil, err
	}
	if _, err := tx.Exec("DELETE FROM telegram_bot_messages WHERE user_id = ?", userID); err != nil {
		return nil, nil, err
	}
	if chatIDPtr != nil {
		_, _ = tx.Exec("DELETE FROM telegram_bot_messages WHERE chat_id = ?", *chatIDPtr)
	}
	if _, err := tx.Exec("DELETE FROM telegram_link_tokens WHERE user_id = ?", userID); err != nil {
		return nil, nil, err
	}
	res, err := tx.Exec("DELETE FROM users WHERE id = ?", userID)
	if err != nil {
		return nil, nil, err
	}
	if n, _ := res.RowsAffected(); n == 0 {
		return nil, nil, fmt.Errorf("%w: Cuenta no encontrada.", ErrNotFound)
	}
	if err := tx.Commit(); err != nil {
		return nil, nil, err
	}
	return chatIDPtr, recentIDs, nil
}
