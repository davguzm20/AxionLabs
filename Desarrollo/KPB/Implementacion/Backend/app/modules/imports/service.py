"""KPB-IMP: lógica del CU09 (importación de transacciones desde Excel/CSV)."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.database import get_sessionmaker
from app.entities import (
    Category,
    Currency,
    ImportBatch,
    ImportStatus,
    SourceType,
    Transaction,
    TransactionStatus,
    TransactionType,
    User,
    Wallet,
    WalletType,
)
from app.integrations.redis.notifications import NotificationBus, get_notification_bus
from app.integrations.redis.rate_limit import RateLimiter
from app.modules.alerts import service as alerts_service
from app.modules.alerts.schemas import AlertOut
from app.modules.categories import repository as categories_repository
from app.modules.imports import parser, repository
from app.modules.imports.parser import ParsedRow, RowError
from app.modules.imports.schemas import ImportBatchOut

logger = logging.getLogger(__name__)
LIMA_TZ = ZoneInfo("America/Lima")
CHUNK_SIZE = 50
STALE_AFTER = timedelta(minutes=10)
MAX_STORED_ERRORS = 200
IMPORTS_PER_MINUTE = 5


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    """SQLite devuelve fechas sin zona; PostgreSQL las devuelve en UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def row_hash(user_id: uuid.UUID, wallet_id: uuid.UUID, row: ParsedRow, occurrence: int) -> str:
    """Huella de idempotencia. `occurrence` = n.º de veces que la misma fila aparece en el archivo."""
    parts = (
        str(user_id),
        str(wallet_id),
        row.tx_type,
        f"{row.amount:.2f}",
        row.tx_date.isoformat(),
        row.concept.casefold(),
        row.currency,
        str(occurrence),
    )
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


# ---------------------------------------------------------------------------
# Paso síncrono: validar el archivo y crear el batch (responde 202)
# ---------------------------------------------------------------------------
def _check_size(data: bytes) -> None:
    if len(data) > parser.MAX_FILE_BYTES:
        raise AppError(413, "FILE_TOO_LARGE", "El archivo supera los 5 MB.")


def parse_mapping(raw: str | None) -> dict[str, str] | None:
    """El mapping llega como JSON en multipart: {"fecha": "Columna del archivo", ...}."""
    if raw is None or not raw.strip():
        return None
    invalid = AppError(422, "INVALID_MAPPING", "El mapeo de columnas no es válido.")
    try:
        value = json.loads(raw)
    except ValueError:
        raise invalid from None
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    ):
        raise invalid
    return {k: v for k, v in value.items() if v.strip()}  # "" = campo opcional sin columna


def preview_import(filename: str | None, data: bytes) -> parser.Preview:
    _check_size(data)
    return parser.preview_file(filename, data)


def start_import(
    db: Session,
    user: User,
    filename: str | None,
    data: bytes,
    limiter: RateLimiter,
    mapping: dict[str, str] | None = None,
) -> tuple[ImportBatch, parser.ParsedFile]:
    limiter.hit("import", user.user_id, IMPORTS_PER_MINUTE)
    _check_size(data)
    parsed = parser.parse_file(filename, data, mapping)  # extensión, firma, columnas y filas

    expire_stale(db, user.user_id)
    in_progress = AppError(409, "IMPORT_IN_PROGRESS", "Ya tienes una importación en curso.")
    if repository.active_batches(db, user.user_id):
        raise in_progress
    batch = ImportBatch(
        user_id=user.user_id,
        filename=(filename or "archivo")[:255],
        file_hash=hashlib.sha256(data).hexdigest(),
        status=ImportStatus.PENDING,
        total_rows=parsed.total,
        errors=[],
    )
    db.add(batch)
    try:
        db.commit()
    except IntegrityError:  # el índice parcial decide ante dos subidas simultáneas
        db.rollback()
        raise in_progress from None
    return batch, parsed


# ---------------------------------------------------------------------------
# Paso en segundo plano
# ---------------------------------------------------------------------------
class _Rejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class _Chunk:
    created: int = 0
    duplicated: int = 0
    fallback: int = 0
    errors: list[RowError] = field(default_factory=list)
    alerts: list[AlertOut] = field(default_factory=list)


