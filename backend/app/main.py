from contextlib import asynccontextmanager
import os
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from app.config import CORS_ORIGIN_REGEX, CORS_ORIGINS, EXPOSE_API_DOCS
from app.db import close_pool, get_conn
from app.routers import auth_rbac, brujula, catalogs, delta, escudo, exports, geoserver_proxy, importer, radar


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    close_pool()


app = FastAPI(
    title="Plataforma MERC V1.1 — Completa (RADAR P1 + ESCUDO P2 + BRÚJULA P1 + DELTA P2)",
    version="1.1.0",
    description="SIG Web Multi-Amenaza de Sala de Situación (PostgreSQL + PostGIS · EPSG:32616)",
    lifespan=lifespan,
    docs_url="/docs" if EXPOSE_API_DOCS else None,
    redoc_url="/redoc" if EXPOSE_API_DOCS else None,
    openapi_url="/openapi.json" if EXPOSE_API_DOCS else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_ORIGIN_REGEX or None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


app.include_router(auth_rbac.router)
app.include_router(catalogs.router)
app.include_router(radar.router)
app.include_router(escudo.router)
app.include_router(brujula.router)
app.include_router(delta.router)
app.include_router(importer.router)
app.include_router(exports.router)
app.include_router(geoserver_proxy.router)


@app.get("/api/ping")
def ping():
    return {"status": "ok"}


@app.get("/api/health")
def health_check():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 AS ok;")
            cur.fetchone()
    return {
        "status": "ok",
        "db": "connected",
    }


FRONTEND_DIST = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "dist"))
if os.path.isdir(FRONTEND_DIST):
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")
