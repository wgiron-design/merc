import io
import json
import uuid
from typing import Any, Dict, List, Optional, Tuple
import openpyxl
import pandas as pd
from app.db import get_conn
from app.engines.aggregator import run_rsh_dynamic_aggregator
from app.engines.brujula_engine import save_drawn_brujula_footprint
from app.engines.cross_engine import USER_TRACE_VISIBILITY_SQL, _rows_to_fc, fetch_poblados_ine_map_layers
from app.engines.formula_engine import normalize_dual_vector, resolve_stratum
from app.models import (
    BrujulaFootprintRequest,
    DeltaAnalyzeRequest,
    DeltaVectorWeights,
    HypotheticalCaseRequest,
    Rsh2RecordRequest,
    hazard_buffer_case_params,
    hazard_buffer_case_sql,
    resolve_hazard_buffers,
)
from app.security import append_audit_event, format_household_identity, format_member_identity, is_minor_protected

STRATA_ORDER = ("No Pobre", "Pobreza", "Pobreza Extrema")
ROUTE_ORDER = ("RUTA_INTEGRAL_AB", "RUTA_A", "RUTA_B", "RUTA_C")

DEFAULT_ROUTES_META: Dict[str, Dict[str, Any]] = {
    "RUTA_A": {
        "ruta_cod": "RUTA_A",
        "codigo_corto": "Ruta A",
        "nombre_oficial": "Ruta A · Restitución Habitacional",
        "instituciones_rectoras": "FOPAVI / UDEVIPO",
        "monto_bruto_base_q": 6200.0,
        "factor_recuperacion_180d": 0.90,
        "componentes": [
            "Subsidio de reconstrucción / techo mínimo FOPAVI",
            "Regularización y mejoramiento habitacional UDEVIPO",
            "Materiales estructurales y módulo sanitario básico",
        ],
    },
    "RUTA_B": {
        "ruta_cod": "RUTA_B",
        "codigo_corto": "Ruta B",
        "nombre_oficial": "Ruta B · Reactivación Económica",
        "instituciones_rectoras": "MAGA / MIDES",
        "monto_bruto_base_q": 4400.0,
        "factor_recuperacion_180d": 0.88,
        "componentes": [
            "Paquete de semillas certificadas e insumos agrícolas MAGA",
            "Capital semilla y transferencia productiva condicionada MIDES",
            "Asistencia técnica de recuperación de medios de vida",
        ],
    },
    "RUTA_C": {
        "ruta_cod": "RUTA_C",
        "codigo_corto": "Ruta C",
        "nombre_oficial": "Ruta C · Protección Social Temporal",
        "instituciones_rectoras": "MIDES / SESAN",
        "monto_bruto_base_q": 1800.0,
        "factor_recuperacion_180d": 0.72,
        "componentes": [
            "Transferencia monetaria temporal de transición MIDES",
            "Ración alimentaria y recuperación nutricional SESAN",
            "Acompañamiento psicosocial y protección de niñez",
        ],
    },
    "RUTA_INTEGRAL_AB": {
        "ruta_cod": "RUTA_INTEGRAL_AB",
        "codigo_corto": "Ruta Integral A+B",
        "nombre_oficial": "Ruta Integral A+B · Restitución Habitacional + Reactivación Económica",
        "instituciones_rectoras": "FOPAVI / UDEVIPO + MAGA / MIDES",
        "monto_bruto_base_q": 9500.0,
        "factor_recuperacion_180d": 1.04,
        "componentes": [
            "Subsidio integral vivienda FOPAVI / UDEVIPO",
            "Reactivación agrícola y medios de vida MAGA / MIDES",
            "Soporte alimentario puente de 180 días",
        ],
    },
}


def _load_routes_catalog(cur) -> Dict[str, Dict[str, Any]]:
    cur.execute(
        """
        SELECT ruta_cod, codigo_corto, nombre_oficial, instituciones_rectoras,
               monto_bruto_base_q, factor_recuperacion_180d, componentes_json
        FROM public.rutas_recuperacion_catalogo;
        """
    )
    rows = cur.fetchall()
    if not rows:
        return dict(DEFAULT_ROUTES_META)
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        out[r["ruta_cod"]] = {
            "ruta_cod": r["ruta_cod"],
            "codigo_corto": r["codigo_corto"],
            "nombre_oficial": r["nombre_oficial"],
            "instituciones_rectoras": r["instituciones_rectoras"],
            "monto_bruto_base_q": float(r["monto_bruto_base_q"]),
            "factor_recuperacion_180d": float(r["factor_recuperacion_180d"]),
            "componentes": list(r.get("componentes_json") or []),
        }
    return out


def _load_delta_params(cur) -> Dict[str, Any]:
    cur.execute(
        """
        SELECT umbral_pobreza_extrema_pc_q, umbral_pobreza_general_pc_q,
               peso_vivienda, peso_ingresos, peso_cultivos_activos, peso_alimentacion,
               factor_coocurrencia_multiamenaza, ventana_vigencia_escudo_dias
        FROM public.parametros_delta_umbrales
        WHERE param_id = 1;
        """
    )
    row = cur.fetchone()
    if not row:
        return {
            "umbral_pobreza_extrema_pc_q": 280.0,
            "umbral_pobreza_general_pc_q": 520.0,
            "ventana_vigencia_escudo_dias": 180,
        }
    return {
        "umbral_pobreza_extrema_pc_q": float(row["umbral_pobreza_extrema_pc_q"]),
        "umbral_pobreza_general_pc_q": float(row["umbral_pobreza_general_pc_q"]),
        "ventana_vigencia_escudo_dias": int(row["ventana_vigencia_escudo_dias"]),
    }


def compute_delta_vectors_score(
    viv_pct: float,
    ing_pct: float,
    prod_pct: float,
    alim_pct: float,
    is_agri: bool,
    dw: DeltaVectorWeights,
    amenazas_count: int = 1,
) -> Dict[str, Any]:
    """Computes multidimensional Delta score (0..100 and 0..3) with automatic non-agricultural weight redistribution."""
    w_v = max(0.0, float(dw.w_viv))
    w_i = max(0.0, float(dw.w_ing))
    w_p = max(0.0, float(dw.w_prod)) if (is_agri or prod_pct > 0.0) else 0.0
    w_a = max(0.0, float(dw.w_alim))
    tot = (w_v + w_i + w_p + w_a) or 1.0
    nw_v, nw_i, nw_p, nw_a = w_v / tot, w_i / tot, w_p / tot, w_a / tot

    raw = (viv_pct * nw_v) + (ing_pct * nw_i) + (prod_pct * nw_p) + (alim_pct * nw_a)
    if amenazas_count >= 2:
        raw = min(100.0, raw * float(dw.cooc_factor))
    delta_pct = round(min(100.0, max(0.0, raw)), 1)
    delta_cod = 3 if delta_pct >= 70.0 else (2 if delta_pct >= 40.0 else (1 if delta_pct >= 15.0 else 0))
    if delta_pct >= 75.0:
        nivel = "Crítica"
    elif delta_pct >= 55.0:
        nivel = "Alta"
    elif delta_pct >= 30.0:
        nivel = "Media"
    else:
        nivel = "Baja"

    return {
        "delta_pct": delta_pct,
        "delta_cod": delta_cod,
        "nivel_delta": nivel,
        "pesos_aplicados_pct": {
            "viv": round(nw_v * 100.0, 1),
            "ing": round(nw_i * 100.0, 1),
            "prod": round(nw_p * 100.0, 1),
            "alim": round(nw_a * 100.0, 1),
        },
    }


def compute_resilience_vector(
    estrato_t0: str,
    rai_vivienda: float,
    tiene_bono_social: int,
    escudo_desembolsado: bool,
    sin_linea_base_rsh: bool = False,
) -> float:
    if sin_linea_base_rsh:
        return 14.0
    base = 62.0 if estrato_t0 == "No Pobre" else (36.0 if estrato_t0 == "Pobreza" else 16.0)
    vivienda_bonus = max(0.0, (100.0 - float(rai_vivienda or 55.0)) * 0.22)
    bono_bonus = 8.0 if int(tiene_bono_social or 0) > 0 else 0.0
    esc_bonus = 10.0 if escudo_desembolsado else 0.0
    return round(min(100.0, max(5.0, base + vivienda_bonus + bono_bonus + esc_bonus)), 1)


def classify_recovery_route(
    viv_cod: int,
    viv_pct: float,
    ing_cod: int,
    prod_cod: int,
    prod_pct: float,
    alim_pct: float,
    es_agricola: bool,
) -> str:
    """Official deterministic classification into Ruta A, Ruta B, Ruta C or Ruta Integral A+B."""
    if viv_cod >= 3 and (prod_cod >= 3 or (es_agricola and prod_cod >= 2 and ing_cod >= 3)):
        return "RUTA_INTEGRAL_AB"
    if (
        (prod_cod >= 3 and viv_cod <= 2)
        or (prod_cod >= 2 and prod_pct > viv_pct)
        or (viv_cod <= 1 and es_agricola and (prod_cod >= 1 or ing_cod >= 3))
    ):
        return "RUTA_B"
    if viv_cod >= 3 or (viv_cod == 2 and not (prod_cod == 0 and alim_pct >= 75.0 and alim_pct > viv_pct)):
        return "RUTA_A"
    return "RUTA_C"


def _derive_stratum_from_income(
    ingreso_q: float,
    personas: int,
    umbral_extrema_pc_q: float,
    umbral_pobreza_pc_q: float,
) -> str:
    pc = float(ingreso_q) / max(1, int(personas))
    if pc < umbral_extrema_pc_q:
        return "Pobreza Extrema"
    if pc < umbral_pobreza_pc_q:
        return "Pobreza"
    return "No Pobre"


def _derive_t1_stratum(
    estrato_t0: str,
    ingreso_t1_q: float,
    personas: int,
    delta_cod: int,
    umbral_extrema_pc_q: float,
    umbral_pobreza_pc_q: float,
    sin_linea_base_rsh: bool = False,
) -> str:
    if sin_linea_base_rsh:
        return "Pobreza Extrema"
    inc_str = _derive_stratum_from_income(ingreso_t1_q, personas, umbral_extrema_pc_q, umbral_pobreza_pc_q)
    if estrato_t0 == "Pobreza Extrema" or delta_cod >= 3 or inc_str == "Pobreza Extrema":
        return "Pobreza Extrema"
    if estrato_t0 == "Pobreza" or delta_cod >= 2 or inc_str == "Pobreza":
        return "Pobreza"
    return "No Pobre"


def _derive_rsh2_status_and_stratum(
    estrato_t0: str,
    ingreso_t0_q: float,
    ingreso_t3_q: float,
    personas: int,
    umbral_extrema_pc_q: float,
    umbral_pobreza_pc_q: float,
    sin_linea_base_rsh: bool = False,
) -> Tuple[str, str]:
    pc_t3 = float(ingreso_t3_q) / max(1, int(personas))
    if sin_linea_base_rsh:
        est_t3 = _derive_stratum_from_income(ingreso_t3_q, personas, umbral_extrema_pc_q, umbral_pobreza_pc_q)
        return "CANDIDATO_NUEVO_RSH", est_t3

    ratio = (float(ingreso_t3_q) / float(ingreso_t0_q)) if ingreso_t0_q > 0 else 1.0
    if ratio >= 1.04:
        est_t3 = "Pobreza" if estrato_t0 == "Pobreza Extrema" else "No Pobre"
        return "SUPERADO_MEJOR_T0", est_t3
    if ratio >= 0.94:
        return "RECUPERADO_LINEA_BASE", estrato_t0
    if pc_t3 < umbral_extrema_pc_q or ratio < 0.65:
        return "CRITICO_PERSISTENTE", "Pobreza Extrema"
    est_t3 = "Pobreza Extrema" if estrato_t0 == "Pobreza Extrema" else "Pobreza"
    return "EN_RECUPERACION", est_t3