class _Context:
    def __init__(self, db: Session, user: User) -> None:
        categories_repository.ensure_default_categories(db, user.user_id)
        db.commit()  # nada de esto debe perderse si un chunk se revierte
        self.db, self.user = db, user
        self.categories = {
            parser.normalize(c.name): c
            for c in categories_repository.list_categories(
                db, user.user_id, include_system=False
            )
        }
        self._fallback: Category | None = None
        self.wallets: dict[str, Wallet] = {}
        self.seen: Counter = Counter()

    def fallback_category(self) -> Category:
        if self._fallback is None:
            self._fallback = categories_repository.get_fallback_category(
                self.db, self.user.user_id
            )
        return self._fallback

    def start_chunk(self) -> None:
        # Cada chunk vuelve a bloquear y recargar sus monederos: el bloqueo del
        # anterior terminó con su commit y el saldo pudo cambiar entretanto.
        self.wallets.clear()

    def reset(self, seen_snapshot: Counter) -> None:
        self.wallets.clear()  # pudo crearse dentro del chunk revertido
        self._fallback = None
        self.seen = Counter(seen_snapshot)

    def category_for(self, row: ParsedRow):
        return self.categories.get(parser.normalize(row.category))

    def wallet_for(self, row: ParsedRow) -> Wallet:
        key = row.wallet.casefold()
        wallet = self.wallets.get(key) or repository.lock_wallet_by_name(
            self.db, self.user.user_id, row.wallet
        )
        if wallet is None:  # monedero inexistente: efectivo, moneda de la fila, saldo 0
            wallet = Wallet(
                user_id=self.user.user_id,
                name=row.wallet,
                type=WalletType.EFECTIVO,
                currency=Currency(row.currency),
                initial_balance=Decimal("0.00"),
                current_balance=Decimal("0.00"),
            )
            self.db.add(wallet)
            self.db.flush()
        self.wallets[key] = wallet
        if wallet.currency.value != row.currency:
            raise _Rejected(
                "CURRENCY_MISMATCH", f"El monedero '{wallet.name}' es en {wallet.currency.value}."
            )
        return wallet


def _process_chunk(ctx: _Context, chunk: list[ParsedRow]) -> _Chunk:
    db, result = ctx.db, _Chunk()
    ctx.start_chunk()
    prepared: list[tuple[ParsedRow, Wallet, str]] = []
    for row in chunk:
        try:
            wallet = ctx.wallet_for(row)
        except _Rejected as rejected:
            result.errors.append(RowError(row.row_number, rejected.code, rejected.message))
            continue
        key = (
            row.wallet.casefold(),
            row.tx_type,
            row.amount,
            row.tx_date,
            row.concept.casefold(),
            row.currency,
        )
        ctx.seen[key] += 1
        digest = row_hash(ctx.user.user_id, wallet.wallet_id, row, ctx.seen[key])
        prepared.append((row, wallet, digest))

    existing = repository.existing_hashes(db, ctx.user.user_id, [h for _, _, h in prepared])
    created: list[Transaction] = []
    for row, wallet, digest in prepared:
        if digest in existing:
            result.duplicated += 1
            continue
        is_income = row.tx_type == "INGRESO"
        category = None
        if not is_income:
            category = ctx.category_for(row)
            if category is None:
                category = ctx.fallback_category()
                result.fallback += 1
        created.append(
            Transaction(
                user_id=ctx.user.user_id,
                wallet_id=wallet.wallet_id,
                category_id=category.category_id if category is not None else None,
                amount=row.amount,
                type=TransactionType.INGRESO if is_income else TransactionType.GASTO,
                currency=wallet.currency,
                concept=row.concept,
                transacted_at=datetime(
                    row.tx_date.year, row.tx_date.month, row.tx_date.day, 12, tzinfo=LIMA_TZ
                ),
                status=TransactionStatus.CONFIRMADA,
                source_input=None,
                source_type=SourceType.IMPORTACION,
                external_hash=digest,
            )
        )
        wallet.current_balance += row.amount if is_income else -row.amount
    db.add_all(created)
    db.flush()
    result.created = len(created)

    # Alertas (CU08): una evaluación por (categoría, moneda); el consumo ya incluye el chunk.
    latest: dict[tuple, Transaction] = {}
    for tx in created:
        if tx.type == TransactionType.GASTO:
            latest[(tx.category_id, tx.currency)] = tx
    for tx in latest.values():
        result.alerts.extend(alerts_service.evaluate_expense(db, tx))
    return result


def _failed_chunk(chunk: list[ParsedRow]) -> _Chunk:
    return _Chunk(
        errors=[
            RowError(r.row_number, "INTERNAL_ERROR", "No se pudo procesar esta fila.")
            for r in chunk
        ]
    )


