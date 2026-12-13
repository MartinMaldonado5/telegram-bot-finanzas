package handlers_test

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/db"
	"finanzas-bot/internal/handlers"
	"finanzas-bot/internal/services"
)

func setupTestServer(t *testing.T) (*handlers.Server, func()) {
	t.Helper()
	tmp := t.TempDir()
	tplDir := filepath.Join(tmp, "templates")
	staticDir := filepath.Join(tmp, "static")
	if err := os.MkdirAll(tplDir, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(staticDir, 0o755); err != nil {
		t.Fatal(err)
	}
	_ = os.WriteFile(filepath.Join(tplDir, "index.html"), []byte("<!doctype html><html><body>OK</body></html>"), 0o644)
	_ = os.WriteFile(filepath.Join(staticDir, "styles.css"), []byte("body{background:#06070c;}"), 0o644)
	_ = os.WriteFile(filepath.Join(staticDir, "app.js"), []byte("console.log('ready');"), 0o644)
	_ = os.WriteFile(filepath.Join(staticDir, "manifest.webmanifest"), []byte(`{"name":"Finanzas"}`), 0o644)
	_ = os.WriteFile(filepath.Join(staticDir, "sw.js"), []byte("self.addEventListener('fetch',()=>{});"), 0o644)

	database, err := db.Init(filepath.Join(tmp, "test.db"))
	if err != nil {
		t.Fatal(err)
	}

	settings := config.Settings{
		UserDisplayName:     "Tester",
		TemplatesDir:        tplDir,
		StaticDir:           staticDir,
		DBPath:              filepath.Join(tmp, "test.db"),
		WebAuthSecret:       "test-cookie-secret",
		AIDailyLimitPerUser: 25,
	}

	srv := &handlers.Server{
		Settings:      settings,
		DB:            database,
		HTTPClient:    &http.Client{},
		WsManager:     services.NewWsManager(),
		CurrencyCache: services.NewCurrencyCache(),
		LoginLimiter:  services.NewLoginRateLimiter(),
	}
	return srv, func() { _ = database.Close() }
}

func TestStaticPWASecurityAndHealth(t *testing.T) {
	srv, cleanup := setupTestServer(t)
	defer cleanup()
	router := srv.Routes()

	checks := []struct {
		path string
		want string
	}{
		{"/health", "application/json"},
		{"/", "text/html"},
		{"/static/styles.css", "text/css"},
		{"/static/app.js", "application/javascript"},
		{"/manifest.webmanifest", "application/manifest+json"},
		{"/sw.js", "application/javascript"},
		{"/apple-touch-icon.png", "image/png"},
	}

	for _, tc := range checks {
		req := httptest.NewRequest(http.MethodGet, tc.path, nil)
		rec := httptest.NewRecorder()
		router.ServeHTTP(rec, req)
		if rec.Code != http.StatusOK {
			t.Fatalf("%s devolvió HTTP %d", tc.path, rec.Code)
		}
		if ct := rec.Header().Get("Content-Type"); !strings.Contains(ct, tc.want) {
			t.Fatalf("%s Content-Type=%q no contiene %q", tc.path, ct, tc.want)
		}
		if rec.Header().Get("X-Content-Type-Options") != "nosniff" {
			t.Fatalf("%s sin header nosniff", tc.path)
		}
	}

	reqTrav := httptest.NewRequest(http.MethodGet, "/static/../templates/index.html", nil)
	recTrav := httptest.NewRecorder()
	router.ServeHTTP(recTrav, reqTrav)
	if recTrav.Code == http.StatusOK {
		t.Fatalf("path traversal no fue bloqueado")
	}
}

func TestMultiUserRegistrationIsolationAndTelegramCode(t *testing.T) {
	srv, cleanup := setupTestServer(t)
	defer cleanup()
	router := srv.Routes()

	// Sin sesión -> 401
	reqUnauth := httptest.NewRequest(http.MethodPost, "/transacciones", strings.NewReader(`{"monto":10,"tipo":"egreso","categoria":"Comida"}`))
	recUnauth := httptest.NewRecorder()
	router.ServeHTTP(recUnauth, reqUnauth)
	if recUnauth.Code != http.StatusUnauthorized {
		t.Fatalf("esperaba 401 sin auth, obtuvo %d", recUnauth.Code)
	}

	// Origin CSRF inválido -> 403
	reqCSRF := httptest.NewRequest(http.MethodPost, "/auth/login", strings.NewReader(`{}`))
	reqCSRF.Host = "finanzas.example.com"
	reqCSRF.Header.Set("Origin", "https://evil.example.net")
	recCSRF := httptest.NewRecorder()
	router.ServeHTTP(recCSRF, reqCSRF)
	if recCSRF.Code != http.StatusForbidden {
		t.Fatalf("esperaba 403 en Origin CSRF mismatch, obtuvo %d", recCSRF.Code)
	}

	// Registrar Usuario A
	regA, _ := json.Marshal(map[string]any{"name": "Ana", "email": "ana@test.com", "password": "Password123!"})
	recRegA := httptest.NewRecorder()
	router.ServeHTTP(recRegA, httptest.NewRequest(http.MethodPost, "/auth/register", bytes.NewReader(regA)))
	if recRegA.Code != http.StatusCreated {
		t.Fatalf("registro A falló: %d %s", recRegA.Code, recRegA.Body.String())
	}
	cookieA := recRegA.Result().Cookies()[0]

	// Registrar Usuario B
	regB, _ := json.Marshal(map[string]any{"name": "Beto", "email": "beto@test.com", "password": "Password456!"})
	recRegB := httptest.NewRecorder()
	router.ServeHTTP(recRegB, httptest.NewRequest(http.MethodPost, "/auth/register", bytes.NewReader(regB)))
	if recRegB.Code != http.StatusCreated {
		t.Fatalf("registro B falló: %d %s", recRegB.Code, recRegB.Body.String())
	}
	cookieB := recRegB.Result().Cookies()[0]

	// Usuario A crea transacción
	reqTxA := httptest.NewRequest(http.MethodPost, "/transacciones", strings.NewReader(`{"monto":32.5,"tipo":"egreso","categoria":"Comida","descripcion":"Café Ana","fecha":"2026-04-05"}`))
	reqTxA.AddCookie(cookieA)
	recTxA := httptest.NewRecorder()
	router.ServeHTTP(recTxA, reqTxA)
	if recTxA.Code != http.StatusCreated {
		t.Fatalf("crear tx A devolvió %d: %s", recTxA.Code, recTxA.Body.String())
	}
	var createdA map[string]any
	_ = json.Unmarshal(recTxA.Body.Bytes(), &createdA)
	txAID := createdA["id"].(string)

	// Usuario B ve 0 transacciones y recibe 404 si intenta borrar la transacción de Ana
	reqListB := httptest.NewRequest(http.MethodGet, "/transacciones", nil)
	reqListB.AddCookie(cookieB)
	recListB := httptest.NewRecorder()
	router.ServeHTTP(recListB, reqListB)
	var listB []map[string]any
	_ = json.Unmarshal(recListB.Body.Bytes(), &listB)
	if len(listB) != 0 {
		t.Fatalf("Usuario B vio transacciones de Ana: %+v", listB)
	}

	reqDelCross := httptest.NewRequest(http.MethodDelete, "/transacciones/"+txAID, nil)
	reqDelCross.AddCookie(cookieB)
	recDelCross := httptest.NewRecorder()
	router.ServeHTTP(recDelCross, reqDelCross)
	if recDelCross.Code != http.StatusNotFound {
		t.Fatalf("esperaba 404 al intentar borrar tx ajena, obtuvo %d", recDelCross.Code)
	}

	// Generar código /vincular desde Usuario A
	reqLink := httptest.NewRequest(http.MethodPost, "/auth/telegram/link-code", nil)
	reqLink.AddCookie(cookieA)
	recLink := httptest.NewRecorder()
	router.ServeHTTP(recLink, reqLink)
	if recLink.Code != http.StatusCreated {
		t.Fatalf("link-code devolvió %d: %s", recLink.Code, recLink.Body.String())
	}
	var linkPayload map[string]any
	_ = json.Unmarshal(recLink.Body.Bytes(), &linkPayload)
	if !strings.HasPrefix(linkPayload["command"].(string), "/vincular MK-") {
		t.Fatalf("comando inesperado: %+v", linkPayload)
	}

	// Endpoints Perú (Packs 1-4): Chanchita, Presupuesto, Meta, Tarjeta e Insights
	reqCh := httptest.NewRequest(http.MethodPost, "/chanchita", strings.NewReader(`{"concepto":"Pichanga","monto_total":100,"medio_pago":"Yape","participantes":[{"persona":"Pepe"},{"persona":"Tito"},{"persona":"Lucho"}]}`))
	reqCh.AddCookie(cookieA)
	recCh := httptest.NewRecorder()
	router.ServeHTTP(recCh, reqCh)
	if recCh.Code != http.StatusCreated {
		t.Fatalf("chanchita devolvió %d: %s", recCh.Code, recCh.Body.String())
	}

	reqBud := httptest.NewRequest(http.MethodPost, "/presupuestos", strings.NewReader(`{"categoria":"Salidas","monto_limite":300,"periodo":"mensual"}`))
	reqBud.AddCookie(cookieA)
	recBud := httptest.NewRecorder()
	router.ServeHTTP(recBud, reqBud)
	if recBud.Code != http.StatusCreated {
		t.Fatalf("presupuesto devolvió %d: %s", recBud.Code, recBud.Body.String())
	}

	reqIns := httptest.NewRequest(http.MethodGet, "/insights/peru?scope=this_month", nil)
	reqIns.AddCookie(cookieA)
	recIns := httptest.NewRecorder()
	router.ServeHTTP(recIns, reqIns)
	if recIns.Code != http.StatusOK || !strings.Contains(recIns.Body.String(), "gasto_hormiga") {
		t.Fatalf("insights/peru devolvió %d: %s", recIns.Code, recIns.Body.String())
	}

	// Zona de peligro: contraseña incorrecta -> 401; reset válido -> 200; delete cuenta -> 200 y luego 401
	reqBadReset := httptest.NewRequest(http.MethodPost, "/auth/reset-data", strings.NewReader(`{"password":"Wrong","confirm_text":"REINICIAR"}`))
	reqBadReset.AddCookie(cookieA)
	recBadReset := httptest.NewRecorder()
	router.ServeHTTP(recBadReset, reqBadReset)
	if recBadReset.Code != http.StatusUnauthorized {
		t.Fatalf("esperaba 401 con clave errónea, obtuvo %d", recBadReset.Code)
	}

	reqReset := httptest.NewRequest(http.MethodPost, "/auth/reset-data", strings.NewReader(`{"password":"Password123!","confirm_text":"REINICIAR"}`))
	reqReset.AddCookie(cookieA)
	recReset := httptest.NewRecorder()
	router.ServeHTTP(recReset, reqReset)
	if recReset.Code != http.StatusOK {
		t.Fatalf("reset-data devolvió %d: %s", recReset.Code, recReset.Body.String())
	}

	reqDelAcct := httptest.NewRequest(http.MethodDelete, "/auth/account", strings.NewReader(`{"password":"Password123!","confirm_text":"ELIMINAR"}`))
	reqDelAcct.AddCookie(cookieA)
	recDelAcct := httptest.NewRecorder()
	router.ServeHTTP(recDelAcct, reqDelAcct)
	if recDelAcct.Code != http.StatusOK {
		t.Fatalf("delete account devolvió %d: %s", recDelAcct.Code, recDelAcct.Body.String())
	}

	reqAfterDel := httptest.NewRequest(http.MethodGet, "/transacciones", nil)
	reqAfterDel.AddCookie(cookieA)
	recAfterDel := httptest.NewRecorder()
	router.ServeHTTP(recAfterDel, reqAfterDel)
	if recAfterDel.Code != http.StatusUnauthorized {
		t.Fatalf("esperaba 401 tras eliminar cuenta, obtuvo %d", recAfterDel.Code)
	}
}