def _build_escudo_discount_trace(
    hid: Optional[int],
    evt: Dict[str, Any],
    act_row: Optional[Dict[str, Any]],
    escudo_map: Dict[int, Dict[str, Any]],
    ventana_vigencia_dias: int,
) -> Dict[str, Any]:
    if not evt.get("activacion_escudo_id") and not act_row:
        return {
            "programas": [],
            "estado_lote": "SIN_ESCUDO",
            "descuento_aplicable": False,
            "descuento_q": 0.0,
            "monto_en_tramite_q": 0.0,
            "motivo": "Evento sin activación anticipatoria ESCUDO",
        }
    if evt.get("estado") == "CANCELADO_SIN_IMPACTO" or (act_row and act_row.get("estado_lote") == "CANCELADO_SIN_IMPACTO"):
        return {
            "programas": [],
            "estado_lote": "CANCELADO_SIN_IMPACTO",
            "descuento_aplicable": False,
            "descuento_q": 0.0,
            "monto_en_tramite_q": 0.0,
            "motivo": "Alerta disipada (CANCELADO_SIN_IMPACTO): cero descuento",
        }

    esc = escudo_map.get(hid) if hid is not None else None
    if not esc:
        return {
            "programas": [],
            "estado_lote": "SIN_COBERTURA",
            "descuento_aplicable": False,
            "descuento_q": 0.0,
            "monto_en_tramite_q": 0.0,
            "motivo": "Hogar sin apoyo anticipatorio asignado en ESCUDO",
        }

    est = esc["estado_lote"]
    m_tot = float(esc.get("monto_total_q") or 0.0)
    m_des = float(esc.get("monto_desembolsado_q") or 0.0)
    vigente = bool(esc.get("en_ventana_vigencia", True))

    if est == "DESEMBOLSADO" and m_des > 0 and vigente:
        return {
            "programas": list(esc.get("programas_asignados") or []),
            "estado_lote": "DESEMBOLSADO",
            "descuento_aplicable": True,
            "descuento_q": round(m_des, 2),
            "monto_en_tramite_q": 0.0,
            "motivo": f"Descuento trazable ESCUDO DESEMBOLSADO (vigencia <= {ventana_vigencia_dias}d)",
        }

    return {
        "programas": list(esc.get("programas_asignados") or []),
        "estado_lote": est,
        "descuento_aplicable": False,
        "descuento_q": 0.0,
        "monto_en_tramite_q": round(m_tot, 2) if est == "EN_TRAMITE" else 0.0,
        "motivo": f"Estado {est}: NO descuenta en DELTA (solo DESEMBOLSADO)",
    }


