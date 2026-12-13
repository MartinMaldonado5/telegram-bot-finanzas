package services

import (
	"crypto/rand"
	"database/sql"
	"errors"
	"fmt"
	"math/big"
	"net/mail"
	"strings"
	"time"

	"finanzas-bot/internal/config"
)

var (
	ErrEmailTaken       = errors.New("email taken")
	ErrInvalidLogin     = errors.New("invalid credentials")
	ErrInvalidLinkCode  = errors.New("invalid link code")
	ErrAIQuotaExceeded  = errors.New("ai quota exceeded")
)

type UserRecord struct {
	ID             string `json:"id"`
	Email          string `json:"email"`
	DisplayName    string `json:"display_name"`
	TelegramChatID *int64 `json:"telegram_chat_id,omitempty"`
	AIUsageDate    string `json:"ai_usage_date"`
	AIUsageCount   int    `json:"ai_usage_count"`
	CreatedAt      string `json:"created_at"`
}

func scanUser(row interface{ Scan(...any) error }) (UserRecord, error) {
	var u UserRecord
	var tgID sql.NullInt64
	if err := row.Scan(&u.ID, &u.Email, &u.DisplayName, &tgID, &u.AIUsageDate, &u.AIUsageCount, &u.CreatedAt); err != nil {
		return UserRecord{}, err
	}
	if tgID.Valid {
		v := tgID.Int64
		u.TelegramChatID = &v
	}
	return u, nil
}

const userSelectCols = "id, email, display_name, telegram_chat_id, ai_usage_date, ai_usage_count, created_at"

func NormalizeEmail(raw string) (string, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" || len([]rune(trimmed)) > 160 {
		return "", fmt.Errorf("Ingresa un correo electrónico válido.")
	}
	addr, err := mail.ParseAddress(trimmed)
	if err != nil || addr.Address != trimmed || !strings.Contains(trimmed, ".") {
		return "", fmt.Errorf("El formato del correo electrónico no es válido.")
	}
	return strings.ToLower(trimmed), nil
}

func RegisterUser(db *sql.DB, displayName, rawEmail, password string) (UserRecord, error) {
	name := strings.TrimSpace(displayName)
	if len([]rune(name)) < 2 || len([]rune(name)) > 60 {
		return UserRecord{}, fmt.Errorf("Tu nombre debe tener entre 2 y 60 caracteres.")
	}
	email, err := NormalizeEmail(rawEmail)
	if err != nil {
		return UserRecord{}, err
	}
	if len([]rune(password)) < 8 || len([]rune(password)) > 128 {
		return UserRecord{}, fmt.Errorf("La contraseña debe tener al menos 8 caracteres.")
	}

	var existingID string
	if err := db.QueryRow("SELECT id FROM users WHERE LOWER(email) = LOWER(?)", email).Scan(&existingID); err == nil {
		return UserRecord{}, fmt.Errorf("%w: Ya existe una cuenta registrada con ese correo.", ErrEmailTaken)
	}

	hash, err := HashPassword(password)
	if err != nil {
		return UserRecord{}, err
	}
	uid := NewShortID(16)
	now := config.LimaNow().Format(time.RFC3339)
	today := config.LimaTodayStr()

	if _, err := db.Exec(
		`INSERT INTO users (id, email, display_name, password_hash, ai_usage_date, ai_usage_count, created_at, updated_at)
		 VALUES (?, ?, ?, ?, ?, 0, ?, ?)`,
		uid, email, name, hash, today, now, now,
	); err != nil {
		if strings.Contains(strings.ToLower(err.Error()), "unique") {
			return UserRecord{}, fmt.Errorf("%w: Ya existe una cuenta registrada con ese correo.", ErrEmailTaken)
		}
		return UserRecord{}, err
	}
	return GetUserByID(db, uid)
}

const dummyHash = "pbkdf2_sha256$00112233445566778899aabbccddeeff$0000000000000000000000000000000000000000000000000000000000000000"

