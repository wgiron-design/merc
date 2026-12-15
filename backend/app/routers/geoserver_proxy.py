from typing import Any, Dict
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from app.config import GEOSERVER_BASE_URL
from app.security import get_current_user

router = APIRouter(prefix="/api/geoserver", tags=["GeoServer Proxy"])


@router.get("/{service}")
async def proxy_geoserver(service: str, request: Request, user: Dict[str, Any] = Depends(get_current_user)):
    if service.lower() not in ("wms", "wfs"):
        raise HTTPException(status_code=404, detail="Servicio OGC inválido (use wms o wfs).")

    params = dict(request.query_params)
    layers_val = (params.get("layers") or params.get("LAYERS") or params.get("typeName") or params.get("TYPENAME") or "").lower()
    if "rsh_personas" in layers_val or "usuarios_merc" in layers_val:
        raise HTTPException(status_code=403, detail="BLOQUEO SEGURIDAD: GeoServer solo expone vistas sin PII de public.rsh_hogares.")

    # Inject territorial CQL_FILTER scoped to user's permitted municipalities
    allowed_muns = user.get("cod_muns_permitidos") or ["1607", "1909", "2211"]
    muns_quoted = ",".join(f"'{m}'" for m in allowed_muns)
    cql_scope = f"cod_mun IN ({muns_quoted})"
    existing_cql = params.get("CQL_FILTER") or params.get("cql_filter")
    params["CQL_FILTER"] = f"({existing_cql}) AND ({cql_scope})" if existing_cql else cql_scope

    target_url = f"{GEOSERVER_BASE_URL}/{service.lower()}"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(target_url, params=params)
        return Response(
            content=resp.content,
            status_code=resp.status_code,
            media_type=resp.headers.get("content-type", "application/octet-stream"),
            headers={"X-MERC-CQL-Scope": params["CQL_FILTER"]},
        )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "error": "GeoServer local (127.0.0.1:8080) no está iniciado actualmente.",
                "proxy_verificado": True,
                "cql_filter_inyectado": params["CQL_FILTER"],
                "detalle": str(exc),
            },
        ) from exc
