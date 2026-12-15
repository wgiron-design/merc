# Guía de Despliegue Gratuito: MERC V1.1 (Neon + Render + Cloudflare)

Esta guía despliega la **Plataforma MERC V1.1** de forma 100% gratuita en la nube usando tu repositorio [`https://github.com/wgiron-design/merc`](https://github.com/wgiron-design/merc):

- **Base de Datos (PostgreSQL + PostGIS + pgRouting + H3):** **Neon Free** (500 MB)
- **Backend (FastAPI + GDAL/ogr2ogr en Docker):** **Render Free Web Service**
- **Frontend (React + Vite + Proxy `/api/*`):** **Cloudflare Workers Static Assets** (cuenta Gmail conectada a Cloudflare)

> [!NOTE]
> El arranque local con `iniciar_merc.bat` (`127.0.0.1:8000` + `localhost:5433/merc`) sigue funcionando exactamente igual sin cambios.

---

## Paso 1 — Crear base de datos gratuita en Neon e importar `merc_neon.dump`

El script `.\despliegue\exportar_bd_neon.ps1` genera un dump limpio (`despliegue\merc_neon.dump`) excluyendo la tabla `public.caminos` (140 MB no usados por la app) y esquemas locales incompatibles (`tiger`, `topology`, `mobilitydb`, `pointcloud`), para que la base quepa cómodamente dentro de los **500 MB** gratuitos de Neon.

1. Ingresa a [neon.tech](https://neon.tech) con tu cuenta (puedes usar GitHub o Gmail) y crea un proyecto nuevo (por ejemplo `merc-prod`, región **US East**).
2. En el dashboard de Neon, copia la cadena de conexión **Connection string** (con `sslmode=require`), por ejemplo:
   ```text
   postgresql://neondb_owner:TU_PASSWORD@ep-xxxxx.us-east-2.aws.neon.tech/neondb?sslmode=require
   ```
3. Desde PowerShell en `c:\IA\MERC`, ejecuta:
   ```powershell
   .\despliegue\importar_bd_neon.ps1 -NeonUrl "postgresql://neondb_owner:TU_PASSWORD@ep-xxxxx.us-east-2.aws.neon.tech/neondb?sslmode=require"
   ```
   El script instala automáticamente `postgis`, `pgrouting`, `fuzzystrmatch`, `h3` y `h3_postgis`, restaura el dump y verifica los conteos de `territorio_municipios`, `rsh_hogares`, `rsh_personas` y `v_caminos_ruteo_pilotos`.

---

## Paso 2 — Subir el código a GitHub (`wgiron-design/merc`)

El archivo `.gitignore` ya protege credenciales locales (`BD/parametros.md`), dumps (`*.dump`), `node_modules/`, `dist/` y carpetas pesadas de documentación/video.

Desde PowerShell en `c:\IA\MERC`:

```powershell
git init
git branch -M main
git remote add origin https://github.com/wgiron-design/merc.git
git add .
git status
git commit -m "Preparar despliegue gratuito (Cloudflare + Render + Neon)"
git push -u origin main
```

---

## Paso 3 — Desplegar el Backend en Render (Free Docker)

1. Ingresa a [dashboard.render.com](https://dashboard.render.com) e inicia sesión con GitHub.
2. Haz clic en **New + → Blueprint** y selecciona el repositorio `wgiron-design/merc`.
3. Render detectará `render.yaml` (que construye `backend/Dockerfile` con Python 3.12 + `gdal-bin`).
4. Cuando te pida la variable **`DATABASE_URL`**, pega tu cadena de conexión de **Neon** del Paso 1.
   - `MERC_JWT_SECRET` se genera automáticamente.
   - `MERC_DEMO_LOGIN_ENABLED` queda en `"true"` para mantener el selector de cuentas demo habilitado.
5. Espera a que termine el build y verifica en el navegador:
   ```text
   https://merc-backend.onrender.com/api/health
   ```
   Debe responder JSON con `"status": "ok"`, `"db": "connected"` y los conteos de municipios/hogares/personas.

> [!TIP]
> En el plan gratuito de Render, el backend entra en reposo tras 15 minutos sin tráfico y tarda **~30–50 segundos** en despertar en la primera petición.

---

## Paso 4 — Desplegar el Frontend en Cloudflare (tu cuenta Gmail)

El Worker (`frontend/worker/index.ts` + `frontend/cloudflare.config.ts`) sirve la SPA compilada y reenvía todas las rutas `/api/*` hacia Render (`BACKEND_ORIGIN`), evitando problemas de cookies/CORS entre dominios.

### Opción A — Despliegue directo desde tu PC con `cf` CLI (Recomendada)

1. Si la URL que te asignó Render no es `https://merc-backend.onrender.com`, define la variable antes de desplegar:
   ```powershell
   $env:MERC_BACKEND_ORIGIN = "https://TU-SERVICIO-RENDER.onrender.com"
   ```
2. Inicia sesión en Cloudflare (se abrirá el navegador para autorizar con tu cuenta Gmail) y despliega:
   ```powershell
   cd c:\IA\MERC\frontend
   cf auth login
   cf deploy
   ```
3. Al finalizar, Cloudflare te mostrará tu URL pública `https://merc-frontend.<tu-subdominio>.workers.dev`.

### Opción B — Despliegue automático desde GitHub en el Dashboard de Cloudflare

1. En [dash.cloudflare.com](https://dash.cloudflare.com) → **Workers & Pages → Create → Workers → Import a repository**, conecta `wgiron-design/merc`.
2. Configura **Root directory**: `frontend`, **Build command**: `npm ci && npm run build`, y en **Variables and Secrets** agrega `BACKEND_ORIGIN` con la URL de tu backend en Render (o compila definiendo `VITE_API_BASE_URL=https://TU-SERVICIO-RENDER.onrender.com`).

---

## Paso 5 — Verificación End-to-End en Producción

1. Abre la URL `*.workers.dev` de Cloudflare.
2. Verifica que el **selector de usuario demo** (`analista.mides`, `validador.pii`, etc.) inicia sesión correctamente.
3. Prueba los 4 módulos:
   - **RADAR:** carga del mapa, capa de municipios, escenarios y hexágonos **H3**.
   - **ESCUDO:** cálculo de rutas óptimas con **pgRouting** (`pgr_dijkstra`).
   - **BRÚJULA:** carga de eventos y correlación EDAN.
   - **DELTA:** análisis de pérdidas y simulación RSH2.
   - **Exportación GeoPackage (`.gpkg`):** descarga generada con `ogr2ogr` dentro del contenedor Docker en Render.
