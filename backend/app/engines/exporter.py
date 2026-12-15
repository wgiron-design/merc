import csv
import io
import json
import math
import os
import re
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
import openpyxl
from openpyxl.worksheet.datavalidation import DataValidation
import pymupdf
from app.config import DB_DSN, OGR2OGR_BIN, PADRON_VERSION_ID, PII_EXPORT_ROW_LIMIT
from app.db import get_conn
from app.models import format_buffer_seal
from app.security import append_audit_event, format_household_identity, is_minor_protected

_FORMULA_DANGER_RE = re.compile(r"(^\s*[=+\-@|]|^[\t\r\n]|[\r\n]\s*[=+\-@|])")


def sanitize_csv_cell(val: Any) -> str:
    if isinstance(val, (int, float)):
        return str(val)
    s = "" if val is None else str(val)
    if _FORMULA_DANGER_RE.search(s):
        return "'" + s
    return s


def build_forensic_seal(phase_name: str, analysis_req: Any, user: Dict[str, Any], corte_id: str) -> Dict[str, str]:
    rw = analysis_req.weights
    pii_state = (
        f"AUDITADO_OFICIO_{user['pii_session']['oficio']}"
        if user.get("pii_unlocked") and user.get("pii_session")
        else "ENMASCARADO_SIN_INICIALES"
    )
    return {
        "plataforma": "MERC V1.1 · Sala de Situación SIG",
        "fase": phase_name,
        "evento_id": analysis_req.evento_id,
        "corte_id": corte_id or "CORTE-VIVO-ACTUAL",
        "padron_version_id": PADRON_VERSION_ID,
        "municipios": ",".join(analysis_req.cod_muns),
        "crs": "EPSG:32616 (WGS 84 / UTM zone 16N)",
        "buffer_m": format_buffer_seal(analysis_req.buffer_m, getattr(analysis_req, "buffers_by_hazard", None)),
        "pesos": f"A={rw.w_amenaza}/P={rw.w_pobreza}/V={rw.w_vivienda}/C={rw.w_cultivo}/JF={rw.w_jefatura_femenina}/D={rw.w_discapacidad} (x{rw.cooc_factor})",
        "estrato_base": analysis_req.stratum_basis,
        "usuario": f"{user['username']} ({user['rol']} / {user['institucion']})",
        "pii_estado": pii_state,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "aviso_legal": "INSUMO TECNICO PRELIMINAR SUJETO A VALIDACION OFICIAL DE MIDES, MAGA Y CONRED. NO CONSTITUYE ELEGIBILIDAD OFICIAL DEFINITIVA.",
    }


def _check_pii_quota(user: Dict[str, Any], row_count: int) -> None:
    if not user.get("pii_unlocked") or not user.get("pii_session"):
        return
    sess = user["pii_session"]
    new_total = int(sess["filas_descargadas"] or 0) + row_count
    if new_total > PII_EXPORT_ROW_LIMIT:
        raise PermissionError(
            f"Cuota PII alcanzada: máx. {PII_EXPORT_ROW_LIMIT} filas nominales por sesión desbloqueada (solicitadas: {new_total})."
        )
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE public.sesiones_pii_unlock SET filas_descargadas = %s WHERE unlock_id = %s;",
                (new_total, sess["unlock_id"]),
            )