def build_sankey_data(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Builds longitudinal Sankey T0 -> T1 -> T3 RSH2 strictly excluding SIN_LINEA_BASE_RSH from denominator."""
    sin_rsh = [r for r in rows if r["sin_linea_base_rsh"]]
    rsh_rows = [r for r in rows if not r["sin_linea_base_rsh"]]
    denom = len(rsh_rows)

    nodes = []
    for stage_key, stage_lbl in (("T0", "T0 · RSH Inmutable"), ("T1", "T1 · Post-Choque"), ("T3", "T3 · RSH2 (0–180d)")):
        for s in STRATA_ORDER:
            col_key = "estrato_t0" if stage_key == "T0" else ("estrato_t1" if stage_key == "T1" else "estrato_t3_rsh2")
            cnt = sum(1 for r in rsh_rows if r[col_key] == s)
            pct = round((cnt / denom) * 100.0, 1) if denom > 0 else 0.0
            nodes.append({
                "id": f"{stage_key}_{s}",
                "stage": stage_key,
                "stage_label": stage_lbl,
                "stratum": s,
                "hogares": cnt,
                "pct": pct,
            })

    links_01: List[Dict[str, Any]] = []
    links_13: List[Dict[str, Any]] = []
    for a in STRATA_ORDER:
        for b in STRATA_ORDER:
            c01 = sum(1 for r in rsh_rows if r["estrato_t0"] == a and r["estrato_t1"] == b)
            if c01 > 0:
                links_01.append({
                    "source": f"T0_{a}",
                    "target": f"T1_{b}",
                    "value": c01,
                    "pct": round((c01 / denom) * 100.0, 1) if denom else 0.0,
                })
            c13 = sum(1 for r in rsh_rows if r["estrato_t1"] == a and r["estrato_t3_rsh2"] == b)
            if c13 > 0:
                links_13.append({
                    "source": f"T1_{a}",
                    "target": f"T3_{b}",
                    "value": c13,
                    "pct": round((c13 / denom) * 100.0, 1) if denom else 0.0,
                })

    empeoraron_t1 = sum(
        1 for r in rsh_rows
        if STRATA_ORDER.index(r["estrato_t1"]) > STRATA_ORDER.index(r["estrato_t0"])
    )
    recuperados_t3 = sum(
        1 for r in rsh_rows
        if r["estado_rsh2"] in ("RECUPERADO_LINEA_BASE", "SUPERADO_MEJOR_T0")
    )

    return {
        "denominador_con_rsh": denom,
        "sin_linea_base_excluidos": {
            "hogares": len(sin_rsh),
            "personas": sum(int(x["personas_reales"]) for x in sin_rsh),
        },
        "empeoraron_t0_t1_hogares": empeoraron_t1,
        "empeoraron_t0_t1_pct": round((empeoraron_t1 / denom) * 100.0, 1) if denom else 0.0,
        "recuperados_t3_hogares": recuperados_t3,
        "recuperados_t3_pct": round((recuperados_t3 / denom) * 100.0, 1) if denom else 0.0,
        "nodes": nodes,
        "links": links_01 + links_13,
    }


def _compute_community_productive_matrix(
    cur,
    rows: List[Dict[str, Any]],
    req: DeltaAnalyzeRequest,
    is_parametric: bool,
    evt_id: str,
    user: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Groups productive losses by composite key (cod_mun, ig6_cod_poblado, ig6_lugar_poblado) + PostGIS crop intersection."""
    user_inst = user.get("institucion", "MIDES")
    session_id = user.get("sesion_id", "default-session")
    hz_clause = "" if req.hazard_filter == "ALL" else " AND tipo_amenaza = %s"
    hz_params = [] if req.hazard_filter == "ALL" else [req.hazard_filter]
    buf_map = resolve_hazard_buffers(req.buffer_m, getattr(req, "buffers_by_hazard", None))
    buf_params = hazard_buffer_case_params(buf_map, req.buffer_m)
    buf_case_e = hazard_buffer_case_sql("tipo_amenaza")
    buf_case_t = hazard_buffer_case_sql("t.tipo_amenaza")

    # Spatial intersection of cultivos_demo with active footprint/threats per community
    crop_by_pob: Dict[str, float] = {}
    spatial_crop_ha = 0.0
    if is_parametric:
        cur.execute(
            f"""
            WITH has_h AS (
                SELECT COUNT(*)::int AS n FROM public.huellas_evento_real
                WHERE evento_id = %s AND cod_mun = ANY(%s) {hz_clause}
            ),
            zonas AS (
                SELECT geom_analisis AS geom
                FROM public.huellas_evento_real, has_h
                WHERE has_h.n > 0 AND evento_id = %s AND cod_mun = ANY(%s) {hz_clause}
                UNION ALL
                SELECT CASE WHEN b.buf_m > 0 THEN ST_Buffer(b.geom, b.buf_m) ELSE b.geom END AS geom
                FROM (
                    SELECT {buf_case_e} AS buf_m, geom_analisis AS geom
                    FROM public.amenazas_escenarios, has_h
                    WHERE has_h.n = 0 {hz_clause}
                ) b
                UNION ALL
                SELECT CASE WHEN t2.buf_m > 0 THEN ST_Buffer(t2.geom, t2.buf_m) ELSE t2.geom END AS geom
                FROM (
                    SELECT {buf_case_t} AS buf_m, t.geom_analisis AS geom
                    FROM public.trazos_amenaza_usuario t
                    WHERE {USER_TRACE_VISIBILITY_SQL} {hz_clause}
                ) t2
            ),
            zu AS (
                SELECT ST_Union(geom) AS geom FROM zonas WHERE geom IS NOT NULL
            )
            SELECT
                COALESCE(SUM(ST_Area(ST_Intersection(c.geom, zu.geom))) / 10000.0, 0.0) AS tot_ha
            FROM public.cultivos_demo c
            CROSS JOIN zu
            WHERE c.cod_mun = ANY(%s) AND zu.geom IS NOT NULL AND c.geom && zu.geom AND ST_Intersects(c.geom, zu.geom);
            """,
            [
                evt_id, req.cod_muns, *hz_params,
                evt_id, req.cod_muns, *hz_params,
                *buf_params, *hz_params,
                *buf_params, user_inst, session_id, *hz_params,
                req.cod_muns,
            ],
        )
        spatial_crop_ha = float((cur.fetchone() or {}).get("tot_ha") or 0.0)
    else:
        cur.execute(
            f"""
            WITH zonas AS (
                SELECT geom_analisis AS geom FROM public.huellas_evento_real
                WHERE evento_id = %s AND cod_mun = ANY(%s) {hz_clause}
                UNION ALL
                SELECT t.geom_analisis AS geom FROM public.trazos_amenaza_usuario t
                WHERE {USER_TRACE_VISIBILITY_SQL} {hz_clause}
            ),
            zu AS (SELECT ST_Union(geom) AS geom FROM zonas WHERE geom IS NOT NULL)
            SELECT
                COALESCE(SUM(ST_Area(ST_Intersection(c.geom, zu.geom))) / 10000.0, 0.0) AS tot_ha
            FROM public.cultivos_demo c
            CROSS JOIN zu
            WHERE c.cod_mun = ANY(%s) AND zu.geom IS NOT NULL AND c.geom && zu.geom AND ST_Intersects(c.geom, zu.geom);
            """,
            [evt_id, req.cod_muns, *hz_params, user_inst, session_id, *hz_params, req.cod_muns],
        )
        spatial_crop_ha = float((cur.fetchone() or {}).get("tot_ha") or 0.0)

    # Community-level spatial overlap of cultivos_demo within 1500m of community polygon
    cur.execute(
        f"""
        WITH zonas AS (
            SELECT geom_analisis AS geom FROM public.huellas_evento_real
            WHERE evento_id = %s AND cod_mun = ANY(%s) {hz_clause}
            UNION ALL
            SELECT CASE WHEN b.buf_m > 0 THEN ST_Buffer(b.geom, b.buf_m) ELSE b.geom END AS geom
            FROM (
                SELECT {buf_case_e} AS buf_m, geom_analisis AS geom
                FROM public.amenazas_escenarios
                WHERE 1=1 {hz_clause}
            ) b
        ),
        zu AS (SELECT ST_Union(geom) AS geom FROM zonas WHERE geom IS NOT NULL),
        cult_afect AS (
            SELECT c.cod_mun, ST_Intersection(c.geom, zu.geom) AS geom
            FROM public.cultivos_demo c CROSS JOIN zu
            WHERE c.cod_mun = ANY(%s) AND zu.geom IS NOT NULL AND c.geom && zu.geom AND ST_Intersects(c.geom, zu.geom)
        )
        SELECT
            lp.cod_mun || '|' || lp.ig6_cod_poblado AS ck,
            ROUND(COALESCE(SUM(ST_Area(ST_Intersection(ca.geom, ST_Buffer(lp.geom, 650.0)))) / 10000.0, 0.0)::numeric, 2) AS crop_ha
        FROM public.lugares_poblados_merc lp
        JOIN cult_afect ca ON ca.cod_mun = lp.cod_mun AND ST_DWithin(lp.geom, ca.geom, 650.0)
        WHERE lp.cod_mun = ANY(%s)
        GROUP BY 1;
        """,
        [evt_id, req.cod_muns, *hz_params, *buf_params, *hz_params, req.cod_muns, req.cod_muns],
    )
    for cr in cur.fetchall():
        crop_by_pob[cr["ck"]] = float(cr["crop_ha"] or 0.0)

    # Aggregate households strictly by (cod_mun, ig6_cod_poblado, ig6_lugar_poblado)
    pob_map: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        ck = f"{r['cod_mun']}|{r['ig6_cod_poblado']}"
        if ck not in pob_map:
            pob_map[ck] = {
                "composite_key": ck,
                "cod_mun": r["cod_mun"],
                "municipio": r["municipio"],
                "ig6_cod_poblado": r["ig6_cod_poblado"],
                "ig6_lugar_poblado": r["ig6_lugar_poblado"],
                "hogares_afectados": 0,
                "personas_afectadas": 0,
                "hogares_agricolas": 0,
                "sin_linea_base_rsh": 0,
                "ha_parcelas_hogar": 0.0,
                "ha_perdidas_ponderadas": 0.0,
                "ha_cultivos_demo_sig": crop_by_pob.get(ck, 0.0),
                "_prod_pct_sum": 0.0,
                "_prod_cod_sum": 0,
                "_delta_pct_sum": 0.0,
                "ruta_a_hog": 0,
                "ruta_b_hog": 0,
                "ruta_c_hog": 0,
                "ruta_integral_hog": 0,
                "inversion_bruta_q": 0.0,
                "descuento_escudo_q": 0.0,
                "inversion_neta_q": 0.0,
            }
        e = pob_map[ck]
        e["hogares_afectados"] += 1
        e["personas_afectadas"] += int(r["personas_reales"])
        if r["sin_linea_base_rsh"]:
            e["sin_linea_base_rsh"] += 1
        ha_h = float(r.get("ha_cultivo_demo") or 0.0)
        p_pct = float(r["vec_prod"]["pct"])
        if r["es_agricola_demo"] or ha_h > 0 or p_pct > 0:
            e["hogares_agricolas"] += 1
            eff_ha = ha_h if ha_h > 0 else 0.75
            e["ha_parcelas_hogar"] += eff_ha
            e["ha_perdidas_ponderadas"] += eff_ha * (p_pct / 100.0)
            e["_prod_pct_sum"] += p_pct
            e["_prod_cod_sum"] += int(r["vec_prod"]["cod"])
        e["_delta_pct_sum"] += float(r["delta_pct"])

        rc = r["ruta_asignada"]
        if rc == "RUTA_A":
            e["ruta_a_hog"] += 1
        elif rc == "RUTA_B":
            e["ruta_b_hog"] += 1
        elif rc == "RUTA_C":
            e["ruta_c_hog"] += 1
        else:
            e["ruta_integral_hog"] += 1

        e["inversion_bruta_q"] += float(r["costo_bruto_q"])
        e["descuento_escudo_q"] += float(r["descuento_escudo_q"])
        e["inversion_neta_q"] += float(r["costo_neto_q"])

    out_rows: List[Dict[str, Any]] = []
    mz_f = float(req.mz_factor)
    for e in pob_map.values():
        n_ag = e["hogares_agricolas"] or 1
        n_tot = e["hogares_afectados"] or 1
        prod_pct_avg = round(e["_prod_pct_sum"] / n_ag, 1) if e["hogares_agricolas"] else 0.0
        prod_cod_avg = round(e["_prod_cod_sum"] / n_ag, 1) if e["hogares_agricolas"] else 0.0
        delta_pct_avg = round(e["_delta_pct_sum"] / n_tot, 1)
        ha_perd = round(e["ha_perdidas_ponderadas"], 2)
        mz_perd = round(ha_perd * mz_f, 2)
        # Valoracion referencial agropecuaria Guatemala (Q 6,500/ha promedio maiz-frijol-cafe [Dato Demo])
        perdida_est_q = round(ha_perd * 6500.0, 2)

        score_prio = round(
            min(
                100.0,
                (prod_pct_avg * 0.45) + (delta_pct_avg * 0.35) + min(20.0, e["hogares_agricolas"] * 0.15),
            ),
            1,
        )
        if score_prio >= 72.0 or (e["ruta_integral_hog"] + e["ruta_b_hog"]) >= 50:
            prio_lbl = "Crítica"
        elif score_prio >= 52.0:
            prio_lbl = "Alta"
        elif score_prio >= 30.0:
            prio_lbl = "Media"
        else:
            prio_lbl = "Baja"

        out_rows.append({
            "composite_key": e["composite_key"],
            "cod_mun": e["cod_mun"],
            "municipio": e["municipio"],
            "ig6_cod_poblado": e["ig6_cod_poblado"],
            "ig6_lugar_poblado": e["ig6_lugar_poblado"],
            "hogares_afectados": e["hogares_afectados"],
            "personas_afectadas": e["personas_afectadas"],
            "hogares_agricolas": e["hogares_agricolas"],
            "sin_linea_base_rsh": e["sin_linea_base_rsh"],
            "ha_parcelas_hogar": round(e["ha_parcelas_hogar"], 2),
            "ha_perdidas_ponderadas": ha_perd,
            "mz_perdidas_ponderadas": mz_perd,
            "ha_cultivos_demo_sig": round(e["ha_cultivos_demo_sig"], 2),
            "prod_cod_promedio": prod_cod_avg,
            "prod_pct_promedio": prod_pct_avg,
            "delta_pct_promedio": delta_pct_avg,
            "perdida_economica_estimada_q": perdida_est_q,
            "ruta_a_hog": e["ruta_a_hog"],
            "ruta_b_hog": e["ruta_b_hog"],
            "ruta_c_hog": e["ruta_c_hog"],
            "ruta_integral_hog": e["ruta_integral_hog"],
            "inversion_bruta_q": round(e["inversion_bruta_q"], 2),
            "descuento_escudo_q": round(e["descuento_escudo_q"], 2),
            "inversion_neta_q": round(e["inversion_neta_q"], 2),
            "puntaje_prioridad_productiva": score_prio,
            "prioridad_comunitaria": prio_lbl,
        })

    out_rows.sort(
        key=lambda x: (x["ha_perdidas_ponderadas"], x["hogares_agricolas"], x["puntaje_prioridad_productiva"]),
        reverse=True,
    )
    summary = {
        "comunidades_total": len(out_rows),
        "hogares_agricolas_total": sum(c["hogares_agricolas"] for c in out_rows),
        "ha_perdidas_hogares": round(sum(c["ha_perdidas_ponderadas"] for c in out_rows), 2),
        "mz_perdidas_hogares": round(sum(c["mz_perdidas_ponderadas"] for c in out_rows), 2),
        "cultivos_demo_sig_ha": round(spatial_crop_ha, 2),
        "cultivos_demo_sig_mz": round(spatial_crop_ha * mz_f, 2),
        "perdida_economica_total_q": round(sum(c["perdida_economica_estimada_q"] for c in out_rows), 2),
        "comunidades_criticas": sum(1 for c in out_rows if c["prioridad_comunitaria"] == "Crítica"),
    }
    return out_rows, summary


def analyze_delta(req: DeltaAnalyzeRequest, user: Dict[str, Any], include_all_rows: bool = False) -> Dict[str, Any]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT evento_id, nombre, flujo, estado, corte_radar_id, padron_version_id, activacion_escudo_id, tiene_edan
                FROM public.eventos_emergencia
                WHERE evento_id = %s;
                """,
                (req.evento_id,),
            )
            evt = cur.fetchone()
            if not evt:
                evt = {
                    "evento_id": req.evento_id,
                    "nombre": req.evento_id,
                    "flujo": "COMPLETO",
                    "estado": "EN_RECUPERACION_DELTA",
                    "corte_radar_id": "CORTE-RADAR-2026-11A",
                    "padron_version_id": "RSH-MIDES-2026-Q4",
                    "activacion_escudo_id": None,
                    "tiene_edan": True,
                }

            routes_meta = _load_routes_catalog(cur)
            params_db = _load_delta_params(cur)
            corte_id = req.corte_id or evt.get("corte_radar_id") or "CORTE-RADAR-2026-11A"
            is_cancelled = evt["estado"] == "CANCELADO_SIN_IMPACTO"

            if req.entry_mode == "PARAMETRIC":
                is_parametric = not is_cancelled
            elif req.entry_mode == "CHAINED":
                is_parametric = False
            else:
                is_parametric = (not bool(evt["tiene_edan"])) and (not is_cancelled)

            cur.execute(
                """
                SELECT activacion_id, estado_lote, listado_bloqueado, folio_hash_bloqueo, actualizado_en
                FROM public.activaciones_escudo
                WHERE evento_id = %s;
                """,
                (req.evento_id,),
            )
            act_row = cur.fetchone()

            ventana_dias = int(params_db["ventana_vigencia_escudo_dias"])
            cur.execute(
                """
                SELECT hogar_id, activacion_escudo_id, programas_asignados, estado_lote,
                       monto_total_q, monto_desembolsado_q, monto_mides_desembolsado_q,
                       (actualizado_en >= now() - make_interval(days => %s)) AS en_ventana_vigencia
                FROM public.cobertura_escudo_hogares
                WHERE evento_id = %s;
                """,
                (ventana_dias, req.evento_id),
            )
            escudo_map = {int(r["hogar_id"]): r for r in cur.fetchall()}

            # Versioned RSH2 records for this event (never overwriting rsh_hogares / rsh_personas)
            cur.execute(
                """
                SELECT rsh2_id, hogar_id_rsh, edan_id, sin_linea_base_rsh,
                       version_num, dias_post_evento, hito_seguimiento,
                       estrato_t0_inmutable, estrato_t1_post_choque, estrato_t3_rsh2,
                       ingreso_t0_q, ingreso_t1_q, ingreso_t3_rsh2_q, indice_recuperacion_pct,
                       estado_rsh2, fuente_medicion, observaciones_rsh2, registrado_por, creado_en
                FROM public.seguimiento_rsh2
                WHERE evento_id = %s AND es_vigente = true AND cod_mun = ANY(%s);
                """,
                (req.evento_id, req.cod_muns),
            )
            rsh2_by_hogar: Dict[int, Dict[str, Any]] = {}
            rsh2_by_edan: Dict[int, Dict[str, Any]] = {}
            for rr2 in cur.fetchall():
                if rr2["hogar_id_rsh"] is not None:
                    rsh2_by_hogar[int(rr2["hogar_id_rsh"])] = rr2
                elif rr2["edan_id"] is not None:
                    rsh2_by_edan[int(rr2["edan_id"])] = rr2

            # Immutable baseline counts proof
            cur.execute("SELECT COUNT(*)::int AS c FROM public.rsh_hogares;")
            rsh_hogares_total_bd = int((cur.fetchone() or {}).get("c") or 0)
            cur.execute("SELECT COUNT(*)::int AS c FROM public.rsh_personas;")
            rsh_personas_total_bd = int((cur.fetchone() or {}).get("c") or 0)

            raw_candidates: List[Dict[str, Any]] = []
            ambiguos_retenidos = 0
            hz_clause = "" if req.hazard_filter == "ALL" else " AND tipo_amenaza = %s"
            hz_params = [] if req.hazard_filter == "ALL" else [req.hazard_filter]
            user_inst = user.get("institucion", "MIDES")
            session_id = user.get("sesion_id", "default-session")

            if is_cancelled:
                raw_candidates = []
            elif not is_parametric:
                # CHAINED VIA: BRUJULA EDAN/FIDA consolidated households + rsh_hogares + JOIN rsh_personas
                cur.execute(
                    """
                    WITH rp_cnt AS (
                        SELECT hogar_id, COUNT(*)::int AS personas_reales
                        FROM public.rsh_personas
                        WHERE cod_mun = ANY(%s)
                        GROUP BY hogar_id
                    )
                    SELECT
                        e.edan_id, e.hogar_id_rsh, e.sin_linea_base_rsh, e.metodo_correlacion,
                        e.filas_intrahogar_consolidadas,
                        e.cod_mun, e.municipio, e.ig6_cod_poblado, e.ig6_lugar_poblado,
                        e.titular_edan_nombre, e.titular_edan_cui_anon,
                        e.personas_edan, e.menores_edan, e.hogar_sin_adulto_edan, e.es_agricola_edan,
                        e.viv_cod, e.viv_pct, e.ing_cod, e.ing_pct,
                        e.prod_cod, e.prod_pct, e.alim_cod, e.alim_pct,
                        ST_X(e.geom) AS utm16n_x, ST_Y(e.geom) AS utm16n_y,
                        rh.pmt_clas, rh.nbi_clas, rh.ipm_clas, rh.inseguridad_alim,
                        rh.tiene_bono_social, rh.personas_con_bono, rh.menores_hogar,
                        rh.hogar_sin_adulto_registrado, rh.titular_rsh_id, rh.titular_personas_id,
                        rh.titular_nombre, rh.titular_cui_anon,
                        rh.rai_vivienda_demo, rh.jefatura_femenina_demo, rh.mujeres_hogar_demo,
                        rh.mayores_65_demo, rh.personas_discapacidad_demo, rh.ingreso_mensual_q_demo,
                        rh.es_agricola_demo, rh.ha_cultivo_demo,
                        crh.amenazas AS amenazas_radar, crh.severidad_dominante AS sev_radar, crh.lpav_score AS lpav_congelado,
                        COALESCE(rp.personas_reales, e.personas_edan, 1) AS personas_reales
                    FROM public.edan_hogares_consolidados e
                    LEFT JOIN public.rsh_hogares rh ON rh.hogar_id = e.hogar_id_rsh
                    LEFT JOIN rp_cnt rp ON rp.hogar_id = e.hogar_id_rsh
                    LEFT JOIN public.cortes_radar_hogares crh
                        ON crh.corte_id = %s AND crh.hogar_id = e.hogar_id_rsh
                    WHERE e.evento_id = %s
                      AND e.cod_mun = ANY(%s);
                    """,
                    (req.cod_muns, corte_id, req.evento_id, req.cod_muns),
                )
                for er in cur.fetchall():
                    if er["metodo_correlacion"] == "AMBIGUO_REQUIERE_REVISION":
                        ambiguos_retenidos += 1
                        continue
                    am_list = list(er.get("amenazas_radar") or [])
                    if req.hazard_filter != "ALL" and am_list and req.hazard_filter not in am_list and req.evento_id != "EVT-2026-SIS-02":
                        continue
                    hid = int(er["hogar_id_rsh"]) if er["hogar_id_rsh"] is not None else None
                    is_sin = bool(er["sin_linea_base_rsh"])
                    is_agri = bool(er.get("es_agricola_demo")) if hid is not None else bool(er.get("es_agricola_edan"))
                    raw_candidates.append({
                        "hogar_id": hid if hid is not None else (9900000 + int(er["edan_id"])),
                        "hogar_id_rsh": hid,
                        "edan_id": int(er["edan_id"]),
                        "sin_linea_base_rsh": is_sin,
                        "origen_dato": "ENCADENADO_BRUJULA_EDAN",
                        "metodo_correlacion": er["metodo_correlacion"],
                        "cod_mun": er["cod_mun"],
                        "municipio": er["municipio"],
                        "ig6_cod_poblado": er["ig6_cod_poblado"],
                        "ig6_lugar_poblado": er["ig6_lugar_poblado"],
                        "titular_nombre": er["titular_nombre"] if hid else (er["titular_edan_nombre"] or f"Damnificado EDAN #{er['edan_id']}"),
                        "titular_cui_anon": er["titular_cui_anon"] if hid else (er["titular_edan_cui_anon"] or "SIN_DATO"),
                        "hogar_sin_adulto_registrado": bool(er.get("hogar_sin_adulto_registrado") if hid else er.get("hogar_sin_adulto_edan")),
                        "pmt_clas": er.get("pmt_clas") or "Pobreza Extrema",
                        "nbi_clas": er.get("nbi_clas") or "Pobreza Extrema",
                        "ipm_clas": er.get("ipm_clas") or "",
                        "personas_reales": int(er["personas_reales"] or 1),
                        "menores_hogar": int(er.get("menores_hogar") if hid is not None else (er.get("menores_edan") or 0)),
                        "tiene_bono_social": int(er.get("tiene_bono_social") or 0),
                        "personas_con_bono": int(er.get("personas_con_bono") or 0),
                        "jefatura_femenina_demo": int(er.get("jefatura_femenina_demo") or 0),
                        "mujeres_hogar_demo": int(er.get("mujeres_hogar_demo") or 0),
                        "mayores_65_demo": int(er.get("mayores_65_demo") or 0),
                        "personas_discapacidad_demo": int(er.get("personas_discapacidad_demo") or 0),
                        "rai_vivienda_demo": float(er.get("rai_vivienda_demo") or 75.0),
                        "ingreso_mensual_q_demo": float(er.get("ingreso_mensual_q_demo") or 1250.0),
                        "es_agricola_demo": is_agri,
                        "ha_cultivo_demo": float(er.get("ha_cultivo_demo") or 0.0),
                        "amenazas": am_list or [req.hazard_filter if req.hazard_filter != "ALL" else "INUNDACION"],
                        "vec_viv": normalize_dual_vector(er["viv_cod"], er["viv_pct"]),
                        "vec_ing": normalize_dual_vector(er["ing_cod"], er["ing_pct"]),
                        "vec_prod": normalize_dual_vector(er["prod_cod"], er["prod_pct"]) if (is_agri or float(er["prod_pct"] or 0) > 0) else {"cod": 0, "pct": 0.0},
                        "vec_alim": normalize_dual_vector(er["alim_cod"], er["alim_pct"]),
                        "utm16n_x": round(float(er["utm16n_x"]), 1),
                        "utm16n_y": round(float(er["utm16n_y"]), 1),
                    })
            else:
                # AUTONOMOUS PARAMETRIC VIA: MODO_ESTIMACION_PARAMETRICA over polygon + buffer (no EDAN)
                buf_map = resolve_hazard_buffers(req.buffer_m, getattr(req, "buffers_by_hazard", None))
                buf_params = hazard_buffer_case_params(buf_map, req.buffer_m)
                buf_case_e = hazard_buffer_case_sql("tipo_amenaza")
                buf_case_t = hazard_buffer_case_sql("t.tipo_amenaza")
                cur.execute(
                    f"""
                    WITH has_h AS (
                        SELECT COUNT(*)::int AS n FROM public.huellas_evento_real
                        WHERE evento_id = %s AND cod_mun = ANY(%s) {hz_clause}
                    ),
                    zonas_raw AS (
                        SELECT tipo_amenaza, nivel_severidad,
                               CASE nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank,
                               {buf_case_e} AS buf_m,
                               geom_analisis AS geom
                        FROM public.huellas_evento_real, has_h
                        WHERE has_h.n > 0 AND evento_id = %s AND cod_mun = ANY(%s) {hz_clause}
                        UNION ALL
                        SELECT tipo_amenaza, nivel_severidad,
                               CASE nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank,
                               {buf_case_e} AS buf_m,
                               geom_analisis AS geom
                        FROM public.amenazas_escenarios, has_h
                        WHERE has_h.n = 0 {hz_clause}
                        UNION ALL
                        SELECT t.tipo_amenaza, t.nivel_severidad,
                               CASE t.nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank,
                               {buf_case_t} AS buf_m,
                               t.geom_analisis AS geom
                        FROM public.trazos_amenaza_usuario t
                        WHERE {USER_TRACE_VISIBILITY_SQL} {hz_clause}
                    ),
                    zonas_base AS (
                        SELECT tipo_amenaza, nivel_severidad, sev_rank,
                               CASE WHEN buf_m > 0 THEN ST_Buffer(geom, buf_m) ELSE geom END AS geom
                        FROM zonas_raw
                    ),
                    zonas_sub AS (
                        SELECT tipo_amenaza, sev_rank, ST_Subdivide(geom, 128) AS geom
                        FROM zonas_base
                        WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                    ),
                    imp AS (
                        SELECT
                            rh.hogar_id,
                            ARRAY_AGG(DISTINCT z.tipo_amenaza ORDER BY z.tipo_amenaza) AS amenazas,
                            CASE MAX(z.sev_rank) WHEN 3 THEN 'ALTA' WHEN 2 THEN 'MEDIA' ELSE 'BAJA' END AS severidad_dom
                        FROM public.rsh_hogares rh
                        JOIN zonas_sub z ON rh.geom && z.geom AND ST_Intersects(rh.geom, z.geom)
                        WHERE rh.cod_mun = ANY(%s)
                        GROUP BY rh.hogar_id
                    ),
                    cult_uni AS (
                        SELECT ST_Union(geom) AS geom FROM public.cultivos_demo WHERE cod_mun = ANY(%s)
                    ),
                    rp_cnt AS (
                        SELECT hogar_id, COUNT(*)::int AS personas_reales
                        FROM public.rsh_personas
                        WHERE cod_mun = ANY(%s)
                        GROUP BY hogar_id
                    )
                    SELECT
                        rh.hogar_id, rh.cod_mun, rh.municipio, rh.ig6_cod_poblado, rh.ig6_lugar_poblado,
                        rh.pmt_clas, rh.nbi_clas, rh.ipm_clas, rh.inseguridad_alim,
                        rh.tiene_bono_social, rh.personas_con_bono, rh.menores_hogar,
                        rh.hogar_sin_adulto_registrado, rh.titular_rsh_id, rh.titular_personas_id,
                        rh.titular_nombre, rh.titular_cui_anon,
                        rh.rai_vivienda_demo, rh.jefatura_femenina_demo, rh.mujeres_hogar_demo,
                        rh.mayores_65_demo, rh.personas_discapacidad_demo, rh.ingreso_mensual_q_demo,
                        rh.es_agricola_demo, rh.ha_cultivo_demo,
                        ST_X(rh.geom) AS utm16n_x, ST_Y(rh.geom) AS utm16n_y,
                        COALESCE(rp.personas_reales, rh.total_personas, 1) AS personas_reales,
                        imp.amenazas, imp.severidad_dom,
                        (cu.geom IS NOT NULL AND ST_Intersects(rh.geom, cu.geom)) AS en_cultivo_sig
                    FROM imp
                    JOIN public.rsh_hogares rh ON rh.hogar_id = imp.hogar_id
                    LEFT JOIN rp_cnt rp ON rp.hogar_id = rh.hogar_id
                    LEFT JOIN cult_uni cu ON true;
                    """,
                    [
                        req.evento_id, req.cod_muns, *hz_params,
                        *buf_params, req.evento_id, req.cod_muns, *hz_params,
                        *buf_params, *hz_params,
                        *buf_params, user_inst, session_id, *hz_params,
                        req.cod_muns, req.cod_muns, req.cod_muns,
                    ],
                )
                for pr in cur.fetchall():
                    am_list = list(pr.get("amenazas") or [])
                    sev = pr["severidad_dom"]
                    base_cod = 3 if sev == "ALTA" else (2 if sev == "MEDIA" else 1)
                    base_pct = 80.0 if sev == "ALTA" else (55.0 if sev == "MEDIA" else 25.0)
                    only_sequia = am_list == ["SEQUIA"]
                    is_agri = bool(pr["es_agricola_demo"]) or bool(pr["en_cultivo_sig"])
                    viv_v = {"cod": 0, "pct": 0.0} if only_sequia else {"cod": base_cod, "pct": base_pct}
                    ing_v = {"cod": base_cod, "pct": min(95.0, base_pct + (5.0 if only_sequia else 0.0))}
                    prod_pct_est = min(96.0, base_pct + (12.0 if pr["en_cultivo_sig"] else 6.0)) if is_agri else 0.0
                    prod_v = normalize_dual_vector(None, prod_pct_est) if is_agri else {"cod": 0, "pct": 0.0}
                    alim_v = {"cod": base_cod, "pct": base_pct}
                    raw_candidates.append({
                        "hogar_id": int(pr["hogar_id"]),
                        "hogar_id_rsh": int(pr["hogar_id"]),
                        "edan_id": None,
                        "sin_linea_base_rsh": False,
                        "origen_dato": "MODO_ESTIMACION_PARAMETRICA",
                        "metodo_correlacion": "ESTIMACION_PARAMETRICA_POLIGONO",
                        "cod_mun": pr["cod_mun"],
                        "municipio": pr["municipio"],
                        "ig6_cod_poblado": pr["ig6_cod_poblado"],
                        "ig6_lugar_poblado": pr["ig6_lugar_poblado"],
                        "titular_nombre": pr["titular_nombre"],
                        "titular_cui_anon": pr["titular_cui_anon"],
                        "hogar_sin_adulto_registrado": bool(pr["hogar_sin_adulto_registrado"]),
                        "pmt_clas": pr["pmt_clas"],
                        "nbi_clas": pr["nbi_clas"],
                        "ipm_clas": pr["ipm_clas"],
                        "personas_reales": int(pr["personas_reales"]),
                        "menores_hogar": int(pr["menores_hogar"] or 0),
                        "tiene_bono_social": int(pr["tiene_bono_social"] or 0),
                        "personas_con_bono": int(pr["personas_con_bono"] or 0),
                        "jefatura_femenina_demo": int(pr["jefatura_femenina_demo"] or 0),
                        "mujeres_hogar_demo": int(pr["mujeres_hogar_demo"] or 0),
                        "mayores_65_demo": int(pr["mayores_65_demo"] or 0),
                        "personas_discapacidad_demo": int(pr["personas_discapacidad_demo"] or 0),
                        "rai_vivienda_demo": float(pr["rai_vivienda_demo"] or 55.0),
                        "ingreso_mensual_q_demo": float(pr["ingreso_mensual_q_demo"] or 1800.0),
                        "es_agricola_demo": is_agri,
                        "ha_cultivo_demo": float(pr["ha_cultivo_demo"] or 0.0),
                        "amenazas": am_list,
                        "vec_viv": viv_v,
                        "vec_ing": ing_v,
                        "vec_prod": prod_v,
                        "vec_alim": alim_v,
                        "utm16n_x": round(float(pr["utm16n_x"]), 1),
                        "utm16n_y": round(float(pr["utm16n_y"]), 1),
                    })

            # Enrich every candidate with Delta, Resilience Vector, Route A/B/C/A+B, ESCUDO Discount, and RSH2
            enriched_all: List[Dict[str, Any]] = []
            for r in raw_candidates:
                is_sin = bool(r["sin_linea_base_rsh"])
                estrato_t0 = "SIN_LINEA_BASE_RSH" if is_sin else resolve_stratum(r, req.stratum_basis)
                hid_real = r["hogar_id_rsh"]
                esc = _build_escudo_discount_trace(hid_real, evt, act_row, escudo_map, ventana_dias)
                resil_t0 = compute_resilience_vector(
                    estrato_t0, r["rai_vivienda_demo"], r["tiene_bono_social"], esc["descuento_aplicable"], is_sin
                )
                d_calc = compute_delta_vectors_score(
                    r["vec_viv"]["pct"],
                    r["vec_ing"]["pct"],
                    r["vec_prod"]["pct"],
                    r["vec_alim"]["pct"],
                    r["es_agricola_demo"],
                    req.delta_weights,
                    amenazas_count=len(r.get("amenazas") or []),
                )
                ruta_cod = classify_recovery_route(
                    r["vec_viv"]["cod"],
                    r["vec_viv"]["pct"],
                    r["vec_ing"]["cod"],
                    r["vec_prod"]["cod"],
                    r["vec_prod"]["pct"],
                    r["vec_alim"]["pct"],
                    r["es_agricola_demo"],
                )
                rmeta = routes_meta[ruta_cod]
                bruto_q = float(rmeta["monto_bruto_base_q"])
                desc_q = float(esc["descuento_q"])
                neto_q = round(max(0.0, bruto_q - desc_q), 2)

                inc_t0 = float(r["ingreso_mensual_q_demo"])
                inc_t1 = round(inc_t0 * max(0.10, 1.0 - (r["vec_ing"]["pct"] / 100.0)), 2)
                est_t1 = _derive_t1_stratum(
                    estrato_t0, inc_t1, r["personas_reales"], d_calc["delta_cod"],
                    req.umbral_extrema_pc_q, req.umbral_pobreza_pc_q, is_sin
                )

                rsh2_rec = rsh2_by_hogar.get(hid_real) if hid_real is not None else rsh2_by_edan.get(r["edan_id"])
                if rsh2_rec and not is_parametric:
                    rsh2_version = int(rsh2_rec["version_num"])
                    rsh2_dias = int(rsh2_rec["dias_post_evento"])
                    rsh2_hito = rsh2_rec["hito_seguimiento"]
                    inc_t3 = float(rsh2_rec["ingreso_t3_rsh2_q"])
                    est_t3 = rsh2_rec["estrato_t3_rsh2"]
                    est_rsh2 = rsh2_rec["estado_rsh2"]
                    rec_pct = float(rsh2_rec["indice_recuperacion_pct"])
                    rsh2_fuente = rsh2_rec["fuente_medicion"]
                elif is_parametric:
                    rsh2_version = 0
                    rsh2_dias = 180
                    rsh2_hito = "PROYECCION_180D"
                    inc_t3 = round(max(inc_t1, inc_t0 * rmeta["factor_recuperacion_180d"]), 2)
                    est_t3 = "Pobreza" if est_t1 == "Pobreza Extrema" else ("No Pobre" if estrato_t0 == "No Pobre" else estrato_t0)
                    est_rsh2 = "PROYECCION_PARAMETRICA"
                    rec_pct = round(min(125.0, (inc_t3 / inc_t0) * 100.0), 1) if inc_t0 > 0 else 0.0
                    rsh2_fuente = "MODO_ESTIMACION_PARAMETRICA"
                else:
                    rsh2_version = 0
                    rsh2_dias = 0
                    rsh2_hito = "SIN_MEDICION_RSH2"
                    inc_t3 = round(max(inc_t1, inc_t0 * (0.98 if not is_sin else 0.78)), 2)
                    est_rsh2, est_t3 = _derive_rsh2_status_and_stratum(
                        estrato_t0, inc_t0, inc_t3, r["personas_reales"],
                        req.umbral_extrema_pc_q, req.umbral_pobreza_pc_q, is_sin
                    )
                    rec_pct = round(min(125.0, (inc_t3 / inc_t0) * 100.0), 1) if inc_t0 > 0 else 0.0
                    rsh2_fuente = "PENDIENTE_CAPTURA_RSH2"

                enriched_all.append({
                    **r,
                    "estrato_t0": estrato_t0,
                    "estrato_t1": est_t1,
                    "estrato_t3_rsh2": est_t3,
                    "vector_resiliencia_t0": resil_t0,
                    "delta_pct": d_calc["delta_pct"],
                    "delta_cod": d_calc["delta_cod"],
                    "nivel_delta": d_calc["nivel_delta"],
                    "pesos_delta_pct": d_calc["pesos_aplicados_pct"],
                    "ruta_asignada": ruta_cod,
                    "ruta_codigo_corto": rmeta["codigo_corto"],
                    "ruta_nombre_oficial": rmeta["nombre_oficial"],
                    "ruta_instituciones": rmeta["instituciones_rectoras"],
                    "ruta_componentes": rmeta["componentes"],
                    "costo_bruto_q": bruto_q,
                    "descuento_escudo_q": desc_q,
                    "costo_neto_q": neto_q,
                    "escudo_trace": esc,
                    "ingreso_t0_q": inc_t0,
                    "ingreso_t1_q": inc_t1,
                    "ingreso_t3_rsh2_q": inc_t3,
                    "indice_recuperacion_pct": rec_pct,
                    "estado_rsh2": est_rsh2,
                    "rsh2_version": rsh2_version,
                    "rsh2_dias": rsh2_dias,
                    "rsh2_hito": rsh2_hito,
                    "rsh2_fuente": rsh2_fuente,
                })

            # Apply interactive filters (poblado, only_sin_rsh, route, level, rsh2)
            scoped = [
                x for x in enriched_all
                if (not req.poblado_filter or req.poblado_filter in (f"{x['cod_mun']}|{x['ig6_cod_poblado']}", x["ig6_cod_poblado"]))
                and (not req.only_sin_rsh or x["sin_linea_base_rsh"])
            ]

            filtered = [
                x for x in scoped
                if (not req.route_filter or x["ruta_asignada"] == req.route_filter)
                and (not req.level_filter or x["nivel_delta"] == req.level_filter)
                and (not req.rsh2_filter or x["estado_rsh2"] == req.rsh2_filter)
            ]
            filtered.sort(key=lambda x: (x["delta_pct"], x["costo_neto_q"], x["hogar_id"]), reverse=True)

            # Community Productive Matrix grouped strictly by (cod_mun, ig6_cod_poblado, ig6_lugar_poblado)
            comm_rows, comm_summary = _compute_community_productive_matrix(
                cur, filtered, req, is_parametric, req.evento_id, user
            )

    # KPIs & Distributions
    sankey_data = build_sankey_data(filtered)
    tot_h = len(filtered)
    tot_p = sum(int(x["personas_reales"]) for x in filtered)
    bruto_sum = round(sum(float(x["costo_bruto_q"]) for x in filtered), 2)
    desc_sum = round(sum(float(x["descuento_escudo_q"]) for x in filtered), 2)
    tramite_no_desc = round(sum(float(x["escudo_trace"]["monto_en_tramite_q"]) for x in filtered), 2)
    neto_sum = round(sum(float(x["costo_neto_q"]) for x in filtered), 2)
    avg_delta = round(sum(float(x["delta_pct"]) for x in filtered) / tot_h, 1) if tot_h else 0.0
    avg_resil = round(sum(float(x["vector_resiliencia_t0"]) for x in filtered) / tot_h, 1) if tot_h else 0.0
    avg_rec = round(sum(float(x["indice_recuperacion_pct"]) for x in filtered) / tot_h, 1) if tot_h else 0.0
    sin_rsh_cnt = sum(1 for x in filtered if x["sin_linea_base_rsh"])
    versioned_cnt = sum(1 for x in filtered if x["rsh2_version"] >= 1)

    levels_breakdown = []
    for lvl, clr in (("Crítica", "#e11d48"), ("Alta", "#f59e0b"), ("Media", "#06b6d4"), ("Baja", "#10b981")):
        sub = [x for x in scoped if x["nivel_delta"] == lvl]
        levels_breakdown.append({
            "nivel": lvl,
            "color": clr,
            "hogares": len(sub),
            "personas": sum(int(s["personas_reales"]) for s in sub),
            "pct": round((len(sub) / len(scoped)) * 100.0, 1) if scoped else 0.0,
        })

    routes_cards = []
    for rc in ROUTE_ORDER:
        rmeta = routes_meta[rc]
        sub = [x for x in scoped if x["ruta_asignada"] == rc]
        routes_cards.append({
            **rmeta,
            "hogares": len(sub),
            "personas": sum(int(s["personas_reales"]) for s in sub),
            "costo_bruto_q": round(sum(float(s["costo_bruto_q"]) for s in sub), 2),
            "descuento_escudo_q": round(sum(float(s["descuento_escudo_q"]) for s in sub), 2),
            "costo_neto_q": round(sum(float(s["costo_neto_q"]) for s in sub), 2),
        })

    n_f = tot_h or 1
    vectors_avg = [
        {
            "key": vk,
            "label": vlabel,
            "color": vcol,
            "cod": round(sum(x[vk]["cod"] for x in filtered) / n_f, 1) if tot_h else 0.0,
            "pct": round(sum(x[vk]["pct"] for x in filtered) / n_f, 1) if tot_h else 0.0,
        }
        for vk, vlabel, vcol in (
            ("vec_viv", "1. Daño Vivienda", "#e11d48"),
            ("vec_ing", "2. Caída Ingresos", "#f59e0b"),
            ("vec_prod", "3. Cultivos / Activos", "#14b8a6"),
            ("vec_alim", "4. Deterioro Alimentario", "#6366f1"),
        )
    ]

    rsh2_counts: Dict[str, int] = {}
    for x in filtered:
        st_r = x["estado_rsh2"]
        rsh2_counts[st_r] = rsh2_counts.get(st_r, 0) + 1

    dynamic_agg = run_rsh_dynamic_aggregator(filtered, req.agg_op)

    is_vis = user["rol"] == "visualizador"
    pii_unlocked = bool(user.get("pii_unlocked"))
    total_pages = max(1, (tot_h + req.page_size - 1) // req.page_size)
    page_num = min(req.page, total_pages)
    start = (page_num - 1) * req.page_size
    slice_rows = [] if is_vis else filtered[start : start + req.page_size]

    def _fmt_row(r: Dict[str, Any]) -> Dict[str, Any]:
        ident = format_household_identity(r, pii_unlocked=pii_unlocked)
        cui_v = ident["cui_visible"]
        if r["sin_linea_base_rsh"]:
            tit_v = (
                f"{r['titular_nombre']} (EDAN #{r['edan_id']})"
                if (pii_unlocked and not is_minor_protected(r.get("titular_cui_anon")))
                else f"Hogar EDAN #{r['edan_id']} [SIN_LINEA_BASE_RSH]"
            )
            cui_v = "****MENOR**** [LEY PINA]" if is_minor_protected(r.get("titular_cui_anon")) else (r.get("titular_cui_anon") or "SIN_DATO")
        else:
            tit_v = ident["titular_visible"]

        return {
            "hogar_id": r["hogar_id"],
            "hogar_id_rsh": r["hogar_id_rsh"],
            "edan_id": r["edan_id"],
            "cod_mun": r["cod_mun"],
            "municipio": r["municipio"],
            "ig6_cod_poblado": r["ig6_cod_poblado"],
            "ig6_lugar_poblado": r["ig6_lugar_poblado"],
            "titular_visible": tit_v,
            "cui_visible": cui_v,
            "hogar_sin_adulto_registrado": r["hogar_sin_adulto_registrado"],
            "sin_linea_base_rsh": r["sin_linea_base_rsh"],
            "origen_dato": r["origen_dato"],
            "estrato_t0": r["estrato_t0"],
            "estrato_t1": r["estrato_t1"],
            "estrato_t3_rsh2": r["estrato_t3_rsh2"],
            "personas_reales": r["personas_reales"],
            "menores_hogar": r["menores_hogar"],
            "es_agricola_demo": r["es_agricola_demo"],
            "ha_cultivo_demo": r["ha_cultivo_demo"],
            "vec_viv": r["vec_viv"],
            "vec_ing": r["vec_ing"],
            "vec_prod": r["vec_prod"],
            "vec_alim": r["vec_alim"],
            "delta_pct": r["delta_pct"],
            "delta_cod": r["delta_cod"],
            "nivel_delta": r["nivel_delta"],
            "vector_resiliencia_t0": r["vector_resiliencia_t0"],
            "ruta_asignada": r["ruta_asignada"],
            "ruta_codigo_corto": r["ruta_codigo_corto"],
            "ruta_nombre_oficial": r["ruta_nombre_oficial"],
            "ruta_instituciones": r["ruta_instituciones"],
            "costo_bruto_q": r["costo_bruto_q"],
            "descuento_escudo_q": r["descuento_escudo_q"],
            "costo_neto_q": r["costo_neto_q"],
            "escudo_trace": r["escudo_trace"],
            "ingreso_t0_q": r["ingreso_t0_q"],
            "ingreso_t1_q": r["ingreso_t1_q"],
            "ingreso_t3_rsh2_q": r["ingreso_t3_rsh2_q"],
            "indice_recuperacion_pct": r["indice_recuperacion_pct"],
            "estado_rsh2": r["estado_rsh2"],
            "rsh2_version": r["rsh2_version"],
            "rsh2_dias": r["rsh2_dias"],
            "rsh2_hito": r["rsh2_hito"],
            "utm16n_x": r["utm16n_x"],
            "utm16n_y": r["utm16n_y"],
        }

    resp = {
        "evento": {
            "evento_id": evt["evento_id"],
            "nombre": evt["nombre"],
            "flujo": evt["flujo"],
            "estado": evt["estado"],
            "corte_id": corte_id,
            "padron_version_id": evt["padron_version_id"],
            "activacion_escudo_id": evt.get("activacion_escudo_id"),
            "estado_lote_escudo": act_row["estado_lote"] if act_row else ("CANCELADO_SIN_IMPACTO" if is_cancelled else "SIN_ESCUDO"),
            "tiene_edan": bool(evt["tiene_edan"]),
            "es_cancelado_sin_impacto": is_cancelled,
            "modo_entrada_efectivo": (
                "CANCELADO_SIN_IMPACTO"
                if is_cancelled
                else ("MODO_ESTIMACION_PARAMETRICA" if is_parametric else "ENCADENADO_BRUJULA")
            ),
            "leyenda_estimacion_preliminar": is_parametric,
        },
        "kpis": {
            "hogares_analizados": tot_h,
            "personas_analizadas": tot_p,
            "sin_linea_base_rsh": sin_rsh_cnt,
            "ambiguos_retenidos_brujula": ambiguos_retenidos,
            "delta_promedio_pct": avg_delta,
            "vector_resiliencia_promedio": avg_resil,
            "indice_recuperacion_promedio_pct": avg_rec,
            "costo_bruto_total_q": bruto_sum,
            "descuento_escudo_desembolsado_q": desc_sum,
            "monto_escudo_en_tramite_no_descontado_q": tramite_no_desc,
            "inversion_neta_total_q": neto_sum,
            "hogares_con_rsh2_versionado": versioned_cnt,
            "hogares_recuperados_o_superados": rsh2_counts.get("RECUPERADO_LINEA_BASE", 0) + rsh2_counts.get("SUPERADO_MEJOR_T0", 0),
        },
        "inmutabilidad_rsh": {
            "rsh_hogares_intacto": rsh_hogares_total_bd,
            "rsh_personas_intacto": rsh_personas_total_bd,
            "tabla_versionada": "public.seguimiento_rsh2",
            "regla": "seguimiento_rsh2 jamás sobreescribe public.rsh_hogares ni public.rsh_personas",
        },
        "levels_breakdown": levels_breakdown,
        "vectors_avg": vectors_avg,
        "sankey": sankey_data,
        "routes_cards": routes_cards,
        "rsh2_breakdown": [{"estado": k, "hogares": v} for k, v in sorted(rsh2_counts.items())],
        "community_productive_matrix": {
            "resumen": comm_summary,
            "rows": comm_rows,
        },
        "dynamic_aggregator": dynamic_agg,
        "delta_page": {
            "rbac_masked_view": is_vis,
            "pii_unlocked": pii_unlocked,
            "page": page_num,
            "page_size": req.page_size,
            "total_rows": tot_h,
            "total_pages": total_pages,
            "rows": [_fmt_row(r) for r in slice_rows],
        },
    }
    if include_all_rows:
        resp["rows_internal"] = filtered if not is_vis else []
    return resp


def get_delta_map_layers(
    cod_muns: List[str],
    evento_id: str,
    entry_mode: str,
    buffer_m: float,
    hazard_filter: str,
    user: Dict[str, Any],
    buffers_by_hazard: Optional[Any] = None,
) -> Dict[str, Any]:
    muns_list = cod_muns or ["1607", "1909"]
    hz_clause = "" if hazard_filter == "ALL" else " AND tipo_amenaza = %s"
    hz_params = [] if hazard_filter == "ALL" else [hazard_filter]
    user_inst = user.get("institucion", "MIDES")
    session_id = user.get("sesion_id", "default-session")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT cod_mun, municipio, departamento,
                       ST_AsGeoJSON(ST_SimplifyPreserveTopology(ST_Transform(geom, 4326), 0.0005)) AS geojson
                FROM public.territorio_municipios WHERE cod_mun = ANY(%s);
                """,
                (muns_list,),
            )
            fc_muns = _rows_to_fc(cur.fetchall())

            cur.execute(
                """
                WITH m AS (SELECT ST_Union(geom) AS geom FROM public.territorio_municipios WHERE cod_mun = ANY(%s))
                SELECT r.id, COALESCE(r.nombre, 'Cauce') AS nombre,
                       ST_AsGeoJSON(ST_Transform(ST_Intersection(r.geom, m.geom), 4326)) AS geojson
                FROM public.rios r CROSS JOIN m
                WHERE m.geom IS NOT NULL AND r.geom && m.geom AND ST_Intersects(r.geom, m.geom);
                """,
                (muns_list,),
            )
            fc_rios = _rows_to_fc(cur.fetchall())

            cur.execute(
                """
                SELECT parcela_id, cod_mun, tipo_cultivo,
                       ROUND((ST_Area(geom)/10000.0)::numeric, 1) AS ha,
                       ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson
                FROM public.cultivos_demo WHERE cod_mun = ANY(%s);
                """,
                (muns_list,),
            )
            fc_cultivos = _rows_to_fc(cur.fetchall())

            poblados_layers = fetch_poblados_ine_map_layers(cur, muns_list)
            fc_poblados = poblados_layers["lugares_poblados"]
            fc_poblados_labels = poblados_layers["lugares_poblados_labels"]

            cur.execute(
                f"""
                SELECT 'H-' || huella_id::text AS id, tipo_amenaza, nivel_severidad, origen, nombre,
                       ST_AsGeoJSON(ST_Transform(geom_analisis, 4326)) AS geojson
                FROM public.huellas_evento_real
                WHERE evento_id = %s AND cod_mun = ANY(%s) {hz_clause}
                UNION ALL
                SELECT 'USR-' || t.trazo_id::text AS id, t.tipo_amenaza, t.nivel_severidad, 'USUARIO_' || t.modo_dibujo AS origen, t.nombre,
                       ST_AsGeoJSON(ST_Transform(t.geom_analisis, 4326)) AS geojson
                FROM public.trazos_amenaza_usuario t
                WHERE {USER_TRACE_VISIBILITY_SQL} {hz_clause};
                """,
                [evento_id, muns_list, *hz_params, user_inst, session_id, *hz_params],
            )
            fc_huella = _rows_to_fc(cur.fetchall())

            cur.execute(
                f"""
                WITH m AS (SELECT ST_Buffer(ST_Union(geom), 2500.0) AS geom FROM public.territorio_municipios WHERE cod_mun = ANY(%s))
                SELECT 'ESC-' || a.amenaza_id::text AS id, a.tipo_amenaza, a.nivel_severidad, a.descripcion,
                       ST_AsGeoJSON(ST_Transform(a.geom_analisis, 4326)) AS geojson
                FROM public.amenazas_escenarios a CROSS JOIN m
                WHERE 1=1 {hz_clause} AND m.geom IS NOT NULL AND a.geom_analisis && m.geom AND ST_Intersects(a.geom_analisis, m.geom);
                """,
                [muns_list, *hz_params],
            )
            fc_amenazas = _rows_to_fc(cur.fetchall())

            cur.execute(
                """
                SELECT a.albergue_id, a.cod_mun, a.nombre_plantel, a.capacidad_esfera,
                       a.registros_mineduc_fusionados,
                       EXISTS (
                           SELECT 1 FROM public.huellas_evento_real h
                           WHERE h.evento_id = %s AND ST_Intersects(a.geom, h.geom_analisis)
                       ) AS en_zona_riesgo,
                       ST_AsGeoJSON(ST_Transform(a.geom, 4326)) AS geojson
                FROM public.albergues_merc a WHERE a.cod_mun = ANY(%s);
                """,
                (evento_id, muns_list),
            )
            fc_albergues = _rows_to_fc(cur.fetchall())

            cur.execute(
                """
                SELECT salud_id, cod_mun, servicio, tipo_serv,
                       ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson
                FROM public.red_medica_apoyo WHERE cod_mun = ANY(%s);
                """,
                (muns_list,),
            )
            fc_salud = _rows_to_fc(cur.fetchall())

    # Household points for DELTA map (hidden strictly for visualizador RBAC)
    fc_delta_pts = {"type": "FeatureCollection", "features": []}
    if user["rol"] != "visualizador":
        an_req = DeltaAnalyzeRequest(
            cod_muns=muns_list,
            evento_id=evento_id,
            entry_mode=entry_mode if entry_mode in ("AUTO", "CHAINED", "PARAMETRIC") else "AUTO",
            buffer_m=buffer_m,
            buffers_by_hazard=resolve_hazard_buffers(buffer_m, buffers_by_hazard) if buffers_by_hazard is not None else None,
            hazard_filter=hazard_filter if hazard_filter in ("ALL", "INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO") else "ALL",
            page=1,
            page_size=10,
        )
        res = analyze_delta(an_req, user, include_all_rows=True)
        rows = res.get("rows_internal") or []
        if rows:
            with get_conn() as conn:
                with conn.cursor() as cur:
                    rsh_ids = [int(r["hogar_id_rsh"]) for r in rows if r["hogar_id_rsh"] is not None][:2500]
                    edan_ids = [int(r["edan_id"]) for r in rows if r["hogar_id_rsh"] is None and r["edan_id"] is not None][:500]
                    geom_by_rsh: Dict[int, Any] = {}
                    geom_by_edan: Dict[int, Any] = {}
                    if rsh_ids:
                        cur.execute(
                            "SELECT hogar_id, ST_AsGeoJSON(ST_Transform(geom, 4326)) AS gj FROM public.rsh_hogares WHERE hogar_id = ANY(%s);",
                            (rsh_ids,),
                        )
                        for g in cur.fetchall():
                            geom_by_rsh[int(g["hogar_id"])] = json.loads(g["gj"])
                    if edan_ids:
                        cur.execute(
                            "SELECT edan_id, ST_AsGeoJSON(ST_Transform(geom, 4326)) AS gj FROM public.edan_hogares_consolidados WHERE edan_id = ANY(%s);",
                            (edan_ids,),
                        )
                        for g in cur.fetchall():
                            geom_by_edan[int(g["edan_id"])] = json.loads(g["gj"])

            feats = []
            for r in rows[:2500]:
                g = geom_by_rsh.get(r["hogar_id_rsh"]) if r["hogar_id_rsh"] is not None else geom_by_edan.get(r["edan_id"])
                if not g:
                    continue
                feats.append({
                    "type": "Feature",
                    "geometry": g,
                    "properties": {
                        "hogar_id": r["hogar_id"],
                        "ig6_cod_poblado": r["ig6_cod_poblado"],
                        "ig6_lugar_poblado": r["ig6_lugar_poblado"],
                        "nivel_delta": r["nivel_delta"],
                        "delta_pct": r["delta_pct"],
                        "delta_cod": r["delta_cod"],
                        "ruta_asignada": r["ruta_asignada"],
                        "ruta_codigo_corto": r["ruta_codigo_corto"],
                        "costo_neto_q": r["costo_neto_q"],
                        "estado_rsh2": r["estado_rsh2"],
                        "sin_linea_base_rsh": r["sin_linea_base_rsh"],
                    },
                })
            fc_delta_pts = {"type": "FeatureCollection", "features": feats}

    return {
        "rbac_points_hidden": user["rol"] == "visualizador",
        "municipios": fc_muns,
        "rios": fc_rios,
        "cultivos": fc_cultivos,
        "lugares_poblados": fc_poblados,
        "lugares_poblados_labels": fc_poblados_labels,
        "amenazas": fc_amenazas,
        "huella_real": fc_huella,
        "albergues": fc_albergues,
        "red_medica": fc_salud,
        "delta_hogares_points": fc_delta_pts,
    }