def _commit_chunk(ctx: _Context, chunk: list[ParsedRow]) -> _Chunk:
    for attempt in (1, 2):
        snapshot = Counter(ctx.seen)
        try:
            result = _process_chunk(ctx, chunk)
            ctx.db.commit()
            return result
        except SQLAlchemyError as error:
            ctx.db.rollback()
            ctx.reset(snapshot)
            logger.error(
                "Chunk de importación revertido (intento %s): %s", attempt, type(error).__name__
            )
            # IntegrityError = otra importación simultánea ganó: el reintento ve sus hashes.
    return _failed_chunk(chunk)


def run_import(
    batch_id: uuid.UUID,
    user_id: uuid.UUID,
    rows: list[ParsedRow],
    pre_errors: list[RowError],
    session_factory: Callable[[], Session] | None = None,
    bus: NotificationBus | None = None,
) -> None:
    """Tarea en segundo plano. Abre SU PROPIA sesión: la de la petición ya se cerró."""
    factory = session_factory or get_sessionmaker()
    bus = bus or get_notification_bus()
    with factory() as db:
        batch, user = db.get(ImportBatch, batch_id), db.get(User, user_id)
        if batch is None or user is None:
            return
        try:
            _run(db, bus, user, batch, rows, pre_errors)
        except Exception as error:  # noqa: BLE001 - nunca dejar el batch en PROCESSING
            db.rollback()
            logger.error("Importación %s interrumpida: %s", batch_id, type(error).__name__)
            batch = db.get(ImportBatch, batch_id)
            if batch is not None:
                _close(db, batch, interrupted=True)


def _run(
    db: Session,
    bus: NotificationBus,
    user: User,
    batch: ImportBatch,
    rows: list[ParsedRow],
    pre_errors: list[RowError],
) -> None:
    errors = [_error_dict(e) for e in pre_errors]
    batch.status, batch.heartbeat_at = ImportStatus.PROCESSING, _now()
    batch.failed_count = batch.processed_rows = len(pre_errors)
    batch.errors = errors[:MAX_STORED_ERRORS]
    db.commit()

    ctx = _Context(db, user)
    for start in range(0, len(rows), CHUNK_SIZE):
        chunk = rows[start : start + CHUNK_SIZE]
        result = _commit_chunk(ctx, chunk)
        batch.processed_rows += len(chunk)
        batch.created_count += result.created
        batch.duplicated_count += result.duplicated
        batch.fallback_count += result.fallback
        batch.failed_count += len(result.errors)
        errors.extend(_error_dict(e) for e in result.errors)
        batch.errors = errors[:MAX_STORED_ERRORS]
        batch.heartbeat_at = _now()
        db.commit()
        alerts_service.publish_alerts(bus, user.user_id, result.alerts)  # tras el commit
    _close(db, batch)


def _error_dict(error: RowError) -> dict:
    return {"row": error.row_number, "code": error.code, "message": error.message}


def _close(db: Session, batch: ImportBatch, interrupted: bool = False) -> None:
    imported = batch.created_count + batch.duplicated_count
    if imported == 0:
        batch.status = ImportStatus.FAILED
    elif batch.failed_count > 0 or interrupted:
        batch.status = ImportStatus.PARTIAL
    else:
        batch.status = ImportStatus.COMPLETED
    if interrupted and batch.processed_rows < batch.total_rows:
        batch.errors = [
            *batch.errors,
            {
                "row": 0,
                "code": "BATCH_INTERRUPTED",
                "message": "La importación se interrumpió; vuelve a subir el archivo.",
            },
        ][:MAX_STORED_ERRORS]
    batch.finished_at = _now()
    db.commit()


def expire_stale(db: Session, user_id: uuid.UUID) -> None:
    """Cierra los batches activos sin latido reciente (p. ej. Render reinició)."""
    limit = _now() - STALE_AFTER
    for batch in repository.active_batches(db, user_id):
        if _aware(batch.heartbeat_at) < limit:
            _close(db, batch, interrupted=True)


# ---------------------------------------------------------------------------
# Consultas
# ---------------------------------------------------------------------------
def get_batch(db: Session, user: User, batch_id: uuid.UUID) -> ImportBatchOut:
    expire_stale(db, user.user_id)
    batch = repository.get_batch(db, user.user_id, batch_id)
    if batch is None:
        raise AppError(404, "NOT_FOUND", "No encontramos lo que buscas.")
    return ImportBatchOut.of(batch)


def list_batches(db: Session, user: User) -> list[ImportBatchOut]:
    expire_stale(db, user.user_id)
    return [ImportBatchOut.of(b) for b in repository.list_batches(db, user.user_id)]
