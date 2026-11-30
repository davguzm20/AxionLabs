import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse

from app.config import get_settings, normalize_cors_origins
from app.core.errors import register_error_handlers
from app.modules.alerts.router import router as thresholds_router
from app.modules.auth.router import preferences_router, router as auth_router
from app.modules.budgets.router import router as budgets_router
from app.modules.categories.router import router as categories_router
from app.modules.imports.router import router as imports_router
from app.modules.notifications.router import router as notifications_router
from app.modules.transactions.router import extractions_router, router as transactions_router
from app.modules.wallets.router import router as wallets_router
from fastapi.openapi.utils import get_openapi

logger = logging.getLogger(__name__)
API_VERSION = "0.1.1"


@asynccontextmanager
async def lifespan(_: FastAPI):
    logger.info("Starting KhipuBot API version=%s vision=openai", API_VERSION)
    yield

# Metadatos OpenAPI para documentación interactiva en Swagger (/docs) y ReDoc (/redoc)
API_DESCRIPTION = """
**KhipuBot API** es el backend REST para el asistente inteligente de finanzas personales.

### Autenticación
Todos los endpoints protegidos requieren el encabezado HTTP:
`Authorization: Bearer <access_token>` (obtenido mediante `/api/v1/auth/login` o `/api/v1/auth/register`).

### Casos de Uso cubiertos
- **CU01:** Registro, inicio de sesión, cierre de sesión y perfil.
- **CU02:** Registro de transacciones mediante texto en lenguaje natural (IA).
- **CU03:** Registro de transacciones mediante voz (transcripción + confirmación).
- **CU04:** Registro de transacciones mediante foto de comprobante / OCR (visión + confirmación).
- **CU05:** Clasificación automática de categorías con IA y administración de catálogo.
- **CU06:** Creación y consulta de monederos virtuales.
- **CU07:** Definición de presupuestos (topes de gasto) y cálculo de impacto.
- **CU08:** Gestión de umbrales de alerta y notificaciones en tiempo real (SSE).
- **CU09:** Importación de transacciones desde plantillas Excel/CSV en segundo plano.
"""

OPENAPI_TAGS = [
    {
        "name": "auth",
        "description": "CU01 — Registro de cuentas, autenticación JWT, cierre de sesión y perfil.",
    },
    {
        "name": "transactions",
        "description": "CU02, CU03 y CU04 — Registro por texto natural, voz y comprobantes OCR; consulta y corrección.",
    },
    {
        "name": "categories",
        "description": "CU05 — Clasificación automática con IA y gestión de categorías del sistema y de usuario.",
    },
    {
        "name": "wallets",
        "description": "CU06 — Creación, listado y consulta de monederos virtuales (PEN / USD).",
    },
    {
        "name": "budgets",
        "description": "CU07 — Topes de gasto por categoría, periodos y evaluación de consumo.",
    },
    {
        "name": "thresholds",
        "description": "CU08 — Configuración de porcentajes de umbral de alerta por presupuesto.",
    },
    {
        "name": "notifications",
        "description": "CU08 — Listado, lectura y transmisión de alertas en tiempo real (SSE).",
    },
    {
        "name": "imports",
        "description": "CU09 — Importación de transacciones desde Excel/CSV.",
    },
]

app = FastAPI(
    title="KhipuBot API",
    version=API_VERSION,
    description=API_DESCRIPTION,
    openapi_tags=OPENAPI_TAGS,
    lifespan=lifespan,
    contact={
        "name": "AxionLabs — Proyecto KhipuBot",
    },
)

app.openapi_version = "3.0.3"


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
        openapi_version=app.openapi_version,
        tags=OPENAPI_TAGS,
        contact={
            "name": "AxionLabs — Proyecto KhipuBot",
        },
    )

    def fix_file_fields(obj):
        if isinstance(obj, dict):
            if (
                obj.get("type") == "string"
                and obj.get("contentMediaType") == "application/octet-stream"
            ):
                obj.pop("contentMediaType", None)
                obj["format"] = "binary"

            for value in obj.values():
                fix_file_fields(value)

        elif isinstance(obj, list):
            for item in obj:
                fix_file_fields(item)

    fix_file_fields(schema)

    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = custom_openapi

app.add_middleware(
    CORSMiddleware,
    allow_origins=normalize_cors_origins(get_settings().cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Registro de manejadores de error globales de la API
register_error_handlers(app)

# Registro de módulos funcionales (CU)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(preferences_router, prefix="/api/v1")
app.include_router(categories_router, prefix="/api/v1")
# Antes que transactions: si no, GET /transactions/import se toma como {transaction_id}.
app.include_router(imports_router, prefix="/api/v1")
app.include_router(transactions_router, prefix="/api/v1")
app.include_router(extractions_router, prefix="/api/v1")
app.include_router(budgets_router, prefix="/api/v1")
app.include_router(thresholds_router, prefix="/api/v1")
app.include_router(notifications_router, prefix="/api/v1")
app.include_router(wallets_router, prefix="/api/v1")


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse("/docs", status_code=302)


@app.get("/health")
def health() -> dict[str, str]:
    """Health check del servicio. No consulta la base de datos."""
    return {
        "status": "ok",
        "service": "kpb-backend",
        "vision": "openai",
        "version": API_VERSION,
    }
