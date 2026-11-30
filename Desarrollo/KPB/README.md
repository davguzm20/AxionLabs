# KhipuBot (KPB)

Asistente inteligente de finanzas personales. El usuario registra ingresos y gastos
conversando con un chat, y KhipuBot interpreta lo que escribe, dicta o fotografía.

Proyecto de **AxionLabs**.

## Qué hace

- **Registro por texto, voz y foto de comprobante** (IA + OCR con OpenAI Vision).
- **Monederos** virtuales en soles (PEN) y dólares (USD).
- **Categorías** con clasificación automática.
- **Presupuestos** por categoría y **alertas** de consumo en tiempo real.
- **Historial** de movimientos con corrección de categoría y concepto.

## Arquitectura

| Capa | Tecnología | Despliegue |
|---|---|---|
| Frontend | React + TypeScript, Vite, Tailwind, TanStack Query | Vercel |
| Backend | Python, FastAPI, SQLAlchemy | Render |
| Base de datos | PostgreSQL (Neon) | Neon |
| Sesiones / caché | Redis (Upstash) | Upstash |
| IA | OpenAI (texto y visión) | API de OpenAI |

```
Navegador ──► Frontend (Vercel) ──► Backend FastAPI (Render) ──► Neon (Postgres)
                                                              ├─► Upstash (Redis)
                                                              └─► OpenAI
```

## Estructura del repositorio

```
Desarrollo/KPB/Implementacion/
├── Backend/    API FastAPI (app/, tests/, .env.example)
└── Frontend/   Aplicación web (src/, public/, .env.example)
```

## Requisitos

