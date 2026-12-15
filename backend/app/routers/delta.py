from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from app.engines.delta_engine import (
    analyze_delta,
    generate_sample_rsh2_xlsx,
    get_delta_household_detail,
    get_delta_map_layers,
    get_rsh2_history,
    ingest_rsh2_file,
    record_rsh2_followup,
    save_drawn_delta_footprint,
    simulate_hypothetical_case,
)
from app.engines.exporter import (
    build_forensic_seal,
    export_delta_csv_or_xlsx,
    generate_delta_gpkg,
    generate_delta_pdf_and_jpg,
    generate_ficha_individual_recuperacion_pdf_jpg,
    generate_hypothetical_case_pdf_jpg,
    render_delta_map_png,
)
from app.models import (
    BrujulaFootprintRequest,
    DeltaAnalyzeRequest,
    DeltaExportRequest,
    HypotheticalCaseRequest,
    Rsh2RecordRequest,
)
from app.security import get_current_user

router = APIRouter(prefix="/api/delta", tags=["DELTA P2 + RSH2"])


@router.post("/analyze")
def post_delta_analyze(req: DeltaAnalyzeRequest, user: Dict[str, Any] = Depends(get_current_user)):
    res = analyze_delta(req, user, include_all_rows=False)
    return res


@router.get("/map-layers")
def get_map_layers_delta(
    cod_muns: str = Query(default="1607,1909"),
    evento_id: str = Query(default="EVT-2026-POL-01"),
    entry_mode: str = Query(default="AUTO"),
    buffer_m: float = Query(default=1000.0, ge=0.0, le=25000.0),
    buffers_by_hazard: Optional[str] = Query(default=None),
    hazard_filter: str = Query(default="ALL"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    muns_list = [m.strip() for m in cod_muns.split(",") if m.strip()] or ["1607", "1909"]
    return get_delta_map_layers(
        muns_list, evento_id, entry_mode, buffer_m, hazard_filter, user, buffers_by_hazard=buffers_by_hazard
    )


@router.get("/household/{hogar_id}")
def get_delta_household(
    hogar_id: int,
    evento_id: str = Query(default="EVT-2026-POL-01"),
    entry_mode: str = Query(default="AUTO"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return get_delta_household_detail(hogar_id, evento_id, user, entry_mode=entry_mode)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/household/{hogar_id}/ficha/{fmt}")
def post_export_ficha_individual(
    hogar_id: int,
    fmt: str,
    evento_id: str = Query(default="EVT-2026-POL-01"),
    entry_mode: str = Query(default="AUTO"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    fmt_l = fmt.lower()
    if fmt_l not in ("pdf", "jpg"):
        raise HTTPException(status_code=400, detail="La Ficha Individual de Recuperación soporta PDF o JPG.")
    try:
        detail = get_delta_household_detail(hogar_id, evento_id, user, entry_mode=entry_mode)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    dummy_req = DeltaAnalyzeRequest(cod_muns=[detail["hogar"]["cod_mun"]], evento_id=evento_id)
    seal = build_forensic_seal("DELTA (P2) · Ficha Individual", dummy_req, user, detail["evento"]["corte_id"])
    rendered = generate_ficha_individual_recuperacion_pdf_jpg(detail, seal, user)
    if fmt_l == "pdf":
        return Response(
            content=rendered["pdf"],
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="MERC_DELTA_Ficha_Hogar_{hogar_id}_{evento_id}.pdf"'},
        )
    return Response(
        content=rendered["jpg"],
        media_type="image/jpeg",
        headers={"Content-Disposition": f'attachment; filename="MERC_DELTA_Ficha_Hogar_{hogar_id}_{evento_id}_300DPI.jpg"'},
    )


@router.post("/simulate-case")
def post_simulate_hypothetical(req: HypotheticalCaseRequest, user: Dict[str, Any] = Depends(get_current_user)):
    return simulate_hypothetical_case(req)


@router.post("/simulate-case/export/{fmt}")
def post_export_hypothetical(fmt: str, req: HypotheticalCaseRequest, user: Dict[str, Any] = Depends(get_current_user)):
    fmt_l = fmt.lower()
    if fmt_l not in ("pdf", "jpg"):
        raise HTTPException(status_code=400, detail="El informe del Simulador soporta PDF o JPG.")
    sim_res = simulate_hypothetical_case(req)
    rendered = generate_hypothetical_case_pdf_jpg(sim_res, user)
    if fmt_l == "pdf":
        return Response(
            content=rendered["pdf"],
            media_type="application/pdf",
            headers={"Content-Disposition": 'attachment; filename="MERC_DELTA_Caso_Hipotetico_RSH2.pdf"'},
        )
    return Response(
        content=rendered["jpg"],
        media_type="image/jpeg",
        headers={"Content-Disposition": 'attachment; filename="MERC_DELTA_Caso_Hipotetico_RSH2_300DPI.jpg"'},
    )


@router.post("/rsh2/record")
def post_record_rsh2(req: Rsh2RecordRequest, user: Dict[str, Any] = Depends(get_current_user)):
    try:
        return record_rsh2_followup(req, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/rsh2/ingest")
async def post_ingest_rsh2(
    evento_id: str = Form(default="EVT-2026-POL-01"),
    file: UploadFile = File(...),
    user: Dict[str, Any] = Depends(get_current_user),
):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no puede importar mediciones RSH2.")
    content = await file.read()
    try:
        return ingest_rsh2_file(file.filename or "rsh2.xlsx", content, evento_id, user)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/rsh2/sample-xlsx")
def get_sample_rsh2_xlsx(
    cod_muns: str = Query(default="1607,1909"),
    evento_id: str = Query(default="EVT-2026-POL-01"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no puede descargar plantillas nominales RSH2.")
    muns_list = [m.strip() for m in cod_muns.split(",") if m.strip()] or ["1607", "1909"]
    data = generate_sample_rsh2_xlsx(muns_list, evento_id=evento_id)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Plantilla_Seguimiento_RSH2_{evento_id}.xlsx"'},
    )


@router.get("/rsh2/history/{hogar_id}")
def get_rsh2_household_history(
    hogar_id: int,
    evento_id: str = Query(default="EVT-2026-POL-01"),
    user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return get_rsh2_history(hogar_id, evento_id, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/footprint/drawn")
def post_delta_drawn_footprint(req: BrujulaFootprintRequest, user: Dict[str, Any] = Depends(get_current_user)):
    try:
        return {"footprint": save_drawn_delta_footprint(req, user)}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/export/{fmt}")
def post_export_delta(fmt: str, req: DeltaExportRequest, user: Dict[str, Any] = Depends(get_current_user)):
    fmt_l = fmt.lower()
    kind = req.output_kind
    if user["rol"] == "visualizador" and kind == "TABLERO_DELTA_RSH2" and fmt_l in ("csv", "xlsx"):
        raise HTTPException(
            status_code=403,
            detail="RBAC: El rol 'visualizador' no puede descargar la matriz nominal por hogar de DELTA en CSV/XLSX.",
        )

    delta_res = analyze_delta(req.analysis, user, include_all_rows=True)
    corte_id = delta_res["evento"]["corte_id"]
    seal = build_forensic_seal(f"DELTA (P2) · {kind}", req.analysis, user, corte_id)

    fname_prefix = {
        "TABLERO_DELTA_RSH2": f"MERC_DELTA_RSH2_{req.analysis.evento_id}",
        "MATRIZ_COMUNITARIA_PRODUCTIVA": f"MERC_DELTA_Matriz_Comunitaria_Productiva_{req.analysis.evento_id}",
    }[kind]

    try:
        if fmt_l in ("csv", "xlsx"):
            data = export_delta_csv_or_xlsx(kind, delta_res, seal, user, fmt_l, extra_test_cell=req.sanitize_test_payload)
            media = "text/csv; charset=utf-8" if fmt_l == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            return Response(
                content=data,
                media_type=media,
                headers={"Content-Disposition": f'attachment; filename="{fname_prefix}.{fmt_l}"'},
            )
        if fmt_l in ("pdf", "jpg"):
            map_layers = get_delta_map_layers(
                req.analysis.cod_muns,
                req.analysis.evento_id,
                req.analysis.entry_mode,
                req.analysis.buffer_m,
                req.analysis.hazard_filter,
                user,
                buffers_by_hazard=req.analysis.buffers_by_hazard,
            )
            map_png = render_delta_map_png(map_layers, is_visualizador=(user["rol"] == "visualizador"))
            rendered = generate_delta_pdf_and_jpg(kind, delta_res, map_png, seal, user)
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
            gpkg_bytes = generate_delta_gpkg(kind, req.analysis.cod_muns, req.analysis.evento_id, delta_res, user)
            return Response(
                content=gpkg_bytes,
                media_type="application/geopackage+sqlite3",
                headers={"Content-Disposition": f'attachment; filename="{fname_prefix}_EPSG32616.gpkg"'},
            )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error exportando DELTA {fmt}: {exc}") from exc

    raise HTTPException(status_code=400, detail=f"Formato no soportado: {fmt}")
