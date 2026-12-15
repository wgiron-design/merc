import json
from typing import Any, Dict, List, Optional
from app.db import get_conn
from app.engines.aggregator import run_rsh_dynamic_aggregator
from app.engines.formula_engine import compute_lpav_score, normalize_weights
from app.models import (
    RadarAnalyzeRequest,
    hazard_buffer_case_params,
    hazard_buffer_case_sql,
    resolve_hazard_buffers,
)
from app.security import format_household_identity

PILOT_ROUTING_MUNS = {"1607", "1909", "2211"}

USER_TRACE_VISIBILITY_SQL = (
    "((t.persistencia = 'PERMANENTE' AND (t.estado_aprobacion = 'VIGENTE' OR t.institucion_autora = %s)) "
    "OR (t.persistencia = 'TEMPORAL' AND t.sesion_id = %s))"
)


def _rows_to_fc(rows: List[Dict[str, Any]], geom_key: str = "geojson") -> Dict[str, Any]:
    features = []
    for r in rows:
        g_raw = r.pop(geom_key, None)
        if not g_raw:
            continue
        geom_obj = json.loads(g_raw) if isinstance(g_raw, str) else g_raw
        features.append({"type": "Feature", "geometry": geom_obj, "properties": r})
    return {"type": "FeatureCollection", "features": features}


def fetch_poblados_ine_map_layers(cur, muns_list: List[str]) -> Dict[str, Dict[str, Any]]:
    """Carga polígonos oficiales de public.poblados_ine y sus anclas de etiqueta (sin 'SIN NOMBRE')."""
    cur.execute(
        """
        WITH base AS (
            SELECT
                pi.id,
                LPAD(COALESCE(pi.cod_mupio2::text, BTRIM(pi.cod_depto) || BTRIM(pi.cod_mupio)), 4, '0') AS cod_mun,
                pi.cod_lug_po,
                CASE
                    WHEN pi.cod_lug_po IN ('1607120', '1909040') AND pi.nombre LIKE 'PE%%A BLANCA' THEN 'PEÑA BLANCA'
                    WHEN pi.cod_lug_po = '1607073' AND pi.nombre LIKE 'IRU%%A' THEN 'IRUÑA'
                    WHEN pi.cod_lug_po = '1909006' AND pi.nombre LIKE 'CHAG%%ITILLO' THEN 'CHAGÜITILLO'
                    WHEN pi.cod_lug_po = '1909007' AND pi.nombre LIKE 'CAPUCAL CHAG%%ITON' THEN 'CAPUCAL CHAGÜITON'
                    WHEN pi.cod_lug_po = '1909070' AND pi.nombre LIKE 'LA UNI%%N%%' THEN 'LA UNIÓN, COLONIA VILLA HERMOSA TAIT'
                    ELSE NULLIF(BTRIM(pi.nombre), '')
                END AS nombre,
                pi.categoria,
                pi.viviendas,
                pi.hogares,
                COALESCE(pi.area, ST_Area(pi.geom)) AS area_m2,
                ST_MakeValid(pi.geom) AS geom_valid
            FROM public.poblados_ine pi
            WHERE LPAD(COALESCE(pi.cod_mupio2::text, BTRIM(pi.cod_depto) || BTRIM(pi.cod_mupio)), 4, '0') = ANY(%s)
              AND pi.geom IS NOT NULL
              AND NOT ST_IsEmpty(pi.geom)
        )
        SELECT
            id,
            cod_mun,
            cod_lug_po,
            nombre,
            categoria,
            viviendas,
            hogares,
            ROUND((area_m2 / 10000.0)::numeric, 2)::float AS area_ha,
            ROW_NUMBER() OVER (ORDER BY area_m2 DESC NULLS LAST, id ASC)::int AS label_rank,
            ST_AsGeoJSON(ST_Transform(geom_valid, 4326)) AS geojson,
            CASE
                WHEN nombre IS NOT NULL AND UPPER(BTRIM(nombre)) NOT IN ('NULL', 'SIN NOMBRE')
                THEN ST_AsGeoJSON(ST_Transform(ST_PointOnSurface(geom_valid), 4326))
                ELSE NULL
            END AS label_geojson
        FROM base;
        """,
        (muns_list,),
    )
    poly_features: List[Dict[str, Any]] = []
    label_features: List[Dict[str, Any]] = []
    for row in cur.fetchall():
        poly_raw = row.get("geojson")
        if not poly_raw:
            continue
        poly_geom = json.loads(poly_raw) if isinstance(poly_raw, str) else poly_raw
        nombre = row.get("nombre")
        cod_lug_po = row.get("cod_lug_po") or ""
        poly_features.append(
            {
                "type": "Feature",
                "geometry": poly_geom,
                "properties": {
                    "id": row["id"],
                    "cod_mun": row["cod_mun"],
                    "cod_lug_po": cod_lug_po,
                    "ig6_cod_poblado": cod_lug_po,
                    "ig6_lugar_poblado": nombre or "",
                    "nombre": nombre,
                    "categoria": row.get("categoria"),
                    "viviendas": row.get("viviendas"),
                    "hogares": row.get("hogares"),
                    "area_ha": row.get("area_ha"),
                    "origen_capa": "POBLADOS_INE",
                },
            }
        )
        label_raw = row.get("label_geojson")
        if label_raw and nombre and nombre.strip().upper() not in ("NULL", "SIN NOMBRE"):
            label_geom = json.loads(label_raw) if isinstance(label_raw, str) else label_raw
            label_features.append(
                {
                    "type": "Feature",
                    "geometry": label_geom,
                    "properties": {
                        "id": row["id"],
                        "cod_mun": row["cod_mun"],
                        "cod_lug_po": cod_lug_po,
                        "nombre": nombre.strip(),
                        "label_rank": row["label_rank"],
                    },
                }
            )
    return {
        "lugares_poblados": {"type": "FeatureCollection", "features": poly_features},
        "lugares_poblados_labels": {"type": "FeatureCollection", "features": label_features},
    }


