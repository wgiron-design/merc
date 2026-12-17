import os
import sys
import uuid
import bcrypt
import psycopg
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

from app.config import DB_DSN
from app.main import app

client = TestClient(app)


def test_unauthenticated_endpoints_blocked():
    protected = [
        ("GET", "/api/auth/me", None),
        ("GET", "/api/catalogs/municipios", None),
        ("GET", "/api/catalogs/eventos", None),
        ("POST", "/api/radar/analyze", {"cod_muns": ["1607"]}),
        ("POST", "/api/escudo/analyze", {"cod_muns": ["1607"]}),
        ("POST", "/api/brujula/analyze", {"cod_muns": ["1607"]}),
        ("POST", "/api/delta/analyze", {"cod_muns": ["1607"]}),
    ]
    for method, path, body in protected:
        resp = client.request(method, path, json=body)
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}: {resp.text}"


def test_demo_endpoints_disabled():
    r1 = client.get("/api/auth/demo-users")
    assert r1.status_code == 403
    r2 = client.post("/api/auth/demo-switch", json={"username": "git2026"})
    assert r2.status_code == 403


def test_security_headers_and_minimal_health():
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json() == {"status": "ok", "db": "connected"}
    assert r_health.headers.get("X-Frame-Options") == "DENY"
    assert r_health.headers.get("X-Content-Type-Options") == "nosniff"
    assert r_health.headers.get("Cache-Control") == "no-store"


def test_seeded_users_encrypted_and_legacy_demo_removed():
    expected = {
        "git2026": ("admin", "MIDES"),
        "pnud": ("admin", "MIDES"),
        "pii": ("validador_pii", "MIDES"),
        "mides": ("analista_tecnico", "MIDES"),
        "conred": ("analista_tecnico", "CONRED"),
        "maga": ("analista_tecnico", "MAGA"),
        "vis": ("visualizador", "CONRED"),
    }
    legacy = {"vis.publico", "analista.mides", "analista.conred", "validador.mides", "admin.central"}

    with psycopg.connect(DB_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT username, password_hash, rol, institucion, activo
                FROM public.usuarios_merc;
                """
            )
            rows = cur.fetchall()

    by_user = {r[0]: r for r in rows}
    for leg in legacy:
        assert leg not in by_user, f"Legacy demo user '{leg}' still present in usuarios_merc"

    for uname, (rol, inst) in expected.items():
        assert uname in by_user, f"Missing expected user '{uname}'"
        _, pw_hash, db_rol, db_inst, activo = by_user[uname]
        assert db_rol == rol
        assert db_inst == inst
        assert activo is True
        assert pw_hash.startswith("$2b$12$") or pw_hash.startswith("$2b$"), f"Hash for {uname} is not bcrypt"


def test_login_failures_lockout_logout_revocation_and_anti_self_elevation():
    # 1. Unknown user -> 401
    r_unknown = client.post("/api/auth/login", json={"username": "no_existe_merc", "password": "wrong"})
    assert r_unknown.status_code == 401

    # 2. Ephemeral users for brute-force lockout, logout revocation, and anti-self-elevation tests
    suffix = uuid.uuid4().hex[:6]
    temp_user = f"pytest_lock_{suffix}"
    temp_admin = f"pytest_adm_{suffix}"
    temp_pw = "TempPass26!"
    temp_hash = bcrypt.hashpw(temp_pw.encode("utf-8"), bcrypt.gensalt(rounds=4)).decode("utf-8")

    try:
        with psycopg.connect(DB_DSN, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO public.usuarios_merc (
                        username, password_hash, nombre_mostrar, rol, institucion, ambito_territorial
                    ) VALUES
                    (%s, %s, 'Pytest Lock User', 'analista_tecnico', 'MIDES', 'NACIONAL'),
                    (%s, %s, 'Pytest Temp Admin', 'admin', 'MIDES', 'NACIONAL');
                    """,
                    (temp_user, temp_hash, temp_admin, temp_hash),
                )

        # 5 wrong attempts trigger 429 lockout on the 6th attempt
        for _ in range(5):
            r_bad = client.post("/api/auth/login", json={"username": temp_user, "password": "wrong-password"})
            assert r_bad.status_code == 401

        r_locked = client.post("/api/auth/login", json={"username": temp_user, "password": temp_pw})
        assert r_locked.status_code == 429

        # Admin login, session verification, anti-self-elevation without 'admin' in username, and logout revocation
        r_adm = client.post("/api/auth/login", json={"username": temp_admin, "password": temp_pw})
        assert r_adm.status_code == 200, r_adm.text
        token = r_adm.json()["access_token"]
        hdr = {"Authorization": f"Bearer {token}"}

        r_me = client.get("/api/auth/me", headers=hdr)
        assert r_me.status_code == 200
        assert r_me.json()["user"]["username"] == temp_admin

        # Admin without 'admin' substring in username (or target admin) must still be blocked
        r_self = client.post(
            "/api/security/dual-grant-pii",
            headers=hdr,
            json={"target_username": temp_admin, "firma2_autorizador": "otro.autorizador"},
        )
        assert r_self.status_code == 403

        r_other_adm = client.post(
            "/api/security/dual-grant-pii",
            headers=hdr,
            json={"target_username": "git2026", "firma2_autorizador": "otro.autorizador"},
        )
        assert r_other_adm.status_code == 403

        # Logout revokes jti in PostgreSQL -> reusing token must return 401
        r_out = client.post("/api/auth/logout", headers=hdr)
        assert r_out.status_code == 200

        r_reuse = client.get("/api/auth/me", headers=hdr)
        assert r_reuse.status_code == 401
        r_cat = client.get("/api/catalogs/municipios", headers=hdr)
        assert r_cat.status_code == 401
    finally:
        with psycopg.connect(DB_DSN, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM public.usuarios_merc WHERE username = ANY(%s);", ([temp_user, temp_admin],))
