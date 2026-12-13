package services

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"database/sql"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"strings"
	"sync"
	"time"

	"finanzas-bot/internal/config"
	"golang.org/x/crypto/pbkdf2"
)

const (
	SessionCookieName = "finanzas_session"
	pbkdf2Iterations  = 200000
	loginMaxAttempts  = 5
	loginWindow       = 60 * time.Second
)

type LoginRateLimiter struct {
	mu       sync.Mutex
	failures map[string][]time.Time
}

func NewLoginRateLimiter() *LoginRateLimiter {
	return &LoginRateLimiter{failures: make(map[string][]time.Time)}
}

func (l *LoginRateLimiter) IsBlocked(keys []string) int {
	l.mu.Lock()
	defer l.mu.Unlock()
	now := time.Now()
	cutoff := now.Add(-loginWindow)
	retryAfter := 0
	for _, key := range keys {
		bucket := l.failures[key]
		idx := 0
		for idx < len(bucket) && !bucket[idx].After(cutoff) {
			idx++
		}
		bucket = bucket[idx:]
		if len(bucket) == 0 {
			delete(l.failures, key)
			continue
		}
		l.failures[key] = bucket
		if len(bucket) >= loginMaxAttempts {
			rem := int(loginWindow.Seconds()-now.Sub(bucket[0]).Seconds()) + 1
			if rem < 1 {
				rem = 1
			}
			if rem > retryAfter {
				retryAfter = rem
			}
		}
	}
	return retryAfter
}

func (l *LoginRateLimiter) RecordFailure(keys []string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	now := time.Now()
	cutoff := now.Add(-loginWindow)
	for _, key := range keys {
		bucket := l.failures[key]
		idx := 0
		for idx < len(bucket) && !bucket[idx].After(cutoff) {
			idx++
		}
		bucket = append(bucket[idx:], now)
		l.failures[key] = bucket
	}
}

func (l *LoginRateLimiter) Reset(keys []string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	for _, key := range keys {
		delete(l.failures, key)
	}
}

func ConstantTimeEq(a, b string) bool {
	return subtle.ConstantTimeCompare([]byte(a), []byte(b)) == 1
}

func HashPassword(password string) (string, error) {
	saltBytes := make([]byte, 16)
	if _, err := rand.Read(saltBytes); err != nil {
		return "", err
	}
	salt := hex.EncodeToString(saltBytes)
	dk := pbkdf2.Key([]byte(password), []byte(salt), pbkdf2Iterations, 32, sha256.New)
	return "pbkdf2_sha256$" + salt + "$" + hex.EncodeToString(dk), nil
}

func VerifyPassword(password, storedHash string) bool {
	parts := strings.SplitN(storedHash, "$", 3)
	if len(parts) != 3 || parts[0] != "pbkdf2_sha256" {
		return false
	}
	dk := pbkdf2.Key([]byte(password), []byte(parts[1]), pbkdf2Iterations, 32, sha256.New)
	return ConstantTimeEq(hex.EncodeToString(dk), parts[2])
}

func signingKey(s config.Settings) []byte {
	raw := strings.TrimSpace(s.WebAuthSecret)
	if raw == "" {
		raw = s.TelegramBotToken + "|" + s.DBPath + "|finanzas-multiusuario"
	}
	sum := sha256.Sum256([]byte(raw))
	return sum[:]
}

type SessionClaims struct {
	UserID string `json:"uid"`
	Email  string `json:"email"`
	Exp    int64  `json:"exp"`
}

func CreateSessionToken(s config.Settings, userID, email string, ttlSeconds int64) string {
	b, _ := json.Marshal(SessionClaims{
		UserID: userID,
		Email:  email,
		Exp:    time.Now().Unix() + ttlSeconds,
	})
	payloadB64 := base64.URLEncoding.EncodeToString(b)
	mac := hmac.New(sha256.New, signingKey(s))
	_, _ = mac.Write([]byte(payloadB64))
	sig := hex.EncodeToString(mac.Sum(nil))
	return payloadB64 + "." + sig
}

func VerifySessionToken(s config.Settings, token string) (SessionClaims, bool) {
	idx := strings.LastIndex(token, ".")
	if idx <= 0 {
		return SessionClaims{}, false
	}
	payloadB64 := token[:idx]
	sigHex := token[idx+1:]
	sigBytes, err := hex.DecodeString(sigHex)
	if err != nil {
		return SessionClaims{}, false
	}
	mac := hmac.New(sha256.New, signingKey(s))
	_, _ = mac.Write([]byte(payloadB64))
	expected := mac.Sum(nil)
	if !hmac.Equal(sigBytes, expected) {
		return SessionClaims{}, false
	}
	decoded, err := base64.URLEncoding.DecodeString(payloadB64)
	if err != nil {
		decoded, err = base64.RawURLEncoding.DecodeString(strings.TrimRight(payloadB64, "="))
		if err != nil {
			return SessionClaims{}, false
		}
	}
	var claims SessionClaims
	if err := json.Unmarshal(decoded, &claims); err != nil {
		return SessionClaims{}, false
	}
	if claims.Exp < time.Now().Unix() || strings.TrimSpace(claims.UserID) == "" {
		return SessionClaims{}, false
	}
	return claims, true
}

func CheckUserAuth(s config.Settings, db *sql.DB, r *http.Request) (UserRecord, bool) {
	c, err := r.Cookie(SessionCookieName)
	if err != nil {
		return UserRecord{}, false
	}
	claims, ok := VerifySessionToken(s, c.Value)
	if !ok {
		return UserRecord{}, false
	}
	u, err := GetUserByID(db, claims.UserID)
	if err != nil {
		return UserRecord{}, false
	}
	return u, true
}
