package bot_test

import (
	"path/filepath"
	"strings"
	"testing"

	"finanzas-bot/internal/bot"
	"finanzas-bot/internal/db"
	"finanzas-bot/internal/services"
)

func TestSplitTelegramMessage(t *testing.T) {
	lines := make([]string, 0, 120)
	for i := 0; i < 120; i++ {
		lines = append(lines, "Movimiento de ejemplo con texto descriptivo número línea")
	}
	text := strings.Join(lines, "\n")
	chunks := bot.SplitTelegramMessage(text, 400)
	if len(chunks) < 2 {
		t.Fatalf("esperaba múltiples fragmentos, obtuvo %d", len(chunks))
	}
	for i, c := range chunks {
		if len([]rune(c)) > 400 {
			t.Fatalf("fragmento %d excede 400 runas: %d", i, len([]rune(c)))
		}
	}
}

func TestCrearBorradorTransaccionIdempotentePorUsuario(t *testing.T) {
	database, err := db.Init(filepath.Join(t.TempDir(), "bot.db"))
	if err != nil {
		t.Fatalf("db.Init: %v", err)
	}
	defer database.Close()

	u, err := services.RegisterUser(database, "Lucía", "lucia@example.com", "ClaveSegura#2026")
	if err != nil {
		t.Fatalf("RegisterUser: %v", err)
	}

	key := bot.TransactionActionKey("egreso", 25.50, "Comida", "Almuerzo", "2026-04-05")
	d1, err := bot.CrearBorradorTransaccion(database, u.ID, 12345, 25.50, "egreso", "Comida", "Almuerzo", "2026-04-05", "PEN", nil, "", "", "msg-99", key)
	if err != nil {
		t.Fatalf("primer borrador: %v", err)
	}
	if exists, _ := d1["already_exists"].(bool); exists {
		t.Fatalf("primer borrador no debería marcar already_exists")
	}

	d2, err := bot.CrearBorradorTransaccion(database, u.ID, 12345, 25.50, "egreso", "Comida", "Almuerzo", "2026-04-05", "PEN", nil, "", "", "msg-99", key)
	if err != nil {
		t.Fatalf("segundo borrador: %v", err)
	}
	if exists, _ := d2["already_exists"].(bool); !exists {
		t.Fatalf("segundo borrador con mismo source_message_id+action_key debía devolver already_exists=true")
	}
}
