"""Rutas del CU09: /transactions/import."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.integrations.redis.rate_limit import RateLimiter, get_rate_limiter
from app.modules.auth.deps import CurrentSession, get_current_session
from app.modules.imports import parser, service
from app.modules.imports.schemas import ImportBatchList, ImportBatchOut, ImportPreviewOut


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/transactions/import", tags=["imports"], dependencies=[Depends(_no_store)])
DbSession = Annotated[Session, Depends(get_db)]
Current = Annotated[CurrentSession, Depends(get_current_session)]


@router.post(
    "/preview",
    response_model=ImportPreviewOut,
    summary="Vista previa: columnas y filas de muestra (no guarda nada)",
)
def preview_import(
    current: Current,
    file: Annotated[UploadFile, File(description="Archivo .xlsx o .csv (máx. 5 MB).")],
) -> ImportPreviewOut:
    data = file.file.read(parser.MAX_FILE_BYTES + 1)
    del current  # solo exige sesión
    preview = service.preview_import(file.filename, data)
    return ImportPreviewOut(headers=preview.headers, sample_rows=preview.sample_rows)


@router.post(
    "",
    response_model=ImportBatchOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Importar transacciones desde Excel/CSV (CU09)",
)
def create_import(
    background: BackgroundTasks,
    response: Response,
    db: DbSession,
    current: Current,
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    file: Annotated[
    UploadFile,
    File(description="Plantilla .xlsx o .csv (máx. 5 MB y 1000 filas).")
    ],
    mapping: Annotated[
        str | None,
        Form(description='JSON campo -> columna, p. ej. {"fecha": "Fecha", "monto": "Importe"}.'),
    ] = None,
) -> ImportBatchOut:
    data = file.file.read(parser.MAX_FILE_BYTES + 1)
    batch, parsed = service.start_import(
        db, current.user, file.filename, data, limiter, service.parse_mapping(mapping)
    )
    background.add_task(
        service.run_import, batch.batch_id, current.user.user_id, parsed.rows, parsed.errors
    )
    response.headers["Location"] = f"/api/v1/transactions/import/{batch.batch_id}"
    return ImportBatchOut.of(batch)


@router.get("", response_model=ImportBatchList, summary="Historial de importaciones")
def list_imports(db: DbSession, current: Current) -> ImportBatchList:
    return ImportBatchList(data=service.list_batches(db, current.user))


@router.get("/{batch_id}", response_model=ImportBatchOut, summary="Estado de una importación")
def get_import(batch_id: uuid.UUID, db: DbSession, current: Current) -> ImportBatchOut:
    return service.get_batch(db, current.user, batch_id)
