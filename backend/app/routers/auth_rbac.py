import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict
import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from app.config import DEMO_LOGIN_ENABLED, PII_TTL_MINUTES
from app.db import get_conn
from app.models import DemoSwitchRequest, DualGrantPiiRequest, LoginRequest, PiiUnlockRequest
from app.security import append_audit_event, create_access_token, get_current_user, verify_password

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
    if not DEMO_LOGIN_ENABLED:
        raise HTTPException(status_code=403, detail="Selector de cuentas demo deshabilitado en producción.")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT username, nombre_mostrar, rol, institucion, ambito_territorial
                FROM public.usuarios_merc
                WHERE activo = true
                ORDER BY usuario_id;
                """
            )
            return {"demo_login_enabled": True, "users": cur.fetchall()}


@router.post("/api/auth/login")
def login(req: LoginRequest, request: Request):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT usuario_id, username, password_hash, nombre_mostrar, rol,
                       institucion, ambito_territorial, cod_muns_permitidos, activo
                FROM public.usuarios_merc
                WHERE username = %s;
                """,
                (req.username,),
            )
            user = cur.fetchone()

    if not user or not user["activo"] or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Credenciales inválidas")

    token = create_access_token(user)
    ip = request.client.host if request.client else "127.0.0.1"
    append_audit_event(user["username"], user["rol"], user["institucion"], "LOGIN_JWT", "Inicio de sesión enmascarado por defecto.", ip)
    user["pii_unlocked"] = False
    user["pii_session"] = None
    return {"access_token": token, "token_type": "bearer", "user": _user_payload(user)}


@router.post("/api/auth/demo-switch")
def demo_switch(req: DemoSwitchRequest, request: Request):
    if not DEMO_LOGIN_ENABLED:
        raise HTTPException(status_code=403, detail="MERC_DEMO_LOGIN_ENABLED=false: Cambio rápido deshabilitado.")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT usuario_id, username, nombre_mostrar, rol,
                       institucion, ambito_territorial, cod_muns_permitidos, activo
                FROM public.usuarios_merc
                WHERE username = %s AND activo = true;
                """,
                (req.username,),
            )
            user = cur.fetchone()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario demo no encontrado")
    token = create_access_token(user)
    ip = request.client.host if request.client else "127.0.0.1"
    append_audit_event(user["username"], user["rol"], user["institucion"], "CAMBIO_ROL_DEMO", f"Sesión demo cambiada a {user['rol']} ({user['institucion']}).", ip)
    user["pii_unlocked"] = False
    user["pii_session"] = None
    return {"access_token": token, "token_type": "bearer", "user": _user_payload(user)}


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
    if target == user["username"].lower() or "admin" in target or target == signer2.lower() or user["username"].lower() in signer2.lower():
        append_audit_event(user["username"], user["rol"], user["institucion"], "BLOQUEO_AUTOELEVACION_PII", f"CRÍTICO: Bloqueado intento de auto-asignación o colisión de firmantes sobre '{target}'.", user["ip_origen"])
        raise HTTPException(
            status_code=403,
            detail="BLOQUEO ANTI-AUTOELEVACIÓN: El rol 'admin' tiene prohibido auto-asignarse 'validador_pii' y Firma 2 debe pertenecer al Autorizador Institucional independiente.",
        )

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT username FROM public.usuarios_merc WHERE LOWER(username) = %s;", (target,))
            exists = cur.fetchone()
            if not exists:
                raise HTTPException(status_code=404, detail=f"Usuario destino '{target}' no existe.")
            cur.execute(
                """
                UPDATE public.usuarios_merc
                SET rol = 'validador_pii', firma1_admin = %s, firma2_autorizador = %s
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