def get_delta_household_detail(
    hogar_id: int,
    evento_id: str,
    user: Dict[str, Any],
    entry_mode: str = "AUTO",
) -> Dict[str, Any]:
    if user["rol"] == "visualizador":
        raise PermissionError("RBAC: El rol 'visualizador' no tiene acceso a fichas individuales ni integrantes por hogar.")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT cod_mun FROM public.rsh_hogares WHERE hogar_id = %s;",
                (hogar_id,),
            )
            rh_row = cur.fetchone()
            edan_only_id = None
            if rh_row:
                cod_muns = [rh_row["cod_mun"]]
            else:
                edan_only_id = hogar_id - 9900000 if hogar_id >= 9900000 else hogar_id
                cur.execute(
                    "SELECT cod_mun FROM public.edan_hogares_consolidados WHERE edan_id = %s;",
                    (edan_only_id,),
                )
                erow = cur.fetchone()
                if not erow:
                    raise LookupError(f"Hogar #{hogar_id} no encontrado en RSH ni en boletas EDAN.")
                cod_muns = [erow["cod_mun"]]

    an_req = DeltaAnalyzeRequest(
        cod_muns=cod_muns,
        evento_id=evento_id,
        entry_mode=entry_mode if entry_mode in ("AUTO", "CHAINED", "PARAMETRIC") else "AUTO",
        page=1,
        page_size=10,
    )
    res = analyze_delta(an_req, user, include_all_rows=True)
    target = next((r for r in (res.get("rows_internal") or []) if int(r["hogar_id"]) == int(hogar_id)), None)
    if not target and entry_mode == "AUTO":
        an_req.entry_mode = "PARAMETRIC"
        res = analyze_delta(an_req, user, include_all_rows=True)
        target = next((r for r in (res.get("rows_internal") or []) if int(r["hogar_id"]) == int(hogar_id)), None)
    if not target:
        raise LookupError(f"Hogar #{hogar_id} no forma parte del universo afectado del evento {evento_id}.")

    pii_unlocked = bool(user.get("pii_unlocked"))
    ident = format_household_identity(target, pii_unlocked=pii_unlocked)
    if target["sin_linea_base_rsh"]:
        tit_v = (
            f"{target['titular_nombre']} (EDAN #{target['edan_id']})"
            if (pii_unlocked and not is_minor_protected(target.get("titular_cui_anon")))
            else f"Hogar EDAN #{target['edan_id']} [SIN_LINEA_BASE_RSH]"
        )
        cui_v = "****MENOR**** [LEY PINA]" if is_minor_protected(target.get("titular_cui_anon")) else (target.get("titular_cui_anon") or "SIN_DATO")
    else:
        tit_v = ident["titular_visible"]
        cui_v = ident["cui_visible"]

    members: List[Dict[str, Any]] = []
    history: List[Dict[str, Any]] = []
    with get_conn() as conn:
        with conn.cursor() as cur:
            if target["hogar_id_rsh"] is not None:
                cur.execute(
                    """
                    SELECT id, personas_id, hogar_id, cui_anon, nombre_persona, bono_social
                    FROM public.rsh_personas
                    WHERE hogar_id = %s
                    ORDER BY id ASC;
                    """,
                    (target["hogar_id_rsh"],),
                )
                members = [format_member_identity(m, pii_unlocked=pii_unlocked) for m in cur.fetchall()]
                cur.execute(
                    """
                    SELECT rsh2_id, version_num, es_vigente, dias_post_evento, hito_seguimiento,
                           estrato_t0_inmutable, estrato_t1_post_choque, estrato_t3_rsh2,
                           ingreso_t0_q, ingreso_t1_q, ingreso_t3_rsh2_q, indice_recuperacion_pct,
                           estado_rsh2, fuente_medicion, observaciones_rsh2, registrado_por, creado_en
                    FROM public.seguimiento_rsh2
                    WHERE evento_id = %s AND hogar_id_rsh = %s
                    ORDER BY version_num DESC;
                    """,
                    (evento_id, target["hogar_id_rsh"]),
                )
                history = cur.fetchall()
            elif target["edan_id"] is not None:
                cur.execute(
                    """
                    SELECT integrante_edan_id, rol_parentesco, edad, es_menor, nombre_edan, cui_edan_anon
                    FROM public.edan_integrantes_sin_rsh
                    WHERE edan_id = %s
                    ORDER BY integrante_edan_id ASC;
                    """,
                    (target["edan_id"],),
                )
                for im in cur.fetchall():
                    minor = bool(im["es_menor"]) or is_minor_protected(im["cui_edan_anon"])
                    members.append({
                        "id": im["integrante_edan_id"],
                        "personas_id": None,
                        "nombre_visible": "PROTEGIDO LEY PINA" if minor else (im["nombre_edan"] if pii_unlocked else im["rol_parentesco"]),
                        "cui_visible": "****MENOR****" if minor else (im["cui_edan_anon"] or "SIN_DATO"),
                        "bono_social": 0,
                        "ley_pina_protegido": minor,
                    })
                cur.execute(
                    """
                    SELECT rsh2_id, version_num, es_vigente, dias_post_evento, hito_seguimiento,
                           estrato_t0_inmutable, estrato_t1_post_choque, estrato_t3_rsh2,
                           ingreso_t0_q, ingreso_t1_q, ingreso_t3_rsh2_q, indice_recuperacion_pct,
                           estado_rsh2, fuente_medicion, observaciones_rsh2, registrado_por, creado_en
                    FROM public.seguimiento_rsh2
                    WHERE evento_id = %s AND edan_id = %s
                    ORDER BY version_num DESC;
                    """,
                    (evento_id, target["edan_id"]),
                )
                history = cur.fetchall()

    for hrow in history:
        if hrow.get("creado_en"):
            hrow["creado_en"] = hrow["creado_en"].isoformat()

    return {
        "evento": res["evento"],
        "hogar": {
            **target,
            "titular_visible": tit_v,
            "cui_visible": cui_v,
        },
        "members": members,
        "rsh2_history": history,
    }