def _fetch_exposed_rows(req: RadarAnalyzeRequest, user: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    hazard_clause = ""
    hazard_params: List[Any] = []
    if req.hazard_filter != "ALL":
        hazard_clause = " AND tipo_amenaza = %s"
        hazard_params = [req.hazard_filter]

    user_inst = (user or {}).get("institucion", "MIDES")
    session_id = (user or {}).get("sesion_id", "default-session")
    buf_map = resolve_hazard_buffers(req.buffer_m, getattr(req, "buffers_by_hazard", None))
    buf_params = hazard_buffer_case_params(buf_map, req.buffer_m)
    buf_case_a = hazard_buffer_case_sql("a.tipo_amenaza")
    buf_case_t = hazard_buffer_case_sql("t.tipo_amenaza")

    sql_threats_cte = f"""
        amenazas_activas AS (
            SELECT
                'ESC-' || a.amenaza_id::text AS src_id,
                a.tipo_amenaza,
                a.nivel_severidad,
                CASE a.nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank,
                {buf_case_a} AS buf_m,
                a.geom_analisis AS geom
            FROM public.amenazas_escenarios a
            WHERE 1=1 {hazard_clause}
            UNION ALL
            SELECT
                'USR-' || t.trazo_id::text AS src_id,
                t.tipo_amenaza,
                t.nivel_severidad,
                CASE t.nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank,
                {buf_case_t} AS buf_m,
                t.geom_analisis AS geom
            FROM public.trazos_amenaza_usuario t
            WHERE {USER_TRACE_VISIBILITY_SQL}
              {hazard_clause}
        )
    """
    cte_base_params: List[Any] = [*buf_params, *hazard_params, *buf_params, user_inst, session_id, *hazard_params]

    spatial_cond = (
        "rh.geom && ST_Expand(am.geom, am.buf_m) AND ("
        "(am.buf_m = 0 AND ST_Intersects(rh.geom, am.geom)) "
        "OR (am.buf_m > 0 AND ST_DWithin(rh.geom, am.geom, am.buf_m))"
        ")"
    )
    zone_expr = "CASE WHEN ST_Intersects(rh.geom, am.geom) THEN 'NUCLEO' ELSE 'BUFFER' END"
    dist_expr = "CASE WHEN ST_Intersects(rh.geom, am.geom) THEN 0.0 ELSE ROUND(ST_Distance(rh.geom, am.geom)::numeric, 1) END"

    query = f"""
        WITH {sql_threats_cte},
        amenazas_sub AS (
            SELECT src_id, tipo_amenaza, nivel_severidad, sev_rank, buf_m,
                   ST_Subdivide(geom, 128) AS geom
            FROM amenazas_activas
            WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
        ),
        impactos_sub AS (
            SELECT
                rh.hogar_id,
                am.tipo_amenaza,
                am.sev_rank,
                {zone_expr} AS zona_exposicion,
                {dist_expr} AS distancia_m
            FROM public.rsh_hogares rh
            JOIN amenazas_sub am ON {spatial_cond}
            WHERE rh.cod_mun = ANY(%s)
        ),
        dedup_ids AS (
            SELECT
                hogar_id,
                ARRAY_AGG(DISTINCT tipo_amenaza ORDER BY tipo_amenaza) AS amenazas,
                CASE MAX(sev_rank) WHEN 3 THEN 'ALTA' WHEN 2 THEN 'MEDIA' ELSE 'BAJA' END AS severidad_dominante,
                CASE WHEN BOOL_OR(zona_exposicion = 'NUCLEO') THEN 'NUCLEO' ELSE 'BUFFER' END AS zona_efectiva,
                MIN(distancia_m)::DOUBLE PRECISION AS distancia_efectiva_m
            FROM impactos_sub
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
            CASE WHEN tm.geom IS NULL OR ST_Intersects(rh.geom, tm.geom) THEN 0.0
                 ELSE ROUND(ST_Distance(rh.geom, tm.geom)::numeric, 1)
            END AS fuera_censo_m,
            d.amenazas,
            d.severidad_dominante,
            d.zona_efectiva,
            d.distancia_efectiva_m,
            COUNT(rp.id)::INTEGER AS personas_reales
        FROM dedup_ids d
        JOIN public.rsh_hogares rh ON rh.hogar_id = d.hogar_id
        LEFT JOIN public.territorio_municipios tm ON tm.cod_mun = rh.cod_mun
        JOIN public.rsh_personas rp ON rp.hogar_id = rh.hogar_id
        GROUP BY
            rh.hogar_id, rh.cod_mun, rh.municipio, rh.ig6_cod_poblado, rh.ig6_lugar_poblado,
            rh.pmt_clas, rh.nbi_clas, rh.ipm_clas, rh.inseguridad_alim, rh.tiene_bono_social,
            rh.personas_con_bono, rh.menores_hogar, rh.hogar_sin_adulto_registrado,
            rh.titular_rsh_id, rh.titular_personas_id, rh.titular_nombre, rh.titular_cui_anon,
            rh.rai_vivienda_demo, rh.jefatura_femenina_demo, rh.mujeres_hogar_demo,
            rh.mayores_65_demo, rh.personas_discapacidad_demo, rh.ingreso_mensual_q_demo,
            rh.es_agricola_demo, rh.ha_cultivo_demo, rh.geom, tm.geom,
            d.amenazas, d.severidad_dominante, d.zona_efectiva, d.distancia_efectiva_m;
    """

    params: List[Any] = [*cte_base_params, req.cod_muns]

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params)
            base_rows = cur.fetchall()

            # Compute LPA-V in Python using DynamicFormulaEngine (supports live custom weights)
            enriched = []
            for r in base_rows:
                scored = compute_lpav_score(r, req.weights, req.stratum_basis)
                r["lpav"] = scored["lpav"]
                r["estrato_base"] = scored["estrato_base"]
                r["pesos_aplicados_pct"] = scored["pesos_aplicados_pct"]
                r["fuera_censo_m"] = float(r["fuera_censo_m"] or 0.0)
                r["rai_vivienda_demo"] = float(r["rai_vivienda_demo"] or 0.0)
                r["ingreso_mensual_q_demo"] = float(r["ingreso_mensual_q_demo"] or 0.0)
                r["ha_cultivo_demo"] = float(r["ha_cultivo_demo"] or 0.0)
                enriched.append(r)

            # Crops ST_Intersection (ha & mz) over active municipalities and active threats
            cur.execute(
                f"""
                WITH {sql_threats_cte},
                amenaza_union AS (
                    SELECT ST_Union(CASE WHEN buf_m > 0 THEN ST_Buffer(geom, buf_m) ELSE geom END) AS geom
                    FROM amenazas_activas
                )
                SELECT
                    COALESCE(SUM(ST_Area(ST_Intersection(c.geom, au.geom))) / 10000.0, 0.0) AS crop_ha,
                    COALESCE((SELECT SUM(ST_Area(geom)) / 10000.0 FROM public.cultivos_demo WHERE cod_mun = ANY(%s)), 0.0) AS total_mun_ha
                FROM public.cultivos_demo c
                CROSS JOIN amenaza_union au
                WHERE c.cod_mun = ANY(%s)
                  AND au.geom IS NOT NULL
                  AND c.geom && au.geom
                  AND ST_Intersects(c.geom, au.geom);
                """,
                [*cte_base_params, req.cod_muns, req.cod_muns],
            )
            crop_row = cur.fetchone() or {"crop_ha": 0.0, "total_mun_ha": 0.0}

            # Shelters (public.albergues_merc) & Medical Network (public.red_medica_apoyo)
            cur.execute(
                f"""
                WITH {sql_threats_cte},
                amenaza_union AS (
                    SELECT ST_Union(geom) AS geom
                    FROM amenazas_activas
                    WHERE tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO')
                ),
                mun_geom AS (
                    SELECT ST_Union(geom) AS geom FROM public.territorio_municipios WHERE cod_mun = ANY(%s)
                )
                SELECT
                    a.albergue_id,
                    a.cod_mun,
                    a.municipio,
                    a.nombre_plantel,
                    a.direccion,
                    a.jornadas_consolidadas,
                    a.registros_mineduc_fusionados,
                    a.capacidad_esfera,
                    a.validado_conred,
                    (a.cod_mun <> ALL(%s)) AS es_apoyo_vecino_1500m,
                    CASE WHEN au.geom IS NOT NULL AND ST_Intersects(a.geom, au.geom) THEN true ELSE false END AS en_zona_riesgo
                FROM public.albergues_merc a
                LEFT JOIN amenaza_union au ON true
                CROSS JOIN mun_geom mg
                WHERE a.cod_mun = ANY(%s)
                   OR (mg.geom IS NOT NULL AND ST_DWithin(a.geom, mg.geom, 1500.0))
                ORDER BY es_apoyo_vecino_1500m ASC, en_zona_riesgo ASC, a.capacidad_esfera DESC;
                """,
                [*cte_base_params, req.cod_muns, req.cod_muns, req.cod_muns],
            )
            shelters_rows = cur.fetchall()

            cur.execute(
                """
                SELECT salud_id, cod_mun, municipio, servicio, tipo_serv
                FROM public.red_medica_apoyo
                WHERE cod_mun = ANY(%s)
                ORDER BY cod_mun, tipo_serv, servicio;
                """,
                (req.cod_muns,),
            )
            med_rows = cur.fetchall()

            # Multimodal pgRouting for top exposed communities in pilot municipalities
            routing_rows = _compute_multimodal_routing(cur, req, user_inst, session_id, hazard_clause, hazard_params)

    return {
        "all_rows": enriched,
        "crop_ha": round(float(crop_row["crop_ha"] or 0.0), 2),
        "crop_total_mun_ha": round(float(crop_row["total_mun_ha"] or 0.0), 2),
        "shelters": shelters_rows,
        "red_medica": med_rows,
        "routing": routing_rows,
    }


