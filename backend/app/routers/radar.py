import json
import uuid
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from app.db import get_conn
from app.engines.cross_engine import (
    USER_TRACE_VISIBILITY_SQL,
    analyze_radar,
    fetch_poblados_ine_map_layers,
    get_fichas_zona_y_traslape,
    get_mi_comunidad_ficha,
)
from app.engines.spatial_importer import create_drawn_shape
from app.models import (
    DrawnShapeRequest,
    RadarAnalyzeRequest,
    SnapshotFreezeRequest,
    hazard_buffer_case_params,
    hazard_buffer_case_sql,
    is_distinct_hazard_buffers,
    resolve_hazard_buffers,
)
from app.security import append_audit_event, format_member_identity, get_current_user

router = APIRouter(prefix="/api/radar", tags=["RADAR P1"])


@router.post("/analyze")
def post_radar_analyze(req: RadarAnalyzeRequest, user: Dict[str, Any] = Depends(get_current_user)):
    res = analyze_radar(req, user)
    res.pop("filtered_rows_internal", None)
    return res


@router.get("/household/{hogar_id}/members")
def get_household_members(hogar_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no tiene acceso al padrón nominal de integrantes.")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, personas_id, hogar_id, cui_anon, nombre_persona, bono_social
                FROM public.rsh_personas
                WHERE hogar_id = %s
                ORDER BY id ASC;
                """,
                (hogar_id,),
            )
            members = cur.fetchall()
    if not members:
        raise HTTPException(status_code=404, detail=f"Hogar #{hogar_id} no encontrado en public.rsh_personas.")

    pii_unlocked = bool(user.get("pii_unlocked"))
    return {
        "hogar_id": hogar_id,
        "pii_unlocked": pii_unlocked,
        "members": [format_member_identity(m, pii_unlocked=pii_unlocked) for m in members],
    }


def _rows_to_fc(rows: List[Dict[str, Any]], geom_key: str = "geojson") -> Dict[str, Any]:
    features = []
    for r in rows:
        g_raw = r.pop(geom_key, None)
        if not g_raw:
            continue
        geom_obj = json.loads(g_raw) if isinstance(g_raw, str) else g_raw
        features.append({"type": "Feature", "geometry": geom_obj, "properties": r})
    return {"type": "FeatureCollection", "features": features}


@router.get("/map-layers")
def get_map_layers(
    cod_muns: str = Query(default="1607,1909"),
    buffer_m: float = Query(default=1000.0, ge=0.0, le=25000.0),
    buffers_by_hazard: Optional[str] = Query(default=None),
    hazard_filter: str = Query(default="ALL"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    muns_list = [m.strip() for m in cod_muns.split(",") if m.strip()]
    if not muns_list:
        muns_list = ["1607", "1909"]

    user_inst = user["institucion"]
    session_id = user.get("sesion_id", "default-session")
    hz_clause = "" if hazard_filter == "ALL" else " AND tipo_amenaza = %s"
    hz_params = [] if hazard_filter == "ALL" else [hazard_filter]
    usr_vis_sql = USER_TRACE_VISIBILITY_SQL
    buf_map = resolve_hazard_buffers(buffer_m, buffers_by_hazard)
    buf_params = hazard_buffer_case_params(buf_map, buffer_m)
    per_hz = is_distinct_hazard_buffers(buffers_by_hazard)
    buf_case_e = hazard_buffer_case_sql("tipo_amenaza")
    buf_case_a = hazard_buffer_case_sql("a.tipo_amenaza")
    buf_case_t = hazard_buffer_case_sql("t.tipo_amenaza")

    with get_conn() as conn:
        with conn.cursor() as cur:
            # 1. Municipios (4326)
            cur.execute(
                """
                SELECT cod_mun, municipio, departamento,
                       ST_AsGeoJSON(ST_SimplifyPreserveTopology(ST_Transform(geom, 4326), 0.0005)) AS geojson
                FROM public.territorio_municipios
                WHERE cod_mun = ANY(%s);
                """,
                (muns_list,),
            )
            fc_muns = _rows_to_fc(cur.fetchall())

            # 2. Ríos reales (4326)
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

            # 3. Cultivos demo (4326)
            cur.execute(
                """
                SELECT parcela_id, cod_mun, tipo_cultivo,
                       ROUND((ST_Area(geom)/10000.0)::numeric, 1) AS ha,
                       ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson
                FROM public.cultivos_demo
                WHERE cod_mun = ANY(%s);
                """,
                (muns_list,),
            )
            fc_cultivos = _rows_to_fc(cur.fetchall())

            # 4. Lugares poblados oficiales INE (public.poblados_ine, 4326)
            poblados_layers = fetch_poblados_ine_map_layers(cur, muns_list)
            fc_poblados = poblados_layers["lugares_poblados"]
            fc_poblados_labels = poblados_layers["lugares_poblados_labels"]

            # 5. Amenazas Oficiales (ESC-*) y Amenazas Usuario/WFS/Shape (USR-*) separadas para toggle
            cur.execute(
                f"""
                WITH m AS (SELECT ST_Buffer(ST_Union(geom), 3000.0) AS geom FROM public.territorio_municipios WHERE cod_mun = ANY(%s))
                SELECT 'ESC-' || a.amenaza_id::text AS id,
                       a.tipo_amenaza, a.nivel_severidad, a.descripcion, 'OFICIAL'::text AS origen,
                       ST_AsGeoJSON(ST_Transform(a.geom_analisis, 4326)) AS geojson
                FROM public.amenazas_escenarios a CROSS JOIN m
                WHERE 1=1 {hz_clause}
                  AND m.geom IS NOT NULL AND a.geom_analisis && m.geom AND ST_Intersects(a.geom_analisis, m.geom);
                """,
                [muns_list, *hz_params],
            )
            fc_amenazas = _rows_to_fc(cur.fetchall())

            cur.execute(
                f"""
                SELECT 'USR-' || t.trazo_id::text AS id,
                       t.trazo_id, t.nombre, t.modo_dibujo, t.tipo_amenaza, t.nivel_severidad,
                       t.persistencia, t.estado_aprobacion, COALESCE(t.crs_origen, 'EPSG:4326') AS crs_origen,
                       t.nombre AS descripcion,
                       ST_AsGeoJSON(ST_Transform(t.geom_analisis, 4326)) AS geojson
                FROM public.trazos_amenaza_usuario t
                WHERE {usr_vis_sql} {hz_clause};
                """,
                [user_inst, session_id, *hz_params],
            )
            fc_amenazas_usuario = _rows_to_fc(cur.fetchall())

            fc_buffers = {"type": "FeatureCollection", "features": []}
            if not per_hz and buffer_m > 0:
                cur.execute(
                    f"""
                    WITH amenazas_activas AS (
                        SELECT geom_analisis AS geom FROM public.amenazas_escenarios WHERE 1=1 {hz_clause}
                        UNION ALL
                        SELECT t.geom_analisis AS geom FROM public.trazos_amenaza_usuario t
                        WHERE {usr_vis_sql} {hz_clause}
                    ),
                    m AS (SELECT ST_Buffer(ST_Union(geom), 3000.0) AS geom FROM public.territorio_municipios WHERE cod_mun = ANY(%s)),
                    u AS (
                        SELECT ST_Union(a.geom) AS geom FROM amenazas_activas a CROSS JOIN m
                        WHERE m.geom IS NOT NULL AND a.geom && m.geom AND ST_Intersects(a.geom, m.geom)
                    )
                    SELECT 'ANILLO_BUFFER' AS id, 'UNIFORME' AS tipo_amenaza, %s AS buffer_m,
                           ST_AsGeoJSON(ST_Transform(ST_Difference(ST_Buffer(geom, %s), geom), 4326)) AS geojson
                    FROM u WHERE geom IS NOT NULL;
                    """,
                    [*hz_params, user_inst, session_id, *hz_params, muns_list, buffer_m, buffer_m],
                )
                fc_buffers = _rows_to_fc(cur.fetchall())
            elif per_hz and max(buf_map.values()) > 0:
                cur.execute(
                    f"""
                    WITH m AS (
                        SELECT ST_Buffer(ST_Union(geom), 3000.0) AS geom
                        FROM public.territorio_municipios WHERE cod_mun = ANY(%s)
                    ),
                    amenazas_raw AS (
                        SELECT a.tipo_amenaza, {buf_case_a} AS buf_m, a.geom_analisis AS geom
                        FROM public.amenazas_escenarios a
                        WHERE 1=1 {hz_clause}
                        UNION ALL
                        SELECT t.tipo_amenaza, {buf_case_t} AS buf_m, t.geom_analisis AS geom
                        FROM public.trazos_amenaza_usuario t
                        WHERE {usr_vis_sql} {hz_clause}
                    ),
                    amenazas_in_scope AS (
                        SELECT r.tipo_amenaza, r.buf_m, r.geom
                        FROM amenazas_raw r CROSS JOIN m
                        WHERE m.geom IS NOT NULL AND r.geom && m.geom AND ST_Intersects(r.geom, m.geom)
                    ),
                    nucleo AS (
                        SELECT ST_Union(geom) AS geom FROM amenazas_in_scope
                    ),
                    por_tipo AS (
                        SELECT tipo_amenaza, MAX(buf_m) AS buf_m, ST_Union(geom) AS geom
                        FROM amenazas_in_scope
                        WHERE buf_m > 0
                        GROUP BY tipo_amenaza
                    ),
                    anillos AS (
                        SELECT 'ANILLO_' || p.tipo_amenaza AS id,
                               p.tipo_amenaza,
                               p.buf_m AS buffer_m,
                               ST_Difference(
                                   ST_Buffer(p.geom, p.buf_m),
                                   COALESCE(n.geom, ST_GeomFromText('GEOMETRYCOLLECTION EMPTY', 32616))
                               ) AS ring_geom
                        FROM por_tipo p CROSS JOIN nucleo n
                    )
                    SELECT id, tipo_amenaza, buffer_m,
                           ST_AsGeoJSON(ST_Transform(ring_geom, 4326)) AS geojson
                    FROM anillos
                    WHERE ring_geom IS NOT NULL AND NOT ST_IsEmpty(ring_geom);
                    """,
                    [muns_list, *buf_params, *hz_params, *buf_params, user_inst, session_id, *hz_params],
                )
                fc_buffers = _rows_to_fc(cur.fetchall())

            # 6. Hotspots H3 (PostGIS h3_lat_lng_to_cell + h3_cell_to_boundary_geometry)
            cur.execute(
                f"""
                WITH amenazas_activas AS (
                    SELECT {buf_case_e} AS buf_m, geom_analisis AS geom
                    FROM public.amenazas_escenarios WHERE 1=1 {hz_clause}
                    UNION ALL
                    SELECT {buf_case_t} AS buf_m, t.geom_analisis AS geom
                    FROM public.trazos_amenaza_usuario t
                    WHERE {usr_vis_sql} {hz_clause}
                ),
                amenazas_sub AS (
                    SELECT buf_m, ST_Subdivide(geom, 128) AS geom
                    FROM amenazas_activas
                    WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                ),
                exp AS (
                    SELECT DISTINCT rh.hogar_id, rh.total_personas, rh.geom
                    FROM public.rsh_hogares rh
                    JOIN amenazas_sub a
                      ON rh.geom && ST_Expand(a.geom, a.buf_m)
                     AND ((a.buf_m = 0 AND ST_Intersects(rh.geom, a.geom)) OR (a.buf_m > 0 AND ST_DWithin(rh.geom, a.geom, a.buf_m)))
                    WHERE rh.cod_mun = ANY(%s)
                ),
                cells AS (
                    SELECT
                        h3_lat_lng_to_cell(ST_Transform(geom, 4326), 7) AS h3_idx,
                        COUNT(*)::int AS hogares,
                        SUM(total_personas)::int AS personas
                    FROM exp
                    GROUP BY 1
                )
                SELECT
                    h3_idx::text AS h3_id,
                    hogares,
                    personas,
                    LEAST(3500, hogares * 18) AS height_m,
                    ST_AsGeoJSON(ST_SetSRID(h3_cell_to_boundary_geometry(h3_idx), 4326)) AS geojson
                FROM cells;
                """,
                [*buf_params, *hz_params, *buf_params, user_inst, session_id, *hz_params, muns_list],
            )
            fc_h3 = _rows_to_fc(cur.fetchall())

            # 7. Albergues y Red Médica
            cur.execute(
                f"""
                WITH amenazas_activas AS (
                    SELECT geom_analisis AS geom FROM public.amenazas_escenarios
                    WHERE tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO') {hz_clause}
                    UNION ALL
                    SELECT t.geom_analisis AS geom FROM public.trazos_amenaza_usuario t
                    WHERE {usr_vis_sql}
                      AND tipo_amenaza IN ('INUNDACION', 'DESLIZAMIENTO', 'SISMO') {hz_clause}
                ),
                au AS (SELECT ST_Union(geom) AS geom FROM amenazas_activas)
                SELECT a.albergue_id, a.cod_mun, a.nombre_plantel, a.capacidad_esfera,
                       a.registros_mineduc_fusionados,
                       CASE WHEN au.geom IS NOT NULL AND ST_Intersects(a.geom, au.geom) THEN true ELSE false END AS en_zona_riesgo,
                       ST_AsGeoJSON(ST_Transform(a.geom, 4326)) AS geojson
                FROM public.albergues_merc a LEFT JOIN au ON true
                WHERE a.cod_mun = ANY(%s);
                """,
                [*hz_params, user_inst, session_id, *hz_params, muns_list],
            )
            fc_albergues = _rows_to_fc(cur.fetchall())

            cur.execute(
                """
                SELECT salud_id, cod_mun, servicio, tipo_serv,
                       ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson
                FROM public.red_medica_apoyo
                WHERE cod_mun = ANY(%s);
                """,
                (muns_list,),
            )
            fc_salud = _rows_to_fc(cur.fetchall())

            # 8. Puntos individuales de vivienda (OCULTOS en rol 'visualizador')
            fc_hogares = {"type": "FeatureCollection", "features": []}
            if user["rol"] != "visualizador":
                cur.execute(
                    f"""
                    WITH amenazas_activas AS (
                        SELECT nivel_severidad,
                               CASE nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank,
                               {buf_case_e} AS buf_m,
                               geom_analisis AS geom
                        FROM public.amenazas_escenarios WHERE 1=1 {hz_clause}
                        UNION ALL
                        SELECT t.nivel_severidad,
                               CASE t.nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank,
                               {buf_case_t} AS buf_m,
                               t.geom_analisis AS geom
                        FROM public.trazos_amenaza_usuario t
                        WHERE {usr_vis_sql} {hz_clause}
                    ),
                    amenazas_sub AS (
                        SELECT nivel_severidad, sev_rank, buf_m, ST_Subdivide(geom, 128) AS geom
                        FROM amenazas_activas
                        WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                    ),
                    exp AS (
                        SELECT
                            rh.hogar_id,
                            rh.cod_mun,
                            rh.ig6_lugar_poblado,
                            rh.total_personas,
                            rh.geom,
                            CASE MAX(a.sev_rank) WHEN 3 THEN 'ALTA' WHEN 2 THEN 'MEDIA' ELSE 'BAJA' END AS severidad
                        FROM public.rsh_hogares rh
                        JOIN amenazas_sub a
                          ON rh.geom && ST_Expand(a.geom, a.buf_m)
                         AND ((a.buf_m = 0 AND ST_Intersects(rh.geom, a.geom)) OR (a.buf_m > 0 AND ST_DWithin(rh.geom, a.geom, a.buf_m)))
                        WHERE rh.cod_mun = ANY(%s)
                        GROUP BY rh.hogar_id, rh.cod_mun, rh.ig6_lugar_poblado, rh.total_personas, rh.geom
                        LIMIT 2500
                    )
                    SELECT hogar_id, cod_mun, ig6_lugar_poblado, total_personas, severidad,
                           ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson
                    FROM exp;
                    """,
                    [*buf_params, *hz_params, *buf_params, user_inst, session_id, *hz_params, muns_list],
                )
                fc_hogares = _rows_to_fc(cur.fetchall())

    return {
        "rbac_points_hidden": user["rol"] == "visualizador",
        "municipios": fc_muns,
        "rios": fc_rios,
        "cultivos": fc_cultivos,
        "lugares_poblados": fc_poblados,
        "lugares_poblados_labels": fc_poblados_labels,
        "amenazas": fc_amenazas,
        "amenazas_usuario": fc_amenazas_usuario,
        "buffers": fc_buffers,
        "h3_hotspots": fc_h3,
        "albergues": fc_albergues,
        "red_medica": fc_salud,
        "hogares_points": fc_hogares,
    }


@router.get("/mi-comunidad/{cod_mun}/{ig6_cod_poblado}")
def get_mi_comunidad(
    cod_mun: str,
    ig6_cod_poblado: str,
    buffer_m: float = Query(default=1000.0, ge=0.0, le=25000.0),
    buffers_by_hazard: Optional[str] = Query(default=None),
    hazard_filter: str = Query(default="ALL"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    return get_mi_comunidad_ficha(
        cod_mun,
        ig6_cod_poblado,
        user,
        buffer_m=buffer_m,
        hazard_filter=hazard_filter,
        buffers_by_hazard=buffers_by_hazard,
    )


@router.get("/fichas-zona")
def get_fichas_zona(cod_muns: str = Query(default="1607,1909"), user: Dict[str, Any] = Depends(get_current_user)):
    muns_list = [m.strip() for m in cod_muns.split(",") if m.strip()]
    return get_fichas_zona_y_traslape(muns_list or ["1607", "1909"], user)


@router.post("/snapshots/freeze")
def freeze_snapshot(req: SnapshotFreezeRequest, user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no puede congelar snapshots operativos.")

    analyze_req = RadarAnalyzeRequest(
        cod_muns=req.cod_muns,
        evento_id=req.evento_id,
        buffer_m=req.buffer_m,
        buffers_by_hazard=req.buffers_by_hazard,
        hazard_filter=req.hazard_filter,
        stratum_basis=req.stratum_basis,
        weights=req.weights,
        page=1,
        page_size=10,
    )
    res = analyze_radar(analyze_req, user)
    rows = res["filtered_rows_internal"]
    corte_id = f"CORTE-RADAR-{uuid.uuid4().hex[:8].upper()}"

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.cortes_radar (
                    corte_id, evento_id, cod_muns, buffer_m, estrato_base,
                    pesos_json, total_hogares, total_personas, creado_por
                )
                VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s);
                """,
                (
                    corte_id,
                    req.evento_id,
                    req.cod_muns,
                    req.buffer_m,
                    req.stratum_basis,
                    json.dumps(req.weights.model_dump()),
                    res["kpis"]["hogares_unicos"],
                    res["kpis"]["personas_unicas"],
                    user["username"],
                ),
            )
            cur.executemany(
                """
                INSERT INTO public.cortes_radar_hogares (
                    corte_id, hogar_id, zona_exposicion, severidad_dominante,
                    amenazas, estrato_t0, lpav_score
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s);
                """,
                [
                    (corte_id, r["hogar_id"], r["zona_efectiva"], r["severidad_dominante"], r["amenazas"], r["estrato_base"], r["lpav"])
                    for r in rows
                ],
            )
            cur.execute("UPDATE public.eventos_emergencia SET corte_radar_id = %s WHERE evento_id = %s;", (corte_id, req.evento_id))

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        "SNAPSHOT_INMUTABLE_RADAR",
        f"Snapshot {corte_id} congelado ({len(rows)} hogares, {res['kpis']['personas_unicas']} personas) en evento {req.evento_id}.",
        user["ip_origen"],
    )
    return {"corte_id": corte_id, "total_hogares": len(rows), "total_personas": res["kpis"]["personas_unicas"]}


