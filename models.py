from typing import Optional
from pydantic import BaseModel, Field

# Modelo de datos para las transacciones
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

# Modelo de salida estructurada de Gemini para recibos escaneados
class ExtractedTransaction(BaseModel):
    monto: float
    tipo: str
    categoria: str
    descripcion: str
    fecha: str
