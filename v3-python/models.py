from datetime import date
from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator

CATEGORIAS_PERMITIDAS = [
    "Comida",
    "Transporte",
    "Sueldo",
    "Hogar",
    "Entretenimiento",
    "Otros",
]


def _validate_iso_date(value: Optional[str], required: bool = False) -> Optional[str]:
    if value is None or not str(value).strip():
        if required:
            raise ValueError("La fecha es obligatoria y debe tener formato YYYY-MM-DD.")
        return None
    cleaned = str(value).strip()
    try:
        date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError("La fecha debe tener formato YYYY-MM-DD.") from exc
    return cleaned


class Transaction(BaseModel):
    monto: float = Field(..., gt=0, description="El monto de la transacción")
    tipo: str = Field(..., min_length=1, max_length=20, description="Tipo: 'ingreso' o 'egreso'")
    categoria: str = Field(..., min_length=1, max_length=40, description="Categoría (ej: Comida, Sueldo, etc.)")
    descripcion: Optional[str] = Field("", max_length=500, description="Descripción opcional")
    fecha: Optional[str] = Field(None, description="Fecha (AAAA-MM-DD)")
    moneda: Optional[str] = Field("PEN", max_length=10, description="Moneda de transacción")

    @field_validator("fecha")
    @classmethod
    def check_fecha(cls, value: Optional[str]) -> Optional[str]:
        return _validate_iso_date(value, required=False)


class TransactionResponse(Transaction):
    id: str
    fecha_registro: str


class ExtractedTransaction(BaseModel):
    """Salida estructurada de OpenAI Vision / texto para recibos o transferencias."""

    monto: float = Field(..., gt=0)
    tipo: Literal["ingreso", "egreso"]
    categoria: Literal["Comida", "Transporte", "Sueldo", "Hogar", "Entretenimiento", "Otros"]
    descripcion: str
    fecha: str
    moneda: str = "PEN"
    confianza: Literal["alta", "media", "baja"] = "alta"


class Deuda(BaseModel):
    persona: str = Field(..., min_length=1, max_length=120)
    monto: float = Field(..., gt=0)
    tipo: Literal["debo", "me_deben"]
    descripcion: Optional[str] = Field("", max_length=500)


class Recordatorio(BaseModel):
    titulo: str = Field(..., min_length=1, max_length=160)
    fecha: str
    descripcion: Optional[str] = Field("", max_length=500)

    @field_validator("fecha")
    @classmethod
    def check_fecha(cls, value: str) -> str:
        validated = _validate_iso_date(value, required=True)
        assert validated is not None
        return validated


class SuscripcionInput(BaseModel):
    service_name: str = Field(..., min_length=1, max_length=80)
    plan_name: str = Field("", max_length=80)
    amount: float = Field(..., gt=0)
    currency: Literal["PEN", "USD", "EUR"] = "PEN"
    billing_interval: int = Field(1, ge=1, le=52)
    billing_unit: Literal["week", "month", "year"] = "month"
    next_due: date
    start_date: Optional[date] = None
    category: str = Field("Entretenimiento", max_length=40)
    reminder_days_before: int = Field(3, ge=0, le=30)
    notes: str = Field("", max_length=500)


class SuscripcionEstado(BaseModel):
    status: Literal["active", "paused", "cancelled"]


class SuscripcionPagoInput(BaseModel):
    amount: Optional[float] = Field(None, gt=0)
    currency: Optional[Literal["PEN", "USD", "EUR"]] = None
    paid_date: Optional[date] = None
    cycle_due_date: Optional[date] = None
