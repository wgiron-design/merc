import io
import json
import os
import re
import subprocess
import tempfile
import uuid
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
import httpx
import pandas as pd
from shapely.geometry import LineString, Point, Polygon, shape
from app.config import OGR2OGR_BIN, OGRINFO_BIN
from app.db import get_conn
from app.models import DrawnShapeRequest, WfsConnectRequest
from app.security import append_audit_event

# Bounding box Guatemala WGS84 (EPSG:4326) y UTM 16N (EPSG:32616)
GT_LON_MIN, GT_LON_MAX = -92.5, -88.0
GT_LAT_MIN, GT_LAT_MAX = 13.5, 18.0
GT_UTM_X_MIN, GT_UTM_X_MAX = 50000.0, 750000.0
GT_UTM_Y_MIN, GT_UTM_Y_MAX = 1350000.0, 2200000.0


def _gdal_env() -> Dict[str, str]:
    env = os.environ.copy()
    for p in (
        r"C:\Program Files\PostgreSQL\18\share\contrib\postgis-3.6\proj",
        r"C:\Program Files\PostgreSQL\18\share\contrib\postgis-3.5\proj",
    ):
        if os.path.isdir(p):
            env["PROJ_DATA"] = p
            env["PROJ_LIB"] = p
            break
    gd = r"C:\Program Files\PostgreSQL\18\gdal-data"
    if os.path.isdir(gd):
        env["GDAL_DATA"] = gd
    return env


def _sample_coord(coords: Any) -> Optional[Tuple[float, float]]:
    if not isinstance(coords, (list, tuple)) or not coords:
        return None
    if isinstance(coords[0], (int, float)) and len(coords) >= 2:
        return float(coords[0]), float(coords[1])
    for item in coords:
        c = _sample_coord(item)
        if c is not None:
            return c
    return None


def _swap_coords_recursive(coords: Any) -> Any:
    if not isinstance(coords, list):
        return coords
    if coords and isinstance(coords[0], (int, float)) and len(coords) >= 2:
        return [coords[1], coords[0], *coords[2:]]
    return [_swap_coords_recursive(c) for c in coords]


def _detect_ogr_srs(src_path: str, fallback_text: str = "") -> Optional[str]:
    if OGRINFO_BIN and os.path.exists(OGRINFO_BIN):
        try:
            proc = subprocess.run(
                [OGRINFO_BIN, "-ro", "-so", "-al", src_path],
                capture_output=True,
                text=True,
                timeout=20,
                env=_gdal_env(),
            )
            txt = (proc.stdout or "") + "\n" + (proc.stderr or "")
            m_epsg = re.findall(r'(?:ID\["EPSG",|AUTHORITY\["EPSG",")(\d+)', txt)
            if m_epsg:
                return f"EPSG:{m_epsg[-1]}"
            if "Layer SRS WKT:" in txt and "(unknown)" not in txt:
                return "WKT_DETECTED"
        except Exception:
            pass
    if fallback_text:
        m = re.search(r"EPSG[:/]+(\d+)", fallback_text, re.IGNORECASE)
        if m:
            return f"EPSG:{m.group(1)}"
    return None


def validate_coordinate_pair(x_raw: Optional[str], y_raw: Optional[str]) -> Dict[str, Any]:
    sx = str(x_raw if x_raw is not None else "").strip()
    sy = str(y_raw if y_raw is not None else "").strip()
    if not sx or not sy or sx.lower() == "null" or sy.lower() == "null":
        return {"valid": False, "motivo": "COORDENADA_NULA_INCOMPLETA", "x_raw": sx, "y_raw": sy}
    try:
        rx = float(sx)
        ry = float(sy)
    except ValueError:
        return {"valid": False, "motivo": "FORMATO_NO_NUMERICO", "x_raw": sx, "y_raw": sy}

    if not (-1e12 < rx < 1e12 and -1e12 < ry < 1e12):
        return {"valid": False, "motivo": "COORDENADA_NO_FINITA", "x_raw": sx, "y_raw": sy}
    if rx == 0.0 and ry == 0.0:
        return {"valid": False, "motivo": "FUERA_RANGO_GUATEMALA_NULL_ISLAND", "x_raw": sx, "y_raw": sy}

    if GT_LON_MIN <= rx <= GT_LON_MAX and GT_LAT_MIN <= ry <= GT_LAT_MAX:
        return {"valid": True, "srid": 4326, "swapped": False, "x": rx, "y": ry, "estado": "DETECTADO_WGS84_OK"}
    if GT_LON_MIN <= ry <= GT_LON_MAX and GT_LAT_MIN <= rx <= GT_LAT_MAX:
        return {"valid": True, "srid": 4326, "swapped": True, "x": ry, "y": rx, "estado": "EJES_INVERTIDOS_LAT_LON_CORREGIDOS"}
    if GT_UTM_X_MIN <= rx <= GT_UTM_X_MAX and GT_UTM_Y_MIN <= ry <= GT_UTM_Y_MAX:
        return {"valid": True, "srid": 32616, "swapped": False, "x": rx, "y": ry, "estado": "DETECTADO_NATIVO_EPSG_32616"}
    return {"valid": False, "motivo": "FUERA_RANGO_GUATEMALA", "x_raw": sx, "y_raw": sy}


