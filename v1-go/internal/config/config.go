package config

import (
	"bufio"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

var TzLima = time.FixedZone("America/Lima", -5*3600)

func LimaNow() time.Time {
	return time.Now().In(TzLima)
}

func LimaTodayStr() string {
	return LimaNow().Format("2006-01-02")
}

func loadEnvFile(path string) {
	f, err := os.Open(path)
	if err != nil {
		return
	}
	defer f.Close()
	scanner := bufio.NewScanner(f)
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if line == "" || strings.HasPrefix(line, "#") || !strings.Contains(line, "=") {
			continue
		}
		parts := strings.SplitN(line, "=", 2)
		key := strings.TrimSpace(parts[0])
		val := strings.Trim(strings.TrimSpace(parts[1]), "'\"")
		if key != "" && os.Getenv(key) == "" {
			_ = os.Setenv(key, val)
		}
	}
}

func envStr(key, def string) string {
	val := strings.TrimSpace(strings.Trim(os.Getenv(key), "'\" "))
	if val == "" {
		return def
	}
	return val
}

type Settings struct {
	TelegramBotToken        string
	OpenAIAPIKey            string
	OpenAIModel             string
	OpenAIVisionModel       string
	OpenAITranscribeModel   string
	OpenAIBaseURL           string
	TelegramAPIBase         string
	TelegramAllowedChatID   *int64
	UserDisplayName         string
	WebAuthUsername         string
	WebAuthPasswordHash     string
	WebAuthSecret           string
	DBPath                  string
	TemplatesDir            string
	StaticDir               string
	Host                    string
	Port                    string
	AIDailyLimitPerUser     int
	WebAppURL               string
}

func Load() Settings {
	cwd, _ := os.Getwd()
	loadEnvFile(filepath.Join(cwd, ".env"))
	loadEnvFile(filepath.Join(filepath.Dir(cwd), ".env"))

	var allowedChat *int64
	if raw := strings.TrimSpace(os.Getenv("TELEGRAM_ALLOWED_CHAT_ID")); raw != "" {
		if id, err := strconv.ParseInt(raw, 10, 64); err == nil {
			allowedChat = &id
		}
	}

	dbPath := strings.TrimSpace(os.Getenv("FINANZAS_DB_PATH"))
	if dbPath == "" {
		dbPath = filepath.Join(cwd, "data", "finanzas.db")
	}

	aiLimit := 25
	if rawLim := strings.TrimSpace(os.Getenv("AI_DAILY_LIMIT_PER_USER")); rawLim != "" {
		if parsed, err := strconv.Atoi(rawLim); err == nil && parsed >= 0 {
			aiLimit = parsed
		}
	}

	return Settings{
		TelegramBotToken:      envStr("TELEGRAM_BOT_TOKEN", ""),
		OpenAIAPIKey:          envStr("OPENAI_API_KEY", ""),
		OpenAIModel:           envStr("OPENAI_MODEL", "gpt-4o-mini"),
		OpenAIVisionModel:     envStr("OPENAI_VISION_MODEL", "gpt-6-luna"),
		OpenAITranscribeModel: envStr("OPENAI_TRANSCRIBE_MODEL", "whisper-1"),
		OpenAIBaseURL:         envStr("OPENAI_BASE_URL", "https://api.openai.com/v1"),
		TelegramAPIBase:       envStr("TELEGRAM_API_BASE", "https://api.telegram.org"),
		TelegramAllowedChatID: allowedChat,
		UserDisplayName:       envStr("USER_DISPLAY_NAME", "Usuario"),
		WebAuthUsername:       envStr("WEB_AUTH_USERNAME", ""),
		WebAuthPasswordHash:   envStr("WEB_AUTH_PASSWORD_HASH", ""),
		WebAuthSecret:         envStr("WEB_AUTH_SECRET", ""),
		DBPath:                dbPath,
		TemplatesDir:          envStr("TEMPLATES_DIR", filepath.Join(cwd, "templates")),
		StaticDir:             envStr("STATIC_DIR", filepath.Join(cwd, "static")),
		Host:                  envStr("HOST", "0.0.0.0"),
		Port:                  envStr("PORT", "8001"),
		AIDailyLimitPerUser:   aiLimit,
		WebAppURL:             strings.TrimRight(envStr("WEB_APP_URL", "https://botfinanzaslima.tech"), "/"),
	}
}

func (s Settings) TelegramConfigured() bool {
	return s.TelegramBotToken != "" && !strings.HasPrefix(s.TelegramBotToken, "PEGA_AQUI")
}

func (s Settings) TelegramAPIURL() string {
	return strings.TrimRight(s.TelegramAPIBase, "/") + "/bot" + s.TelegramBotToken
}

func (s Settings) TelegramFileURL() string {
	return strings.TrimRight(s.TelegramAPIBase, "/") + "/file/bot" + s.TelegramBotToken
}
