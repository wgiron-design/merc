import os
import shutil


def _resolve_ogr_bin(env_var: str, exe_name: str, win_default: str, unix_default: str) -> str:
    val = (os.getenv(env_var) or "").strip()
    if val:
        return shutil.which(val) or val
    found = shutil.which(exe_name)
    if found:
        return found
    return win_default if os.name == "nt" else unix_default


def _resolve_ogrinfo_bin(ogr2ogr_bin: str) -> str:
    val = (os.getenv("MERC_OGRINFO_BIN") or "").strip()
    if val:
        return shutil.which(val) or val
    if ogr2ogr_bin:
        sibling = os.path.join(
            os.path.dirname(ogr2ogr_bin),
            "ogrinfo.exe" if os.name == "nt" else "ogrinfo",
        )
        if os.path.exists(sibling):
            return sibling
    found = shutil.which("ogrinfo")
    if found:
        return found
    return r"C:\Program Files\PostgreSQL\18\bin\ogrinfo.exe" if os.name == "nt" else "/usr/bin/ogrinfo"


DB_DSN = (
    os.getenv("DATABASE_URL")
    or os.getenv("MERC_DB_DSN")
    or "host=localhost port=5433 dbname=merc user=postgres password=12345"
)
JWT_SECRET = os.getenv("MERC_JWT_SECRET", "merc-v11-local-executive-situational-secret-key-2026-32bytes")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_HOURS = 12
DEMO_LOGIN_ENABLED = False
AUTH_MAX_FAILED_ATTEMPTS = int(os.getenv("MERC_AUTH_MAX_FAILED_ATTEMPTS", "5"))
AUTH_LOCKOUT_MINUTES = int(os.getenv("MERC_AUTH_LOCKOUT_MINUTES", "5"))
EXPOSE_API_DOCS = os.getenv("MERC_EXPOSE_API_DOCS", "false").lower() in ("1", "true", "yes")
PII_TTL_MINUTES = int(os.getenv("MERC_PII_TTL_MINUTES", "15"))
PII_EXPORT_ROW_LIMIT = int(os.getenv("MERC_PII_ROW_LIMIT", "500"))
DEFAULT_MZ_FACTOR = float(os.getenv("MERC_MZ_FACTOR", "1.43115"))
OGR2OGR_BIN = _resolve_ogr_bin(
    "MERC_OGR2OGR_BIN",
    "ogr2ogr",
    r"C:\Program Files\PostgreSQL\18\bin\ogr2ogr.exe",
    "/usr/bin/ogr2ogr",
)
OGRINFO_BIN = _resolve_ogrinfo_bin(OGR2OGR_BIN)
GEOSERVER_BASE_URL = os.getenv("MERC_GEOSERVER_URL", "http://127.0.0.1:8080/geoserver")
PADRON_VERSION_ID = "RSH-MIDES-2026-Q4"
OLLAMA_BASE_URL = os.getenv("MERC_OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("MERC_OLLAMA_MODEL", "llama3.2:latest")
OLLAMA_HEALTH_TIMEOUT_S = float(os.getenv("MERC_OLLAMA_HEALTH_TIMEOUT_S", "0.5"))
OLLAMA_GENERATE_TIMEOUT_S = float(os.getenv("MERC_OLLAMA_GENERATE_TIMEOUT_S", "35.0"))

_DEFAULT_CORS_ORIGINS = [
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:8000",
    "http://localhost:8000",
]
_EXTRA_CORS_ORIGINS = [
    o.strip() for o in os.getenv("MERC_CORS_ORIGINS", "").split(",") if o.strip()
]
CORS_ORIGINS = list(dict.fromkeys([*_DEFAULT_CORS_ORIGINS, *_EXTRA_CORS_ORIGINS]))
CORS_ORIGIN_REGEX = os.getenv(
    "MERC_CORS_ORIGIN_REGEX",
    r"^https://([a-z0-9-]+\.)?(workers\.dev|pages\.dev)$",
)
