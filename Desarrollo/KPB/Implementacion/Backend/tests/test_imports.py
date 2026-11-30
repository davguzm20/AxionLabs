"""Pruebas del CU09 (importación de transacciones) sobre SQLite en memoria."""

from __future__ import annotations

import io
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.database import get_db
from app.entities import (
    Currency,
    ImportBatch,
    ImportStatus,
    SourceType,
    Transaction,
    TransactionType,
    Wallet,
)
from app.integrations.redis.notifications import NotificationBus
from app.integrations.redis.rate_limit import RateLimiter, get_rate_limiter
from app.main import app
from app.modules.auth.deps import CurrentSession, get_current_session
from app.modules.imports import parser, service
from tests.sqlite_db import db, engine, make_user, make_wallet  # noqa: F401

HEADER = "fecha,monto,tipo,concepto,categoria,monedero,moneda"
TODAY = date.today().strftime("%d/%m/%Y")


def csv_bytes(*rows: str, header: str = HEADER) -> bytes:
    return "\n".join([header, *rows]).encode()


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
def test_parser_rechaza_encabezados_incorrectos():
    with pytest.raises(AppError) as error:
        parser.parse_file("a.csv", csv_bytes(f"{TODAY},10,GASTO,pan,,,", header="a,b,c"))
    assert error.value.code == "INVALID_FILE_FORMAT"


def test_parser_rechaza_xlsx_falso():
    with pytest.raises(AppError) as error:
        parser.parse_file("a.xlsx", b"no es un zip")
    assert error.value.status_code == 415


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


def test_filas_identicas_se_crean_y_reimportar_no_duplica(api, db, user):  # noqa: F811
    data = csv_bytes(f"{TODAY},10,GASTO,Pan,,,", f"{TODAY},10,GASTO,Pan,,,")

    first = upload(api, data)
    assert first.status_code == 202
    assert first.headers["Location"].endswith(first.json()["id"])
    batch = batch_of(db, first)
    assert (batch.status, batch.created_count) == (ImportStatus.COMPLETED, 2)

    second = upload(api, data)
    batch = batch_of(db, second)
    assert (batch.created_count, batch.duplicated_count) == (0, 2)
    assert len(transactions(db, user)) == 2
    assert all(t.source_type == SourceType.IMPORTACION for t in transactions(db, user))


def test_crea_monedero_y_rechaza_moneda_distinta(api, db, user):  # noqa: F811
    response = upload(
        api,
        csv_bytes(f"{TODAY},100,INGRESO,Sueldo,,Ahorros,USD", f"{TODAY},5,GASTO,Taxi,,Ahorros,PEN"),
    )
    batch = batch_of(db, response)
    assert batch.status == ImportStatus.PARTIAL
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


def test_parser_solo_exige_columnas_obligatorias():
    parsed = parser.parse_file(
        "a.csv", csv_bytes(f"{TODAY},5,GASTO,Pan", header="fecha,monto,tipo,concepto")
    )
    row = parsed.rows[0]
    assert (row.category, row.wallet, row.currency) == (None, "Efectivo", "PEN")


def test_parser_mapping_invalido():
    data = csv_bytes(f"{TODAY},5,GASTO,Pan", header=OTHER_HEADER)
    for mapping in (
        {"fecha": "Día", "monto": "Importe", "tipo": "Movimiento"},  # falta concepto
        {"fecha": "Día", "monto": "Importe", "tipo": "Movimiento", "concepto": "No existe"},
        {"fecha": "Día", "monto": "Día", "tipo": "Movimiento", "concepto": "Detalle"},
        {"fecha": "Día", "monto": "Importe", "tipo": "Movimiento", "concepto": "Detalle", "x": "Día"},
    ):
        with pytest.raises(AppError) as error:
            parser.parse_file("a.csv", data, mapping)
        assert error.value.code == "INVALID_MAPPING"


def test_preview_devuelve_columnas_y_muestra_sin_guardar(api, db, user):  # noqa: F811
    data = csv_bytes(*[f"{TODAY},{i},GASTO,Pan" for i in range(1, 8)], header=OTHER_HEADER)
    response = api.post(
        "/api/v1/transactions/import/preview", files={"file": ("x.csv", data, "text/csv")}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["headers"] == OTHER_HEADER.split(",")
    assert len(body["sample_rows"]) == parser.PREVIEW_ROWS
    assert body["sample_rows"][0] == [TODAY, "1", "GASTO", "Pan"]
    assert db.scalars(select(ImportBatch)).first() is None


def test_preview_rechaza_formato(api):
    response = api.post(
        "/api/v1/transactions/import/preview", files={"file": ("x.pdf", b"%PDF", "x")}
    )
    assert response.status_code == 415


def test_importa_con_mapping_y_valores_por_defecto(api, db, user):  # noqa: F811
    mapping = {"fecha": "Día", "monto": "Importe", "tipo": "Movimiento", "concepto": "Detalle",
               "categoria": ""}
    response = api.post(
        "/api/v1/transactions/import",
        files={"file": ("x.csv", csv_bytes(f"{TODAY},7,GASTO,Taxi", header=OTHER_HEADER), "text/csv")},
        data={"mapping": json.dumps(mapping)},
    )
    assert response.status_code == 202
    batch = batch_of(db, response)
    assert (batch.status, batch.created_count, batch.fallback_count) == (
        ImportStatus.COMPLETED, 1, 1,
    )
    tx = transactions(db, user)[0]
    assert (tx.wallet.name, tx.currency.value, tx.category.name) == ("Efectivo", "PEN", "Otros")


@pytest.mark.parametrize(
    ("header", "row"),
    [
        (HEADER, f"{TODAY},200,INGRESO,Premio,Alimentacion,,"),
        ("fecha,monto,tipo,concepto,monedero,moneda", f"{TODAY},200,INGRESO,Premio,,"),
    ],
)
def test_ingresos_importados_ignoran_categoria_y_no_crean_fallback(
    api, db, user, header, row
):  # noqa: F811
    response = upload(
        api,
        csv_bytes(row, header=header),
    )

    assert response.status_code == 202
    batch = batch_of(db, response)
    tx = transactions(db, user)[0]
    assert batch.fallback_count == 0
    assert tx.type == TransactionType.INGRESO
    assert tx.category_id is None


def test_mapping_no_json_responde_422(api):
    response = api.post(
        "/api/v1/transactions/import",
        files={"file": ("x.csv", csv_bytes(f"{TODAY},7,GASTO,Taxi,,,"), "text/csv")},
        data={"mapping": "no-json"},
    )
    assert (response.status_code, response.json()["error"]["code"]) == (422, "INVALID_MAPPING")


def test_listado_y_detalle_en_ruta_de_transacciones(api, db, user):  # noqa: F811
    created = upload(api, csv_bytes(f"{TODAY},3,GASTO,Pan,,,"))
    listed = api.get("/api/v1/transactions/import")
    assert listed.status_code == 200
    assert [b["id"] for b in listed.json()["data"]] == [created.json()["id"]]

    tx = transactions(db, user)[0]
    detail = api.get(f"/api/v1/transactions/{tx.transaction_id}")
    assert (detail.status_code, detail.json()["source"]) == (200, "IMPORT")
