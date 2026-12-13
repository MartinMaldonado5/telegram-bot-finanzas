package handlers

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"

	"finanzas-bot/internal/models"
	"finanzas-bot/internal/services"
	"github.com/go-chi/chi/v5"
)

func (s *Server) resetUserData(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	var body struct {
		Password    string `json:"password"`
		ConfirmText string `json:"confirm_text"`
		ClearBotMsg bool   `json:"clear_bot_messages"`
	}
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	if !strings.EqualFold(strings.TrimSpace(body.ConfirmText), "REINICIAR") {
		writeErr(w, http.StatusUnprocessableEntity, "Debes escribir la palabra REINICIAR para confirmar.")
		return
	}
	if _, err := services.AuthenticateUser(s.DB, user.Email, body.Password); err != nil {
		writeErr(w, http.StatusUnauthorized, "La contraseña ingresada es incorrecta.")
		return
	}
	var recentIDs []int64
	if body.ClearBotMsg && user.TelegramChatID != nil && *user.TelegramChatID != 0 {
		recentIDs = services.GetRecentTelegramBotMessages(s.DB, user.ID, *user.TelegramChatID)
	}
	if err := services.ResetUserData(s.DB, user.ID); err != nil {
		writeErr(w, http.StatusInternalServerError, "No se pudieron reiniciar tus datos.")
		return
	}
	if body.ClearBotMsg && user.TelegramChatID != nil && *user.TelegramChatID != 0 {
		chatID := *user.TelegramChatID
		ids := recentIDs
		go func() {
			n := services.BorrarMensajesTelegramRecientes(s.Settings, s.HTTPClient, chatID, ids)
			msg := fmt.Sprintf("🧹 *Datos reiniciados desde la web*\nTodos tus movimientos, deudas, topes, metas, tarjetas e historial de IA fueron borrados.\n• Mensajes recientes del bot limpiados: *%d*\n• Tu cuenta y vinculación siguen activas.", n)
			services.EnviarAvisoDespedidaTelegram(s.Settings, s.HTTPClient, chatID, msg)
		}()
	}
	s.WsManager.BroadcastToUser(user.ID, "transactions_updated", map[string]any{"reset": true})
	writeJSON(w, http.StatusOK, map[string]any{"ok": true, "resultado": "datos_reiniciados"})
}

func (s *Server) deleteUserAccount(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	var body struct {
		Password    string `json:"password"`
		ConfirmText string `json:"confirm_text"`
	}
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	if !strings.EqualFold(strings.TrimSpace(body.ConfirmText), "ELIMINAR") {
		writeErr(w, http.StatusUnprocessableEntity, "Debes escribir la palabra ELIMINAR para confirmar.")
		return
	}
	if _, err := services.AuthenticateUser(s.DB, user.Email, body.Password); err != nil {
		writeErr(w, http.StatusUnauthorized, "La contraseña ingresada es incorrecta.")
		return
	}
	chatIDPtr, recentIDs, err := services.DeleteUserAccount(s.DB, user.ID)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "No se pudo eliminar tu cuenta.")
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "account_deleted", map[string]any{"deleted": true})
	http.SetCookie(w, &http.Cookie{
		Name: services.SessionCookieName, Value: "", Path: "/", MaxAge: -1, HttpOnly: true, SameSite: http.SameSiteLaxMode,
	})
	if chatIDPtr != nil && *chatIDPtr != 0 {
		chatID := *chatIDPtr
		ids := recentIDs
		go func() {
			n := services.BorrarMensajesTelegramRecientes(s.Settings, s.HTTPClient, chatID, ids)
			msg := fmt.Sprintf("🗑️ *Cuenta y datos eliminados definitivamente*\n• Se borró el 100%% de tu información en el servidor.\n• Se eliminaron *%d* mensajes recientes del bot (< 48h).\n\nℹ️ Por seguridad de Telegram, para borrar mensajes antiguos (> 48h) o tus propios mensajes toca *⋮ → Vaciar historial* (o *Eliminar chat*) aquí en Telegram.", n)
			services.EnviarAvisoDespedidaTelegram(s.Settings, s.HTTPClient, chatID, msg)
		}()
	}
	writeJSON(w, http.StatusOK, map[string]any{"ok": true, "resultado": "cuenta_eliminada"})
}

func (s *Server) obtenerInsightsPeru(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	scope := r.URL.Query().Get("scope")
	if scope == "" {
		scope = "this_month"
	}
	res, err := services.ObtenerInsightsPeru(s.DB, user.ID, scope)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) abonarDeuda(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	debtID := chi.URLParam(r, "debtID")
	var in models.DeudaAbonoInput
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	res, err := services.RegistrarAbonoDeuda(s.DB, user.ID, debtID, in)
	if err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusUnprocessableEntity, err.Error())
		}
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "debts_updated", res)
	if txObj, ok := res["transaction"]; ok {
		s.WsManager.BroadcastToUser(user.ID, "transactions_updated", txObj)
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) listarAbonosDeuda(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	rows, err := services.ListarAbonosDeuda(s.DB, user.ID, chi.URLParam(r, "debtID"))
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, rows)
}

