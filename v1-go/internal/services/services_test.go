package services_test

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"path/filepath"
	"strings"
	"testing"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/db"
	"finanzas-bot/internal/models"
	"finanzas-bot/internal/services"
	"golang.org/x/crypto/pbkdf2"
)

func newTempDB(t *testing.T) string {
	t.Helper()
	return filepath.Join(t.TempDir(), "test.db")
}

func TestNormalizarCategoria(t *testing.T) {
	if got := services.NormalizarCategoria("supermercado", "egreso"); got != "Comida" {
		t.Fatalf("esperaba Comida, obtuvo %q", got)
	}
	if got := services.NormalizarCategoria("uber", "egreso"); got != "Transporte" {
		t.Fatalf("esperaba Transporte, obtuvo %q", got)
	}
	if got := services.NormalizarCategoria("desconocida", "egreso"); got != "Otros" {
		t.Fatalf("esperaba Otros, obtuvo %q", got)
	}
}

func TestLedgerInsertDeleteRestoreAndSummary(t *testing.T) {
	database, err := db.Init(newTempDB(t))
	if err != nil {
		t.Fatalf("db.Init: %v", err)
	}
	defer database.Close()

	tx1, err := services.InsertarTransaccion(database, 1200.50, "ingreso", "sueldo", "Pago mensual", "2026-04-01", "PEN", nil, nil)
	if err != nil {
		t.Fatalf("insert ingreso: %v", err)
	}
	tx2, err := services.InsertarTransaccion(database, 45.25, "egreso", "almuerzo", "Menu", "2026-04-02", "PEN", nil, nil)
	if err != nil {
		t.Fatalf("insert egreso: %v", err)
	}

	res, err := services.ObtenerResumenGeneral(database)
	if err != nil {
		t.Fatalf("resumen: %v", err)
	}
	if res["total_ingresos"].(float64) != 1200.50 || res["total_egresos"].(float64) != 45.25 {
		t.Fatalf("totales inesperados: %+v", res)
	}

	if status, _, err := services.ArchivarTransaccion(database, tx2.ID); err != nil || status != "archived" {
		t.Fatalf("archivar: status=%q err=%v", status, err)
	}
	resAfterDel, _ := services.ObtenerResumenGeneral(database)
	if resAfterDel["total_egresos"].(float64) != 0 {
		t.Fatalf("esperaba egresos=0 tras mover a papelera, obtuvo %v", resAfterDel["total_egresos"])
	}

	if _, err := services.RestaurarTransaccion(database, tx2.ID); err != nil {
		t.Fatalf("restaurar: %v", err)
	}
	resAfterRestore, _ := services.ObtenerResumenGeneral(database)
	if resAfterRestore["total_egresos"].(float64) != 45.25 || tx1.ID == "" {
		t.Fatalf("esperaba egresos=45.25 tras restaurar, obtuvo %v", resAfterRestore["total_egresos"])
	}
}

func TestCSVSanitizationAndXLSXExport(t *testing.T) {
	txs := []models.TransactionResponse{
		{
			ID:            "tx1",
			Monto:         99.5,
			Tipo:          "egreso",
			Categoria:     "Comida",
			Descripcion:   "=CMD|'/C calc'!A0",
			Fecha:         "2026-04-03",
			FechaRegistro: "2026-04-03T12:00:00-05:00",
			Moneda:        "PEN",
		},
	}

	csvBytes := services.GenerarCSVTransacciones(txs)
	if !bytes.HasPrefix(csvBytes, []byte{0xEF, 0xBB, 0xBF}) {
		t.Fatalf("CSV sin UTF-8 BOM")
	}
	if !strings.Contains(string(csvBytes), "'=CMD|") {
		t.Fatalf("CSV no neutralizó fórmula peligrosa: %s", string(csvBytes))
	}

	xlsxBytes, err := services.GenerarXLSXTransacciones(txs)
	if err != nil || len(xlsxBytes) < 100 || !bytes.HasPrefix(xlsxBytes, []byte("PK")) {
		t.Fatalf("XLSX inválido: len=%d err=%v", len(xlsxBytes), err)
	}
}

