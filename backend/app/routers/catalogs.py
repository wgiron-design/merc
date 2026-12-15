from typing import Any, Dict
from fastapi import APIRouter, Depends, Query
from app.db import get_conn
from app.security import get_current_user

router = APIRouter(prefix="/api/catalogs", tags=["Catalogs"])


@router.get("/municipios")
def list_municipios(q: str = Query(default=""), user: Dict[str, Any] = Depends(get_current_user)):
    like_q = f"%{q.strip()}%"
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    tm.cod_mun,
                    tm.municipio,
                    tm.cod_depto,
                    tm.departamento,
                    COALESCE(rc.hogares_rsh, 0) AS hogares_rsh,
                    COALESCE(rc.personas_rsh, 0) AS personas_rsh,
                    (tm.cod_mun IN ('1607', '1909', '2211')) AS es_piloto
                FROM public.territorio_municipios tm
                LEFT JOIN (
                    SELECT cod_mun, COUNT(*)::int AS hogares_rsh, SUM(total_personas)::int AS personas_rsh
                    FROM public.rsh_hogares
                    GROUP BY cod_mun
                ) rc ON rc.cod_mun = tm.cod_mun
                WHERE (%s = '' OR tm.cod_mun ILIKE %s OR tm.municipio ILIKE %s OR tm.departamento ILIKE %s)
                ORDER BY es_piloto DESC, tm.cod_mun ASC;
                """,
                (q.strip(), like_q, like_q, like_q),
            )
            rows = cur.fetchall()
    return {"total": len(rows), "municipios": rows}


@router.get("/eventos")
def list_eventos(user: Dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT evento_id, nombre, flujo, estado, corte_radar_id, padron_version_id, activacion_escudo_id, tiene_edan
                FROM public.eventos_emergencia
                ORDER BY evento_id;
                """
            )
            return {"eventos": cur.fetchall()}


@router.get("/perfiles-mapeo")
def list_perfiles_mapeo(user: Dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT perfil_id, entidad, descripcion, mapeo_json FROM public.perfiles_mapeo_capas ORDER BY perfil_id;")
            return {"perfiles": cur.fetchall()}


@router.get("/snapshots")
def list_snapshots(user: Dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT corte_id, evento_id, cod_muns, buffer_m, estrato_base, total_hogares, total_personas, creado_por, creado_en
                FROM public.cortes_radar
                ORDER BY creado_en DESC
                LIMIT 25;
                """
            )
            return {"snapshots": cur.fetchall()}
