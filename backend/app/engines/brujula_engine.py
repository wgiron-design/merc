import json
from typing import Any, Dict, List, Optional
from shapely.geometry import LineString, Point, Polygon
from app.db import get_conn
from app.engines.aggregator import run_rsh_dynamic_aggregator
from app.engines.cross_engine import _compute_multimodal_routing, fetch_poblados_ine_map_layers
from app.engines.formula_engine import compute_lfhe_and_delta, compute_lpav_score
from app.models import (
    BrujulaAnalyzeRequest,
    BrujulaFootprintRequest,
    RadarAnalyzeRequest,
    hazard_buffer_case_params,
    hazard_buffer_case_sql,
    resolve_hazard_buffers,
)
from app.security import append_audit_event, format_household_identity, is_minor_protected


def _rows_to_fc(rows: List[Dict[str, Any]], geom_key: str = "geojson") -> Dict[str, Any]:
    features = []
    for r in rows:
        g_raw = r.pop(geom_key, None)
        if not g_raw:
            continue
        geom_obj = json.loads(g_raw) if isinstance(g_raw, str) else g_raw
        features.append({"type": "Feature", "geometry": geom_obj, "properties": r})
    return {"type": "FeatureCollection", "features": features}


def analyze_brujula(req: BrujulaAnalyzeRequest, user: Dict[str, Any]) -> Dict[str, Any]:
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
                    "estado": "IMPACTO_BRUJULA",
                    "corte_radar_id": "CORTE-RADAR-2026-11A",
                    "padron_version_id": "RSH-MIDES-2026-Q4",
                    "activacion_escudo_id": "ESC-2026-09",
                    "tiene_edan": True,
                }

            corte_id = req.corte_id or evt.get("corte_radar_id") or "CORTE-RADAR-2026-11A"
            is_cancelled = evt["estado"] == "CANCELADO_SIN_IMPACTO"
            has_edan = bool(evt["tiene_edan"]) and not is_cancelled

            hz_clause = ""
            hz_params: List[Any] = []
            if req.hazard_filter != "ALL":
                hz_clause = " AND tipo_amenaza = %s"
                hz_params = [req.hazard_filter]

            # 1. Hogares del corte RADAR congelado + conteo exacto en rsh_personas + pertenencia a huella_real
            cur.execute(
                f"""
                WITH huella_sub AS MATERIALIZED (
                    SELECT ST_Subdivide(geom_analisis, 128) AS geom
                    FROM public.huellas_evento_real
                    WHERE evento_id = %s {hz_clause}
                ),
                in_huella AS MATERIALIZED (
                    SELECT DISTINCT rh.hogar_id
                    FROM public.rsh_hogares rh
                    JOIN huella_sub hs ON rh.geom && hs.geom AND ST_Intersects(rh.geom, hs.geom)
                    WHERE rh.cod_mun = ANY(%s)
                ),
                rp_cnt AS (
                    SELECT hogar_id, COUNT(*)::int AS personas_reales
                    FROM public.rsh_personas
                    WHERE cod_mun = ANY(%s)
                    GROUP BY hogar_id
                )
                SELECT
                    rh.hogar_id,
                    rh.cod_mun,
                    rh.municipio,
                    rh.ig6_cod_poblado,
                    rh.ig6_lugar_poblado,
                    rh.pmt_clas,
                    rh.nbi_clas,
                    rh.ipm_clas,
                    rh.inseguridad_alim,
                    rh.tiene_bono_social,
                    rh.personas_con_bono,
                    rh.menores_hogar,
                    rh.hogar_sin_adulto_registrado,
                    rh.titular_rsh_id,
                    rh.titular_personas_id,
                    rh.titular_nombre,
                    rh.titular_cui_anon,
                    rh.rai_vivienda_demo,
                    rh.jefatura_femenina_demo,
                    rh.mujeres_hogar_demo,
                    rh.mayores_65_demo,
                    rh.personas_discapacidad_demo,
                    rh.ingreso_mensual_q_demo,
                    rh.es_agricola_demo,
                    rh.ha_cultivo_demo,
                    ST_X(rh.geom) AS utm16n_x,
                    ST_Y(rh.geom) AS utm16n_y,
                    COALESCE(rp.personas_reales, rh.total_personas) AS personas_reales,
                    crh.zona_exposicion AS zona_radar,
                    crh.severidad_dominante AS severidad_radar,
                    crh.amenazas AS amenazas_radar,
                    crh.estrato_t0,
                    crh.lpav_score AS lpav_congelado,
                    (ih.hogar_id IS NOT NULL) AS en_huella_real
                FROM public.cortes_radar_hogares crh
                JOIN public.rsh_hogares rh ON rh.hogar_id = crh.hogar_id
                LEFT JOIN in_huella ih ON ih.hogar_id = rh.hogar_id
                LEFT JOIN rp_cnt rp ON rp.hogar_id = rh.hogar_id
                WHERE crh.corte_id = %s
                  AND rh.cod_mun = ANY(%s);
                """,
                [req.evento_id, *hz_params, req.cod_muns, req.cod_muns, corte_id, req.cod_muns],
            )
            radar_rows = cur.fetchall()

            # Completar municipios activos faltantes en el corte si el corte no los incluia
            covered_muns = {r["cod_mun"] for r in radar_rows}
            missing_muns = [m for m in req.cod_muns if m not in covered_muns]
            if missing_muns:
                buf_map = resolve_hazard_buffers(req.buffer_m, getattr(req, "buffers_by_hazard", None))
                buf_params = hazard_buffer_case_params(buf_map, req.buffer_m)
                buf_case_e = hazard_buffer_case_sql("tipo_amenaza")
                cur.execute(
                    f"""
                    WITH huella_sub AS MATERIALIZED (
                        SELECT ST_Subdivide(geom_analisis, 128) AS geom
                        FROM public.huellas_evento_real
                        WHERE evento_id = %s {hz_clause}
                    ),
                    in_huella AS MATERIALIZED (
                        SELECT DISTINCT rh.hogar_id
                        FROM public.rsh_hogares rh
                        JOIN huella_sub hs ON rh.geom && hs.geom AND ST_Intersects(rh.geom, hs.geom)
                        WHERE rh.cod_mun = ANY(%s)
                    ),
                    am_sub AS MATERIALIZED (
                        SELECT tipo_amenaza,
                               CASE nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank,
                               {buf_case_e} AS buf_m,
                               ST_Subdivide(geom_analisis, 128) AS geom
                        FROM public.amenazas_escenarios
                        WHERE 1=1 {hz_clause}
                    ),
                    imp AS (
                        SELECT rh.hogar_id,
                               ARRAY_AGG(DISTINCT a.tipo_amenaza ORDER BY a.tipo_amenaza) AS amenazas,
                               CASE MAX(a.sev_rank) WHEN 3 THEN 'ALTA' WHEN 2 THEN 'MEDIA' ELSE 'BAJA' END AS sev
                        FROM public.rsh_hogares rh
                        JOIN am_sub a
                          ON rh.geom && ST_Expand(a.geom, a.buf_m)
                         AND ((a.buf_m = 0 AND ST_Intersects(rh.geom, a.geom)) OR (a.buf_m > 0 AND ST_DWithin(rh.geom, a.geom, a.buf_m)))
                        WHERE rh.cod_mun = ANY(%s)
                        GROUP BY rh.hogar_id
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
                        rh.titular_nombre, rh.titular_cui_anon, rh.rai_vivienda_demo,
                        rh.jefatura_femenina_demo, rh.mujeres_hogar_demo, rh.mayores_65_demo,
                        rh.personas_discapacidad_demo, rh.ingreso_mensual_q_demo,
                        rh.es_agricola_demo, rh.ha_cultivo_demo,
                        ST_X(rh.geom) AS utm16n_x, ST_Y(rh.geom) AS utm16n_y,
                        COALESCE(rp.personas_reales, rh.total_personas) AS personas_reales,
                        'NUCLEO'::varchar AS zona_radar,
                        imp.sev AS severidad_radar,
                        imp.amenazas AS amenazas_radar,
                        rh.pmt_clas AS estrato_t0,
                        0.0::numeric AS lpav_congelado,
                        (ih.hogar_id IS NOT NULL) AS en_huella_real
                    FROM imp
                    JOIN public.rsh_hogares rh ON rh.hogar_id = imp.hogar_id
                    LEFT JOIN in_huella ih ON ih.hogar_id = rh.hogar_id
                    LEFT JOIN rp_cnt rp ON rp.hogar_id = rh.hogar_id;
                    """,
                    [req.evento_id, *hz_params, missing_muns, *buf_params, *hz_params, missing_muns, missing_muns],
                )
                for mr in cur.fetchall():
                    mr["severidad_dominante"] = mr["severidad_radar"]
                    mr["amenazas"] = mr["amenazas_radar"]
                    mr["lpav_congelado"] = compute_lpav_score(mr, req.weights, req.stratum_basis)["lpav"]
                    radar_rows.append(mr)

            # 2. Registros consolidados EDAN/FIDA del evento
            edan_rows: List[Dict[str, Any]] = []
            if has_edan:
                cur.execute(
                    """
                    WITH rp_cnt AS (
                        SELECT hogar_id, COUNT(*)::int AS personas_reales
                        FROM public.rsh_personas
                        WHERE cod_mun = ANY(%s)
                        GROUP BY hogar_id
                    )
                    SELECT
                        e.edan_id, e.evento_id, e.hogar_id_rsh, e.sin_linea_base_rsh,
                        e.metodo_correlacion, e.llave_o1_usada, e.filas_intrahogar_consolidadas,
                        e.candidatos_lt25m_json, e.cod_mun, e.municipio,
                        e.ig6_cod_poblado, e.ig6_lugar_poblado,
                        e.titular_edan_nombre, e.titular_edan_cui_anon,
                        e.personas_edan, e.menores_edan, e.hogar_sin_adulto_edan, e.es_agricola_edan,
                        e.viv_cod, e.viv_pct, e.ing_cod, e.ing_pct,
                        e.prod_cod, e.prod_pct, e.alim_cod, e.alim_pct,
                        e.observaciones_campo,
                        ST_X(e.geom) AS edan_x, ST_Y(e.geom) AS edan_y,
                        rh.pmt_clas, rh.nbi_clas, rh.ipm_clas, rh.inseguridad_alim,
                        rh.tiene_bono_social, rh.personas_con_bono, rh.menores_hogar,
                        rh.hogar_sin_adulto_registrado, rh.titular_rsh_id, rh.titular_personas_id,
                        rh.titular_nombre, rh.titular_cui_anon,
                        rh.rai_vivienda_demo, rh.jefatura_femenina_demo, rh.mujeres_hogar_demo,
                        rh.mayores_65_demo, rh.personas_discapacidad_demo, rh.ingreso_mensual_q_demo,
                        rh.es_agricola_demo, rh.ha_cultivo_demo,
                        COALESCE(rp.personas_reales, e.personas_edan) AS personas_reales
                    FROM public.edan_hogares_consolidados e
                    LEFT JOIN public.rsh_hogares rh ON rh.hogar_id = e.hogar_id_rsh
                    LEFT JOIN rp_cnt rp ON rp.hogar_id = e.hogar_id_rsh
                    WHERE e.evento_id = %s
                      AND e.cod_mun = ANY(%s);
                    """,
                    (req.cod_muns, req.evento_id, req.cod_muns),
                )
                edan_rows = cur.fetchall()

            # 3. Trazabilidad cobertura_escudo
            cur.execute(
                """
                SELECT hogar_id, activacion_escudo_id, programas_asignados, estado_lote,
                       monto_total_q, monto_desembolsado_q, monto_mides_desembolsado_q
                FROM public.cobertura_escudo_hogares
                WHERE evento_id = %s;
                """,
                (req.evento_id,),
            )
            escudo_map = {int(r["hogar_id"]): r for r in cur.fetchall()}

            # 4. Lotes recientes e insumos de rutas/albergues/red medica para Tarjeta COE Municipal
            cur.execute(
                """
                SELECT lote_edan_id, archivo_origen, total_filas_leidas, empates_o1_exactos,
                       consolidados_intrahogar_max, empates_cascada_1a1, ambiguos_lt25m,
                       sin_linea_base_rsh, cuarentena_filas, creado_por, creado_en
                FROM public.edan_lotes_ingesta
                WHERE evento_id = %s
                ORDER BY creado_en DESC
                LIMIT 5;
                """,
                (req.evento_id,),
            )
            recent_lotes = cur.fetchall()

            cur.execute(
                """
                SELECT a.albergue_id, a.cod_mun, a.municipio, a.nombre_plantel, a.capacidad_esfera,
                       a.registros_mineduc_fusionados,
                       EXISTS (
                           SELECT 1 FROM public.huellas_evento_real h
                           WHERE h.evento_id = %s AND ST_Intersects(a.geom, h.geom_analisis)
                       ) AS en_zona_riesgo
                FROM public.albergues_merc a
                WHERE a.cod_mun = ANY(%s)
                ORDER BY en_zona_riesgo ASC, a.capacidad_esfera DESC;
                """,
                (req.evento_id, req.cod_muns),
            )
            alb_rows = cur.fetchall()

            cur.execute(
                "SELECT salud_id, cod_mun, municipio, servicio, tipo_serv FROM public.red_medica_apoyo WHERE cod_mun = ANY(%s);",
                (req.cod_muns,),
            )
            med_rows = cur.fetchall()

            routing_req = RadarAnalyzeRequest(
                cod_muns=req.cod_muns,
                evento_id=req.evento_id,
                buffer_m=req.buffer_m,
                buffers_by_hazard=req.buffers_by_hazard,
                hazard_filter=req.hazard_filter,
            )
            routing_rows = _compute_multimodal_routing(
                cur, routing_req, user.get("institucion", "MIDES"), user.get("sesion_id", "default-session"), hz_clause, hz_params
            )

    # 5. Construir universo unificado de los 4 Cuadrantes Reales
    radar_by_hogar = {int(r["hogar_id"]): r for r in radar_rows}
    edan_by_hogar: Dict[int, Dict[str, Any]] = {}
    edan_unlinked: List[Dict[str, Any]] = []
    for er in edan_rows:
        if er["hogar_id_rsh"] is not None:
            edan_by_hogar[int(er["hogar_id_rsh"])] = er
        else:
            edan_unlinked.append(er)

    def _build_escudo_trace(hid: Optional[int]) -> Dict[str, Any]:
        if not evt.get("activacion_escudo_id"):
            return {
                "programas": [],
                "estado": "SIN_ESCUDO",
                "monto_total_q": 0.0,
                "monto_desembolsado_q": 0.0,
                "descuento_mides_q": 0.0,
            }
        if is_cancelled:
            return {
                "programas": ["MIDES_BONO", "CONRED_KIT"],
                "estado": "CANCELADO_SIN_IMPACTO",
                "monto_total_q": 0.0,
                "monto_desembolsado_q": 0.0,
                "descuento_mides_q": 0.0,
            }
        esc = escudo_map.get(hid) if hid is not None else None
        if not esc:
            return {
                "programas": [],
                "estado": "SIN_COBERTURA",
                "monto_total_q": 0.0,
                "monto_desembolsado_q": 0.0,
                "descuento_mides_q": 0.0,
            }
        est = esc["estado_lote"]
        return {
            "programas": list(esc["programas_asignados"] or []),
            "estado": est,
            "monto_total_q": float(esc["monto_total_q"] or 0.0),
            "monto_desembolsado_q": float(esc["monto_desembolsado_q"] or 0.0) if est == "DESEMBOLSADO" else 0.0,
            "descuento_mides_q": float(esc["monto_mides_desembolsado_q"] or 0.0) if est == "DESEMBOLSADO" else 0.0,
        }

    def _bono_monto_bruto(prioridad: str) -> float:
        if prioridad == "Crítica":
            return float(req.bono_critico_q)
        if prioridad == "Alta":
            return float(req.bono_alto_q)
        return float(req.bono_medio_q)

    universe: List[Dict[str, Any]] = []

    # Q1 (CONFIRMADO), Q3 (SUBREGISTRO_CRITICO), Q4 (PREVISTO_NO_ALCANZADO)
    for hid, rr in radar_by_hogar.items():
        if req.hazard_filter != "ALL":
            am_list = list(rr.get("amenazas_radar") or [])
            if req.hazard_filter not in am_list and evt["evento_id"] != "EVT-2026-SIS-02":
                continue
        er = edan_by_hogar.get(hid)
        lpav_val = float(rr["lpav_congelado"] or 0.0)
        esc = _build_escudo_trace(hid)

        if er and not is_cancelled:
            cuadrante = "CONFIRMADO"
            viv = {"cod": int(er["viv_cod"]), "pct": float(er["viv_pct"])}
            ing = {"cod": int(er["ing_cod"]), "pct": float(er["ing_pct"])}
            prod = {"cod": int(er["prod_cod"]), "pct": float(er["prod_pct"])}
            alim = {"cod": int(er["alim_cod"]), "pct": float(er["alim_pct"])}
            max_cod = max(viv["cod"], ing["cod"], prod["cod"], alim["cod"])
            ld = compute_lfhe_and_delta(
                lpav_val, viv["pct"], ing["pct"], prod["pct"], alim["pct"],
                bool(rr["es_agricola_demo"]), len(rr.get("amenazas_radar") or []), False, max_cod, rr["severidad_radar"]
            )
            metodo = er["metodo_correlacion"]
            filas_max = int(er["filas_intrahogar_consolidadas"] or 1)
            edan_id = int(er["edan_id"])
            bruto_q = _bono_monto_bruto(ld["prioridad_lfhe"])
            neto_q = max(0.0, bruto_q - esc["descuento_mides_q"])
            estado_ne = "CUBIERTO_POR_ESCUDO" if (neto_q == 0 and esc["descuento_mides_q"] > 0) else "APTO_NOMINA_EMERGENCIA"
        else:
            if is_cancelled:
                cuadrante = "PREVISTO_NO_ALCANZADO"
                metodo = "ALERTA_DISIPADA_SIN_EDAN"
                prioridad = "Descartado (Salvado)"
            elif not has_edan:
                if rr["en_huella_real"] or rr["zona_radar"] == "NUCLEO":
                    cuadrante = "SUBREGISTRO_CRITICO"
                    metodo = "SIN_BOLETA_VIA_AUTONOMA"
                    prioridad = "Verificación Urgente"
                else:
                    cuadrante = "PREVISTO_NO_ALCANZADO"
                    metodo = "FUERA_HUELLA_SIN_EDAN"
                    prioridad = "Descartado (Salvado)"
            elif rr["en_huella_real"]:
                cuadrante = "SUBREGISTRO_CRITICO"
                metodo = "SIN_BOLETA_EN_AREA_REAL"
                prioridad = "Verificación Urgente"
            else:
                cuadrante = "PREVISTO_NO_ALCANZADO"
                metodo = "FUERA_AREA_REAL_SALVADO"
                prioridad = "Descartado (Salvado)"

            viv = {"cod": 0, "pct": 0.0}
            ing = {"cod": 0, "pct": 0.0}
            prod = {"cod": 0, "pct": 0.0}
            alim = {"cod": 0, "pct": 0.0}
            max_cod = 0
            ld = {"delta_pct": 0.0, "delta_cod": 0, "lfhe_score": round(lpav_val * 0.45, 1), "prioridad_lfhe": prioridad}
            filas_max = 0
            edan_id = None
            bruto_q = 0.0
            neto_q = 0.0
            estado_ne = "NO_APLICA"

        universe.append({
            "hogar_id": hid,
            "edan_id": edan_id,
            "cod_mun": rr["cod_mun"],
            "municipio": rr["municipio"],
            "ig6_cod_poblado": rr["ig6_cod_poblado"],
            "ig6_lugar_poblado": rr["ig6_lugar_poblado"],
            "titular_nombre": rr["titular_nombre"],
            "titular_cui_anon": rr["titular_cui_anon"],
            "hogar_sin_adulto_registrado": bool(rr["hogar_sin_adulto_registrado"]),
            "sin_linea_base_rsh": False,
            "es_ambiguo": False,
            "cuadrante": cuadrante,
            "metodo_correlacion": metodo,
            "filas_intrahogar_consolidadas": filas_max,
            "en_radar": True,
            "severidad_radar": rr["severidad_radar"],
            "amenazas_radar": list(rr.get("amenazas_radar") or []),
            "estrato_t0": rr["estrato_t0"],
            "lpav_congelado": round(lpav_val, 1),
            "personas_reales": int(rr["personas_reales"]),
            "menores_hogar": int(rr["menores_hogar"] or 0),
            "tiene_bono_social": int(rr["tiene_bono_social"] or 0),
            "personas_con_bono": int(rr["personas_con_bono"] or 0),
            "jefatura_femenina_demo": int(rr["jefatura_femenina_demo"] or 0),
            "mujeres_hogar_demo": int(rr["mujeres_hogar_demo"] or 0),
            "mayores_65_demo": int(rr["mayores_65_demo"] or 0),
            "personas_discapacidad_demo": int(rr["personas_discapacidad_demo"] or 0),
            "rai_vivienda_demo": float(rr["rai_vivienda_demo"] or 0.0),
            "ingreso_mensual_q_demo": float(rr["ingreso_mensual_q_demo"] or 0.0),
            "es_agricola_demo": bool(rr["es_agricola_demo"]),
            "ha_cultivo_demo": float(rr["ha_cultivo_demo"] or 0.0),
            "vec_viv": viv,
            "vec_ing": ing,
            "vec_prod": prod,
            "vec_alim": alim,
            "max_dano_cod": max_cod,
            "delta_pct": ld["delta_pct"],
            "delta_cod": ld["delta_cod"],
            "lfhe_score": ld["lfhe_score"],
            "prioridad_lfhe": ld["prioridad_lfhe"],
            "cobertura_escudo": esc,
            "bono_bruto_q": bruto_q,
            "bono_neto_q": neto_q,
            "estado_ne": estado_ne,
            "utm16n_x": round(float(rr["utm16n_x"]), 1),
            "utm16n_y": round(float(rr["utm16n_y"]), 1),
        })

    # Q2 (NUEVO_NO_PREVISTO): en EDAN fuera de corte RADAR + SIN_LINEA_BASE_RSH + AMBIGUO_REQUIERE_REVISION
    for er in edan_rows:
        hid = int(er["hogar_id_rsh"]) if er["hogar_id_rsh"] is not None else None
        if hid is not None and hid in radar_by_hogar:
            continue  # Ya procesado como Q1 CONFIRMADO
        is_sin_rsh = bool(er["sin_linea_base_rsh"])
        is_amb = er["metodo_correlacion"] == "AMBIGUO_REQUIERE_REVISION"
        display_hid = hid if hid is not None else (9900000 + int(er["edan_id"]))

        viv = {"cod": int(er["viv_cod"]), "pct": float(er["viv_pct"])}
        ing = {"cod": int(er["ing_cod"]), "pct": float(er["ing_pct"])}
        prod = {"cod": int(er["prod_cod"]), "pct": float(er["prod_pct"])}
        alim = {"cod": int(er["alim_cod"]), "pct": float(er["alim_pct"])}
        max_cod = max(viv["cod"], ing["cod"], prod["cod"], alim["cod"])
        is_agri = bool(er.get("es_agricola_demo")) if hid else bool(er.get("es_agricola_edan"))
        ld = compute_lfhe_and_delta(
            0.0 if is_sin_rsh else 62.0,
            viv["pct"], ing["pct"], prod["pct"], alim["pct"],
            is_agri, 1, is_sin_rsh or (hid is None), max_cod, "ALTA"
        )
        esc = _build_escudo_trace(hid)
        bruto_q = _bono_monto_bruto(ld["prioridad_lfhe"])
        neto_q = max(0.0, bruto_q - esc["descuento_mides_q"])
        if is_amb:
            estado_ne = "RETENIDO_AMBIGUO_LT25M"
        elif is_sin_rsh:
            estado_ne = "REQUIERE_ALTA_RSH_CAMPO"
        elif neto_q == 0 and esc["descuento_mides_q"] > 0:
            estado_ne = "CUBIERTO_POR_ESCUDO"
        else:
            estado_ne = "APTO_NOMINA_EMERGENCIA"

        universe.append({
            "hogar_id": display_hid,
            "edan_id": int(er["edan_id"]),
            "cod_mun": er["cod_mun"],
            "municipio": er["municipio"],
            "ig6_cod_poblado": er["ig6_cod_poblado"],
            "ig6_lugar_poblado": er["ig6_lugar_poblado"],
            "titular_nombre": er["titular_nombre"] if hid else (er["titular_edan_nombre"] or f"Damnificado #{display_hid}"),
            "titular_cui_anon": er["titular_cui_anon"] if hid else (er["titular_edan_cui_anon"] or "SIN_DATO"),
            "hogar_sin_adulto_registrado": bool(er.get("hogar_sin_adulto_registrado") if hid else er.get("hogar_sin_adulto_edan")),
            "sin_linea_base_rsh": is_sin_rsh,
            "es_ambiguo": is_amb,
            "cuadrante": "NUEVO_NO_PREVISTO",
            "metodo_correlacion": er["metodo_correlacion"],
            "filas_intrahogar_consolidadas": int(er["filas_intrahogar_consolidadas"] or 1),
            "en_radar": False,
            "severidad_radar": "FUERA_RADAR",
            "amenazas_radar": [],
            "estrato_t0": "SIN_LINEA_BASE_RSH" if is_sin_rsh else (er.get("pmt_clas") or "Por Validar"),
            "lpav_congelado": 0.0,
            "personas_reales": int(er["personas_reales"] or er["personas_edan"] or 1),
            "menores_hogar": int(er.get("menores_hogar") if hid else er.get("menores_edan") or 0),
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
            "vec_viv": viv,
            "vec_ing": ing,
            "vec_prod": prod,
            "vec_alim": alim,
            "max_dano_cod": max_cod,
            "delta_pct": ld["delta_pct"],
            "delta_cod": ld["delta_cod"],
            "lfhe_score": ld["lfhe_score"],
            "prioridad_lfhe": ld["prioridad_lfhe"],
            "cobertura_escudo": esc,
            "bono_bruto_q": bruto_q,
            "bono_neto_q": neto_q,
            "estado_ne": estado_ne,
            "utm16n_x": round(float(er["edan_x"]), 1),
            "utm16n_y": round(float(er["edan_y"]), 1),
        })

    # 6. Filtrar por poblado si aplica para KPIs / cuadrantes interactivos
    scoped_u = [
        r for r in universe
        if (not req.poblado_filter or req.poblado_filter in (f"{r['cod_mun']}|{r['ig6_cod_poblado']}", r["ig6_cod_poblado"]))
    ]

    q_conf = [r for r in scoped_u if r["cuadrante"] == "CONFIRMADO"]
    q_nuev = [r for r in scoped_u if r["cuadrante"] == "NUEVO_NO_PREVISTO"]
    q_subr = [r for r in scoped_u if r["cuadrante"] == "SUBREGISTRO_CRITICO"]
    q_salv = [r for r in scoped_u if r["cuadrante"] == "PREVISTO_NO_ALCANZADO"]

    radar_previos = q_conf + q_subr + q_salv
    edan_afectados = q_conf + q_nuev

    def _sum_p(arr: List[Dict[str, Any]]) -> int:
        return sum(int(x["personas_reales"]) for x in arr)

    sev_dano_count = sum(1 for r in edan_afectados if r["max_dano_cod"] >= 3)
    vuln_alta_count = sum(1 for r in radar_previos if r["severidad_radar"] == "ALTA")
    prio_crit_count = sum(1 for r in edan_afectados if r["prioridad_lfhe"] == "Crítica")
    sin_rsh_total = sum(1 for r in scoped_u if r["sin_linea_base_rsh"])
    ambiguos_total = sum(1 for r in universe if r["es_ambiguo"])
    consolidados_max_total = sum(1 for r in scoped_u if r["filas_intrahogar_consolidadas"] >= 2)

    kpis_8 = [
        {"num": 1, "key": "pers_previstas_radar", "label": "Pers. Previstas RADAR", "valor": _sum_p(radar_previos), "hogares": len(radar_previos), "sub": f"{len(radar_previos):,} hog. en snapshot"},
        {"num": 2, "key": "pers_afectadas_edan", "label": "Pers. Afectadas EDAN", "valor": _sum_p(edan_afectados), "hogares": len(edan_afectados), "sub": f"{len(edan_afectados):,} boletas ({sin_rsh_total} sin RSH)"},
        {"num": 3, "key": "pers_radar_confirmadas", "label": "Pers. RADAR Confirmadas", "valor": _sum_p(q_conf), "hogares": len(q_conf), "sub": f"{len(q_conf):,} hog. (RADAR ∩ EDAN)"},
        {"num": 4, "key": "pers_nuevas_no_previstas", "label": "Pers. Nuevas No Previstas", "valor": _sum_p(q_nuev), "hogares": len(q_nuev), "sub": f"{len(q_nuev):,} hog. (EDAN − RADAR)"},
        {"num": 5, "key": "hogares_confirmados_tot", "label": "Hogares Confirmados Tot.", "valor": len(edan_afectados), "hogares": len(edan_afectados), "sub": "Elegibles LFHE activos"},
        {"num": 6, "key": "dano_severo_hogares", "label": "Daño Reportado Severo", "valor": sev_dano_count, "hogares": len(edan_afectados), "sub": f"{sev_dano_count:,}/{len(edan_afectados):,} Escala 3 (≥70%)"},
        {"num": 7, "key": "vuln_previa_alta_hogares", "label": "Vuln. Previa Alta (RADAR)", "valor": vuln_alta_count, "hogares": vuln_alta_count, "sub": "LPA-V congelada pre-choque"},
        {"num": 8, "key": "prioridad_critica_lfhe", "label": "Prioridad Crítica LFHE", "valor": prio_crit_count, "hogares": prio_crit_count, "sub": f"+{len(q_subr):,} subregistro urgente"},
    ]

    quadrants_4 = [
        {
            "id": "CONFIRMADO",
            "num": 1,
            "title": "1. Confirmados (RADAR ∩ EDAN)",
            "desc": "Previstos en corte RADAR y verificados con daño en boleta EDAN/FIDA.",
            "hogares": len(q_conf),
            "personas": _sum_p(q_conf),
            "color": "#10b981",
        },
        {
            "id": "NUEVO_NO_PREVISTO",
            "num": 2,
            "title": "2. Nuevos No Previstos (EDAN − RADAR)",
            "desc": "Afectados reales fuera del pronóstico inicial (incluye SIN_LINEA_BASE_RSH).",
            "hogares": len(q_nuev),
            "personas": _sum_p(q_nuev),
            "sin_rsh": sin_rsh_total,
            "color": "#f59e0b",
        },
        {
            "id": "SUBREGISTRO_CRITICO",
            "num": 3,
            "title": "3. 🚨 Alerta Crítica de Subregistro",
            "desc": "En RADAR + DENTRO de huella real + SIN boleta EDAN (posible incomunicación).",
            "hogares": len(q_subr),
            "personas": _sum_p(q_subr),
            "color": "#e11d48",
        },
        {
            "id": "PREVISTO_NO_ALCANZADO",
            "num": 4,
            "title": "4. 🛡️ Previstos No Alcanzados (Zona Salvada)",
            "desc": "En corte RADAR pero FUERA de la huella real del evento.",
            "hogares": len(q_salv),
            "personas": _sum_p(q_salv),
            "color": "#64748b",
        },
    ]

    # 7. Filas activas segun filtros de cuadrante / sin_rsh / ambiguos
    active_rows = []
    for r in scoped_u:
        if req.only_sin_rsh and not r["sin_linea_base_rsh"]:
            continue
        if req.only_ambiguous and not r["es_ambiguo"]:
            continue
        if req.quadrant_filter:
            if r["cuadrante"] != req.quadrant_filter:
                continue
        elif not is_cancelled and not (req.only_sin_rsh or req.only_ambiguous):
            if r["cuadrante"] == "PREVISTO_NO_ALCANZADO":
                continue
        active_rows.append(r)

    active_rows.sort(
        key=lambda x: (
            1 if x["cuadrante"] == "SUBREGISTRO_CRITICO" else 0,
            x["lfhe_score"],
            x["hogar_id"],
        ),
        reverse=True,
    )

    # Promedios de los 4 vectores duales (0..3 y %) sobre filas EDAN
    active_edan = [r for r in active_rows if r["cuadrante"] in ("CONFIRMADO", "NUEVO_NO_PREVISTO")]
    n_ed = len(active_edan) or 1
    vectors_avg = []
    for vk, vlabel, vcolor in (
        ("vec_viv", "1. Daño Vivienda", "#e11d48"),
        ("vec_ing", "2. Caída Ingresos", "#f59e0b"),
        ("vec_prod", "3. Cultivos / Activos", "#14b8a6"),
        ("vec_alim", "4. Deterioro Alimentario", "#6366f1"),
    ):
        avg_cod = round(sum(r[vk]["cod"] for r in active_edan) / n_ed, 1) if active_edan else 0.0
        avg_pct = round(sum(r[vk]["pct"] for r in active_edan) / n_ed, 1) if active_edan else 0.0
        vectors_avg.append({"key": vk, "label": vlabel, "color": vcolor, "cod": avg_cod, "pct": avg_pct})

    # 8. Drill-down por Lugar Poblado (llave compuesta cod_mun|ig6_cod_poblado) + Tarjeta COE Municipal
    routing_by_pob = {f"{rt['cod_mun']}|{rt['ig6_cod_poblado']}": rt for rt in routing_rows}
    pob_map: Dict[str, Dict[str, Any]] = {}
    for r in universe:
        q_ok = True
        if req.quadrant_filter:
            q_ok = r["cuadrante"] == req.quadrant_filter
        elif not is_cancelled and not (req.only_sin_rsh or req.only_ambiguous):
            q_ok = r["cuadrante"] != "PREVISTO_NO_ALCANZADO"
        if req.only_sin_rsh and not r["sin_linea_base_rsh"]:
            q_ok = False
        if req.only_ambiguous and not r["es_ambiguo"]:
            q_ok = False

        ck = f"{r['cod_mun']}|{r['ig6_cod_poblado']}"
        if ck not in pob_map:
            rt = routing_by_pob.get(ck)
            pob_map[ck] = {
                "composite_key": ck,
                "cod_mun": r["cod_mun"],
                "municipio": r["municipio"],
                "ig6_cod_poblado": r["ig6_cod_poblado"],
                "ig6_lugar_poblado": r["ig6_lugar_poblado"],
                "hogares_activos": 0,
                "personas_activas": 0,
                "q1_confirmados": 0,
                "q2_nuevos": 0,
                "q3_subregistro": 0,
                "q4_salvados": 0,
                "sin_rsh": 0,
                "dano_severo": 0,
                "prioridad_critica": 0,
                "ruta_estado": rt["estado_evacuacion"] if rt else "VERIFICAR_ACCESO",
                "tiempo_multimodal_min": rt["tiempo_multimodal_min"] if rt else None,
                "ref_albergue": rt["ref_albergue"] if rt else None,
            }
        entry = pob_map[ck]
        if r["cuadrante"] == "CONFIRMADO":
            entry["q1_confirmados"] += 1
        elif r["cuadrante"] == "NUEVO_NO_PREVISTO":
            entry["q2_nuevos"] += 1
        elif r["cuadrante"] == "SUBREGISTRO_CRITICO":
            entry["q3_subregistro"] += 1
        else:
            entry["q4_salvados"] += 1
        if r["sin_linea_base_rsh"]:
            entry["sin_rsh"] += 1
        if r["max_dano_cod"] >= 3:
            entry["dano_severo"] += 1
        if r["prioridad_lfhe"] == "Crítica":
            entry["prioridad_critica"] += 1
        if q_ok:
            entry["hogares_activos"] += 1
            entry["personas_activas"] += int(r["personas_reales"])

    coe_comunidades = []
    for p in pob_map.values():
        if p["q3_subregistro"] > 0 and p["ruta_estado"] == "COMUNIDAD_AISLADA_SIN_RUTA_TERRESTRE":
            accion = "EXTRACCION AEREA/ACUATICA + BRIGADA SIRED (AISLADA)"
        elif p["q3_subregistro"] > 0:
            accion = f"DESPLEGAR BRIGADA EDAN URGENTE ({p['q3_subregistro']} subregistro)"
        elif p["sin_rsh"] > 0 or p["q2_nuevos"] > 0:
            accion = f"ATENCION DESBORDE + BARRIDO RSH ({p['q2_nuevos']} nuevos)"
        elif p["dano_severo"] > 0:
            accion = "ENTREGA ASISTENCIA INMEDIATA + ALBERGUE"
        else:
            accion = "MONITOREO PREVENTIVO / ZONA SALVADA"
        p["accion_coe_recomendada"] = accion
        if p["hogares_activos"] > 0 or p["q3_subregistro"] > 0 or p["q2_nuevos"] > 0:
            coe_comunidades.append(p)

    coe_comunidades.sort(key=lambda x: (x["q3_subregistro"] * 3 + x["prioridad_critica"] * 2 + x["q2_nuevos"], x["hogares_activos"]), reverse=True)
    poblados_drilldown = sorted([p for p in pob_map.values() if p["hogares_activos"] > 0], key=lambda x: x["hogares_activos"], reverse=True)

    # 9. Sumarizador Dinamico RSH + EDAN
    dynamic_agg = run_rsh_dynamic_aggregator(active_rows, req.agg_op)

    # 10. Liquidacion Nomina de Emergencia (NE) sobre hogares EDAN elegibles (Q1 + Q2)
    ne_rows_all = [r for r in active_rows if r["cuadrante"] in ("CONFIRMADO", "NUEVO_NO_PREVISTO")]
    ne_bruto_total = round(sum(r["bono_bruto_q"] for r in ne_rows_all), 2)
    ne_desc_escudo_total = round(sum(r["cobertura_escudo"]["descuento_mides_q"] for r in ne_rows_all), 2)
    ne_neto_total = round(sum(r["bono_neto_q"] for r in ne_rows_all if r["estado_ne"] != "RETENIDO_AMBIGUO_LT25M"), 2)
    ne_aptos_count = sum(1 for r in ne_rows_all if r["estado_ne"] == "APTO_NOMINA_EMERGENCIA")
    ne_sin_rsh_count = sum(1 for r in ne_rows_all if r["estado_ne"] == "REQUIERE_ALTA_RSH_CAMPO")
    ne_retenidos_count = sum(1 for r in ne_rows_all if r["estado_ne"] == "RETENIDO_AMBIGUO_LT25M")
    ne_cubiertos_escudo_count = sum(1 for r in ne_rows_all if r["estado_ne"] == "CUBIERTO_POR_ESCUDO")

    # 11. Paginacion Server-Side + RBAC/PII en LFHE y NE
    is_vis = user["rol"] == "visualizador"
    pii_unlocked = bool(user.get("pii_unlocked"))
    total_lfhe = len(active_rows)
    total_pages = max(1, (total_lfhe + req.page_size - 1) // req.page_size)
    page_num = min(req.page, total_pages)
    start = (page_num - 1) * req.page_size
    page_slice = [] if is_vis else active_rows[start : start + req.page_size]

    def _format_row(r: Dict[str, Any]) -> Dict[str, Any]:
        ident = format_household_identity(r, pii_unlocked=pii_unlocked)
        cui_v = ident["cui_visible"]
        if r["sin_linea_base_rsh"]:
            tit_v = f"{r['titular_nombre']} (EDAN #{r['edan_id']})" if (pii_unlocked and not is_minor_protected(cui_v)) else f"Hogar EDAN #{r['edan_id']} [SIN_LINEA_BASE_RSH]"
            cui_v = "****MENOR**** [LEY PINA]" if is_minor_protected(r["titular_cui_anon"]) else (r["titular_cui_anon"] or "SIN_DATO")
        elif r["es_ambiguo"]:
            tit_v = f"Boleta Ambigua #{r['edan_id']} [<25m]"
            cui_v = "****MENOR**** [LEY PINA]" if is_minor_protected(r["titular_cui_anon"]) else (r["titular_cui_anon"] or "RESERVADO")
        else:
            tit_v = ident["titular_visible"]
        return {
            "hogar_id": r["hogar_id"],
            "edan_id": r["edan_id"],
            "cod_mun": r["cod_mun"],
            "municipio": r["municipio"],
            "ig6_cod_poblado": r["ig6_cod_poblado"],
            "ig6_lugar_poblado": r["ig6_lugar_poblado"],
            "titular_visible": tit_v,
            "cui_visible": cui_v,
            "hogar_sin_adulto_registrado": r["hogar_sin_adulto_registrado"],
            "sin_linea_base_rsh": r["sin_linea_base_rsh"],
            "es_ambiguo": r["es_ambiguo"],
            "cuadrante": r["cuadrante"],
            "metodo_correlacion": r["metodo_correlacion"],
            "filas_intrahogar_consolidadas": r["filas_intrahogar_consolidadas"],
            "estrato_t0": r["estrato_t0"],
            "lpav_congelado": r["lpav_congelado"],
            "personas_reales": r["personas_reales"],
            "menores_hogar": r["menores_hogar"],
            "vec_viv": r["vec_viv"],
            "vec_ing": r["vec_ing"],
            "vec_prod": r["vec_prod"],
            "vec_alim": r["vec_alim"],
            "delta_pct": r["delta_pct"],
            "delta_cod": r["delta_cod"],
            "lfhe_score": r["lfhe_score"],
            "prioridad_lfhe": r["prioridad_lfhe"],
            "cobertura_escudo": r["cobertura_escudo"],
            "bono_bruto_q": r["bono_bruto_q"],
            "bono_neto_q": r["bono_neto_q"],
            "estado_ne": r["estado_ne"],
            "utm16n_x": r["utm16n_x"],
            "utm16n_y": r["utm16n_y"],
        }

    ne_total_rows = len(ne_rows_all)
    ne_total_pages = max(1, (ne_total_rows + req.page_size - 1) // req.page_size)
    ne_page_num = min(req.page, ne_total_pages)
    ne_start = (ne_page_num - 1) * req.page_size
    ne_slice = [] if is_vis else ne_rows_all[ne_start : ne_start + req.page_size]

    albergues_aptos = [a for a in alb_rows if not a["en_zona_riesgo"]]
    albergues_riesgo = [a for a in alb_rows if a["en_zona_riesgo"]]
    cap_esfera = sum(int(a["capacidad_esfera"]) for a in albergues_aptos)

    return {
        "evento": {
            "evento_id": evt["evento_id"],
            "nombre": evt["nombre"],
            "flujo": evt["flujo"],
            "estado": evt["estado"],
            "corte_id": corte_id,
            "padron_version_id": evt["padron_version_id"],
            "activacion_escudo_id": evt.get("activacion_escudo_id"),
            "tiene_edan": bool(evt["tiene_edan"]),
            "es_cancelado_sin_impacto": is_cancelled,
        },
        "kpis_8": kpis_8,
        "quadrants_4": quadrants_4,
        "vectors_avg": vectors_avg,
        "resumen_correlacion": {
            "ambiguos_pendientes": ambiguos_total,
            "sin_linea_base_rsh": sin_rsh_total,
            "consolidados_intrahogar_max": consolidados_max_total,
            "lotes_recientes": recent_lotes,
        },
        "poblados_drilldown": poblados_drilldown,
        "dynamic_aggregator": dynamic_agg,
        "lfhe_page": {
            "rbac_masked_view": is_vis,
            "pii_unlocked": pii_unlocked,
            "page": page_num,
            "page_size": req.page_size,
            "total_rows": total_lfhe,
            "total_pages": total_pages,
            "rows": [_format_row(r) for r in page_slice],
        },
        "nomina_emergencia": {
            "resumen": {
                "hogares_elegibles_edan": ne_total_rows,
                "aptos_pago": ne_aptos_count,
                "requieren_alta_rsh": ne_sin_rsh_count,
                "retenidos_ambiguos_lt25m": ne_retenidos_count,
                "cubiertos_por_escudo": ne_cubiertos_escudo_count,
                "monto_bruto_q": ne_bruto_total,
                "descuento_escudo_desembolsado_q": ne_desc_escudo_total,
                "monto_neto_a_girar_q": ne_neto_total,
                "parametros_q": {"critica": req.bono_critico_q, "alta": req.bono_alto_q, "media": req.bono_medio_q},
            },
            "page": ne_page_num,
            "total_rows": ne_total_rows,
            "total_pages": ne_total_pages,
            "rows": [_format_row(r) for r in ne_slice],
        },
        "coe_municipal_card": {
            "comunidades_prioritarias": coe_comunidades[:30],
            "albergues_resumen": {
                "aptos": len(albergues_aptos),
                "en_riesgo": len(albergues_riesgo),
                "capacidad_esfera_apta": cap_esfera,
                "red_medica_sedes": len(med_rows),
                "comunidades_aisladas": sum(1 for c in coe_comunidades if c["ruta_estado"] == "COMUNIDAD_AISLADA_SIN_RUTA_TERRESTRE"),
            },
            "albergues_top": alb_rows[:12],
            "red_medica": med_rows[:12],
        },
        "active_rows_internal": active_rows if not is_vis else [],
        "ne_rows_internal": ne_rows_all if not is_vis else [],
        "universe_internal": universe if not is_vis else [],
    }


def get_brujula_map_layers(
    cod_muns: List[str],
    evento_id: str,
    corte_id: Optional[str],
    buffer_m: float,
    hazard_filter: str,
    user: Dict[str, Any],
    buffers_by_hazard: Optional[Any] = None,
) -> Dict[str, Any]:
    muns_list = cod_muns or ["1607", "1909"]
    hz_clause = "" if hazard_filter == "ALL" else " AND tipo_amenaza = %s"
    hz_params = [] if hazard_filter == "ALL" else [hazard_filter]
    buf_map = resolve_hazard_buffers(buffer_m, buffers_by_hazard)
    buf_params = hazard_buffer_case_params(buf_map, buffer_m)
    buf_case_a = hazard_buffer_case_sql("a.tipo_amenaza")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT estado, corte_radar_id, tiene_edan FROM public.eventos_emergencia WHERE evento_id = %s;", (evento_id,))
            evt = cur.fetchone() or {"estado": "IMPACTO_BRUJULA", "corte_radar_id": "CORTE-RADAR-2026-11A", "tiene_edan": True}
            eff_corte = corte_id or evt.get("corte_radar_id") or "CORTE-RADAR-2026-11A"
            is_cancelled = evt["estado"] == "CANCELADO_SIN_IMPACTO"
            has_edan = bool(evt["tiene_edan"]) and not is_cancelled

            # 1. Municipios, rios, cultivos, poblados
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

            # 2. Contorno Pronostico RADAR (T-1)
            cur.execute(
                f"""
                WITH m AS (SELECT ST_Buffer(ST_Union(geom), 3000.0) AS geom FROM public.territorio_municipios WHERE cod_mun = ANY(%s)),
                am AS (
                    SELECT a.amenaza_id, a.tipo_amenaza, a.nivel_severidad, a.descripcion,
                           {buf_case_a} AS buf_m,
                           a.geom_analisis
                    FROM public.amenazas_escenarios a CROSS JOIN m
                    WHERE 1=1 {hz_clause}
                      AND m.geom IS NOT NULL AND a.geom_analisis && m.geom AND ST_Intersects(a.geom_analisis, m.geom)
                )
                SELECT 'RADAR-' || amenaza_id::text AS id, tipo_amenaza, nivel_severidad, descripcion,
                       ST_AsGeoJSON(ST_Transform(CASE WHEN buf_m > 0 THEN ST_Buffer(geom_analisis, buf_m) ELSE geom_analisis END, 4326)) AS geojson
                FROM am;
                """,
                [muns_list, *buf_params, *hz_params],
            )
            fc_radar_outline = _rows_to_fc(cur.fetchall())

            # 3. Huella Real Post-Evento (T+1)
            cur.execute(
                f"""
                SELECT 'HUELLA-' || h.huella_id::text AS id, h.huella_id, h.cod_mun, h.tipo_amenaza,
                       h.nivel_severidad, h.origen, h.nombre,
                       ST_AsGeoJSON(ST_Transform(h.geom_analisis, 4326)) AS geojson
                FROM public.huellas_evento_real h
                WHERE h.evento_id = %s
                  AND h.cod_mun = ANY(%s)
                  {hz_clause};
                """,
                [evento_id, muns_list, *hz_params],
            )
            fc_huella_real = _rows_to_fc(cur.fetchall())

            # 4. Hotspots H3 sobre afectados + subregistro
            cur.execute(
                f"""
                WITH huella_sub AS (
                    SELECT ST_Subdivide(geom_analisis, 128) AS geom
                    FROM public.huellas_evento_real
                    WHERE evento_id = %s {hz_clause}
                ),
                pts AS (
                    SELECT rh.hogar_id, rh.total_personas, rh.geom
                    FROM public.cortes_radar_hogares crh
                    JOIN public.rsh_hogares rh ON rh.hogar_id = crh.hogar_id
                    JOIN huella_sub hs ON rh.geom && hs.geom AND ST_Intersects(rh.geom, hs.geom)
                    WHERE crh.corte_id = %s AND rh.cod_mun = ANY(%s)
                    UNION
                    SELECT COALESCE(e.hogar_id_rsh, 9900000 + e.edan_id::int) AS hogar_id, e.personas_edan AS total_personas, e.geom
                    FROM public.edan_hogares_consolidados e
                    WHERE e.evento_id = %s AND e.cod_mun = ANY(%s)
                ),
                cells AS (
                    SELECT h3_lat_lng_to_cell(ST_Transform(geom, 4326), 7) AS h3_idx,
                           COUNT(*)::int AS hogares,
                           SUM(total_personas)::int AS personas
                    FROM pts
                    GROUP BY 1
                )
                SELECT h3_idx::text AS h3_id, hogares, personas, LEAST(3500, hogares * 18) AS height_m,
                       ST_AsGeoJSON(ST_SetSRID(h3_cell_to_boundary_geometry(h3_idx), 4326)) AS geojson
                FROM cells;
                """,
                [evento_id, *hz_params, eff_corte, muns_list, evento_id, muns_list],
            )
            fc_h3 = _rows_to_fc(cur.fetchall())

            # 5. Albergues y Red Medica
            cur.execute(
                """
                SELECT a.albergue_id, a.cod_mun, a.nombre_plantel, a.capacidad_esfera,
                       a.registros_mineduc_fusionados,
                       EXISTS (SELECT 1 FROM public.huellas_evento_real h WHERE h.evento_id = %s AND ST_Intersects(a.geom, h.geom_analisis)) AS en_zona_riesgo,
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

            # 6. Puntos de hogares clasificados por los 4 Cuadrantes (OCULTO si rol == 'visualizador')
            fc_pts = {"type": "FeatureCollection", "features": []}
            if user["rol"] != "visualizador":
                cur.execute(
                    f"""
                    WITH huella_sub AS MATERIALIZED (
                        SELECT ST_Subdivide(geom_analisis, 128) AS geom
                        FROM public.huellas_evento_real
                        WHERE evento_id = %s {hz_clause}
                    ),
                    in_huella AS MATERIALIZED (
                        SELECT DISTINCT rh.hogar_id
                        FROM public.rsh_hogares rh
                        JOIN huella_sub hs ON rh.geom && hs.geom AND ST_Intersects(rh.geom, hs.geom)
                        WHERE rh.cod_mun = ANY(%s)
                    ),
                    radar_pts AS (
                        SELECT
                            rh.hogar_id,
                            rh.cod_mun,
                            rh.ig6_lugar_poblado,
                            rh.total_personas,
                            crh.lpav_score,
                            (ih.hogar_id IS NOT NULL) AS in_huella,
                            rh.geom
                        FROM public.cortes_radar_hogares crh
                        JOIN public.rsh_hogares rh ON rh.hogar_id = crh.hogar_id
                        LEFT JOIN in_huella ih ON ih.hogar_id = rh.hogar_id
                        WHERE crh.corte_id = %s AND rh.cod_mun = ANY(%s)
                    ),
                    edan_pts AS (
                        SELECT
                            COALESCE(e.hogar_id_rsh, 9900000 + e.edan_id::int) AS hogar_id,
                            e.hogar_id_rsh,
                            e.cod_mun,
                            e.ig6_lugar_poblado,
                            e.personas_edan,
                            e.sin_linea_base_rsh,
                            e.metodo_correlacion,
                            GREATEST(e.viv_cod, e.ing_cod, e.prod_cod, e.alim_cod) AS max_dano_cod,
                            e.geom
                        FROM public.edan_hogares_consolidados e
                        WHERE %s AND e.evento_id = %s AND e.cod_mun = ANY(%s)
                    ),
                    joined AS (
                        SELECT
                            COALESCE(e.hogar_id, r.hogar_id) AS hogar_id,
                            COALESCE(e.cod_mun, r.cod_mun) AS cod_mun,
                            COALESCE(e.ig6_lugar_poblado, r.ig6_lugar_poblado) AS ig6_lugar_poblado,
                            COALESCE(e.sin_linea_base_rsh, false) AS sin_linea_base_rsh,
                            COALESCE(e.metodo_correlacion, CASE WHEN %s THEN 'ALERTA_DISIPADA_SIN_EDAN' WHEN r.in_huella THEN 'SIN_BOLETA_EN_AREA_REAL' ELSE 'FUERA_AREA_REAL_SALVADO' END) AS metodo_correlacion,
                            COALESCE(e.max_dano_cod, 0) AS max_dano_cod,
                            ROUND(COALESCE(r.lpav_score, 0.0)::numeric, 1) AS lpav_congelado,
                            CASE
                                WHEN %s THEN 'PREVISTO_NO_ALCANZADO'
                                WHEN r.hogar_id IS NOT NULL AND e.hogar_id_rsh IS NOT NULL THEN 'CONFIRMADO'
                                WHEN e.hogar_id IS NOT NULL THEN 'NUEVO_NO_PREVISTO'
                                WHEN r.in_huella THEN 'SUBREGISTRO_CRITICO'
                                ELSE 'PREVISTO_NO_ALCANZADO'
                            END AS cuadrante,
                            COALESCE(e.geom, r.geom) AS geom
                        FROM radar_pts r
                        FULL OUTER JOIN edan_pts e ON e.hogar_id_rsh = r.hogar_id
                    )
                    SELECT
                        hogar_id, cod_mun, ig6_lugar_poblado, sin_linea_base_rsh,
                        metodo_correlacion, max_dano_cod, lpav_congelado, cuadrante,
                        (cuadrante IN ('SUBREGISTRO_CRITICO', 'NUEVO_NO_PREVISTO')) AS es_anomalia,
                        ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson
                    FROM joined
                    ORDER BY
                        CASE cuadrante
                            WHEN 'SUBREGISTRO_CRITICO' THEN 1
                            WHEN 'NUEVO_NO_PREVISTO' THEN 2
                            WHEN 'CONFIRMADO' THEN 3
                            ELSE 4
                        END,
                        hogar_id
                    LIMIT 3500;
                    """,
                    [evento_id, *hz_params, muns_list, eff_corte, muns_list, has_edan, evento_id, muns_list, is_cancelled, is_cancelled],
                )
                fc_pts = _rows_to_fc(cur.fetchall())

    return {
        "rbac_points_hidden": user["rol"] == "visualizador",
        "corte_id": eff_corte,
        "municipios": fc_muns,
        "rios": fc_rios,
        "cultivos": fc_cultivos,
        "lugares_poblados": fc_poblados,
        "lugares_poblados_labels": fc_poblados_labels,
        "radar_outline": fc_radar_outline,
        "huella_real": fc_huella_real,
        "h3_hotspots": fc_h3,
        "albergues": fc_albergues,
        "red_medica": fc_salud,
        "brujula_hogares_points": fc_pts,
    }


def get_brujula_household_members(hogar_id: int, evento_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
    if user["rol"] == "visualizador":
        raise PermissionError("RBAC: El rol 'visualizador' no tiene acceso al padrón nominal de integrantes.")

    pii_unlocked = bool(user.get("pii_unlocked"))
    with get_conn() as conn:
        with conn.cursor() as cur:
            # Si es hogar nuevo SIN_LINEA_BASE_RSH o boleta ambigua (display_id >= 9900000)
            if hogar_id >= 9900000:
                edan_id = hogar_id - 9900000
                cur.execute(
                    """
                    SELECT integrante_edan_id, rol_parentesco, edad, es_menor, nombre_edan, cui_edan_anon
                    FROM public.edan_integrantes_sin_rsh
                    WHERE edan_id = %s
                    ORDER BY integrante_edan_id;
                    """,
                    (edan_id,),
                )
                rows = cur.fetchall()
                members = []
                for r in rows:
                    minor = bool(r["es_menor"]) or is_minor_protected(r["cui_edan_anon"])
                    if minor:
                        members.append({
                            "id": r["integrante_edan_id"],
                            "personas_id": r["integrante_edan_id"],
                            "nombre_visible": "PROTEGIDO LEY PINA",
                            "cui_visible": "****MENOR****",
                            "bono_social": 0,
                            "ley_pina_protegido": True,
                            "origen": "EDAN_SIN_RSH",
                        })
                    else:
                        members.append({
                            "id": r["integrante_edan_id"],
                            "personas_id": r["integrante_edan_id"],
                            "nombre_visible": r["nombre_edan"] if pii_unlocked else f"Integrante EDAN #{r['integrante_edan_id']}",
                            "cui_visible": r["cui_edan_anon"],
                            "bono_social": 0,
                            "ley_pina_protegido": False,
                            "origen": "EDAN_SIN_RSH",
                        })
                return {"hogar_id": hogar_id, "sin_linea_base_rsh": True, "pii_unlocked": pii_unlocked, "members": members, "boletas_intrahogar": []}

            cur.execute(
                """
                SELECT id, personas_id, hogar_id, cui_anon, nombre_persona, bono_social
                FROM public.rsh_personas
                WHERE hogar_id = %s
                ORDER BY id ASC;
                """,
                (hogar_id,),
            )
            rsh_rows = cur.fetchall()
            from app.security import format_member_identity
            members = [format_member_identity(m, pii_unlocked=pii_unlocked) for m in rsh_rows]

            cur.execute(
                """
                SELECT boleta_cruda_id, lote_edan_id, fila_num, llave_recibida, tipo_llave_o1,
                       viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct
                FROM public.edan_boletas_crudas
                WHERE evento_id = %s AND hogar_id_resuelto = %s
                ORDER BY boleta_cruda_id DESC
                LIMIT 10;
                """,
                (evento_id, hogar_id),
            )
            boletas_raw = cur.fetchall()

    return {
        "hogar_id": hogar_id,
        "sin_linea_base_rsh": False,
        "pii_unlocked": pii_unlocked,
        "members": members,
        "boletas_intrahogar": boletas_raw,
    }


def save_drawn_brujula_footprint(req: BrujulaFootprintRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    if user["rol"] == "visualizador":
        raise PermissionError("RBAC: El rol 'visualizador' no puede trazar huellas post-evento.")

    coords = req.coordinates
    if req.modo_dibujo == "coord":
        geom_shp = Point(coords[0][0], coords[0][1])
    elif req.modo_dibujo == "line":
        geom_shp = LineString([(c[0], c[1]) for c in coords])
    else:
        ring = [(c[0], c[1]) for c in coords]
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        geom_shp = Polygon(ring)
        if not geom_shp.is_simple:
            raise ValueError("ST_IsSimple = FALSE: Polígono de huella real auto-intersectado rechazado.")

    geojson_str = json.dumps(geom_shp.__geo_interface__)
    buf_m = float(req.buffer_m)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                WITH src AS (
                    SELECT ST_MakeValid(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%s), %s), 32616)) AS g
                ),
                poly AS (
                    SELECT
                        CASE
                            WHEN GeometryType(g) IN ('POINT', 'MULTIPOINT', 'LINESTRING', 'MULTILINESTRING')
                                THEN ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Buffer(g, GREATEST(100.0, %s))), 3))::geometry(MultiPolygon, 32616)
                            WHEN %s > 0
                                THEN ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Buffer(g, %s)), 3))::geometry(MultiPolygon, 32616)
                            ELSE
                                ST_Multi(ST_CollectionExtract(ST_MakeValid(g), 3))::geometry(MultiPolygon, 32616)
                        END AS geom_final
                    FROM src
                ),
                mun_match AS (
                    SELECT tm.cod_mun
                    FROM public.territorio_municipios tm CROSS JOIN poly p
                    WHERE tm.geom && p.geom_final AND ST_Intersects(tm.geom, p.geom_final)
                    ORDER BY ST_Area(ST_Intersection(tm.geom, p.geom_final)) DESC
                    LIMIT 1
                )
                INSERT INTO public.huellas_evento_real (
                    evento_id, cod_mun, tipo_amenaza, nivel_severidad, origen,
                    nombre, institucion_autora, creado_por, geom_analisis
                )
                SELECT
                    %s,
                    COALESCE((SELECT cod_mun FROM mun_match), '1607'),
                    %s, %s, 'TRAZO_USUARIO_POST_EVENTO', %s, %s, %s, p.geom_final
                FROM poly p
                RETURNING huella_id, evento_id, cod_mun, tipo_amenaza, nivel_severidad, nombre;
                """,
                (
                    geojson_str, req.coord_srid, buf_m, buf_m, buf_m,
                    req.evento_id, req.tipo_amenaza, req.nivel_severidad, req.nombre[:120],
                    user["institucion"], user["username"],
                ),
            )
            saved = cur.fetchone()

    append_audit_event(
        user["username"], user["rol"], user["institucion"],
        "HUELLA_REAL_TRAZADA_BRUJULA",
        f"Huella #{saved['huella_id']} ({saved['nombre']}) agregada al evento {req.evento_id} en EPSG:32616.",
        user.get("ip_origen", "127.0.0.1"),
    )
    return saved
