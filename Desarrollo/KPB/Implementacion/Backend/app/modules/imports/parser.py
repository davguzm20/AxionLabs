"""Validación y lectura de archivos de importación (CU09). Todo en memoria."""

from __future__ import annotations

import csv
import io
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from app.core.errors import AppError

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 1000
HEADERS = ("fecha", "monto", "tipo", "concepto", "categoria", "monedero", "moneda")


@dataclass(frozen=True)
class ParsedRow:
    row_number: int
    tx_date: date
    amount: Decimal
    tx_type: str  # "GASTO" | "INGRESO"
    concept: str
    category: str | None
    wallet: str
    currency: str


@dataclass(frozen=True)
class RowError:
    row_number: int
    code: str
    message: str


@dataclass(frozen=True)
class ParsedFile:
    total: int
    rows: list[ParsedRow]
    errors: list[RowError]


def normalize(value: object) -> str:
    """Minúsculas, sin tildes ni espacios extremos: 'Alimentación ' -> 'alimentacion'."""
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return text.strip().casefold()


def detect_format(filename: str | None, data: bytes) -> str:
    name = (filename or "").lower()
    unsupported = AppError(415, "UNSUPPORTED_MEDIA_TYPE", "Usa un archivo .xlsx o .csv.")
    if name.endswith(".xlsx"):
        if not data.startswith(b"PK\x03\x04"):  # un .xlsx es un ZIP
            raise unsupported
        return "xlsx"
    if name.endswith(".csv"):
        if b"\x00" in data[:4096]:
            raise unsupported
        return "csv"
    raise unsupported


def _read_xlsx(data: bytes) -> list[tuple]:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = (
            workbook["Movimientos"] if "Movimientos" in workbook.sheetnames else workbook.active
        )
        rows = list(sheet.iter_rows(values_only=True, max_row=MAX_ROWS + 2))
        workbook.close()
        return rows
    except Exception:  # noqa: BLE001 - cualquier fallo de openpyxl es un archivo inválido
        raise AppError(422, "INVALID_FILE_FORMAT", "No se pudo leer el archivo Excel.") from None


def _read_csv(data: bytes) -> list[tuple]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    first = text.split("\n", 1)[0]
    delimiter = ";" if first.count(";") > first.count(",") else ","
    rows: list[tuple] = []
    for line in csv.reader(io.StringIO(text), delimiter=delimiter):
        rows.append(tuple(line))
        if len(rows) > MAX_ROWS + 1:
            break
    return rows


def _parse_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            continue
    raise ValueError("fecha")


def _parse_amount(value: object) -> Decimal:
    if isinstance(value, float):
        return Decimal(str(round(value, 2)))
    text = str(value).replace("S/", "").strip()
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    amount = Decimal(text)
    if not amount.is_finite() or amount.as_tuple().exponent < -2:
        raise InvalidOperation
    return amount.quantize(Decimal("0.01"))


def _parse_row(number: int, cell: dict[str, object]) -> ParsedRow | RowError:
    # Import tardío: reutiliza la regla BR-032 (hasta +1 día y 5 años atrás).
    from app.modules.transactions.service import _validate_transaction_date

    try:
        tx_date = _parse_date(cell["fecha"])
        _validate_transaction_date(tx_date)
    except (ValueError, AppError):
        return RowError(
            number,
            "INVALID_DATE",
            "Fecha inválida (usa DD/MM/AAAA; máx. 1 día futuro y 5 años atrás).",
        )
    try:
        amount = _parse_amount(cell["monto"])
        if not Decimal(0) < amount <= Decimal("99999999.99"):
            raise InvalidOperation
    except (InvalidOperation, ValueError, TypeError):
        return RowError(number, "INVALID_AMOUNT", "Monto inválido (positivo, máx. 2 decimales).")
    tx_type = str(cell["tipo"] or "").strip().upper()
    if tx_type not in ("GASTO", "INGRESO"):
        return RowError(number, "INVALID_TYPE", "Tipo debe ser GASTO o INGRESO.")
    concept = " ".join(str(cell["concepto"] or "").split())
    if not concept or len(concept) > 200:
        return RowError(number, "INVALID_CONCEPT", "Concepto obligatorio (máx. 200 caracteres).")
    wallet = str(cell["monedero"] or "").strip() or "Efectivo"
    if len(wallet) > 40:
        return RowError(number, "INVALID_WALLET", "Nombre de monedero de máx. 40 caracteres.")
    currency = str(cell["moneda"] or "").strip().upper() or "PEN"
    if currency not in ("PEN", "USD"):
        return RowError(number, "INVALID_CURRENCY", "Moneda debe ser PEN o USD.")
    category = str(cell["categoria"] or "").strip() or None
    return ParsedRow(number, tx_date, amount, tx_type, concept, category, wallet, currency)


def parse_file(filename: str | None, data: bytes) -> ParsedFile:
    raw = _read_xlsx(data) if detect_format(filename, data) == "xlsx" else _read_csv(data)
    if not raw:
        raise AppError(422, "INVALID_FILE_FORMAT", "El archivo está vacío.")
    header = [normalize(c) for c in raw[0]]
    if not set(HEADERS) <= set(header):
        raise AppError(422, "INVALID_FILE_FORMAT", "Los encabezados no coinciden con la plantilla.")
    index = {name: header.index(name) for name in HEADERS}

    body = [
        (i + 2, r) for i, r in enumerate(raw[1:]) if any(c not in (None, "") for c in r)
    ]
    if not body:
        raise AppError(422, "INVALID_FILE_FORMAT", "El archivo no contiene movimientos.")
    if len(body) > MAX_ROWS:
        raise AppError(422, "TOO_MANY_ROWS", f"El archivo supera las {MAX_ROWS} filas.")

    rows: list[ParsedRow] = []
    errors: list[RowError] = []
    for number, cells in body:
        cell = {k: (cells[i] if i < len(cells) else None) for k, i in index.items()}
        result = _parse_row(number, cell)
        (rows if isinstance(result, ParsedRow) else errors).append(result)
    return ParsedFile(total=len(body), rows=rows, errors=errors)
