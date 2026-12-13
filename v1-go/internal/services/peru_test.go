package services_test

import (
	"net/http"
	"strings"
	"testing"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/db"
	"finanzas-bot/internal/models"
	"finanzas-bot/internal/services"
)

func TestPeruNormalizersAndInsights(t *testing.T) {
	if got := services.NormalizarMedioPago("yapeé ayer"); got != "Yape" {
		t.Fatalf("esperaba Yape, obtuvo %q", got)
	}
	if got := services.NormalizarMedioPago("plineo interbank"); got != "Plin" {
		t.Fatalf("esperaba Plin, obtuvo %q", got)
	}
	if got := services.NormalizarMedioPago("tarjeta cmr"); got != "Crédito" {
		t.Fatalf("esperaba Crédito, obtuvo %q", got)
	}
	if got := services.NormalizarCategoria("bodega", "egreso"); got != "Mercado" {
		t.Fatalf("esperaba Mercado, obtuvo %q", got)
	}
	if got := services.NormalizarCategoria("sedapal", "egreso"); got != "Servicios" {
		t.Fatalf("esperaba Servicios, obtuvo %q", got)
	}
	if got := services.NormalizarCategoria("pichanga", "egreso"); got != "Salidas" {
		t.Fatalf("esperaba Salidas, obtuvo %q", got)
	}

	database, err := db.Init(newTempDB(t))
	if err != nil {
		t.Fatalf("db.Init: %v", err)
	}
	defer database.Close()

	u, err := services.RegisterUser(database, "Mateo", "mateo@peru.pe", "ClaveSegura#2026")
	if err != nil {
		t.Fatalf("RegisterUser: %v", err)
	}
	hoy := config.LimaTodayStr()
	_, _ = services.InsertarTransaccion(database, u.ID, 3000, "ingreso", "Sueldo", "Quincena", hoy, "PEN", nil, nil, "Transferencia")
	_, _ = services.InsertarTransaccion(database, u.ID, 12, "egreso", "Comida", "Menú", hoy, "PEN", nil, nil, "Yape")
	_, _ = services.InsertarTransaccion(database, u.ID, 5, "egreso", "Transporte", "Metropolitano", hoy, "PEN", nil, nil, "Efectivo")
	_, _ = services.InsertarTransaccion(database, u.ID, 15, "egreso", "Mercado", "Tambo", hoy, "PEN", nil, nil, "Plin")
	_, _ = services.InsertarTransaccion(database, u.ID, 200, "egreso", "Ahorro", "Junta", hoy, "PEN", nil, nil, "Yape")

	ins, err := services.ObtenerInsightsPeru(database, u.ID, "this_month")
	if err != nil {
		t.Fatalf("ObtenerInsightsPeru: %v", err)
	}
	gh := ins["gasto_hormiga"].(map[string]any)
	if gh["count"].(int) != 3 || gh["total"].(float64) != 32.0 {
		t.Fatalf("radar hormiga inesperado: %+v", gh)
	}
	if gh["digital_count"].(int) != 2 || gh["digital_total"].(float64) != 27.0 {
		t.Fatalf("hormiga digital inesperado: %+v", gh)
	}
	medios := ins["medios_pago"].(map[string]float64)
	if medios["Yape"] != 212.0 || medios["Plin"] != 15.0 || medios["Efectivo"] != 5.0 {
		t.Fatalf("medios de pago inesperados: %+v", medios)
	}
}

