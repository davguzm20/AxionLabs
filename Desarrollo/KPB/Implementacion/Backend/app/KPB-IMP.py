"""=============================================================================
KPB-IMP: MÓDULO DE IMPORTACIÓN DE TRANSACCIONES (CU09)
=============================================================================
Este archivo representa el entregable oficial de Línea Base para el Caso de Uso CU09.

Objetivo:
Registrar en bloque los movimientos de una plantilla Excel (.xlsx) o CSV. El archivo
se valida al recibirlo (respuesta 202) y las filas se procesan en segundo plano por
bloques: se crean o reutilizan monederos, se asigna la categoría (o "Otros"), se
actualiza el saldo, se evalúan las alertas del CU08 y se evita duplicar filas ya
importadas mediante una huella por fila.

Módulos y componentes articulados:
- Lectura y validación: app.modules.imports.parser
- Proceso por bloques e idempotencia: app.modules.imports.service
- Acceso a datos: app.modules.imports.repository
- Rutas (/api/v1/imports): app.modules.imports.router
- Esquema de base de datos: migrations/KPB-IMP-001-importacion.sql
=============================================================================
"""

from app.modules.imports.parser import parse_file
from app.modules.imports.router import router
from app.modules.imports.service import row_hash, run_import, start_import

__all__ = [
    "parse_file",
    "router",
    "row_hash",
    "run_import",
    "start_import",
]