def _compute_multimodal_routing(
    cur,
    req: RadarAnalyzeRequest,
    user_inst: str,
    session_id: str,
    hazard_clause: str,
    hazard_params: List[Any],
) -> List[Dict[str, Any]]:
    active_pilots = [m for m in req.cod_muns if m in PILOT_ROUTING_MUNS]
    if not active_pilots:
        return []

    results: List[Dict[str, Any]] = []
    for cod in active_pilots:
        cur.execute(
            f"""
            WITH amenazas_activas AS (
                SELECT a.tipo_amenaza, a.nivel_severidad, a.geom_analisis AS geom
                FROM public.amenazas_escenarios a
                WHERE 1=1 {hazard_clause}
                UNION ALL
                SELECT t.tipo_amenaza, t.nivel_severidad, t.geom_analisis AS geom
                FROM public.trazos_amenaza_usuario t
                WHERE {USER_TRACE_VISIBILITY_SQL} {hazard_clause}
            ),
            au_todas AS (
                SELECT ST_Union(geom) AS geom FROM amenazas_activas WHERE tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO')
            ),
            top_comunidades AS (
                SELECT
                    rh.cod_mun,
                    rh.ig6_cod_poblado,
                    rh.ig6_lugar_poblado,
                    COUNT(DISTINCT rh.hogar_id)::INTEGER AS hogares,
                    ST_Centroid(ST_Collect(rh.geom)) AS geom
                FROM public.rsh_hogares rh
                JOIN amenazas_activas am ON rh.geom && am.geom AND ST_Intersects(rh.geom, am.geom)
                WHERE rh.cod_mun = %s
                GROUP BY rh.cod_mun, rh.ig6_cod_poblado, rh.ig6_lugar_poblado
                ORDER BY hogares DESC
                LIMIT 5
            ),
            orig_n AS (
                SELECT tc.*, n.node_id AS start_vid, ST_Distance(tc.geom, n.geom) AS off_orig_m
                FROM top_comunidades tc
                CROSS JOIN LATERAL (
                    SELECT node_id, geom
                    FROM public.v_caminos_ruteo_pilotos_nodos
                    WHERE cod_mun_ambito = %s
                    ORDER BY tc.geom <-> geom
                    LIMIT 1
                ) n
            ),
            dest_a AS (
                SELECT
                    a.albergue_id,
                    a.nombre_plantel,
                    COALESCE(a.direccion, a.nombre_plantel) AS ref_albergue,
                    a.capacidad_esfera,
                    n.node_id AS end_vid,
                    ST_Distance(a.geom, n.geom) AS off_dest_m
                FROM public.albergues_merc a
                LEFT JOIN au_todas au ON true
                CROSS JOIN LATERAL (
                    SELECT node_id, geom
                    FROM public.v_caminos_ruteo_pilotos_nodos
                    WHERE cod_mun_ambito = %s
                    ORDER BY a.geom <-> geom
                    LIMIT 1
                ) n
                WHERE a.cod_mun = %s
                  AND (au.geom IS NULL OR NOT ST_Intersects(a.geom, au.geom))
            ),
            rutas AS (
                SELECT d.start_vid, d.end_vid, d.agg_cost AS min_red
                FROM pgr_dijkstra(
                    format($$
                        SELECT e.id, e.source, e.target,
                               (e.longitud_m / 1000.0) / NULLIF(e.kmh_peatonal, 0) * 60.0 AS cost,
                               (e.longitud_m / 1000.0) / NULLIF(e.kmh_peatonal, 0) * 60.0 AS reverse_cost
                        FROM public.v_caminos_ruteo_pilotos e
                        WHERE e.cod_mun_ambito = %%L
                          AND NOT EXISTS (
                              SELECT 1 FROM public.amenazas_escenarios aa
                              WHERE aa.tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO')
                                AND aa.nivel_severidad = 'ALTA'
                                AND NOT e.es_puente
                                AND e.geom && aa.geom_analisis
                                AND ST_Intersects(e.geom, aa.geom_analisis)
                          )
                          AND NOT EXISTS (
                              SELECT 1 FROM public.trazos_amenaza_usuario t
                              WHERE t.tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO')
                                AND t.nivel_severidad = 'ALTA'
                                AND ((t.persistencia = 'PERMANENTE' AND (t.estado_aprobacion = 'VIGENTE' OR t.institucion_autora = %%L)) OR (t.persistencia = 'TEMPORAL' AND t.sesion_id = %%L))
                                AND NOT e.es_puente
                                AND e.geom && t.geom_analisis
                                AND ST_Intersects(e.geom, t.geom_analisis)
                          )
                    $$, %s::text, %s::text, %s::text),
                    ARRAY(SELECT DISTINCT start_vid FROM orig_n),
                    ARRAY(SELECT DISTINCT end_vid FROM dest_a),
                    false
                ) d
                WHERE d.node = d.end_vid
            )
            SELECT
                o.cod_mun,
                o.ig6_cod_poblado,
                o.ig6_lugar_poblado,
                o.hogares,
                ROUND(o.off_orig_m::numeric, 0) AS caminata_acceso_m,
                best.albergue_id,
                best.nombre_plantel,
                best.ref_albergue,
                best.capacidad_esfera,
                ROUND(best.t_min::numeric, 1) AS tiempo_multimodal_min,
                CASE
                    WHEN best.albergue_id IS NULL THEN 'COMUNIDAD_AISLADA_SIN_RUTA_TERRESTRE'
                    ELSE 'RUTA_TERRESTRE_HABILITADA'
                END AS estado_evacuacion
            FROM orig_n o
            LEFT JOIN LATERAL (
                SELECT da.albergue_id, da.nombre_plantel, da.ref_albergue, da.capacidad_esfera,
                       ((o.off_orig_m + da.off_dest_m) / 1000.0 / 3.5 * 60.0) + r.min_red AS t_min
                FROM rutas r
                JOIN dest_a da ON da.end_vid = r.end_vid
                WHERE r.start_vid = o.start_vid
                ORDER BY t_min ASC
                LIMIT 1
            ) best ON true
            ORDER BY o.hogares DESC;
            """,
            [*hazard_params, user_inst, session_id, *hazard_params, cod, cod, cod, cod, cod, user_inst, session_id],
        )
        for rr in cur.fetchall():
            rr["caminata_acceso_m"] = int(rr["caminata_acceso_m"] or 0)
            rr["tiempo_multimodal_min"] = float(rr["tiempo_multimodal_min"]) if rr["tiempo_multimodal_min"] is not None else None
            results.append(rr)
    return results