def simulate_hypothetical_case(req: HypotheticalCaseRequest) -> Dict[str, Any]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            routes_meta = _load_routes_catalog(cur)

    v_viv = normalize_dual_vector(None, req.viv_pct)
    v_ing = normalize_dual_vector(None, req.ing_pct)
    v_prod = normalize_dual_vector(None, req.prod_pct if req.es_agricola else 0.0)
    v_alim = normalize_dual_vector(None, req.alim_pct)

    d_calc = compute_delta_vectors_score(
        v_viv["pct"],
        v_ing["pct"],
        v_prod["pct"],
        v_alim["pct"],
        req.es_agricola,
        req.delta_weights,
        amenazas_count=2 if req.multiamenaza else 1,
    )

    if req.ruta_override == "AUTO":
        ruta_cod = classify_recovery_route(
            v_viv["cod"], v_viv["pct"], v_ing["cod"], v_prod["cod"], v_prod["pct"], v_alim["pct"], req.es_agricola
        )
        rmeta = routes_meta[ruta_cod]
    elif req.ruta_override == "SIN_INTERVENCION":
        ruta_cod = "SIN_INTERVENCION"
        rmeta = {
            "ruta_cod": "SIN_INTERVENCION",
            "codigo_corto": "Sin Intervención",
            "nombre_oficial": "Contrafactual · Sin Intervención Estatal",
            "instituciones_rectoras": "N/A (Contrafactual)",
            "monto_bruto_base_q": 0.0,
            "factor_recuperacion_180d": 0.42,
            "componentes": ["Sin paquete de recuperación (trayectoria contrafactual de referencia)"],
        }
    else:
        ruta_cod = req.ruta_override
        rmeta = routes_meta[ruta_cod]

    esc_applies = req.escudo_estado == "DESEMBOLSADO" and req.escudo_monto_q > 0
    esc_desc = round(float(req.escudo_monto_q), 2) if esc_applies else 0.0
    bruto_q = float(rmeta["monto_bruto_base_q"])
    neto_q = round(max(0.0, bruto_q - esc_desc), 2)

    resil_t0 = compute_resilience_vector(
        req.estrato_t0, req.rai_vivienda_t0, 1 if req.estrato_t0 != "No Pobre" else 0, esc_applies, False
    )

    inc_t0 = float(req.ingreso_mensual_t0_q)
    inc_t1 = round(inc_t0 * max(0.08, 1.0 - (v_ing["pct"] / 100.0)), 2)
    est_t1 = _derive_t1_stratum(
        req.estrato_t0, inc_t1, req.personas_hogar, d_calc["delta_cod"],
        req.umbral_extrema_pc_q, req.umbral_pobreza_pc_q, False
    )

    # Trajectory 0 -> 15 -> 45 -> 90 -> 120 -> 180 days (Intervention vs Counterfactual)
    resil_boost = (resil_t0 - 30.0) / 500.0
    target_factor = min(1.16, max(0.42, float(rmeta["factor_recuperacion_180d"]) + resil_boost))
    no_int_factor = max(0.35, min(0.62, 0.44 + resil_boost))

    milestones = [
        (0, "Día 0 · RSH Base T0", 1.0, 1.0),
        (15, "Día 15 · Choque EDAN T1", None, None),
        (45, "Día 45 · Activación Ruta", 0.28, 0.08),
        (90, "Día 90 · Seguimiento Medio", 0.56, 0.16),
        (120, "Día 120 · Consolidación", 0.78, 0.22),
        (180, "Día 180 · RSH2 Final T3", 1.0, 0.28),
    ]
    inc_target_180 = max(inc_t1, inc_t0 * target_factor)
    inc_noint_180 = max(inc_t1, inc_t0 * no_int_factor)

    curva: List[Dict[str, Any]] = []
    for day, label, prog_int, prog_no in milestones:
        if day > req.dias_seguimiento and day != 180:
            pass
        if day == 0:
            q_int, q_no = inc_t0, inc_t0
        elif day == 15:
            q_int, q_no = inc_t1, inc_t1
        else:
            q_int = round(inc_t1 + (inc_target_180 - inc_t1) * prog_int, 2)
            q_no = round(inc_t1 + (inc_noint_180 - inc_t1) * prog_no, 2)
        curva.append({
            "dia": day,
            "hito": label,
            "con_intervencion_q": q_int,
            "sin_intervencion_q": q_no,
            "linea_base_t0_q": inc_t0,
        })

    # Interpolated outcome at requested dias_seguimiento
    frac = max(0.0, min(1.0, (req.dias_seguimiento - 15) / 165.0)) if req.dias_seguimiento > 15 else 0.0
    inc_t3 = round(inc_t1 + (inc_target_180 - inc_t1) * frac, 2) if req.dias_seguimiento > 15 else inc_t1
    est_rsh2, est_t3 = _derive_rsh2_status_and_stratum(
        req.estrato_t0, inc_t0, inc_t3, req.personas_hogar,
        req.umbral_extrema_pc_q, req.umbral_pobreza_pc_q, False
    )
    rec_pct = round(min(125.0, (inc_t3 / inc_t0) * 100.0), 1) if inc_t0 > 0 else 0.0

    return {
        "referencia_hogar_id": req.referencia_hogar_id,
        "linea_base_t0": {
            "estrato_t0": req.estrato_t0,
            "es_agricola": req.es_agricola,
            "personas_hogar": req.personas_hogar,
            "menores_hogar": req.menores_hogar,
            "ingreso_mensual_t0_q": inc_t0,
            "ingreso_pc_t0_q": round(inc_t0 / req.personas_hogar, 2),
            "rai_vivienda_t0": req.rai_vivienda_t0,
            "ha_cultivo_t0": req.ha_cultivo_t0 if req.es_agricola else 0.0,
            "vector_resiliencia_t0": resil_t0,
        },
        "vectores_t1": {
            "viv": v_viv,
            "ing": v_ing,
            "prod": v_prod,
            "alim": v_alim,
        },
        "delta": {
            **d_calc,
            "estrato_t1": est_t1,
            "ingreso_t1_q": inc_t1,
            "ingreso_pc_t1_q": round(inc_t1 / req.personas_hogar, 2),
        },
        "respuesta_y_escudo": {
            "ruta_cod": ruta_cod,
            "codigo_corto": rmeta["codigo_corto"],
            "nombre_oficial": rmeta["nombre_oficial"],
            "instituciones_rectoras": rmeta["instituciones_rectoras"],
            "componentes": rmeta["componentes"],
            "costo_bruto_q": bruto_q,
            "escudo_estado": req.escudo_estado,
            "escudo_descuento_aplicado_q": esc_desc,
            "escudo_nota": "Descontado (estado DESEMBOLSADO)" if esc_applies else f"Sin descuento ({req.escudo_estado}: solo DESEMBOLSADO descuenta)",
            "costo_neto_q": neto_q,
        },
        "seguimiento_rsh2": {
            "dias_seguimiento": req.dias_seguimiento,
            "ingreso_t3_q": inc_t3,
            "ingreso_pc_t3_q": round(inc_t3 / req.personas_hogar, 2),
            "estrato_t3_rsh2": est_t3,
            "estado_rsh2": est_rsh2,
            "indice_recuperacion_pct": rec_pct,
            "umbral_extrema_pc_q": req.umbral_extrema_pc_q,
            "umbral_pobreza_pc_q": req.umbral_pobreza_pc_q,
        },
        "curva_trayectoria": curva,
    }


