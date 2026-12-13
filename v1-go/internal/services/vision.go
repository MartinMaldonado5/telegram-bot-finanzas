package services

import (
	"bytes"
	"database/sql"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"math"
	"net/http"
	"path/filepath"
	"strings"

	"finanzas-bot/internal/config"
	"finanzas-bot/internal/models"
)

const MaxReceiptBytes = 20 * 1024 * 1024

func AnalizarReciboConIA(
	s config.Settings,
	db *sql.DB,
	httpClient *http.Client,
	cache *CurrencyCache,
	userID string,
	content []byte,
	contentType, caption, filename string,
) (map[string]any, error) {
	if len(content) == 0 {
		return nil, fmt.Errorf("El archivo recibido está vacío.")
	}
	if len(content) > MaxReceiptBytes {
		return nil, fmt.Errorf("El archivo supera el límite de 20 MB para análisis.")
	}
	if s.OpenAIAPIKey == "" || strings.HasPrefix(s.OpenAIAPIKey, "PEGA_AQUI") {
		return nil, fmt.Errorf("OPENAI_API_KEY no está configurada en .env")
	}

	mediaHash := CalcularSHA256(content)
	dupMedia, err := BuscarDuplicadoMedia(db, userID, mediaHash)
	if err != nil {
		return nil, err
	}
	hoy := config.LimaTodayStr()
	instrucciones := fmt.Sprintf(
		"Analiza este comprobante peruano, captura de pago o transferencia (Yape, Plin, BCP, Interbank, BBVA, Scotiabank, POS, boleta o ticket). Determina con precisión:\n"+
			"- tipo: 'ingreso' o 'egreso' (si dice '¡Te yapearon!' o 'Recibiste' es ingreso; si dice '¡Yapeaste!' o 'Pagaste' es egreso).\n"+
			"- monto: monto total numérico positivo.\n"+
			"- moneda: 'PEN', 'USD' o 'EUR'. Por defecto PEN.\n"+
			"- categoria: una de %v.\n"+
			"- medio_pago: una de ['Yape', 'Plin', 'Efectivo', 'Débito', 'Crédito', 'Transferencia'] (detecta si es captura morada de Yape, turquesa de Plin, voucher POS o transferencia bancaria).\n"+
			"- descripcion: comercio, persona o motivo corto y claro.\n"+
			"- fecha: formato AAAA-MM-DD (si no aparece, usa %s).\n"+
			"- confianza: 'alta', 'media' o 'baja'.", models.CategoriasPermitidas, hoy,
	)
	if strings.TrimSpace(caption) != "" {
		instrucciones += "\nNota o contexto adicional del usuario: " + strings.TrimSpace(caption)
	}

	mime := strings.ToLower(strings.TrimSpace(strings.SplitN(contentType, ";", 2)[0]))
	if mime == "" {
		mime = "image/jpeg"
	}
	b64 := base64.StdEncoding.EncodeToString(content)
	var contentItems []map[string]any
	if mime == "application/pdf" {
		fname := filepath.Base(filename)
		if fname == "" || fname == "." || !strings.HasSuffix(strings.ToLower(fname), ".pdf") {
			fname = "comprobante.pdf"
		}
		contentItems = []map[string]any{
			{"type": "input_text", "text": instrucciones + "\nAnaliza todas las páginas del PDF, incluidas las escaneadas."},
			{"type": "input_file", "filename": fname, "file_data": "data:application/pdf;base64," + b64},
		}
	} else if strings.HasPrefix(mime, "image/") {
		contentItems = []map[string]any{
			{"type": "input_text", "text": instrucciones},
			{"type": "input_image", "image_url": fmt.Sprintf("data:%s;base64,%s", mime, b64), "detail": "high"},
		}
	} else {
		return nil, fmt.Errorf("El archivo debe ser una imagen compatible o un PDF.")
	}

	reqBody := map[string]any{
		"model":     s.OpenAIVisionModel,
		"reasoning": map[string]any{"effort": "low"},
		"input":     []map[string]any{{"role": "user", "content": contentItems}},
		"text": map[string]any{
			"format": map[string]any{
				"type":   "json_schema",
				"name":   "ExtractedTransaction",
				"strict": true,
				"schema": map[string]any{
					"type": "object",
					"properties": map[string]any{
						"monto":       map[string]any{"type": "number"},
						"tipo":        map[string]any{"type": "string", "enum": []string{"ingreso", "egreso"}},
						"categoria":   map[string]any{"type": "string", "enum": models.CategoriasPermitidas},
						"medio_pago":  map[string]any{"type": "string", "enum": models.MediosPagoPermitidos},
						"descripcion": map[string]any{"type": "string"},
						"fecha":       map[string]any{"type": "string"},
						"moneda":      map[string]any{"type": "string"},
						"confianza":   map[string]any{"type": "string", "enum": []string{"alta", "media", "baja"}},
					},
					"required":             []string{"monto", "tipo", "categoria", "medio_pago", "descripcion", "fecha", "moneda", "confianza"},
					"additionalProperties": false,
				},
			},
		},
	}

	b, _ := json.Marshal(reqBody)
	url := strings.TrimRight(s.OpenAIBaseURL, "/") + "/responses"
	req, _ := http.NewRequest("POST", url, bytes.NewReader(b))
	req.Header.Set("Authorization", "Bearer "+s.OpenAIAPIKey)
	req.Header.Set("Content-Type", "application/json")
	resp, err := httpClient.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return nil, fmt.Errorf("OpenAI Vision HTTP %d", resp.StatusCode)
	}

	var respJSON struct {
		OutputText string `json:"output_text"`
		Output     []struct {
			Content []struct {
				Text string `json:"text"`
			} `json:"content"`
		} `json:"output"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&respJSON); err != nil {
		return nil, err
	}
	rawText := respJSON.OutputText
	if rawText == "" {
		for _, item := range respJSON.Output {
			for _, c := range item.Content {
				if c.Text != "" {
					rawText = c.Text
					break
				}
			}
		}
	}
	if rawText == "" {
		return nil, fmt.Errorf("Respuesta vacía de OpenAI Vision.")
	}

	var ext struct {
		Monto       float64 `json:"monto"`
		Tipo        string  `json:"tipo"`
		Categoria   string  `json:"categoria"`
		MedioPago   string  `json:"medio_pago"`
		Descripcion string  `json:"descripcion"`
		Fecha       string  `json:"fecha"`
		Moneda      string  `json:"moneda"`
		Confianza   string  `json:"confianza"`
	}
	if err := json.Unmarshal([]byte(rawText), &ext); err != nil {
		return nil, err
	}

	monOrig := strings.ToUpper(strings.TrimSpace(ext.Moneda))
	if monOrig == "" {
		monOrig = "PEN"
	}
	montoOrig := ext.Monto
	montoPEN := montoOrig
	desc := strings.TrimSpace(ext.Descripcion)
	if monOrig != "PEN" {
		tasa := ConsultarTipoCambio(httpClient, cache, monOrig, "PEN", ext.Fecha)
		montoPEN = math.Round(montoOrig*tasa*100) / 100
		desc = strings.TrimSpace(fmt.Sprintf("%s [Equiv. a %s %.2f T.C. %.4f]", desc, monOrig, montoOrig, tasa))
	}
	cat := NormalizarCategoria(ext.Categoria, ext.Tipo)
	medioPago := NormalizarMedioPago(ext.MedioPago)

	dupWarn := ""
	if dupMedia != nil {
		dupWarn = fmt.Sprintf(
			"Posible captura duplicada: ya se registró una imagen idéntica el %v por S/ %.2f (%v).",
			dupMedia["fecha"], dupMedia["monto"], dupMedia["descripcion"],
		)
	} else if dupSoft, _ := BuscarDuplicadoReciente(db, userID, montoPEN, ext.Tipo, ext.Fecha); dupSoft != nil {
		dupWarn = fmt.Sprintf(
			"Posible movimiento repetido: ya existe un %v el %v por S/ %.2f (%v).",
			dupSoft["tipo"], dupSoft["fecha"], dupSoft["monto"], dupSoft["descripcion"],
		)
	}

	return map[string]any{
		"monto":             math.Round(montoPEN*100) / 100,
		"tipo":              ext.Tipo,
		"categoria":         cat,
		"medio_pago":        medioPago,
		"descripcion":       desc,
		"fecha":             ext.Fecha,
		"moneda_original":   monOrig,
		"monto_original":    montoOrig,
		"confianza":         ext.Confianza,
		"media_hash":        mediaHash,
		"duplicate_warning": dupWarn,
	}, nil
}