func TestChanchitaAndDebtPartialPayments(t *testing.T) {
	database, err := db.Init(newTempDB(t))
	if err != nil {
		t.Fatalf("db.Init: %v", err)
	}
	defer database.Close()

	u, _ := services.RegisterUser(database, "Lucia", "lucia@peru.pe", "ClaveSegura#2026")
	incYo, regGasto := true, true
	res, err := services.CrearChanchita(database, u.ID, models.ChanchitaInput{
		Concepto:         "Pollería Pardos",
		MontoTotal:       160,
		MedioPago:        "Yape",
		Categoria:        "Salidas",
		IncluyeYo:        &incYo,
		RegistrarMiGasto: &regGasto,
		Participantes: []models.ChanchitaParticipant{
			{Persona: "Carlos"},
			{Persona: "Ana"},
			{Persona: "Luis"},
		},
	})
	if err != nil {
		t.Fatalf("CrearChanchita: %v", err)
	}
	if res["mi_parte"].(float64) != 40.0 {
		t.Fatalf("mi_parte esperada 40, obtuvo %v", res["mi_parte"])
	}
	deudas := res["deudas"].([]map[string]any)
	if len(deudas) != 3 {
		t.Fatalf("esperaba 3 deudas creadas, obtuvo %d", len(deudas))
	}

	// Abono parcial de Carlos (S/ 25 de S/ 40)
	carlosID := deudas[0]["id"].(string)
	ab1, err := services.RegistrarAbonoDeuda(database, u.ID, carlosID, models.DeudaAbonoInput{
		Monto: 25, MedioPago: "Yape", RegistrarEnFlujo: true,
	})
	if err != nil || ab1["nuevo_saldo"].(float64) != 15.0 || ab1["saldada"].(bool) {
		t.Fatalf("abono parcial inesperado: err=%v res=%+v", err, ab1)
	}

	// Segundo abono cierra la deuda
	ab2, err := services.RegistrarAbonoDeuda(database, u.ID, carlosID, models.DeudaAbonoInput{
		Monto: 15, MedioPago: "Plin", RegistrarEnFlujo: true,
	})
	if err != nil || ab2["nuevo_saldo"].(float64) != 0 || !ab2["saldada"].(bool) {
		t.Fatalf("cierre de deuda inesperado: err=%v res=%+v", err, ab2)
	}

	// Verificar que quedaron 2 deudas activas (Ana y Luis) y 3 transacciones (egreso 40 + 2 ingresos abono)
	activas, _ := services.ListarDeudasDetalladas(database, u.ID)
	if len(activas) != 2 {
		t.Fatalf("esperaba 2 deudas activas, obtuvo %d", len(activas))
	}
	txs, _ := services.ListarTransaccionesDB(database, u.ID, 20)
	if len(txs) != 3 {
		t.Fatalf("esperaba 3 movimientos, obtuvo %d", len(txs))
	}
}

func TestBudgetsGoalsJuntasAndCreditCards(t *testing.T) {
	database, err := db.Init(newTempDB(t))
	if err != nil {
		t.Fatalf("db.Init: %v", err)
	}
	defer database.Close()

	u, _ := services.RegisterUser(database, "Diego", "diego@peru.pe", "ClaveSegura#2026")
	hoy := config.LimaTodayStr()

	// Presupuesto y alerta 80% -> 100%
	if _, err := services.GuardarPresupuesto(database, u.ID, models.PresupuestoInput{
		Categoria: "Salidas", MontoLimite: 100, Periodo: "mensual",
	}); err != nil {
		t.Fatalf("GuardarPresupuesto: %v", err)
	}
	_, _ = services.InsertarTransaccion(database, u.ID, 85, "egreso", "Salidas", "Chelas", hoy, "PEN", nil, nil, "Yape")
	al80 := services.EvaluarAlertaPresupuesto(database, u.ID, "Salidas")
	if !strings.Contains(al80, "85%") {
		t.Fatalf("esperaba alerta >=80%%, obtuvo %q", al80)
	}
	// Repetir evaluación en mismo nivel no duplica alerta
	if dup := services.EvaluarAlertaPresupuesto(database, u.ID, "Salidas"); dup != "" {
		t.Fatalf("no debía duplicar alerta 80%%: %q", dup)
	}
	_, _ = services.InsertarTransaccion(database, u.ID, 30, "egreso", "Salidas", "Cena", hoy, "PEN", nil, nil, "Plin")
	al100 := services.EvaluarAlertaPresupuesto(database, u.ID, "Salidas")
	if !strings.Contains(al100, "Superaste tu tope") {
		t.Fatalf("esperaba alerta 100%%, obtuvo %q", al100)
	}

	// Junta (Pandero)
	junta, err := services.CrearMetaOJunta(database, u.ID, models.MetaAhorroInput{
		Kind: "junta", Nombre: "Junta Oficina", MontoObjetivo: 2000, MontoActual: 200,
		CuotaPeriodica: 200, Frecuencia: "mensual", ProximaFecha: "2026-05-01", TurnoJunta: 4, TotalParticipantes: 10,
	})
	if err != nil {
		t.Fatalf("CrearMetaOJunta: %v", err)
	}
	ap, err := services.AportarMetaOJunta(database, u.ID, junta["id"].(string), models.MetaAporteInput{
		Monto: 200, MedioPago: "Yape", RegistrarEnFlujo: true, AvanzarFecha: true,
	})
	if err != nil || ap["monto_actual"].(float64) != 400 || ap["proxima_fecha"].(string) != "2026-06-01" {
		t.Fatalf("AportarMetaOJunta inesperado: err=%v res=%+v", err, ap)
	}

	// Tarjeta de Crédito + Cuotas sin intereses (USD) + alerta riesgo cambiario
	card, err := services.CrearTarjetaCredito(database, u.ID, models.TarjetaCreditoInput{
		Nombre: "BCP Visa", Banco: "BCP", LineaCredito: 5000, DiaCierre: 15, DiaPago: 5, Moneda: "PEN",
	})
	if err != nil {
		t.Fatalf("CrearTarjetaCredito: %v", err)
	}
	inst, err := services.AgregarCuotaTarjeta(database, u.ID, card["id"].(string), models.CuotaTarjetaInput{
		Descripcion: "Laptop", MontoTotal: 600, Moneda: "USD", CuotasTotales: 6,
	})
	if err != nil {
		t.Fatalf("AgregarCuotaTarjeta: %v", err)
	}
	ins, _ := services.ObtenerInsightsPeru(database, u.ID, "this_month")
	if ins["fx_risk_warning"].(string) == "" {
		t.Fatalf("esperaba alerta de riesgo cambiario por cuota USD")
	}

	paid, err := services.PagarCuotaTarjeta(database, &http.Client{}, services.NewCurrencyCache(), u.ID, inst["id"].(string), models.PagarCuotaTarjetaInput{
		MedioPago: "Transferencia", RegistrarEnFlujo: true,
	})
	if err != nil || paid["cuotas_pagadas"].(int) != 1 {
		t.Fatalf("PagarCuotaTarjeta inesperado: err=%v res=%+v", err, paid)
	}
}