- Python 3.12 o superior y [uv](https://docs.astral.sh/uv/)
- Node.js 20 o superior y npm
- Cuentas y credenciales de Neon, Upstash y OpenAI

---

## Variables de entorno

Los archivos `.env` **no se suben al repositorio**. Cada carpeta trae un
`.env.example` que sirve de plantilla.

### Backend (`Backend/.env`)

| Variable | Descripción |
|---|---|
| `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, `PGSSLMODE`, `PGCHANNELBINDING` | Conexión a Neon (Connect > rama > "Parameters only") |
| `CORS_ORIGINS` | Orígenes permitidos, separados por comas y **sin barra final** |
| `JWT_SECRET` | Mínimo 32 caracteres aleatorios |
| `REDIS_URL` | URL de Upstash con TLS (`rediss://...`) |
| `OPENAI_API_KEY` | Clave real de OpenAI. Si falta o vale `mock`, el OCR responde 503 `OCR_UNAVAILABLE` |
| `OPENAI_TEXT_MODEL` | Modelo de texto (por defecto `gpt-4o-mini`) |
| `OPENAI_VISION_MODEL` | Modelo de visión (por defecto `gpt-4o-mini`) |
| `OPENAI_VISION_TIMEOUT_SECONDS` | Tiempo máximo de la llamada de visión (por defecto `30`) |

Para generar el `JWT_SECRET`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### Frontend (`Frontend/.env.local`)

| Variable | Descripción |
|---|---|
| `VITE_API_BASE_URL` | URL base de la API. Debe terminar en `/api/v1` y no llevar barra final |

Ejemplos:

```
# Backend local
VITE_API_BASE_URL=http://localhost:8000/api/v1

# Backend desplegado
VITE_API_BASE_URL=https://axionlabs-oclp.onrender.com/api/v1
```

> Vite lee los archivos `.env` solo al arrancar. Si cambias una variable,
> detén el servidor (`Ctrl+C`) y vuelve a ejecutar `npm run dev`.

---

## Correr en local

### 1. Backend

```bash
cd Desarrollo/KPB/Implementacion/Backend
cp .env.example .env        # en Windows: copy .env.example .env
# edita .env con tus credenciales

python -m uv sync
python -m uv run uvicorn app.main:app --reload --port 8000
```

Verifica que está activo:

- `http://localhost:8000/health` debe responder `"status": "ok"`, `"vision": "openai"` y la versión.
- `http://localhost:8000/docs` abre la documentación interactiva (Swagger).

### 2. Frontend

En otra terminal:

```bash
cd Desarrollo/KPB/Implementacion/Frontend
npm install
cp .env.example .env.local  # en Windows: copy .env.example .env.local
# edita VITE_API_BASE_URL (backend local o desplegado)

npm run dev
```

La aplicación queda en `http://localhost:5173`.

Para que el frontend local pueda hablar con el backend, `CORS_ORIGINS` del backend
debe incluir `http://localhost:5173`.

---

## Pruebas

```bash
# Backend
cd Backend
python -m uv run pytest -q
python -m uv run python -m compileall -q app

# Frontend
cd Frontend
npm run test
npm run build
```

Las pruebas del frontend usan MSW para simular la API. Esos mocks **no se
activan en el navegador**: la aplicación siempre consume la API configurada en
`VITE_API_BASE_URL`.

---

## Despliegue

El despliegue es automático: cada `git push` a la rama configurada dispara un
nuevo deploy en Render y en Vercel.

### Backend en Render

1. Crea un **Web Service** conectado al repositorio.
2. Configura el directorio raíz en `Desarrollo/KPB/Implementacion/Backend`.
3. Comandos (ajústalos si tu servicio ya tiene otros):
   - Build: `pip install uv && uv sync`
   - Start: `uv run uvicorn app.main:app --host 0.0.0.0 --port $PORT`
4. En **Environment**, carga **todas** las variables del backend de la tabla anterior.
5. En `CORS_ORIGINS` incluye la URL de Vercel y, si lo necesitas, `http://localhost:5173`:

   ```
   CORS_ORIGINS=https://kpb-frontend.vercel.app,http://localhost:5173
   ```

6. Cuando termine el deploy, abre `https://<tu-servicio>.onrender.com/health` y
   confirma el campo `version`. Si no aparece o es antigua, Render sigue con el código viejo.

> En el plan gratuito de Render el servicio se duerme tras un rato sin tráfico.
> La primera petición puede tardar 30 a 60 segundos.

### Frontend en Vercel

1. Importa el repositorio como proyecto.
2. Configura el directorio raíz en `Desarrollo/KPB/Implementacion/Frontend`.
3. Framework: **Vite**. Build: `npm run build`. Salida: `dist`.
4. En **Environment Variables** agrega solo:

   ```
   VITE_API_BASE_URL=https://<tu-servicio>.onrender.com/api/v1
   ```

5. Redespliega después de cambiar la variable: Vite la incluye al compilar.

### Orden recomendado

1. Despliega el backend y comprueba `/health`.
2. Actualiza `CORS_ORIGINS` con la URL final del frontend.
3. Despliega el frontend con `VITE_API_BASE_URL` apuntando al backend.

---

## Solución de problemas

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| El frontend llama a `localhost:5173/api/v1/...` y devuelve 404 | `VITE_API_BASE_URL` no se está leyendo | Revisa el nombre exacto (`VITE_API_BASE_URL`), que `.env.local` esté junto a `package.json` y reinicia `npm run dev` |
| Error de CORS en la consola | El origen no está en `CORS_ORIGINS` | Agrégalo sin barra final y redespliega el backend |
| El OCR devuelve 503 `OCR_UNAVAILABLE` | Falta `OPENAI_API_KEY`, vale `mock` o la API falló | Revisa la clave y los logs del backend |
| La app muestra datos antiguos o falsos | Backend viejo en Render, o service worker en caché | Verifica `/health`, desregistra el service worker (DevTools > Application > Service Workers) y recarga con `Ctrl+Shift+R` |
| `/health` sin campo `version` | El servicio corre código anterior | Haz push y espera a que termine el deploy |
| La primera petición tarda mucho | Render gratuito dormido | Espera y reintenta |

## Seguridad

- Nunca subas archivos `.env*` ni claves al repositorio.
- No compartas `JWT_SECRET`, `OPENAI_API_KEY`, `REDIS_URL` ni las credenciales de Neon.
- Si una clave se expone, rótala de inmediato en el servicio correspondiente.