@router.get("/drawn-shapes")
def list_drawn_shapes(user: Dict[str, Any] = Depends(get_current_user)):
    user_inst = user["institucion"]
    session_id = user.get("sesion_id", "default-session")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT t.trazo_id, t.nombre, t.modo_dibujo, t.tipo_amenaza, t.nivel_severidad,
                       t.buffer_m, t.persistencia, t.estado_aprobacion, t.institucion_autora,
                       t.creado_por, t.crs_origen, t.fuente_detalle, t.creado_en
                FROM public.trazos_amenaza_usuario t
                WHERE {USER_TRACE_VISIBILITY_SQL}
                ORDER BY t.trazo_id DESC;
                """,
                (user_inst, session_id),
            )
            return {"shapes": cur.fetchall()}


@router.post("/drawn-shapes")
def post_drawn_shape(req: DrawnShapeRequest, user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no puede trazar polígonos de amenaza.")
    try:
        shape_row = create_drawn_shape(req, user)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"shape": shape_row}


@router.delete("/drawn-shapes/temporales/clear")
def clear_temporal_shapes(user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: Rol 'visualizador' no puede limpiar trazos temporales.")
    session_id = user.get("sesion_id", "default-session")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM public.trazos_amenaza_usuario
                WHERE (persistencia = 'TEMPORAL' AND sesion_id = %s)
                   OR (persistencia = 'TEMPORAL' AND creado_en < now() - interval '12 hours');
                """,
                (session_id,),
            )
            deleted = cur.rowcount
    append_audit_event(user["username"], user["rol"], user["institucion"], "LIMPIEZA_TEMPORALES", f"Purgados {deleted} trazos TEMPORAL de sesión {session_id}.", user["ip_origen"])
    return {"cleared": deleted}