def record_quarantine(
    lote_id: str,
    entidad: str,
    fila_origen: int,
    x_raw: Optional[str],
    y_raw: Optional[str],
    motivo: str,
    payload: Optional[Dict[str, Any]] = None,
) -> None:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.cuarentena_importacion (lote_id, entidad, fila_origen, x_recibido, y_recibido, motivo, payload_json)
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb);
                """,
                (lote_id, entidad, fila_origen, x_raw, y_raw, motivo, json.dumps(payload or {})),
            )


def create_drawn_shape(req: DrawnShapeRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    coords = req.coordinates
    if req.modo_dibujo == "coord":
        if len(coords) < 1 or len(coords[0]) < 2:
            raise ValueError("Coordenada puntual inválida")
        geom_shp = Point(coords[0][0], coords[0][1])
    elif req.modo_dibujo == "line":
        if len(coords) < 2:
            raise ValueError("La línea/falla requiere al menos 2 vértices")
        geom_shp = LineString([(c[0], c[1]) for c in coords])
    else:
        if len(coords) < 3:
            raise ValueError("El polígono requiere al menos 3 vértices")
        ring = [(c[0], c[1]) for c in coords]
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        geom_shp = Polygon(ring)
        if not geom_shp.is_simple:
            raise ValueError("ST_IsSimple = FALSE: Polígono auto-intersectado rechazado")

    geojson_str = json.dumps(geom_shp.__geo_interface__)
    estado_aprob = "VIGENTE" if (user["rol"] == "admin" or req.persistencia == "TEMPORAL") else "PROPUESTA"
    sesion_id = user.get("sesion_id") if req.persistencia == "TEMPORAL" else None
    buf_m = float(req.buffer_m)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                WITH src AS (
                    SELECT ST_MakeValid(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%s), %s), 32616)) AS g
                )
                INSERT INTO public.trazos_amenaza_usuario (
                    nombre, modo_dibujo, tipo_amenaza, nivel_severidad, buffer_m,
                    persistencia, estado_aprobacion, institucion_autora, creado_por,
                    sesion_id, crs_origen, fuente_detalle,
                    geom_origen, geom_analisis
                )
                SELECT
                    %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    src.g,
                    CASE
                        WHEN GeometryType(src.g) IN ('POINT', 'MULTIPOINT', 'LINESTRING', 'MULTILINESTRING')
                            THEN ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Buffer(src.g, GREATEST(50.0, %s))), 3))::geometry(MultiPolygon, 32616)
                        WHEN %s > 0
                            THEN ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Buffer(src.g, %s)), 3))::geometry(MultiPolygon, 32616)
                        ELSE
                            ST_Multi(ST_CollectionExtract(ST_MakeValid(src.g), 3))::geometry(MultiPolygon, 32616)
                    END
                FROM src
                RETURNING trazo_id, nombre, modo_dibujo, tipo_amenaza, nivel_severidad,
                          buffer_m, persistencia, estado_aprobacion, institucion_autora,
                          creado_por, crs_origen, fuente_detalle;
                """,
                (
                    geojson_str,
                    req.coord_srid,
                    req.nombre,
                    req.modo_dibujo,
                    req.tipo_amenaza,
                    req.nivel_severidad,
                    buf_m,
                    req.persistencia,
                    estado_aprob,
                    user["institucion"],
                    user["username"],
                    sesion_id,
                    f"EPSG:{req.coord_srid}",
                    f"Dibujo SIG ({req.modo_dibujo})",
                    buf_m,
                    buf_m,
                    buf_m,
                ),
            )
            row = cur.fetchone()

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        "TRAZO_AMENAZA_CREADO",
        f"Trazo #{row['trazo_id']} ({row['modo_dibujo']} · {row['tipo_amenaza']} · {row['persistencia']} · {row['estado_aprobacion']})",
        user.get("ip_origen", "127.0.0.1"),
    )
    return row