func AuthenticateUser(db *sql.DB, rawEmail, password string) (UserRecord, error) {
	email := strings.ToLower(strings.TrimSpace(rawEmail))
	var id, hash string
	err := db.QueryRow("SELECT id, password_hash FROM users WHERE LOWER(email) = LOWER(?)", email).Scan(&id, &hash)
	if err != nil {
		_ = VerifyPassword(password, dummyHash)
		return UserRecord{}, ErrInvalidLogin
	}
	if !VerifyPassword(password, hash) {
		return UserRecord{}, ErrInvalidLogin
	}
	return GetUserByID(db, id)
}

func GetUserByID(db *sql.DB, userID string) (UserRecord, error) {
	u, err := scanUser(db.QueryRow("SELECT "+userSelectCols+" FROM users WHERE id = ?", userID))
	if errors.Is(err, sql.ErrNoRows) {
		return UserRecord{}, fmt.Errorf("%w: Usuario no encontrado.", ErrNotFound)
	}
	return u, err
}

func GetUserByTelegramChatID(db *sql.DB, chatID int64) (UserRecord, bool) {
	u, err := scanUser(db.QueryRow("SELECT "+userSelectCols+" FROM users WHERE telegram_chat_id = ?", chatID))
	if err != nil {
		return UserRecord{}, false
	}
	return u, true
}

const linkAlphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"

func randomLinkSuffix(length int) (string, error) {
	out := make([]byte, length)
	max := big.NewInt(int64(len(linkAlphabet)))
	for i := 0; i < length; i++ {
		n, err := rand.Int(rand.Reader, max)
		if err != nil {
			return "", err
		}
		out[i] = linkAlphabet[n.Int64()]
	}
	return string(out), nil
}

func CreateTelegramLinkCode(db *sql.DB, userID string) (code string, expiresAt string, err error) {
	suffix, err := randomLinkSuffix(6)
	if err != nil {
		return "", "", err
	}
	code = "MK-" + suffix
	now := config.LimaNow()
	exp := now.Add(10 * time.Minute)
	createdAt := now.Format(time.RFC3339)
	expiresAt = exp.Format(time.RFC3339)

	tx, err := db.Begin()
	if err != nil {
		return "", "", err
	}
	defer func() { _ = tx.Rollback() }()

	_, _ = tx.Exec("DELETE FROM telegram_link_tokens WHERE user_id = ? AND used_at IS NULL", userID)
	if _, err := tx.Exec(
		"INSERT INTO telegram_link_tokens (code, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
		code, userID, expiresAt, createdAt,
	); err != nil {
		return "", "", err
	}
	if err := tx.Commit(); err != nil {
		return "", "", err
	}
	return code, expiresAt, nil
}

func NormalizeLinkCode(raw string) string {
	c := strings.ToUpper(strings.TrimSpace(raw))
	c = strings.TrimPrefix(c, "/VINCULAR")
	c = strings.TrimSpace(c)
	if len(c) == 6 && !strings.HasPrefix(c, "MK-") {
		c = "MK-" + c
	}
	return c
}

