package main

import (
	"fmt"
	"log"
	"os"
	"path/filepath"
	"strings"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/db"
)

func main() {
	if len(os.Args) < 2 || strings.TrimSpace(os.Args[1]) == "" {
		log.Fatalf("Uso: finanzas-backup <ruta-destino.db>")
	}
	dst, err := filepath.Abs(strings.TrimSpace(os.Args[1]))
	if err != nil {
		log.Fatalf("Ruta inválida: %v", err)
	}
	if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
		log.Fatalf("No se pudo crear el directorio destino: %v", err)
	}
	if _, err := os.Stat(dst); err == nil {
		_ = os.Remove(dst)
	}

	settings := config.Load()
	database, err := db.Open(settings.DBPath)
	if err != nil {
		log.Fatalf("Error abriendo SQLite origen: %v", err)
	}
	defer database.Close()

	escaped := strings.ReplaceAll(dst, "'", "''")
	if _, err := database.Exec(fmt.Sprintf("VACUUM INTO '%s'", escaped)); err != nil {
		log.Fatalf("Error ejecutando VACUUM INTO: %v", err)
	}
	fmt.Printf("Backup consistente creado en: %s\n", dst)
}
