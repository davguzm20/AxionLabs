from datetime import date, datetime
from decimal import Decimal
import uuid
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.entities import Transaction
from app.entities import SourceType, TransactionStatus, TransactionType
from app.integrations.ai import extractor
from app.integrations.ai.extractor import ExtractedData
from app.modules.categories.schemas import CategorySuggested, CategorySuggestResponse
from app.modules.transactions import service
from app.modules.transactions.schemas import TextTransactionRequest
from tests.sqlite_db import engine, make_category, make_user, make_wallet


def test_text_preview_extracts_without_persisting_a_transaction(engine, monkeypatch) -> None:
    with Session(engine) as db:
        user = make_user(db)
        wallet = make_wallet(db, user)
        category = make_category(db, "Alimentación")
        category.user_id = user.user_id
        db.commit()
        starting_balance = wallet.current_balance

        monkeypatch.setattr(
            service,
            "extract_transaction_from_text",
            lambda **_: ExtractedData(
                type="EXPENSE",
                amount=Decimal("18.50"),
                currency="PEN",
                concept="almuerzo",
                merchant="Restaurante",
                transaction_date=date(2026, 11, 14),
                confidence=0.92,
            ),
        )
        monkeypatch.setattr(
            service.categories_service,
            "suggest_category",
            lambda *_: CategorySuggestResponse(
                category=CategorySuggested(id=category.category_id, name=category.name, icon="tag"),
                confidence=0.92,
                reason="mock",
                needs_review=False,
            ),
        )

        preview = service.create_text_preview(
            db, user, TextTransactionRequest(text="gasté 18.50 en almuerzo")
        )

        assert db.scalar(select(func.count()).select_from(Transaction)) == 0
        assert db.get(type(wallet), wallet.wallet_id).current_balance == starting_balance

    assert preview.wallet_id == wallet.wallet_id
    assert preview.extracted.amount == "18.50"
    assert preview.extracted.category is not None
    assert preview.extracted.category.id == category.category_id


def test_text_preview_requires_a_positive_amount(engine, monkeypatch) -> None:
    with Session(engine) as db:
        user = make_user(db)
        make_wallet(db, user)
        db.commit()
        monkeypatch.setattr(
            service,
            "extract_transaction_from_text",
            lambda **_: ExtractedData(
                type="EXPENSE",
                amount=None,
                currency="PEN",
                concept="almuerzo",
                merchant=None,
                transaction_date=date(2026, 11, 14),
                confidence=0.1,
            ),
        )
        monkeypatch.setattr(
            service.categories_service,
            "suggest_category",
            lambda *_: pytest.fail("No se debe clasificar un texto sin monto"),
        )

        with pytest.raises(AppError) as error:
            service.create_text_preview(db, user, TextTransactionRequest(text="compré un menú"))

    assert error.value.code == "AMOUNT_NOT_DETECTED"
    assert error.value.details == [{"field": "amount", "message": "El monto es obligatorio."}]


@pytest.mark.parametrize(
    "text",
    ["gané 200 en la lotería", "gane 200 en la loteria"],
)
def test_lottery_income_preview_has_no_category(engine, monkeypatch, text) -> None:
    with Session(engine) as db:
        user = make_user(db)
        make_wallet(db, user)
        db.commit()
        monkeypatch.setattr(
            service,
            "extract_transaction_from_text",
            lambda **kwargs: extractor._extract_with_mock(
                kwargs["text"], "2026-11-14", kwargs["default_currency"]
            ),
        )
        monkeypatch.setattr(
            service.categories_service,
            "suggest_category",
            lambda *_: pytest.fail("No se debe sugerir categoría para un ingreso"),
        )

        preview = service.create_text_preview(db, user, TextTransactionRequest(text=text))

    assert preview.extracted.type == "INCOME"
    assert preview.extracted.amount == "200.00"
    assert preview.extracted.category is None


def test_clear_expense_keeps_its_category(engine, monkeypatch) -> None:
    with Session(engine) as db:
        user = make_user(db)
        make_wallet(db, user)
        category = make_category(db, "Alimentación")
        category.user_id = user.user_id
        db.commit()
        monkeypatch.setattr(
            service,
            "extract_transaction_from_text",
            lambda **kwargs: extractor._extract_with_mock(
                kwargs["text"], "2026-11-14", kwargs["default_currency"]
            ),
        )
        monkeypatch.setattr(
            service.categories_service,
            "suggest_category",
            lambda *_: CategorySuggestResponse(
                category=CategorySuggested(
                    id=category.category_id, name=category.name, icon="tag"
                ),
                confidence=0.92,
                reason="mock",
                needs_review=False,
            ),
        )

        preview = service.create_text_preview(
            db, user, TextTransactionRequest(text="gasté 15 en menú")
        )

    assert preview.extracted.type == "EXPENSE"
    assert preview.extracted.category is not None
    assert preview.extracted.category.id == category.category_id


def test_history_lists_income_without_category_and_category_filter_excludes_it(engine) -> None:
    with Session(engine) as db:
        user = make_user(db)
        wallet = make_wallet(db, user)
        transaction = Transaction(
            user_id=user.user_id,
            wallet_id=wallet.wallet_id,
            category_id=None,
            amount=Decimal("200.00"),
            type=TransactionType.INGRESO,
            currency=wallet.currency,
            concept="Premio de lotería",
            transacted_at=datetime(2026, 11, 14, 12, tzinfo=ZoneInfo("America/Lima")),
            status=TransactionStatus.CONFIRMADA,
            source_type=SourceType.TEXTO,
        )
        db.add(transaction)
        db.commit()

        listed = service.list_transactions(db, user, tx_type="INCOME")
        filtered = service.list_transactions(
            db,
            user,
            tx_type="INCOME",
            category_id=uuid.uuid4(),
        )

    assert len(listed.data) == 1
    assert listed.data[0].category is None
    assert filtered.data == []


def test_text_preview_replies_to_a_pure_greeting_without_calling_ai(engine, monkeypatch) -> None:
    with Session(engine) as db:
        user = make_user(db)
        db.commit()
        monkeypatch.setattr(
            service,
            "extract_transaction_from_text",
            lambda **_: pytest.fail("Un saludo no debe invocar la IA"),
        )

        with pytest.raises(AppError) as error:
            service.create_text_preview(db, user, TextTransactionRequest(text="¡Buenos días!"))

    assert error.value.code == "GREETING_ONLY"


def test_text_extraction_route_is_registered() -> None:
    from fastapi.testclient import TestClient

    from app.database import get_db
    from app.integrations.redis.sessions import get_session_store
    from app.modules.auth.deps import get_jwt_secret
    from app.modules.transactions.router import extractions_router
    from app.main import app

    assert any(
        getattr(route, "path", None) == "/extractions/text"
        for route in extractions_router.routes
    )
    # Una solicitud sin sesión debe llegar al guard de autenticación, no a 404.
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[get_session_store] = lambda: None
    app.dependency_overrides[get_jwt_secret] = lambda: "x" * 32
    try:
        response = TestClient(app).post(
            "/api/v1/extractions/text", json={"text": "menú 20"}
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 401
