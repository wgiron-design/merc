"""Idempotent security migration and bcrypt user seeder for local PostgreSQL and Neon."""

import argparse
import os
import re
from typing import Optional
import psycopg

SQL_SECURITY_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "sql", "05_seguridad_autenticacion.sql")
)

DEFAULT_LOCAL_DSN = "host=localhost port=5433 dbname=merc user=postgres password=12345"

LEGACY_DEMO_USERS = (
    "vis.publico",
    "analista.mides",
    "analista.conred",
    "validador.mides",
    "admin.central",
)

# Pre-generated bcrypt ($2b$12$) hashes; no plaintext passwords are stored in code.
SECURITY_USERS = (
    {
        "username": "git2026",
        "password_hash": "$2b$12$NRQlknPGhcjHVo3Abjh/n.Uu7cx0USLULVUwUI71WBdxbL5phCZ0K",
        "nombre_mostrar": "Administrador Plataforma MERC",
        "rol": "admin",
        "institucion": "MIDES",
        "ambito_territorial": "NACIONAL",
        "cod_muns_permitidos": ["1607", "1909", "2211"],
        "firma1_admin": None,
        "firma2_autorizador": None,
    },
    {
        "username": "pnud",
        "password_hash": "$2b$12$kVnzTTsLsskKlIulOEpMtORmYFIuwnuYHooArh0M5Uma7Rp9bk8SW",
        "nombre_mostrar": "Administrador PNUD MERC",
        "rol": "admin",
        "institucion": "MIDES",
        "ambito_territorial": "NACIONAL",
        "cod_muns_permitidos": ["1607", "1909", "2211"],
        "firma1_admin": None,
        "firma2_autorizador": None,
    },
    {
        "username": "pii",
        "password_hash": "$2b$12$e/34oXJ2pXLqlXLsNCm0IuaOgfcwHQCR7wQQVLbPEvq5HJkNQkvSu",
        "nombre_mostrar": "Validador Nominal PII MIDES",
        "rol": "validador_pii",
        "institucion": "MIDES",
        "ambito_territorial": "NACIONAL",
        "cod_muns_permitidos": ["1607", "1909", "2211"],
        "firma1_admin": "git2026",
        "firma2_autorizador": "dir.gobernanza.mides#TOKEN-8841",
    },
    {
        "username": "mides",
        "password_hash": "$2b$12$iH/ICAyFqpQldeJHHehyu.5BbFNNI25u1xsbkSSV5YJpFeOrmma/y",
        "nombre_mostrar": "Analista Técnico MIDES",
        "rol": "analista_tecnico",
        "institucion": "MIDES",
        "ambito_territorial": "NACIONAL",
        "cod_muns_permitidos": ["1607", "1909", "2211"],
        "firma1_admin": None,
        "firma2_autorizador": None,
    },
    {
        "username": "conred",
        "password_hash": "$2b$12$w0D5R1YnDR5aKWPfWF3TPu7Dnk7rDNcWwnczECiaFBqvUYWnc6EI2",
        "nombre_mostrar": "Analista Técnico CONRED",
        "rol": "analista_tecnico",
        "institucion": "CONRED",
        "ambito_territorial": "NACIONAL",
        "cod_muns_permitidos": ["1607", "1909", "2211"],
        "firma1_admin": None,
        "firma2_autorizador": None,
    },
    {
        "username": "maga",
        "password_hash": "$2b$12$eWUH0YVBOWGskU.F8TxDSerPly9qWrvi5DGjy2F9PnsWMDh75UsOC",
        "nombre_mostrar": "Analista Técnico MAGA",
        "rol": "analista_tecnico",
        "institucion": "MAGA",
        "ambito_territorial": "NACIONAL",
        "cod_muns_permitidos": ["1607", "1909", "2211"],
        "firma1_admin": None,
        "firma2_autorizador": None,
    },
    {
        "username": "vis",
        "password_hash": "$2b$12$iMIkhPsS27KyvZTt5Z4tkO9CbKtn8R2rqiFwBj1/RKHcuBi0.ZPOy",
        "nombre_mostrar": "Visualizador Institucional",
        "rol": "visualizador",
        "institucion": "CONRED",
        "ambito_territorial": "NACIONAL",
        "cod_muns_permitidos": ["1607", "1909", "2211"],
        "firma1_admin": None,
        "firma2_autorizador": None,
    },
)


