package main

import (
	"context"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"finanzas-bot/internal/bot"
	"finanzas-bot/internal/config"
	"finanzas-bot/internal/db"
	"finanzas-bot/internal/handlers"
	"finanzas-bot/internal/services"
)

func main() {
	settings := config.Load()
	database, err := db.Init(settings.DBPath)
	if err != nil {
		log.Fatalf("Error inicializando SQLite: %v", err)
	}
	defer database.Close()
	log.Printf("Base de datos SQLite inicializada en: %s", settings.DBPath)

	httpClient := &http.Client{Timeout: 60 * time.Second}
	wsManager := services.NewWsManager()
	currencyCache := services.NewCurrencyCache()
	loginLimiter := services.NewLoginRateLimiter()

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	go bot.RunTelegramPolling(ctx, settings, database, httpClient, currencyCache, wsManager)
	go services.RunReminderScheduler(ctx, settings, database, httpClient, func(chatID int64, text string, markup any) bool {
		return bot.EnviarMensajeTelegram(settings, httpClient, chatID, text, markup)
	})

	srv := &handlers.Server{
		Settings:      settings,
		DB:            database,
		HTTPClient:    httpClient,
		WsManager:     wsManager,
		CurrencyCache: currencyCache,
		LoginLimiter:  loginLimiter,
	}

	httpServer := &http.Server{
		Addr:    settings.Host + ":" + settings.Port,
		Handler: srv.Routes(),
	}

	go func() {
		log.Printf("Servidor Go escuchando en http://%s", httpServer.Addr)
		if err := httpServer.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("Error servidor HTTP: %v", err)
		}
	}()

	<-ctx.Done()
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	_ = httpServer.Shutdown(shutdownCtx)
}