func (s *Server) crearChanchita(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	var in models.ChanchitaInput
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	res, err := services.CrearChanchita(s.DB, user.ID, in)
	if err != nil {
		writeErr(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "debts_updated", res)
	if txObj, ok := res["transaction"]; ok {
		s.WsManager.BroadcastToUser(user.ID, "transactions_updated", txObj)
	}
	writeJSON(w, http.StatusCreated, res)
}

func (s *Server) listarPresupuestos(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	rows, err := services.ListarPresupuestosConUso(s.DB, user.ID)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, rows)
}

func (s *Server) guardarPresupuesto(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	var in models.PresupuestoInput
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	res, err := services.GuardarPresupuesto(s.DB, user.ID, in)
	if err != nil {
		writeErr(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "budgets_updated", res)
	writeJSON(w, http.StatusCreated, res)
}

func (s *Server) eliminarPresupuesto(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	if err := services.EliminarPresupuesto(s.DB, user.ID, chi.URLParam(r, "budgetID")); err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusInternalServerError, err.Error())
		}
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "budgets_updated", map[string]string{"deleted_id": chi.URLParam(r, "budgetID")})
	writeJSON(w, http.StatusOK, map[string]bool{"ok": true})
}

func (s *Server) listarMetas(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	rows, err := services.ListarMetasYJuntas(s.DB, user.ID)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, rows)
}

func (s *Server) crearMeta(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	var in models.MetaAhorroInput
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	res, err := services.CrearMetaOJunta(s.DB, user.ID, in)
	if err != nil {
		writeErr(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "goals_updated", res)
	writeJSON(w, http.StatusCreated, res)
}

func (s *Server) aportarMeta(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	var in models.MetaAporteInput
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	res, err := services.AportarMetaOJunta(s.DB, user.ID, chi.URLParam(r, "goalID"), in)
	if err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusUnprocessableEntity, err.Error())
		}
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "goals_updated", res)
	if txObj, ok := res["transaction"]; ok {
		s.WsManager.BroadcastToUser(user.ID, "transactions_updated", txObj)
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) eliminarMeta(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	if err := services.EliminarMetaOJunta(s.DB, user.ID, chi.URLParam(r, "goalID")); err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusInternalServerError, err.Error())
		}
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "goals_updated", map[string]string{"deleted_id": chi.URLParam(r, "goalID")})
	writeJSON(w, http.StatusOK, map[string]bool{"ok": true})
}

func (s *Server) listarTarjetas(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	res, err := services.ListarTarjetasConCuotas(s.DB, user.ID)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, err.Error())
		return
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) crearTarjeta(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	var in models.TarjetaCreditoInput
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	res, err := services.CrearTarjetaCredito(s.DB, user.ID, in)
	if err != nil {
		writeErr(w, http.StatusUnprocessableEntity, err.Error())
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "cards_updated", res)
	writeJSON(w, http.StatusCreated, res)
}

func (s *Server) eliminarTarjeta(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	if err := services.EliminarTarjetaCredito(s.DB, user.ID, chi.URLParam(r, "cardID")); err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusInternalServerError, err.Error())
		}
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "cards_updated", map[string]string{"deleted_id": chi.URLParam(r, "cardID")})
	writeJSON(w, http.StatusOK, map[string]bool{"ok": true})
}

func (s *Server) agregarCuotaTarjeta(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	var in models.CuotaTarjetaInput
	if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
		writeErr(w, http.StatusUnprocessableEntity, "JSON inválido.")
		return
	}
	res, err := services.AgregarCuotaTarjeta(s.DB, user.ID, chi.URLParam(r, "cardID"), in)
	if err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusUnprocessableEntity, err.Error())
		}
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "cards_updated", res)
	writeJSON(w, http.StatusCreated, res)
}

func (s *Server) pagarCuotaTarjeta(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	var in models.PagarCuotaTarjetaInput
	_ = json.NewDecoder(r.Body).Decode(&in)
	res, err := services.PagarCuotaTarjeta(s.DB, s.HTTPClient, s.CurrencyCache, user.ID, chi.URLParam(r, "instID"), in)
	if err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusUnprocessableEntity, err.Error())
		}
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "cards_updated", res)
	if txObj, ok := res["transaction"]; ok {
		s.WsManager.BroadcastToUser(user.ID, "transactions_updated", txObj)
	}
	writeJSON(w, http.StatusOK, res)
}

func (s *Server) eliminarCuotaTarjeta(w http.ResponseWriter, r *http.Request) {
	user, ok := s.requireUser(w, r)
	if !ok {
		return
	}
	if err := services.EliminarCuotaTarjeta(s.DB, user.ID, chi.URLParam(r, "instID")); err != nil {
		if errors.Is(err, services.ErrNotFound) {
			writeErr(w, http.StatusNotFound, err.Error())
		} else {
			writeErr(w, http.StatusInternalServerError, err.Error())
		}
		return
	}
	s.WsManager.BroadcastToUser(user.ID, "cards_updated", map[string]string{"deleted_id": chi.URLParam(r, "instID")})
	writeJSON(w, http.StatusOK, map[string]bool{"ok": true})
}