func RedeemTelegramLinkCode(db *sql.DB, rawCode string, chatID int64) (UserRecord, error) {
	code := NormalizeLinkCode(rawCode)
	if len(code) < 5 {
		return UserRecord{}, fmt.Errorf("%w: Código inválido.", ErrInvalidLinkCode)
	}

	tx, err := db.Begin()
	if err != nil {
		return UserRecord{}, err
	}
	defer func() { _ = tx.Rollback() }()

	var userID, expStr string
	var usedAt sql.NullString
	err = tx.QueryRow(
		"SELECT user_id, expires_at, used_at FROM telegram_link_tokens WHERE UPPER(code) = UPPER(?)",
		code,
	).Scan(&userID, &expStr, &usedAt)
	if errors.Is(err, sql.ErrNoRows) {
		return UserRecord{}, fmt.Errorf("%w: El código no existe o no es válido.", ErrInvalidLinkCode)
	}
	if err != nil {
		return UserRecord{}, err
	}
	if usedAt.Valid && usedAt.String != "" {
		return UserRecord{}, fmt.Errorf("%w: Este código ya fue utilizado.", ErrInvalidLinkCode)
	}
	expTime, err := time.Parse(time.RFC3339, expStr)
	if err != nil || config.LimaNow().After(expTime) {
		return UserRecord{}, fmt.Errorf("%w: El código expiró. Genera uno nuevo en la web.", ErrInvalidLinkCode)
	}

	nowStr := config.LimaNow().Format(time.RFC3339)
	res, err := tx.Exec("UPDATE telegram_link_tokens SET used_at = ? WHERE code = ? AND used_at IS NULL", nowStr, code)
	if err != nil {
		return UserRecord{}, err
	}
	if n, _ := res.RowsAffected(); n != 1 {
		return UserRecord{}, fmt.Errorf("%w: Este código ya fue utilizado.", ErrInvalidLinkCode)
	}

	// Garantiza que ningún otro usuario mantenga el mismo chat_id
	if _, err := tx.Exec("UPDATE users SET telegram_chat_id = NULL, updated_at = ? WHERE telegram_chat_id = ? AND id != ?", nowStr, chatID, userID); err != nil {
		return UserRecord{}, err
	}
	if _, err := tx.Exec("UPDATE users SET telegram_chat_id = ?, updated_at = ? WHERE id = ?", chatID, nowStr, userID); err != nil {
		return UserRecord{}, err
	}
	if err := tx.Commit(); err != nil {
		return UserRecord{}, err
	}
	return GetUserByID(db, userID)
}

func UnlinkTelegramByUserID(db *sql.DB, userID string) error {
	nowStr := config.LimaNow().Format(time.RFC3339)
	_, err := db.Exec("UPDATE users SET telegram_chat_id = NULL, updated_at = ? WHERE id = ?", nowStr, userID)
	return err
}

func UnlinkTelegramByChatID(db *sql.DB, chatID int64) (string, bool) {
	var uid string
	if err := db.QueryRow("SELECT id FROM users WHERE telegram_chat_id = ?", chatID).Scan(&uid); err != nil {
		return "", false
	}
	nowStr := config.LimaNow().Format(time.RFC3339)
	if _, err := db.Exec("UPDATE users SET telegram_chat_id = NULL, updated_at = ? WHERE id = ?", nowStr, uid); err != nil {
		return "", false
	}
	return uid, true
}

func GetAIQuotaStatus(db *sql.DB, userID string, dailyLimit int) (used int, remaining int, err error) {
	u, err := GetUserByID(db, userID)
	if err != nil {
		return 0, 0, err
	}
	today := config.LimaTodayStr()
	used = 0
	if u.AIUsageDate == today {
		used = u.AIUsageCount
	}
	if dailyLimit <= 0 {
		return used, -1, nil
	}
	rem := dailyLimit - used
	if rem < 0 {
		rem = 0
	}
	return used, rem, nil
}

func ConsumeAIQuota(db *sql.DB, userID string, dailyLimit int) (used int, remaining int, ok bool, err error) {
	if dailyLimit <= 0 {
		return 0, -1, true, nil
	}
	today := config.LimaTodayStr()
	tx, err := db.Begin()
	if err != nil {
		return 0, 0, false, err
	}
	defer func() { _ = tx.Rollback() }()

	var curDate string
	var curCount int
	if err := tx.QueryRow("SELECT ai_usage_date, ai_usage_count FROM users WHERE id = ?", userID).Scan(&curDate, &curCount); err != nil {
		return 0, 0, false, err
	}
	if curDate != today {
		curCount = 0
	}
	if curCount >= dailyLimit {
		return curCount, 0, false, nil
	}
	newCount := curCount + 1
	if _, err := tx.Exec(
		"UPDATE users SET ai_usage_date = ?, ai_usage_count = ? WHERE id = ?",
		today, newCount, userID,
	); err != nil {
		return 0, 0, false, err
	}
	if err := tx.Commit(); err != nil {
		return 0, 0, false, err
	}
	return newCount, dailyLimit - newCount, true, nil
}
