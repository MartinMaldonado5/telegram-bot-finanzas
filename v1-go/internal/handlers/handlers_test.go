package handlers_test

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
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
	"golang.org/x/crypto/pbkdf2"
)

func setupTestServer(t *testing.T, withAuth bool) (*handlers.Server, func()) {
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
		UserDisplayName: "Tester",
		TemplatesDir:    tplDir,
		StaticDir:       staticDir,
		DBPath:          filepath.Join(tmp, "test.db"),
	}
	if withAuth {
		salt := "salt123"
		dk := pbkdf2.Key([]byte("SecretPass#123"), []byte(salt), 200000, 32, sha256.New)
		settings.WebAuthUsername = "admin"
		settings.WebAuthPasswordHash = "pbkdf2_sha256$" + salt + "$" + hex.EncodeToString(dk)
		settings.WebAuthSecret = "test-cookie-secret"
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
	srv, cleanup := setupTestServer(t, false)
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

	// Path traversal en /static/ debe rechazarse
	reqTrav := httptest.NewRequest(http.MethodGet, "/static/../templates/index.html", nil)
	recTrav := httptest.NewRecorder()
	router.ServeHTTP(recTrav, reqTrav)
	if recTrav.Code == http.StatusOK {
		t.Fatalf("path traversal no fue bloqueado")
	}
}

func TestAuthCSRFAndTransactionLifecycle(t *testing.T) {
	srv, cleanup := setupTestServer(t, true)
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

	// Login válido
	loginBody, _ := json.Marshal(map[string]any{"username": "admin", "password": "SecretPass#123", "remember": true})
	reqLogin := httptest.NewRequest(http.MethodPost, "/auth/login", bytes.NewReader(loginBody))
	recLogin := httptest.NewRecorder()
	router.ServeHTTP(recLogin, reqLogin)
	if recLogin.Code != http.StatusOK {
		t.Fatalf("login falló: %d %s", recLogin.Code, recLogin.Body.String())
	}
	cookies := recLogin.Result().Cookies()
	if len(cookies) == 0 {
		t.Fatalf("esperaba cookie de sesión")
	}

	// Crear transacción autenticado
	reqTx := httptest.NewRequest(http.MethodPost, "/transacciones", strings.NewReader(`{"monto":32.5,"tipo":"egreso","categoria":"Comida","descripcion":"Café","fecha":"2026-04-05"}`))
	reqTx.AddCookie(cookies[0])
	recTx := httptest.NewRecorder()
	router.ServeHTTP(recTx, reqTx)
	if recTx.Code != http.StatusCreated {
		t.Fatalf("crear tx devolvió %d: %s", recTx.Code, recTx.Body.String())
	}

	// Resumen autenticado
	reqSum := httptest.NewRequest(http.MethodGet, "/resumen", nil)
	reqSum.AddCookie(cookies[0])
	recSum := httptest.NewRecorder()
	router.ServeHTTP(recSum, reqSum)
	if recSum.Code != http.StatusOK {
		t.Fatalf("resumen devolvió %d", recSum.Code)
	}
	var sum map[string]any
	_ = json.Unmarshal(recSum.Body.Bytes(), &sum)
	if sum["total_egresos"].(float64) != 32.5 {
		t.Fatalf("total_egresos esperado 32.5, obtuvo %v", sum["total_egresos"])
	}
}