@router.delete("/drawn-shapes/{trazo_id}")
def delete_drawn_shape(trazo_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: Rol 'visualizador' no puede eliminar trazos.")

    session_id = user.get("sesion_id", "default-session")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT trazo_id, institucion_autora, creado_por, persistencia, sesion_id FROM public.trazos_amenaza_usuario WHERE trazo_id = %s;", (trazo_id,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Trazo no encontrado.")
            if user["rol"] != "admin" and row["institucion_autora"] != user["institucion"]:
                append_audit_event(
                    user["username"],
                    user["rol"],
                    user["institucion"],
                    "BLOQUEO_BORRADO_CRUZADO",
                    f"Bloqueado intento de {user['institucion']} para borrar Trazo #{trazo_id} propiedad de {row['institucion_autora']}.",
                    user["ip_origen"],
                )
                raise HTTPException(
                    status_code=403,
                    detail=f"AISLAMIENTO INSTITUCIONAL: No puedes eliminar escenarios creados por {row['institucion_autora']}.",
                )
            cur.execute("DELETE FROM public.trazos_amenaza_usuario WHERE trazo_id = %s;", (trazo_id,))

    append_audit_event(user["username"], user["rol"], user["institucion"], "ELIMINACION_TRAZO", f"Eliminado Trazo #{trazo_id}.", user["ip_origen"])
    return {"deleted": trazo_id}
