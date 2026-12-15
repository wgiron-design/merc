import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict
import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from app.config import AUTH_LOCKOUT_MINUTES, AUTH_MAX_FAILED_ATTEMPTS, PII_TTL_MINUTES
from app.db import get_conn
from app.models import DualGrantPiiRequest, LoginRequest, PiiUnlockRequest
from app.security import (
    append_audit_event,
    create_access_token,
    dummy_verify_password,
    get_client_ip,
    get_current_user,
    revoke_session,
    verify_password,
)

router = APIRouter(tags=["Auth & RBAC"])


def _user_payload(u: Dict[str, Any]) -> Dict[str, Any]:
    pii_sess = u.get("pii_session")
    return {
        "username": u["username"],
        "nombre_mostrar": u["nombre_mostrar"],
        "rol": u["rol"],
        "institucion": u["institucion"],
        "ambito_territorial": u["ambito_territorial"],
        "cod_muns_permitidos": u["cod_muns_permitidos"],
        "pii_unlocked": bool(u.get("pii_unlocked")),
        "pii_oficio": pii_sess["oficio"] if pii_sess else None,
        "pii_expira_en": pii_sess["expira_en"].isoformat() if pii_sess else None,
    }


@router.get("/api/auth/demo-users")
def list_demo_users():
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Acceso demo deshabilitado. Inicie sesión con usuario y contraseña.",
    )


@router.post("/api/auth/demo-switch")
def demo_switch():
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Acceso demo deshabilitado. Inicie sesión con usuario y contraseña.",
    )