def _extract_dsn_from_file(file_path: str) -> str:
    with open(file_path, "r", encoding="utf-8") as f:
        raw = f.read()
    m = re.search(r"postgres(?:ql)?://[^\s'\"`]+", raw)
    if not m:
        raise ValueError(f"No se encontró una URL PostgreSQL válida en {file_path}")
    return m.group(0).strip()


def resolve_dsn(dsn: Optional[str] = None, neon_file: Optional[str] = None) -> str:
    if dsn and dsn.strip():
        return dsn.strip()
    if neon_file and neon_file.strip():
        return _extract_dsn_from_file(neon_file.strip())
    return (
        (os.getenv("DATABASE_URL") or "").strip()
        or (os.getenv("MERC_DB_DSN") or "").strip()
        or DEFAULT_LOCAL_DSN
    )


def apply_security_seed_on_conn(conn: psycopg.Connection) -> list[tuple]:
    with open(SQL_SECURITY_PATH, "r", encoding="utf-8") as f:
        security_sql = f.read()

    with conn.cursor() as cur:
        cur.execute(security_sql)
        cur.execute(
            "UPDATE public.sesiones_auth_merc SET revocada = true, revocada_en = now() WHERE NOT revocada;"
        )
        cur.execute(
            "DELETE FROM public.usuarios_merc WHERE LOWER(username) = ANY(%s);",
            (list(LEGACY_DEMO_USERS),),
        )
        for u in SECURITY_USERS:
            cur.execute(
                """
                INSERT INTO public.usuarios_merc (
                    username, password_hash, nombre_mostrar, rol, institucion,
                    ambito_territorial, cod_muns_permitidos, firma1_admin, firma2_autorizador,
                    activo, intentos_fallidos, bloqueado_hasta, actualizado_en
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, true, 0, NULL, now())
                ON CONFLICT (username) DO UPDATE SET
                    password_hash = EXCLUDED.password_hash,
                    nombre_mostrar = EXCLUDED.nombre_mostrar,
                    rol = EXCLUDED.rol,
                    institucion = EXCLUDED.institucion,
                    ambito_territorial = EXCLUDED.ambito_territorial,
                    cod_muns_permitidos = EXCLUDED.cod_muns_permitidos,
                    firma1_admin = EXCLUDED.firma1_admin,
                    firma2_autorizador = EXCLUDED.firma2_autorizador,
                    activo = true,
                    intentos_fallidos = 0,
                    bloqueado_hasta = NULL,
                    actualizado_en = now();
                """,
                (
                    u["username"],
                    u["password_hash"],
                    u["nombre_mostrar"],
                    u["rol"],
                    u["institucion"],
                    u["ambito_territorial"],
                    u["cod_muns_permitidos"],
                    u["firma1_admin"],
                    u["firma2_autorizador"],
                ),
            )

        cur.execute(
            """
            INSERT INTO public.auditoria_eventos (actor, rol, institucion, accion, detalle)
            VALUES (
                'sistema.seguridad',
                'admin',
                'MIDES',
                'ACTUALIZACION_USUARIOS_SEGURIDAD',
                'Aplicada migración 05_seguridad_autenticacion: hashes bcrypt ($2b$12$), revocación de sesiones previas y eliminación de cuentas demo.'
            );
            """
        )

        cur.execute(
            """
            SELECT username, rol, institucion, activo, LEFT(password_hash, 4) AS hash_prefix
            FROM public.usuarios_merc
            ORDER BY usuario_id;
            """
        )
        return cur.fetchall()


def seed_security_users(dsn: str) -> list[tuple]:
    with psycopg.connect(dsn, autocommit=False) as conn:
        rows = apply_security_seed_on_conn(conn)
        conn.commit()
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Aplicar migración de seguridad y sembrar usuarios MERC.")
    parser.add_argument("--dsn", help="Cadena de conexión PostgreSQL explícita.")
    parser.add_argument("--from-neon-file", help="Ruta a archivo que contiene la URL de PostgreSQL Neon.")
    args = parser.parse_args()

    dsn = resolve_dsn(args.dsn, args.from_neon_file)
    target = "Neon/Remota" if ("neon.tech" in dsn or args.from_neon_file or os.getenv("DATABASE_URL")) else "Local"
    rows = seed_security_users(dsn)
    print(f"SECURITY SEED OK [{target}] -> {len(rows)} usuarios activos:")
    for r in rows:
        print(f"  - {r[0]} | rol={r[1]} | institucion={r[2]} | activo={r[3]} | hash={r[4]}...")


if __name__ == "__main__":
    main()
