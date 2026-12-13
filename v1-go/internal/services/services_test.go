package services_test

import (
	"bytes"
	"errors"
	"net/http"
	"path/filepath"
	"strings"
	"testing"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/db"
	"finanzas-bot/internal/models"
	"finanzas-bot/internal/services"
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

func TestLedgerMultiUserIsolationDeleteRestore(t *testing.T) {
	database, err := db.Init(newTempDB(t))
	if err != nil {
		t.Fatalf("db.Init: %v", err)
	}
	defer database.Close()

	uA, err := services.RegisterUser(database, "Ana", "ana@example.com", "ClaveSegura#123")
	if err != nil {
		t.Fatalf("RegisterUser A: %v", err)
	}
	uB, err := services.RegisterUser(database, "Beto", "beto@example.com", "ClaveSegura#456")
	if err != nil {
		t.Fatalf("RegisterUser B: %v", err)
	}

	txA1, err := services.InsertarTransaccion(database, uA.ID, 1200.50, "ingreso", "sueldo", "Pago A", "2026-04-01", "PEN", nil, nil)
	if err != nil {
		t.Fatalf("insert A1: %v", err)
	}
	txA2, err := services.InsertarTransaccion(database, uA.ID, 45.25, "egreso", "almuerzo", "Menu A", "2026-04-02", "PEN", nil, nil)
	if err != nil {
		t.Fatalf("insert A2: %v", err)
	}
	_, err = services.InsertarTransaccion(database, uB.ID, 999.00, "egreso", "hogar", "Alquiler B", "2026-04-02", "PEN", nil, nil)
	if err != nil {
		t.Fatalf("insert B: %v", err)
	}

	resA, _ := services.ObtenerResumenGeneral(database, uA.ID)
	resB, _ := services.ObtenerResumenGeneral(database, uB.ID)
	if resA["total_ingresos"].(float64) != 1200.50 || resA["total_egresos"].(float64) != 45.25 {
		t.Fatalf("resumen A contaminado: %+v", resA)
	}
	if resB["total_ingresos"].(float64) != 0 || resB["total_egresos"].(float64) != 999.00 {
		t.Fatalf("resumen B contaminado: %+v", resB)
	}

	// Usuario B no puede archivar movimiento de Usuario A
	if _, _, err := services.ArchivarTransaccion(database, uB.ID, txA2.ID); !errors.Is(err, services.ErrNotFound) {
		t.Fatalf("esperaba ErrNotFound al cruzar usuario, obtuvo %v", err)
	}

	if status, _, err := services.ArchivarTransaccion(database, uA.ID, txA2.ID); err != nil || status != "archived" {
		t.Fatalf("archivar A2: status=%q err=%v", status, err)
	}
	resAfterDel, _ := services.ObtenerResumenGeneral(database, uA.ID)
	if resAfterDel["total_egresos"].(float64) != 0 {
		t.Fatalf("esperaba egresos=0 tras mover a papelera")
	}

	if _, err := services.RestaurarTransaccion(database, uA.ID, txA2.ID); err != nil {
		t.Fatalf("restaurar A2: %v", err)
	}
	resAfterRestore, _ := services.ObtenerResumenGeneral(database, uA.ID)
	if resAfterRestore["total_egresos"].(float64) != 45.25 || txA1.ID == "" {
		t.Fatalf("esperaba egresos=45.25 tras restaurar, obtuvo %v", resAfterRestore["total_egresos"])
	}
}

func TestCSVSanitizationAndXLSXExport(t *testing.T) {
	txs := []models.TransactionResponse{
		{
			ID: "tx1", Monto: 99.5, Tipo: "egreso", Categoria: "Comida",
			Descripcion: "=CMD|'/C calc'!A0", Fecha: "2026-04-03",
			FechaRegistro: "2026-04-03T12:00:00-05:00", Moneda: "PEN",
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

func TestUserAuthQuotaAndTelegramLinking(t *testing.T) {
	database, err := db.Init(newTempDB(t))
	if err != nil {
		t.Fatalf("db.Init: %v", err)
	}
	defer database.Close()

	u, err := services.RegisterUser(database, "Martin", "Martin@Example.com", "ClaveSegura#2026")
	if err != nil {
		t.Fatalf("RegisterUser: %v", err)
	}
	if u.Email != "martin@example.com" {
		t.Fatalf("email no normalizado: %q", u.Email)
	}

	// Correo duplicado (case-insensitive) debe rechazarse
	if _, err := services.RegisterUser(database, "Otro", "MARTIN@example.com", "OtraClave123"); !errors.Is(err, services.ErrEmailTaken) {
		t.Fatalf("esperaba ErrEmailTaken, obtuvo %v", err)
	}

	// Login válido / inválido
	if _, err := services.AuthenticateUser(database, "martin@example.com", "ClaveSegura#2026"); err != nil {
		t.Fatalf("AuthenticateUser falló: %v", err)
	}
	if _, err := services.AuthenticateUser(database, "martin@example.com", "Incorrecta"); !errors.Is(err, services.ErrInvalidLogin) {
		t.Fatalf("esperaba ErrInvalidLogin, obtuvo %v", err)
	}

	// Token firmado por user_id
	s := config.Settings{WebAuthSecret: "secret-key"}
	tok := services.CreateSessionToken(s, u.ID, u.Email, 3600)
	if claims, ok := services.VerifySessionToken(s, tok); !ok || claims.UserID != u.ID {
		t.Fatalf("VerifySessionToken falló: ok=%v claims=%+v", ok, claims)
	}
	if _, ok := services.VerifySessionToken(s, tok+"x"); ok {
		t.Fatalf("VerifySessionToken aceptó firma adulterada")
	}

	// Vinculación /vincular CODIGO de un solo uso
	code, _, err := services.CreateTelegramLinkCode(database, u.ID)
	if err != nil {
		t.Fatalf("CreateTelegramLinkCode: %v", err)
	}
	linkedUser, err := services.RedeemTelegramLinkCode(database, "/vincular "+strings.ToLower(code), 777888999)
	if err != nil || linkedUser.TelegramChatID == nil || *linkedUser.TelegramChatID != 777888999 {
		t.Fatalf("RedeemTelegramLinkCode falló: err=%v user=%+v", err, linkedUser)
	}
	if _, err := services.RedeemTelegramLinkCode(database, code, 777888999); !errors.Is(err, services.ErrInvalidLinkCode) {
		t.Fatalf("código reutilizado debió fallar con ErrInvalidLinkCode, obtuvo %v", err)
	}

	// Cuota diaria de IA (ej. límite 2)
	if _, rem, ok, _ := services.ConsumeAIQuota(database, u.ID, 2); !ok || rem != 1 {
		t.Fatalf("consumo 1 inesperado: ok=%v rem=%d", ok, rem)
	}
	if _, rem, ok, _ := services.ConsumeAIQuota(database, u.ID, 2); !ok || rem != 0 {
		t.Fatalf("consumo 2 inesperado: ok=%v rem=%d", ok, rem)
	}
	if _, _, ok, _ := services.ConsumeAIQuota(database, u.ID, 2); ok {
		t.Fatalf("consumo 3 debía bloquearse al superar el límite diario")
	}
}

func TestSubscriptionsRecurrenceAndIdempotentPayment(t *testing.T) {
	database, err := db.Init(newTempDB(t))
	if err != nil {
		t.Fatalf("db.Init: %v", err)
	}
	defer database.Close()

	u, err := services.RegisterUser(database, "Carla", "carla@example.com", "ClaveSegura#2026")
	if err != nil {
		t.Fatalf("RegisterUser: %v", err)
	}

	remDays := 3
	sub, err := services.CrearSuscripcion(database, u.ID, models.SuscripcionInput{
		ServiceName: "Netflix", PlanName: "Estándar", Amount: 44.90, Currency: "PEN",
		BillingInterval: 1, BillingUnit: "month", StartDate: "2026-01-31", NextDue: "2026-01-31",
		Category: "Entretenimiento", ReminderDaysBefore: &remDays,
	})
	if err != nil {
		t.Fatalf("CrearSuscripcion: %v", err)
	}

	cycle := "2026-01-31"
	client := &http.Client{}
	cache := services.NewCurrencyCache()

	res1, err := services.MarcarSuscripcionPagada(database, client, cache, u.ID, sub["id"].(string), nil, nil, &cycle, &cycle, "")
	if err != nil || res1["status"] != "paid" {
		t.Fatalf("primer pago falló: err=%v status=%v", err, res1["status"])
	}
	updated := res1["subscription"].(map[string]any)
	if updated["next_due"] != "2026-02-28" {
		t.Fatalf("anclaje fin de mes incorrecto: %v", updated["next_due"])
	}

	res2, err := services.MarcarSuscripcionPagada(database, client, cache, u.ID, sub["id"].(string), nil, nil, &cycle, &cycle, "")
	if err != nil || res2["status"] != "already_paid" {
		t.Fatalf("esperaba already_paid, obtuvo err=%v status=%v", err, res2["status"])
	}

	txs, _ := services.ListarTransaccionesDB(database, u.ID, 50)
	if len(txs) != 1 {
		t.Fatalf("esperaba 1 transacción generada, obtuvo %d", len(txs))
	}
}