@router.post("/api/auth/login")
def login(req: LoginRequest, request: Request):
    uname = req.username.strip().lower()
    ip = get_client_ip(request)
    if not uname or not req.password:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuario o contraseña incorrectos.")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT usuario_id, username, password_hash, nombre_mostrar, rol,
                       institucion, ambito_territorial, cod_muns_permitidos, activo,
                       intentos_fallidos, bloqueado_hasta
                FROM public.usuarios_merc
                WHERE LOWER(username) = %s;
                """,
                (uname,),
            )
            user = cur.fetchone()

    if not user:
        dummy_verify_password(req.password)
        append_audit_event(uname[:60] or "desconocido", "anonimo", "N/A", "LOGIN_FALLIDO", "Usuario no registrado.", ip)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuario o contraseña incorrectos.")

    now_utc = datetime.now(timezone.utc)
    bloqueado_hasta = user.get("bloqueado_hasta")
    if bloqueado_hasta is not None and bloqueado_hasta > now_utc:
        mins_left = max(1, math.ceil((bloqueado_hasta - now_utc).total_seconds() / 60.0))
        append_audit_event(
            user["username"],
            user["rol"],
            user["institucion"],
            "LOGIN_BLOQUEADO",
            f"Intento durante bloqueo temporal ({mins_left} min restantes).",
            ip,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Cuenta bloqueada temporalmente por intentos fallidos. Reintente en {mins_left} min.",
        )

    if not user["activo"] or not verify_password(req.password, user["password_hash"]):
        next_attempts = int(user.get("intentos_fallidos") or 0) + 1
        lock_until = (
            now_utc + timedelta(minutes=AUTH_LOCKOUT_MINUTES)
            if next_attempts >= AUTH_MAX_FAILED_ATTEMPTS
            else None
        )
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE public.usuarios_merc
                    SET intentos_fallidos = %s,
                        bloqueado_hasta = %s,
                        actualizado_en = now()
                    WHERE usuario_id = %s;
                    """,
                    (next_attempts, lock_until, user["usuario_id"]),
                )
        append_audit_event(
            user["username"],
            user["rol"],
            user["institucion"],
            "LOGIN_FALLIDO",
            f"Credenciales inválidas o cuenta inactiva (intento #{next_attempts}).",
            ip,
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuario o contraseña incorrectos.")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE public.usuarios_merc
                SET intentos_fallidos = 0,
                    bloqueado_hasta = NULL,
                    ultimo_login = now(),
                    actualizado_en = now()
                WHERE usuario_id = %s;
                """,
                (user["usuario_id"],),
            )

    token = create_access_token(user, ip_origen=ip)
    append_audit_event(user["username"], user["rol"], user["institucion"], "LOGIN_JWT", "Inicio de sesión enmascarado por defecto.", ip)
    user["pii_unlocked"] = False
    user["pii_session"] = None
    return {"access_token": token, "token_type": "bearer", "user": _user_payload(user)}


@router.post("/api/auth/logout")
def logout(user: Dict[str, Any] = Depends(get_current_user)):
    revoke_session(user.get("jti", ""))
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE public.sesiones_pii_unlock SET bloqueada_manual = true WHERE username = %s AND NOT bloqueada_manual;",
                (user["username"],),
            )
    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        "LOGOUT_JWT",
        "Cierre de sesión explícito con revocación de JWT en PostgreSQL.",
        user["ip_origen"],
    )
    return {"status": "ok", "logged_out": True}


@router.get("/api/auth/me")
def get_me(user: Dict[str, Any] = Depends(get_current_user)):
    return {"user": _user_payload(user)}


@router.post("/api/security/pii/unlock")
def unlock_pii(req: PiiUnlockRequest, user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] != "validador_pii":
        append_audit_event(user["username"], user["rol"], user["institucion"], "DENEGADO_DESBLOQUEO_PII", f"Rol {user['rol']} intentó desbloquear PII.", user["ip_origen"])
        raise HTTPException(status_code=403, detail="Solo el rol 'validador_pii' puede desbloquear la vista nominal.")

    unlock_id = str(uuid.uuid4())
    exp = datetime.now(timezone.utc) + timedelta(minutes=PII_TTL_MINUTES)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE public.sesiones_pii_unlock SET bloqueada_manual = true WHERE username = %s AND NOT bloqueada_manual;", (user["username"],))
            cur.execute(
                """
                INSERT INTO public.sesiones_pii_unlock (unlock_id, username, oficio, motivo, expira_en)
                VALUES (%s, %s, %s, %s, %s);
                """,
                (unlock_id, user["username"], req.oficio.strip(), req.motivo.strip(), exp),
            )
    append_audit_event(user["username"], user["rol"], user["institucion"], "DESBLOQUEO_PII_TTL15M", f"Oficio={req.oficio} | Motivo={req.motivo} | Menores protegidos Ley PINA.", user["ip_origen"])
    return {"pii_unlocked": True, "oficio": req.oficio.strip(), "expira_en": exp.isoformat(), "ttl_minutes": PII_TTL_MINUTES}


@router.post("/api/security/pii/lock")
def lock_pii(user: Dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE public.sesiones_pii_unlock SET bloqueada_manual = true WHERE username = %s AND NOT bloqueada_manual;", (user["username"],))
    append_audit_event(user["username"], user["rol"], user["institucion"], "BLOQUEO_MANUAL_PII", "Vista nominal cerrada manualmente.", user["ip_origen"])
    return {"pii_unlocked": False}


@router.post("/api/security/dual-grant-pii")
def dual_grant_pii(req: DualGrantPiiRequest, user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] != "admin":
        append_audit_event(user["username"], user["rol"], user["institucion"], "DENEGADO_ALTA_PII_SIN_ADMIN", f"Rol '{user['rol']}' intentó otorgar validador_pii.", user["ip_origen"])
        raise HTTPException(status_code=403, detail="Solo 'admin' puede iniciar la Autorización Dual (Firma 1).")

    target = req.target_username.strip().lower()
    signer2 = req.firma2_autorizador.strip()

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT username, rol FROM public.usuarios_merc WHERE LOWER(username) = %s;", (target,))
            exists = cur.fetchone()
            if not exists:
                raise HTTPException(status_code=404, detail=f"Usuario destino '{target}' no existe.")
            if (
                target == user["username"].lower()
                or exists["rol"] == "admin"
                or target == signer2.lower()
                or user["username"].lower() in signer2.lower()
            ):
                append_audit_event(
                    user["username"],
                    user["rol"],
                    user["institucion"],
                    "BLOQUEO_AUTOELEVACION_PII",
                    f"CRÍTICO: Bloqueado intento de auto-asignación o colisión de firmantes sobre '{target}'.",
                    user["ip_origen"],
                )
                raise HTTPException(
                    status_code=403,
                    detail="BLOQUEO ANTI-AUTOELEVACIÓN: El rol 'admin' tiene prohibido auto-asignarse 'validador_pii' y Firma 2 debe pertenecer al Autorizador Institucional independiente.",
                )
            cur.execute(
                """
                UPDATE public.usuarios_merc
                SET rol = 'validador_pii', firma1_admin = %s, firma2_autorizador = %s, actualizado_en = now()
                WHERE LOWER(username) = %s;
                """,
                (user["username"], signer2, target),
            )
    append_audit_event(user["username"], user["rol"], user["institucion"], "ALTA_DUAL_VALIDADOR_PII", f"Otorgado validador_pii a '{target}' con Firma1={user['username']} + Firma2={signer2}.", user["ip_origen"])
    return {"status": "ok", "target_username": target, "firma1": user["username"], "firma2": signer2}


@router.get("/api/security/audit-log")
def get_audit_log(limit: int = 50, user: Dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT evento_auditoria_id, ts_utc, actor, rol, institucion, accion, detalle, ip_origen
                FROM public.auditoria_eventos
                ORDER BY evento_auditoria_id DESC
                LIMIT %s;
                """,
                (min(200, max(1, limit)),),
            )
            return {"events": cur.fetchall()}


@router.post("/api/security/test-audit-tamper")
def test_audit_tamper(user: Dict[str, Any] = Depends(get_current_user)):
    blocked_msg = ""
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM public.auditoria_eventos WHERE evento_auditoria_id = (SELECT MIN(evento_auditoria_id) FROM public.auditoria_eventos);")
    except psycopg.Error as exc:
        blocked_msg = str(exc).split("\n")[0]

    append_audit_event(user["username"], user["rol"], user["institucion"], "INTENTO_BORRADO_BITACORA", f"Rechazado por trigger APPEND-ONLY: {blocked_msg}", user["ip_origen"])
    return {"blocked": True, "postgres_error": blocked_msg}
