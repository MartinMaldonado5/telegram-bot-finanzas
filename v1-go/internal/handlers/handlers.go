package handlers

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"math"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/models"
	"finanzas-bot/internal/services"
	"github.com/coder/websocket"
	"github.com/go-chi/chi/v5"
)

const faviconSVG = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="16" fill="#8b5cf6"/><path d="M18 24h28a4 4 0 0 1 4 4v14a4 4 0 0 1-4 4H18a4 4 0 0 1-4-4V24a4 4 0 0 1 4-4zm0-6h24v4H18z" fill="#fff"/><circle cx="42" cy="35" r="3" fill="#8b5cf6"/></svg>`

const cspPolicy = "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com; font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com; img-src 'self' data: blob:; connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"

type Server struct {
	Settings      config.Settings
	DB            *sql.DB
	HTTPClient    *http.Client
	WsManager     *services.WsManager
	CurrencyCache *services.CurrencyCache
	LoginLimiter  *services.LoginRateLimiter
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func writeErr(w http.ResponseWriter, status int, detail string) {
	writeJSON(w, status, map[string]string{"detail": detail})
}

func SecurityMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodPost || r.Method == http.MethodPut || r.Method == http.MethodPatch || r.Method == http.MethodDelete {
			if origin := r.Header.Get("Origin"); origin != "" {
				if u, err := url.Parse(origin); err == nil {
					originHost := strings.ToLower(u.Host)
					expectedHost := r.Header.Get("X-Forwarded-Host")
					if expectedHost == "" {
						expectedHost = r.Host
					}
					expectedHost = strings.ToLower(strings.TrimSpace(strings.Split(expectedHost, ",")[0]))
					if expectedHost != "" && originHost != expectedHost {
						writeErr(w, http.StatusForbidden, "Origen no permitido.")
						return
					}
				}
			}
		}

		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("X-Frame-Options", "DENY")
		w.Header().Set("Referrer-Policy", "same-origin")
		w.Header().Set("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
		w.Header().Set("Content-Security-Policy", cspPolicy)
		next.ServeHTTP(w, r)
	})
}

func (s *Server) requireAuth(w http.ResponseWriter, r *http.Request) bool {
	if _, ok := services.CheckWebAuth(s.Settings, r); !ok {
		writeErr(w, http.StatusUnauthorized, "Sesión requerida. Inicia sesión en el panel web.")
		return false
	}
	return true
}

func (s *Server) Routes() http.Handler {
	r := chi.NewRouter()
	r.Use(SecurityMiddleware)

	r.Get("/", s.index)
	r.Get("/favicon.ico", s.favicon)
	r.Get("/apple-touch-icon.png", s.iconHandler(180))
	r.Get("/icon-192.png", s.iconHandler(192))
	r.Get("/icon-512.png", s.iconHandler(512))
	r.Get("/manifest.webmanifest", s.manifest)
	r.Get("/sw.js", s.serviceWorker)
	r.Get("/static/*", s.staticAsset)
	r.Get("/health", s.health)

	r.Get("/auth/me", s.authMe)
	r.Post("/auth/login", s.login)
	r.Post("/auth/logout", s.logout)

	r.Post("/transacciones", s.crearTransaccion)
	r.Post("/transacciones/escanear-recibo", s.escanearRecibo)
	r.Get("/transacciones", s.listarTransacciones)
	r.Get("/transacciones/buscar", s.buscarTransacciones)
	r.Get("/transacciones/exportar", s.exportarTransacciones)
	r.Get("/transacciones/eliminadas", s.listarEliminadas)
	r.Post("/transacciones/eliminadas/{txID}/restaurar", s.restaurarTx)
	r.Put("/transacciones/{txID}", s.editarTransaccion)
	r.Delete("/transacciones/{txID}", s.eliminarTx)
	r.Get("/resumen", s.obtenerResumen)

	r.Post("/deudas", s.crearDeuda)
	r.Get("/deudas", s.listarDeudas)
	r.Delete("/deudas/{debtID}", s.desactivarDeuda)
	r.Post("/recordatorios", s.crearRecordatorio)
	r.Get("/recordatorios", s.listarRecordatorios)
	r.Delete("/recordatorios/{recID}", s.desactivarRecordatorio)

	r.Get("/suscripciones/resumen", s.obtenerResumenSuscripciones)
	r.Get("/suscripciones", s.obtenerSuscripciones)
	r.Post("/suscripciones", s.crearSuscripcion)
	r.Get("/suscripciones/{subID}/pagos", s.obtenerHistorialPagos)
	r.Post("/suscripciones/{subID}/pagar", s.marcarSuscripcionPagada)
	r.Put("/suscripciones/{subID}", s.editarSuscripcion)
	r.Patch("/suscripciones/{subID}/estado", s.cambiarEstadoSuscripcion)

	r.Get("/ws", s.websocketEndpoint)
	return r
}

func (s *Server) index(w http.ResponseWriter, r *http.Request) {
	p := filepath.Join(s.Settings.TemplatesDir, "index.html")
	b, err := os.ReadFile(p)
	if err != nil {
		writeErr(w, http.StatusNotFound, "Plantilla index.html no encontrada.")
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-cache")
	_, _ = w.Write(b)
}

func (s *Server) favicon(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "image/svg+xml")
	_, _ = w.Write([]byte(faviconSVG))
}

func (s *Server) health(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
}

func (s *Server) authMe(w http.ResponseWriter, r *http.Request) {
	if !services.IsWebAuthEnabled(s.Settings) {
		writeJSON(w, http.StatusOK, map[string]any{
			"auth_enabled": false, "authenticated": true, "username": s.Settings.UserDisplayName,
		})
		return
	}
	user, ok := services.CheckWebAuth(s.Settings, r)
	var uVal any
	if ok {
		uVal = user
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"auth_enabled": true, "authenticated": ok, "username": uVal,
	})
}

func (s *Server) login(w http.ResponseWriter, r *http.Request) {
	if !services.IsWebAuthEnabled(s.Settings) {
		writeJSON(w, http.StatusOK, map[string]any{"ok": true, "username": s.Settings.UserDisplayName})
		return
	}
	var body struct {
		Username string `json:"username"`
		Password string `json:"password"`
		Remember *bool  `json:"remember"`
	}
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	remember := true
	if body.Remember != nil {
		remember = *body.Remember
	}

	ip := strings.TrimSpace(strings.Split(r.Header.Get("X-Forwarded-For"), ",")[0])
	if ip == "" {
		ip = r.RemoteAddr
	}
	keys := []string{"ip:" + ip, "user:" + strings.ToLower(strings.TrimSpace(body.Username))}
	if retry := s.LoginLimiter.IsBlocked(keys); retry > 0 {
		w.Header().Set("Retry-After", strconv.Itoa(retry))
		writeErr(w, http.StatusTooManyRequests, "Demasiados intentos fallidos. Espera un minuto antes de volver a intentar.")
		return
	}

	userOK := services.ConstantTimeEq(strings.TrimSpace(body.Username), s.Settings.WebAuthUsername)
	passOK := services.VerifyPassword(body.Password, s.Settings.WebAuthPasswordHash)
	if !userOK || !passOK {
		s.LoginLimiter.RecordFailure(keys)
		writeErr(w, http.StatusUnauthorized, "Usuario o contraseña incorrectos.")
		return
	}

	s.LoginLimiter.Reset(keys)
	ttl := int64(86400)
	if remember {
		ttl = 7 * 86400
	}
	token := services.CreateSessionToken(s.Settings, s.Settings.WebAuthUsername, ttl)
	isHTTPS := r.TLS != nil || strings.EqualFold(r.Header.Get("X-Forwarded-Proto"), "https")
	cookie := &http.Cookie{
		Name:     services.SessionCookieName,
		Value:    token,
		Path:     "/",
		HttpOnly: true,
		SameSite: http.SameSiteLaxMode,
		Secure:   isHTTPS,
	}
	if remember {
		cookie.MaxAge = int(ttl)
	}
	http.SetCookie(w, cookie)
	writeJSON(w, http.StatusOK, map[string]any{"ok": true, "username": s.Settings.WebAuthUsername})
}

func (s *Server) logout(w http.ResponseWriter, r *http.Request) {
	http.SetCookie(w, &http.Cookie{
		Name: services.SessionCookieName, Value: "", Path: "/", MaxAge: -1, HttpOnly: true, SameSite: http.SameSiteLaxMode,
	})
	writeJSON(w, http.StatusOK, map[string]bool{"ok": true})
}

func parseLimitParam(r *http.Request) (int, bool) {
	raw := r.URL.Query().Get("limit")
	if raw == "" {
		return 100, true
	}
	v, err := strconv.Atoi(raw)
	if err != nil || v < 1 || v > 500 {
		return 0, false
	}
	return v, true
}

func (s *Server) crearTransaccion(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	var trans models.TransactionInput
	if err := json.NewDecoder(r.Body).Decode(&trans); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	if err := trans.Validate(); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	tipoClean := strings.ToLower(strings.TrimSpace(trans.Tipo))
	if tipoClean != "ingreso" && tipoClean != "egreso" {
		writeErr(w, http.StatusBadRequest, "Tipo de transacción inválido.")
		return
	}
	fechaStr := strings.TrimSpace(trans.Fecha)
	if fechaStr == "" {
		fechaStr = config.LimaTodayStr()
	}
	moneda := strings.ToUpper(strings.TrimSpace(trans.Moneda))
	if moneda == "" {
		moneda = "PEN"
	}
	montoFinal := trans.Monto
	desc := strings.TrimSpace(trans.Descripcion)
	if moneda != "PEN" {
		tasa := services.ConsultarTipoCambio(s.HTTPClient, s.CurrencyCache, moneda, "PEN", fechaStr)
		montoFinal = math.Round(trans.Monto*tasa*100) / 100
		desc = strings.TrimSpace(fmt.Sprintf("%s [Equiv. a %s %.2f con T.C. %.4f]", desc, moneda, trans.Monto, tasa))
	}
	mOrig := trans.Monto
	tx, err := services.InsertarTransaccion(s.DB, montoFinal, tipoClean, trans.Categoria, desc, fechaStr, moneda, &mOrig, nil)
	if err != nil {
		log.Printf("Error guardando transacción: %v", err)
		writeErr(w, http.StatusInternalServerError, "No se pudo guardar la transacción.")
		return
	}
	s.WsManager.Broadcast("transactions_updated", tx)
	writeJSON(w, http.StatusCreated, tx)
}

func (s *Server) escanearRecibo(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, services.MaxReceiptBytes+1024*1024)
	file, header, err := r.FormFile("file")
	if err != nil {
		writeErr(w, http.StatusRequestEntityTooLarge, "El archivo supera el límite de 20 MB.")
		return
	}
	defer file.Close()
	content, err := io.ReadAll(io.LimitReader(file, services.MaxReceiptBytes+1))
	if err != nil {
		writeErr(w, http.StatusBadRequest, "No se pudo leer el archivo.")
		return
	}
	if len(content) > services.MaxReceiptBytes {
		writeErr(w, http.StatusRequestEntityTooLarge, "El archivo supera el límite de 20 MB.")
		return
	}
	ct := header.Header.Get("Content-Type")
	if ct == "" {
		ct = "image/jpeg"
	}
	ext, err := services.AnalizarReciboConIA(s.Settings, s.DB, s.HTTPClient, s.CurrencyCache, content, ct, "", header.Filename)
	if err != nil {
		log.Printf("Error analizando recibo: %v", err)
		writeErr(w, http.StatusInternalServerError, "No se pudo analizar el recibo con IA.")
		return
	}
	var mOrig *float64
	if f, ok := ext["monto_original"].(float64); ok {
		mOrig = &f
	}
	mh := fmt.Sprint(ext["media_hash"])
	tx, err := services.InsertarTransaccion(
		s.DB, ext["monto"].(float64), ext["tipo"].(string), ext["categoria"].(string),
		ext["descripcion"].(string), ext["fecha"].(string), ext["moneda_original"].(string),
		mOrig, &mh,
	)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "No se pudo analizar el recibo con IA.")
		return
	}
	s.WsManager.Broadcast("transactions_updated", tx)
	out := map[string]any{
		"id": tx.ID, "monto": tx.Monto, "tipo": tx.Tipo, "categoria": tx.Categoria,
		"descripcion": tx.Descripcion, "fecha": tx.Fecha, "fecha_registro": tx.FechaRegistro,
		"moneda": tx.Moneda, "duplicate_warning": ext["duplicate_warning"],
	}
	writeJSON(w, http.StatusCreated, out)
}

func (s *Server) listarTransacciones(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	limit, ok := parseLimitParam(r)
	if !ok {
		writeErr(w, http.StatusUnprocessableEntity, "limit debe estar entre 1 y 500.")
		return
	}
	rows, err := services.ListarTransaccionesDB(s.DB, limit)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, rows)
}

func (s *Server) buscarTransacciones(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	limit, ok := parseLimitParam(r)
	if !ok {
		writeErr(w, http.StatusUnprocessableEntity, "limit debe estar entre 1 y 500.")
		return
	}
	q := r.URL.Query()
	var minP, maxP *float64
	if v, err := strconv.ParseFloat(q.Get("monto_minimo"), 64); err == nil {
		minP = &v
	}
	if v, err := strconv.ParseFloat(q.Get("monto_maximo"), 64); err == nil {
		maxP = &v
	}
	rows, err := services.BuscarTransaccionesDB(
		s.DB, q.Get("fecha_inicio"), q.Get("fecha_fin"), q.Get("categoria"),
		minP, maxP, q.Get("tipo"), q.Get("texto"), limit,
	)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, rows)
}

func (s *Server) exportarTransacciones(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	q := r.URL.Query()
	rows, err := services.BuscarTransaccionesDB(
		s.DB, q.Get("fecha_inicio"), q.Get("fecha_fin"), q.Get("categoria"),
		nil, nil, q.Get("tipo"), "", 5000,
	)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	fmtStr := strings.ToLower(strings.TrimSpace(q.Get("formato")))
	if fmtStr == "" {
		fmtStr = "csv"
	}
	hoy := config.LimaTodayStr()
	if fmtStr == "xlsx" {
		data, err := services.GenerarXLSXTransacciones(rows)
		if err != nil {
			writeErr(w, http.StatusInternalServerError, err.Error())
			return
		}
		w.Header().Set("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
		w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename="finanzas_%s.xlsx"`, hoy))
		_, _ = w.Write(data)
		return
	}
	if fmtStr == "csv" {
		data := services.GenerarCSVTransacciones(rows)
		w.Header().Set("Content-Type", "text/csv; charset=utf-8")
		w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename="finanzas_%s.csv"`, hoy))
		_, _ = w.Write(data)
		return
	}
	writeErr(w, http.StatusBadRequest, "Formato inválido. Usa 'csv' o 'xlsx'.")
}

func (s *Server) editarTransaccion(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	txID := chi.URLParam(r, "txID")
	var trans models.TransactionInput
	if err := json.NewDecoder(r.Body).Decode(&trans); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	if err := trans.Validate(); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	tipoClean := strings.ToLower(strings.TrimSpace(trans.Tipo))
	if tipoClean != "ingreso" && tipoClean != "egreso" {
		writeErr(w, http.StatusBadRequest, "Tipo de transacción inválido.")
		return
	}
	fechaStr := strings.TrimSpace(trans.Fecha)
	if fechaStr == "" {
		fechaStr = config.LimaTodayStr()
	}
	moneda := strings.ToUpper(strings.TrimSpace(trans.Moneda))
	if moneda == "" {
		moneda = "PEN"
	}
	montoFinal := trans.Monto
	desc := strings.TrimSpace(trans.Descripcion)
	if moneda != "PEN" {
		tasa := services.ConsultarTipoCambio(s.HTTPClient, s.CurrencyCache, moneda, "PEN", fechaStr)
		montoFinal = math.Round(trans.Monto*tasa*100) / 100
		desc = strings.TrimSpace(fmt.Sprintf("%s [Equiv. a %s %.2f con T.C. %.4f]", desc, moneda, trans.Monto, tasa))
	}
	catClean := services.NormalizarCategoria(trans.Categoria, tipoClean)

	var fechaReg string
	err := s.DB.QueryRow("SELECT fecha_registro FROM transactions WHERE id = ? AND deleted_at IS NULL", txID).Scan(&fechaReg)
	if errors.Is(err, sql.ErrNoRows) {
		writeErr(w, http.StatusNotFound, "La transacción no existe.")
		return
	}
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	_, err = s.DB.Exec(
		`UPDATE transactions SET monto = ?, tipo = ?, categoria = ?, descripcion = ?, fecha = ?, moneda_original = ?, monto_original = ?
		 WHERE id = ? AND deleted_at IS NULL`,
		montoFinal, tipoClean, catClean, desc, fechaStr, moneda, trans.Monto, txID,
	)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	updated := models.TransactionResponse{
		ID: txID, Monto: montoFinal, Tipo: tipoClean, Categoria: catClean,
		Descripcion: desc, Fecha: fechaStr, FechaRegistro: fechaReg, Moneda: "PEN",
	}
	s.WsManager.Broadcast("transactions_updated", updated)
	writeJSON(w, http.StatusOK, updated)
}

func (s *Server) listarEliminadas(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	limit, ok := parseLimitParam(r)
	if !ok {
		writeErr(w, http.StatusUnprocessableEntity, "limit debe estar entre 1 y 500.")
		return
	}
	rows, err := services.ListarTransaccionesEliminadas(s.DB, limit)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, rows)
}

func (s *Server) restaurarTx(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	txID := chi.URLParam(r, "txID")
	tx, err := services.RestaurarTransaccion(s.DB, txID)
	if err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusInternalServerError, err.Error())
		}
		return
	}
	s.WsManager.Broadcast("transactions_updated", tx)
	s.WsManager.Broadcast("deleted_transactions_updated", map[string]string{"restored_id": txID})
	writeJSON(w, http.StatusOK, map[string]any{"resultado": "restaurado", "transaction": tx})
}

func (s *Server) eliminarTx(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	txID := chi.URLParam(r, "txID")
	status, _, err := services.ArchivarTransaccion(s.DB, txID)
	if err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusInternalServerError, err.Error())
		}
		return
	}
	if status == "archived" {
		s.WsManager.Broadcast("transactions_updated", map[string]string{"deleted_id": txID})
		s.WsManager.Broadcast("deleted_transactions_updated", map[string]string{"deleted_id": txID})
	}
	writeJSON(w, http.StatusOK, map[string]string{"resultado": status, "id": txID})
}

func (s *Server) obtenerResumen(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	res, err := services.ObtenerResumenGeneral(s.DB)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	bal, _ := res["balance_neto"].(float64)
	alerta := fmt.Sprintf("¡Excelente %s! Tu balance financiero está saludable.", s.Settings.UserDisplayName)
	if bal < 0 {
		alerta = fmt.Sprintf("¡Cuidado %s! Tu balance neto es negativo. Estás gastando de más.", s.Settings.UserDisplayName)
	}
	res["alerta"] = alerta
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) crearDeuda(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	var in models.DeudaInput
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	if err := in.Validate(); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	id := services.NewShortID(16)
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	persona := strings.TrimSpace(in.Persona)
	desc := strings.TrimSpace(in.Descripcion)
	if _, err := s.DB.Exec("INSERT INTO debts (id, persona, monto, tipo, descripcion, fecha_registro, activo) VALUES (?, ?, ?, ?, ?, ?, 1)", id, persona, in.Monto, in.Tipo, desc, now); err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	doc := map[string]any{"id": id, "persona": persona, "monto": in.Monto, "tipo": in.Tipo, "descripcion": desc, "fecha_registro": now, "activo": true}
	s.WsManager.Broadcast("debts_updated", doc)
	writeJSON(w, http.StatusCreated, doc)
}

func (s *Server) listarDeudas(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	rows, err := s.DB.Query("SELECT id, persona, monto, tipo, descripcion, fecha_registro FROM debts WHERE activo = 1 ORDER BY fecha_registro DESC")
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	defer rows.Close()
	out := []map[string]any{}
	for rows.Next() {
		var id, persona, tipo, desc, fechaReg string
		var monto float64
		if rows.Scan(&id, &persona, &monto, &tipo, &desc, &fechaReg) == nil {
			out = append(out, map[string]any{"id": id, "persona": persona, "monto": monto, "tipo": tipo, "descripcion": desc, "fecha_registro": fechaReg, "activo": true})
		}
	}
	writeJSON(w, http.StatusOK, out)
}

func (s *Server) desactivarDeuda(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	debtID := chi.URLParam(r, "debtID")
	var id string
	if err := s.DB.QueryRow("SELECT id FROM debts WHERE id = ?", debtID).Scan(&id); errors.Is(err, sql.ErrNoRows) {
		writeErr(w, http.StatusNotFound, "Deuda no encontrada.")
		return
	}
	_, _ = s.DB.Exec("UPDATE debts SET activo = 0 WHERE id = ?", debtID)
	s.WsManager.Broadcast("debts_updated", map[string]string{"id": debtID})
	writeJSON(w, http.StatusOK, map[string]string{"resultado": "deuda_pagada", "id": debtID})
}

func (s *Server) crearRecordatorio(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	var in models.RecordatorioInput
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	if err := in.Validate(); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	id := services.NewShortID(16)
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	titulo := strings.TrimSpace(in.Titulo)
	fecha := strings.TrimSpace(in.Fecha)
	desc := strings.TrimSpace(in.Descripcion)
	if _, err := s.DB.Exec("INSERT INTO reminders (id, titulo, fecha, descripcion, fecha_registro, activo, notificado) VALUES (?, ?, ?, ?, ?, 1, 0)", id, titulo, fecha, desc, now); err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	doc := map[string]any{"id": id, "titulo": titulo, "fecha": fecha, "descripcion": desc, "fecha_registro": now, "activo": true}
	s.WsManager.Broadcast("reminders_updated", doc)
	writeJSON(w, http.StatusCreated, doc)
}

func (s *Server) listarRecordatorios(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	rows, err := s.DB.Query("SELECT id, titulo, fecha, descripcion, fecha_registro, notificado FROM reminders WHERE activo = 1 ORDER BY fecha ASC")
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	defer rows.Close()
	out := []map[string]any{}
	for rows.Next() {
		var id, titulo, fecha, desc, fechaReg string
		var notif int
		if rows.Scan(&id, &titulo, &fecha, &desc, &fechaReg, &notif) == nil {
			out = append(out, map[string]any{"id": id, "titulo": titulo, "fecha": fecha, "descripcion": desc, "fecha_registro": fechaReg, "activo": true, "notificado": notif != 0})
		}
	}
	writeJSON(w, http.StatusOK, out)
}

func (s *Server) desactivarRecordatorio(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	recID := chi.URLParam(r, "recID")
	var id string
	if err := s.DB.QueryRow("SELECT id FROM reminders WHERE id = ?", recID).Scan(&id); errors.Is(err, sql.ErrNoRows) {
		writeErr(w, http.StatusNotFound, "Recordatorio no encontrado.")
		return
	}
	_, _ = s.DB.Exec("UPDATE reminders SET activo = 0 WHERE id = ?", recID)
	s.WsManager.Broadcast("reminders_updated", map[string]string{"id": recID})
	writeJSON(w, http.StatusOK, map[string]string{"resultado": "recordatorio_completado", "id": recID})
}

func (s *Server) obtenerResumenSuscripciones(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	res, err := services.ResumenSuscripciones(s.DB)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) obtenerSuscripciones(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	list, err := services.ListarSuscripciones(s.DB)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, list)
}

func (s *Server) crearSuscripcion(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	var body models.SuscripcionInput
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	sub, err := services.CrearSuscripcion(s.DB, body)
	if err != nil {
		writeErr(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	s.WsManager.Broadcast("subscriptions_updated", sub)
	writeJSON(w, http.StatusCreated, sub)
}

func (s *Server) obtenerHistorialPagos(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	limit := 100
	if raw := r.URL.Query().Get("limit"); raw != "" {
		if v, err := strconv.Atoi(raw); err == nil {
			limit = v
		}
	}
	rows, err := services.HistorialPagos(s.DB, chi.URLParam(r, "subID"), limit)
	if err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusInternalServerError, err.Error())
		}
		return
	}
	writeJSON(w, http.StatusOK, rows)
}

func (s *Server) marcarSuscripcionPagada(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	var body models.SuscripcionPagoInput
	_ = json.NewDecoder(r.Body).Decode(&body)
	res, err := services.MarcarSuscripcionPagada(
		s.DB, s.HTTPClient, s.CurrencyCache, chi.URLParam(r, "subID"),
		body.Amount, body.Currency, body.PaidDate, body.CycleDueDate, "",
	)
	if err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusConflict, err.Error())
		}
		return
	}
	if res["status"] == "paid" {
		s.WsManager.Broadcast("transactions_updated", res["transaction"])
		s.WsManager.Broadcast("subscriptions_updated", res["subscription"])
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) editarSuscripcion(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	var body models.SuscripcionInput
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	sub, err := services.ActualizarSuscripcion(s.DB, chi.URLParam(r, "subID"), body)
	if err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusUnprocessableEntity, err.Error())
		}
		return
	}
	s.WsManager.Broadcast("subscriptions_updated", sub)
	writeJSON(w, http.StatusOK, sub)
}

func (s *Server) cambiarEstadoSuscripcion(w http.ResponseWriter, r *http.Request) {
	if !s.requireAuth(w, r) {
		return
	}
	var body models.SuscripcionEstadoInput
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	sub, err := services.CambiarEstadoSuscripcion(s.DB, chi.URLParam(r, "subID"), body.Status)
	if err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusUnprocessableEntity, err.Error())
		}
		return
	}
	s.WsManager.Broadcast("subscriptions_updated", sub)
	writeJSON(w, http.StatusOK, sub)
}

func (s *Server) websocketEndpoint(w http.ResponseWriter, r *http.Request) {
	_, authed := services.CheckWebAuth(s.Settings, r)
	conn, err := websocket.Accept(w, r, &websocket.AcceptOptions{InsecureSkipVerify: true})
	if err != nil {
		return
	}
	if !authed {
		_ = conn.Close(1008, "Unauthorized")
		return
	}

	id, ch := s.WsManager.Register()
	defer s.WsManager.Unregister(id)
	defer conn.Close(websocket.StatusNormalClosure, "")

	ctx, cancel := context.WithCancel(r.Context())
	defer cancel()

	go func() {
		defer cancel()
		for {
			if _, _, err := conn.Read(ctx); err != nil {
				return
			}
		}
	}()

	for {
		select {
		case <-ctx.Done():
			return
		case msg, ok := <-ch:
			if !ok {
				return
			}
			wctx, wcancel := context.WithTimeout(ctx, 5*time.Second)
			err := conn.Write(wctx, websocket.MessageText, []byte(msg))
			wcancel()
			if err != nil {
				return
			}
		}
	}
}