def record_rsh2_followup(req: Rsh2RecordRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    if user["rol"] == "visualizador":
        raise PermissionError("RBAC: El rol 'visualizador' no puede registrar mediciones RSH2.")

    detail = get_delta_household_detail(req.hogar_id, req.evento_id, user, entry_mode="AUTO")
    h = detail["hogar"]
    hogar_id_rsh = h["hogar_id_rsh"]
    edan_id = h["edan_id"]
    is_sin = bool(h["sin_linea_base_rsh"])

    with get_conn() as conn:
        with conn.cursor() as cur:
            params_db = _load_delta_params(cur)
            umbral_ex = params_db["umbral_pobreza_extrema_pc_q"]
            umbral_pb = params_db["umbral_pobreza_general_pc_q"]

            auto_estado, auto_est_t3 = _derive_rsh2_status_and_stratum(
                h["estrato_t0"], float(h["ingreso_t0_q"]), float(req.ingreso_t3_rsh2_q),
                int(h["personas_reales"]), umbral_ex, umbral_pb, is_sin
            )
            eff_estado = req.estado_rsh2 or auto_estado
            eff_est_t3 = req.estrato_t3_rsh2 or auto_est_t3
            rec_pct = round(min(130.0, (float(req.ingreso_t3_rsh2_q) / max(1.0, float(h["ingreso_t0_q"]))) * 100.0), 1)
            hito = f"DIA_{req.dias_post_evento}"

            if hogar_id_rsh is not None:
                cur.execute(
                    "SELECT COALESCE(MAX(version_num), 0)::int AS max_v FROM public.seguimiento_rsh2 WHERE evento_id = %s AND hogar_id_rsh = %s;",
                    (req.evento_id, hogar_id_rsh),
                )
                prev_v = int(cur.fetchone()["max_v"])
                cur.execute(
                    "UPDATE public.seguimiento_rsh2 SET es_vigente = false WHERE evento_id = %s AND hogar_id_rsh = %s AND es_vigente = true;",
                    (req.evento_id, hogar_id_rsh),
                )
            else:
                cur.execute(
                    "SELECT COALESCE(MAX(version_num), 0)::int AS max_v FROM public.seguimiento_rsh2 WHERE evento_id = %s AND hogar_id_rsh IS NULL AND edan_id = %s;",
                    (req.evento_id, edan_id),
                )
                prev_v = int(cur.fetchone()["max_v"])
                cur.execute(
                    "UPDATE public.seguimiento_rsh2 SET es_vigente = false WHERE evento_id = %s AND hogar_id_rsh IS NULL AND edan_id = %s AND es_vigente = true;",
                    (req.evento_id, edan_id),
                )

            next_v = prev_v + 1
            cur.execute(
                """
                INSERT INTO public.seguimiento_rsh2 (
                    evento_id, hogar_id_rsh, edan_id, sin_linea_base_rsh,
                    version_num, es_vigente, dias_post_evento, hito_seguimiento,
                    cod_mun, ig6_cod_poblado, ig6_lugar_poblado,
                    estrato_t0_inmutable, estrato_t1_post_choque, estrato_t3_rsh2,
                    viv_cod_t1, viv_pct_t1, ing_cod_t1, ing_pct_t1, prod_cod_t1, prod_pct_t1, alim_cod_t1, alim_pct_t1,
                    delta_cod, delta_pct, nivel_delta, vector_resiliencia_t0,
                    ruta_asignada, costo_bruto_q, descuento_escudo_desembolsado_q, costo_neto_q,
                    ingreso_t0_q, ingreso_t1_q, ingreso_t3_rsh2_q, indice_recuperacion_pct,
                    estado_rsh2, fuente_medicion, observaciones_rsh2, institucion_autora, registrado_por
                )
                VALUES (
                    %s, %s, %s, %s,
                    %s, true, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, 'CAPTURA_OPERATIVA_RSH2', %s, %s, %s
                )
                RETURNING rsh2_id, version_num, dias_post_evento, hito_seguimiento, estrato_t3_rsh2, ingreso_t3_rsh2_q, indice_recuperacion_pct, estado_rsh2;
                """,
                (
                    req.evento_id, hogar_id_rsh, edan_id, is_sin,
                    next_v, req.dias_post_evento, hito,
                    h["cod_mun"], h["ig6_cod_poblado"], h["ig6_lugar_poblado"],
                    h["estrato_t0"], h["estrato_t1"], eff_est_t3,
                    h["vec_viv"]["cod"], h["vec_viv"]["pct"], h["vec_ing"]["cod"], h["vec_ing"]["pct"],
                    h["vec_prod"]["cod"], h["vec_prod"]["pct"], h["vec_alim"]["cod"], h["vec_alim"]["pct"],
                    h["delta_cod"], h["delta_pct"], h["nivel_delta"], h["vector_resiliencia_t0"],
                    h["ruta_asignada"], h["costo_bruto_q"], h["descuento_escudo_q"], h["costo_neto_q"],
                    h["ingreso_t0_q"], h["ingreso_t1_q"], req.ingreso_t3_rsh2_q, rec_pct,
                    eff_estado, req.observaciones_rsh2 or f"Registro RSH2 v{next_v} ({hito})",
                    user["institucion"], user["username"],
                ),
            )
            inserted = cur.fetchone()

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        "REGISTRO_VERSION_RSH2",
        f"Evento {req.evento_id} · Hogar #{req.hogar_id} -> v{next_v} ({hito} · {eff_estado} · Q{req.ingreso_t3_rsh2_q}). rsh_hogares/rsh_personas intactos.",
        user.get("ip_origen", "127.0.0.1"),
    )
    return {
        "rsh2_record": inserted,
        "hogar_id": req.hogar_id,
        "rsh_base_intacto": True,
    }


