import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.config import JWT_ALGORITHM, JWT_EXPIRE_HOURS, JWT_SECRET, PII_TTL_MINUTES
from app.db import get_conn

bearer_scheme = HTTPBearer(auto_error=False)

# Pre-computed dummy bcrypt hash ($2b$12$) for constant-time rejection of unknown usernames.
_DUMMY_BCRYPT_HASH = "$2b$12$NRQlknPGhcjHVo3Abjh/n.Uu7cx0USLULVUwUI71WBdxbL5phCZ0K"


def hash_password(plain_password: str) -> str:
    return bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def dummy_verify_password(plain_password: str) -> None:
    verify_password(plain_password, _DUMMY_BCRYPT_HASH)


def get_client_ip(request: Request) -> str:
    cf_ip = (request.headers.get("CF-Connecting-IP") or "").strip()
    if cf_ip:
        return cf_ip[:64]
    xff = (request.headers.get("X-Forwarded-For") or "").strip()
    if xff:
        return xff.split(",")[0].strip()[:64]
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return "127.0.0.1"


def create_access_token(user_row: Dict[str, Any], ip_origen: str = "127.0.0.1") -> str:
    now = datetime.now(timezone.utc)
    exp = now + timedelta(hours=JWT_EXPIRE_HOURS)
    jti = uuid.uuid4().hex
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.sesiones_auth_merc (jti, usuario_id, username, ip_origen, expira_en)
                VALUES (%s, %s, %s, %s, %s);
                """,
                (jti, user_row["usuario_id"], user_row["username"], ip_origen[:64], exp),
            )
    payload = {
        "sub": user_row["username"],
        "jti": jti,
        "rol": user_row["rol"],
        "institucion": user_row["institucion"],
        "ambito_territorial": user_row["ambito_territorial"],
        "cod_muns_permitidos": user_row["cod_muns_permitidos"],
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def revoke_session(jti: str) -> None:
    if not jti:
        return
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE public.sesiones_auth_merc
                SET revocada = true, revocada_en = now()
                WHERE jti = %s AND NOT revocada;
                """,
                (jti,),
            )


def append_audit_event(
    actor: str,
    rol: str,
    institucion: str,
    accion: str,
    detalle: str,
    ip_origen: str = "127.0.0.1",
) -> None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.auditoria_eventos (actor, rol, institucion, accion, detalle, ip_origen)
                VALUES (%s, %s, %s, %s, %s, %s);
                """,
                (actor, rol, institucion, accion, detalle, ip_origen),
            )


def get_active_pii_session(username: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT unlock_id, username, oficio, motivo, expira_en, filas_descargadas
                FROM public.sesiones_pii_unlock
                WHERE username = %s
                  AND NOT bloqueada_manual
                  AND expira_en > now()
                ORDER BY creado_en DESC
                LIMIT 1;
                """,
                (username,),
            )
            return cur.fetchone()


def get_current_user(
    request: Request,
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> Dict[str, Any]:
    if creds is None or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token JWT requerido en Authorization: Bearer <token>",
        )
    try:
        payload = jwt.decode(creds.credentials, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Token JWT inválido o expirado: {exc}",
        ) from exc

    username = payload.get("sub")
    jti = payload.get("jti")
    if not username or not jti:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token JWT sin identificador de sesión válido.",
        )

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT u.usuario_id, u.username, u.nombre_mostrar, u.rol, u.institucion,
                       u.ambito_territorial, u.cod_muns_permitidos, u.activo
                FROM public.sesiones_auth_merc s
                JOIN public.usuarios_merc u ON u.usuario_id = s.usuario_id
                WHERE s.jti = %s
                  AND s.revocada = false
                  AND s.expira_en > now()
                  AND u.username = %s
                  AND u.activo = true;
                """,
                (jti, username),
            )
            user = cur.fetchone()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesión inválida, revocada o expirada.",
        )

    pii_sess = get_active_pii_session(user["username"]) if user["rol"] == "validador_pii" else None
    user["jti"] = jti
    user["pii_unlocked"] = bool(pii_sess)
    user["pii_session"] = pii_sess
    user["ip_origen"] = get_client_ip(request)
    sess_id = (request.headers.get("X-MERC-Session-Id") or "").strip()[:80]
    user["sesion_id"] = sess_id or "default-session"
    return user


def is_minor_protected(cui_anon: Optional[str]) -> bool:
    return bool(cui_anon and "MENOR" in cui_anon.upper())


def format_household_identity(row: Dict[str, Any], pii_unlocked: bool) -> Dict[str, str]:
    """Enforces zero initials when locked and permanent Ley PINA double lock on minor-only households."""
    hogar_id = row["hogar_id"]
    if row.get("hogar_sin_adulto_registrado"):
        return {
            "titular_visible": f"Hogar #{hogar_id} · 🔒 [100% Menores · Ley PINA]",
            "cui_visible": "****MENOR**** [LEY PINA]",
        }
    cui_raw = row.get("titular_cui_anon") or "SIN_DATO"
    if pii_unlocked and not is_minor_protected(cui_raw):
        nombre = row.get("titular_nombre") or f"Titular Hogar #{hogar_id}"
        return {
            "titular_visible": f"{nombre} (#{hogar_id})",
            "cui_visible": cui_raw,
        }
    return {
        "titular_visible": f"Hogar #{hogar_id}",
        "cui_visible": "****MENOR****" if is_minor_protected(cui_raw) else cui_raw,
    }


def format_member_identity(member_row: Dict[str, Any], pii_unlocked: bool) -> Dict[str, Any]:
    """Formats public.rsh_personas row with strict zero-initials mask and Ley PINA minor protection."""
    cui_raw = member_row.get("cui_anon") or "SIN_DATO"
    minor = is_minor_protected(cui_raw)
    pid = member_row["personas_id"]
    if minor:
        return {
            "id": member_row["id"],
            "personas_id": pid,
            "nombre_visible": "PROTEGIDO LEY PINA",
            "cui_visible": "****MENOR****",
            "bono_social": member_row.get("bono_social", 0),
            "ley_pina_protegido": True,
        }
    if pii_unlocked:
        return {
            "id": member_row["id"],
            "personas_id": pid,
            "nombre_visible": member_row.get("nombre_persona") or f"Integrante #{pid}",
            "cui_visible": cui_raw,
            "bono_social": member_row.get("bono_social", 0),
            "ley_pina_protegido": False,
        }
    return {
        "id": member_row["id"],
        "personas_id": pid,
        "nombre_visible": f"Integrante #{pid}",
        "cui_visible": cui_raw,
        "bono_social": member_row.get("bono_social", 0),
        "ley_pina_protegido": False,
    }
