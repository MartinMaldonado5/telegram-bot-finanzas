package bot

import (
	"bytes"
	"database/sql"
	"encoding/json"
	"fmt"
	"io"
	"mime/multipart"
	"net/http"
	"strings"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/services"
)

func GuardarMensajeHistorial(db *sql.DB, userID string, chatID int64, role, text string) {
	if text == "" || userID == "" {
		return
	}
	now := config.LimaNow().Format("2006-01-02T15:04:05.000000-05:00")
	_, _ = db.Exec("INSERT INTO chat_history (user_id, chat_id, role, text, created_at) VALUES (?, ?, ?, ?, ?)", userID, chatID, role, text, now)
	_, _ = db.Exec("DELETE FROM chat_history WHERE user_id = ? AND id NOT IN (SELECT id FROM chat_history WHERE user_id = ? ORDER BY id DESC LIMIT 40)", userID, userID)
}

func obtenerHistorialReciente(db *sql.DB, userID string, limite int) []map[string]string {
	rows, err := db.Query("SELECT role, text FROM chat_history WHERE user_id = ? ORDER BY id DESC LIMIT ?", userID, limite)
	if err != nil {
		return nil
	}
	defer rows.Close()
	var list []map[string]string
	for rows.Next() {
		var r, t string
		if rows.Scan(&r, &t) == nil {
			list = append(list, map[string]string{"role": r, "text": t})
		}
	}
	for i, j := 0, len(list)-1; i < j; i, j = i+1, j-1 {
		list[i], list[j] = list[j], list[i]
	}
	return list
}

