package models

import (
	"fmt"
	"strings"
	"time"
)

var CategoriasPermitidas = []string{
	"Comida",
	"Transporte",
	"Sueldo",
	"Hogar",
	"Entretenimiento",
	"Otros",
}

func ParseISODate(raw string) (time.Time, error) {
	trimmed := strings.TrimSpace(raw)
	if len(trimmed) != 10 {
		return time.Time{}, fmt.Errorf("La fecha debe tener formato YYYY-MM-DD.")
	}
	t, err := time.Parse("2006-01-02", trimmed)
	if err != nil {
		return time.Time{}, fmt.Errorf("La fecha debe tener formato YYYY-MM-DD.")
	}
	return t, nil
}

type TransactionInput struct {
	Monto       float64 `json:"monto"`
	Tipo        string  `json:"tipo"`
	Categoria   string  `json:"categoria"`
	Descripcion string  `json:"descripcion"`
	Fecha       string  `json:"fecha"`
	Moneda      string  `json:"moneda"`
}

func (t TransactionInput) Validate() error {
	if t.Monto <= 0 {
		return fmt.Errorf("El monto debe ser positivo.")
	}
	if len(strings.TrimSpace(t.Tipo)) == 0 || len(t.Tipo) > 20 {
		return fmt.Errorf("Tipo de transacción inválido.")
	}
	if len(strings.TrimSpace(t.Categoria)) == 0 || len(t.Categoria) > 40 {
		return fmt.Errorf("Categoría inválida.")
	}
	if len([]rune(t.Descripcion)) > 500 {
		return fmt.Errorf("La descripción no puede superar 500 caracteres.")
	}
	if strings.TrimSpace(t.Fecha) != "" {
		if _, err := ParseISODate(t.Fecha); err != nil {
			return err
		}
	}
	if len(strings.TrimSpace(t.Moneda)) > 10 {
		return fmt.Errorf("Código de moneda inválido.")
	}
	return nil
}

type TransactionResponse struct {
	ID            string  `json:"id"`
	Monto         float64 `json:"monto"`
	Tipo          string  `json:"tipo"`
	Categoria     string  `json:"categoria"`
	Descripcion   string  `json:"descripcion"`
	Fecha         string  `json:"fecha"`
	FechaRegistro string  `json:"fecha_registro"`
	Moneda        string  `json:"moneda"`
}

type DeudaInput struct {
	Persona     string  `json:"persona"`
	Monto       float64 `json:"monto"`
	Tipo        string  `json:"tipo"`
	Descripcion string  `json:"descripcion"`
}

func (d DeudaInput) Validate() error {
	p := strings.TrimSpace(d.Persona)
	if p == "" || len([]rune(p)) > 120 {
		return fmt.Errorf("Persona inválida.")
	}
	if d.Monto <= 0 {
		return fmt.Errorf("El monto debe ser positivo.")
	}
	if d.Tipo != "debo" && d.Tipo != "me_deben" {
		return fmt.Errorf("Tipo de deuda debe ser 'debo' o 'me_deben'.")
	}
	if len([]rune(d.Descripcion)) > 500 {
		return fmt.Errorf("La descripción supera 500 caracteres.")
	}
	return nil
}

type RecordatorioInput struct {
	Titulo      string `json:"titulo"`
	Fecha       string `json:"fecha"`
	Descripcion string `json:"descripcion"`
}

func (r RecordatorioInput) Validate() error {
	t := strings.TrimSpace(r.Titulo)
	if t == "" || len([]rune(t)) > 160 {
		return fmt.Errorf("Título inválido.")
	}
	if _, err := ParseISODate(r.Fecha); err != nil {
		return err
	}
	if len([]rune(r.Descripcion)) > 500 {
		return fmt.Errorf("La descripción supera 500 caracteres.")
	}
	return nil
}

type SuscripcionInput struct {
	ServiceName        string  `json:"service_name"`
	PlanName           string  `json:"plan_name"`
	Amount             float64 `json:"amount"`
	Currency           string  `json:"currency"`
	BillingInterval    int     `json:"billing_interval"`
	BillingUnit        string  `json:"billing_unit"`
	NextDue            string  `json:"next_due"`
	StartDate          string  `json:"start_date"`
	Category           string  `json:"category"`
	ReminderDaysBefore *int    `json:"reminder_days_before"`
	Notes              string  `json:"notes"`
}

type SuscripcionEstadoInput struct {
	Status string `json:"status"`
}

type SuscripcionPagoInput struct {
	Amount       *float64 `json:"amount"`
	Currency     *string  `json:"currency"`
	PaidDate     *string  `json:"paid_date"`
	CycleDueDate *string  `json:"cycle_due_date"`
}