def generate_lpav_csv(rows: List[Dict[str, Any]], seal: Dict[str, str], user: Dict[str, Any], extra_test_cell: str = None) -> bytes:
    _check_pii_quota(user, len(rows))
    buf = io.StringIO()
    buf.write(f"# SELLO FORENSE MERC V1.1 | Evento: {seal['evento_id']} | Corte: {seal['corte_id']} | Padron: {seal['padron_version_id']}\r\n")
    buf.write(f"# CRS: {seal['crs']} | Municipios: {seal['municipios']} | Buffer: {seal['buffer_m']}m | Usuario: {seal['usuario']} | PII: {seal['pii_estado']}\r\n")
    buf.write(f"# AVISO LEGAL: {seal['aviso_legal']}\r\n")

    writer = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    headers = [
        "hogar_id", "cod_mun", "municipio", "ig6_cod_poblado", "ig6_lugar_poblado",
        "titular_rbac", "cui_rbac", "zona", "severidad", "amenazas",
        "estrato_t0", "personas_rsh_personas", "menores_ley_pina", "lpav_score", "observacion_sanitizada",
    ]
    writer.writerow(headers)
    pii_unlocked = bool(user.get("pii_unlocked"))
    for idx, r in enumerate(rows):
        ident = format_household_identity(r, pii_unlocked=pii_unlocked)
        obs = extra_test_cell if (idx == 0 and extra_test_cell is not None) else ""
        writer.writerow([
            sanitize_csv_cell(r["hogar_id"]),
            sanitize_csv_cell(r["cod_mun"]),
            sanitize_csv_cell(r["municipio"]),
            sanitize_csv_cell(r["ig6_cod_poblado"]),
            sanitize_csv_cell(r["ig6_lugar_poblado"]),
            sanitize_csv_cell(ident["titular_visible"]),
            sanitize_csv_cell(ident["cui_visible"]),
            sanitize_csv_cell(r["zona_efectiva"]),
            sanitize_csv_cell(r["severidad_dominante"]),
            sanitize_csv_cell("+".join(r["amenazas"])),
            sanitize_csv_cell(r["estrato_base"]),
            sanitize_csv_cell(r["personas_reales"]),
            sanitize_csv_cell(r["menores_hogar"]),
            sanitize_csv_cell(r["lpav"]),
            sanitize_csv_cell(obs),
        ])
    append_audit_event(user["username"], user["rol"], user["institucion"], "EXPORT_LPAV_CSV", f"{len(rows)} filas · {seal['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def generate_lpav_xlsx(rows: List[Dict[str, Any]], seal: Dict[str, str], user: Dict[str, Any]) -> bytes:
    _check_pii_quota(user, len(rows))
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "LPA_V_RADAR"
    headers = [
        "hogar_id", "cod_mun", "municipio", "ig6_cod_poblado", "ig6_lugar_poblado",
        "titular_rbac", "cui_rbac", "zona", "severidad", "amenazas",
        "estrato_t0", "personas_rsh_personas", "menores_ley_pina", "lpav_score",
    ]
    ws.append(headers)
    pii_unlocked = bool(user.get("pii_unlocked"))
    for r in rows:
        ident = format_household_identity(r, pii_unlocked=pii_unlocked)
        ws.append([
            r["hogar_id"], r["cod_mun"], r["municipio"], r["ig6_cod_poblado"], r["ig6_lugar_poblado"],
            sanitize_csv_cell(ident["titular_visible"]), sanitize_csv_cell(ident["cui_visible"]),
            r["zona_efectiva"], r["severidad_dominante"], "+".join(r["amenazas"]),
            r["estrato_base"], r["personas_reales"], r["menores_hogar"], r["lpav"],
        ])

    ws_seal = wb.create_sheet("Sello_Forense")
    for k, v in seal.items():
        ws_seal.append([k, v])

    out = io.BytesIO()
    wb.save(out)
    append_audit_event(user["username"], user["rol"], user["institucion"], "EXPORT_LPAV_XLSX", f"{len(rows)} filas · {seal['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return out.getvalue()


def generate_boleta_edan(rows: List[Dict[str, Any]], seal: Dict[str, str], user: Dict[str, Any], fmt: str) -> bytes:
    _check_pii_quota(user, len(rows))
    pii_unlocked = bool(user.get("pii_unlocked"))
    headers = [
        "hogar_id", "titular_personas_id", "titular_rsh_id", "cod_mun", "ig6_cod_poblado", "ig6_lugar_poblado",
        "utm16n_x", "utm16n_y", "referencia_titular_rbac", "severidad_radar_previa", "puntaje_lpav_congelado",
        "dano_vivienda_0a3", "dano_ingresos_0a3", "dano_cultivos_activos_0a3", "dano_alimentacion_0a3",
        "observaciones_campo_sired",
    ]

    if fmt == "csv":
        buf = io.StringIO()
        buf.write(f"# BOLETA PRE-CARGADA EDAN/FIDA MERC | {seal['evento_id']} | {seal['corte_id']} | {seal['crs']}\r\n")
        writer = csv.writer(buf, lineterminator="\r\n")
        writer.writerow(headers)
        for r in rows:
            ident = format_household_identity(r, pii_unlocked=pii_unlocked)
            writer.writerow([
                r["hogar_id"], r["titular_personas_id"], r["titular_rsh_id"], r["cod_mun"], r["ig6_cod_poblado"],
                sanitize_csv_cell(r["ig6_lugar_poblado"]), round(float(r["utm16n_x"]), 2), round(float(r["utm16n_y"]), 2),
                sanitize_csv_cell(ident["titular_visible"]), r["severidad_dominante"], r["lpav"],
                "", "", "" if r.get("es_agricola_demo") else "0", "", "",
            ])
        append_audit_event(user["username"], user["rol"], user["institucion"], "EXPORT_BOLETA_EDAN_CSV", f"{len(rows)} boletas · {seal['evento_id']}", user.get("ip_origen", "127.0.0.1"))
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Boleta_EDAN_FIDA"
    ws.append(headers)
    for r in rows:
        ident = format_household_identity(r, pii_unlocked=pii_unlocked)
        ws.append([
            r["hogar_id"], r["titular_personas_id"], r["titular_rsh_id"], r["cod_mun"], r["ig6_cod_poblado"],
            sanitize_csv_cell(r["ig6_lugar_poblado"]), round(float(r["utm16n_x"]), 2), round(float(r["utm16n_y"]), 2),
            sanitize_csv_cell(ident["titular_visible"]), r["severidad_dominante"], r["lpav"],
            None, None, None if r.get("es_agricola_demo") else 0, None, "",
        ])

    max_row = max(2, len(rows) + 1)
    dv = DataValidation(type="list", formula1='"0,1,2,3"', allow_blank=True)
    dv.promptTitle = "Escala EDAN MERC (0..3)"
    dv.prompt = "0=Sin daño, 1=Leve, 2=Moderado, 3=Severo/Pérdida total"
    ws.add_data_validation(dv)
    dv.add(f"L2:O{max_row}")

    ws_seal = wb.create_sheet("Sello_Forense")
    for k, v in seal.items():
        ws_seal.append([k, v])

    out = io.BytesIO()
    wb.save(out)
    append_audit_event(user["username"], user["rol"], user["institucion"], "EXPORT_BOLETA_EDAN_XLSX", f"{len(rows)} boletas · {seal['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return out.getvalue()


def render_mi_comunidad_map_png(
    comunidad_info: Dict[str, Any],
    cartografia: Dict[str, Any],
    ruta_evacuacion: Optional[Dict[str, Any]] = None,
) -> bytes:
    """Renders a high-resolution cartographic map with vector clipping, road graph, highlighted pgr_dijkstra route and legend."""
    w, h = 860, 440
    map_rect = pymupdf.Rect(10, 10, 620, 430)
    leg_rect = pymupdf.Rect(628, 10, 850, 430)

    # Renderizar el mapa vectorial en una pagina temporal 610x420 para recorte vectorial limpio al borde
    mw, mh = map_rect.width, map_rect.height
    doc_map = pymupdf.open()
    mpage = doc_map.new_page(width=mw, height=mh)
    bg_m = mpage.new_shape()
    bg_m.draw_rect(pymupdf.Rect(0, 0, mw, mh))
    bg_m.finish(color=(0.75, 0.82, 0.90), fill=(0.97, 0.985, 1.0), width=1.2)
    bg_m.commit()

    bbox = cartografia.get("bbox_4326") or [-89.42, 14.92, -89.34, 15.00]
    min_lon, min_lat, max_lon, max_lat = [float(v) for v in bbox]
    mid_lat = (min_lat + max_lat) / 2.0
    cos_lat = max(0.2, math.cos(math.radians(mid_lat)))
    span_x = max(1e-5, (max_lon - min_lon) * cos_lat)
    span_y = max(1e-5, (max_lat - min_lat))

    pad = 22
    draw_w = mw - 2 * pad
    draw_h = mh - 2 * pad - 22
    scale = min(draw_w / span_x, draw_h / span_y)
    used_w = span_x * scale
    used_h = span_y * scale
    off_x = pad + (draw_w - used_w) / 2.0
    off_y = pad + (draw_h - used_h) / 2.0 + 10

    def to_pt(lon: float, lat: float) -> pymupdf.Point:
        px = off_x + ((lon - min_lon) * cos_lat) * scale
        py = off_y + (max_lat - lat) * scale
        return pymupdf.Point(px, py)

    def _draw_rings(shape_obj, rings: List[Any], color: Tuple[float, float, float], fill: Optional[Tuple[float, float, float]], width: float = 1.0, fill_opacity: float = 1.0):
        for ring in rings:
            if not ring or len(ring) < 3:
                continue
            pts = [to_pt(c[0], c[1]) for c in ring]
            shape_obj.draw_polyline(pts)
            shape_obj.finish(color=color, fill=fill, width=width, closePath=True, fill_opacity=fill_opacity)

    def _draw_geom_polys(fc: Dict[str, Any], stroke_fn, fill_fn, width: float = 1.2, fill_opacity: float = 0.28):
        sh = mpage.new_shape()
        for feat in (fc or {}).get("features", []):
            geom = feat.get("geometry") or {}
            props = feat.get("properties") or {}
            gtype = geom.get("type")
            coords = geom.get("coordinates") or []
            col = stroke_fn(props)
            fcol = fill_fn(props)
            if gtype == "Polygon":
                _draw_rings(sh, [coords[0]], col, fcol, width=width, fill_opacity=fill_opacity)
            elif gtype == "MultiPolygon":
                for poly in coords:
                    if poly:
                        _draw_rings(sh, [poly[0]], col, fcol, width=width, fill_opacity=fill_opacity)
        sh.commit()

    def _draw_lines(fc: Dict[str, Any], color: Tuple[float, float, float], width: float = 1.0, dashes: Optional[str] = None, filter_fn=None):
        sh = mpage.new_shape()
        for feat in (fc or {}).get("features", []):
            props = feat.get("properties") or {}
            if filter_fn and not filter_fn(props):
                continue
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            coords = geom.get("coordinates") or []
            line_sets = [coords] if gtype == "LineString" else (coords if gtype == "MultiLineString" else [])
            for line in line_sets:
                if len(line) >= 2:
                    sh.draw_polyline([to_pt(c[0], c[1]) for c in line])
        sh.finish(color=color, width=width, dashes=dashes)
        sh.commit()

    # 1. Amenazas locales
    sev_stroke = {"ALTA": (0.88, 0.11, 0.28), "MEDIA": (0.92, 0.35, 0.05), "BAJA": (0.15, 0.39, 0.92)}
    sev_fill = {"ALTA": (0.95, 0.35, 0.45), "MEDIA": (0.98, 0.57, 0.24), "BAJA": (0.38, 0.65, 0.98)}
    _draw_geom_polys(
        cartografia.get("amenazas_locales_fc"),
        lambda p: sev_stroke.get(p.get("nivel_severidad", "MEDIA"), (0.92, 0.35, 0.05)),
        lambda p: sev_fill.get(p.get("nivel_severidad", "MEDIA"), (0.98, 0.57, 0.24)),
        width=1.1,
        fill_opacity=0.22,
    )

    # 2. Poligono de la comunidad
    _draw_geom_polys(
        cartografia.get("comunidad_fc"),
        lambda _: (0.31, 0.27, 0.90),
        lambda _: (0.49, 0.52, 0.97),
        width=2.0,
        fill_opacity=0.16,
    )

    # 3. Grafo vial habilitado y tramos cortados por amenaza ALTA
    grafo_fc = cartografia.get("grafo_vial_fc") or {}
    _draw_lines(grafo_fc, color=(0.58, 0.64, 0.72), width=0.9, filter_fn=lambda p: not p.get("cortado_amenaza"))
    _draw_lines(grafo_fc, color=(0.86, 0.15, 0.15), width=1.6, dashes="[4 3]", filter_fn=lambda p: bool(p.get("cortado_amenaza")))

    # 4. Ruta optima pgr_dijkstra resaltada (halo + linea principal) y caminata off-road
    ruta_fc = cartografia.get("ruta_optima_fc") or {}
    _draw_lines(ruta_fc, color=(0.80, 0.98, 1.0), width=6.0, filter_fn=lambda p: p.get("tipo_tramo") == "RED_VIAL_OPTIMA")
    _draw_lines(ruta_fc, color=(0.01, 0.52, 0.78), width=3.2, filter_fn=lambda p: p.get("tipo_tramo") == "RED_VIAL_OPTIMA")
    _draw_lines(ruta_fc, color=(0.95, 0.62, 0.04), width=2.4, dashes="[5 3]", filter_fn=lambda p: p.get("tipo_tramo") != "RED_VIAL_OPTIMA")

    # 5. Hogares de la comunidad
    sh_pts = mpage.new_shape()
    for feat in (cartografia.get("hogares_comunidad_fc") or {}).get("features", []):
        geom = feat.get("geometry") or {}
        if geom.get("type") == "Point":
            c = geom["coordinates"]
            p = to_pt(c[0], c[1])
            sev = (feat.get("properties") or {}).get("severidad", "SIN_IMPACTO")
            col = sev_stroke.get(sev, (0.39, 0.45, 0.55))
            sh_pts.draw_circle(p, 2.2)
            sh_pts.finish(color=(1, 1, 1), fill=col, width=0.5)
    sh_pts.commit()

    # 6. Red medica y Albergues (apto, riesgo, destino optimo)
    sh_fac = mpage.new_shape()
    for feat in (cartografia.get("red_medica_fc") or {}).get("features", []):
        geom = feat.get("geometry") or {}
        if geom.get("type") == "Point":
            p = to_pt(geom["coordinates"][0], geom["coordinates"][1])
            sh_fac.draw_circle(p, 4.2)
            sh_fac.finish(color=(1, 1, 1), fill=(0.05, 0.58, 0.53), width=1.0)
    for feat in (cartografia.get("albergues_entorno_fc") or {}).get("features", []):
        geom = feat.get("geometry") or {}
        if geom.get("type") == "Point":
            props = feat.get("properties") or {}
            p = to_pt(geom["coordinates"][0], geom["coordinates"][1])
            is_opt = bool(props.get("es_destino_optimo"))
            in_risk = bool(props.get("en_zona_riesgo"))
            if is_opt:
                sh_fac.draw_circle(p, 9.5)
                sh_fac.finish(color=(0.96, 0.62, 0.04), fill=(0.99, 0.94, 0.54), width=2.2, fill_opacity=0.6)
            fill_c = (0.86, 0.15, 0.15) if in_risk else (0.05, 0.58, 0.46)
            sh_fac.draw_circle(p, 6.2 if is_opt else 5.0)
            sh_fac.finish(color=(1, 1, 1), fill=fill_c, width=1.4)
    sh_fac.commit()

    # Titulo interno mapa + barra escala
    com_name = (comunidad_info or {}).get("ig6_lugar_poblado", "Comunidad")
    mpage.insert_text(
        pymupdf.Point(12, 18),
        f"MAPA DE EVACUACION Y GRAFO VIAL: {com_name} [{(comunidad_info or {}).get('ig6_cod_poblado', '')}]",
        fontsize=9.2,
        fontname="hebo",
        color=(0.05, 0.25, 0.45),
    )
    deg_500m = 500.0 / (111320.0 * cos_lat)
    px_500m = max(35.0, min(140.0, deg_500m * cos_lat * scale))
    sh_sc = mpage.new_shape()
    sh_sc.draw_line(pymupdf.Point(14, mh - 18), pymupdf.Point(14 + px_500m, mh - 18))
    sh_sc.draw_line(pymupdf.Point(14, mh - 22), pymupdf.Point(14, mh - 14))
    sh_sc.draw_line(pymupdf.Point(14 + px_500m, mh - 22), pymupdf.Point(14 + px_500m, mh - 14))
    sh_sc.finish(color=(0.1, 0.15, 0.25), width=1.4)
    sh_sc.commit()
    mpage.insert_text(pymupdf.Point(18 + px_500m, mh - 15), "500 m (EPSG:32616)", fontsize=7.5, fontname="helv", color=(0.2, 0.25, 0.35))

    # Componer lienzo final 860x440 con el mapa recortado a la izquierda y Leyenda a la derecha
    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.show_pdf_page(map_rect, doc_map, 0)
    doc_map.close()

    sh_b = page.new_shape()
    sh_b.draw_rect(map_rect)
    sh_b.finish(color=(0.65, 0.74, 0.85), width=1.2)
    sh_b.draw_rect(leg_rect)
    sh_b.finish(color=(0.65, 0.74, 0.85), fill=(0.98, 0.99, 1.0), width=1.2)
    sh_b.commit()

    # Panel derecho: Leyenda cartografica integrada
    page.insert_text(pymupdf.Point(640, 30), "LEYENDA DEL MAPA", fontsize=9.5, fontname="hebo", color=(0.05, 0.25, 0.45))
    com_leg_label = (
        "Poblado INE (Poligono Oficial)"
        if (comunidad_info or {}).get("origen_geometria") == "POBLADOS_INE"
        else "Comunidad (Voronoi/Hull 75m)"
    )
    leg_items = [
        ("poly", (0.31, 0.27, 0.90), com_leg_label),
        ("poly", (0.88, 0.11, 0.28), "Amenaza Severidad ALTA"),
        ("poly", (0.92, 0.35, 0.05), "Amenaza Severidad MEDIA"),
        ("line", (0.58, 0.64, 0.72), "Grafo vial habilitado (caminos)"),
        ("dash", (0.86, 0.15, 0.15), "Paso sin puente cortado (ALTA)"),
        ("line_bold", (0.01, 0.52, 0.78), "Ruta optima pgr_dijkstra"),
        ("dash", (0.95, 0.62, 0.04), "Acceso peatonal off-road 3.5km/h"),
        ("opt", (0.05, 0.58, 0.46), "Albergue destino optimo"),
        ("pt", (0.05, 0.58, 0.46), "Albergue apto (seguro)"),
        ("pt", (0.86, 0.15, 0.15), "Albergue en zona de riesgo"),
        ("pt", (0.05, 0.58, 0.53), "Red medica de apoyo"),
        ("pt_sm", (0.88, 0.11, 0.28), "Hogares RSH (rsh_hogares)"),
    ]
    sh_l = page.new_shape()
    y_l = 52
    for kind, col, label in leg_items:
        if kind == "poly":
            sh_l.draw_rect(pymupdf.Rect(640, y_l - 7, 656, y_l + 3))
            sh_l.finish(color=col, fill=col, fill_opacity=0.28, width=1.1)
        elif kind == "line":
            sh_l.draw_line(pymupdf.Point(640, y_l - 2), pymupdf.Point(656, y_l - 2))
            sh_l.finish(color=col, width=1.4)
        elif kind == "line_bold":
            sh_l.draw_line(pymupdf.Point(640, y_l - 2), pymupdf.Point(656, y_l - 2))
            sh_l.finish(color=col, width=3.2)
        elif kind == "dash":
            sh_l.draw_line(pymupdf.Point(640, y_l - 2), pymupdf.Point(656, y_l - 2))
            sh_l.finish(color=col, width=1.8, dashes="[3 2]")
        elif kind == "opt":
            sh_l.draw_circle(pymupdf.Point(648, y_l - 2), 6.2)
            sh_l.finish(color=(0.96, 0.62, 0.04), fill=(0.99, 0.94, 0.54), width=1.6)
            sh_l.draw_circle(pymupdf.Point(648, y_l - 2), 4.0)
            sh_l.finish(color=(1, 1, 1), fill=col, width=1.0)
        elif kind == "pt":
            sh_l.draw_circle(pymupdf.Point(648, y_l - 2), 4.2)
            sh_l.finish(color=(1, 1, 1), fill=col, width=1.0)
        else:
            sh_l.draw_circle(pymupdf.Point(648, y_l - 2), 2.5)
            sh_l.finish(color=(1, 1, 1), fill=col, width=0.6)
        page.insert_text(pymupdf.Point(663, y_l + 1), label, fontsize=7.6, fontname="helv", color=(0.12, 0.18, 0.28))
        y_l += 25
    sh_l.commit()

    # Resumen ruta al pie de leyenda
    rt_txt = (
        f"Tiempo: {ruta_evacuacion['tiempo_multimodal_min']} min"
        if ruta_evacuacion and ruta_evacuacion.get("tiempo_multimodal_min")
        else "Sin ruta terrestre (Extraccion aerea/acuatica)"
    )
    page.insert_text(pymupdf.Point(640, 385), "RUTA CALCULADA:", fontsize=7.5, fontname="hebo", color=(0.05, 0.25, 0.45))
    page.insert_text(pymupdf.Point(640, 398), rt_txt[:34], fontsize=7.5, fontname="helv", color=(0.15, 0.2, 0.3))
    if ruta_evacuacion and ruta_evacuacion.get("nombre_plantel"):
        page.insert_text(pymupdf.Point(640, 411), f"-> {ruta_evacuacion['nombre_plantel'][:30]}", fontsize=7.2, fontname="helv", color=(0.05, 0.45, 0.38))

    out_bytes = page.get_pixmap(dpi=200).tobytes("png")
    doc.close()
    return out_bytes


def generate_pdf_and_jpg(
    title: str,
    analysis_result: Dict[str, Any],
    seal: Dict[str, str],
    user: Dict[str, Any],
    extra_sections_html: str = "",
    community_map_png: Optional[bytes] = None,
) -> Dict[str, bytes]:
    k = analysis_result["kpis"]
    part_rows = "".join(
        f"<tr><td>{p['label']}</td><td style='text-align:right'>{p['hogares']:,}</td><td style='text-align:right'>{p['personas']:,}</td><td style='text-align:right'>{p['bruto_hogares']:,}</td></tr>"
        for p in analysis_result["exclusive_hazard_partition"]
    )
    pob_rows = "".join(
        f"<tr><td>{p['ig6_cod_poblado']}</td><td>{p['ig6_lugar_poblado']} ({p['municipio']})</td><td style='text-align:right'>{p['hogares']:,}</td><td style='text-align:right'>{p['personas']:,}</td><td style='text-align:right'>{p['traslape_hog']:,}</td></tr>"
        for p in analysis_result["poblados_drilldown"][:10]
    )
    sh = analysis_result["shelters_and_routing"]["resumen"]
    routes_html = "".join(
        f"<li><b>{rt['ig6_lugar_poblado']} [{rt['ig6_cod_poblado']}]:</b> {rt['estado_evacuacion']}"
        + (f" → {rt['ref_albergue']} ({rt['tiempo_multimodal_min']} min)" if rt.get("ref_albergue") else " (Requiere extracción aérea/acuática CONRED)")
        + "</li>"
        for rt in analysis_result["shelters_and_routing"]["rutas_multimodales"][:6]
    )

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)

    if community_map_png:
        top_html = f"""
        <html><body style="font-family: sans-serif; font-size: 9pt; color: #0f172a;">
          <div style="border-top: 5px solid #0284c7; padding-top: 6px; margin-bottom: 8px;">
            <h2 style="margin:0; color:#0369a1;">Plataforma MERC V1.1 · {title}</h2>
            <div style="font-size:7.8pt; color:#475569;">Evento: {seal['evento_id']} | Corte: {seal['corte_id']} | CRS: {seal['crs']} | Ámbito: [{seal['municipios']}]</div>
          </div>
          <table style="width:100%; border-collapse:collapse; border:1px solid #cbd5e1; margin-bottom:6px; font-size:8pt;">
            <tr style="background:#f1f5f9;">
              <th style="padding:4px; border:1px solid #cbd5e1;">Hogares Expuestos</th>
              <th style="padding:4px; border:1px solid #cbd5e1;">Personas</th>
              <th style="padding:4px; border:1px solid #cbd5e1;">Traslape ≥2</th>
              <th style="padding:4px; border:1px solid #cbd5e1;">LPA-V Promedio</th>
              <th style="padding:4px; border:1px solid #cbd5e1;">Capacidad Esfera Ámbito</th>
            </tr>
            <tr>
              <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{k['hogares_unicos']:,}</b> (Núcleo {k['nucleo_hogares']:,} / Buf {k['buffer_hogares']:,})</td>
              <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{k['personas_unicas']:,}</b></td>
              <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{k['traslape_hogares']:,}</b></td>
              <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{k['lpav_promedio']} pts</b></td>
              <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{sh['capacidad_esfera_apta']:,}</b> ({sh['planteles_aptos']} aptos)</td>
            </tr>
          </table>
          {extra_sections_html}
        </body></html>
        """
        bottom_html = f"""
        <html><body style="font-family: sans-serif; font-size: 8.5pt; color: #0f172a;">
          <h4 style="margin:4px 0 3px 0;">1. Cuadratura Multi-Amenaza Mutuamente Excluyente (∑ = 100%)</h4>
          <table style="width:100%; border-collapse:collapse; border:1px solid #cbd5e1; margin-bottom:8px; font-size:8pt;">
            <tr style="background:#e0f2fe;">
              <th align="left" style="padding:3.5px; border:1px solid #cbd5e1;">Categoría</th>
              <th align="right" style="padding:3.5px; border:1px solid #cbd5e1;">Hogares</th>
              <th align="right" style="padding:3.5px; border:1px solid #cbd5e1;">Personas</th>
              <th align="right" style="padding:3.5px; border:1px solid #cbd5e1;">Bruto Fenómeno</th>
            </tr>
            {part_rows}
          </table>
          <h4 style="margin:4px 0 3px 0;">2. Rutas de Evacuación al Albergue</h4>
          <ul style="margin:2px 0 6px 14px; padding:0; font-size:8pt;">{routes_html or "<li>Evaluar traslado a albergue apto más cercano en mapa adjunto.</li>"}</ul>
          <div style="margin-top:8px; padding:6px; background:#f8fafc; border:1px solid #cbd5e1; font-size:7.2pt; color:#334155;">
            <b>Sello Forense:</b> Padrón {seal['padron_version_id']} · Pesos {seal['pesos']} · Estrato {seal['estrato_base']} · Actor {seal['usuario']} · PII {seal['pii_estado']} · UTC {seal['timestamp_utc']}<br/>
            <b>Aviso:</b> {seal['aviso_legal']} Columnas sintéticas marcadas con <b>[Dato Demo]</b>.
          </div>
        </body></html>
        """
        page.insert_htmlbox(pymupdf.Rect(32, 24, 563, 215), top_html)
        page.insert_image(pymupdf.Rect(32, 222, 563, 494), stream=community_map_png)
        page.insert_htmlbox(pymupdf.Rect(32, 504, 563, 816), bottom_html)
    else:
        html = f"""
        <html><body style="font-family: sans-serif; font-size: 9.5pt; color: #0f172a;">
          <div style="border-top: 5px solid #0284c7; padding-top: 8px; margin-bottom: 10px;">
            <h2 style="margin:0; color:#0369a1;">Plataforma MERC V1.1 · {title}</h2>
            <div style="font-size:8pt; color:#475569;">Evento: {seal['evento_id']} | Corte: {seal['corte_id']} | CRS: {seal['crs']} | Ámbito: [{seal['municipios']}]</div>
          </div>

          <table width="100%" cellspacing="0" cellpadding="5" border="1" style="border-collapse:collapse; border-color:#cbd5e1; margin-bottom:10px; font-size:8.5pt;">
            <tr style="background:#f1f5f9;">
              <th>Hogares Únicos (rsh_hogares)</th><th>Personas (rsh_personas)</th><th>Traslape ≥2</th><th>Cultivos [Dato Demo]</th><th>Capacidad Albergues vs Demanda</th><th>Hogares fuera del Municipio</th>
            </tr>
            <tr>
              <td align="center"><b>{k['hogares_unicos']:,}</b> (Núcleo {k['nucleo_hogares']:,} / Buf {k['buffer_hogares']:,})</td>
              <td align="center"><b>{k['personas_unicas']:,}</b></td>
              <td align="center"><b>{k['traslape_hogares']:,}</b> ({k['traslape_personas']:,} p)</td>
              <td align="center"><b>{k['cultivos_ha']:.1f} ha</b> ({k['cultivos_mz']:.1f} mz)</td>
              <td align="center"><b>{sh['capacidad_esfera_apta']:,}</b> / {sh['demanda_evacuacion_personas']:,} (Déficit {sh['deficit_plazas']:,})</td>
              <td align="center"><b>{k['hogares_limitrofes_preservados']:,}</b></td>
            </tr>
          </table>

          <h4 style="margin:6px 0 4px 0;">1. Cuadratura Multi-Amenaza Mutuamente Excluyente (∑ = 100% KPI Único)</h4>
          <table width="100%" cellspacing="0" cellpadding="4" border="1" style="border-collapse:collapse; border-color:#cbd5e1; margin-bottom:10px; font-size:8.5pt;">
            <tr style="background:#e0f2fe;"><th align="left">Categoría</th><th align="right">Hogares</th><th align="right">Personas</th><th align="right">Bruto Fenómeno</th></tr>
            {part_rows}
          </table>

          <h4 style="margin:6px 0 4px 0;">2. Top Comunidades Expuestas (Llave Compuesta ig6_cod_poblado)</h4>
          <table width="100%" cellspacing="0" cellpadding="4" border="1" style="border-collapse:collapse; border-color:#cbd5e1; margin-bottom:10px; font-size:8.5pt;">
            <tr style="background:#e0f2fe;"><th align="left">Código</th><th align="left">Lugar Poblado (Municipio)</th><th align="right">Hogares</th><th align="right">Personas</th><th align="right">Traslape</th></tr>
            {pob_rows}
          </table>

          <h4 style="margin:6px 0 4px 0;">3. Albergues Consolidados ({sh['planteles_aptos']} aptos / {sh['planteles_en_riesgo']} riesgo), Red Médica ({sh['red_medica_count']} sedes) y Rutas pgRouting</h4>
          <ul style="margin:2px 0 8px 16px; padding:0; font-size:8.5pt;">{routes_html or "<li>Sin rutas calculadas para el ámbito seleccionado.</li>"}</ul>

          {extra_sections_html}

          <div style="margin-top:12px; padding:6px; background:#f8fafc; border:1px solid #cbd5e1; font-size:7.5pt; color:#334155;">
            <b>Sello Forense:</b> Padrón {seal['padron_version_id']} · Pesos {seal['pesos']} · Estrato {seal['estrato_base']} · Actor {seal['usuario']} · PII {seal['pii_estado']} · UTC {seal['timestamp_utc']}<br/>
            <b>Aviso:</b> {seal['aviso_legal']} Columnas sintéticas marcadas con <b>[Dato Demo]</b>.
          </div>
        </body></html>
        """
        page.insert_htmlbox(pymupdf.Rect(32, 28, 563, 814), html)

    pdf_bytes = doc.tobytes()
    pix = doc[0].get_pixmap(dpi=300)
    jpg_bytes = pix.tobytes("jpeg")
    doc.close()

    append_audit_event(user["username"], user["rol"], user["institucion"], "EXPORT_REPORTE_PDF_JPG", f"{title} · {seal['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return {"pdf": pdf_bytes, "jpg": jpg_bytes}


def generate_gpkg(cod_muns: List[str], user: Dict[str, Any]) -> bytes:
    if not OGR2OGR_BIN or not os.path.exists(OGR2OGR_BIN):
        raise FileNotFoundError(f"No se encontró ogr2ogr en {OGR2OGR_BIN}")

    muns_sql = ",".join("'" + re.sub(r"[^0-9]", "", m) + "'" for m in cod_muns)
    layers = [
        ("amenazas_zonas", "SELECT amenaza_id, escenario_codigo, cod_mun_ref, tipo_amenaza, nivel_severidad, descripcion, geom_analisis AS geom FROM public.amenazas_escenarios"),
        ("lugares_poblados", f"SELECT id, LPAD(COALESCE(cod_mupio2::text, BTRIM(cod_depto) || BTRIM(cod_mupio)), 4, '0') AS cod_mun, cod_lug_po, nombre, categoria, viviendas, hogares, ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3)) AS geom FROM public.poblados_ine WHERE LPAD(COALESCE(cod_mupio2::text, BTRIM(cod_depto) || BTRIM(cod_mupio)), 4, '0') IN ({muns_sql}) AND geom IS NOT NULL AND NOT ST_IsEmpty(geom)"),
        ("albergues_semaforo", f"SELECT albergue_id, cod_mun, municipio, nombre_plantel, capacidad_esfera, registros_mineduc_fusionados, geom FROM public.albergues_merc WHERE cod_mun IN ({muns_sql})"),
        ("red_medica_apoyo", f"SELECT salud_id, cod_mun, municipio, servicio, tipo_serv, geom FROM public.red_medica_apoyo WHERE cod_mun IN ({muns_sql})"),
    ]
    if user["rol"] != "visualizador":
        layers.append(
            ("rsh_hogares_lpav", f"SELECT hogar_id, cod_mun, municipio, ig6_cod_poblado, ig6_lugar_poblado, pmt_clas, total_personas, menores_hogar, tiene_bono_social, rai_vivienda_demo, geom FROM public.vw_geoserver_rsh_hogares_sin_pii WHERE cod_mun IN ({muns_sql})")
        )

    env = os.environ.copy()
    proj_dir = r"C:\Program Files\PostgreSQL\18\share\contrib\postgis-3.6\proj"
    if os.path.isdir(proj_dir):
        env["PROJ_DATA"] = proj_dir
        env["PROJ_LIB"] = proj_dir
    gdal_dir = r"C:\Program Files\PostgreSQL\18\gdal-data"
    if os.path.isdir(gdal_dir):
        env["GDAL_DATA"] = gdal_dir

    with tempfile.TemporaryDirectory() as tmpd:
        out_gpkg = os.path.join(tmpd, "MERC_RADAR_EPSG32616.gpkg")
        with get_conn() as conn:
            with conn.cursor() as cur:
                for idx, (nln, sql) in enumerate(layers):
                    cur.execute(
                        f"""
                        SELECT jsonb_build_object(
                            'type', 'FeatureCollection',
                            'features', COALESCE(jsonb_agg(ST_AsGeoJSON(q.*)::jsonb), '[]'::jsonb)
                        )::text AS fc
                        FROM ({sql}) q;
                        """
                    )
                    row = cur.fetchone()
                    in_gj = os.path.join(tmpd, f"{nln}.geojson")
                    with open(in_gj, "w", encoding="utf-8") as f:
                        f.write(row["fc"])

                    cmd = [OGR2OGR_BIN, "-f", "GPKG"]
                    if idx > 0:
                        cmd.append("-update")
                    cmd.extend(["-a_srs", "EPSG:32616", "-lco", "GEOMETRY_NAME=geom", "-nln", nln, out_gpkg, in_gj])
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
                    if proc.returncode != 0:
                        raise RuntimeError(f"Error ogr2ogr en capa {nln}: {proc.stderr or proc.stdout}")

        # Inject QGIS layer_styles table via sqlite3
        con_sq = sqlite3.connect(out_gpkg)
        try:
            con_sq.execute(
                """
                CREATE TABLE IF NOT EXISTS layer_styles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    f_table_catalog TEXT,
                    f_table_schema TEXT,
                    f_table_name TEXT,
                    f_geometry_column TEXT,
                    styleName TEXT,
                    styleQML TEXT,
                    styleSLD TEXT,
                    useAsDefault BOOLEAN,
                    description TEXT,
                    owner TEXT,
                    ui TEXT,
                    update_time DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            qml_sample = "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'><qgis version='3.44'><renderer-v2 type='singleSymbol'/></qgis>"
            for nln, _ in layers:
                con_sq.execute(
                    """
                    INSERT INTO layer_styles (f_table_catalog, f_table_schema, f_table_name, f_geometry_column, styleName, styleQML, useAsDefault, description, owner)
                    VALUES ('', '', ?, 'geom', 'MERC_Oficial_32616', ?, 1, 'Simbologia institucional MERC V1.1', 'MERC');
                    """,
                    (nln, qml_sample),
                )
            con_sq.commit()
        finally:
            con_sq.close()

        with open(out_gpkg, "rb") as f:
            gpkg_bytes = f.read()

    append_audit_event(user["username"], user["rol"], user["institucion"], "EXPORT_GPKG_OGR2OGR", f"Exportado .gpkg ({len(layers)} capas EPSG:32616) para [{','.join(cod_muns)}]", user.get("ip_origen", "127.0.0.1"))
    return gpkg_bytes


# ============================================================================
# EXPORTADOR CORTE VERTICAL 2 — FASE 3 BRUJULA (P1): LFHE | NE | COE_MUNICIPAL
# ============================================================================

def _compute_bounds_from_fcs(fcs: List[Dict[str, Any]]) -> List[float]:
    min_x, min_y, max_x, max_y = 180.0, 90.0, -180.0, -90.0
    found = False

    def _walk(c: Any):
        nonlocal min_x, min_y, max_x, max_y, found
        if not isinstance(c, list) or not c:
            return
        if isinstance(c[0], (int, float)) and len(c) >= 2:
            x, y = float(c[0]), float(c[1])
            min_x, max_x = min(min_x, x), max(max_x, x)
            min_y, max_y = min(min_y, y), max(max_y, y)
            found = True
        else:
            for item in c:
                _walk(item)

    for fc in fcs:
        for feat in (fc or {}).get("features", []):
            _walk((feat.get("geometry") or {}).get("coordinates"))
    if not found:
        return [-90.15, 14.05, -89.25, 15.48]
    pad_x = max(0.01, (max_x - min_x) * 0.08)
    pad_y = max(0.01, (max_y - min_y) * 0.08)
    return [min_x - pad_x, min_y - pad_y, max_x + pad_x, max_y + pad_y]


def render_brujula_tactical_map_png(
    map_layers: Dict[str, Any],
    anomalies_only: bool = False,
    show_radar_outline: bool = True,
    show_real_footprint: bool = True,
    banner_title: str = "SUPERPOSICION TACTICA DIRECTA: PRONOSTICO RADAR vs HUELLA REAL",
) -> bytes:
    """Renders high-resolution tactical overlay map (1 WebGL-free vector canvas) for BRUJULA PDF/JPG exports."""
    w, h = 860, 400
    map_rect = pymupdf.Rect(10, 10, 625, 390)
    leg_rect = pymupdf.Rect(632, 10, 850, 390)

    mw, mh = map_rect.width, map_rect.height
    doc_map = pymupdf.open()
    mpage = doc_map.new_page(width=mw, height=mh)
    bg_m = mpage.new_shape()
    bg_m.draw_rect(pymupdf.Rect(0, 0, mw, mh))
    bg_m.finish(color=(0.75, 0.82, 0.90), fill=(0.96, 0.98, 1.0), width=1.2)
    bg_m.commit()

    bbox = _compute_bounds_from_fcs([
        map_layers.get("municipios"),
        map_layers.get("radar_outline"),
        map_layers.get("huella_real"),
    ])
    min_lon, min_lat, max_lon, max_lat = bbox
    mid_lat = (min_lat + max_lat) / 2.0
    cos_lat = max(0.2, math.cos(math.radians(mid_lat)))
    span_x = max(1e-5, (max_lon - min_lon) * cos_lat)
    span_y = max(1e-5, (max_lat - min_lat))

    pad = 22
    draw_w = mw - 2 * pad
    draw_h = mh - 2 * pad - 20
    scale = min(draw_w / span_x, draw_h / span_y)
    off_x = pad + (draw_w - span_x * scale) / 2.0
    off_y = pad + (draw_h - span_y * scale) / 2.0 + 10

    def to_pt(lon: float, lat: float) -> pymupdf.Point:
        return pymupdf.Point(off_x + ((lon - min_lon) * cos_lat) * scale, off_y + (max_lat - lat) * scale)

    def _draw_fc_polys(fc: Optional[Dict[str, Any]], stroke_col, fill_col, width=1.4, fill_op=0.18, dashes=None):
        sh = mpage.new_shape()
        for feat in (fc or {}).get("features", []):
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            coords = geom.get("coordinates") or []
            polys = [coords] if gtype == "Polygon" else (coords if gtype == "MultiPolygon" else [])
            for poly in polys:
                if poly and len(poly[0]) >= 3:
                    sh.draw_polyline([to_pt(c[0], c[1]) for c in poly[0]])
                    sh.finish(color=stroke_col, fill=fill_col, width=width, closePath=True, fill_opacity=fill_op, dashes=dashes)
        sh.commit()

    # 1. Limite municipal
    _draw_fc_polys(map_layers.get("municipios"), (0.39, 0.45, 0.55), (0.85, 0.90, 0.96), width=1.0, fill_op=0.18, dashes="[4 2]")

    # 2. Contorno Pronostico RADAR (T-1)
    if show_radar_outline:
        _draw_fc_polys(map_layers.get("radar_outline"), (0.01, 0.52, 0.78), (0.05, 0.65, 0.91), width=1.8, fill_op=0.07, dashes="[5 3]")

    # 3. Huella Real Evento (T+1)
    if show_real_footprint:
        _draw_fc_polys(map_layers.get("huella_real"), (0.31, 0.27, 0.90), (0.39, 0.40, 0.95), width=2.0, fill_op=0.22)

    # 4. Puntos por cuadrante (vacios si RBAC visualizador)
    quad_colors = {
        "CONFIRMADO": (0.06, 0.72, 0.51),
        "NUEVO_NO_PREVISTO": (0.96, 0.62, 0.04),
        "SUBREGISTRO_CRITICO": (0.88, 0.11, 0.28),
        "PREVISTO_NO_ALCANZADO": (0.45, 0.52, 0.60),
    }
    sh_pts = mpage.new_shape()
    for feat in (map_layers.get("brujula_hogares_points") or {}).get("features", [])[:1500]:
        props = feat.get("properties") or {}
        q = props.get("cuadrante", "CONFIRMADO")
        if anomalies_only and q not in ("SUBREGISTRO_CRITICO", "NUEVO_NO_PREVISTO"):
            continue
        geom = feat.get("geometry") or {}
        if geom.get("type") == "Point":
            c = geom["coordinates"]
            p = to_pt(c[0], c[1])
            col = quad_colors.get(q, (0.31, 0.27, 0.90))
            rad = 2.6 if q in ("SUBREGISTRO_CRITICO", "NUEVO_NO_PREVISTO") else 1.8
            sh_pts.draw_circle(p, rad)
            sh_pts.finish(color=(1, 1, 1), fill=col, width=0.4)
    sh_pts.commit()

    # 5. Albergues
    sh_alb = mpage.new_shape()
    for feat in (map_layers.get("albergues") or {}).get("features", []):
        geom = feat.get("geometry") or {}
        if geom.get("type") == "Point":
            props = feat.get("properties") or {}
            p = to_pt(geom["coordinates"][0], geom["coordinates"][1])
            col = (0.86, 0.15, 0.15) if props.get("en_zona_riesgo") else (0.05, 0.58, 0.46)
            sh_alb.draw_circle(p, 3.8)
            sh_alb.finish(color=(1, 1, 1), fill=col, width=0.9)
    sh_alb.commit()

    mpage.insert_text(pymupdf.Point(12, 18), banner_title[:78], fontsize=8.8, fontname="hebo", color=(0.19, 0.18, 0.50))

    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.show_pdf_page(map_rect, doc_map, 0)
    doc_map.close()

    sh_b = page.new_shape()
    sh_b.draw_rect(map_rect)
    sh_b.finish(color=(0.65, 0.74, 0.85), width=1.2)
    sh_b.draw_rect(leg_rect)
    sh_b.finish(color=(0.65, 0.74, 0.85), fill=(0.98, 0.99, 1.0), width=1.2)
    sh_b.commit()

    page.insert_text(pymupdf.Point(644, 30), "LEYENDA SUPERPOSICION TACTICA", fontsize=8.4, fontname="hebo", color=(0.19, 0.18, 0.50))
    leg_items = [
        ("dash_box", (0.01, 0.52, 0.78), "Contorno Pronostico RADAR (T-1)"),
        ("poly", (0.31, 0.27, 0.90), "Huella Real Evento (T+1)"),
        ("pt", (0.06, 0.72, 0.51), "Q1: Confirmado (RADAR n EDAN)"),
        ("pt", (0.96, 0.62, 0.04), "Q2: Nuevo No Previsto / Sin RSH"),
        ("pt", (0.88, 0.11, 0.28), "Q3: Subregistro Critico (Sin boleta)"),
        ("pt", (0.45, 0.52, 0.60), "Q4: Previsto No Alcanzado (Salvado)"),
        ("pt", (0.05, 0.58, 0.46), "Albergue Apto (Esfera)"),
        ("pt", (0.86, 0.15, 0.15), "Albergue en Huella Real"),
    ]
    sh_l = page.new_shape()
    y_l = 56
    for kind, col, lbl in leg_items:
        if kind == "poly":
            sh_l.draw_rect(pymupdf.Rect(644, y_l - 7, 660, y_l + 3))
            sh_l.finish(color=col, fill=col, fill_opacity=0.25, width=1.2)
        elif kind == "dash_box":
            sh_l.draw_rect(pymupdf.Rect(644, y_l - 7, 660, y_l + 3))
            sh_l.finish(color=col, fill=col, fill_opacity=0.07, width=1.4, dashes="[3 2]")
        else:
            sh_l.draw_circle(pymupdf.Point(652, y_l - 2), 4.0)
            sh_l.finish(color=(1, 1, 1), fill=col, width=0.9)
        page.insert_text(pymupdf.Point(666, y_l + 1), lbl, fontsize=7.3, fontname="helv", color=(0.12, 0.18, 0.28))
        y_l += 26
    sh_l.commit()

    page.insert_text(
        pymupdf.Point(644, 345),
        f"Modo: {'SOLO ANOMALIAS (Q2+Q3)' if anomalies_only else 'LOS 4 CUADRANTES'}\nCRS: EPSG:32616 (UTM 16N)",
        fontsize=7.3,
        fontname="helv",
        color=(0.25, 0.30, 0.40),
    )
    png_bytes = page.get_pixmap(dpi=180).tobytes("png")
    doc.close()
    return png_bytes


def export_brujula_csv_or_xlsx(
    output_kind: str,
    brujula_res: Dict[str, Any],
    seal: Dict[str, str],
    user: Dict[str, Any],
    fmt: str,
    extra_test_cell: Optional[str] = None,
) -> bytes:
    """Exports LFHE, NE or COE_MUNICIPAL to sanitized CSV or multi-sheet XLSX with forensic seal."""
    is_vis = user["rol"] == "visualizador"
    if is_vis and output_kind in ("LFHE", "NE"):
        raise PermissionError("RBAC: El rol 'visualizador' no puede descargar padrones nominales LFHE o Nómina de Emergencia en CSV/XLSX.")

    pii_unlocked = bool(user.get("pii_unlocked"))
    if output_kind == "COE_MUNICIPAL":
        headers = [
            "cod_mun", "municipio", "ig6_cod_poblado", "ig6_lugar_poblado",
            "q1_confirmados", "q2_nuevos", "q3_subregistro_critico", "q4_salvados",
            "sin_linea_base_rsh", "dano_severo_3", "prioridad_critica",
            "ruta_evacuacion", "tiempo_min", "albergue_sugerido", "accion_coe_municipal",
        ]
        rows_data = [
            [
                c["cod_mun"], c["municipio"], c["ig6_cod_poblado"], c["ig6_lugar_poblado"],
                c["q1_confirmados"], c["q2_nuevos"], c["q3_subregistro"], c["q4_salvados"],
                c["sin_rsh"], c["dano_severo"], c["prioridad_critica"],
                c["ruta_estado"], c.get("tiempo_multimodal_min") or "", c.get("ref_albergue") or "",
                c["accion_coe_recomendada"],
            ]
            for c in brujula_res["coe_municipal_card"]["comunidades_prioritarias"]
        ]
        sheet_title = "Tarjeta_COE_Municipal"
    elif output_kind == "NE":
        ne_rows = brujula_res["ne_rows_internal"]
        _check_pii_quota(user, len(ne_rows))
        headers = [
            "hogar_id", "cod_mun", "municipio", "ig6_cod_poblado", "ig6_lugar_poblado",
            "titular_rbac", "cui_rbac", "cuadrante", "metodo_correlacion", "sin_linea_base_rsh",
            "prioridad_lfhe", "lfhe_score", "cobertura_escudo_programas", "estado_escudo",
            "bono_bruto_q", "descuento_mides_desembolsado_q", "bono_neto_sugerido_q", "estado_nomina_emergencia",
        ]
        rows_data = []
        for r in ne_rows:
            ident = format_household_identity(r, pii_unlocked=pii_unlocked)
            tit_v = f"Hogar EDAN #{r['edan_id']} [SIN_LINEA_BASE_RSH]" if r["sin_linea_base_rsh"] else ident["titular_visible"]
            cui_v = "****MENOR**** [LEY PINA]" if is_minor_protected(r.get("titular_cui_anon")) else (r.get("titular_cui_anon") if r["sin_linea_base_rsh"] else ident["cui_visible"])
            esc = r["cobertura_escudo"]
            rows_data.append([
                r["hogar_id"], r["cod_mun"], r["municipio"], r["ig6_cod_poblado"], r["ig6_lugar_poblado"],
                tit_v, cui_v, r["cuadrante"], r["metodo_correlacion"], "SI" if r["sin_linea_base_rsh"] else "NO",
                r["prioridad_lfhe"], r["lfhe_score"], "+".join(esc["programas"]) or "NINGUNA", esc["estado"],
                r["bono_bruto_q"], esc["descuento_mides_q"], r["bono_neto_q"], r["estado_ne"],
            ])
        sheet_title = "Nomina_Emergencia_NE"
    else:
        lfhe_rows = brujula_res["active_rows_internal"]
        _check_pii_quota(user, len(lfhe_rows))
        headers = [
            "hogar_id", "cod_mun", "municipio", "ig6_cod_poblado", "ig6_lugar_poblado",
            "titular_rbac", "cui_rbac", "cuadrante", "metodo_correlacion", "filas_max_intrahogar",
            "sin_linea_base_rsh", "cobertura_escudo", "estado_escudo", "personas_rsh_personas", "menores_ley_pina",
            "viv_cod", "viv_pct", "ing_cod", "ing_pct", "prod_cod", "prod_pct", "alim_cod", "alim_pct",
            "delta_pct", "lpav_congelado", "lfhe_score", "prioridad_lfhe",
        ]
        rows_data = []
        for r in lfhe_rows:
            ident = format_household_identity(r, pii_unlocked=pii_unlocked)
            tit_v = f"Hogar EDAN #{r['edan_id']} [SIN_LINEA_BASE_RSH]" if r["sin_linea_base_rsh"] else ident["titular_visible"]
            cui_v = "****MENOR**** [LEY PINA]" if is_minor_protected(r.get("titular_cui_anon")) else (r.get("titular_cui_anon") if r["sin_linea_base_rsh"] else ident["cui_visible"])
            esc = r["cobertura_escudo"]
            rows_data.append([
                r["hogar_id"], r["cod_mun"], r["municipio"], r["ig6_cod_poblado"], r["ig6_lugar_poblado"],
                tit_v, cui_v, r["cuadrante"], r["metodo_correlacion"], r["filas_intrahogar_consolidadas"],
                "SI" if r["sin_linea_base_rsh"] else "NO", "+".join(esc["programas"]) or "NINGUNA", esc["estado"],
                r["personas_reales"], r["menores_hogar"],
                r["vec_viv"]["cod"], r["vec_viv"]["pct"], r["vec_ing"]["cod"], r["vec_ing"]["pct"],
                r["vec_prod"]["cod"], r["vec_prod"]["pct"], r["vec_alim"]["cod"], r["vec_alim"]["pct"],
                r["delta_pct"], r["lpav_congelado"], r["lfhe_score"], r["prioridad_lfhe"],
            ])
        sheet_title = "LFHE_BRUJULA"

    if fmt == "csv":
        buf = io.StringIO()
        buf.write(f"# SELLO FORENSE MERC V1.1 | Salida: {sheet_title} | Evento: {seal['evento_id']} | Corte: {seal['corte_id']}\r\n")
        buf.write(f"# CRS: {seal['crs']} | Municipios: {seal['municipios']} | Usuario: {seal['usuario']} | PII: {seal['pii_estado']}\r\n")
        buf.write(f"# AVISO LEGAL: {seal['aviso_legal']}\r\n")
        w = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
        out_headers = list(headers) + (["observacion_sanitizada"] if extra_test_cell is not None else [])
        w.writerow(out_headers)
        for idx, row in enumerate(rows_data):
            cells = [sanitize_csv_cell(v) for v in row]
            if extra_test_cell is not None:
                cells.append(sanitize_csv_cell(extra_test_cell if idx == 0 else ""))
            w.writerow(cells)
        append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_BRUJULA_{output_kind}_CSV", f"{len(rows_data)} filas · {seal['evento_id']}", user.get("ip_origen", "127.0.0.1"))
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_title
    ws.append(headers)
    for row in rows_data:
        ws.append([sanitize_csv_cell(v) if isinstance(v, str) else v for v in row])

    ws_kpis = wb.create_sheet("8_KPIs_y_4_Cuadrantes")
    ws_kpis.append(["Num", "Indicador Obligatorio BRUJULA", "Valor", "Hogares", "Detalle"])
    for k in brujula_res["kpis_8"]:
        ws_kpis.append([k["num"], k["label"], k["valor"], k["hogares"], k["sub"]])
    ws_kpis.append([])
    ws_kpis.append(["Cuadrante", "Titulo", "Hogares", "Personas", "Descripcion"])
    for q in brujula_res["quadrants_4"]:
        ws_kpis.append([q["id"], q["title"], q["hogares"], q["personas"], q["desc"]])

    if output_kind == "NE":
        ws_ne = wb.create_sheet("Resumen_Financiero_NE")
        for k_ne, v_ne in brujula_res["nomina_emergencia"]["resumen"].items():
            ws_ne.append([str(k_ne), json.dumps(v_ne) if isinstance(v_ne, dict) else v_ne])

    ws_seal = wb.create_sheet("Sello_Forense")
    for ks, vs in seal.items():
        ws_seal.append([ks, vs])

    out = io.BytesIO()
    wb.save(out)
    append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_BRUJULA_{output_kind}_XLSX", f"{len(rows_data)} filas · {seal['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return out.getvalue()


def generate_brujula_pdf_and_jpg(
    output_kind: str,
    brujula_res: Dict[str, Any],
    map_png: bytes,
    seal: Dict[str, str],
    user: Dict[str, Any],
) -> Dict[str, bytes]:
    titles = {
        "LFHE": "Lista Final de Hogares Elegibles (LFHE) — Fase 3 BRÚJULA (P1)",
        "NE": "Nómina de Emergencia (NE) — Bono de Emergencia y Descuento ESCUDO",
        "COE_MUNICIPAL": "Tarjeta de Acción Rápida para el COE Municipal — Fase 3 BRÚJULA (P1)",
    }
    title = titles.get(output_kind, titles["LFHE"])
    k8 = brujula_res["kpis_8"]
    q4 = brujula_res["quadrants_4"]
    ne_res = brujula_res["nomina_emergencia"]["resumen"]
    coe_rows = brujula_res["coe_municipal_card"]["comunidades_prioritarias"][:10]
    is_vis = user["rol"] == "visualizador"

    kpi_cells = "".join(
        f"<td style='padding:4px; border:1px solid #cbd5e1; text-align:center;'><div style='font-size:7pt; color:#475569;'>{k['num']}. {k['label']}</div><div style='font-size:10pt; font-weight:bold; color:#312e81;'>{k['valor']:,}</div><div style='font-size:6.5pt; color:#64748b;'>{k['sub']}</div></td>"
        for k in k8[:4]
    )
    kpi_cells2 = "".join(
        f"<td style='padding:4px; border:1px solid #cbd5e1; text-align:center;'><div style='font-size:7pt; color:#475569;'>{k['num']}. {k['label']}</div><div style='font-size:10pt; font-weight:bold; color:#312e81;'>{k['valor']:,}</div><div style='font-size:6.5pt; color:#64748b;'>{k['sub']}</div></td>"
        for k in k8[4:8]
    )
    quad_rows = "".join(
        f"<tr><td style='padding:3px; border:1px solid #cbd5e1;'><b>{q['title']}</b></td><td align='right' style='padding:3px; border:1px solid #cbd5e1;'>{q['hogares']:,}</td><td align='right' style='padding:3px; border:1px solid #cbd5e1;'>{q['personas']:,}</td></tr>"
        for q in q4
    )

    if output_kind == "NE":
        middle_html = f"""
        <h4 style="margin:4px 0 3px 0; color:#312e81;">Liquidación Preliminar Nómina de Emergencia (NE) · Descuento Trazable ESCUDO DESEMBOLSADO</h4>
        <table style="width:100%; border-collapse:collapse; font-size:8pt; margin-bottom:6px;">
          <tr style="background:#eef2ff;">
            <th style="padding:4px; border:1px solid #cbd5e1;">Elegibles EDAN</th>
            <th style="padding:4px; border:1px solid #cbd5e1;">Aptos Pago</th>
            <th style="padding:4px; border:1px solid #cbd5e1;">Alta RSH Campo</th>
            <th style="padding:4px; border:1px solid #cbd5e1;">Retenidos &lt;25m</th>
            <th style="padding:4px; border:1px solid #cbd5e1;">Bruto (Q)</th>
            <th style="padding:4px; border:1px solid #cbd5e1;">Desc. ESCUDO</th>
            <th style="padding:4px; border:1px solid #cbd5e1;">Neto a Girar (Q)</th>
          </tr>
          <tr>
            <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{ne_res['hogares_elegibles_edan']:,}</b></td>
            <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{ne_res['aptos_pago']:,}</b></td>
            <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{ne_res['requieren_alta_rsh']:,}</b></td>
            <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{ne_res['retenidos_ambiguos_lt25m']:,}</b></td>
            <td align="right" style="padding:4px; border:1px solid #cbd5e1;">Q {ne_res['monto_bruto_q']:,.2f}</td>
            <td align="right" style="padding:4px; border:1px solid #cbd5e1;">- Q {ne_res['descuento_escudo_desembolsado_q']:,.2f}</td>
            <td align="right" style="padding:4px; border:1px solid #cbd5e1;"><b>Q {ne_res['monto_neto_a_girar_q']:,.2f}</b></td>
          </tr>
        </table>
        """
    else:
        middle_html = ""

    if output_kind == "COE_MUNICIPAL" or is_vis:
        coe_trs = "".join(
            f"<tr><td style='padding:2.5px; border:1px solid #cbd5e1;'>{c['municipio']} · {c['ig6_lugar_poblado']} [{c['ig6_cod_poblado']}]</td><td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>{c['q1_confirmados']}</td><td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>{c['q2_nuevos']}</td><td align='right' style='padding:2.5px; border:1px solid #cbd5e1; color:#be123c;'><b>{c['q3_subregistro']}</b></td><td style='padding:2.5px; border:1px solid #cbd5e1;'>{c['accion_coe_recomendada']}</td></tr>"
            for c in coe_rows[:8]
        )
        detail_table = f"""
        <h4 style="margin:4px 0 3px 0; color:#312e81;">Acciones Prioritarias para el COE Municipal por Lugar Poblado</h4>
        <table style="width:100%; border-collapse:collapse; font-size:7.4pt;">
          <tr style="background:#eef2ff;">
            <th align="left" style="padding:3px; border:1px solid #cbd5e1;">Comunidad</th>
            <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Q1 Conf.</th>
            <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Q2 Nuev.</th>
            <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Q3 Subreg.</th>
            <th align="left" style="padding:3px; border:1px solid #cbd5e1;">Orden Operativa COE</th>
          </tr>
          {coe_trs}
        </table>
        """
    else:
        sample_rows = brujula_res["lfhe_page"]["rows"][:8]
        sample_trs = "".join(
            f"<tr><td style='padding:2.5px; border:1px solid #cbd5e1;'>{r['hogar_id']}</td><td style='padding:2.5px; border:1px solid #cbd5e1;'>{r['titular_visible']}</td><td style='padding:2.5px; border:1px solid #cbd5e1;'>{r['cuadrante']} ({r['metodo_correlacion']})</td><td style='padding:2.5px; border:1px solid #cbd5e1;'>{'+'.join(r['cobertura_escudo']['programas']) or 'SIN'} ({r['cobertura_escudo']['estado']})</td><td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'><b>{r['prioridad_lfhe']} ({r['lfhe_score']})</b></td></tr>"
            for r in sample_rows
        )
        detail_table = f"""
        <h4 style="margin:4px 0 3px 0; color:#312e81;">Muestra Priorizada {output_kind} (RBAC: {seal['pii_estado']})</h4>
        <table style="width:100%; border-collapse:collapse; font-size:7.3pt;">
          <tr style="background:#eef2ff;">
            <th align="left" style="padding:3px; border:1px solid #cbd5e1;">hogar_id</th>
            <th align="left" style="padding:3px; border:1px solid #cbd5e1;">Titular RBAC</th>
            <th align="left" style="padding:3px; border:1px solid #cbd5e1;">Cuadrante · Correlación</th>
            <th align="left" style="padding:3px; border:1px solid #cbd5e1;">cobertura_escudo</th>
            <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Prioridad</th>
          </tr>
          {sample_trs}
        </table>
        """

    top_html = f"""
    <html><body style="font-family: sans-serif; font-size: 8.5pt; color: #0f172a;">
      <div style="border-top: 5px solid #6366f1; padding-top: 6px; margin-bottom: 6px;">
        <h2 style="margin:0; color:#312e81; font-size:12.5pt;">Plataforma MERC V1.1 · {title}</h2>
        <div style="font-size:7.5pt; color:#475569;">Evento: {seal['evento_id']} | Corte: {seal['corte_id']} | CRS: {seal['crs']} | Ámbito: [{seal['municipios']}]</div>
      </div>
      <table style="width:100%; border-collapse:collapse; margin-bottom:5px;">
        <tr>{kpi_cells}</tr>
        <tr>{kpi_cells2}</tr>
      </table>
      {middle_html}
    </body></html>
    """

    bottom_html = f"""
    <html><body style="font-family: sans-serif; font-size: 8pt; color: #0f172a;">
      <h4 style="margin:3px 0; color:#312e81;">Los 4 Cuadrantes Reales (RADAR vs. EDAN/FIDA)</h4>
      <table style="width:100%; border-collapse:collapse; font-size:7.5pt; margin-bottom:6px;">
        <tr style="background:#eef2ff;"><th align="left" style="padding:3px; border:1px solid #cbd5e1;">Cuadrante</th><th align="right" style="padding:3px; border:1px solid #cbd5e1;">Hogares</th><th align="right" style="padding:3px; border:1px solid #cbd5e1;">Personas</th></tr>
        {quad_rows}
      </table>
      {detail_table}
      <div style="margin-top:6px; padding:5px; background:#f8fafc; border:1px solid #cbd5e1; font-size:7pt; color:#334155;">
        <b>Sello Forense:</b> Padrón {seal['padron_version_id']} · Estrato {seal['estrato_base']} · Actor {seal['usuario']} · PII {seal['pii_estado']} · UTC {seal['timestamp_utc']}<br/>
        <b>Aviso Legal:</b> {seal['aviso_legal']}
      </div>
    </body></html>
    """

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    top_end_y = 248 if output_kind == "NE" else 198
    page.insert_htmlbox(pymupdf.Rect(28, 22, 567, top_end_y), top_html)
    page.insert_image(pymupdf.Rect(28, top_end_y + 4, 567, top_end_y + 240), stream=map_png)
    page.insert_htmlbox(pymupdf.Rect(28, top_end_y + 244, 567, 818), bottom_html)

    pdf_bytes = doc.tobytes()
    jpg_bytes = doc[0].get_pixmap(dpi=300).tobytes("jpeg")
    doc.close()

    append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_BRUJULA_{output_kind}_PDF_JPG", f"{title} · {seal['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return {"pdf": pdf_bytes, "jpg": jpg_bytes}


def generate_brujula_gpkg(
    output_kind: str,
    cod_muns: List[str],
    evento_id: str,
    brujula_res: Dict[str, Any],
    user: Dict[str, Any],
) -> bytes:
    """Exports OGC GeoPackage (EPSG:32616) via native ogr2ogr.exe + QGIS layer_styles XML."""
    if not OGR2OGR_BIN or not os.path.exists(OGR2OGR_BIN):
        raise FileNotFoundError(f"No se encontró ogr2ogr en {OGR2OGR_BIN}")

    muns_sql = ",".join("'" + re.sub(r"[^0-9]", "", m) + "'" for m in cod_muns)
    evt_sql = re.sub(r"[^A-Za-z0-9_-]", "", evento_id)

    layers: List[Tuple[str, str]] = [
        ("pronostico_radar_contorno", f"SELECT amenaza_id, tipo_amenaza, nivel_severidad, descripcion, geom_analisis AS geom FROM public.amenazas_escenarios WHERE cod_mun_ref IN ({muns_sql})"),
        ("huella_real_evento", f"SELECT huella_id, evento_id, cod_mun, tipo_amenaza, nivel_severidad, origen, nombre, geom_analisis AS geom FROM public.huellas_evento_real WHERE evento_id = '{evt_sql}' AND cod_mun IN ({muns_sql})"),
        ("coe_comunidades_cuadrantes", f"SELECT cod_mun, ig6_cod_poblado, ig6_lugar_poblado, municipio, total_hogares, total_personas, es_voronoi_lt3, geom FROM public.lugares_poblados_merc WHERE cod_mun IN ({muns_sql})"),
        ("albergues_semaforo", f"SELECT albergue_id, cod_mun, municipio, nombre_plantel, capacidad_esfera, geom FROM public.albergues_merc WHERE cod_mun IN ({muns_sql})"),
    ]

    is_vis = user["rol"] == "visualizador"
    pt_layer_name = {
        "LFHE": "lfhe_hogares_elegibles",
        "NE": "nomina_emergencia_ne",
        "COE_MUNICIPAL": "coe_anomalias_operativas",
    }.get(output_kind, "lfhe_hogares_elegibles")

    env = os.environ.copy()
    for p in (r"C:\Program Files\PostgreSQL\18\share\contrib\postgis-3.6\proj", r"C:\Program Files\PostgreSQL\18\share\contrib\postgis-3.5\proj"):
        if os.path.isdir(p):
            env["PROJ_DATA"] = p
            env["PROJ_LIB"] = p
            break
    if os.path.isdir(r"C:\Program Files\PostgreSQL\18\gdal-data"):
        env["GDAL_DATA"] = r"C:\Program Files\PostgreSQL\18\gdal-data"

    with tempfile.TemporaryDirectory() as tmpd:
        out_gpkg = os.path.join(tmpd, f"MERC_BRUJULA_{output_kind}_EPSG32616.gpkg")
        with get_conn() as conn:
            with conn.cursor() as cur:
                for idx, (nln, sql) in enumerate(layers):
                    cur.execute(
                        f"""
                        SELECT jsonb_build_object(
                            'type', 'FeatureCollection',
                            'features', COALESCE(jsonb_agg(ST_AsGeoJSON(q.*)::jsonb), '[]'::jsonb)
                        )::text AS fc
                        FROM ({sql}) q;
                        """
                    )
                    row = cur.fetchone()
                    in_gj = os.path.join(tmpd, f"{nln}.geojson")
                    with open(in_gj, "w", encoding="utf-8") as f:
                        f.write(row["fc"])
                    cmd = [OGR2OGR_BIN, "-f", "GPKG"]
                    if idx > 0:
                        cmd.append("-update")
                    cmd.extend(["-a_srs", "EPSG:32616", "-lco", "GEOMETRY_NAME=geom", "-nln", nln, out_gpkg, in_gj])
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
                    if proc.returncode != 0:
                        raise RuntimeError(f"Error ogr2ogr en capa {nln}: {proc.stderr or proc.stdout}")

                if not is_vis:
                    pii_unlocked = bool(user.get("pii_unlocked"))
                    pts_src = brujula_res["ne_rows_internal"] if output_kind == "NE" else brujula_res["active_rows_internal"]
                    features = []
                    for r in pts_src[:3000]:
                        ident = format_household_identity(r, pii_unlocked=pii_unlocked)
                        features.append({
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [r["utm16n_x"], r["utm16n_y"]]},
                            "properties": {
                                "hogar_id": r["hogar_id"],
                                "cod_mun": r["cod_mun"],
                                "ig6_lugar_poblado": r["ig6_lugar_poblado"],
                                "titular_rbac": ident["titular_visible"] if not r["sin_linea_base_rsh"] else f"Hogar EDAN #{r['edan_id']} [SIN_LINEA_BASE_RSH]",
                                "cuadrante": r["cuadrante"],
                                "metodo_correlacion": r["metodo_correlacion"],
                                "sin_linea_base_rsh": bool(r["sin_linea_base_rsh"]),
                                "cobertura_escudo": "+".join(r["cobertura_escudo"]["programas"]) or "NINGUNA",
                                "estado_escudo": r["cobertura_escudo"]["estado"],
                                "lfhe_score": r["lfhe_score"],
                                "prioridad_lfhe": r["prioridad_lfhe"],
                                "bono_neto_q": r["bono_neto_q"],
                            },
                        })
                    pt_gj = os.path.join(tmpd, f"{pt_layer_name}.geojson")
                    with open(pt_gj, "w", encoding="utf-8") as f:
                        json.dump({"type": "FeatureCollection", "features": features}, f, ensure_ascii=False)
                    cmd = [OGR2OGR_BIN, "-f", "GPKG", "-update", "-s_srs", "EPSG:32616", "-a_srs", "EPSG:32616", "-lco", "GEOMETRY_NAME=geom", "-nln", pt_layer_name, out_gpkg, pt_gj]
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
                    if proc.returncode != 0:
                        raise RuntimeError(f"Error ogr2ogr en capa {pt_layer_name}: {proc.stderr or proc.stdout}")
                    layers.append((pt_layer_name, ""))

        con_sq = sqlite3.connect(out_gpkg)
        try:
            con_sq.execute(
                """
                CREATE TABLE IF NOT EXISTS layer_styles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    f_table_catalog TEXT,
                    f_table_schema TEXT,
                    f_table_name TEXT,
                    f_geometry_column TEXT,
                    styleName TEXT,
                    styleQML TEXT,
                    styleSLD TEXT,
                    useAsDefault BOOLEAN,
                    description TEXT,
                    owner TEXT,
                    ui TEXT,
                    update_time DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            qml_sample = "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'><qgis version='3.44'><renderer-v2 type='singleSymbol'/></qgis>"
            for nln, _ in layers:
                con_sq.execute(
                    """
                    INSERT INTO layer_styles (f_table_catalog, f_table_schema, f_table_name, f_geometry_column, styleName, styleQML, useAsDefault, description, owner)
                    VALUES ('', '', ?, 'geom', 'MERC_BRUJULA_32616', ?, 1, 'Simbologia oficial BRUJULA P1 (4 Cuadrantes)', 'MERC');
                    """,
                    (nln, qml_sample),
                )
            con_sq.commit()
        finally:
            con_sq.close()

        with open(out_gpkg, "rb") as f:
            gpkg_bytes = f.read()

    append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_BRUJULA_{output_kind}_GPKG", f"Exportado .gpkg ({len(layers)} capas EPSG:32616) para {evento_id}", user.get("ip_origen", "127.0.0.1"))
    return gpkg_bytes


# ============================================================================
# EXPORTADOR CORTE VERTICAL 3 — FASE 2 ESCUDO (P2):
#   1. Boletín y Acta Digital de Activación MERC-PSA
#   2. Nómina Anticipatoria (NA) con listado bloqueado
# ============================================================================


def render_escudo_map_png(
    map_layers: Dict[str, Any],
    na_rows: List[Dict[str, Any]],
    is_visualizador: bool,
    banner_title: str = "ESCUDO P2 · CONVERGENCIA PRONÓSTICO RADAR + CULTIVOS + NÓMINA NA",
) -> bytes:
    """Renders high-resolution vector map PNG (EPSG:4326 display of EPSG:32616 truth) for ESCUDO PDF/JPG."""
    w, h = 860, 390
    map_rect = pymupdf.Rect(10, 10, 625, 380)
    leg_rect = pymupdf.Rect(632, 10, 850, 380)

    mw, mh = map_rect.width, map_rect.height
    doc_map = pymupdf.open()
    mpage = doc_map.new_page(width=mw, height=mh)
    bg_m = mpage.new_shape()
    bg_m.draw_rect(pymupdf.Rect(0, 0, mw, mh))
    bg_m.finish(color=(0.75, 0.82, 0.90), fill=(0.97, 0.985, 1.0), width=1.2)
    bg_m.commit()

    bbox = _compute_bounds_from_fcs([
        map_layers.get("municipios"),
        map_layers.get("buffers"),
        map_layers.get("amenazas"),
    ])
    min_lon, min_lat, max_lon, max_lat = bbox
    mid_lat = (min_lat + max_lat) / 2.0
    cos_lat = max(0.2, math.cos(math.radians(mid_lat)))
    span_x = max(1e-5, (max_lon - min_lon) * cos_lat)
    span_y = max(1e-5, (max_lat - min_lat))

    pad = 22
    draw_w = mw - 2 * pad
    draw_h = mh - 2 * pad - 20
    scale = min(draw_w / span_x, draw_h / span_y)
    off_x = pad + (draw_w - span_x * scale) / 2.0
    off_y = pad + (draw_h - span_y * scale) / 2.0 + 10

    def to_pt(lon: float, lat: float) -> pymupdf.Point:
        return pymupdf.Point(off_x + ((lon - min_lon) * cos_lat) * scale, off_y + (max_lat - lat) * scale)

    def _draw_fc_polys(fc: Optional[Dict[str, Any]], stroke_col, fill_col, width=1.2, fill_op=0.18, dashes=None):
        sh = mpage.new_shape()
        for feat in (fc or {}).get("features", []):
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            coords = geom.get("coordinates") or []
            polys = [coords] if gtype == "Polygon" else (coords if gtype == "MultiPolygon" else [])
            for poly in polys:
                if poly and len(poly[0]) >= 3:
                    sh.draw_polyline([to_pt(c[0], c[1]) for c in poly[0]])
                    sh.finish(color=stroke_col, fill=fill_col, width=width, closePath=True, fill_opacity=fill_op, dashes=dashes)
        sh.commit()

    _draw_fc_polys(map_layers.get("municipios"), (0.39, 0.45, 0.55), (0.88, 0.92, 0.96), width=1.0, fill_op=0.18, dashes="[4 2]")
    _draw_fc_polys(map_layers.get("cultivos"), (0.09, 0.64, 0.29), (0.13, 0.77, 0.37), width=1.0, fill_op=0.28)
    _draw_fc_polys(map_layers.get("buffers"), (0.05, 0.65, 0.91), (0.22, 0.74, 0.97), width=1.3, fill_op=0.14, dashes="[5 3]")
    _draw_fc_polys(map_layers.get("amenazas"), (0.88, 0.11, 0.28), (0.96, 0.25, 0.37), width=1.6, fill_op=0.22)

    if not is_visualizador:
        sh_pts = mpage.new_shape()
        # Use map_layers hogares_points if available (in 4326) to plot prioritized points cleanly
        hp_feats = (map_layers.get("hogares_points") or {}).get("features", [])[:1500]
        gap_ids = {int(r["hogar_id"]) for r in na_rows if r.get("programas_brecha") and not r.get("programas_asignados")}
        cov_ids = {int(r["hogar_id"]) for r in na_rows if r.get("programas_asignados")}
        for feat in hp_feats:
            geom = feat.get("geometry") or {}
            if geom.get("type") != "Point":
                continue
            hid = int((feat.get("properties") or {}).get("hogar_id") or 0)
            p = to_pt(geom["coordinates"][0], geom["coordinates"][1])
            if hid in gap_ids:
                col = (0.88, 0.11, 0.28)
                rad = 2.4
            elif hid in cov_ids:
                col = (0.05, 0.58, 0.53)
                rad = 2.0
            else:
                col = (0.45, 0.52, 0.60)
                rad = 1.6
            sh_pts.draw_circle(p, rad)
            sh_pts.finish(color=(1, 1, 1), fill=col, width=0.3)
        sh_pts.commit()

    sh_alb = mpage.new_shape()
    for feat in (map_layers.get("albergues") or {}).get("features", []):
        geom = feat.get("geometry") or {}
        if geom.get("type") == "Point":
            props = feat.get("properties") or {}
            p = to_pt(geom["coordinates"][0], geom["coordinates"][1])
            col = (0.86, 0.15, 0.15) if props.get("en_zona_riesgo") else (0.05, 0.58, 0.46)
            sh_alb.draw_circle(p, 3.8)
            sh_alb.finish(color=(1, 1, 1), fill=col, width=0.9)
    sh_alb.commit()

    mpage.insert_text(pymupdf.Point(12, 18), banner_title[:78], fontsize=8.8, fontname="hebo", color=(0.57, 0.25, 0.05))

    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.show_pdf_page(map_rect, doc_map, 0)
    doc_map.close()

    sh_b = page.new_shape()
    sh_b.draw_rect(map_rect)
    sh_b.finish(color=(0.71, 0.53, 0.04), width=1.2)
    sh_b.draw_rect(leg_rect)
    sh_b.finish(color=(0.71, 0.53, 0.04), fill=(1.0, 0.99, 0.96), width=1.2)
    sh_b.commit()

    page.insert_text(pymupdf.Point(642, 32), "SIMBOLOGÍA ESCUDO (P2)", fontsize=9.0, fontname="hebo", color=(0.57, 0.25, 0.05))
    items = [
        ((0.88, 0.11, 0.28), "Núcleo Amenaza Pronóstico"),
        ((0.05, 0.65, 0.91), "Buffer Dinámico Convergente"),
        ((0.09, 0.64, 0.29), "Cultivos Demo [ha / mz]"),
        ((0.05, 0.58, 0.53), "Hogar NA Cubierto (MIDES/MAGA/CONRED)" if not is_visualizador else "Hogares Ocultos (RBAC)"),
        ((0.88, 0.11, 0.28), "Hogar Elegible en Brecha"),
        ((0.05, 0.58, 0.46), "Albergue Apto Esfera"),
        ((0.86, 0.15, 0.15), "Albergue en Riesgo"),
    ]
    sh_l = page.new_shape()
    yl = 64
    for col, lbl in items:
        sh_l.draw_circle(pymupdf.Point(649, yl - 3), 4.5)
        sh_l.finish(color=(0.2, 0.2, 0.2), fill=col, width=0.6)
        page.insert_text(pymupdf.Point(660, yl), lbl[:31], fontsize=7.5, fontname="helv", color=(0.12, 0.18, 0.28))
        yl += 28
    sh_l.commit()

    out_png = page.get_pixmap(dpi=200).tobytes("png")
    doc.close()
    return out_png


def export_escudo_csv_or_xlsx(
    output_kind: str,
    escudo_res: Dict[str, Any],
    seal: Dict[str, str],
    user: Dict[str, Any],
    fmt: str,
    acta_firmas: Dict[str, Any],
    narrativa_ia: Optional[str] = None,
    extra_test_cell: Optional[str] = None,
) -> bytes:
    """Exports ESCUDO official CSV (formula-sanitized) or multi-sheet XLSX."""
    evt = escudo_res["evento"]
    trig = escudo_res["trigger_convergente"]
    fin = escudo_res["asignacion_resumen"]
    act = escudo_res["activacion_vigente"]
    et = escudo_res["priorizacion_etica"]["resumen"]
    mk = escudo_res["mirror_radar"]["kpis"]

    lock_badge = f"LISTADO BLOQUEADO ({act.get('folio_hash_bloqueo') or 'INMUTABLE'})" if act.get("listado_bloqueado") else "PRE-NÓMINA EN TRÁMITE (NO BLOQUEADA)"

    if output_kind == "NOMINA_ANTICIPATORIA_NA":
        rows_src: List[Dict[str, Any]] = escudo_res.get("na_filtered_internal") or escudo_res.get("rows_internal") or []
        _check_pii_quota(user, len(rows_src))
        headers = [
            "orden_prioridad", "hogar_id", "cod_mun", "municipio", "ig6_cod_poblado", "ig6_lugar_poblado",
            "titular_rbac", "cui_rbac", "ley_pina_sin_adulto", "personas_reales", "menores_hogar",
            "estrato_t0", "origen_lpav", "lpav_efectivo", "converge_lpav", "puntaje_etico_escudo",
            "criterios_eticos", "programas_elegibles", "programas_asignados", "programas_brecha",
            "monto_asignado_q", "monto_brecha_q", "estado_lote", "listado_bloqueado", "observacion_sanitizada",
        ]
        pii_unlocked = bool(user.get("pii_unlocked"))
        rows_data: List[List[Any]] = []
        for idx, r in enumerate(rows_src):
            ident = format_household_identity(r, pii_unlocked=pii_unlocked)
            obs = extra_test_cell if (idx == 0 and extra_test_cell is not None) else ""
            rows_data.append([
                r["orden_prioridad"],
                r["hogar_id"],
                r["cod_mun"],
                r["municipio"],
                r["ig6_cod_poblado"],
                r["ig6_lugar_poblado"],
                ident["titular_visible"],
                ident["cui_visible"],
                "SI" if (r.get("hogar_sin_adulto_registrado") or is_minor_protected(r.get("titular_cui_anon"))) else "NO",
                r["personas_reales"],
                r["menores_hogar"],
                r["estrato_t0"],
                r["origen_lpav"],
                r["lpav_efectivo"],
                "SI" if r["converge_lpav"] else "NO",
                r["puntaje_etico_escudo"],
                "+".join(r["criterios_eticos"]),
                "+".join(r["programas_elegibles"]) or "NINGUNO",
                "+".join(r["programas_asignados"]) or "SIN_CUPO",
                "+".join(r["programas_brecha"]) or "SIN_BRECHA",
                r["monto_asignado_q"],
                r["monto_brecha_q"],
                r["estado_asignacion"],
                "SI" if act.get("listado_bloqueado") else "NO",
                obs,
            ])
        official_title = "Nómina Anticipatoria (NA) con listado bloqueado"
        sheet_title = "Nomina_Anticipatoria_NA"
    else:
        pob_src = escudo_res["mirror_radar"]["poblados_drilldown"]
        headers = [
            "cod_mun", "municipio", "ig6_cod_poblado", "ig6_lugar_poblado",
            "hogares_expuestos", "personas_expuestas", "traslape_multi_amenaza", "observacion_sanitizada",
        ]
        rows_data = [
            [
                p["cod_mun"], p["municipio"], p["ig6_cod_poblado"], p["ig6_lugar_poblado"],
                p["hogares"], p["personas"], p["traslape_hog"],
                extra_test_cell if (idx == 0 and extra_test_cell is not None) else "",
            ]
            for idx, p in enumerate(pob_src)
        ]
        official_title = "Boletín y Acta Digital de Activación MERC-PSA"
        sheet_title = "Boletin_Acta_Comunidades"

    if fmt == "csv":
        buf = io.StringIO()
        buf.write(f"# {official_title} | Evento: {evt['evento_id']} | Corte RADAR: {evt['corte_id']} | Estado: {act['estado_lote']} | {lock_badge}\r\n")
        buf.write(f"# Trigger ({trig['fuente_oficial']}): {trig['regla_umbral']} | Ventana: {trig['ventana_valor']} {trig['ventana_unidad']}\r\n")
        buf.write(f"# Finanzas ({fin['modo_presupuesto']}): Demanda=Q{fin['demanda_total_q']:.2f} | Cubierto=Q{fin['cubierto_q']:.2f} | Brecha=Q{fin['brecha_financiera_q']:.2f}\r\n")
        buf.write(f"# SELLO FORENSE: {seal['padron_version_id']} | CRS: {seal['crs']} | Usuario: {seal['usuario']} | PII: {seal['pii_estado']}\r\n")
        writer = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
        writer.writerow(headers)
        for row in rows_data:
            writer.writerow([sanitize_csv_cell(v) for v in row])
        append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_ESCUDO_{output_kind}_CSV", f"{len(rows_data)} filas · {evt['evento_id']}", user.get("ip_origen", "127.0.0.1"))
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_title
    ws.append([official_title, f"Estado: {act['estado_lote']}", lock_badge])
    ws.append([])
    ws.append(headers)
    for row in rows_data:
        ws.append([sanitize_csv_cell(v) if isinstance(v, str) else v for v in row])

    ws_fin = wb.create_sheet("Programas_y_Brecha")
    ws_fin.append(["Programa", "Institución", "Monto Q", "Cupo Techo", "Elegibles", "Cubiertos", "En Brecha", "Demanda Q", "Cubierto Q", "Brecha Q"])
    for pb in escudo_res["programas_breakdown"]:
        ws_fin.append([
            pb["nombre"], pb["institucion"], pb["monto_unitario_q"], pb["cupo_techo"],
            pb["hogares_elegibles"], pb["hogares_cubiertos"], pb["hogares_brecha"],
            pb["demanda_q"], pb["cubierto_q"], pb["brecha_q"],
        ])
    ws_fin.append([])
    ws_fin.append(["Hogares Únicos Espejo RADAR", mk["hogares_unicos"], "Cultivos ha/mz", f"{mk['cultivos_ha']} ha / {mk['cultivos_mz']} mz"])
    ws_fin.append(["Pobreza Extrema", et["hogares_pobreza_extrema"], "Niñez Ley PINA", et["hogares_con_ninez"]])
    ws_fin.append(["Jefatura Femenina [Demo]", et["hogares_jefatura_femenina"], "Discapacidad [Demo]", et["hogares_con_discapacidad"]])

    ws_acta = wb.create_sheet("Acta_y_Firmas_MERC_PSA")
    ws_acta.append(["Campo", "Valor Oficial"])
    ws_acta.append(["Título Documento", official_title])
    ws_acta.append(["Trigger Fuente", trig["fuente_oficial"]])
    ws_acta.append(["Trigger Regla", trig["regla_umbral"]])
    ws_acta.append(["Ventana Anticipatoria", f"{trig['ventana_valor']} {trig['ventana_unidad']}"])
    ws_acta.append(["Estado Lote / Bloqueo NA", f"{act['estado_lote']} / {lock_badge}"])
    ws_acta.append(["Representante MIDES", sanitize_csv_cell(acta_firmas.get("firmante_mides", ""))])
    ws_acta.append(["Representante MAGA", sanitize_csv_cell(acta_firmas.get("firmante_maga", ""))])
    ws_acta.append(["Representante CONRED", sanitize_csv_cell(acta_firmas.get("firmante_conred", ""))])
    ws_acta.append(["Observaciones Acta", sanitize_csv_cell(acta_firmas.get("observaciones_acta", ""))])
    if narrativa_ia:
        ws_acta.append(["Síntesis IA Local Ollama (Sin PII)", sanitize_csv_cell(narrativa_ia)])

    ws_seal = wb.create_sheet("Sello_Forense")
    for ks, vs in seal.items():
        ws_seal.append([ks, vs])

    out = io.BytesIO()
    wb.save(out)
    append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_ESCUDO_{output_kind}_XLSX", f"{len(rows_data)} filas · {evt['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return out.getvalue()


def generate_escudo_pdf_and_jpg(
    output_kind: str,
    escudo_res: Dict[str, Any],
    map_png: bytes,
    seal: Dict[str, str],
    user: Dict[str, Any],
    acta_firmas: Dict[str, Any],
    narrativa_ia: Optional[str] = None,
) -> Dict[str, bytes]:
    evt = escudo_res["evento"]
    trig = escudo_res["trigger_convergente"]
    mk = escudo_res["mirror_radar"]["kpis"]
    et = escudo_res["priorizacion_etica"]["resumen"]
    fin = escudo_res["asignacion_resumen"]
    act = escudo_res["activacion_vigente"]
    is_vis = user["rol"] == "visualizador"

    is_na = output_kind == "NOMINA_ANTICIPATORIA_NA"
    title = (
        "Nómina Anticipatoria (NA) con listado bloqueado"
        if is_na
        else "Boletín y Acta Digital de Activación MERC-PSA"
    )
    lock_txt = (
        f"LISTADO BLOQUEADO INMUTABLE ({act.get('folio_hash_bloqueo') or 'SHA256-SELLADO'})"
        if act.get("listado_bloqueado")
        else f"ESTADO OPERATIVO: {act['estado_lote']}"
    )

    prog_trs = "".join(
        f"<tr><td style='padding:3px; border:1px solid #cbd5e1;'><b>{pb['nombre']}</b> ({pb['institucion']})</td>"
        f"<td align='right' style='padding:3px; border:1px solid #cbd5e1;'>Q {pb['monto_unitario_q']:,.0f}</td>"
        f"<td align='right' style='padding:3px; border:1px solid #cbd5e1;'>{pb['hogares_elegibles']:,}</td>"
        f"<td align='right' style='padding:3px; border:1px solid #cbd5e1; color:#0f766e;'><b>{pb['hogares_cubiertos']:,}</b> (Q {pb['cubierto_q']:,.0f})</td>"
        f"<td align='right' style='padding:3px; border:1px solid #cbd5e1; color:#be123c;'><b>{pb['hogares_brecha']:,}</b> (Q {pb['brecha_q']:,.0f})</td></tr>"
        for pb in escudo_res["programas_breakdown"]
    )

    ia_block = ""
    if narrativa_ia:
        safe_ia = narrativa_ia.replace("<", "&lt;").replace(">", "&gt;")
        ia_block = (
            f"<div style='margin:4px 0; padding:5px; background:#fffbeb; border:1px solid #f59e0b; font-size:7.3pt;'>"
            f"<b>Síntesis Analítica IA Local (Ollama · llama3.2:latest · Cero PII):</b> {safe_ia}</div>"
        )

    if is_na and not is_vis:
        sample_rows = escudo_res["na_page"]["rows"][:8]
        na_trs = "".join(
            f"<tr><td style='padding:2.5px; border:1px solid #cbd5e1;'>#{r['orden_prioridad']} · {r['hogar_id']}</td>"
            f"<td style='padding:2.5px; border:1px solid #cbd5e1;'>{r['titular_visible']}</td>"
            f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'><b>{r['puntaje_etico_escudo']}</b> (LPA-V {r['lpav_efectivo']})</td>"
            f"<td style='padding:2.5px; border:1px solid #cbd5e1;'>{' + '.join(r['programas_asignados']) or 'BRECHA'}</td>"
            f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>Q {r['monto_asignado_q']:,.0f} / Brecha Q {r['monto_brecha_q']:,.0f}</td></tr>"
            for r in sample_rows
        )
        detail_html = f"""
        <h4 style="margin:4px 0 2px 0; color:#92400e;">Muestra Priorizada — Nómina Anticipatoria (NA) ({seal['pii_estado']})</h4>
        <table style="width:100%; border-collapse:collapse; font-size:7.2pt;">
          <tr style="background:#fef3c7;">
            <th align="left" style="padding:3px; border:1px solid #cbd5e1;">Orden / hogar_id</th>
            <th align="left" style="padding:3px; border:1px solid #cbd5e1;">Titular RBAC</th>
            <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Puntaje Ético</th>
            <th align="left" style="padding:3px; border:1px solid #cbd5e1;">Programas Acumulados</th>
            <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Asignado / Brecha</th>
          </tr>
          {na_trs}
        </table>
        """
    else:
        pob_trs = "".join(
            f"<tr><td style='padding:2.5px; border:1px solid #cbd5e1;'>{p['municipio']} · {p['ig6_lugar_poblado']} [{p['ig6_cod_poblado']}]</td>"
            f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>{p['hogares']:,}</td>"
            f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>{p['personas']:,}</td>"
            f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>{p['traslape_hog']:,}</td></tr>"
            for p in escudo_res["mirror_radar"]["poblados_drilldown"][:5]
        )
        detail_html = f"""
        <h4 style="margin:4px 0 2px 0; color:#92400e;">Acta Digital de Activación e Identificación Territorial (Espejo RADAR)</h4>
        <table style="width:100%; border-collapse:collapse; font-size:7.2pt; margin-bottom:4px;">
          <tr style="background:#fef3c7;"><th align="left" style="padding:2.5px; border:1px solid #cbd5e1;">Comunidad</th><th align="right" style="padding:2.5px; border:1px solid #cbd5e1;">Hogares</th><th align="right" style="padding:2.5px; border:1px solid #cbd5e1;">Personas</th><th align="right" style="padding:2.5px; border:1px solid #cbd5e1;">Multi-Amenaza</th></tr>
          {pob_trs}
        </table>
        """

    firmas_html = f"""
    <table style="width:100%; border-collapse:collapse; font-size:7.2pt; margin-top:4px;">
      <tr style="background:#fef3c7;">
        <th style="padding:3px; border:1px solid #cbd5e1;">Validación MIDES</th>
        <th style="padding:3px; border:1px solid #cbd5e1;">Validación MAGA</th>
        <th style="padding:3px; border:1px solid #cbd5e1;">Validación CONRED</th>
      </tr>
      <tr>
        <td align="center" style="padding:5px; border:1px solid #cbd5e1;"><b>{acta_firmas.get('firmante_mides', 'MIDES')}</b><br/><span style="color:#64748b;">Firma Digital Institucional</span></td>
        <td align="center" style="padding:5px; border:1px solid #cbd5e1;"><b>{acta_firmas.get('firmante_maga', 'MAGA')}</b><br/><span style="color:#64748b;">Firma Digital Institucional</span></td>
        <td align="center" style="padding:5px; border:1px solid #cbd5e1;"><b>{acta_firmas.get('firmante_conred', 'CONRED')}</b><br/><span style="color:#64748b;">Firma Digital Institucional</span></td>
      </tr>
    </table>
    """

    top_html = f"""
    <html><body style="font-family: sans-serif; font-size: 8.3pt; color: #0f172a;">
      <div style="border-top: 5px solid #f59e0b; padding-top: 5px; margin-bottom: 5px;">
        <h2 style="margin:0; color:#92400e; font-size:12pt;">Plataforma MERC V1.1 · {title}</h2>
        <div style="font-size:7.4pt; color:#475569;">Evento: {evt['evento_id']} | Corte RADAR: {evt['corte_id']} | <b>{lock_txt}</b> | Ámbito: [{seal['municipios']}]</div>
        <div style="font-size:7.3pt; color:#0f172a; margin-top:2px;"><b>Trigger Convergente ({trig['fuente_oficial']}):</b> {trig['regla_umbral']} · Ventana: <b>{trig['ventana_valor']} {trig['ventana_unidad']}</b> · LPA-V >= {trig['umbral_lpav_min']}</div>
      </div>
      <table style="width:100%; border-collapse:collapse; font-size:7.5pt; margin-bottom:4px;">
        <tr style="background:#fef3c7;">
          <th style="padding:3px; border:1px solid #cbd5e1;">Espejo RADAR</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">Cultivos (ha / mz)</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">Ética (PE/Niñez/JF/Disc)</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">Demanda Total Q</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">Cubierto / Brecha Q</th>
        </tr>
        <tr>
          <td align="center" style="padding:3px; border:1px solid #cbd5e1;"><b>{mk['hogares_unicos']:,} hog.</b> / {mk['personas_unicas']:,} p.</td>
          <td align="center" style="padding:3px; border:1px solid #cbd5e1;"><b>{mk['cultivos_ha']:.1f} ha</b> ({mk['cultivos_mz']:.1f} mz)</td>
          <td align="center" style="padding:3px; border:1px solid #cbd5e1;">{et['hogares_pobreza_extrema']:,} / {et['hogares_con_ninez']:,} / {et['hogares_jefatura_femenina']:,} / {et['hogares_con_discapacidad']:,}</td>
          <td align="right" style="padding:3px; border:1px solid #cbd5e1;"><b>Q {fin['demanda_total_q']:,.2f}</b></td>
          <td align="right" style="padding:3px; border:1px solid #cbd5e1;">Q {fin['cubierto_q']:,.2f} / <b style="color:#be123c;">Q {fin['brecha_financiera_q']:,.2f}</b></td>
        </tr>
      </table>
      <table style="width:100%; border-collapse:collapse; font-size:7.3pt;">
        <tr style="background:#f8fafc;">
          <th align="left" style="padding:3px; border:1px solid #cbd5e1;">Programa Acumulable</th>
          <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Unit.</th>
          <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Elegibles</th>
          <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Cubiertos (Q)</th>
          <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Brecha (Q)</th>
        </tr>
        {prog_trs}
      </table>
    </body></html>
    """

    bottom_html = f"""
    <html><body style="font-family: sans-serif; font-size: 7.8pt; color: #0f172a;">
      {ia_block}
      {detail_html}
      {firmas_html}
      <div style="margin-top:5px; padding:4px; background:#f8fafc; border:1px solid #cbd5e1; font-size:6.9pt; color:#334155;">
        <b>Sello Forense:</b> Padrón {seal['padron_version_id']} · CRS {seal['crs']} · Modo {fin['modo_presupuesto']} · Actor {seal['usuario']} · PII {seal['pii_estado']} · UTC {seal['timestamp_utc']}<br/>
        <b>Aviso Legal:</b> {seal['aviso_legal']}
      </div>
    </body></html>
    """

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_htmlbox(pymupdf.Rect(28, 18, 567, 250), top_html)
    page.insert_image(pymupdf.Rect(28, 254, 567, 482), stream=map_png)
    page.insert_htmlbox(pymupdf.Rect(28, 486, 567, 822), bottom_html)

    pdf_bytes = doc.tobytes()
    jpg_bytes = doc[0].get_pixmap(dpi=300).tobytes("jpeg")
    doc.close()

    append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_ESCUDO_{output_kind}_PDF_JPG", f"{title} · {evt['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return {"pdf": pdf_bytes, "jpg": jpg_bytes}


def generate_escudo_gpkg(
    output_kind: str,
    cod_muns: List[str],
    evento_id: str,
    escudo_res: Dict[str, Any],
    user: Dict[str, Any],
) -> bytes:
    """Exports OGC GeoPackage (EPSG:32616) via native ogr2ogr.exe + QGIS layer_styles for ESCUDO P2."""
    if not OGR2OGR_BIN or not os.path.exists(OGR2OGR_BIN):
        raise FileNotFoundError(f"No se encontró ogr2ogr en {OGR2OGR_BIN}")

    muns_sql = ",".join("'" + re.sub(r"[^0-9]", "", m) + "'" for m in cod_muns)
    layers: List[Tuple[str, str]] = [
        ("pronostico_amenazas_radar", "SELECT amenaza_id, tipo_amenaza, nivel_severidad, descripcion, geom_analisis AS geom FROM public.amenazas_escenarios"),
        ("cultivos_expuestos_maga", f"SELECT parcela_id, cod_mun, tipo_cultivo, ROUND((ST_Area(geom)/10000.0)::numeric, 2) AS area_ha, geom FROM public.cultivos_demo WHERE cod_mun IN ({muns_sql})"),
        ("comunidades_espejo_radar", f"SELECT cod_mun, ig6_cod_poblado, ig6_lugar_poblado, municipio, total_hogares, total_personas, es_voronoi_lt3, geom FROM public.lugares_poblados_merc WHERE cod_mun IN ({muns_sql})"),
        ("albergues_esfera_conred", f"SELECT albergue_id, cod_mun, municipio, nombre_plantel, capacidad_esfera, geom FROM public.albergues_merc WHERE cod_mun IN ({muns_sql})"),
    ]

    is_vis = user["rol"] == "visualizador"
    pt_layer = "nomina_anticipatoria_na_hogares"

    env = os.environ.copy()
    for p in (r"C:\Program Files\PostgreSQL\18\share\contrib\postgis-3.6\proj", r"C:\Program Files\PostgreSQL\18\share\contrib\postgis-3.5\proj"):
        if os.path.isdir(p):
            env["PROJ_DATA"] = p
            env["PROJ_LIB"] = p
            break
    if os.path.isdir(r"C:\Program Files\PostgreSQL\18\gdal-data"):
        env["GDAL_DATA"] = r"C:\Program Files\PostgreSQL\18\gdal-data"

    with tempfile.TemporaryDirectory() as tmpd:
        out_gpkg = os.path.join(tmpd, f"MERC_ESCUDO_{output_kind}_EPSG32616.gpkg")
        with get_conn() as conn:
            with conn.cursor() as cur:
                for idx, (nln, sql) in enumerate(layers):
                    cur.execute(
                        f"""
                        SELECT jsonb_build_object(
                            'type', 'FeatureCollection',
                            'features', COALESCE(jsonb_agg(ST_AsGeoJSON(q.*)::jsonb), '[]'::jsonb)
                        )::text AS fc
                        FROM ({sql}) q;
                        """
                    )
                    row = cur.fetchone()
                    in_gj = os.path.join(tmpd, f"{nln}.geojson")
                    with open(in_gj, "w", encoding="utf-8") as f:
                        f.write(row["fc"])
                    cmd = [OGR2OGR_BIN, "-f", "GPKG"]
                    if idx > 0:
                        cmd.append("-update")
                    cmd.extend(["-a_srs", "EPSG:32616", "-lco", "GEOMETRY_NAME=geom", "-nln", nln, out_gpkg, in_gj])
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
                    if proc.returncode != 0:
                        raise RuntimeError(f"Error ogr2ogr en capa {nln}: {proc.stderr or proc.stdout}")

                if not is_vis:
                    pii_unlocked = bool(user.get("pii_unlocked"))
                    na_rows = escudo_res.get("na_filtered_internal") or escudo_res.get("rows_internal") or []
                    is_locked = bool(escudo_res["activacion_vigente"].get("listado_bloqueado"))
                    features = []
                    for r in na_rows[:3000]:
                        ident = format_household_identity(r, pii_unlocked=pii_unlocked)
                        features.append({
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [r["utm16n_x"], r["utm16n_y"]]},
                            "properties": {
                                "orden_prioridad": r["orden_prioridad"],
                                "hogar_id": r["hogar_id"],
                                "cod_mun": r["cod_mun"],
                                "ig6_lugar_poblado": r["ig6_lugar_poblado"],
                                "titular_rbac": ident["titular_visible"],
                                "puntaje_etico": r["puntaje_etico_escudo"],
                                "lpav_efectivo": r["lpav_efectivo"],
                                "programas_asignados": "+".join(r["programas_asignados"]) or "SIN_CUPO",
                                "programas_brecha": "+".join(r["programas_brecha"]) or "SIN_BRECHA",
                                "monto_asignado_q": r["monto_asignado_q"],
                                "monto_brecha_q": r["monto_brecha_q"],
                                "estado_lote": r["estado_asignacion"],
                                "listado_bloqueado": is_locked,
                            },
                        })
                    pt_gj = os.path.join(tmpd, f"{pt_layer}.geojson")
                    with open(pt_gj, "w", encoding="utf-8") as f:
                        json.dump({"type": "FeatureCollection", "features": features}, f, ensure_ascii=False)
                    cmd = [OGR2OGR_BIN, "-f", "GPKG", "-update", "-s_srs", "EPSG:32616", "-a_srs", "EPSG:32616", "-lco", "GEOMETRY_NAME=geom", "-nln", pt_layer, out_gpkg, pt_gj]
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
                    if proc.returncode != 0:
                        raise RuntimeError(f"Error ogr2ogr en capa {pt_layer}: {proc.stderr or proc.stdout}")
                    layers.append((pt_layer, ""))

        con_sq = sqlite3.connect(out_gpkg)
        try:
            con_sq.execute(
                """
                CREATE TABLE IF NOT EXISTS layer_styles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    f_table_catalog TEXT,
                    f_table_schema TEXT,
                    f_table_name TEXT,
                    f_geometry_column TEXT,
                    styleName TEXT,
                    styleQML TEXT,
                    styleSLD TEXT,
                    useAsDefault BOOLEAN,
                    description TEXT,
                    owner TEXT,
                    ui TEXT,
                    update_time DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            qml_sample = "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'><qgis version='3.44'><renderer-v2 type='singleSymbol'/></qgis>"
            for nln, _ in layers:
                con_sq.execute(
                    """
                    INSERT INTO layer_styles (f_table_catalog, f_table_schema, f_table_name, f_geometry_column, styleName, styleQML, useAsDefault, description, owner)
                    VALUES ('', '', ?, 'geom', 'MERC_ESCUDO_32616', ?, 1, 'Simbologia oficial ESCUDO P2', 'MERC');
                    """,
                    (nln, qml_sample),
                )
            con_sq.commit()
        finally:
            con_sq.close()

        with open(out_gpkg, "rb") as f:
            gpkg_bytes = f.read()

    append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_ESCUDO_{output_kind}_GPKG", f"Exportado .gpkg ({len(layers)} capas EPSG:32616) para {evento_id}", user.get("ip_origen", "127.0.0.1"))
    return gpkg_bytes


# ============================================================================
# EXPORTADOR CORTE VERTICAL 4 — FASE 4 DELTA (P2) + RSH2 VERSIONADO (0-180d):
#   1. Tablero DELTA + Sankey + Rutas A/B/C/A+B
#   2. Matriz Comunitaria de Pérdidas Productivas (ig6_cod_poblado)
#   3. Ficha Individual de Recuperación por Hogar
#   4. Informe Demostrativo Simulador de Caso Hipotético
# ============================================================================


def render_delta_map_png(
    map_layers: Dict[str, Any],
    is_visualizador: bool,
    banner_title: str = "DELTA P2 · INTENSIDAD DIFERENCIAL Y RUTAS A/B/C/A+B (EPSG:32616)",
) -> bytes:
    """Renders high-resolution vector map PNG for DELTA PDF/JPG reports."""
    w, h = 860, 360
    map_rect = pymupdf.Rect(10, 10, 625, 350)
    leg_rect = pymupdf.Rect(632, 10, 850, 350)

    mw, mh = map_rect.width, map_rect.height
    doc_map = pymupdf.open()
    mpage = doc_map.new_page(width=mw, height=mh)
    bg_m = mpage.new_shape()
    bg_m.draw_rect(pymupdf.Rect(0, 0, mw, mh))
    bg_m.finish(color=(0.65, 0.78, 0.72), fill=(0.96, 0.99, 0.98), width=1.2)
    bg_m.commit()

    bbox = _compute_bounds_from_fcs([
        map_layers.get("municipios"),
        map_layers.get("huella_real"),
        map_layers.get("amenazas"),
    ])
    min_lon, min_lat, max_lon, max_lat = bbox
    mid_lat = (min_lat + max_lat) / 2.0
    cos_lat = max(0.2, math.cos(math.radians(mid_lat)))
    span_x = max(1e-5, (max_lon - min_lon) * cos_lat)
    span_y = max(1e-5, (max_lat - min_lat))

    pad = 20
    draw_w = mw - 2 * pad
    draw_h = mh - 2 * pad - 20
    scale = min(draw_w / span_x, draw_h / span_y)
    off_x = pad + (draw_w - span_x * scale) / 2.0
    off_y = pad + (draw_h - span_y * scale) / 2.0 + 10

    def to_pt(lon: float, lat: float) -> pymupdf.Point:
        return pymupdf.Point(off_x + ((lon - min_lon) * cos_lat) * scale, off_y + (max_lat - lat) * scale)

    def _draw_fc_polys(fc: Optional[Dict[str, Any]], stroke_col, fill_col, width=1.2, fill_op=0.18, dashes=None):
        sh = mpage.new_shape()
        for feat in (fc or {}).get("features", []):
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            coords = geom.get("coordinates") or []
            polys = [coords] if gtype == "Polygon" else (coords if gtype == "MultiPolygon" else [])
            for poly in polys:
                if poly and len(poly[0]) >= 3:
                    sh.draw_polyline([to_pt(c[0], c[1]) for c in poly[0]])
                    sh.finish(color=stroke_col, fill=fill_col, width=width, closePath=True, fill_opacity=fill_op, dashes=dashes)
        sh.commit()

    _draw_fc_polys(map_layers.get("municipios"), (0.39, 0.45, 0.55), (0.88, 0.92, 0.96), width=1.0, fill_op=0.18, dashes="[4 2]")
    _draw_fc_polys(map_layers.get("cultivos"), (0.09, 0.64, 0.29), (0.13, 0.77, 0.37), width=0.9, fill_op=0.22)
    _draw_fc_polys(map_layers.get("amenazas"), (0.01, 0.52, 0.78), (0.05, 0.65, 0.91), width=1.1, fill_op=0.07, dashes="[4 2]")
    _draw_fc_polys(map_layers.get("huella_real"), (0.02, 0.59, 0.41), (0.06, 0.72, 0.51), width=1.8, fill_op=0.18)

    lvl_colors = {
        "Crítica": (0.88, 0.11, 0.28),
        "Alta": (0.96, 0.62, 0.04),
        "Media": (0.02, 0.71, 0.83),
        "Baja": (0.06, 0.72, 0.51),
    }
    if not is_visualizador:
        sh_pts = mpage.new_shape()
        for feat in (map_layers.get("delta_hogares_points") or {}).get("features", [])[:1500]:
            geom = feat.get("geometry") or {}
            if geom.get("type") != "Point":
                continue
            lvl = (feat.get("properties") or {}).get("nivel_delta", "Media")
            col = lvl_colors.get(lvl, (0.02, 0.71, 0.83))
            p = to_pt(geom["coordinates"][0], geom["coordinates"][1])
            sh_pts.draw_circle(p, 2.3 if lvl in ("Crítica", "Alta") else 1.8)
            sh_pts.finish(color=(1, 1, 1), fill=col, width=0.35)
        sh_pts.commit()

    mpage.insert_text(pymupdf.Point(12, 18), banner_title[:78], fontsize=8.8, fontname="hebo", color=(0.02, 0.37, 0.27))

    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.show_pdf_page(map_rect, doc_map, 0)
    doc_map.close()

    sh_b = page.new_shape()
    sh_b.draw_rect(map_rect)
    sh_b.finish(color=(0.06, 0.72, 0.51), width=1.2)
    sh_b.draw_rect(leg_rect)
    sh_b.finish(color=(0.06, 0.72, 0.51), fill=(0.97, 1.0, 0.99), width=1.2)
    sh_b.commit()

    page.insert_text(pymupdf.Point(642, 30), "INTENSIDAD DELTA", fontsize=9.0, fontname="hebo", color=(0.02, 0.37, 0.27))
    items = [
        ((0.88, 0.11, 0.28), "Delta Crítica (>=75%)"),
        ((0.96, 0.62, 0.04), "Delta Alta (55-74%)"),
        ((0.02, 0.71, 0.83), "Delta Media (30-54%)"),
        ((0.06, 0.72, 0.51), "Delta Baja (<30%)"),
        ((0.09, 0.64, 0.29), "Cultivos Demo [ha/mz]"),
        ((0.02, 0.59, 0.41), "Huella / Polígono DELTA"),
    ]
    sh_l = page.new_shape()
    yl = 60
    for col, lbl in items:
        sh_l.draw_circle(pymupdf.Point(649, yl - 3), 4.5)
        sh_l.finish(color=(0.2, 0.2, 0.2), fill=col, width=0.6)
        page.insert_text(pymupdf.Point(660, yl), lbl, fontsize=7.6, fontname="helv", color=(0.12, 0.18, 0.28))
        yl += 28
    sh_l.commit()

    if is_visualizador:
        page.insert_text(pymupdf.Point(642, 260), "RBAC Visualizador:\nPuntos de vivienda ocultos", fontsize=7.4, fontname="hebo", color=(0.75, 0.11, 0.28))

    out_png = page.get_pixmap(dpi=190).tobytes("png")
    doc.close()
    return out_png


def export_delta_csv_or_xlsx(
    output_kind: str,
    delta_res: Dict[str, Any],
    seal: Dict[str, str],
    user: Dict[str, Any],
    fmt: str,
    extra_test_cell: Optional[str] = None,
) -> bytes:
    """Exports DELTA household matrix or Community Productive Losses Matrix to sanitized CSV or multi-sheet XLSX."""
    is_vis = user["rol"] == "visualizador"
    if is_vis and output_kind == "TABLERO_DELTA_RSH2":
        raise PermissionError("RBAC: El rol 'visualizador' no puede descargar la matriz nominal por hogar de DELTA en CSV/XLSX.")

    evt = delta_res["evento"]
    k = delta_res["kpis"]
    sankey = delta_res["sankey"]
    is_param = bool(evt.get("leyenda_estimacion_preliminar"))
    mode_tag = "ESTIMACION_PRELIMINAR_SIN_EDAN" if is_param else "ENCADENADO_BRUJULA_EDAN"

    if output_kind == "MATRIZ_COMUNITARIA_PRODUCTIVA":
        comm_rows = delta_res["community_productive_matrix"]["rows"]
        headers = [
            "cod_mun", "municipio", "ig6_cod_poblado", "ig6_lugar_poblado",
            "hogares_afectados", "personas_afectadas", "hogares_agricolas", "sin_linea_base_rsh",
            "ha_parcelas_hogar", "ha_perdidas_ponderadas", "mz_perdidas_ponderadas", "ha_cultivos_demo_sig",
            "prod_cod_promedio", "prod_pct_promedio", "delta_pct_promedio", "perdida_economica_estimada_q",
            "ruta_a_hog", "ruta_b_hog", "ruta_c_hog", "ruta_integral_hog",
            "inversion_bruta_q", "descuento_escudo_q", "inversion_neta_q", "prioridad_comunitaria",
        ]
        rows_data = [
            [
                c["cod_mun"], c["municipio"], c["ig6_cod_poblado"], c["ig6_lugar_poblado"],
                c["hogares_afectados"], c["personas_afectadas"], c["hogares_agricolas"], c["sin_linea_base_rsh"],
                c["ha_parcelas_hogar"], c["ha_perdidas_ponderadas"], c["mz_perdidas_ponderadas"], c["ha_cultivos_demo_sig"],
                c["prod_cod_promedio"], c["prod_pct_promedio"], c["delta_pct_promedio"], c["perdida_economica_estimada_q"],
                c["ruta_a_hog"], c["ruta_b_hog"], c["ruta_c_hog"], c["ruta_integral_hog"],
                c["inversion_bruta_q"], c["descuento_escudo_q"], c["inversion_neta_q"], c["prioridad_comunitaria"],
            ]
            for c in comm_rows
        ]
        sheet_title = "Matriz_Comunitaria_Productiva"
        official_title = "Matriz Comunitaria de Pérdidas Productivas (ig6_cod_poblado)"
    else:
        rows_src: List[Dict[str, Any]] = delta_res.get("rows_internal") or []
        _check_pii_quota(user, len(rows_src))
        pii_unlocked = bool(user.get("pii_unlocked"))
        headers = [
            "hogar_id", "cod_mun", "municipio", "ig6_cod_poblado", "ig6_lugar_poblado",
            "titular_rbac", "cui_rbac", "sin_linea_base_rsh", "modo_calculo",
            "estrato_t0_inmutable", "estrato_t1", "estrato_t3_rsh2",
            "personas_rsh_personas", "menores_ley_pina", "vector_resiliencia_t0",
            "viv_cod", "viv_pct", "ing_cod", "ing_pct", "prod_cod", "prod_pct", "alim_cod", "alim_pct",
            "delta_cod", "delta_pct", "nivel_delta",
            "ruta_asignada", "ruta_nombre_oficial", "instituciones_rectoras",
            "costo_bruto_q", "escudo_estado_lote", "descuento_escudo_desembolsado_q", "costo_neto_q",
            "ingreso_t0_q", "ingreso_t1_q", "ingreso_t3_rsh2_q", "indice_recuperacion_pct",
            "estado_rsh2", "rsh2_version", "rsh2_dias",
        ]
        rows_data = []
        for r in rows_src:
            ident = format_household_identity(r, pii_unlocked=pii_unlocked)
            tit_v = (
                f"{r['titular_nombre']} (EDAN #{r['edan_id']})"
                if (r["sin_linea_base_rsh"] and pii_unlocked and not is_minor_protected(r.get("titular_cui_anon")))
                else (f"Hogar EDAN #{r['edan_id']} [SIN_LINEA_BASE_RSH]" if r["sin_linea_base_rsh"] else ident["titular_visible"])
            )
            cui_v = (
                "****MENOR**** [LEY PINA]"
                if is_minor_protected(r.get("titular_cui_anon"))
                else (r.get("titular_cui_anon") if r["sin_linea_base_rsh"] else ident["cui_visible"])
            )
            rows_data.append([
                r["hogar_id"], r["cod_mun"], r["municipio"], r["ig6_cod_poblado"], r["ig6_lugar_poblado"],
                tit_v, cui_v, "SI" if r["sin_linea_base_rsh"] else "NO", mode_tag,
                r["estrato_t0"], r["estrato_t1"], r["estrato_t3_rsh2"],
                r["personas_reales"], r["menores_hogar"], r["vector_resiliencia_t0"],
                r["vec_viv"]["cod"], r["vec_viv"]["pct"], r["vec_ing"]["cod"], r["vec_ing"]["pct"],
                r["vec_prod"]["cod"], r["vec_prod"]["pct"], r["vec_alim"]["cod"], r["vec_alim"]["pct"],
                r["delta_cod"], r["delta_pct"], r["nivel_delta"],
                r["ruta_asignada"], r["ruta_nombre_oficial"], r["ruta_instituciones"],
                r["costo_bruto_q"], r["escudo_trace"]["estado_lote"], r["descuento_escudo_q"], r["costo_neto_q"],
                r["ingreso_t0_q"], r["ingreso_t1_q"], r["ingreso_t3_rsh2_q"], r["indice_recuperacion_pct"],
                r["estado_rsh2"], r["rsh2_version"], r["rsh2_dias"],
            ])
        sheet_title = "Matriz_Diferencial_DELTA_RSH2"
        official_title = "Matriz Diferencial de Impacto DELTA y Seguimiento RSH2 (0-180d)"

    if fmt == "csv":
        buf = io.StringIO()
        buf.write(f"# {official_title} | Evento: {evt['evento_id']} | Modo: {mode_tag} | Tabla: public.seguimiento_rsh2\r\n")
        if is_param:
            buf.write("# ADVERTENCIA: ESTIMACION PRELIMINAR SIN EDAN (MODO_ESTIMACION_PARAMETRICA)\r\n")
        buf.write(f"# Sankey Denominador Con RSH={sankey['denominador_con_rsh']} | Excluidos SIN_LINEA_BASE_RSH={sankey['sin_linea_base_excluidos']['hogares']}\r\n")
        buf.write(f"# SELLO FORENSE: {seal['padron_version_id']} | CRS: {seal['crs']} | Usuario: {seal['usuario']} | PII: {seal['pii_estado']}\r\n")
        w = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
        out_headers = list(headers) + (["observacion_sanitizada"] if extra_test_cell is not None else [])
        w.writerow(out_headers)
        for idx, row in enumerate(rows_data):
            cells = [sanitize_csv_cell(v) for v in row]
            if extra_test_cell is not None:
                cells.append(sanitize_csv_cell(extra_test_cell if idx == 0 else ""))
            w.writerow(cells)
        append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_DELTA_{output_kind}_CSV", f"{len(rows_data)} filas · {evt['evento_id']}", user.get("ip_origen", "127.0.0.1"))
        return ("\ufeff" + buf.getvalue()).encode("utf-8")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_title
    ws.append([official_title, f"Modo: {mode_tag}", "Estimación Preliminar sin EDAN" if is_param else "Observado EDAN/RSH2"])
    ws.append([])
    ws.append(headers)
    for row in rows_data:
        ws.append([sanitize_csv_cell(v) if isinstance(v, str) else v for v in row])

    ws_rutas = wb.create_sheet("Rutas_ABC_y_ESCUDO")
    ws_rutas.append(["Código", "Nombre Oficial", "Instituciones", "Hogares", "Personas", "Bruto Q", "Desc. ESCUDO Desemb. Q", "Neto Q"])
    for rc in delta_res["routes_cards"]:
        ws_rutas.append([
            rc["codigo_corto"], rc["nombre_oficial"], rc["instituciones_rectoras"],
            rc["hogares"], rc["personas"], rc["costo_bruto_q"], rc["descuento_escudo_q"], rc["costo_neto_q"],
        ])
    ws_rutas.append([])
    ws_rutas.append(["Total Bruto Q", k["costo_bruto_total_q"], "Desc. ESCUDO DESEMBOLSADO Q", k["descuento_escudo_desembolsado_q"], "Inversión Neta Q", k["inversion_neta_total_q"]])

    ws_sk = wb.create_sheet("Sankey_T0_T1_T3")
    ws_sk.append(["Denominador Con RSH", sankey["denominador_con_rsh"], "Excluidos SIN_LINEA_BASE_RSH", sankey["sin_linea_base_excluidos"]["hogares"]])
    ws_sk.append(["Origen", "Destino", "Hogares", "% Denominador"])
    for lk in sankey["links"]:
        ws_sk.append([lk["source"], lk["target"], lk["value"], lk["pct"]])

    ws_seal = wb.create_sheet("Sello_Forense")
    for ks, vs in seal.items():
        ws_seal.append([ks, vs])

    out = io.BytesIO()
    wb.save(out)
    append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_DELTA_{output_kind}_XLSX", f"{len(rows_data)} filas · {evt['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return out.getvalue()


def generate_delta_pdf_and_jpg(
    output_kind: str,
    delta_res: Dict[str, Any],
    map_png: bytes,
    seal: Dict[str, str],
    user: Dict[str, Any],
) -> Dict[str, bytes]:
    evt = delta_res["evento"]
    k = delta_res["kpis"]
    sankey = delta_res["sankey"]
    is_param = bool(evt.get("leyenda_estimacion_preliminar"))
    is_comm = output_kind == "MATRIZ_COMUNITARIA_PRODUCTIVA"
    title = (
        "Matriz Comunitaria de Pérdidas Productivas (ig6_cod_poblado)"
        if is_comm
        else "Informe de Recuperación Temprana DELTA (P2) y RSH2 (0–180 días)"
    )
    param_badge = (
        "<div style='margin:3px 0; padding:4px 6px; background:#fef3c7; border:1px solid #f59e0b; font-size:7.3pt; color:#92400e;'><b>ADVERTENCIA · MODO_ESTIMACION_PARAMETRICA:</b> Estimación Preliminar sin EDAN sobre polígono y <code>cultivos_demo</code>.</div>"
        if is_param
        else ""
    )

    rutas_trs = "".join(
        f"<tr><td style='padding:2.5px; border:1px solid #cbd5e1;'><b>{rc['nombre_oficial']}</b><br/><span style='color:#475569; font-size:6.8pt;'>{rc['instituciones_rectoras']}</span></td>"
        f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>{rc['hogares']:,}</td>"
        f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>Q {rc['costo_bruto_q']:,.0f}</td>"
        f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1; color:#b45309;'>- Q {rc['descuento_escudo_q']:,.0f}</td>"
        f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1; color:#047857;'><b>Q {rc['costo_neto_q']:,.0f}</b></td></tr>"
        for rc in delta_res["routes_cards"]
    )

    if is_comm:
        cm_rows = delta_res["community_productive_matrix"]["rows"][:10]
        cm_trs = "".join(
            f"<tr><td style='padding:2.5px; border:1px solid #cbd5e1;'>{c['municipio']} · {c['ig6_lugar_poblado']} [{c['ig6_cod_poblado']}]</td>"
            f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>{c['hogares_agricolas']:,}/{c['hogares_afectados']:,}</td>"
            f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>{c['ha_perdidas_ponderadas']:.1f} ha ({c['mz_perdidas_ponderadas']:.1f} mz)</td>"
            f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>{c['prod_pct_promedio']:.0f}%</td>"
            f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>Q {c['perdida_economica_estimada_q']:,.0f}</td>"
            f"<td align='center' style='padding:2.5px; border:1px solid #cbd5e1;'><b>{c['prioridad_comunitaria']}</b></td></tr>"
            for c in cm_rows
        )
        detail_html = f"""
        <h4 style="margin:4px 0 2px 0; color:#065f46;">Top Comunidades por Pérdida Productiva (Llave Compuesta ig6_cod_poblado)</h4>
        <table style="width:100%; border-collapse:collapse; font-size:7.2pt;">
          <tr style="background:#d1fae5;">
            <th align="left" style="padding:3px; border:1px solid #cbd5e1;">Comunidad</th>
            <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Agric./Tot</th>
            <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Pérdida ha/mz</th>
            <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Vec. Prod</th>
            <th align="right" style="padding:3px; border:1px solid #cbd5e1;">Pérdida Est. Q</th>
            <th align="center" style="padding:3px; border:1px solid #cbd5e1;">Prioridad</th>
          </tr>
          {cm_trs}
        </table>
        """
    else:
        sankey_trs = "".join(
            f"<tr><td style='padding:2.2px; border:1px solid #cbd5e1;'>{lk['source']} → {lk['target']}</td>"
            f"<td align='right' style='padding:2.2px; border:1px solid #cbd5e1;'><b>{lk['value']:,}</b></td>"
            f"<td align='right' style='padding:2.2px; border:1px solid #cbd5e1;'>{lk['pct']}%</td></tr>"
            for lk in sankey["links"][:8]
        )
        detail_html = f"""
        <h4 style="margin:4px 0 2px 0; color:#065f46;">Flujos Longitudinales Sankey (T0 RSH Inmutable → T1 → T3 RSH2 · Denom={sankey['denominador_con_rsh']:,}; Excluidos SIN_LINEA_BASE_RSH={sankey['sin_linea_base_excluidos']['hogares']})</h4>
        <table style="width:100%; border-collapse:collapse; font-size:7.2pt;">
          <tr style="background:#d1fae5;"><th align="left" style="padding:2.5px; border:1px solid #cbd5e1;">Transición de Estrato</th><th align="right" style="padding:2.5px; border:1px solid #cbd5e1;">Hogares</th><th align="right" style="padding:2.5px; border:1px solid #cbd5e1;">% Base RSH</th></tr>
          {sankey_trs}
        </table>
        """

    top_html = f"""
    <html><body style="font-family: sans-serif; font-size: 8.3pt; color: #0f172a;">
      <div style="border-top: 5px solid #10b981; padding-top: 5px; margin-bottom: 5px;">
        <h2 style="margin:0; color:#065f46; font-size:12pt;">Plataforma MERC V1.1 · {title}</h2>
        <div style="font-size:7.4pt; color:#475569;">Evento: {evt['evento_id']} | Modo: {evt['modo_entrada_efectivo']} | RSH Base Intacto: {delta_res['inmutabilidad_rsh']['rsh_hogares_intacto']:,} hog. | Ámbito: [{seal['municipios']}]</div>
      </div>
      {param_badge}
      <table style="width:100%; border-collapse:collapse; font-size:7.4pt; margin-bottom:4px;">
        <tr style="background:#d1fae5;">
          <th style="padding:3px; border:1px solid #cbd5e1;">Hogares / Pers.</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">Delta Media</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">Bruto Rutas Q</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">Desc. ESCUDO Desemb.</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">Inversión Neta Q</th>
        </tr>
        <tr>
          <td align="center" style="padding:3px; border:1px solid #cbd5e1;"><b>{k['hogares_analizados']:,}</b> / {k['personas_analizadas']:,} p.</td>
          <td align="center" style="padding:3px; border:1px solid #cbd5e1;"><b>{k['delta_promedio_pct']}%</b> (Resil. {k['vector_resiliencia_promedio']})</td>
          <td align="right" style="padding:3px; border:1px solid #cbd5e1;">Q {k['costo_bruto_total_q']:,.2f}</td>
          <td align="right" style="padding:3px; border:1px solid #cbd5e1; color:#b45309;">- Q {k['descuento_escudo_desembolsado_q']:,.2f}</td>
          <td align="right" style="padding:3px; border:1px solid #cbd5e1; color:#047857;"><b>Q {k['inversion_neta_total_q']:,.2f}</b></td>
        </tr>
      </table>
      <table style="width:100%; border-collapse:collapse; font-size:7.2pt;">
        <tr style="background:#f8fafc;">
          <th align="left" style="padding:2.5px; border:1px solid #cbd5e1;">Ruta Oficial de Recuperación</th>
          <th align="right" style="padding:2.5px; border:1px solid #cbd5e1;">Hogares</th>
          <th align="right" style="padding:2.5px; border:1px solid #cbd5e1;">Bruto Q</th>
          <th align="right" style="padding:2.5px; border:1px solid #cbd5e1;">Desc. ESCUDO</th>
          <th align="right" style="padding:2.5px; border:1px solid #cbd5e1;">Neto Q</th>
        </tr>
        {rutas_trs}
      </table>
    </body></html>
    """

    bottom_html = f"""
    <html><body style="font-family: sans-serif; font-size: 7.8pt; color: #0f172a;">
      {detail_html}
      <div style="margin-top:6px; padding:4px; background:#f8fafc; border:1px solid #cbd5e1; font-size:6.9pt; color:#334155;">
        <b>Sello Forense:</b> Padrón {seal['padron_version_id']} · Tabla Versionada <code>public.seguimiento_rsh2</code> (jamás pisa rsh_hogares/personas) · Actor {seal['usuario']} · PII {seal['pii_estado']} · UTC {seal['timestamp_utc']}<br/>
        <b>Aviso Legal:</b> {seal['aviso_legal']}
      </div>
    </body></html>
    """

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    top_end_y = 262 if is_param else 238
    page.insert_htmlbox(pymupdf.Rect(28, 18, 567, top_end_y), top_html)
    page.insert_image(pymupdf.Rect(28, top_end_y + 4, 567, top_end_y + 224), stream=map_png)
    page.insert_htmlbox(pymupdf.Rect(28, top_end_y + 228, 567, 822), bottom_html)

    pdf_bytes = doc.tobytes()
    jpg_bytes = doc[0].get_pixmap(dpi=300).tobytes("jpeg")
    doc.close()

    append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_DELTA_{output_kind}_PDF_JPG", f"{title} · {evt['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return {"pdf": pdf_bytes, "jpg": jpg_bytes}


def generate_delta_gpkg(
    output_kind: str,
    cod_muns: List[str],
    evento_id: str,
    delta_res: Dict[str, Any],
    user: Dict[str, Any],
) -> bytes:
    """Exports OGC GeoPackage (EPSG:32616) via native ogr2ogr.exe + QGIS layer_styles for DELTA P2."""
    if not OGR2OGR_BIN or not os.path.exists(OGR2OGR_BIN):
        raise FileNotFoundError(f"No se encontró ogr2ogr en {OGR2OGR_BIN}")

    muns_sql = ",".join("'" + re.sub(r"[^0-9]", "", m) + "'" for m in cod_muns)
    evt_sql = re.sub(r"[^A-Za-z0-9_-]", "", evento_id)

    layers: List[Tuple[str, str]] = [
        ("huella_evaluacion_delta", f"SELECT huella_id, evento_id, cod_mun, tipo_amenaza, nivel_severidad, origen, nombre, geom_analisis AS geom FROM public.huellas_evento_real WHERE evento_id = '{evt_sql}' AND cod_mun IN ({muns_sql})"),
        ("cultivos_afectados_maga", f"SELECT parcela_id, cod_mun, tipo_cultivo, ROUND((ST_Area(geom)/10000.0)::numeric, 2) AS area_ha, geom FROM public.cultivos_demo WHERE cod_mun IN ({muns_sql})"),
    ]

    env = os.environ.copy()
    for p in (r"C:\Program Files\PostgreSQL\18\share\contrib\postgis-3.6\proj", r"C:\Program Files\PostgreSQL\18\share\contrib\postgis-3.5\proj"):
        if os.path.isdir(p):
            env["PROJ_DATA"] = p
            env["PROJ_LIB"] = p
            break
    if os.path.isdir(r"C:\Program Files\PostgreSQL\18\gdal-data"):
        env["GDAL_DATA"] = r"C:\Program Files\PostgreSQL\18\gdal-data"

    is_vis = user["rol"] == "visualizador"
    with tempfile.TemporaryDirectory() as tmpd:
        out_gpkg = os.path.join(tmpd, f"MERC_DELTA_{output_kind}_EPSG32616.gpkg")
        with get_conn() as conn:
            with conn.cursor() as cur:
                for idx, (nln, sql) in enumerate(layers):
                    cur.execute(
                        f"""
                        SELECT jsonb_build_object(
                            'type', 'FeatureCollection',
                            'features', COALESCE(jsonb_agg(ST_AsGeoJSON(q.*)::jsonb), '[]'::jsonb)
                        )::text AS fc
                        FROM ({sql}) q;
                        """
                    )
                    row = cur.fetchone()
                    in_gj = os.path.join(tmpd, f"{nln}.geojson")
                    with open(in_gj, "w", encoding="utf-8") as f:
                        f.write(row["fc"])
                    cmd = [OGR2OGR_BIN, "-f", "GPKG"]
                    if idx > 0:
                        cmd.append("-update")
                    cmd.extend(["-a_srs", "EPSG:32616", "-lco", "GEOMETRY_NAME=geom", "-nln", nln, out_gpkg, in_gj])
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
                    if proc.returncode != 0:
                        raise RuntimeError(f"Error ogr2ogr en capa {nln}: {proc.stderr or proc.stdout}")

                # Community productive losses polygon layer (safe for all roles including visualizador)
                comm_map = {c["composite_key"]: c for c in delta_res["community_productive_matrix"]["rows"]}
                cur.execute(
                    f"""
                    SELECT cod_mun, ig6_cod_poblado, ig6_lugar_poblado, municipio,
                           ST_AsGeoJSON(geom) AS gj
                    FROM public.lugares_poblados_merc
                    WHERE cod_mun IN ({muns_sql});
                    """
                )
                comm_feats = []
                for pr in cur.fetchall():
                    cm = comm_map.get(f"{pr['cod_mun']}|{pr['ig6_cod_poblado']}")
                    if not cm:
                        continue
                    comm_feats.append({
                        "type": "Feature",
                        "geometry": json.loads(pr["gj"]),
                        "properties": {
                            "cod_mun": cm["cod_mun"],
                            "ig6_cod_poblado": cm["ig6_cod_poblado"],
                            "ig6_lugar_poblado": cm["ig6_lugar_poblado"],
                            "hogares_afectados": cm["hogares_afectados"],
                            "hogares_agricolas": cm["hogares_agricolas"],
                            "ha_perdidas": cm["ha_perdidas_ponderadas"],
                            "mz_perdidas": cm["mz_perdidas_ponderadas"],
                            "prod_pct_prom": cm["prod_pct_promedio"],
                            "perdida_est_q": cm["perdida_economica_estimada_q"],
                            "prioridad": cm["prioridad_comunitaria"],
                        },
                    })
                cm_gj = os.path.join(tmpd, "comunidades_perdidas_productivas.geojson")
                with open(cm_gj, "w", encoding="utf-8") as f:
                    json.dump({"type": "FeatureCollection", "features": comm_feats}, f, ensure_ascii=False)
                cmd = [OGR2OGR_BIN, "-f", "GPKG", "-update", "-s_srs", "EPSG:32616", "-a_srs", "EPSG:32616", "-lco", "GEOMETRY_NAME=geom", "-nln", "comunidades_perdidas_productivas", out_gpkg, cm_gj]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
                if proc.returncode != 0:
                    raise RuntimeError(f"Error ogr2ogr en comunidades_perdidas_productivas: {proc.stderr or proc.stdout}")
                layers.append(("comunidades_perdidas_productivas", ""))

                if not is_vis:
                    pii_unlocked = bool(user.get("pii_unlocked"))
                    pt_feats = []
                    for r in (delta_res.get("rows_internal") or [])[:3000]:
                        ident = format_household_identity(r, pii_unlocked=pii_unlocked)
                        pt_feats.append({
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [r["utm16n_x"], r["utm16n_y"]]},
                            "properties": {
                                "hogar_id": r["hogar_id"],
                                "cod_mun": r["cod_mun"],
                                "ig6_cod_poblado": r["ig6_cod_poblado"],
                                "titular_rbac": ident["titular_visible"] if not r["sin_linea_base_rsh"] else f"Hogar EDAN #{r['edan_id']} [SIN_LINEA_BASE_RSH]",
                                "delta_cod": r["delta_cod"],
                                "delta_pct": r["delta_pct"],
                                "nivel_delta": r["nivel_delta"],
                                "ruta_asignada": r["ruta_asignada"],
                                "costo_neto_q": r["costo_neto_q"],
                                "estado_rsh2": r["estado_rsh2"],
                            },
                        })
                    pt_gj = os.path.join(tmpd, "hogares_rutas_delta_rsh2.geojson")
                    with open(pt_gj, "w", encoding="utf-8") as f:
                        json.dump({"type": "FeatureCollection", "features": pt_feats}, f, ensure_ascii=False)
                    cmd = [OGR2OGR_BIN, "-f", "GPKG", "-update", "-s_srs", "EPSG:32616", "-a_srs", "EPSG:32616", "-lco", "GEOMETRY_NAME=geom", "-nln", "hogares_rutas_delta_rsh2", out_gpkg, pt_gj]
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
                    if proc.returncode != 0:
                        raise RuntimeError(f"Error ogr2ogr en hogares_rutas_delta_rsh2: {proc.stderr or proc.stdout}")
                    layers.append(("hogares_rutas_delta_rsh2", ""))

        con_sq = sqlite3.connect(out_gpkg)
        try:
            con_sq.execute(
                """
                CREATE TABLE IF NOT EXISTS layer_styles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    f_table_catalog TEXT, f_table_schema TEXT, f_table_name TEXT,
                    f_geometry_column TEXT, styleName TEXT, styleQML TEXT, styleSLD TEXT,
                    useAsDefault BOOLEAN, description TEXT, owner TEXT, ui TEXT,
                    update_time DATETIME DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            qml_sample = "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'><qgis version='3.44'><renderer-v2 type='singleSymbol'/></qgis>"
            for nln, _ in layers:
                con_sq.execute(
                    """
                    INSERT INTO layer_styles (f_table_catalog, f_table_schema, f_table_name, f_geometry_column, styleName, styleQML, useAsDefault, description, owner)
                    VALUES ('', '', ?, 'geom', 'MERC_DELTA_32616', ?, 1, 'Simbologia oficial DELTA P2 + RSH2', 'MERC');
                    """,
                    (nln, qml_sample),
                )
            con_sq.commit()
        finally:
            con_sq.close()

        with open(out_gpkg, "rb") as f:
            gpkg_bytes = f.read()

    append_audit_event(user["username"], user["rol"], user["institucion"], f"EXPORT_DELTA_{output_kind}_GPKG", f"Exportado .gpkg ({len(layers)} capas EPSG:32616) para {evento_id}", user.get("ip_origen", "127.0.0.1"))
    return gpkg_bytes


def generate_ficha_individual_recuperacion_pdf_jpg(
    detail: Dict[str, Any],
    seal: Dict[str, str],
    user: Dict[str, Any],
) -> Dict[str, bytes]:
    """Generates direct per-household Individual Recovery Dossier (PDF + 300 DPI JPG) with Ley PINA protection."""
    h = detail["hogar"]
    evt = detail["evento"]
    members = detail["members"]
    hist = detail["rsh2_history"]

    mem_trs = "".join(
        f"<tr><td style='padding:2.5px; border:1px solid #cbd5e1;'>{m.get('personas_id') or 'EDAN'}</td>"
        f"<td style='padding:2.5px; border:1px solid #cbd5e1;'>{m['nombre_visible']}</td>"
        f"<td style='padding:2.5px; border:1px solid #cbd5e1;'>{m['cui_visible']}</td>"
        f"<td align='center' style='padding:2.5px; border:1px solid #cbd5e1;'>{'🔒 Ley PINA' if m.get('ley_pina_protegido') else 'Adulto'}</td></tr>"
        for m in members[:10]
    )
    hist_trs = "".join(
        f"<tr><td style='padding:2.5px; border:1px solid #cbd5e1;'>v{v['version_num']} ({'Vigente' if v['es_vigente'] else 'Histórico'})</td>"
        f"<td style='padding:2.5px; border:1px solid #cbd5e1;'>{v['hito_seguimiento']} ({v['dias_post_evento']}d)</td>"
        f"<td style='padding:2.5px; border:1px solid #cbd5e1;'>{v['estrato_t3_rsh2']}</td>"
        f"<td align='right' style='padding:2.5px; border:1px solid #cbd5e1;'>Q {float(v['ingreso_t3_rsh2_q']):,.2f} ({v['indice_recuperacion_pct']}%)</td>"
        f"<td style='padding:2.5px; border:1px solid #cbd5e1;'><b>{v['estado_rsh2']}</b></td></tr>"
        for v in hist[:6]
    ) or f"<tr><td colspan='5' style='padding:3px; border:1px solid #cbd5e1;'>Proyección vigente: {h['estado_rsh2']} · Estrato T3: {h['estrato_t3_rsh2']} (Q {h['ingreso_t3_rsh2_q']:,.2f})</td></tr>"

    comps_li = "".join(f"<li>{c}</li>" for c in (h.get("ruta_componentes") or []))

    html = f"""
    <html><body style="font-family: sans-serif; font-size: 8.5pt; color: #0f172a;">
      <div style="border-top: 5px solid #10b981; padding-top: 6px; margin-bottom: 8px;">
        <h2 style="margin:0; color:#065f46;">Ficha Individual de Recuperación por Hogar · MERC DELTA (P2)</h2>
        <div style="font-size:7.6pt; color:#475569;">Hogar #{h['hogar_id']} | {h['titular_visible']} | CUI: {h['cui_visible']} | {h['municipio']} · {h['ig6_lugar_poblado']} [{h['ig6_cod_poblado']}]</div>
        <div style="font-size:7.4pt; color:#475569;">Evento: {evt['evento_id']} ({evt['modo_entrada_efectivo']}) | {'SIN_LINEA_BASE_RSH' if h['sin_linea_base_rsh'] else 'Con Línea Base RSH Inmutable'}</div>
      </div>

      <table style="width:100%; border-collapse:collapse; font-size:8pt; margin-bottom:7px;">
        <tr style="background:#d1fae5;">
          <th style="padding:4px; border:1px solid #cbd5e1;">Estrato T0 (Inmutable)</th>
          <th style="padding:4px; border:1px solid #cbd5e1;">Estrato T1 (Choque)</th>
          <th style="padding:4px; border:1px solid #cbd5e1;">Estrato T3 (RSH2)</th>
          <th style="padding:4px; border:1px solid #cbd5e1;">Delta Multidimensional</th>
          <th style="padding:4px; border:1px solid #cbd5e1;">Vector Resiliencia T0</th>
        </tr>
        <tr>
          <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{h['estrato_t0']}</b><br/>Q {h['ingreso_t0_q']:,.2f}</td>
          <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{h['estrato_t1']}</b><br/>Q {h['ingreso_t1_q']:,.2f}</td>
          <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{h['estrato_t3_rsh2']}</b><br/>Q {h['ingreso_t3_rsh2_q']:,.2f}</td>
          <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>Cód. {h['delta_cod']}/3 · {h['delta_pct']}%</b> ({h['nivel_delta']})</td>
          <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{h['vector_resiliencia_t0']} pts</b></td>
        </tr>
      </table>

      <h4 style="margin:4px 0 2px 0; color:#065f46;">1. Los 4 Vectores Duales de Daño (0..3 y %)</h4>
      <table style="width:100%; border-collapse:collapse; font-size:7.8pt; margin-bottom:7px;">
        <tr style="background:#f1f5f9;">
          <th style="padding:3px; border:1px solid #cbd5e1;">1. Vivienda</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">2. Ingresos</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">3. Cultivos / Activos</th>
          <th style="padding:3px; border:1px solid #cbd5e1;">4. Alimentación</th>
        </tr>
        <tr>
          <td align="center" style="padding:3px; border:1px solid #cbd5e1;">Cód. <b>{h['vec_viv']['cod']}</b> · <b>{h['vec_viv']['pct']}%</b></td>
          <td align="center" style="padding:3px; border:1px solid #cbd5e1;">Cód. <b>{h['vec_ing']['cod']}</b> · <b>{h['vec_ing']['pct']}%</b></td>
          <td align="center" style="padding:3px; border:1px solid #cbd5e1;">Cód. <b>{h['vec_prod']['cod']}</b> · <b>{h['vec_prod']['pct']}%</b></td>
          <td align="center" style="padding:3px; border:1px solid #cbd5e1;">Cód. <b>{h['vec_alim']['cod']}</b> · <b>{h['vec_alim']['pct']}%</b></td>
        </tr>
      </table>

      <h4 style="margin:4px 0 2px 0; color:#065f46;">2. Clasificación Oficial de Ruta y Descuento Trazable ESCUDO</h4>
      <div style="padding:6px; border:1px solid #10b981; background:#ecfdf5; margin-bottom:6px; font-size:7.8pt;">
        <b>{h['ruta_nombre_oficial']}</b> ({h['ruta_instituciones']})<br/>
        <b>Liquidación:</b> Bruto Q {h['costo_bruto_q']:,.2f} − Descuento ESCUDO ({h['escudo_trace']['estado_lote']}) Q {h['descuento_escudo_q']:,.2f} = <b>Inversión Neta Q {h['costo_neto_q']:,.2f}</b>
        <ul style="margin:3px 0 0 16px; padding:0;">{comps_li}</ul>
      </div>

      <h4 style="margin:4px 0 2px 0; color:#065f46;">3. Integrantes del Hogar ({h['personas_reales']} pers. · Doble Candado Ley PINA)</h4>
      <table style="width:100%; border-collapse:collapse; font-size:7.3pt; margin-bottom:6px;">
        <tr style="background:#f1f5f9;"><th align="left" style="padding:2.5px; border:1px solid #cbd5e1;">personas_id</th><th align="left" style="padding:2.5px; border:1px solid #cbd5e1;">Identidad</th><th align="left" style="padding:2.5px; border:1px solid #cbd5e1;">CUI</th><th align="center" style="padding:2.5px; border:1px solid #cbd5e1;">Protección</th></tr>
        {mem_trs}
      </table>

      <h4 style="margin:4px 0 2px 0; color:#065f46;">4. Historial Versionado <code>public.seguimiento_rsh2</code> (0–180 días)</h4>
      <table style="width:100%; border-collapse:collapse; font-size:7.3pt; margin-bottom:6px;">
        <tr style="background:#d1fae5;"><th align="left" style="padding:2.5px; border:1px solid #cbd5e1;">Versión</th><th align="left" style="padding:2.5px; border:1px solid #cbd5e1;">Hito</th><th align="left" style="padding:2.5px; border:1px solid #cbd5e1;">Estrato T3</th><th align="right" style="padding:2.5px; border:1px solid #cbd5e1;">Ingreso RSH2</th><th align="left" style="padding:2.5px; border:1px solid #cbd5e1;">Estado RSH2</th></tr>
        {hist_trs}
      </table>

      <div style="margin-top:6px; padding:5px; background:#f8fafc; border:1px solid #cbd5e1; font-size:7pt; color:#334155;">
        <b>Sello Forense:</b> Padrón {seal['padron_version_id']} · CRS {seal['crs']} · Actor {seal['usuario']} · PII {seal['pii_estado']} · UTC {seal['timestamp_utc']}<br/>
        <b>Aviso Legal:</b> {seal['aviso_legal']}
      </div>
    </body></html>
    """

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_htmlbox(pymupdf.Rect(28, 22, 567, 818), html)
    pdf_bytes = doc.tobytes()
    jpg_bytes = doc[0].get_pixmap(dpi=300).tobytes("jpeg")
    doc.close()

    append_audit_event(user["username"], user["rol"], user["institucion"], "EXPORT_FICHA_INDIVIDUAL_DELTA", f"Ficha Hogar #{h['hogar_id']} · {evt['evento_id']}", user.get("ip_origen", "127.0.0.1"))
    return {"pdf": pdf_bytes, "jpg": jpg_bytes}


def generate_hypothetical_case_pdf_jpg(
    sim_res: Dict[str, Any],
    user: Dict[str, Any],
) -> Dict[str, bytes]:
    """Generates PDF + 300 DPI JPG report for the Hypothetical Case Simulator."""
    lb = sim_res["linea_base_t0"]
    v = sim_res["vectores_t1"]
    d = sim_res["delta"]
    resp = sim_res["respuesta_y_escudo"]
    r2 = sim_res["seguimiento_rsh2"]

    curva_trs = "".join(
        f"<tr><td style='padding:3px; border:1px solid #cbd5e1;'>{pt['hito']}</td>"
        f"<td align='right' style='padding:3px; border:1px solid #cbd5e1;'>Q {pt['linea_base_t0_q']:,.2f}</td>"
        f"<td align='right' style='padding:3px; border:1px solid #cbd5e1; color:#047857;'><b>Q {pt['con_intervencion_q']:,.2f}</b></td>"
        f"<td align='right' style='padding:3px; border:1px solid #cbd5e1; color:#64748b;'>Q {pt['sin_intervencion_q']:,.2f}</td></tr>"
        for pt in sim_res["curva_trayectoria"]
    )

    html = f"""
    <html><body style="font-family: sans-serif; font-size: 8.6pt; color: #0f172a;">
      <div style="border-top: 5px solid #10b981; padding-top: 6px; margin-bottom: 8px;">
        <h2 style="margin:0; color:#065f46;">Informe Demostrativo — Simulador de Caso Hipotético DELTA & RSH2</h2>
        <div style="font-size:7.6pt; color:#475569;">Trazabilidad Longitudinal: Línea Base RSH T0 → Choque EDAN T1 → Ruta + Descuento ESCUDO → RSH2 ({r2['dias_seguimiento']} días)</div>
      </div>

      <table style="width:100%; border-collapse:collapse; font-size:8pt; margin-bottom:8px;">
        <tr style="background:#d1fae5;">
          <th style="padding:4px; border:1px solid #cbd5e1;">Línea Base T0</th>
          <th style="padding:4px; border:1px solid #cbd5e1;">Delta Calculada</th>
          <th style="padding:4px; border:1px solid #cbd5e1;">Ruta Asignada</th>
          <th style="padding:4px; border:1px solid #cbd5e1;">Descuento ESCUDO</th>
          <th style="padding:4px; border:1px solid #cbd5e1;">Resultado RSH2</th>
        </tr>
        <tr>
          <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{lb['estrato_t0']}</b><br/>Q {lb['ingreso_mensual_t0_q']:,.2f} ({'Agrícola' if lb['es_agricola'] else 'No Agrícola'})</td>
          <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>Cód. {d['delta_cod']}/3 · {d['delta_pct']}%</b><br/>{d['nivel_delta']}</td>
          <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{resp['codigo_corto']}</b><br/>Bruto Q {resp['costo_bruto_q']:,.2f}</td>
          <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>- Q {resp['escudo_descuento_aplicado_q']:,.2f}</b><br/>Neto Q {resp['costo_neto_q']:,.2f}</td>
          <td align="center" style="padding:4px; border:1px solid #cbd5e1;"><b>{r2['estado_rsh2']}</b><br/>{r2['estrato_t3_rsh2']} ({r2['indice_recuperacion_pct']}%)</td>
        </tr>
      </table>

      <h4 style="margin:4px 0 3px 0; color:#065f46;">1. Los 4 Vectores Simulados y Pesos Normalizados</h4>
      <p style="margin:2px 0 6px 0; font-size:8pt;">
        Vivienda: <b>{v['viv']['pct']}% (Cód.{v['viv']['cod']})</b> · Ingresos: <b>{v['ing']['pct']}% (Cód.{v['ing']['cod']})</b> ·
        Cultivos/Activos: <b>{v['prod']['pct']}% (Cód.{v['prod']['cod']})</b> · Alimentación: <b>{v['alim']['pct']}% (Cód.{v['alim']['cod']})</b> ·
        Vector Resiliencia T0: <b>{lb['vector_resiliencia_t0']} pts</b>.
      </p>

      <h4 style="margin:4px 0 3px 0; color:#065f46;">2. Curva de Trayectoria Socioeconómica (0–180 Días · Con Intervención vs. Contrafactual)</h4>
      <table style="width:100%; border-collapse:collapse; font-size:7.8pt; margin-bottom:8px;">
        <tr style="background:#d1fae5;"><th align="left" style="padding:3px; border:1px solid #cbd5e1;">Hito Longitudinal</th><th align="right" style="padding:3px; border:1px solid #cbd5e1;">Línea Base T0</th><th align="right" style="padding:3px; border:1px solid #cbd5e1;">Con Paquete</th><th align="right" style="padding:3px; border:1px solid #cbd5e1;">Sin Intervención</th></tr>
        {curva_trs}
      </table>

      <div style="margin-top:8px; padding:5px; background:#f8fafc; border:1px solid #cbd5e1; font-size:7.2pt; color:#334155;">
        <b>Nota Metodológica:</b> {resp['escudo_nota']}. Simulación ejecutada por {user['username']} ({user['rol']}/{user['institucion']}). No altera <code>public.rsh_hogares</code> ni <code>public.rsh_personas</code>.
      </div>
    </body></html>
    """

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_htmlbox(pymupdf.Rect(28, 24, 567, 816), html)
    pdf_bytes = doc.tobytes()
    jpg_bytes = doc[0].get_pixmap(dpi=300).tobytes("jpeg")
    doc.close()

    append_audit_event(user["username"], user["rol"], user["institucion"], "EXPORT_SIMULADOR_HIPOTETICO_DELTA", f"Ruta {resp['ruta_cod']} · Delta {d['delta_pct']}%", user.get("ip_origen", "127.0.0.1"))
    return {"pdf": pdf_bytes, "jpg": jpg_bytes}



