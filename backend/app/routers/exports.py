from typing import Any, Dict
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from app.engines.cross_engine import analyze_radar, get_fichas_zona_y_traslape, get_mi_comunidad_ficha
from app.engines.exporter import (
    build_forensic_seal,
    generate_boleta_edan,
    generate_gpkg,
    generate_lpav_csv,
    generate_lpav_xlsx,
    generate_pdf_and_jpg,
    render_mi_comunidad_map_png,
)
from app.models import RadarExportRequest
from app.security import get_current_user

router = APIRouter(prefix="/api/radar/export", tags=["UnifiedReportAndGpkgExporter"])


@router.post("/{fmt}")
def export_radar(fmt: str, req: RadarExportRequest, user: Dict[str, Any] = Depends(get_current_user)):
    fmt_l = fmt.lower()
    is_vis = user["rol"] == "visualizador"
    if is_vis and fmt_l in ("csv", "xlsx", "boleta-edan-csv", "boleta-edan-xlsx"):
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' solo puede exportar reportes agregados PDF/JPG y GPKG sin puntos de vivienda.")

    analysis_res = analyze_radar(req.analysis, user)
    rows = analysis_res["filtered_rows_internal"]
    seal = build_forensic_seal("RADAR (P1)", req.analysis, user, req.corte_id or "CORTE-VIVO")

    try:
        if fmt_l == "csv":
            data = generate_lpav_csv(rows, seal, user, extra_test_cell=req.sanitize_test_payload)
            return Response(content=data, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="MERC_RADAR_LPAV_{req.analysis.evento_id}.csv"'})
        if fmt_l == "xlsx":
            data = generate_lpav_xlsx(rows, seal, user)
            return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="MERC_RADAR_LPAV_{req.analysis.evento_id}.xlsx"'})
        if fmt_l == "boleta-edan-csv":
            data = generate_boleta_edan(rows, seal, user, "csv")
            return Response(content=data, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="Boleta_PreCargada_EDAN_FIDA_{req.analysis.evento_id}.csv"'})
        if fmt_l == "boleta-edan-xlsx":
            data = generate_boleta_edan(rows, seal, user, "xlsx")
            return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="Boleta_PreCargada_EDAN_FIDA_{req.analysis.evento_id}.xlsx"'})
        if fmt_l in ("pdf", "jpg"):
            title = "Reporte Ejecutivo RADAR (P1)"
            extra_html = ""
            community_map_png = None
            if req.report_kind == "MI_COMUNIDAD" and req.cod_mun_comunidad and req.ig6_cod_poblado:
                mc = get_mi_comunidad_ficha(
                    req.cod_mun_comunidad,
                    req.ig6_cod_poblado,
                    user,
                    buffer_m=req.analysis.buffer_m,
                    hazard_filter=req.analysis.hazard_filter,
                    buffers_by_hazard=req.analysis.buffers_by_hazard,
                )
                com = mc.get("comunidad") or {}
                title = f"Ficha P1 'Mi Comunidad': {com.get('ig6_lugar_poblado', req.ig6_cod_poblado)}"
                rt = mc.get("ruta_evacuacion") or {}
                rt_desc = (
                    f"{rt.get('nombre_plantel')} ({rt.get('tiempo_multimodal_min')} min · {rt.get('caminata_acceso_m', 0)} m off-road)"
                    if rt.get("nombre_plantel")
                    else rt.get("estado_evacuacion", "Evaluar en campo")
                )
                geom_desc = (
                    "Polígono Oficial INE (poblados_ine)"
                    if com.get("origen_geometria") == "POBLADOS_INE"
                    else ("Voronoi 75m (<3 pts)" if com.get("es_voronoi_lt3") else "ConcaveHull + 75m")
                )
                extra_html = (
                    f"<p style='margin:2px 0; font-size:8pt;'><b>Comunidad:</b> {com.get('ig6_lugar_poblado')} [{req.ig6_cod_poblado}] · "
                    f"<b>Geometría:</b> {geom_desc} · "
                    f"<b>Evacuación:</b> {rt_desc}</p>"
                )
                community_map_png = render_mi_comunidad_map_png(com, mc.get("cartografia") or {}, rt)
                analysis_res = {
                    **analysis_res,
                    "kpis": mc["kpis"],
                    "exclusive_hazard_partition": mc["exclusive_hazard_partition"],
                    "shelters_and_routing": {
                        **analysis_res["shelters_and_routing"],
                        "rutas_multimodales": [rt] if rt else analysis_res["shelters_and_routing"]["rutas_multimodales"],
                    },
                }
            elif req.report_kind == "FICHAS_ZONA":
                fz = get_fichas_zona_y_traslape(req.analysis.cod_muns, user)
                title = "Fichas Consolidadas por Zona (ST_Union) + Traslape Multi-Amenaza"
                z_items = "".join(
                    f"<li>{z['municipio']} [{z['cod_mun']}] · {z['tipo_amenaza']} ({z['nivel_severidad']}): {z['hogares']} hog / {z['personas']} pers / {z['area_ha']} ha</li>"
                    for z in fz["fichas_zona"]
                )
                tr = fz["ficha_especial_traslape"]
                extra_html = f"<h4>Fichas ST_Union</h4><ul>{z_items}</ul><p><b>⚡ Traslape Multi-Amenaza:</b> {tr['hogares_traslape']} hog / {tr['personas_traslape']} pers.</p>"

            rendered = generate_pdf_and_jpg(title, analysis_res, seal, user, extra_sections_html=extra_html, community_map_png=community_map_png)
            if fmt_l == "pdf":
                return Response(content=rendered["pdf"], media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="MERC_RADAR_{req.report_kind}.pdf"'})
            return Response(content=rendered["jpg"], media_type="image/jpeg", headers={"Content-Disposition": f'attachment; filename="MERC_RADAR_{req.report_kind}_300DPI.jpg"'})
        if fmt_l == "gpkg":
            data = generate_gpkg(req.analysis.cod_muns, user)
            return Response(content=data, media_type="application/geopackage+sqlite3", headers={"Content-Disposition": f'attachment; filename="MERC_RADAR_EPSG32616.gpkg"'})
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    raise HTTPException(status_code=400, detail=f"Formato de exportación no soportado: {fmt}")
