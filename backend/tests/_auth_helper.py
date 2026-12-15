"""Shared ephemeral test-user authentication helper for pytest suites."""

import atexit
from typing import Dict
import bcrypt
import psycopg
from fastapi.testclient import TestClient
from app.config import DB_DSN

_TEST_PASSWORD = "pytest-local-only-9#"
_TEST_PW_HASH = bcrypt.hashpw(_TEST_PASSWORD.encode("utf-8"), bcrypt.gensalt(rounds=4)).decode("utf-8")

_ROLE_SPECS = {
    "analista.mides": ("pytest_mides", "Analista Pytest MIDES", "analista_tecnico", "MIDES", None, None),
    "mides": ("pytest_mides", "Analista Pytest MIDES", "analista_tecnico", "MIDES", None, None),
    "analista.conred": ("pytest_conred", "Analista Pytest CONRED", "analista_tecnico", "CONRED", None, None),
    "conred": ("pytest_conred", "Analista Pytest CONRED", "analista_tecnico", "CONRED", None, None),
    "vis.publico": ("pytest_vis", "Visualizador Pytest", "visualizador", "CONRED", None, None),
    "vis": ("pytest_vis", "Visualizador Pytest", "visualizador", "CONRED", None, None),
    "validador.mides": ("pytest_pii", "Validador PII Pytest", "validador_pii", "MIDES", "pytest_admin", "dir.gobernanza.mides#TOKEN-8841"),
    "pii": ("pytest_pii", "Validador PII Pytest", "validador_pii", "MIDES", "pytest_admin", "dir.gobernanza.mides#TOKEN-8841"),
    "admin.central": ("pytest_admin", "Admin Pytest", "admin", "MIDES", None, None),
    "git2026": ("pytest_admin", "Admin Pytest", "admin", "MIDES", None, None),
}

_CREATED_TEST_USERS: set[str] = set()


def _cleanup_test_users() -> None:
    if not _CREATED_TEST_USERS:
        return
    try:
        with psycopg.connect(DB_DSN, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM public.sesiones_pii_unlock WHERE username = ANY(%s);",
                    (list(_CREATED_TEST_USERS),),
                )
                cur.execute(
                    "DELETE FROM public.usuarios_merc WHERE username = ANY(%s);",
                    (list(_CREATED_TEST_USERS),),
                )
    except Exception:
        pass


atexit.register(_cleanup_test_users)


def ensure_ephemeral_user(role_key: str) -> str:
    spec = _ROLE_SPECS[role_key]
    uname, nombre, rol, inst, f1, f2 = spec
    with psycopg.connect(DB_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.usuarios_merc (
                    username, password_hash, nombre_mostrar, rol, institucion,
                    ambito_territorial, cod_muns_permitidos, firma1_admin, firma2_autorizador,
                    activo, intentos_fallidos, bloqueado_hasta
                )
                VALUES (%s, %s, %s, %s, %s, 'NACIONAL', ARRAY['1607','1909','2211']::TEXT[], %s, %s, true, 0, NULL)
                ON CONFLICT (username) DO UPDATE SET
                    password_hash = EXCLUDED.password_hash,
                    rol = EXCLUDED.rol,
                    institucion = EXCLUDED.institucion,
                    activo = true,
                    intentos_fallidos = 0,
                    bloqueado_hasta = NULL;
                """,
                (uname, _TEST_PW_HASH, nombre, rol, inst, f1, f2),
            )
    _CREATED_TEST_USERS.add(uname)
    return uname


def get_test_auth_header(client: TestClient, role_key: str, session_id: str) -> Dict[str, str]:
    uname = ensure_ephemeral_user(role_key)
    resp = client.post("/api/auth/login", json={"username": uname, "password": _TEST_PASSWORD})
    assert resp.status_code == 200, f"Login failed for {uname}: {resp.text}"
    return {
        "Authorization": f"Bearer {resp.json()['access_token']}",
        "X-MERC-Session-Id": session_id,
    }
