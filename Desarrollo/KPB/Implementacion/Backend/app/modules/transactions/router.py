"""Controlador FastAPI (Router) para el módulo de Transacciones (CU02, CU03 y CU04).

Rutas expuestas:
- POST /api/v1/transactions: Persiste un borrador de transacción ya confirmado.
- POST /api/v1/transactions/text: Registra una transacción procesando texto libre con IA (CU02).
- POST /api/v1/transactions/voice: Transcribe una nota de voz y genera vista previa (CU03 - Paso 1).
- POST /api/v1/transactions/voice/confirm: Guarda la nota de voz revisada (CU03 - Paso 2).
- POST /api/v1/transactions/receipt: Escanea comprobante y genera vista previa temporal (CU04 - Paso 1).
- GET /api/v1/transactions: Lista transacciones paginadas con filtros.
- GET /api/v1/transactions/summary: Resumen de totales agrupados por moneda.
- PATCH /api/v1/transactions/{transaction_id}: Corrige concepto o categoría de una transacción.
- GET /api/v1/transactions/{transaction_id}: Consulta una transacción específica.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.database import get_db
from app.integrations.redis.notifications import NotificationBus, get_notification_bus
from app.integrations.redis.previews import (
    ReceiptPreviewStore,
    get_preview_store,
    get_voice_preview_store,
)
from app.integrations.redis.rate_limit import RateLimiter, get_rate_limiter
from app.modules.auth.deps import CurrentSession, get_current_session
from app.modules.transactions import repository, service
from app.modules.transactions.audio_validation import MAX_AUDIO_BYTES
from app.modules.transactions.schemas import (
    CategoryInfo,
    ConfirmedTransactionRequest,
    ReceiptConfirmRequest,
    ReceiptPreviewResponse,
    TextPreviewResponse,
    TextTransactionRequest,
    TextTransactionResponse,
    TransactionCorrectionRequest,
    TransactionListResponse,
    TransactionOut,
    TransactionSummaryResponse,
    VoiceConfirmRequest,
    VoicePreviewResponse,
)


def _no_cache(response: Response) -> None:
    """Evita cachear respuestas de transacciones financieras."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"


router = APIRouter(
    prefix="/transactions",
    tags=["transactions"],
    dependencies=[Depends(_no_cache)],
)
extractions_router = APIRouter(
    prefix="/extractions",
    tags=["transactions"],
    dependencies=[Depends(_no_cache)],
)

# Inyección de dependencias tipadas
DbSession = Annotated[Session, Depends(get_db)]
Current = Annotated[CurrentSession, Depends(get_current_session)]
PreviewStore = Annotated[ReceiptPreviewStore, Depends(get_preview_store)]
VoicePreviewStore = Annotated[ReceiptPreviewStore, Depends(get_voice_preview_store)]
Bus = Annotated[NotificationBus, Depends(get_notification_bus)]


# =============================================================================
# Endpoints CU02: Transacción por Texto Libre
# =============================================================================

@router.post(
    "",
    response_model=TextTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar un borrador de transacción confirmado",
)
def create_confirmed_transaction(
    data: ConfirmedTransactionRequest,
    db: DbSession,
    current: Current,
    bus: Annotated[NotificationBus, Depends(get_notification_bus)],
) -> TextTransactionResponse:
    """Guarda los campos revisados y confirmados por el usuario en el chat."""
    return service.create_from_confirmed_draft(
        db=db,
        user=current.user,
        data=data,
        bus=bus,
    )


@extractions_router.post(
    "/text",
    response_model=TextPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Extraer vista previa desde texto libre",
)
def create_text_preview(
    data: TextTransactionRequest,
    db: DbSession,
    current: Current,
) -> TextPreviewResponse:
    """Extrae monto, concepto y categoría sin persistir una transacción."""
    return service.create_text_preview(db=db, user=current.user, data=data)