def _ingest_ogr_datasource_to_postgis(
    ogr_src: str,
    modo_dibujo: str,
    nombre: str,
    tipo_amenaza: str,
    nivel_severidad: str,
    persistencia: str,
    buffer_m: float,
    clip_to_muns: bool,
    cod_muns: List[str],
    fuente_detalle: str,
    user: Dict[str, Any],
    fallback_crs_hint: str = "",
) -> Dict[str, Any]:
    if not OGR2OGR_BIN or not os.path.exists(OGR2OGR_BIN):
        raise FileNotFoundError(f"No se encontró ogr2ogr en {OGR2OGR_BIN}")

    env = _gdal_env()
    detected_srs = _detect_ogr_srs(ogr_src, fallback_crs_hint)
    crs_label = detected_srs or "EPSG:4326 (Inferido)"

    with tempfile.TemporaryDirectory() as tmpd:
        out_32616 = os.path.join(tmpd, "out_32616.geojson")
        cmd = [OGR2OGR_BIN, "-f", "GeoJSON", "-lco", "RFC7946=NO", "-t_srs", "EPSG:32616"]
        if detected_srs and detected_srs != "WKT_DETECTED":
            cmd.extend(["-s_srs", detected_srs])
        cmd.extend([out_32616, ogr_src])

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45, env=env)
        geojson_obj: Optional[Dict[str, Any]] = None
        if proc.returncode == 0 and os.path.exists(out_32616):
            with open(out_32616, "r", encoding="utf-8") as gf:
                geojson_obj = json.load(gf)

        features = (geojson_obj or {}).get("features", [])
        # Verify UTM 16N coordinate sanity; if missing CRS or WFS swapped Lat/Lon, recover via raw GeoJSON
        needs_raw_recovery = False
        if not features:
            needs_raw_recovery = True
        else:
            pt0 = _sample_coord((features[0].get("geometry") or {}).get("coordinates"))
            if pt0 is None or not (GT_UTM_X_MIN <= pt0[0] <= GT_UTM_X_MAX and GT_UTM_Y_MIN <= pt0[1] <= GT_UTM_Y_MAX):
                needs_raw_recovery = True

        srid_for_sql = 32616
        if needs_raw_recovery:
            out_raw = os.path.join(tmpd, "out_raw.geojson")
            proc_raw = subprocess.run(
                [OGR2OGR_BIN, "-f", "GeoJSON", "-lco", "RFC7946=NO", out_raw, ogr_src],
                capture_output=True,
                text=True,
                timeout=45,
                env=env,
            )
            if proc_raw.returncode == 0 and os.path.exists(out_raw):
                with open(out_raw, "r", encoding="utf-8") as rf:
                    raw_obj = json.load(rf)
                raw_feats = raw_obj.get("features", [])
                if raw_feats:
                    pt_raw = _sample_coord((raw_feats[0].get("geometry") or {}).get("coordinates"))
                    if pt_raw is not None:
                        chk = validate_coordinate_pair(str(pt_raw[0]), str(pt_raw[1]))
                        if chk["valid"]:
                            srid_for_sql = int(chk["srid"])
                            crs_label = f"EPSG:{srid_for_sql}" + (" (Lat/Lon corregido)" if chk.get("swapped") else " (Inferido)")
                            if chk.get("swapped"):
                                for f in raw_feats:
                                    g = f.get("geometry")
                                    if g and "coordinates" in g:
                                        g["coordinates"] = _swap_coords_recursive(g["coordinates"])
                            features = raw_feats
            elif proc.returncode != 0:
                raise ValueError(f"Error ogr2ogr leyendo capa: {proc.stderr or proc.stdout}")

    valid_geom_strs: List[str] = []
    quarantined = 0
    lote_id = f"GIS-{uuid.uuid4().hex[:8].upper()}"
    for idx, feat in enumerate(features[:500], 1):
        geom_dict = feat.get("geometry")
        if not geom_dict:
            quarantined += 1
            record_quarantine(lote_id, "AMENAZAS", idx, None, None, "GEOMETRIA_NULA", {"fuente": fuente_detalle})
            continue
        valid_geom_strs.append(json.dumps(geom_dict))

    if not valid_geom_strs:
        raise ValueError("La fuente espacial no contiene geometrías válidas en rango de Guatemala.")

    estado_aprob = "VIGENTE" if (user["rol"] == "admin" or persistencia == "TEMPORAL") else "PROPUESTA"
    sesion_id = user.get("sesion_id") if persistencia == "TEMPORAL" else None
    buf_m = float(buffer_m)
    muns_clean = [m for m in cod_muns if m] or ["1607", "1909"]

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                WITH raw_geoms AS (
                    SELECT ST_MakeValid(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(g_txt), %s), 32616)) AS g
                    FROM UNNEST(%s::text[]) AS t(g_txt)
                ),
                normalized_geoms AS (
                    SELECT
                        CASE
                            WHEN GeometryType(g) IN ('POINT', 'MULTIPOINT', 'LINESTRING', 'MULTILINESTRING')
                                THEN ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Buffer(g, GREATEST(50.0, %s))), 3))
                            WHEN %s > 0
                                THEN ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Buffer(g, %s)), 3))
                            ELSE
                                ST_Multi(ST_CollectionExtract(ST_MakeValid(g), 3))
                        END AS g_poly,
                        g AS g_raw
                    FROM raw_geoms
                    WHERE g IS NOT NULL AND NOT ST_IsEmpty(g)
                ),
                unioned AS (
                    SELECT
                        ST_CollectionExtract(ST_MakeValid(ST_Union(g_raw)), 1) AS pt_u,
                        ST_MakeValid(ST_Union(g_raw)) AS raw_u,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Union(g_poly)), 3)) AS poly_u
                    FROM normalized_geoms
                ),
                mun_scope AS (
                    SELECT ST_Buffer(ST_Union(geom), 2500.0) AS scope_geom
                    FROM public.territorio_municipios
                    WHERE cod_mun = ANY(%s)
                ),
                clipped AS (
                    SELECT
                        u.raw_u AS geom_origen,
                        CASE
                            WHEN %s AND ms.scope_geom IS NOT NULL THEN
                                ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Intersection(u.poly_u, ms.scope_geom)), 3))
                            ELSE u.poly_u
                        END AS geom_final
                    FROM unioned u
                    CROSS JOIN mun_scope ms
                )
                SELECT
                    geom_origen IS NOT NULL AS has_orig,
                    geom_final IS NOT NULL AND NOT ST_IsEmpty(geom_final) AS has_final,
                    ST_AsEWKT(geom_origen) AS orig_ewkt,
                    ST_AsEWKT(geom_final) AS final_ewkt
                FROM clipped;
                """,
                (srid_for_sql, valid_geom_strs, buf_m, buf_m, buf_m, muns_clean, clip_to_muns),
            )
            chk_res = cur.fetchone()
            if not chk_res or not chk_res["has_final"]:
                raise ValueError(
                    "Ninguna geometría de la capa intersecta los municipios activos. Desmarca 'Recortar al ámbito municipal' o amplía el ámbito."
                )

            cur.execute(
                """
                INSERT INTO public.trazos_amenaza_usuario (
                    nombre, modo_dibujo, tipo_amenaza, nivel_severidad, buffer_m,
                    persistencia, estado_aprobacion, institucion_autora, creado_por,
                    sesion_id, crs_origen, fuente_detalle,
                    geom_origen, geom_analisis
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    ST_GeomFromEWKT(%s),
                    ST_Multi(ST_GeomFromEWKT(%s))::geometry(MultiPolygon, 32616)
                )
                RETURNING trazo_id, nombre, modo_dibujo, tipo_amenaza, nivel_severidad,
                          buffer_m, persistencia, estado_aprobacion, institucion_autora,
                          creado_por, crs_origen, fuente_detalle;
                """,
                (
                    nombre[:120],
                    modo_dibujo,
                    tipo_amenaza,
                    nivel_severidad,
                    buf_m,
                    persistencia,
                    estado_aprob,
                    user["institucion"],
                    user["username"],
                    sesion_id,
                    crs_label[:60],
                    fuente_detalle[:300],
                    chk_res["orig_ewkt"],
                    chk_res["final_ewkt"],
                ),
            )
            saved = cur.fetchone()

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        f"INGESTA_{modo_dibujo.upper()}_32616",
        f"Trazo #{saved['trazo_id']} ({saved['nombre']}) CRS {crs_label} -> EPSG:32616 · features={len(valid_geom_strs)} · {persistencia}",
        user.get("ip_origen", "127.0.0.1"),
    )
    return {
        "shape": saved,
        "features_importados": len(valid_geom_strs),
        "cuarentena": quarantined,
        "crs_origen": crs_label,
        "crs_destino": "EPSG:32616",
    }


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _build_wfs_url(raw_url: str, extra_params: Dict[str, str], drop_keys: Tuple[str, ...] = ()) -> str:
    parsed = urlparse(raw_url.strip())
    pairs = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() not in drop_keys]
    existing_lower = {k.lower() for k, _ in pairs}
    for k, v in extra_params.items():
        if k.lower() in drop_keys:
            continue
        pairs = [(pk, pv) for pk, pv in pairs if pk.lower() != k.lower()]
        pairs.append((k, v))
    _ = existing_lower
    return urlunparse(parsed._replace(query=urlencode(pairs)))


def explore_wfs_capabilities(connection_url: str) -> Dict[str, Any]:
    parsed = urlparse(connection_url.strip())
    qs = {k.lower(): v for k, v in parse_qsl(parsed.query, keep_blank_values=True)}
    preselected = qs.get("typename") or qs.get("typenames") or None

    cap_url = _build_wfs_url(
        connection_url,
        {"service": "WFS", "request": "GetCapabilities"},
        drop_keys=("typename", "typenames", "outputformat", "srsname", "bbox", "maxfeatures", "count", "cql_filter"),
    )
    layers: List[Dict[str, Optional[str]]] = []
    try:
        resp = httpx.get(cap_url, timeout=15.0, follow_redirects=True)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        for elem in root.iter():
            if _strip_ns(elem.tag) == "FeatureType":
                name = None
                title = None
                crs = None
                for child in elem:
                    cname = _strip_ns(child.tag)
                    txt = (child.text or "").strip()
                    if cname == "Name" and txt:
                        name = txt
                    elif cname == "Title" and txt:
                        title = txt
                    elif cname in ("DefaultCRS", "DefaultSRS", "SRS") and txt and not crs:
                        crs = txt
                if name:
                    layers.append({"name": name, "title": title or name, "default_crs": crs})
    except Exception as exc:
        if preselected:
            return {"preselected_type": preselected, "layers": [{"name": preselected, "title": preselected, "default_crs": qs.get("srsname")}], "warning": str(exc)}
        # Fallback with ogrinfo WFS driver
        if OGRINFO_BIN and os.path.exists(OGRINFO_BIN):
            try:
                base_wfs = _build_wfs_url(connection_url, {}, drop_keys=("request", "typename", "typenames", "outputformat"))
                proc = subprocess.run([OGRINFO_BIN, "-ro", "-q", f"WFS:{base_wfs}"], capture_output=True, text=True, timeout=20, env=_gdal_env())
                for line in (proc.stdout or "").splitlines():
                    m = re.match(r"^\d+:\s+(\S+)", line.strip())
                    if m:
                        layers.append({"name": m.group(1), "title": m.group(1), "default_crs": None})
            except Exception:
                pass
        if not layers:
            raise ValueError(f"No se pudo leer GetCapabilities del WFS ({exc}). Verifica la URL o ingresa una URL directa GetFeature.") from exc

    return {"preselected_type": preselected, "layers": layers}


def connect_wfs_layer(req: WfsConnectRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    parsed = urlparse(req.connection_url.strip())
    qs = {k.lower(): v for k, v in parse_qsl(parsed.query, keep_blank_values=True)}
    req_type_in_url = (qs.get("request") or "").lower()
    type_name = req.type_name or qs.get("typename") or qs.get("typenames")

    if req_type_in_url == "getfeature" and not req.type_name:
        fetch_url = req.connection_url.strip()
    else:
        if not type_name:
            caps = explore_wfs_capabilities(req.connection_url)
            if caps["layers"]:
                type_name = caps["layers"][0]["name"]
            else:
                raise ValueError("Especifica la capa WFS (typeName) o usa 'Explorar Capas' primero.")
        ver = qs.get("version") or "2.0.0"
        tp_key = "typeNames" if ver.startswith("2") else "typeName"
        fetch_url = _build_wfs_url(
            req.connection_url,
            {
                "service": "WFS",
                "version": ver,
                "request": "GetFeature",
                tp_key: type_name,
            },
            drop_keys=("typename", "typenames"),
        )

    with tempfile.TemporaryDirectory() as tmpd:
        # Try GeoJSON first if outputFormat isn't already fixed, then fallback to default GML/URL
        candidate_urls = []
        if "outputformat=" not in fetch_url.lower():
            candidate_urls.append(_build_wfs_url(fetch_url, {"outputFormat": "application/json"}))
        candidate_urls.append(fetch_url)

        downloaded_path = None
        last_err = ""
        fallback_hint = fetch_url
        for idx, c_url in enumerate(candidate_urls):
            try:
                resp = httpx.get(c_url, timeout=30.0, follow_redirects=True)
                resp.raise_for_status()
                ct = (resp.headers.get("content-type") or "").lower()
                raw_txt = resp.text[:400].lstrip()
                if "exceptionreport" in raw_txt.lower() or "<ows:exception" in raw_txt.lower():
                    last_err = raw_txt[:220]
                    continue
                is_json = "json" in ct or raw_txt.startswith("{")
                ext = ".geojson" if is_json else ".gml"
                p = os.path.join(tmpd, f"wfs_{idx}{ext}")
                with open(p, "wb") as f:
                    f.write(resp.content)
                downloaded_path = p
                fallback_hint = raw_txt + " " + c_url
                break
            except Exception as exc:
                last_err = str(exc)

        if not downloaded_path:
            # Final attempt using GDAL WFS driver directly
            ogr_src = f"WFS:{req.connection_url.strip()}"
            if type_name:
                # Re-point to base URL for GDAL WFS driver
                base_wfs = _build_wfs_url(req.connection_url, {"service": "WFS"}, drop_keys=("request", "typename", "typenames", "outputformat"))
                ogr_src = f"WFS:{base_wfs}"
            try:
                return _ingest_ogr_datasource_to_postgis(
                    ogr_src=ogr_src,
                    modo_dibujo="wfs",
                    nombre=req.nombre,
                    tipo_amenaza=req.tipo_amenaza,
                    nivel_severidad=req.nivel_severidad,
                    persistencia=req.persistencia,
                    buffer_m=req.buffer_m,
                    clip_to_muns=req.clip_to_muns,
                    cod_muns=req.cod_muns,
                    fuente_detalle=f"WFS:{type_name or req.connection_url}",
                    user=user,
                    fallback_crs_hint=req.connection_url,
                )
            except Exception as gdal_exc:
                raise ValueError(f"No se pudo conectar/descargar el servicio WFS ({last_err or gdal_exc}).") from gdal_exc

        return _ingest_ogr_datasource_to_postgis(
            ogr_src=downloaded_path,
            modo_dibujo="wfs",
            nombre=req.nombre,
            tipo_amenaza=req.tipo_amenaza,
            nivel_severidad=req.nivel_severidad,
            persistencia=req.persistencia,
            buffer_m=req.buffer_m,
            clip_to_muns=req.clip_to_muns,
            cod_muns=req.cod_muns,
            fuente_detalle=f"WFS:{type_name or fetch_url}",
            user=user,
            fallback_crs_hint=fallback_hint,
        )


def upload_shapefile_unified(
    files_data: List[Tuple[str, bytes]],
    nombre: str,
    tipo_amenaza: str,
    nivel_severidad: str,
    persistencia: str,
    buffer_m: float,
    clip_to_muns: bool,
    cod_muns: List[str],
    user: Dict[str, Any],
) -> Dict[str, Any]:
    if not files_data:
        raise ValueError("Debes seleccionar al menos un archivo (.zip Shapefile, .shp+.shx+.dbf+.prj, .gpkg o .geojson).")

    with tempfile.TemporaryDirectory() as tmpd:
        saved_paths: List[str] = []
        prj_text = ""
        for fname, raw_bytes in files_data:
            safe_name = os.path.basename(fname or "capa.bin")
            dst = os.path.join(tmpd, safe_name)
            with open(dst, "wb") as f:
                f.write(raw_bytes)
            saved_paths.append(dst)
            if safe_name.lower().endswith(".prj"):
                prj_text = raw_bytes.decode("utf-8", errors="ignore")

        ogr_src = None
        for ext_pref in (".zip", ".shp", ".gpkg", ".geojson", ".json"):
            match = next((p for p in saved_paths if p.lower().endswith(ext_pref)), None)
            if match:
                ogr_src = f"/vsizip/{match}" if ext_pref == ".zip" else match
                break

        if not ogr_src:
            raise ValueError("Formato no soportado. Usa .zip (Shapefile), archivos .shp/.dbf/.shx/.prj, .gpkg o .geojson.")

        src_names = ", ".join(os.path.basename(p) for p in saved_paths[:5])
        return _ingest_ogr_datasource_to_postgis(
            ogr_src=ogr_src,
            modo_dibujo="shape",
            nombre=nombre,
            tipo_amenaza=tipo_amenaza,
            nivel_severidad=nivel_severidad,
            persistencia=persistencia,
            buffer_m=buffer_m,
            clip_to_muns=clip_to_muns,
            cod_muns=cod_muns,
            fuente_detalle=f"Shape:{src_names}",
            user=user,
            fallback_crs_hint=prj_text,
        )


def process_uploaded_layer(filename: str, content: bytes, entidad: str, user: Dict[str, Any]) -> Dict[str, Any]:
    if entidad.upper() == "RSH2":
        from app.engines.delta_engine import ingest_rsh2_file
        return ingest_rsh2_file(filename, content, "EVT-2026-POL-01", user)

    lote_id = f"LOTE-{uuid.uuid4().hex[:8].upper()}"
    ext = os.path.splitext(filename.lower())[1]
    estado_aprob = "VIGENTE" if user["rol"] == "admin" else "PROPUESTA"

    if ext in (".csv", ".xlsx", ".xls"):
        if ext == ".csv":
            df = pd.read_csv(io.BytesIO(content))
        else:
            df = pd.read_excel(io.BytesIO(content))
        cols_lower = {c.lower(): c for c in df.columns}
        x_col = next((cols_lower[k] for k in ("x", "lon", "lng", "longitud", "este_x", "utm_x") if k in cols_lower), None)
        y_col = next((cols_lower[k] for k in ("y", "lat", "latitud", "norte_y", "utm_y") if k in cols_lower), None)
        if not x_col or not y_col:
            raise ValueError("El archivo tabular debe contener columnas de coordenadas X/Lon e Y/Lat.")

        valid_pts = []
        quarantined = 0
        for idx, rec in df.iterrows():
            vx = None if pd.isna(rec[x_col]) else str(rec[x_col])
            vy = None if pd.isna(rec[y_col]) else str(rec[y_col])
            chk = validate_coordinate_pair(vx, vy)
            if not chk["valid"]:
                quarantined += 1
                record_quarantine(lote_id, entidad, int(idx) + 1, vx, vy, chk["motivo"], {"filename": filename})
            else:
                valid_pts.append(chk)

        inserted = 0
        if valid_pts:
            with get_conn() as conn:
                with conn.cursor() as cur:
                    for i, vp in enumerate(valid_pts[:200], 1):
                        cur.execute(
                            """
                            WITH p AS (
                                SELECT ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), %s), 32616) AS g
                            )
                            INSERT INTO public.trazos_amenaza_usuario (
                                nombre, modo_dibujo, tipo_amenaza, nivel_severidad, buffer_m,
                                persistencia, estado_aprobacion, institucion_autora, creado_por,
                                crs_origen, fuente_detalle,
                                geom_origen, geom_analisis
                            )
                            SELECT %s, 'importado', 'INUNDACION', 'MEDIA', 300.0, 'PERMANENTE', %s, %s, %s,
                                   %s, %s,
                                   p.g, ST_Multi(ST_Buffer(p.g, 300.0))::geometry(MultiPolygon, 32616)
                            FROM p;
                            """,
                            (
                                vp["x"],
                                vp["y"],
                                vp["srid"],
                                f"{filename} #{i}",
                                estado_aprob,
                                user["institucion"],
                                user["username"],
                                f"EPSG:{vp['srid']}",
                                f"Importador Tabular ({filename})",
                            ),
                        )
                        inserted += 1

        append_audit_event(
            user["username"],
            user["rol"],
            user["institucion"],
            "INGESTA_TABULAR_IMPORTER",
            f"Archivo {filename} ({entidad}): válidos={inserted}, cuarentena={quarantined}, estado={estado_aprob}",
            user.get("ip_origen", "127.0.0.1"),
        )
        return {"lote_id": lote_id, "archivo": filename, "validos": inserted, "cuarentena": quarantined, "estado": estado_aprob}

    # Vector formats: .geojson, .json, .gpkg, .zip -> convert via ogr2ogr.exe if needed
    geojson_obj: Optional[Dict[str, Any]] = None
    if ext in (".geojson", ".json"):
        geojson_obj = json.loads(content.decode("utf-8"))
    elif ext in (".gpkg", ".zip"):
        with tempfile.TemporaryDirectory() as tmpd:
            src_path = os.path.join(tmpd, f"upload{ext}")
            out_geojson = os.path.join(tmpd, "converted.geojson")
            with open(src_path, "wb") as f:
                f.write(content)
            ogr_src = f"/vsizip/{src_path}" if ext == ".zip" else src_path
            cmd = [OGR2OGR_BIN, "-f", "GeoJSON", "-lco", "RFC7946=NO", "-t_srs", "EPSG:32616", out_geojson, ogr_src]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25, env=_gdal_env())
            if proc.returncode != 0 or not os.path.exists(out_geojson):
                raise ValueError(f"Error ogr2ogr al convertir {filename}: {proc.stderr or proc.stdout}")
            with open(out_geojson, "r", encoding="utf-8") as gf:
                geojson_obj = json.load(gf)
    else:
        raise ValueError(f"Formato no soportado '{ext}'. Usa .zip (SHP), .gpkg, .geojson, .xlsx o .csv")

    features = geojson_obj.get("features", []) if geojson_obj else []
    srid_in = 32616 if ext in (".gpkg", ".zip") else 4326
    inserted = 0
    quarantined = 0
    with get_conn() as conn:
        with conn.cursor() as cur:
            for idx, feat in enumerate(features[:200], 1):
                geom_dict = feat.get("geometry")
                props = feat.get("properties") or {}
                if not geom_dict:
                    quarantined += 1
                    record_quarantine(lote_id, entidad, idx, None, None, "GEOMETRIA_NULA", {"props": props})
                    continue
                shp = shape(geom_dict)
                if shp.is_empty:
                    quarantined += 1
                    record_quarantine(lote_id, entidad, idx, None, None, "GEOMETRIA_VACIA", {"props": props})
                    continue
                sev_raw = str(props.get("nivel_severidad") or props.get("NIV_RIESGO") or "MEDIA").upper()
                sev = sev_raw if sev_raw in ("ALTA", "MEDIA", "BAJA") else "MEDIA"
                tipo_raw = str(props.get("tipo_amenaza") or props.get("TIPO_FEN") or "INUNDACION").upper()
                tipo = tipo_raw if tipo_raw in ("INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO") else "INUNDACION"
                cur.execute(
                    """
                    WITH g AS (
                        SELECT ST_MakeValid(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%s), %s), 32616)) AS geom
                    )
                    INSERT INTO public.trazos_amenaza_usuario (
                        nombre, modo_dibujo, tipo_amenaza, nivel_severidad, buffer_m,
                        persistencia, estado_aprobacion, institucion_autora, creado_por,
                        crs_origen, fuente_detalle,
                        geom_origen, geom_analisis
                    )
                    SELECT %s, 'importado', %s, %s, 200.0, 'PERMANENTE', %s, %s, %s,
                           %s, %s,
                           g.geom,
                           CASE
                               WHEN GeometryType(g.geom) IN ('POLYGON', 'MULTIPOLYGON')
                                   THEN ST_Multi(ST_CollectionExtract(ST_MakeValid(g.geom), 3))::geometry(MultiPolygon, 32616)
                               ELSE ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Buffer(g.geom, 200.0)), 3))::geometry(MultiPolygon, 32616)
                           END
                    FROM g;
                    """,
                    (
                        json.dumps(geom_dict),
                        srid_in,
                        str(props.get("nombre") or f"{filename} #{idx}")[:120],
                        tipo,
                        sev,
                        estado_aprob,
                        user["institucion"],
                        user["username"],
                        f"EPSG:{srid_in}",
                        f"Importador Vectorial ({filename})",
                    ),
                )
                inserted += 1

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        "INGESTA_ESPACIAL_IMPORTER",
        f"Archivo {filename} ({entidad}): válidos={inserted}, cuarentena={quarantined}, estado={estado_aprob}",
        user.get("ip_origen", "127.0.0.1"),
    )
    return {"lote_id": lote_id, "archivo": filename, "validos": inserted, "cuarentena": quarantined, "estado": estado_aprob}
