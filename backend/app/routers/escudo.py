from typing import Any, Dict
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from app.engines.escudo_engine import (
    analyze_escudo,
    get_escudo_household_members,
    list_triggers,
    save_batch_state,
    unlock_batch_listado,
    update_trigger,
)
from app.engines.exporter import (
    build_forensic_seal,
    export_escudo_csv_or_xlsx,
    generate_boleta_edan,
    generate_escudo_gpkg,
    generate_escudo_pdf_and_jpg,
    render_escudo_map_png,
)
from app.engines.ollama_connector import check_ollama_health, generate_escudo_interpretation
from app.models import (
    EscudoAnalyzeRequest,
    EscudoBatchSaveRequest,
    EscudoExportRequest,
    EscudoUnlockRequest,
    OllamaInterpretRequest,
    TriggerUpdateRequest,
)
from app.routers.radar import get_map_layers
from app.security import get_current_user

router = APIRouter(prefix="/api/escudo", tags=["ESCUDO P2"])


@router.get("/ollama-health")
async def get_ollama_health(user: Dict[str, Any] = Depends(get_current_user)):
    return await check_ollama_health()


@router.post("/ollama-interpret")
async def post_ollama_interpret(req: OllamaInterpretRequest, user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] == "visualizador":
        raise HTTPException(
            status_code=403,
            detail="RBAC: El rol 'visualizador' no puede ejecutar generación analítica IA.",
        )
    escudo_res = analyze_escudo(req.analysis, {**user, "rol": "analista_tecnico"}, include_all_rows=False)
    try:
        return await generate_escudo_interpretation(
            escudo_res, user, persist_in_activation=req.persist_in_activation
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Conector Ollama local no respondió en el límite operativo ({type(exc).__name__}).",
        ) from exc


@router.get("/triggers")
def get_triggers(user: Dict[str, Any] = Depends(get_current_user)):
    return {"triggers": list_triggers()}


@router.put("/triggers/{tipo_amenaza}")
def put_trigger(
    tipo_amenaza: str,
    payload: TriggerUpdateRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        return {"trigger": update_trigger(tipo_amenaza, payload, user)}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/analyze")
def post_escudo_analyze(req: EscudoAnalyzeRequest, user: Dict[str, Any] = Depends(get_current_user)):
    res = analyze_escudo(req, user, include_all_rows=False)
    return res


@router.post("/batch-state")
def post_escudo_batch_state(req: EscudoBatchSaveRequest, user: Dict[str, Any] = Depends(get_current_user)):
    try:
        return save_batch_state(req, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        msg = str(exc)
        status = 409 if "LISTADO_BLOQUEADO" in msg else 400
        raise HTTPException(status_code=status, detail=msg) from exc


@router.post("/unlock-listado")
def post_escudo_unlock_listado(req: EscudoUnlockRequest, user: Dict[str, Any] = Depends(get_current_user)):
    try:
        return unlock_batch_listado(req, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/household/{hogar_id}/members")
def get_household_members_escudo(hogar_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    try:
        return get_escudo_household_members(hogar_id, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/export/{fmt}")
def post_export_escudo(
    fmt: str,
    req: EscudoExportRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    fmt_l = fmt.lower()
    kind = req.output_kind

    if user["rol"] == "visualizador":
        if kind == "NOMINA_ANTICIPATORIA_NA" and fmt_l in ("csv", "xlsx"):
            raise HTTPException(
                status_code=403,
                detail="RBAC: El rol 'visualizador' no puede descargar la Nómina Anticipatoria (NA) en CSV/XLSX.",
            )
        if fmt_l in ("boleta-edan-xlsx", "boleta-edan-csv"):
            raise HTTPException(
                status_code=403,
                detail="RBAC: El rol 'visualizador' no puede descargar boletas nominales pre-cargadas EDAN/FIDA.",
            )

    escudo_res = analyze_escudo(req.analysis, user, include_all_rows=True)
    corte_id = escudo_res["evento"]["corte_id"]
    seal = build_forensic_seal(f"ESCUDO (P2) · {kind}", req.analysis, user, corte_id)

    if fmt_l in ("boleta-edan-xlsx", "boleta-edan-csv"):
        b_fmt = "csv" if fmt_l.endswith("csv") else "xlsx"
        rows = escudo_res.get("na_filtered_internal") or escudo_res.get("rows_internal") or []
        try:
            data = generate_boleta_edan(rows, seal, user, fmt=b_fmt)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        media = "text/csv; charset=utf-8" if b_fmt == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return Response(
            content=data,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="MERC_ESCUDO_Boleta_PreCargada_EDAN.{b_fmt}"'},
        )

    fname_prefix = {
        "BOLETIN_ACTA_MERC_PSA": f"MERC_ESCUDO_Boletin_Acta_MERC_PSA_{req.analysis.evento_id}",
        "NOMINA_ANTICIPATORIA_NA": f"MERC_ESCUDO_Nomina_Anticipatoria_NA_{req.analysis.evento_id}",
    }[kind]

    narrativa = req.narrativa_ia_texto or escudo_res["activacion_vigente"].get("narrativa_ia_texto")
    firmas = req.acta_firmas.model_dump()

    try:
        if fmt_l in ("csv", "xlsx"):
            data = export_escudo_csv_or_xlsx(
                kind,
                escudo_res,
                seal,
                user,
                fmt_l,
                firmas,
                narrativa_ia=narrativa,
                extra_test_cell=req.sanitize_test_payload,
            )
            media = "text/csv; charset=utf-8" if fmt_l == "csv" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            return Response(
                content=data,
                media_type=media,
                headers={"Content-Disposition": f'attachment; filename="{fname_prefix}.{fmt_l}"'},
            )
        if fmt_l in ("pdf", "jpg"):
            map_layers = get_map_layers(
                cod_muns=",".join(req.analysis.cod_muns),
                buffer_m=req.analysis.buffer_m,
                buffers_by_hazard=req.analysis.buffers_by_hazard.model_dump_json() if req.analysis.buffers_by_hazard else None,
                hazard_filter=req.analysis.hazard_filter,
                user=user,
            )
            map_png = render_escudo_map_png(
                map_layers,
                escudo_res.get("rows_internal") or [],
                is_visualizador=(user["rol"] == "visualizador"),
            )
            res_docs = generate_escudo_pdf_and_jpg(kind, escudo_res, map_png, seal, user, firmas, narrativa_ia=narrativa)
            if fmt_l == "pdf":
                return Response(
                    content=res_docs["pdf"],
                    media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{fname_prefix}.pdf"'},
                )
            return Response(
                content=res_docs["jpg"],
                media_type="image/jpeg",
                headers={"Content-Disposition": f'attachment; filename="{fname_prefix}_300DPI.jpg"'},
            )
        if fmt_l == "gpkg":
            gpkg_bytes = generate_escudo_gpkg(kind, req.analysis.cod_muns, req.analysis.evento_id, escudo_res, user)
            return Response(
                content=gpkg_bytes,
                media_type="application/geopackage+sqlite3",
                headers={"Content-Disposition": f'attachment; filename="{fname_prefix}_EPSG32616.gpkg"'},
            )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error exportando ESCUDO {fmt}: {exc}") from exc

    raise HTTPException(status_code=400, detail=f"Formato no soportado: {fmt}")
