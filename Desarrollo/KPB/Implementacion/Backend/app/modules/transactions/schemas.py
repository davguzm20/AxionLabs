"""Modelos Pydantic (Schemas) para el módulo de Transacciones (CU02 - Texto y CU04 - Foto/OCR).

Define los contratos de entrada y salida respetando las convenciones de KPB-Specs:
- Montos financieros formateados como string con dos decimales ("15.00").
- Identificadores en formato UUID.
- Fechas ISO (YYYY-MM-DD) y tiempos UTC ISO 8601.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.modules.alerts.schemas import AlertOut


# =============================================================================
# Schemas compartidos y de CU02 (Texto libre)
# =============================================================================

class TextTransactionRequest(BaseModel):
    """Payload para registrar una transacción a partir de texto libre."""

    model_config = ConfigDict(extra="ignore")

    text: str = Field(
        min_length=1,
        max_length=500,
        description="Texto libre en lenguaje natural (ej: 'Gasté 15 soles en el menú').",
    )
    wallet_id: uuid.UUID | None = Field(
        default=None,
        description="ID del monedero donde se aplicará la transacción (opcional, usa el predeterminado si es null).",
    )
    client_timezone: str = Field(
        default="America/Lima",
        description="Zona horaria para resolver fechas relativas como 'hoy' o 'ayer'.",
    )


class ConfirmedTransactionRequest(BaseModel):
    """Borrador confirmado por el usuario en el chat."""

    model_config = ConfigDict(extra="ignore")

    type: Literal["income", "expense"]
    amount: str
    currency: Literal["PEN", "USD"]
    concept: str = Field(min_length=1, max_length=200)
    occurred_at: AwareDatetime
    wallet_id: uuid.UUID
    category_id: uuid.UUID | None = None
    source: Literal["text"] = "text"
    category_source: Literal["suggested", "manual"] | None = None


class TransactionCorrectionRequest(BaseModel):
    """Payload para corregir categoría o concepto de una transacción ya registrada."""

    model_config = ConfigDict(extra="ignore")

    category_id: uuid.UUID | None = Field(
        default=None,
        description="Nuevo ID de categoría asignada a la transacción.",
    )
    concept: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="Nuevo concepto o descripción de la transacción.",
    )


class CategoryInfo(BaseModel):
    """Información simplificada de la categoría para la tarjeta de confirmación."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    icon: str | None = "tag"


