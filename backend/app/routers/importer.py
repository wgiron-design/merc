import csv
import io
import uuid
from typing import Any, Dict, List
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from app.db import get_conn
from app.engines.exporter import sanitize_csv_cell
from app.engines.spatial_importer import (
    connect_wfs_layer,
    explore_wfs_capabilities,
    process_uploaded_layer,
    record_quarantine,
    upload_shapefile_unified,
    validate_coordinate_pair,
)
from app.models import CoordValidateRequest, WfsCapabilitiesRequest, WfsConnectRequest
from app.security import append_audit_event, get_current_user

router = APIRouter(prefix="/api/importer", tags=["UniversalSpatialImporter"])


@router.post("/validate-coords")
def post_validate_coords(req: CoordValidateRequest, user: Dict[str, Any] = Depends(get_current_user)):
    res = validate_coordinate_pair(req.x, req.y)
    if not res["valid"] and req.persist_quarantine:
        lote = f"VALID-{uuid.uuid4().hex[:6].upper()}"
        record_quarantine(lote, req.entidad, 1, req.x, req.y, res["motivo"], {"actor": user["username"]})
    return res


@router.post("/upload")
async def post_upload_layer(
    entidad: str = Form(default="AMENAZAS"),
    file: UploadFile = File(...),
    user: Dict[str, Any] = Depends(get_current_user),
):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no tiene permiso para importar capas.")
    content = await file.read()
    try:
        summary = process_uploaded_layer(file.filename or "capa.geojson", content, entidad, user)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return summary


@router.post("/wfs/capabilities")
def post_wfs_capabilities(req: WfsCapabilitiesRequest, user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no tiene permiso para explorar servicios WFS.")
    try:
        return explore_wfs_capabilities(req.connection_url)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/wfs/connect")
def post_wfs_connect(req: WfsConnectRequest, user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no tiene permiso para conectar capas WFS.")
    try:
        return connect_wfs_layer(req, user)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/shape/upload")
async def post_shape_upload_unified(
    nombre: str = Form(default="Shapefile Externo"),
    tipo_amenaza: str = Form(default="INUNDACION"),
    nivel_severidad: str = Form(default="ALTA"),
    persistencia: str = Form(default="TEMPORAL"),
    buffer_m: float = Form(default=0.0),
    clip_to_muns: bool = Form(default=True),
    cod_muns: str = Form(default="1607,1909"),
    files: List[UploadFile] = File(...),
    user: Dict[str, Any] = Depends(get_current_user),
):
    if user["rol"] == "visualizador":
        raise HTTPException(status_code=403, detail="RBAC: El rol 'visualizador' no tiene permiso para agregar Shapefiles.")
    if tipo_amenaza not in ("INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO"):
        raise HTTPException(status_code=400, detail="Tipo de amenaza inválido.")
    if nivel_severidad not in ("ALTA", "MEDIA", "BAJA"):
        raise HTTPException(status_code=400, detail="Nivel de severidad inválido.")
    if persistencia not in ("TEMPORAL", "PERMANENTE"):
        raise HTTPException(status_code=400, detail="Persistencia inválida.")

    files_data = []
    for uf in files:
        files_data.append((uf.filename or "capa.bin", await uf.read()))

    muns_list = [m.strip() for m in cod_muns.split(",") if m.strip()]
    try:
        return upload_shapefile_unified(
            files_data=files_data,
            nombre=nombre,
            tipo_amenaza=tipo_amenaza,
            nivel_severidad=nivel_severidad,
            persistencia=persistencia,
            buffer_m=buffer_m,
            clip_to_muns=clip_to_muns,
            cod_muns=muns_list,
            user=user,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/quarantine")
def list_quarantine(user: Dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT cuarentena_id, lote_id, entidad, fila_origen, x_recibido, y_recibido, motivo, creado_en
                FROM public.cuarentena_importacion
                ORDER BY cuarentena_id DESC
                LIMIT 100;
                """
            )
            return {"items": cur.fetchall()}


@router.get("/quarantine/csv")
def download_quarantine_csv(user: Dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT cuarentena_id, lote_id, entidad, fila_origen, x_recibido, y_recibido, motivo, creado_en
                FROM public.cuarentena_importacion
                ORDER BY cuarentena_id DESC
                LIMIT 500;
                """
            )
            rows = cur.fetchall()
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["cuarentena_id", "lote_id", "entidad", "fila_origen", "x_recibido", "y_recibido", "motivo", "creado_en"])
    for r in rows:
        w.writerow([sanitize_csv_cell(r[k]) for k in ("cuarentena_id", "lote_id", "entidad", "fila_origen", "x_recibido", "y_recibido", "motivo", "creado_en")])
    return Response(
        content=("\ufeff" + buf.getvalue()).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="MERC_Cuarentena_Importador.csv"'},
    )


@router.post("/approve/{trazo_id}")
def approve_proposed_layer(trazo_id: int, user: Dict[str, Any] = Depends(get_current_user)):
    if user["rol"] != "admin":
        raise HTTPException(status_code=403, detail="Solo el rol 'admin' puede aprobar capas PROPUESTA a VIGENTE.")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE public.trazos_amenaza_usuario SET estado_aprobacion = 'VIGENTE' WHERE trazo_id = %s RETURNING trazo_id, nombre;",
                (trazo_id,),
            )
            row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Trazo propuesto no encontrado.")
    append_audit_event(user["username"], user["rol"], user["institucion"], "APROBACION_CAPA_VIGENTE", f"Aprobado Trazo #{trazo_id} ({row['nombre']}) a VIGENTE.", user["ip_origen"])
    return {"approved": trazo_id, "estado_aprobacion": "VIGENTE"}
