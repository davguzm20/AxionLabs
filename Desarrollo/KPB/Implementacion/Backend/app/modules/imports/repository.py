"""Acceso a datos del CU09."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.entities import ImportBatch, ImportStatus, Transaction, Wallet

ACTIVE = (ImportStatus.PENDING, ImportStatus.PROCESSING)


def active_batches(db: Session, user_id: uuid.UUID) -> list[ImportBatch]:
    stmt = select(ImportBatch).where(
        ImportBatch.user_id == user_id, ImportBatch.status.in_(ACTIVE)
    )
    return list(db.scalars(stmt))


def get_batch(db: Session, user_id: uuid.UUID, batch_id: uuid.UUID) -> ImportBatch | None:
    stmt = select(ImportBatch).where(
        ImportBatch.batch_id == batch_id, ImportBatch.user_id == user_id
    )
    return db.scalars(stmt).first()


def list_batches(db: Session, user_id: uuid.UUID, limit: int = 20) -> list[ImportBatch]:
    stmt = (
        select(ImportBatch)
        .where(ImportBatch.user_id == user_id)
        .order_by(ImportBatch.created_at.desc())
        .limit(limit)
    )
    return list(db.scalars(stmt))


def lock_wallet_by_name(db: Session, user_id: uuid.UUID, name: str) -> Wallet | None:
    """Bloquea el monedero y recarga su saldo actual.

    populate_existing evita usar un saldo en memoria de un chunk anterior: entre
    commits otra petición (un gasto manual) pudo cambiarlo.
    """
    stmt = (
        select(Wallet)
        .where(Wallet.user_id == user_id, func.lower(Wallet.name) == name.lower())
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return db.scalars(stmt).first()


def existing_hashes(db: Session, user_id: uuid.UUID, hashes: list[str]) -> set[str]:
    if not hashes:
        return set()
    stmt = select(Transaction.external_hash).where(
        Transaction.user_id == user_id, Transaction.external_hash.in_(hashes)
    )
    return set(db.scalars(stmt))
