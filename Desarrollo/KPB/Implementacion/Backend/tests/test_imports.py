"""Pruebas del CU09 (importación de transacciones) sobre SQLite en memoria."""

from __future__ import annotations

import hashlib
import io
import uuid
import zipfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.database import get_db
from app.entities import (
    Alert,
    Category,
    Currency,
    ImportBatch,
    ImportStatus,
    SourceType,
    Transaction,
    TransactionType,
    Wallet,
    WalletType,
)
from app.integrations.redis.notifications import NotificationBus
from app.integrations.redis.rate_limit import RateLimiter, get_rate_limiter
from app.main import app
from app.modules.alerts import service as alerts_service
from app.modules.auth.deps import CurrentSession, get_current_session
from app.modules.budgets import repository as budgets_repository
from app.modules.imports import parser, service
from tests.sqlite_db import db, engine, make_user, make_wallet  # noqa: F401

HEADER = "fecha,monto,tipo,concepto,categoria,monedero,moneda"
TODAY = date.today().strftime("%d/%m/%Y")


def csv_bytes(*rows: str, header: str = HEADER) -> bytes:
    return "\n".join([header, *rows]).encode()


def xlsx_bytes(rows: list[list[object]], header: str = HEADER) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(header.split(","))
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def import_template_bytes() -> bytes:
    template = (
        Path(__file__).resolve().parents[2]
        / "Frontend"
        / "public"
        / "KhipuBot_Plantilla_Importacion.xlsx"
    )
    return template.read_bytes()


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
def test_parser_rechaza_encabezados_incorrectos():
    with pytest.raises(AppError) as error:
        parser.parse_file("a.csv", csv_bytes(f"{TODAY},10,GASTO,pan,,,", header="a,b,c"))
    assert error.value.code == "INVALID_FILE_FORMAT"
    assert error.value.message == (
        "El archivo no respeta la plantilla de KhipuBot. "
        "Descarga la plantilla e inténtalo de nuevo."
    )


def test_parser_rechaza_xlsx_falso():
    with pytest.raises(AppError) as error:
        parser.parse_file("a.xlsx", b"no es un zip")
    assert error.value.status_code == 415
    assert error.value.message == "Formato de archivo no admitido. Usa un archivo .xlsx o .csv."


def test_parser_rechaza_zip_valido_que_no_es_xlsx():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "No es un libro de Excel")

    with pytest.raises(AppError) as error:
        parser.parse_file("a.xlsx", buffer.getvalue())

    assert error.value.status_code == 415
    assert error.value.message == "Formato de archivo no admitido. Usa un archivo .xlsx o .csv."


def test_parser_acepta_punto_y_coma_y_tildes_en_encabezado():
    data = "Fecha;Monto;Tipo;Concepto;Categoría;Monedero;Moneda\n" f"{TODAY};12,50;gasto;Pan;;;"
    parsed = parser.parse_file("a.csv", data.encode())
    assert parsed.errors == []
    row = parsed.rows[0]
    assert (row.amount, row.tx_type, row.wallet, row.currency) == (
        Decimal("12.50"),
        "GASTO",
        "Efectivo",
        "PEN",
    )


def test_parser_acepta_csv_utf8_con_bom():
    data = b"\xef\xbb\xbf" + (
        f"Fecha;Monto;Tipo;Concepto;Categoría;Monedero;Moneda\n"
        f"{TODAY};12,50;gasto;Pan;;;"
    ).encode()

    parsed = parser.parse_file("a.csv", data)

    assert parsed.errors == []
    assert parsed.rows[0].amount == Decimal("12.50")


def test_parser_limite_de_filas():
    rows = [f"{TODAY},1,GASTO,x,,," for _ in range(parser.MAX_ROWS + 1)]
    with pytest.raises(AppError) as error:
        parser.parse_file("a.csv", csv_bytes(*rows))
    assert error.value.code == "TOO_MANY_ROWS"