func TestAccountResetAndDeleteIsolation(t *testing.T) {
	database, err := db.Init(newTempDB(t))
	if err != nil {
		t.Fatalf("db.Init: %v", err)
	}
	defer database.Close()

	uA, _ := services.RegisterUser(database, "Ana", "ana.del@peru.pe", "ClaveSegura#2026")
	uB, _ := services.RegisterUser(database, "Beto", "beto.keep@peru.pe", "ClaveSegura#2026")
	hoy := config.LimaTodayStr()

	// Vincular Telegram a uA y registrar mensajes recientes del bot
	code, _, _ := services.CreateTelegramLinkCode(database, uA.ID)
	_, _ = services.RedeemTelegramLinkCode(database, code, 99112233)
	services.TrackTelegramBotMessage(database, 99112233, 501)
	services.TrackTelegramBotMessage(database, 99112233, 502)

	_, _ = services.InsertarTransaccion(database, uA.ID, 50, "egreso", "Comida", "Menú A", hoy, "PEN", nil, nil, "Yape")
	_, _ = services.InsertarTransaccion(database, uB.ID, 70, "egreso", "Comida", "Menú B", hoy, "PEN", nil, nil, "Plin")
	_, _ = services.CrearDeudaDetallada(database, uA.ID, models.DeudaInput{Persona: "Luis", Monto: 30, Tipo: "me_deben"})
	_, _ = services.GuardarPresupuesto(database, uA.ID, models.PresupuestoInput{Categoria: "Comida", MontoLimite: 200, Periodo: "mensual"})

	// 1. Reset de datos de uA conserva cuenta pero limpia dominio y no toca uB
	if err := services.ResetUserData(database, uA.ID); err != nil {
		t.Fatalf("ResetUserData: %v", err)
	}
	txA, _ := services.ListarTransaccionesDB(database, uA.ID, 10)
	txB, _ := services.ListarTransaccionesDB(database, uB.ID, 10)
	if len(txA) != 0 || len(txB) != 1 {
		t.Fatalf("reset contaminado: txA=%d txB=%d", len(txA), len(txB))
	}
	if _, err := services.GetUserByID(database, uA.ID); err != nil {
		t.Fatalf("ResetUserData no debía borrar el usuario: %v", err)
	}

	// 2. Eliminación total de cuenta uA devuelve chatID + recentIDs y no toca uB
	chatPtr, recentIDs, err := services.DeleteUserAccount(database, uA.ID)
	if err != nil {
		t.Fatalf("DeleteUserAccount: %v", err)
	}
	if chatPtr == nil || *chatPtr != 99112233 || len(recentIDs) != 2 {
		t.Fatalf("esperaba chatID=99112233 y 2 recentIDs, obtuvo chat=%v ids=%v", chatPtr, recentIDs)
	}
	if _, err := services.GetUserByID(database, uA.ID); err == nil {
		t.Fatalf("usuario A aún existe tras DeleteUserAccount")
	}
	if _, err := services.GetUserByID(database, uB.ID); err != nil {
		t.Fatalf("usuario B fue afectado indebidamente: %v", err)
	}
}
