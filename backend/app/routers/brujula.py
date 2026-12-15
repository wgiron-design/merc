from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from app.engines.brujula_engine import (
    analyze_brujula,
    get_brujula_household_members,
    get_brujula_map_layers,
    save_drawn_brujula_footprint,
)
from app.engines.edan_correlator import (
    generate_sample_edan_xlsx,
    ingest_edan_file,
    list_ambiguous_and_batches,
    resolve_ambiguous_match,
    simulate_edan_match,
)
from app.engines.exporter import (
    build_forensic_seal,
    export_brujula_csv_or_xlsx,
    generate_brujula_gpkg,
    generate_brujula_pdf_and_jpg,
    render_brujula_tactical_map_png,
)
from app.models import (
    BrujulaAnalyzeRequest,
    BrujulaExportRequest,
    BrujulaFootprintRequest,
    EdanSimulateMatchRequest,
    ResolveAmbiguousRequest,
)
from app.security import get_current_user

router = APIRouter(prefix="/api/brujula", tags=["BRÚJULA P1"])


@router.post("/analyze")
def post_brujula_analyze(req: BrujulaAnalyzeRequest, user: Dict[str, Any] = Depends(get_current_user)):
    res = analyze_brujula(req, user)
    res.pop("active_rows_internal", None)
    res.pop("ne_rows_internal", None)
    res.pop("universe_internal", None)
    return res


@router.get("/map-layers")
def get_map_layers_brujula(
    cod_muns: str = Query(default="1607,1909"),
    evento_id: str = Query(default="EVT-2026-POL-01"),
    corte_id: Optional[str] = Query(default=None),
    buffer_m: float = Query(default=1000.0, ge=0.0, le=25000.0),
    buffers_by_hazard: Optional[str] = Query(default=None),
    hazard_filter: str = Query(default="ALL"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    muns_list = [m.strip() for m in cod_muns.split(",") if m.strip()] or ["1607", "1909"]
    return get_brujula_map_layers(
        muns_list, evento_id, corte_id, buffer_m, hazard_filter, user, buffers_by_hazard=buffers_by_hazard
    )


@router.get("/household/{hogar_id}/members")
def get_household_members_brujula(
    hogar_id: int,
    evento_id: str = Query(default="EVT-2026-POL-01"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return get_brujula_household_members(hogar_id, evento_id, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/ingest-edan")
async def post_ingest_edan(
    evento_id: str = Form(default="EVT-2026-POL-01"),
    default_cod_mun: str = Form(default="1607"),
    file: UploadFile = File(...),
    user: Dict[str, Any] = Depends(get_current_user),
):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no tiene permiso para importar boletas EDAN/FIDA.")
    content = await file.read()
    try:
        return ingest_edan_file(file.filename or "edan.xlsx", content, evento_id, default_cod_mun, user)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/sample-edan-xlsx")
def get_sample_edan_xlsx(
    cod_muns: str = Query(default="1607,1909"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no puede descargar lotes nominales de prueba.")
    muns_list = [m.strip() for m in cod_muns.split(",") if m.strip()] or ["1607", "1909"]
    data = generate_sample_edan_xlsx(muns_list)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="Lote_Demo_EDAN_FIDA_MultiLlave.xlsx"'},
    )


@router.get("/ambiguous")
def get_ambiguous_list(
    evento_id: str = Query(default="EVT-2026-POL-01"),
    cod_muns: str = Query(default="1607,1909"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    muns_list = [m.strip() for m in cod_muns.split(",") if m.strip()] or ["1607", "1909"]
    return list_ambiguous_and_batches(evento_id, muns_list, user)


@router.post("/ambiguous/{edan_id}/resolve")
def post_resolve_ambiguous(
    edan_id: int,
    req: ResolveAmbiguousRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return resolve_ambiguous_match(edan_id, req, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/simulate-match")
def post_simulate_match(req: EdanSimulateMatchRequest, user: Dict[str, Any] = Depends(get_current_user)):
    return simulate_edan_match(req, user)


@router.post("/footprint/drawn")
def post_drawn_footprint(req: BrujulaFootprintRequest, user: Dict[str, Any] = Depends(get_current_user)):
    try:
        return {"footprint": save_drawn_brujula_footprint(req, user)}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/export/{fmt}")
def post_export_brujula(
    fmt: str,
    req: BrujulaExportRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    fmt_l = fmt.lower()
    kind = req.output_kind
    if user["rol"] == "visualizador" and kind in ("LFHE", "NE") and fmt_l in ("csv", "xlsx"):
        raise HTTPException(
            status_code=403,
            detail="RBAC: El rol 'visualizador' no puede descargar padrones nominales LFHE o Nómina de Emergencia en CSV/XLSX.",
        )

    brujula_res = analyze_brujula(req.analysis, user)
    corte_id = brujula_res["evento"]["corte_id"]
    seal = build_forensic_seal(f"BRÚJULA (P1) · {kind}", req.analysis, user, corte_id)

    fname_prefix = {
        "LFHE": f"MERC_BRUJULA_LFHE_{req.analysis.evento_id}",
        "NE": f"MERC_BRUJULA_Nomina_Emergencia_NE_{req.analysis.evento_id}",
        "COE_MUNICIPAL": f"MERC_BRUJULA_Tarjeta_COE_Municipal_{req.analysis.evento_id}",
    }[kind]

    try:
        if fmt_l in ("csv", "xlsx"):
            data = export_brujula_csv_or_xlsx(
                kind, brujula_res, seal, user, fmt_l, extra_test_cell=req.sanitize_test_payload
            )
            media = "text/csv; charset=utf-8" if fmt_l == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            return Response(
                content=data,
                media_type=media,
                headers={"Content-Disposition": f'attachment; filename="{fname_prefix}.{fmt_l}"'},
            )
        if fmt_l in ("pdf", "jpg"):
            map_layers = get_brujula_map_layers(
                req.analysis.cod_muns,
                req.analysis.evento_id,
                corte_id,
                req.analysis.buffer_m,
                req.analysis.hazard_filter,
                user,
                buffers_by_hazard=req.analysis.buffers_by_hazard,
            )
            map_png = render_brujula_tactical_map_png(
                map_layers,
                anomalies_only=req.overlay.anomalies_only,
                show_radar_outline=req.overlay.show_radar_outline,
                show_real_footprint=req.overlay.show_real_footprint,
            )
            rendered = generate_brujula_pdf_and_jpg(kind, brujula_res, map_png, seal, user)
            if fmt_l == "pdf":
                return Response(
                    content=rendered["pdf"],
                    media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{fname_prefix}.pdf"'},
                )
            return Response(
                content=rendered["jpg"],
                media_type="image/jpeg",
                headers={"Content-Disposition": f'attachment; filename="{fname_prefix}_300DPI.jpg"'},
            )
        if fmt_l == "gpkg":
            data = generate_brujula_gpkg(kind, req.analysis.cod_muns, req.analysis.evento_id, brujula_res, user)
            return Response(
                content=data,
                media_type="application/geopackage+sqlite3",
                headers={"Content-Disposition": f'attachment; filename="{fname_prefix}_EPSG32616.gpkg"'},
            )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    raise HTTPException(status_code=400, detail=f"Formato no soportado: {fmt}")