func TestAuthPBKDF2SessionAndRateLimiter(t *testing.T) {
	salt := "testsalt123"
	dk := pbkdf2.Key([]byte("MiClaveSegura#2026"), []byte(salt), 200000, 32, sha256.New)
	stored := "pbkdf2_sha256$" + salt + "$" + hex.EncodeToString(dk)

	if !services.VerifyPassword("MiClaveSegura#2026", stored) {
		t.Fatalf("VerifyPassword falló con clave válida")
	}
	if services.VerifyPassword("Incorrecta", stored) {
		t.Fatalf("VerifyPassword aceptó clave inválida")
	}

	s := config.Settings{
		WebAuthUsername:     "martin",
		WebAuthPasswordHash: stored,
		WebAuthSecret:       "super-secret-signing-key",
	}
	tok := services.CreateSessionToken(s, "martin", 3600)
	if user, ok := services.VerifySessionToken(s, tok); !ok || user != "martin" {
		t.Fatalf("VerifySessionToken falló: ok=%v user=%q", ok, user)
	}
	if _, ok := services.VerifySessionToken(s, tok+"x"); ok {
		t.Fatalf("VerifySessionToken aceptó firma adulterada")
	}

	lim := services.NewLoginRateLimiter()
	keys := []string{"ip:127.0.0.1"}
	for i := 0; i < 5; i++ {
		lim.RecordFailure(keys)
	}
	if retry := lim.IsBlocked(keys); retry <= 0 {
		t.Fatalf("rate limiter debería bloquear tras 5 fallos, retry=%d", retry)
	}
	lim.Reset(keys)
	if retry := lim.IsBlocked(keys); retry != 0 {
		t.Fatalf("rate limiter siguió bloqueado tras Reset")
	}
}

func TestSubscriptionsRecurrenceAndIdempotentPayment(t *testing.T) {
	database, err := db.Init(newTempDB(t))
	if err != nil {
		t.Fatalf("db.Init: %v", err)
	}
	defer database.Close()

	remDays := 3
	sub, err := services.CrearSuscripcion(database, models.SuscripcionInput{
		ServiceName:        "Netflix",
		PlanName:           "Estándar",
		Amount:             44.90,
		Currency:           "PEN",
		BillingInterval:    1,
		BillingUnit:        "month",
		StartDate:          "2026-01-31",
		NextDue:            "2026-01-31",
		Category:           "Entretenimiento",
		ReminderDaysBefore: &remDays,
	})
	if err != nil {
		t.Fatalf("CrearSuscripcion: %v", err)
	}

	cycle := "2026-01-31"
	client := &http.Client{}
	cache := services.NewCurrencyCache()

	res1, err := services.MarcarSuscripcionPagada(database, client, cache, sub["id"].(string), nil, nil, &cycle, &cycle, "")
	if err != nil {
		t.Fatalf("primer pago falló: %v", err)
	}
	if res1["status"] != "paid" {
		t.Fatalf("esperaba status=paid, obtuvo %v", res1["status"])
	}
	updated := res1["subscription"].(map[string]any)
	if updated["next_due"] != "2026-02-28" {
		t.Fatalf("anclaje fin de mes incorrecto: %v", updated["next_due"])
	}

	// Segundo intento sobre el mismo ciclo debe ser idempotente (already_paid)
	res2, err := services.MarcarSuscripcionPagada(database, client, cache, sub["id"].(string), nil, nil, &cycle, &cycle, "")
	if err != nil {
		t.Fatalf("segundo pago falló: %v", err)
	}
	if res2["status"] != "already_paid" {
		t.Fatalf("esperaba status=already_paid, obtuvo %v", res2["status"])
	}

	txs, _ := services.ListarTransaccionesDB(database, 50)
	if len(txs) != 1 {
		t.Fatalf("esperaba exactamente 1 transacción generada, obtuvo %d", len(txs))
	}
}