def analyze_radar(req: RadarAnalyzeRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    raw = _fetch_exposed_rows(req, user=user)
    all_rows = raw["all_rows"]

    # Apply interactive filters (poblado_filter uses composite key "cod_mun|ig6_cod_poblado" or ig6_cod_poblado)
    filtered: List[Dict[str, Any]] = []
    for r in all_rows:
        comp_key = f"{r['cod_mun']}|{r['ig6_cod_poblado']}"
        if req.poblado_filter and req.poblado_filter not in (comp_key, r["ig6_cod_poblado"]):
            continue
        if req.sev_filter and r["severidad_dominante"] != req.sev_filter:
            continue
        if req.zone_filter == "NUCLEO" and r["zona_efectiva"] != "NUCLEO":
            continue
        if req.zone_filter == "BUFFER" and r["zona_efectiva"] != "BUFFER":
            continue
        if req.zone_filter == "OVERLAP" and len(r["amenazas"]) < 2:
            continue
        filtered.append(r)

    filtered.sort(key=lambda x: x["lpav"], reverse=True)

    # KPIs deduplicated
    hog_unicos = len(filtered)
    pers_unicas = sum(int(r["personas_reales"]) for r in filtered)
    nucleo_hog = sum(1 for r in filtered if r["zona_efectiva"] == "NUCLEO")
    buffer_hog = sum(1 for r in filtered if r["zona_efectiva"] == "BUFFER")
    overlap_rows = [r for r in filtered if len(r["amenazas"]) >= 2]
    limitrofes_hog = sum(1 for r in filtered if r["fuera_censo_m"] > 0)

    # Mutually exclusive hazard partition (100% equals hog_unicos & pers_unicas)
    def _part_item(pid: str, lbl: str, color: str, subset: List[Dict[str, Any]], bruto_count: int):
        return {
            "id": pid,
            "label": lbl,
            "color": color,
            "hogares": len(subset),
            "personas": sum(int(x["personas_reales"]) for x in subset),
            "bruto_hogares": bruto_count,
        }

    solo_desliz = [r for r in filtered if r["amenazas"] == ["DESLIZAMIENTO"]]
    solo_inund = [r for r in filtered if r["amenazas"] == ["INUNDACION"]]
    solo_sequia = [r for r in filtered if r["amenazas"] == ["SEQUIA"]]
    solo_sismo = [r for r in filtered if r["amenazas"] == ["SISMO"]]
    traslape = [r for r in filtered if len(r["amenazas"]) >= 2]

    partition = [
        _part_item("SOLO_DESLIZ", "Solo Deslizamiento", "#ea580c", solo_desliz, sum(1 for r in filtered if "DESLIZAMIENTO" in r["amenazas"])),
        _part_item("SOLO_INUND", "Solo Inundación", "#0ea5e9", solo_inund, sum(1 for r in filtered if "INUNDACION" in r["amenazas"])),
        _part_item("SOLO_SEQUIA", "Solo Sequía", "#eab308", solo_sequia, sum(1 for r in filtered if "SEQUIA" in r["amenazas"])),
        _part_item("SOLO_SISMO", "Solo Sismo", "#8b5cf6", solo_sismo, sum(1 for r in filtered if "SISMO" in r["amenazas"])),
        _part_item("TRASLAPE_MULTI", "⚡ Traslape Multi-Amenaza (≥2)", "#e11d48", traslape, len(traslape)),
    ]
    partition = [p for p in partition if p["hogares"] > 0 or p["bruto_hogares"] > 0]

    # Severity breakdown over all_rows (before sevFilter so cards remain clickable)
    sev_breakdown = []
    tot_all = len(all_rows) or 1
    for sid, lbl in [("ALTA", "▲ Severidad Alta"), ("MEDIA", "◆ Severidad Media"), ("BAJA", "● Severidad Baja")]:
        sub = [r for r in all_rows if r["severidad_dominante"] == sid]
        sev_breakdown.append(
            {
                "id": sid,
                "label": lbl,
                "hogares": len(sub),
                "personas": sum(int(x["personas_reales"]) for x in sub),
                "pct": round(len(sub) / tot_all * 100.0, 1) if all_rows else 0.0,
            }
        )

    # Poblados drill-down keyed strictly by (cod_mun, ig6_cod_poblado, ig6_lugar_poblado)
    pob_map: Dict[str, Dict[str, Any]] = {}
    for r in all_rows:
        k = f"{r['cod_mun']}|{r['ig6_cod_poblado']}"
        if k not in pob_map:
            pob_map[k] = {
                "composite_key": k,
                "cod_mun": r["cod_mun"],
                "municipio": r["municipio"],
                "ig6_cod_poblado": r["ig6_cod_poblado"],
                "ig6_lugar_poblado": r["ig6_lugar_poblado"],
                "hogares": 0,
                "personas": 0,
                "traslape_hog": 0,
            }
        pob_map[k]["hogares"] += 1
        pob_map[k]["personas"] += int(r["personas_reales"])
        if len(r["amenazas"]) >= 2:
            pob_map[k]["traslape_hog"] += 1
    poblados_drilldown = sorted(pob_map.values(), key=lambda x: x["hogares"], reverse=True)

    # Shelter capacity vs exposed evacuation demand
    shelters_local = [s for s in raw["shelters"] if not s["es_apoyo_vecino_1500m"]]
    shelters_aptos = [s for s in shelters_local if not s["en_zona_riesgo"]]
    shelters_riesgo = [s for s in shelters_local if s["en_zona_riesgo"]]
    shelters_vecinos = [s for s in raw["shelters"] if s["es_apoyo_vecino_1500m"] and not s["en_zona_riesgo"]]
    capacidad_apta_total = sum(int(s["capacidad_esfera"]) for s in shelters_aptos)
    demanda_evacuacion = pers_unicas
    deficit_plazas = max(0, demanda_evacuacion - capacidad_apta_total)
    comunidades_aisladas = [rt for rt in raw["routing"] if rt["estado_evacuacion"] == "COMUNIDAD_AISLADA_SIN_RUTA_TERRESTRE"]

    # Crops conversion
    crop_ha = raw["crop_ha"]
    crop_mz = round(crop_ha * float(req.mz_factor), 2)
    crop_pct = round((crop_ha / raw["crop_total_mun_ha"]) * 100.0, 1) if raw["crop_total_mun_ha"] > 0 else 0.0

    # Dynamic RSH Aggregator (7 operations)
    dynamic_agg = run_rsh_dynamic_aggregator(filtered, req.agg_op)

    # Server-side pagination + RBAC/PII enforcement
    is_visualizador = user["rol"] == "visualizador"
    pii_unlocked = bool(user.get("pii_unlocked"))
    total_pages = max(1, (hog_unicos + req.page_size - 1) // req.page_size)
    page_num = min(req.page, total_pages)
    start_idx = (page_num - 1) * req.page_size
    page_slice = [] if is_visualizador else filtered[start_idx : start_idx + req.page_size]

    formatted_rows = []
    for r in page_slice:
        ident = format_household_identity(r, pii_unlocked=pii_unlocked)
        formatted_rows.append(
            {
                "hogar_id": r["hogar_id"],
                "cod_mun": r["cod_mun"],
                "municipio": r["municipio"],
                "ig6_cod_poblado": r["ig6_cod_poblado"],
                "ig6_lugar_poblado": r["ig6_lugar_poblado"],
                "titular_visible": ident["titular_visible"],
                "cui_visible": ident["cui_visible"],
                "hogar_sin_adulto_registrado": r["hogar_sin_adulto_registrado"],
                "zona_efectiva": r["zona_efectiva"],
                "distancia_efectiva_m": r["distancia_efectiva_m"],
                "fuera_censo_m": r["fuera_censo_m"],
                "severidad_dominante": r["severidad_dominante"],
                "amenazas": r["amenazas"],
                "estrato_base": r["estrato_base"],
                "inseguridad_alim": r["inseguridad_alim"],
                "personas_reales": r["personas_reales"],
                "menores_hogar": r["menores_hogar"],
                "tiene_bono_social": r["tiene_bono_social"],
                "personas_con_bono": r["personas_con_bono"],
                "rai_vivienda_demo": r["rai_vivienda_demo"],
                "jefatura_femenina_demo": r["jefatura_femenina_demo"],
                "personas_discapacidad_demo": r["personas_discapacidad_demo"],
                "es_agricola_demo": r["es_agricola_demo"],
                "ha_cultivo_demo": r["ha_cultivo_demo"],
                "lpav": r["lpav"],
                "utm16n_x": round(float(r["utm16n_x"]), 1),
                "utm16n_y": round(float(r["utm16n_y"]), 1),
            }
        )

    nw_example = normalize_weights(req.weights, is_agricultural=True)
    lpav_promedio = round(sum(float(r["lpav"]) for r in filtered) / hog_unicos, 1) if hog_unicos else 0.0

    rsh2_comparativa = None
    if req.compare_rsh2:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        COUNT(*)::int AS total_versionados,
                        COUNT(*) FILTER (WHERE estado_rsh2 IN ('RECUPERADO_LINEA_BASE', 'SUPERADO_MEJOR_T0'))::int AS recuperados,
                        COUNT(*) FILTER (WHERE estado_rsh2 = 'CRITICO_PERSISTENTE')::int AS criticos_persistentes,
                        ROUND(COALESCE(AVG(indice_recuperacion_pct), 0)::numeric, 1) AS indice_recuperacion_prom
                    FROM public.seguimiento_rsh2
                    WHERE evento_id = %s AND es_vigente = true AND cod_mun = ANY(%s);
                    """,
                    (req.evento_id, req.cod_muns),
                )
                r2 = cur.fetchone() or {}
                rsh2_comparativa = {
                    "evento_id": req.evento_id,
                    "tabla_versionada": "public.seguimiento_rsh2",
                    "rsh_base_intacto": True,
                    "total_versionados": int(r2.get("total_versionados") or 0),
                    "recuperados": int(r2.get("recuperados") or 0),
                    "criticos_persistentes": int(r2.get("criticos_persistentes") or 0),
                    "indice_recuperacion_prom": float(r2.get("indice_recuperacion_prom") or 0.0),
                }

    return {
        "kpis": {
            "hogares_unicos": hog_unicos,
            "personas_unicas": pers_unicas,
            "lpav_promedio": lpav_promedio,
            "nucleo_hogares": nucleo_hog,
            "buffer_hogares": buffer_hog,
            "traslape_hogares": len(overlap_rows),
            "traslape_personas": sum(int(x["personas_reales"]) for x in overlap_rows),
            "cultivos_ha": crop_ha,
            "cultivos_mz": crop_mz,
            "cultivos_pct_ambito": crop_pct,
            "capacidad_esfera_apta": capacidad_apta_total,
            "deficit_albergues": deficit_plazas,
            "alerta_deficit_albergues": deficit_plazas > 0,
            "comunidades_aisladas_count": len(comunidades_aisladas),
            "alerta_comunidad_aislada": len(comunidades_aisladas) > 0,
            "hogares_limitrofes_preservados": limitrofes_hog,
        },
        "weights_normalized_pct": {k: round(v * 100.0, 1) for k, v in nw_example.items()},
        "exclusive_hazard_partition": partition,
        "severity_breakdown": sev_breakdown,
        "poblados_drilldown": poblados_drilldown,
        "shelters_and_routing": {
            "resumen": {
                "planteles_locales_total": len(shelters_local),
                "planteles_aptos": len(shelters_aptos),
                "planteles_en_riesgo": len(shelters_riesgo),
                "albergues_vecinos_1500m": len(shelters_vecinos),
                "capacidad_esfera_apta": capacidad_apta_total,
                "demanda_evacuacion_personas": demanda_evacuacion,
                "deficit_plazas": deficit_plazas,
                "red_medica_count": len(raw["red_medica"]),
            },
            "albergues": shelters_local[:40] + shelters_vecinos[:10],
            "red_medica": raw["red_medica"],
            "rutas_multimodales": raw["routing"],
        },
        "dynamic_aggregator": dynamic_agg,
        "lpav_page": {
            "rbac_masked_view": is_visualizador,
            "pii_unlocked": pii_unlocked,
            "page": page_num,
            "page_size": req.page_size,
            "total_rows": hog_unicos,
            "total_pages": total_pages,
            "rows": formatted_rows,
        },
        "rsh2_comparativa": rsh2_comparativa,
        "filtered_rows_internal": filtered if not is_visualizador else [],
    }


def get_fichas_zona_y_traslape(cod_muns: List[str], user: Dict[str, Any]) -> Dict[str, Any]:
    user_inst = user.get("institucion", "MIDES")
    session_id = user.get("sesion_id", "default-session")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                WITH amenazas_activas AS (
                    SELECT tipo_amenaza, nivel_severidad, geom_analisis AS geom
                    FROM public.amenazas_escenarios
                    UNION ALL
                    SELECT t.tipo_amenaza, t.nivel_severidad, t.geom_analisis AS geom
                    FROM public.trazos_amenaza_usuario t
                    WHERE {USER_TRACE_VISIBILITY_SQL}
                ),
                zonas_union AS (
                    SELECT
                        tm.cod_mun,
                        tm.municipio,
                        am.tipo_amenaza,
                        am.nivel_severidad,
                        ST_Multi(ST_Union(ST_Intersection(am.geom, tm.geom))) AS geom_zona
                    FROM public.territorio_municipios tm
                    JOIN amenazas_activas am ON tm.geom && am.geom AND ST_Intersects(tm.geom, am.geom)
                    WHERE tm.cod_mun = ANY(%s)
                    GROUP BY tm.cod_mun, tm.municipio, am.tipo_amenaza, am.nivel_severidad
                )
                SELECT
                    zu.cod_mun,
                    zu.municipio,
                    zu.tipo_amenaza,
                    zu.nivel_severidad,
                    ROUND((ST_Area(zu.geom_zona) / 10000.0)::numeric, 1) AS area_ha,
                    COUNT(DISTINCT rh.hogar_id)::INTEGER AS hogares,
                    COUNT(rp.id)::INTEGER AS personas
                FROM zonas_union zu
                LEFT JOIN public.rsh_hogares rh
                  ON rh.cod_mun = zu.cod_mun
                 AND rh.geom && zu.geom_zona
                 AND ST_Intersects(rh.geom, zu.geom_zona)
                LEFT JOIN public.rsh_personas rp ON rp.hogar_id = rh.hogar_id
                GROUP BY zu.cod_mun, zu.municipio, zu.tipo_amenaza, zu.nivel_severidad, zu.geom_zona
                ORDER BY hogares DESC, zu.cod_mun;
                """,
                (user_inst, session_id, cod_muns),
            )
            fichas_zona = cur.fetchall()

            cur.execute(
                f"""
                WITH amenazas_activas AS (
                    SELECT tipo_amenaza, geom_analisis AS geom
                    FROM public.amenazas_escenarios
                    UNION ALL
                    SELECT t.tipo_amenaza, t.geom_analisis AS geom
                    FROM public.trazos_amenaza_usuario t
                    WHERE {USER_TRACE_VISIBILITY_SQL}
                ),
                imp AS (
                    SELECT rh.hogar_id, rh.cod_mun, rh.municipio,
                           ARRAY_AGG(DISTINCT am.tipo_amenaza ORDER BY am.tipo_amenaza) AS amenazas
                    FROM public.rsh_hogares rh
                    JOIN amenazas_activas am ON rh.geom && am.geom AND ST_Intersects(rh.geom, am.geom)
                    WHERE rh.cod_mun = ANY(%s)
                    GROUP BY rh.hogar_id, rh.cod_mun, rh.municipio
                    HAVING COUNT(DISTINCT am.tipo_amenaza) >= 2
                )
                SELECT
                    COUNT(DISTINCT imp.hogar_id)::INTEGER AS hogares_traslape,
                    COUNT(rp.id)::INTEGER AS personas_traslape,
                    COALESCE(ARRAY_AGG(DISTINCT imp.municipio), ARRAY[]::varchar[]) AS municipios
                FROM imp
                JOIN public.rsh_personas rp ON rp.hogar_id = imp.hogar_id;
                """,
                (user_inst, session_id, cod_muns),
            )
            traslape = cur.fetchone()
    return {"fichas_zona": fichas_zona, "ficha_especial_traslape": traslape}


def _compute_bounds_4326(fcs: List[Dict[str, Any]]) -> Optional[List[float]]:
    min_x, min_y, max_x, max_y = 180.0, 90.0, -180.0, -90.0
    found = False

    def _walk(c: Any):
        nonlocal min_x, min_y, max_x, max_y, found
        if not isinstance(c, list) or not c:
            return
        if isinstance(c[0], (int, float)) and len(c) >= 2:
            x, y = float(c[0]), float(c[1])
            min_x = min(min_x, x)
            max_x = max(max_x, x)
            min_y = min(min_y, y)
            max_y = max(max_y, y)
            found = True
        else:
            for item in c:
                _walk(item)

    for fc in fcs:
        for feat in (fc or {}).get("features", []):
            geom = feat.get("geometry") or {}
            _walk(geom.get("coordinates"))
    if not found:
        return None
    pad_x = max(0.004, (max_x - min_x) * 0.14)
    pad_y = max(0.004, (max_y - min_y) * 0.14)
    return [round(min_x - pad_x, 6), round(min_y - pad_y, 6), round(max_x + pad_x, 6), round(max_y + pad_y, 6)]


def get_mi_comunidad_ficha(
    cod_mun: str,
    ig6_cod_poblado: str,
    user: Dict[str, Any],
    buffer_m: float = 1000.0,
    hazard_filter: str = "ALL",
    buffers_by_hazard: Optional[Any] = None,
) -> Dict[str, Any]:
    buf_map = resolve_hazard_buffers(buffer_m, buffers_by_hazard)
    buf_params = hazard_buffer_case_params(buf_map, buffer_m)
    req = RadarAnalyzeRequest(
        cod_muns=[cod_mun],
        buffer_m=buffer_m,
        buffers_by_hazard=buf_map if buffers_by_hazard is not None else None,
        hazard_filter=hazard_filter if hazard_filter in ("ALL", "INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO") else "ALL",
        poblado_filter=ig6_cod_poblado,
        page=1,
        page_size=50,
    )
    res = analyze_radar(req, user)
    user_inst = user.get("institucion", "MIDES")
    session_id = user.get("sesion_id", "default-session")
    hz_clause = "" if req.hazard_filter == "ALL" else " AND tipo_amenaza = %s"
    hz_params = [] if req.hazard_filter == "ALL" else [req.hazard_filter]

    ruta_match = next(
        (rt for rt in res["shelters_and_routing"]["rutas_multimodales"] if rt["ig6_cod_poblado"] == ig6_cod_poblado),
        None,
    )
    best_alb_id = ruta_match.get("albergue_id") if ruta_match else None

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                WITH ine_poly AS (
                    SELECT
                        ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Union(ST_MakeValid(geom))), 3)) AS geom
                    FROM public.poblados_ine
                    WHERE cod_lug_po = %s
                      AND geom IS NOT NULL
                      AND NOT ST_IsEmpty(geom)
                ),
                merc_row AS (
                    SELECT cod_mun, ig6_cod_poblado, ig6_lugar_poblado, municipio,
                           total_hogares, total_personas, es_voronoi_lt3, geom
                    FROM public.lugares_poblados_merc
                    WHERE cod_mun = %s AND ig6_cod_poblado = %s
                ),
                resolved AS (
                    SELECT
                        mr.cod_mun,
                        mr.ig6_cod_poblado,
                        mr.ig6_lugar_poblado,
                        mr.municipio,
                        mr.total_hogares,
                        mr.total_personas,
                        mr.es_voronoi_lt3,
                        CASE WHEN ip.geom IS NOT NULL AND NOT ST_IsEmpty(ip.geom) THEN 'POBLADOS_INE' ELSE 'CONCAVE_HULL_MERC' END AS origen_geometria,
                        COALESCE(NULLIF(ip.geom, ST_GeomFromText('GEOMETRYCOLLECTION EMPTY', 32616)), mr.geom) AS geom
                    FROM merc_row mr
                    LEFT JOIN ine_poly ip ON true
                )
                SELECT cod_mun, ig6_cod_poblado, ig6_lugar_poblado, municipio,
                       total_hogares, total_personas, es_voronoi_lt3, origen_geometria,
                       encode(ST_AsEWKB(geom), 'hex') AS geom_hex,
                       ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson
                FROM resolved;
                """,
                (ig6_cod_poblado, cod_mun, ig6_cod_poblado),
            )
            pob_row = cur.fetchone()
            com_geom_hex = pob_row.pop("geom_hex", None) if pob_row else None
            com_geom_gj = pob_row.pop("geojson", None) if pob_row else None
            comunidad_fc = (
                {
                    "type": "FeatureCollection",
                    "features": [{"type": "Feature", "geometry": json.loads(com_geom_gj), "properties": dict(pob_row)}],
                }
                if pob_row and com_geom_gj
                else {"type": "FeatureCollection", "features": []}
            )

            # Amenazas cercanas a la comunidad (2.8 km)
            amenazas_locales_fc = {"type": "FeatureCollection", "features": []}
            if com_geom_hex:
                cur.execute(
                    f"""
                    WITH com AS (
                        SELECT ST_GeomFromEWKB(decode(%s, 'hex')) AS geom
                    ),
                    amenazas_activas AS (
                        SELECT 'OFICIAL' AS origen, tipo_amenaza, nivel_severidad, geom_analisis AS geom
                        FROM public.amenazas_escenarios WHERE 1=1 {hz_clause}
                        UNION ALL
                        SELECT 'USUARIO_' || t.modo_dibujo AS origen, t.tipo_amenaza, t.nivel_severidad, t.geom_analisis AS geom
                        FROM public.trazos_amenaza_usuario t
                        WHERE {USER_TRACE_VISIBILITY_SQL} {hz_clause}
                    )
                    SELECT a.origen, a.tipo_amenaza, a.nivel_severidad,
                           ST_AsGeoJSON(ST_Transform(a.geom, 4326)) AS geojson
                    FROM amenazas_activas a CROSS JOIN com
                    WHERE ST_DWithin(a.geom, com.geom, 2800.0);
                    """,
                    [com_geom_hex, *hz_params, user_inst, session_id, *hz_params],
                )
                amenazas_locales_fc = _rows_to_fc(cur.fetchall())

            # Hogares de la comunidad (oculto en visualizador)
            hogares_comunidad_fc = {"type": "FeatureCollection", "features": []}
            if user["rol"] != "visualizador":
                buf_case_e = hazard_buffer_case_sql("tipo_amenaza")
                buf_case_t = hazard_buffer_case_sql("t.tipo_amenaza")
                cur.execute(
                    f"""
                    WITH amenazas_activas AS (
                        SELECT CASE nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank,
                               {buf_case_e} AS buf_m,
                               geom_analisis AS geom
                        FROM public.amenazas_escenarios WHERE 1=1 {hz_clause}
                        UNION ALL
                        SELECT CASE t.nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank,
                               {buf_case_t} AS buf_m,
                               t.geom_analisis AS geom
                        FROM public.trazos_amenaza_usuario t
                        WHERE {USER_TRACE_VISIBILITY_SQL} {hz_clause}
                    )
                    SELECT rh.hogar_id,
                           COALESCE(CASE MAX(a.sev_rank) WHEN 3 THEN 'ALTA' WHEN 2 THEN 'MEDIA' WHEN 1 THEN 'BAJA' ELSE NULL END, 'SIN_IMPACTO') AS severidad,
                           ST_AsGeoJSON(ST_Transform(rh.geom, 4326)) AS geojson
                    FROM public.rsh_hogares rh
                    LEFT JOIN amenazas_activas a
                           ON rh.geom && ST_Expand(a.geom, a.buf_m)
                          AND ((a.buf_m = 0 AND ST_Intersects(rh.geom, a.geom)) OR (a.buf_m > 0 AND ST_DWithin(rh.geom, a.geom, a.buf_m)))
                    WHERE rh.cod_mun = %s AND rh.ig6_cod_poblado = %s
                    GROUP BY rh.hogar_id, rh.geom
                    LIMIT 400;
                    """,
                    [*buf_params, *hz_params, *buf_params, user_inst, session_id, *hz_params, cod_mun, ig6_cod_poblado],
                )
                hogares_comunidad_fc = _rows_to_fc(cur.fetchall())

            # Calcular/extraer grafo vial y ruta optima pgr_dijkstra para la comunidad seleccionada
            ruta_optima_fc = {"type": "FeatureCollection", "features": []}
            grafo_vial_fc = {"type": "FeatureCollection", "features": []}

            if cod_mun in PILOT_ROUTING_MUNS and pob_row and com_geom_hex:
                cur.execute(
                    f"""
                    WITH com_c AS (
                        SELECT ST_Centroid(ST_GeomFromEWKB(decode(%s, 'hex'))) AS geom
                    ),
                    amenazas_activas AS (
                        SELECT a.tipo_amenaza, a.nivel_severidad, a.geom_analisis AS geom
                        FROM public.amenazas_escenarios a WHERE 1=1 {hz_clause}
                        UNION ALL
                        SELECT t.tipo_amenaza, t.nivel_severidad, t.geom_analisis AS geom
                        FROM public.trazos_amenaza_usuario t
                        WHERE {USER_TRACE_VISIBILITY_SQL} {hz_clause}
                    ),
                    au_fis AS (
                        SELECT ST_Union(geom) AS geom FROM amenazas_activas WHERE tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO')
                    ),
                    orig_n AS (
                        SELECT c.geom AS com_geom, n.node_id AS start_vid, n.geom AS start_geom, ST_Distance(c.geom, n.geom) AS off_orig_m
                        FROM com_c c
                        CROSS JOIN LATERAL (
                            SELECT node_id, geom FROM public.v_caminos_ruteo_pilotos_nodos
                            WHERE cod_mun_ambito = %s
                            ORDER BY c.geom <-> geom LIMIT 1
                        ) n
                    ),
                    dest_a AS (
                        SELECT a.albergue_id, a.nombre_plantel, COALESCE(a.direccion, a.nombre_plantel) AS ref_albergue,
                               a.capacidad_esfera, a.geom AS alb_geom, n.node_id AS end_vid, n.geom AS end_geom,
                               ST_Distance(a.geom, n.geom) AS off_dest_m
                        FROM public.albergues_merc a
                        LEFT JOIN au_fis au ON true
                        CROSS JOIN LATERAL (
                            SELECT node_id, geom FROM public.v_caminos_ruteo_pilotos_nodos
                            WHERE cod_mun_ambito = %s
                            ORDER BY a.geom <-> geom LIMIT 1
                        ) n
                        WHERE a.cod_mun = %s
                          AND (au.geom IS NULL OR NOT ST_Intersects(a.geom, au.geom))
                    ),
                    rutas AS (
                        SELECT d.seq, d.end_vid, d.edge, d.agg_cost AS min_red
                        FROM pgr_dijkstra(
                            format($$
                                SELECT e.id, e.source, e.target,
                                       (e.longitud_m / 1000.0) / NULLIF(e.kmh_peatonal, 0) * 60.0 AS cost,
                                       (e.longitud_m / 1000.0) / NULLIF(e.kmh_peatonal, 0) * 60.0 AS reverse_cost
                                FROM public.v_caminos_ruteo_pilotos e
                                WHERE e.cod_mun_ambito = %%L
                                  AND NOT EXISTS (
                                      SELECT 1 FROM public.amenazas_escenarios aa
                                      WHERE aa.tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO')
                                        AND aa.nivel_severidad = 'ALTA'
                                        AND NOT e.es_puente
                                        AND e.geom && aa.geom_analisis
                                        AND ST_Intersects(e.geom, aa.geom_analisis)
                                  )
                                  AND NOT EXISTS (
                                      SELECT 1 FROM public.trazos_amenaza_usuario t
                                      WHERE t.tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO')
                                        AND t.nivel_severidad = 'ALTA'
                                        AND ((t.persistencia = 'PERMANENTE' AND (t.estado_aprobacion = 'VIGENTE' OR t.institucion_autora = %%L)) OR (t.persistencia = 'TEMPORAL' AND t.sesion_id = %%L))
                                        AND NOT e.es_puente
                                        AND e.geom && t.geom_analisis
                                        AND ST_Intersects(e.geom, t.geom_analisis)
                                  )
                            $$, %s::text, %s::text, %s::text),
                            (SELECT start_vid FROM orig_n LIMIT 1),
                            ARRAY(SELECT DISTINCT end_vid FROM dest_a),
                            false
                        ) d
                    ),
                    best_dest AS (
                        SELECT da.albergue_id, da.nombre_plantel, da.ref_albergue, da.capacidad_esfera,
                               da.end_vid, da.alb_geom, da.end_geom, o.com_geom, o.start_geom, o.off_orig_m, da.off_dest_m,
                               ROUND((((o.off_orig_m + da.off_dest_m) / 1000.0 / 3.5 * 60.0) + r.min_red)::numeric, 1) AS t_min
                        FROM rutas r
                        JOIN dest_a da ON da.end_vid = r.end_vid
                        CROSS JOIN orig_n o
                        WHERE r.edge = -1
                        ORDER BY t_min ASC
                        LIMIT 1
                    )
                    SELECT * FROM best_dest;
                    """,
                    [com_geom_hex, *hz_params, user_inst, session_id, *hz_params, cod_mun, cod_mun, cod_mun, cod_mun, user_inst, session_id],
                )
                best_row = cur.fetchone()
                if best_row:
                    best_alb_id = best_row["albergue_id"]
                    if not ruta_match:
                        ruta_match = {
                            "cod_mun": cod_mun,
                            "ig6_cod_poblado": ig6_cod_poblado,
                            "ig6_lugar_poblado": pob_row["ig6_lugar_poblado"],
                            "hogares": pob_row["total_hogares"],
                            "caminata_acceso_m": int(round(float(best_row["off_orig_m"] or 0))),
                            "albergue_id": best_alb_id,
                            "nombre_plantel": best_row["nombre_plantel"],
                            "ref_albergue": best_row["ref_albergue"],
                            "capacidad_esfera": best_row["capacidad_esfera"],
                            "tiempo_multimodal_min": float(best_row["t_min"]),
                            "estado_evacuacion": "RUTA_TERRESTRE_HABILITADA",
                        }

                    # Extraer aristas exactas de la ruta óptima + conectores off-road
                    cur.execute(
                        f"""
                        WITH com_c AS (
                            SELECT ST_Centroid(ST_GeomFromEWKB(decode(%s, 'hex'))) AS geom
                        ),
                        orig_n AS (
                            SELECT c.geom AS com_geom, n.node_id AS start_vid, n.geom AS start_geom
                            FROM com_c c
                            CROSS JOIN LATERAL (
                                SELECT node_id, geom FROM public.v_caminos_ruteo_pilotos_nodos
                                WHERE cod_mun_ambito = %s ORDER BY c.geom <-> geom LIMIT 1
                            ) n
                        ),
                        alb AS (
                            SELECT a.albergue_id, a.geom AS alb_geom, n.node_id AS end_vid, n.geom AS end_geom
                            FROM public.albergues_merc a
                            CROSS JOIN LATERAL (
                                SELECT node_id, geom FROM public.v_caminos_ruteo_pilotos_nodos
                                WHERE cod_mun_ambito = %s ORDER BY a.geom <-> geom LIMIT 1
                            ) n
                            WHERE a.albergue_id = %s
                        ),
                        path_edges AS (
                            SELECT e.id, e.fclass, e.es_puente, e.longitud_m,
                                   'RED_VIAL_OPTIMA'::text AS tipo_tramo,
                                   ST_AsGeoJSON(ST_Transform(e.geom, 4326)) AS geojson
                            FROM pgr_dijkstra(
                                format($$
                                    SELECT e.id, e.source, e.target,
                                           (e.longitud_m / 1000.0) / NULLIF(e.kmh_peatonal, 0) * 60.0 AS cost,
                                           (e.longitud_m / 1000.0) / NULLIF(e.kmh_peatonal, 0) * 60.0 AS reverse_cost
                                    FROM public.v_caminos_ruteo_pilotos e
                                    WHERE e.cod_mun_ambito = %%L
                                      AND NOT EXISTS (
                                          SELECT 1 FROM public.amenazas_escenarios aa
                                          WHERE aa.tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO')
                                            AND aa.nivel_severidad = 'ALTA' AND NOT e.es_puente
                                            AND e.geom && aa.geom_analisis AND ST_Intersects(e.geom, aa.geom_analisis)
                                      )
                                      AND NOT EXISTS (
                                          SELECT 1 FROM public.trazos_amenaza_usuario t
                                          WHERE t.tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO')
                                            AND t.nivel_severidad = 'ALTA'
                                            AND ((t.persistencia = 'PERMANENTE' AND (t.estado_aprobacion = 'VIGENTE' OR t.institucion_autora = %%L)) OR (t.persistencia = 'TEMPORAL' AND t.sesion_id = %%L))
                                            AND NOT e.es_puente AND e.geom && t.geom_analisis AND ST_Intersects(e.geom, t.geom_analisis)
                                      )
                                $$, %s::text, %s::text, %s::text),
                                (SELECT start_vid FROM orig_n LIMIT 1),
                                (SELECT end_vid FROM alb LIMIT 1),
                                false
                            ) d
                            JOIN public.v_caminos_ruteo_pilotos e ON e.id = d.edge
                            WHERE d.edge <> -1
                        ),
                        off_roads AS (
                            SELECT -1 AS id, 'offroad_acceso'::varchar AS fclass, false AS es_puente,
                                   ST_Length(ST_MakeLine(o.com_geom, o.start_geom)) AS longitud_m,
                                   'CAMINATA_OFFROAD'::text AS tipo_tramo,
                                   ST_AsGeoJSON(ST_Transform(ST_MakeLine(o.com_geom, o.start_geom), 4326)) AS geojson
                            FROM orig_n o
                            WHERE ST_Distance(o.com_geom, o.start_geom) > 5.0
                            UNION ALL
                            SELECT -2 AS id, 'offroad_albergue'::varchar AS fclass, false AS es_puente,
                                   ST_Length(ST_MakeLine(a.end_geom, a.alb_geom)) AS longitud_m,
                                   'CAMINATA_OFFROAD'::text AS tipo_tramo,
                                   ST_AsGeoJSON(ST_Transform(ST_MakeLine(a.end_geom, a.alb_geom), 4326)) AS geojson
                            FROM alb a
                            WHERE ST_Distance(a.end_geom, a.alb_geom) > 5.0
                        )
                        SELECT * FROM path_edges UNION ALL SELECT * FROM off_roads;
                        """,
                        [com_geom_hex, cod_mun, cod_mun, best_alb_id, cod_mun, user_inst, session_id],
                    )
                    ruta_optima_fc = _rows_to_fc(cur.fetchall())
                elif not ruta_match:
                    ruta_match = {
                        "cod_mun": cod_mun,
                        "ig6_cod_poblado": ig6_cod_poblado,
                        "ig6_lugar_poblado": pob_row["ig6_lugar_poblado"],
                        "hogares": pob_row["total_hogares"],
                        "caminata_acceso_m": 0,
                        "albergue_id": None,
                        "nombre_plantel": None,
                        "ref_albergue": None,
                        "capacidad_esfera": None,
                        "tiempo_multimodal_min": None,
                        "estado_evacuacion": "COMUNIDAD_AISLADA_SIN_RUTA_TERRESTRE",
                    }

                # Extraer grafo vial del entorno (hasta 450 aristas) marcando cortes por amenaza ALTA
                cur.execute(
                    f"""
                    WITH com_c AS (
                        SELECT ST_Centroid(ST_GeomFromEWKB(decode(%s, 'hex'))) AS geom
                    ),
                    alb_c AS (
                        SELECT geom FROM public.albergues_merc WHERE albergue_id = %s
                    ),
                    amenazas_alta AS (
                        SELECT geom_analisis AS geom FROM public.amenazas_escenarios
                        WHERE tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO') AND nivel_severidad = 'ALTA' {hz_clause}
                        UNION ALL
                        SELECT t.geom_analisis AS geom FROM public.trazos_amenaza_usuario t
                        WHERE t.tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO') AND t.nivel_severidad = 'ALTA'
                          AND {USER_TRACE_VISIBILITY_SQL} {hz_clause}
                    ),
                    aa_u AS (SELECT ST_Union(geom) AS geom FROM amenazas_alta)
                    SELECT e.id, e.fclass, e.es_puente,
                           CASE WHEN aa_u.geom IS NOT NULL AND NOT e.es_puente AND ST_Intersects(e.geom, aa_u.geom) THEN true ELSE false END AS cortado_amenaza,
                           ST_AsGeoJSON(ST_Transform(e.geom, 4326)) AS geojson
                    FROM public.v_caminos_ruteo_pilotos e
                    CROSS JOIN com_c cc
                    LEFT JOIN alb_c ac ON true
                    LEFT JOIN aa_u ON true
                    WHERE e.cod_mun_ambito = %s
                      AND (ST_DWithin(e.geom, cc.geom, 2800.0) OR (ac.geom IS NOT NULL AND ST_DWithin(e.geom, ac.geom, 1400.0)))
                    LIMIT 450;
                    """,
                    [com_geom_hex, best_alb_id or -1, *hz_params, user_inst, session_id, *hz_params, cod_mun],
                )
                grafo_vial_fc = _rows_to_fc(cur.fetchall())

            # Albergues del entorno de la comunidad
            albergues_entorno_fc = {"type": "FeatureCollection", "features": []}
            red_medica_fc = {"type": "FeatureCollection", "features": []}
            if com_geom_hex:
                cur.execute(
                    f"""
                    WITH com_c AS (
                        SELECT ST_Centroid(ST_GeomFromEWKB(decode(%s, 'hex'))) AS geom
                    ),
                    amenazas_fis AS (
                        SELECT geom_analisis AS geom FROM public.amenazas_escenarios
                        WHERE tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO') {hz_clause}
                        UNION ALL
                        SELECT t.geom_analisis AS geom FROM public.trazos_amenaza_usuario t
                        WHERE t.tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO') AND {USER_TRACE_VISIBILITY_SQL} {hz_clause}
                    ),
                    au AS (SELECT ST_Union(geom) AS geom FROM amenazas_fis)
                    SELECT a.albergue_id, a.cod_mun, a.nombre_plantel, a.capacidad_esfera,
                           a.registros_mineduc_fusionados,
                           CASE WHEN au.geom IS NOT NULL AND ST_Intersects(a.geom, au.geom) THEN true ELSE false END AS en_zona_riesgo,
                           (a.albergue_id = %s) AS es_destino_optimo,
                           ROUND(ST_Distance(a.geom, cc.geom)::numeric, 0)::INTEGER AS dist_m,
                           ST_AsGeoJSON(ST_Transform(a.geom, 4326)) AS geojson
                    FROM public.albergues_merc a
                    CROSS JOIN com_c cc
                    LEFT JOIN au ON true
                    WHERE a.cod_mun = %s OR ST_DWithin(a.geom, cc.geom, 3500.0)
                    ORDER BY es_destino_optimo DESC, en_zona_riesgo ASC, dist_m ASC
                    LIMIT 20;
                    """,
                    [com_geom_hex, *hz_params, user_inst, session_id, *hz_params, best_alb_id or -1, cod_mun],
                )
                albergues_entorno_fc = _rows_to_fc(cur.fetchall())

                cur.execute(
                    """
                    WITH com_c AS (
                        SELECT ST_Centroid(ST_GeomFromEWKB(decode(%s, 'hex'))) AS geom
                    )
                    SELECT s.salud_id, s.servicio, s.tipo_serv,
                           ST_AsGeoJSON(ST_Transform(s.geom, 4326)) AS geojson
                    FROM public.red_medica_apoyo s CROSS JOIN com_c cc
                    WHERE s.cod_mun = %s OR ST_DWithin(s.geom, cc.geom, 4500.0)
                    ORDER BY ST_Distance(s.geom, cc.geom) ASC
                    LIMIT 10;
                    """,
                    (com_geom_hex, cod_mun),
                )
                red_medica_fc = _rows_to_fc(cur.fetchall())

    # Fallback conector directo si no es municipio piloto pero hay albergue apto
    if not ruta_optima_fc["features"] and cod_mun not in PILOT_ROUTING_MUNS and comunidad_fc["features"]:
        apt_alb = next((f for f in albergues_entorno_fc["features"] if not f["properties"].get("en_zona_riesgo")), None)
        if apt_alb:
            apt_alb["properties"]["es_destino_optimo"] = True
            com_geom = comunidad_fc["features"][0]["geometry"]
            # Aproximar centroide de comunidad
            c_pts = []
            def _collect(arr):
                if isinstance(arr, list) and arr and isinstance(arr[0], (int, float)):
                    c_pts.append((arr[0], arr[1]))
                elif isinstance(arr, list):
                    for i in arr: _collect(i)
            _collect(com_geom.get("coordinates"))
            if c_pts:
                cx = sum(p[0] for p in c_pts) / len(c_pts)
                cy = sum(p[1] for p in c_pts) / len(c_pts)
                ax, ay = apt_alb["geometry"]["coordinates"][:2]
                ruta_optima_fc["features"].append({
                    "type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": [[cx, cy], [ax, ay]]},
                    "properties": {"tipo_tramo": "CAMINATA_OFFROAD", "fclass": "linea_referencia_sin_grafo", "es_puente": False},
                })
                if not ruta_match:
                    ruta_match = {
                        "cod_mun": cod_mun, "ig6_cod_poblado": ig6_cod_poblado,
                        "ig6_lugar_poblado": pob_row["ig6_lugar_poblado"], "hogares": pob_row["total_hogares"],
                        "caminata_acceso_m": apt_alb["properties"].get("dist_m", 0),
                        "albergue_id": apt_alb["properties"]["albergue_id"],
                        "nombre_plantel": apt_alb["properties"]["nombre_plantel"],
                        "ref_albergue": apt_alb["properties"]["nombre_plantel"],
                        "capacidad_esfera": apt_alb["properties"]["capacidad_esfera"],
                        "tiempo_multimodal_min": round((apt_alb["properties"].get("dist_m", 500) / 1000.0) / 3.5 * 60.0, 1),
                        "estado_evacuacion": "RUTA_DIRECTA_REFERENCIAL",
                    }

    bbox_4326 = _compute_bounds_4326([
        comunidad_fc,
        ruta_optima_fc,
        {"type": "FeatureCollection", "features": [f for f in albergues_entorno_fc["features"] if f["properties"].get("es_destino_optimo")]},
    ]) or _compute_bounds_4326([comunidad_fc, grafo_vial_fc])

    return {
        "comunidad": pob_row,
        "kpis": res["kpis"],
        "lpav_promedio": res["kpis"].get("lpav_promedio", 0.0),
        "exclusive_hazard_partition": res["exclusive_hazard_partition"],
        "severity_breakdown": res["severity_breakdown"],
        "ruta_evacuacion": ruta_match,
        "albergues_cercanos": res["shelters_and_routing"]["albergues"][:6],
        "red_medica": res["shelters_and_routing"]["red_medica"][:6],
        "cartografia": {
            "bbox_4326": bbox_4326,
            "comunidad_fc": comunidad_fc,
            "amenazas_locales_fc": amenazas_locales_fc,
            "hogares_comunidad_fc": hogares_comunidad_fc,
            "grafo_vial_fc": grafo_vial_fc,
            "ruta_optima_fc": ruta_optima_fc,
            "albergues_entorno_fc": albergues_entorno_fc,
            "red_medica_fc": red_medica_fc,
        },
    }