class TransactionOut(BaseModel):
    """Detalle completo de la transacción registrada."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str  # "EXPENSE" o "INCOME"
    amount: str  # String decimal exacto: "15.00"
    currency: str  # "PEN" o "USD"
    concept: str | None
    merchant: str | None = None
    transaction_date: str  # "YYYY-MM-DD"
    wallet_id: uuid.UUID
    category: CategoryInfo | None
    source: str = "TEXT"
    needs_review: bool = False
    created_at: str


class TransactionPageMeta(BaseModel):
    page: int
    page_size: int
    total: int
    pages: int


class TransactionHistoryList(BaseModel):
    data: list[TransactionOut]
    meta: TransactionPageMeta


class CurrencySummary(BaseModel):
    currency: str
    income: str
    expense: str
    net: str


class TransactionHistorySummary(BaseModel):
    date_from: str
    date_to: str
    count: int
    by_currency: list[CurrencySummary]


class TextTransactionResponse(BaseModel):
    """Respuesta HTTP 201 devuelta al registrar una transacción por texto."""

    transaction: TransactionOut
    wallet_balance: str  # Nuevo saldo del monedero (puede ser negativo: "-15.00")
    alerts: list[AlertOut] = Field(default_factory=list, description="Alertas emitidas si cruza presupuestos")
    message: str  # Mensaje amigable de confirmación para el chat


# =============================================================================
# Schemas para CU04 (Registro de Transacción por Foto / OCR)
# =============================================================================

class ExtractedReceiptData(BaseModel):
    """Datos extraídos del comprobante físico por la IA de visión."""

    type: str = "EXPENSE"
    amount: str | None = Field(default=None, description="Monto total detectado en formato decimal")
    currency: str | None = Field(default="PEN", description="PEN o USD")
    concept: str | None = Field(default=None, description="Concepto o descripción breve")
    merchant: str | None = Field(default=None, description="Nombre del comercio o emisor")
    ruc: str | None = Field(default=None, description="RUC del emisor si fue identificado (11 dígitos)")
    transaction_date: str | None = Field(default=None, description="Fecha de emisión YYYY-MM-DD")
    category: CategoryInfo | None = Field(default=None, description="Categoría tentativa asignada")


class TextPreviewResponse(BaseModel):
    """Vista previa de texto: se confirma después mediante POST /transactions."""

    preview_id: uuid.UUID
    wallet_id: uuid.UUID
    extracted: ExtractedReceiptData
    confidence: float
    requires_confirmation: bool = True


class ReceiptPreviewResponse(BaseModel):
    """Respuesta HTTP 200 con la vista previa del comprobante extraído (Paso 1)."""

    preview_id: uuid.UUID = Field(description="Identificador temporal de la vista previa (TTL 10 min)")
    ocr_text: str | None = Field(default=None, description="Texto plano extraído de la imagen para referencia")
    extracted: ExtractedReceiptData = Field(description="Campos desglosados del comprobante")
    confidence: float = Field(default=0.85, description="Nivel de confianza de la extracción entre 0 y 1")
    requires_confirmation: bool = Field(default=True, description="Indica que requiere confirmación explícita")


class ReceiptConfirmRequest(BaseModel):
    """Payload enviado por el usuario para confirmar y guardar la transacción por foto (Paso 2)."""

    model_config = ConfigDict(extra="ignore")

    preview_id: uuid.UUID = Field(description="ID de la vista previa temporal obtenido en el Paso 1")
    type: str = Field(default="EXPENSE", description="Tipo de movimiento (EXPENSE o INCOME)")
    amount: str = Field(description="Monto final verificado o corregido por el usuario (ej: '12.34')")
    currency: str = Field(default="PEN", description="Moneda de la transacción (PEN o USD)")
    concept: str = Field(min_length=1, max_length=200, description="Concepto del gasto")
    merchant: str | None = Field(default=None, description="Nombre del comercio")
    ruc: str | None = Field(default=None, description="RUC del emisor si corresponde")
    transaction_date: str = Field(description="Fecha de la transacción en formato YYYY-MM-DD")
    category_id: uuid.UUID | None = Field(default=None, description="ID de categoría; no aplica a ingresos")
    wallet_id: uuid.UUID = Field(description="ID del monedero al que se aplicará el cargo")


class VoicePreviewResponse(BaseModel):
    """Respuesta HTTP 200 con la vista previa de una nota de voz (CU03, Paso 1)."""

    preview_id: uuid.UUID = Field(description="Identificador temporal de la vista previa (TTL 10 min)")
    transcript: str = Field(description="Texto transcrito; se muestra siempre antes de guardar")
    wallet_id: uuid.UUID = Field(description="Monedero sugerido para la confirmación")
    extracted: ExtractedReceiptData = Field(description="Campos extraídos de la transcripción")
    confidence: float = Field(description="Confianza de la extracción entre 0 y 1")
    requires_confirmation: bool = True


class VoiceConfirmRequest(BaseModel):
    """Datos revisados por el usuario para guardar la nota de voz (CU03, Paso 2)."""

    model_config = ConfigDict(extra="ignore")

    preview_id: uuid.UUID
    type: Literal["EXPENSE", "INCOME"]
    amount: str
    currency: Literal["PEN", "USD"]
    concept: str = Field(min_length=1, max_length=200)
    merchant: str | None = None
    ruc: str | None = None
    transaction_date: date
    category_id: uuid.UUID | None = None
    wallet_id: uuid.UUID


# =============================================================================
# Schemas de consulta paginada y resumen de totales
# =============================================================================

class PaginationMeta(BaseModel):
    """Metadatos de paginación para listados."""

    page: int
    page_size: int
    total: int
    pages: int


class TransactionListResponse(BaseModel):
    """Respuesta HTTP 200 de GET /transactions con historial paginado."""

    data: list[TransactionOut]
    meta: PaginationMeta


class CurrencySummary(BaseModel):
    """Totales de ingresos, egresos y saldo neto en una moneda específica."""

    currency: str
    income: str
    expense: str
    net: str


class TransactionSummaryResponse(BaseModel):
    """Respuesta HTTP 200 de GET /transactions/summary con totales por moneda."""

    date_from: str | None = None
    date_to: str | None = None
    count: int
    by_currency: list[CurrencySummary]