def test_parser_errores_por_fila():
    future = (date.today() + timedelta(days=2)).strftime("%d/%m/%Y")
    parsed = parser.parse_file(
        "a.csv", csv_bytes(f"{future},10,GASTO,x,,,", f"{TODAY},1.234,GASTO,x,,,")
    )
    assert [e.code for e in parsed.errors] == ["INVALID_DATE", "INVALID_AMOUNT"]


def test_parser_rechaza_fecha_de_manana():
    tomorrow = (datetime.now(ZoneInfo("America/Lima")).date() + timedelta(days=1)).strftime("%d/%m/%Y")

    parsed = parser.parse_file("a.csv", csv_bytes(f"{tomorrow},10,GASTO,x,,,"))

    assert [error.code for error in parsed.errors] == ["INVALID_DATE"]


def test_parser_lee_xlsx():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Movimientos"
    sheet.append(HEADER.split(","))
    sheet.append([datetime.now(), 25.5, "INGRESO", "Sueldo", "", "Banco", "PEN"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    parsed = parser.parse_file("plantilla.xlsx", buffer.getvalue())
    assert parsed.rows[0].amount == Decimal("25.50")
    assert parsed.rows[0].wallet == "Banco"


def test_parser_rechaza_mas_de_dos_decimales_en_xlsx():
    data = xlsx_bytes([[TODAY, 1.234, "GASTO", "Pan", "", "", "PEN"]])

    parsed = parser.parse_file("movimientos.xlsx", data)

    assert [error.code for error in parsed.errors] == ["INVALID_AMOUNT"]


# ---------------------------------------------------------------------------
# API y proceso en segundo plano
# ---------------------------------------------------------------------------
@pytest.fixture
def user(db):  # noqa: F811
    user = make_user(db)
    db.commit()
    return user


@pytest.fixture
def api(db, engine, user, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient

    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(service, "get_sessionmaker", lambda: maker)
    monkeypatch.setattr(service, "get_notification_bus", lambda: MagicMock(spec=NotificationBus))
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_rate_limiter] = lambda: RateLimiter(None)
    app.dependency_overrides[get_current_session] = lambda: CurrentSession(
        user=user, session_id="sid", last_activity_at=datetime.now(UTC)
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def upload(api, data: bytes, name: str = "movs.csv"):
    return api.post("/api/v1/transactions/import", files={"file": (name, data, "text/csv")})


def batch_of(db, response) -> ImportBatch:  # noqa: F811
    db.expire_all()
    return db.get(ImportBatch, uuid.UUID(response.json()["id"]))


def transactions(db, user):  # noqa: F811
    db.expire_all()
    return list(db.scalars(select(Transaction).where(Transaction.user_id == user.user_id)))


def test_filas_identicas_en_archivo_se_marcan_duplicadas_y_reimportar_no_duplica(
    api, db, user
):  # noqa: F811
    data = csv_bytes(f"{TODAY},10,GASTO,Pan,,,", f"{TODAY},10,GASTO,Pan,,,")

    first = upload(api, data)
    assert first.status_code == 202
    assert first.headers["Location"].endswith(first.json()["id"])
    batch = batch_of(db, first)
    assert (
        batch.status,
        batch.created_count,
        batch.duplicated_count,
        batch.failed_count,
    ) == (ImportStatus.COMPLETED, 1, 1, 0)
    assert batch.errors == [
        {
            "row": 3,
            "code": "DUPLICATE_ROW",
            "message": "Fila duplicada; no se creó un movimiento.",
        }
    ]

    second = upload(api, data)
    batch = batch_of(db, second)
    assert (batch.created_count, batch.duplicated_count) == (0, 2)
    assert len(transactions(db, user)) == 1
    assert all(t.source_type == SourceType.IMPORTACION for t in transactions(db, user))
    wallet = db.scalars(select(Wallet).where(Wallet.name == "Efectivo")).one()
    assert wallet.current_balance == Decimal("-10.00")


def test_reimportar_tres_movimientos_es_idempotente(api, db, user):
    data = import_template_bytes()
    first = upload(api, data, "movimientos.xlsx")
    assert first.status_code == 202
    assert batch_of(db, first).created_count == 3
    db.expire_all()
    initial_balances = {
        wallet.name: wallet.current_balance
        for wallet in db.scalars(select(Wallet).where(Wallet.user_id == user.user_id))
    }

    second = upload(api, data, "movimientos.xlsx")

    assert second.status_code == 202
    duplicate_batch = batch_of(db, second)
    assert (
        duplicate_batch.status,
        duplicate_batch.created_count,
        duplicate_batch.duplicated_count,
    ) == (ImportStatus.COMPLETED, 0, 3)
    db.expire_all()
    assert {
        wallet.name: wallet.current_balance
        for wallet in db.scalars(select(Wallet).where(Wallet.user_id == user.user_id))
    } == initial_balances


def test_crea_monedero_y_rechaza_moneda_distinta(api, db, user):  # noqa: F811
    response = upload(
        api,
        csv_bytes(f"{TODAY},100,INGRESO,Sueldo,,Ahorros,USD", f"{TODAY},5,GASTO,Taxi,,Ahorros,PEN"),
    )
    batch = batch_of(db, response)
    assert batch.status == ImportStatus.PARTIAL
    assert (batch.created_count, batch.failed_count) == (1, 1)
    assert batch.errors[0]["code"] == "CURRENCY_MISMATCH"
    wallet = db.scalars(select(Wallet).where(Wallet.name == "Ahorros")).one()
    assert (wallet.currency, wallet.current_balance) == (Currency.USD, Decimal("100.00"))


def test_categoria_desconocida_va_a_otros_y_tildes_coinciden(api, db, user):  # noqa: F811
    response = upload(
        api,
        csv_bytes(f"{TODAY},10,GASTO,Menu,Alimentacion,,", f"{TODAY},10,GASTO,Cine,Ocio,,"),
    )
    assert response.status_code == 202
    batch = batch_of(db, response)
    assert batch.fallback_count == 1
    names = {t.concept: t.category.name for t in transactions(db, user)}
    assert names == {"Menu": "Alimentación", "Cine": "Otros"}


def test_saldo_cambia_por_la_suma_neta(api, db, user):  # noqa: F811
    wallet = make_wallet(db, user)  # "Monedero PEN" con saldo 1000
    db.commit()
    upload(
        api,
        csv_bytes(
            f"{TODAY},200,INGRESO,Bono,,Monedero PEN,PEN",
            f"{TODAY},50,GASTO,Luz,,monedero pen,PEN",
        ),
    )
    db.expire_all()
    assert db.get(Wallet, wallet.wallet_id).current_balance == Decimal("1150.00")


def test_saldo_se_recarga_en_cada_chunk(api, db, user, monkeypatch):  # noqa: F811
    """Un gasto manual entre chunks no se pierde (el monedero se vuelve a bloquear)."""
    wallet = make_wallet(db, user)
    db.commit()
    monkeypatch.setattr(service, "CHUNK_SIZE", 1)
    original = service._commit_chunk
    calls = {"n": 0}

    def commit_and_spend(ctx, chunk):
        result = original(ctx, chunk)
        calls["n"] += 1
        if calls["n"] == 1:  # otra petición descuenta 100 entre el chunk 1 y el 2
            other = sessionmaker(bind=ctx.db.get_bind())()
            manual = other.get(Wallet, wallet.wallet_id)
            manual.current_balance -= Decimal(100)
            other.commit()
            other.close()
        return result

    monkeypatch.setattr(service, "_commit_chunk", commit_and_spend)
    upload(
        api,
        csv_bytes(
            f"{TODAY},10,GASTO,A,,Monedero PEN,PEN",
            f"{TODAY},20,GASTO,B,,Monedero PEN,PEN",
        ),
    )
    db.expire_all()
    assert db.get(Wallet, wallet.wallet_id).current_balance == Decimal("870.00")


def test_importacion_en_curso_responde_409(api, db, user):  # noqa: F811
    db.add(ImportBatch(user_id=user.user_id, filename="x", file_hash="h"))
    db.commit()
    response = upload(api, csv_bytes(f"{TODAY},10,GASTO,Pan,,,"))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "IMPORT_IN_PROGRESS"


def test_importacion_xlsx_actualiza_saldos_y_aparece_en_historial(api, db, user):
    efectivo = Wallet(
        user_id=user.user_id,
        name="Efectivo",
        type=WalletType.EFECTIVO,
        currency=Currency.PEN,
        initial_balance=Decimal("1000.00"),
        current_balance=Decimal("1000.00"),
    )
    banco = Wallet(
        user_id=user.user_id,
        name="Banco",
        type=WalletType.BANCO,
        currency=Currency.PEN,
        initial_balance=Decimal("0.00"),
        current_balance=Decimal("0.00"),
    )
    db.add_all([efectivo, banco])
    db.commit()
    data = import_template_bytes()

    response = upload(api, data, "movimientos.xlsx")

    assert response.status_code == 202
    assert response.headers["Location"].endswith(response.json()["id"])
    batch = batch_of(db, response)
    assert (batch.status, batch.created_count, batch.failed_count) == (
        ImportStatus.COMPLETED,
        3,
        0,
    )
    db.expire_all()
    assert db.get(Wallet, efectivo.wallet_id).current_balance == Decimal("959.00")
    assert db.get(Wallet, banco.wallet_id).current_balance == Decimal("1500.00")
    history = api.get("/api/v1/transactions")
    assert history.status_code == 200
    assert history.json()["meta"]["total"] == 3
    assert all(item["source"] == "IMPORT" for item in history.json()["data"])


def test_batch_sin_latido_se_cierra_al_consultar(api, db, user):  # noqa: F811
    stale = ImportBatch(
        user_id=user.user_id,
        filename="x",
        file_hash="h",
        status=ImportStatus.PROCESSING,
        total_rows=3,
        heartbeat_at=datetime.now(UTC) - timedelta(minutes=30),
    )
    db.add(stale)
    db.commit()
    response = api.get(f"/api/v1/transactions/import/{stale.batch_id}")
    assert response.status_code == 200
    assert response.json()["status"] == "FAILED"
    assert response.json()["errors"][-1]["code"] == "BATCH_INTERRUPTED"


def test_source_type_import_en_api():
    assert SourceType.from_api("import") is SourceType.IMPORTACION
    assert SourceType.IMPORTACION.api_value == "import"


# ---------------------------------------------------------------------------
# Integración con el frontend: vista previa, mapeo, columnas opcionales
# ---------------------------------------------------------------------------
OTHER_HEADER = "Día,Importe,Movimiento,Detalle"


def test_parser_rechaza_encabezados_incompletos_o_reordenados():
    for header in (
        "fecha,monto,tipo,concepto",
        "fecha,monto,tipo,concepto,categoria,moneda,monedero",
    ):
        with pytest.raises(AppError) as error:
            parser.parse_file("a.csv", csv_bytes(f"{TODAY},5,GASTO,Pan", header=header))
        assert error.value.code == "INVALID_FILE_FORMAT"
        assert error.value.message == (
            "El archivo no respeta la plantilla de KhipuBot. "
            "Descarga la plantilla e inténtalo de nuevo."
        )


def test_parser_rechaza_alias_y_encabezados_repetidos():
    for header in (
        OTHER_HEADER,
        "fecha,monto,monto,concepto,categoria,monedero,moneda",
        "fecha,monto,tipo,concepto,categoria,monedero",
        "fecha,monto,tipo,concepto,categoria,moneda,monedero",
    ):
        with pytest.raises(AppError) as error:
            parser.parse_file("a.csv", csv_bytes(f"{TODAY},5,GASTO,Pan", header=header))
        assert error.value.code == "INVALID_FILE_FORMAT"


def test_preview_devuelve_columnas_y_muestra_sin_guardar(api, db, user):  # noqa: F811
    data = csv_bytes(*[f"{TODAY},{i},GASTO,Pan,,," for i in range(1, 8)])
    response = api.post(
        "/api/v1/transactions/import/preview", files={"file": ("x.csv", data, "text/csv")}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["headers"] == HEADER.split(",")
    assert len(body["sample_rows"]) == parser.PREVIEW_ROWS
    assert body["sample_rows"][0] == [TODAY, "1", "GASTO", "Pan", "", "", ""]
    assert db.scalars(select(ImportBatch)).first() is None
    assert transactions(db, user) == []


def test_preview_rechaza_formato(api):
    response = api.post(
        "/api/v1/transactions/import/preview", files={"file": ("x.pdf", b"%PDF", "x")}
    )
    assert response.status_code == 415


@pytest.mark.parametrize(
    ("filename", "data", "status", "code"),
    [
        ("movimientos.txt", b"texto", 415, "UNSUPPORTED_MEDIA_TYPE"),
        ("movimientos.gif", b"GIF89a", 415, "UNSUPPORTED_MEDIA_TYPE"),
        ("movimientos.xlsx", b"archivo xlsx danado", 415, "UNSUPPORTED_MEDIA_TYPE"),
        ("movimientos.xlsx", b"PK\x03\x04no-es-un-zip-valido", 415, "UNSUPPORTED_MEDIA_TYPE"),
        ("movimientos.csv", b"", 422, "INVALID_FILE_FORMAT"),
    ],
)
def test_rechaza_tipo_y_formato_de_archivo(api, filename, data, status, code):
    response = upload(api, data, filename)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    if status == 415:
        assert response.json()["error"]["message"] == (
            "Formato de archivo no admitido. Usa un archivo .xlsx o .csv."
        )


def test_rechaza_archivo_mayor_a_cinco_mib(api):
    response = upload(api, b"x" * (parser.MAX_FILE_BYTES + 1))
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "FILE_TOO_LARGE"
    assert response.json()["error"]["message"] == (
        "El archivo supera el límite permitido (5 MB o 1000 filas). "
        "Divídelo en archivos más pequeños e inténtalo de nuevo."
    )


def test_rechaza_mas_de_mil_filas_en_endpoint(api):
    data = csv_bytes(
        *[f"{TODAY},1,GASTO,Movimiento {i},,," for i in range(parser.MAX_ROWS + 1)]
    )
    response = upload(api, data)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "TOO_MANY_ROWS"
    assert response.json()["error"]["message"] == (
        "El archivo supera el límite permitido (5 MB o 1000 filas). "
        "Divídelo en archivos más pequeños e inténtalo de nuevo."
    )


def test_limite_de_importacion_responde_429(api):
    class CounterRedis:
        count = 0

        def incr(self, key):
            self.count += 1
            return self.count

        def expire(self, key, seconds):
            return True

    limiter = RateLimiter(CounterRedis())
    api.app.dependency_overrides[get_rate_limiter] = lambda: limiter
    data = csv_bytes(f"{TODAY},10,GASTO,Pan,,,")
    for _ in range(service.IMPORTS_PER_MINUTE):
        assert upload(api, data).status_code == 202
    response = upload(api, data)
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "RATE_LIMITED"
    assert response.json()["error"]["message"] == (
        "Has realizado demasiadas importaciones en poco tiempo. Inténtalo más tarde."
    )


def test_errores_por_fila_y_contadores_de_lote(api, db, user):
    response = upload(
        api,
        csv_bytes(
            f"{TODAY},10,GASTO,Pan,,,",
            f"{TODAY},-5,GASTO,Negativo,,,",
        ),
    )

    assert response.status_code == 202
    batch = batch_of(db, response)
    assert batch.status == ImportStatus.PARTIAL
    assert (batch.total_rows, batch.processed_rows, batch.created_count, batch.failed_count) == (
        2,
        2,
        1,
        1,
    )
    assert [(error["row"], error["code"]) for error in batch.errors] == [(3, "INVALID_AMOUNT")]


def test_todas_las_filas_invalidas_fallan_sin_registrar_transacciones_ni_cambiar_saldo(
    api, db, user
):  # noqa: F811
    wallet = make_wallet(db, user)
    db.commit()
    initial_balance = wallet.current_balance

    response = upload(
        api,
        csv_bytes(
            f"{TODAY},-5,GASTO,Negativo,,,",
            f"{TODAY},10,TRANSFERENCIA,Tipo inválido,,,",
        ),
    )

    assert response.status_code == 202
    batch = batch_of(db, response)
    assert batch.status == ImportStatus.FAILED
    assert (batch.total_rows, batch.processed_rows, batch.created_count, batch.failed_count) == (
        2,
        2,
        0,
        2,
    )
    assert [error["code"] for error in batch.errors] == ["INVALID_AMOUNT", "INVALID_TYPE"]
    assert transactions(db, user) == []
    db.refresh(wallet)
    assert wallet.current_balance == initial_balance


def test_importa_con_plantilla_y_valores_por_defecto(api, db, user):  # noqa: F811
    response = upload(api, csv_bytes(f"{TODAY},7,GASTO,Taxi,,,"))
    assert response.status_code == 202
    batch = batch_of(db, response)
    assert (batch.status, batch.created_count, batch.fallback_count) == (
        ImportStatus.COMPLETED, 1, 1,
    )
    tx = transactions(db, user)[0]
    assert (tx.wallet.name, tx.currency.value, tx.category.name) == ("Efectivo", "PEN", "Otros")


@pytest.mark.parametrize(
    ("row", "category_name", "fallback_count"),
    [
        (f"{TODAY},200,INGRESO,Premio,Alimentacion,,", "Alimentación", 0),
        (f"{TODAY},200,INGRESO,Premio,,,,", "Otros", 1),
    ],
)
def test_ingresos_importados_respetan_categoria_y_aplican_fallback(
    api, db, user, row, category_name, fallback_count
):  # noqa: F811
    response = upload(api, csv_bytes(row))

    assert response.status_code == 202
    batch = batch_of(db, response)
    tx = transactions(db, user)[0]
    assert batch.fallback_count == fallback_count
    assert tx.type == TransactionType.INGRESO
    assert tx.category.name == category_name


def test_xlsx_con_columnas_reordenadas_es_rechazado(api, db):
    header = "Detalle,Movimiento,Importe,Día,Moneda,Monedero,Categoría"
    data = xlsx_bytes(
        [["Taxi", "GASTO", 7, TODAY, "PEN", "Efectivo", "Transporte"]],
        header=header,
    )
    response = upload(api, data, "x.xlsx")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_FILE_FORMAT"
    assert response.json()["error"]["message"] == (
        "El archivo no respeta la plantilla de KhipuBot. "
        "Descarga la plantilla e inténtalo de nuevo."
    )
    assert db.scalars(select(ImportBatch)).first() is None


@pytest.mark.parametrize(
    "header",
    [
        "fecha,monto,tipo,categoria,monedero,moneda",
        "fecha,monto,monto,concepto,categoria,monedero,moneda",
    ],
)
def test_api_rechaza_encabezados_incompletos_o_repetidos(api, header):
    response = upload(api, csv_bytes(f"{TODAY},5,GASTO,Pan", header=header))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_FILE_FORMAT"
    assert response.json()["error"]["message"] == (
        "El archivo no respeta la plantilla de KhipuBot. "
        "Descarga la plantilla e inténtalo de nuevo."
    )


def test_recupera_importacion_interrumpida_sin_duplicar_lo_confirmado(
    api, db, user, monkeypatch
):
    wallet = make_wallet(db, user)
    db.commit()
    monkeypatch.setattr(service, "CHUNK_SIZE", 1)
    commit_chunk = service._commit_chunk
    calls = 0

    def interrupt_on_second_chunk(ctx, chunk):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("interrupción de prueba")
        return commit_chunk(ctx, chunk)

    monkeypatch.setattr(service, "_commit_chunk", interrupt_on_second_chunk)
    data = csv_bytes(
        f"{TODAY},10,GASTO,Primero,,Monedero PEN,PEN",
        f"{TODAY},20,GASTO,Segundo,,Monedero PEN,PEN",
    )
    first = upload(api, data)
    interrupted = batch_of(db, first)
    assert interrupted.status == ImportStatus.PARTIAL
    assert interrupted.processed_rows == 1
    assert interrupted.errors[-1]["code"] == "BATCH_INTERRUPTED"
    db.expire_all()
    assert db.get(Wallet, wallet.wallet_id).current_balance == Decimal("990.00")

    monkeypatch.setattr(service, "_commit_chunk", commit_chunk)
    second = upload(api, data)
    resumed = batch_of(db, second)
    assert resumed.status == ImportStatus.COMPLETED
    assert (resumed.created_count, resumed.duplicated_count) == (1, 1)
    db.expire_all()
    assert db.get(Wallet, wallet.wallet_id).current_balance == Decimal("970.00")
    assert len(transactions(db, user)) == 2


def test_detalle_y_listado_de_importaciones_aislados_por_usuario(api, db, user):
    from app.entities import User

    created = upload(api, csv_bytes(f"{TODAY},10,GASTO,Pan,,,"))
    batch_id = created.json()["id"]
    other_user = User(
        name="Otra",
        surname="Persona",
        email="otra@example.com",
        password="x",
    )
    db.add(other_user)
    db.commit()
    api.app.dependency_overrides[get_current_session] = lambda: CurrentSession(
        user=other_user, session_id="other", last_activity_at=datetime.now(UTC)
    )

    assert api.get(f"/api/v1/transactions/import/{batch_id}").status_code == 404
    assert api.get("/api/v1/transactions/import").json()["data"] == []


def test_importacion_a_escala_con_decimales_conserva_saldos(api, db, user):
    pen_wallet = make_wallet(db, user, Currency.PEN)
    usd_wallet = make_wallet(db, user, Currency.USD)
    db.commit()
    rows = []
    expected_balances = {
        "PEN": Decimal("1000.00"),
        "USD": Decimal("1000.00"),
    }
    for index in range(parser.MAX_ROWS):
        wallet = "Monedero PEN" if index % 2 == 0 else "Monedero USD"
        currency = "PEN" if index % 2 == 0 else "USD"
        tx_type = "INGRESO" if index % 4 < 2 else "GASTO"
        amount = Decimal(index % 100 + 1) / 100
        expected_balances[currency] += amount if tx_type == "INGRESO" else -amount
        rows.append(f"{TODAY},{amount:.2f},{tx_type},Fila {index},,{wallet},{currency}")

    response = upload(api, csv_bytes(*rows))

    assert response.status_code == 202
    batch = batch_of(db, response)
    assert batch.status == ImportStatus.COMPLETED
    assert (batch.total_rows, batch.processed_rows, batch.created_count, batch.failed_count) == (
        parser.MAX_ROWS,
        parser.MAX_ROWS,
        parser.MAX_ROWS,
        0,
    )
    db.expire_all()
    assert db.get(Wallet, pen_wallet.wallet_id).current_balance == expected_balances["PEN"]
    assert db.get(Wallet, usd_wallet.wallet_id).current_balance == expected_balances["USD"]


def test_presupuesto_y_alertas_solo_consideran_gastos_importados(
    api, db, user, monkeypatch
):
    from tests.sqlite_db import make_budget

    monkeypatch.setattr(alerts_service, "today_lima", date.today)
    category = Category(user_id=user.user_id, name="Import Food")
    db.add(category)
    wallet = make_wallet(db, user)
    db.commit()
    budget = make_budget(
        db,
        user,
        category,
        thresholds=(80,),
        amount="100",
        start_date=date.today() - timedelta(days=1),
    )
    response = upload(
        api,
        csv_bytes(
            f"{TODAY},80,GASTO,Almuerzo,Import Food,Monedero PEN,PEN",
            f"{TODAY},500,INGRESO,Devolución,Import Food,Monedero PEN,PEN",
        ),
    )

    assert response.status_code == 202
    batch = batch_of(db, response)
    assert batch.status == ImportStatus.COMPLETED
    imported = transactions(db, user)
    expense = next(tx for tx in imported if tx.type == TransactionType.GASTO)
    income = next(tx for tx in imported if tx.type == TransactionType.INGRESO)
    assert expense.category_id == category.category_id
    assert income.category_id == category.category_id
    assert db.query(Alert).count() == 1
    from app.entities import Notification

    assert db.query(Notification).count() == 1
    consumed = budgets_repository.consumed_in_period(db, budget, date.today(), date.today())
    assert consumed == Decimal("80.00")
    db.expire_all()
    assert db.get(Wallet, wallet.wallet_id).current_balance == Decimal("1420.00")


def test_preview_rechaza_encabezados_alterados(api):
    response = api.post(
        "/api/v1/transactions/import/preview",
        files={
            "file": (
                "x.csv",
                csv_bytes(f"{TODAY},7,GASTO,Taxi", header=OTHER_HEADER),
                "text/csv",
            )
        },
    )
    assert (response.status_code, response.json()["error"]["code"]) == (
        422,
        "INVALID_FILE_FORMAT",
    )
    assert response.json()["error"]["message"] == (
        "El archivo no respeta la plantilla de KhipuBot. "
        "Descarga la plantilla e inténtalo de nuevo."
    )


def test_listado_y_detalle_en_ruta_de_transacciones(api, db, user):  # noqa: F811
    created = upload(api, csv_bytes(f"{TODAY},3,GASTO,Pan,,,"))
    listed = api.get("/api/v1/transactions/import")
    assert listed.status_code == 200
    assert [b["id"] for b in listed.json()["data"]] == [created.json()["id"]]
    batch = api.get(f"/api/v1/transactions/import/{created.json()['id']}")
    assert (batch.status_code, batch.json()["status"], batch.json()["processed_rows"]) == (
        200,
        "COMPLETED",
        1,
    )

    tx = transactions(db, user)[0]
    detail = api.get(f"/api/v1/transactions/{tx.transaction_id}")
    assert (detail.status_code, detail.json()["source"]) == (200, "IMPORT")


def test_consulta_de_estado_retorna_progreso_y_no_expone_archivo(api, db, user):
    batch = ImportBatch(
        user_id=user.user_id,
        filename="movimientos.csv",
        file_hash="hash-del-archivo",
        status=ImportStatus.PROCESSING,
        total_rows=10,
        processed_rows=4,
        created_count=3,
        duplicated_count=1,
    )
    db.add(batch)
    db.commit()

    response = api.get(f"/api/v1/transactions/import/{batch.batch_id}")

    assert response.status_code == 200
    payload = response.json()
    assert (payload["status"], payload["total_rows"], payload["processed_rows"]) == (
        "PROCESSING",
        10,
        4,
    )
    assert "file_hash" not in payload
    assert "file" not in payload


def test_importacion_no_deja_archivo_en_directorio_de_trabajo(
    api, db, user, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    data = csv_bytes(f"{TODAY},10,GASTO,Pan,,,")

    response = upload(api, data)

    assert response.status_code == 202
    batch = batch_of(db, response)
    assert batch.file_hash == hashlib.sha256(data).hexdigest()
    assert list(tmp_path.iterdir()) == []
