"""Contratos de la API del CU09."""

from __future__ import annotations

import uuid

from pydantic import BaseModel

from app.entities import ImportBatch
from app.modules.alerts.schemas import iso_utc


class RowErrorOut(BaseModel):
    row: int
    code: str
    message: str


class ImportBatchOut(BaseModel):
    id: uuid.UUID
    filename: str
    status: str
    total_rows: int
    processed_rows: int
    created: int
    duplicated: int
    failed: int
    assigned_to_others: int
    errors: list[RowErrorOut]
    created_at: str
    finished_at: str | None

    @classmethod
    def of(cls, batch: ImportBatch) -> ImportBatchOut:
        return cls(
            id=batch.batch_id,
            filename=batch.filename,
            status=batch.status.value,
            total_rows=batch.total_rows,
            processed_rows=batch.processed_rows,
            created=batch.created_count,
            duplicated=batch.duplicated_count,
            failed=batch.failed_count,
            assigned_to_others=batch.fallback_count,
            errors=[RowErrorOut(**error) for error in batch.errors],
            created_at=iso_utc(batch.created_at),
            finished_at=iso_utc(batch.finished_at) if batch.finished_at else None,
        )


class ImportBatchList(BaseModel):
    data: list[ImportBatchOut]


class ImportPreviewOut(BaseModel):
    headers: list[str]
    sample_rows: list[list[str]]