def get_rsh2_history(hogar_id: int, evento_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
    detail = get_delta_household_detail(hogar_id, evento_id, user, entry_mode="AUTO")
    return {
        "hogar_id": hogar_id,
        "evento_id": evento_id,
        "versions": detail["rsh2_history"],
    }


def generate_sample_rsh2_xlsx(cod_muns: List[str], evento_id: str = "EVT-2026-POL-01") -> bytes:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT e.hogar_id_rsh, rh.cod_mun, rh.ig6_lugar_poblado, rh.pmt_clas, rh.ingreso_mensual_q_demo
                FROM public.edan_hogares_consolidados e
                JOIN public.rsh_hogares rh ON rh.hogar_id = e.hogar_id_rsh
                WHERE e.evento_id = %s AND rh.cod_mun = ANY(%s)
                  AND e.metodo_correlacion <> 'AMBIGUO_REQUIERE_REVISION'
                ORDER BY e.edan_id ASC
                LIMIT 12;
                """,
                (evento_id, cod_muns or ["1607", "1909"]),
            )
            rows = cur.fetchall()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Seguimiento_RSH2_0_180d"
    ws.append([
        "hogar_id", "cod_mun", "ig6_lugar_poblado", "dias_post_evento",
        "ingreso_t3_rsh2_q", "estrato_t3_rsh2", "estado_rsh2", "observaciones_rsh2",
    ])
    for idx, r in enumerate(rows, 1):
        inc0 = float(r["ingreso_mensual_q_demo"] or 1800.0)
        ws.append([
            r["hogar_id_rsh"], r["cod_mun"], r["ig6_lugar_poblado"],
            180 if idx % 2 == 0 else 120,
            round(inc0 * (1.06 if idx % 3 == 0 else 0.96), 2),
            "No Pobre" if idx % 3 == 0 else r["pmt_clas"],
            "SUPERADO_MEJOR_T0" if idx % 3 == 0 else "RECUPERADO_LINEA_BASE",
            f"Levantamiento longitudinal RSH2 muestra #{idx}",
        ])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def ingest_rsh2_file(
    filename: str,
    content: bytes,
    evento_id: str,
    user: Dict[str, Any],
) -> Dict[str, Any]:
    if user["rol"] == "visualizador":
        raise PermissionError("RBAC: El rol 'visualizador' no puede importar mediciones RSH2.")

    lower = filename.lower()
    if lower.endswith(".csv"):
        df = pd.read_csv(io.BytesIO(content))
    elif lower.endswith((".xlsx", ".xls")):
        df = pd.read_excel(io.BytesIO(content))
    else:
        raise ValueError("Formato RSH2 no soportado. Usa .xlsx, .xls o .csv.")

    cols = {c.lower().strip(): c for c in df.columns}
    hid_col = cols.get("hogar_id") or cols.get("hogar_id_rsh")
    inc_col = cols.get("ingreso_t3_rsh2_q") or cols.get("ingreso_t3_q") or cols.get("ingreso_q")
    days_col = cols.get("dias_post_evento") or cols.get("dias")
    est_col = cols.get("estrato_t3_rsh2")
    stat_col = cols.get("estado_rsh2")
    obs_col = cols.get("observaciones_rsh2") or cols.get("observaciones")

    if not hid_col or not inc_col:
        raise ValueError("La plantilla RSH2 requiere columnas 'hogar_id' e 'ingreso_t3_rsh2_q'.")

    lote_id = f"RSH2-{uuid.uuid4().hex[:8].upper()}"
    procesados = 0
    cuarentena = 0

    for idx, rec in df.iterrows():
        raw_hid = rec.get(hid_col)
        raw_inc = rec.get(inc_col)
        try:
            hid_val = int(float(str(raw_hid).strip()))
            inc_val = float(str(raw_inc).strip())
            dias_val = int(float(str(rec.get(days_col, 180)).strip())) if days_col and not pd.isna(rec.get(days_col)) else 180
            dias_val = max(0, min(180, dias_val))
            est_val = str(rec.get(est_col)).strip() if est_col and not pd.isna(rec.get(est_col)) else None
            if est_val not in ("No Pobre", "Pobreza", "Pobreza Extrema"):
                est_val = None
            stat_val = str(rec.get(stat_col)).strip() if stat_col and not pd.isna(rec.get(stat_col)) else None
            if stat_val not in ("SUPERADO_MEJOR_T0", "RECUPERADO_LINEA_BASE", "EN_RECUPERACION", "CRITICO_PERSISTENTE", "CANDIDATO_NUEVO_RSH"):
                stat_val = None
            obs_val = str(rec.get(obs_col)).strip() if obs_col and not pd.isna(rec.get(obs_col)) else f"Lote RSH2 {lote_id}"

            record_rsh2_followup(
                Rsh2RecordRequest(
                    evento_id=evento_id,
                    hogar_id=hid_val,
                    dias_post_evento=dias_val,
                    ingreso_t3_rsh2_q=inc_val,
                    estrato_t3_rsh2=est_val,
                    estado_rsh2=stat_val,
                    observaciones_rsh2=obs_val[:480],
                ),
                user,
            )
            procesados += 1
        except Exception as exc:
            cuarentena += 1
            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO public.cuarentena_importacion (lote_id, entidad, fila_origen, x_recibido, y_recibido, motivo, payload_json)
                        VALUES (%s, 'RSH2', %s, %s, %s, %s, %s::jsonb);
                        """,
                        (
                            lote_id,
                            int(idx) + 1,
                            str(raw_hid),
                            str(raw_inc),
                            str(exc)[:220],
                            json.dumps({"filename": filename, "evento_id": evento_id}),
                        ),
                    )

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        "INGESTA_LOTE_RSH2",
        f"Lote {lote_id} ({filename}): {procesados} versiones RSH2 registradas, {cuarentena} cuarentena. rsh_hogares/rsh_personas intactos.",
        user.get("ip_origen", "127.0.0.1"),
    )
    return {
        "lote_id": lote_id,
        "archivo": filename,
        "evento_id": evento_id,
        "validos": procesados,
        "cuarentena": cuarentena,
        "estado": "VERSIONADO_RSH2_OK",
    }


def save_drawn_delta_footprint(req: BrujulaFootprintRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    return save_drawn_brujula_footprint(req, user)