func TranscribirAudioOpenAI(s config.Settings, client *http.Client, audioBytes []byte, mimeType string) (string, error) {
	if s.OpenAIAPIKey == "" || strings.HasPrefix(s.OpenAIAPIKey, "PEGA_AQUI") {
		return "", fmt.Errorf("Falta OPENAI_API_KEY válida en .env")
	}
	ext := "mp3"
	if strings.Contains(mimeType, "ogg") {
		ext = "ogg"
	}
	var body bytes.Buffer
	mw := multipart.NewWriter(&body)
	_ = mw.WriteField("model", s.OpenAITranscribeModel)
	_ = mw.WriteField("language", "es")
	fw, _ := mw.CreateFormFile("file", "voice."+ext)
	_, _ = fw.Write(audioBytes)
	_ = mw.Close()

	url := strings.TrimRight(s.OpenAIBaseURL, "/") + "/audio/transcriptions"
	req, _ := http.NewRequest("POST", url, &body)
	req.Header.Set("Authorization", "Bearer "+s.OpenAIAPIKey)
	req.Header.Set("Content-Type", mw.FormDataContentType())
	resp, err := client.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return "", fmt.Errorf("OpenAI Transcriptions HTTP %d", resp.StatusCode)
	}
	var out struct {
		Text string `json:"text"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		return "", err
	}
	return strings.TrimSpace(out.Text), nil
}

func construirSystemPrompt(displayName string) string {
	hoy := config.LimaNow()
	dias := []string{"Domingo", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado"}
	diaNombre := dias[hoy.Weekday()]
	if strings.TrimSpace(displayName) == "" {
		displayName = "Usuario"
	}
	return fmt.Sprintf(
		"Eres MistikitoBot, el asistente financiero personal de %s en Telegram, adaptado al 100%% a la realidad peruana.\nFecha actual en Lima (UTC-5): %s %s.\n\nCONTEXTO PERUANO QUE ENTIENDES AL INSTANTE:\n- Medios de pago: Yape ('yapeé', 'me yapearon'), Plin ('plineé', 'me plinearon'), Efectivo, Débito, Crédito (tarjeta, cuotas sin intereses, CMR/BCP/Interbank/BBVA/Scotiabank), Transferencia.\n- Gastos cotidianos: menú del día -> Comida; bodega/Tambo/Mass/mercado -> Mercado; combi/corredor/Metropolitano/tren/inDrive/Uber/pasaje -> Transporte; Luz del Sur/Pluz/Enel/Sedapal/Cálidda/Win/Entel/Bitel/Claro/Movistar -> Servicios; botica/InkaFarma/Mifarma -> Salud; pollería/chelas/pichanga/tono/amigos -> Salidas; cachuelo/grati/CTS/reembolso -> Extras; junta/pandero/alcancía -> Ahorro.\n\nREGLAS PRINCIPALES:\n1. Responde directo, claro, cercano y conciso en español peruano.\n2. Para gastos, compras o ingresos llama a `proponer_transaccion` indicando siempre `medio_pago` inferido del mensaje (si dice yapeé -> Yape, plineé -> Plin, tarjeta -> Crédito/Débito, sino Efectivo).\n3. `proponer_transaccion` crea vista previa con botones; NO digas que ya quedó guardado definitivamente.\n4. Si el usuario pagó una cuenta compartida ('chanchita', 'dividir cuenta entre amigos', 'pagué 180 con Carlos y Ana'), llama a `proponer_chanchita`.\n5. Deudas -> `registrar_deuda` / `listar_deudas`. Si alguien abona o paga parte de una deuda ('Carlos me yapeó 25 de lo que debía') -> `registrar_abono_deuda`.\n6. Presupuestos/topes -> `definir_presupuesto` / `consultar_presupuestos`. Gasto hormiga / quincena -> `consultar_gasto_hormiga`.\n7. Metas de ahorro y Juntas (panderos) -> `consultar_metas_juntas` / `aportar_meta_junta`. Tarjetas y cuotas -> `consultar_tarjetas`. Reparto de gratificación/CTS -> `planificar_grati`.\n8. Recordatorios -> `registrar_recordatorio` / `listar_recordatorios`. Suscripciones -> `proponer_suscripcion` / `consultar_suscripciones` / `resumen_gasto_suscripciones` / `actualizar_estado_suscripcion` / `confirmar_pago_suscripcion`.",
		displayName, diaNombre, hoy.Format("2006-01-02"),
	)
}

func EjecutarAgenteTexto(
	s config.Settings,
	db *sql.DB,
	httpClient *http.Client,
	cache *services.CurrencyCache,
	wsManager *services.WsManager,
	user services.UserRecord,
	chatID int64,
	textoUsuario, sourceMessageID string,
) (string, []map[string]any, bool, error) {
	if s.OpenAIAPIKey == "" || strings.HasPrefix(s.OpenAIAPIKey, "PEGA_AQUI") {
		return "", nil, false, fmt.Errorf("Falta OPENAI_API_KEY válida en .env")
	}

	messages := []any{map[string]any{"role": "system", "content": construirSystemPrompt(user.DisplayName)}}
	for _, h := range obtenerHistorialReciente(db, user.ID, 8) {
		messages = append(messages, map[string]any{"role": h["role"], "content": h["text"]})
	}
	messages = append(messages, map[string]any{"role": "user", "content": textoUsuario})

	tools := OpenAIToolDefinitions()
	url := strings.TrimRight(s.OpenAIBaseURL, "/") + "/chat/completions"

	ctx := &ToolContext{
		Settings:        s,
		DB:              db,
		HTTPClient:      httpClient,
		CurrencyCache:   cache,
		WsManager:       wsManager,
		UserID:          user.ID,
		UserDisplayName: user.DisplayName,
		ChatID:          chatID,
		SourceMessageID: sourceMessageID,
	}
	executed := map[string]bool{}
	finalText := ""

	for step := 0; step < 5; step++ {
		reqBody, _ := json.Marshal(map[string]any{
			"model":       s.OpenAIModel,
			"temperature": 0.2,
			"messages":    messages,
			"tools":       tools,
		})
		req, _ := http.NewRequest("POST", url, bytes.NewReader(reqBody))
		req.Header.Set("Authorization", "Bearer "+s.OpenAIAPIKey)
		req.Header.Set("Content-Type", "application/json")
		resp, err := httpClient.Do(req)
		if err != nil {
			return "", nil, false, err
		}
		rawResp, _ := io.ReadAll(resp.Body)
		_ = resp.Body.Close()
		if resp.StatusCode < 200 || resp.StatusCode >= 300 {
			return "", nil, false, fmt.Errorf("OpenAI HTTP %d", resp.StatusCode)
		}

		var parsed struct {
			Choices []struct {
				Message map[string]any `json:"message"`
			} `json:"choices"`
		}
		if err := json.Unmarshal(rawResp, &parsed); err != nil || len(parsed.Choices) == 0 {
			return "", nil, false, fmt.Errorf("respuesta inválida de OpenAI")
		}
		msg := parsed.Choices[0].Message
		messages = append(messages, msg)

		rawTCs, _ := msg["tool_calls"].([]any)
		if len(rawTCs) == 0 {
			finalText, _ = msg["content"].(string)
			finalText = strings.TrimSpace(finalText)
			break
		}

		draftsBefore := len(ctx.Drafts)
		for _, tcAny := range rawTCs {
			tc, _ := tcAny.(map[string]any)
			fn, _ := tc["function"].(map[string]any)
			name, _ := fn["name"].(string)
			callID, _ := tc["id"].(string)
			if callID == "" {
				callID = name
			}
			argsRaw, _ := fn["arguments"].(string)
			var args map[string]any
			if err := json.Unmarshal([]byte(argsRaw), &args); err != nil {
				args = map[string]any{}
			}

			if name == "proponer_transaccion" || name == "proponer_suscripcion" || name == "confirmar_pago_suscripcion" || name == "actualizar_estado_suscripcion" {
				normBytes, _ := json.Marshal(args)
				key := name + ":" + string(normBytes)
				if executed[key] {
					messages = append(messages, map[string]any{
						"role": "tool", "tool_call_id": callID,
						"content": "La misma acción ya se procesó en este mensaje y no se repitió.",
					})
					continue
				}
				executed[key] = true
			}

			result := ExecuteTool(name, args, ctx)
			messages = append(messages, map[string]any{
				"role": "tool", "tool_call_id": callID, "content": result,
			})
		}

		if len(ctx.Drafts) > draftsBefore || ctx.ConfirmationRequested {
			if len(ctx.Drafts) > 0 {
				finalText = "Preparé una vista previa para confirmar."
			}
			break
		}
		if len(ctx.DirectActionResults) > 0 {
			finalText = strings.Join(ctx.DirectActionResults, "\n")
			break
		}
	}

	if finalText == "" && len(ctx.Drafts) == 0 && !ctx.SuppressReply {
		finalText = "No logré completar la consulta en el límite de pasos."
	}
	return finalText, ctx.Drafts, ctx.SuppressReply, nil
}