@router.post(
    "/text",
    response_model=TextTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar transacción por texto libre (CU02)",
)
def create_transaction_from_text(
    data: TextTransactionRequest,
    db: DbSession,
    current: Current,
    bus: Annotated[NotificationBus, Depends(get_notification_bus)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> TextTransactionResponse:
    """CU02: El usuario escribe una frase (ej: 'Gasté 15 soles en almuerzo'),

    el sistema extrae la información con IA, clasifica la categoría, guarda la transacción
    y descuenta el monto del saldo del monedero.
    """
    return service.create_from_text(
        db=db,
        user=current.user,
        data=data,
        bus=bus,
    )


# =============================================================================
# Endpoints CU03: Transacción por Voz
# =============================================================================

@router.post(
    "/voice",
    response_model=VoicePreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Transcribir nota de voz (CU03 - Paso 1: Vista Previa)",
)
async def create_voice_preview(
    db: DbSession,
    current: Current,
    preview_store: VoicePreviewStore,
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    audio: UploadFile = File(
        ..., description="Nota de voz webm, ogg, mp4, mpeg o wav (máx. 60 s y 5 MB)."
    ),
    wallet_id: uuid.UUID | None = Form(None, description="Monedero sugerido (opcional)."),
    language: str = Form("es-PE", description="Idioma del audio."),
) -> VoicePreviewResponse:
    """CU03 - Paso 1: transcribe y extrae los datos; no guarda nada hasta confirmar.

    El audio se procesa en memoria y se descarta al terminar la petición.
    """
    # Un byte de más basta para saber que supera el límite sin leer todo el archivo.
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    return service.create_voice_preview(
        db=db,
        user=current.user,
        audio=data,
        wallet_id=wallet_id,
        language=language,
        preview_store=preview_store,
        rate_limiter=rate_limiter,
    )


@router.post(
    "/voice/confirm",
    response_model=TextTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Confirmar nota de voz (CU03 - Paso 2: Confirmación)",
)
def confirm_voice_transaction(
    data: VoiceConfirmRequest,
    db: DbSession,
    current: Current,
    preview_store: VoicePreviewStore,
    bus: Bus,
    # Aceptado pero aún sin efecto: el preview de un solo uso evita duplicados.
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> TextTransactionResponse:
    """CU03 - Paso 2: guarda los datos revisados con source = VOICE y el texto transcrito."""
    return service.confirm_voice(
        db=db,
        user=current.user,
        data=data,
        preview_store=preview_store,
        bus=bus,
    )


# =============================================================================
# Endpoints CU04: Transacción por Foto / OCR (Paso 1: Vista Previa)
# =============================================================================

@router.post(
    "/receipt",
    response_model=ReceiptPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Escanear comprobante con visión OCR (CU04 - Paso 1: Vista Previa)",
)
async def scan_receipt_for_preview(
    db: DbSession,
    current: Current,
    preview_store: PreviewStore,
    image: UploadFile = File(
        ...,
        description="Foto de la boleta o factura en formato JPG o PNG (máx. 8 MB).",
    ),
    wallet_id: uuid.UUID | None = Form(
        None,
        description="ID del monedero al que se asociará la vista previa (opcional).",
    ),
) -> ReceiptPreviewResponse:
    """CU04 - Paso 1: Sube una foto de un comprobante de pago.

    Procesa la imagen en memoria volátil (nunca la guarda en disco), ejecuta visión OCR,
    asigna categoría tentativa y guarda un preview temporal de 10 minutos con preview_id
    para revisión previa del usuario.
    """
    file_bytes = await image.read()
    return service.create_receipt_preview(
        db=db,
        user=current.user,
        file_bytes=file_bytes,
        filename=image.filename,
        content_type=image.content_type,
        wallet_id=wallet_id,
        preview_store=preview_store,
    )


@router.post(
    "/receipt/confirm",
    response_model=TextTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Confirmar y registrar comprobante (CU04 - Paso 2: Confirmación)",
)
def confirm_receipt_transaction(
    data: ReceiptConfirmRequest,
    db: DbSession,
    current: Current,
    preview_store: PreviewStore,
    bus: Annotated[NotificationBus | None, Depends(get_notification_bus)] = None,
) -> TextTransactionResponse:
    """CU04 - Paso 2: Confirma los datos extraídos de la boleta o factura revisados por el usuario.

    Crea la transacción en PostgreSQL con source_type = 'OCR', actualiza atómicamente
    el saldo del monedero y elimina la vista previa temporal de Redis.
    """
    return service.confirm_receipt(
        db=db,
        user=current.user,
        data=data,
        preview_store=preview_store,
        bus=bus,
    )


# =============================================================================
# Endpoints de consulta y corrección
# =============================================================================


@router.get(
    "",
    response_model=TransactionListResponse,
    summary="Listar transacciones paginadas con filtros",
)
def list_transactions(
    db: DbSession,
    current: Current,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    type: Annotated[Literal["INCOME", "EXPENSE"] | None, Query()] = None,
    category_id: uuid.UUID | None = None,
    wallet_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    sort: Annotated[Literal["transaction_date", "created_at"], Query()] = "transaction_date",
    order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> TransactionListResponse:
    """Retorna el historial paginado de transacciones del usuario autenticado."""
    return service.list_transactions(
        db=db,
        user=current.user,
        page=page,
        page_size=page_size,
        tx_type=type,
        category_id=category_id,
        wallet_id=wallet_id,
        date_from=date_from,
        date_to=date_to,
        q=q,
        sort=sort,
        order=order,
    )


@router.get(
    "/summary",
    response_model=TransactionSummaryResponse,
    summary="Resumen de totales por moneda",
)
def get_transactions_summary(
    db: DbSession,
    current: Current,
    type: Annotated[Literal["INCOME", "EXPENSE"] | None, Query()] = None,
    category_id: uuid.UUID | None = None,
    wallet_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
) -> TransactionSummaryResponse:
    """Retorna totales de ingresos, egresos y saldo neto agrupados por moneda."""
    return service.get_transactions_summary(
        db=db,
        user=current.user,
        tx_type=type,
        category_id=category_id,
        wallet_id=wallet_id,
        date_from=date_from,
        date_to=date_to,
        q=q,
    )


@router.patch(
    "/{transaction_id}",
    response_model=TransactionOut,
    summary="Corregir categoría o concepto de una transacción",
)
def patch_transaction(
    transaction_id: uuid.UUID,
    data: TransactionCorrectionRequest,
    db: DbSession,
    current: Current,
) -> TransactionOut:
    """Permite al usuario corregir la categoría o el concepto sugerido por la IA.

    No altera los montos ni el saldo del monedero.
    """
    return service.correct_transaction(
        db=db,
        user=current.user,
        transaction_id=transaction_id,
        data=data,
    )


@router.get(
    "/{transaction_id}",
    response_model=TransactionOut,
    summary="Consultar una transacción por ID",
)
def get_transaction(
    transaction_id: uuid.UUID,
    db: DbSession,
    current: Current,
) -> TransactionOut:
    """Obtiene los datos de una transacción existente."""
    transaction = repository.get_transaction_by_id(db, current.user.user_id, transaction_id)
    if transaction is None:
        raise AppError(404, "TRANSACTION_NOT_FOUND", "Transacción no encontrada.")

    category = None
    if transaction.category_id is not None:
        category = CategoryInfo(
            id=transaction.category_id,
            name=transaction.category.name if transaction.category else "Otros",
            icon="tag",
        )
    tx_date_str = transaction.transacted_at.date().isoformat()
    created_str = transaction.created_at.isoformat() if transaction.created_at else tx_date_str

    return TransactionOut(
        id=transaction.transaction_id,
        type="INCOME" if transaction.type.value in ("INGRESO", "income") else "EXPENSE",
        amount=f"{transaction.amount:.2f}",
        currency=transaction.currency.value,
        concept=transaction.concept,
        merchant=None,
        transaction_date=tx_date_str,
        wallet_id=transaction.wallet_id,
        category=category,
        source=service._SOURCE_MAP.get(transaction.source_type, "TEXT"),
        needs_review=False,
        created_at=created_str,
    )
