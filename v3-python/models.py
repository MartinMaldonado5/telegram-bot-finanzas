from typing import Literal, Optional
from pydantic import BaseModel, Field

CATEGORIAS_PERMITIDAS = [
    "Comida",
    "Transporte",
    "Sueldo",
    "Hogar",
    "Entretenimiento",
    "Otros",
]


class Transaction(BaseModel):
    monto: float = Field(..., gt=0, description="El monto de la transacción")
    tipo: str = Field(..., description="Tipo: 'ingreso' o 'egreso'")
    categoria: str = Field(..., description="Categoría (ej: Comida, Sueldo, etc.)")
    descripcion: Optional[str] = Field("", description="Descripción opcional")
    fecha: Optional[str] = Field(None, description="Fecha (AAAA-MM-DD)")
    moneda: Optional[str] = Field("PEN", description="Moneda de transacción")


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
    persona: str
    monto: float = Field(..., gt=0)
    tipo: Literal["debo", "me_deben"]
    descripcion: Optional[str] = ""


class Recordatorio(BaseModel):
    titulo: str
    fecha: str
    descripcion: Optional[str] = ""
