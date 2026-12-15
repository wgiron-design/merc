import json
import re
import time
from typing import Any, Dict, Optional
import httpx
from app.config import (
    OLLAMA_BASE_URL,
    OLLAMA_GENERATE_TIMEOUT_S,
    OLLAMA_HEALTH_TIMEOUT_S,
    OLLAMA_MODEL,
)
from app.db import get_conn
from app.security import append_audit_event

_PII_CUI_RE = re.compile(r"\b\d{13}\b")
_FORBIDDEN_PII_MARKERS = ("titular_visible", "cui_visible", "hogar_id:", "titular_nombre", "personas_id")


async def check_ollama_health(
    base_url: Optional[str] = None,
    timeout_s: float = OLLAMA_HEALTH_TIMEOUT_S,
) -> Dict[str, Any]:
    """Asynchronously checks local Ollama availability within a strict 500ms budget."""
    url = (base_url or OLLAMA_BASE_URL).rstrip("/")
    t0 = time.perf_counter()
    try:
        timeout = httpx.Timeout(timeout_s, connect=min(timeout_s, 0.35))
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(f"{url}/api/tags")
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if resp.status_code != 200:
                return {
                    "online": False,
                    "hide_card": True,
                    "model": OLLAMA_MODEL,
                    "model_available": False,
                    "latency_ms": latency_ms,
                    "detail": f"HTTP {resp.status_code} desde Ollama",
                }
            data = resp.json()
            models = [m.get("name", "") for m in (data.get("models") or [])]
            has_model = any(m == OLLAMA_MODEL or m.startswith(OLLAMA_MODEL.split(":")[0]) for m in models)
            return {
                "online": True,
                "hide_card": False,
                "model": OLLAMA_MODEL,
                "model_available": has_model,
                "models_detected": models[:6],
                "latency_ms": latency_ms,
                "zero_pii_policy": True,
            }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        return {
            "online": False,
            "hide_card": True,
            "model": OLLAMA_MODEL,
            "model_available": False,
            "latency_ms": latency_ms,
            "detail": f"Ollama local no disponible ({type(exc).__name__})",
        }


def build_zero_pii_prompt(escudo_res: Dict[str, Any]) -> str:
    """Builds an executive analytical prompt strictly from non-PII statistical aggregates."""
    evt = escudo_res["evento"]
    trig = escudo_res["trigger_convergente"]
    mk = escudo_res["mirror_radar"]["kpis"]
    et = escudo_res["priorizacion_etica"]["resumen"]
    fin = escudo_res["asignacion_resumen"]
    act = escudo_res["activacion_vigente"]

    top_pobs = [
        f"{p['municipio']} / {p['ig6_lugar_poblado']} ({p['hogares']} hog.)"
        for p in (escudo_res["mirror_radar"].get("poblados_drilldown") or [])[:5]
    ]

    prompt = (
        "Eres el asistente analítico institucional de la Plataforma MERC (MIDES, MAGA, CONRED) de Guatemala. "
        "Redacta en español claro, conciso y técnico (máximo 130 palabras, sin viñetas inventadas ni cifras externas) "
        "una recomendación operativa para el Acta Digital de Activación Anticipatoria ESCUDO con estos agregados oficiales SIN PII:\n"
        f"- Evento: {evt['evento_id']} ({evt['nombre']}), Flujo={evt['flujo']}, Corte RADAR={evt['corte_id']}\n"
        f"- Ámbito municipios (códigos): {', '.join(escudo_res['cod_muns'])}\n"
        f"- Trigger técnico ({trig['fuente_oficial']}): {trig['regla_umbral']} | Ventana: {trig['ventana_valor']} {trig['ventana_unidad']} | Umbral LPA-V >= {trig['umbral_lpav_min']}\n"
        f"- Exposición espejo RADAR: {mk['hogares_unicos']} hogares ({mk['personas_unicas']} personas), "
        f"{mk['nucleo_hogares']} en núcleo, {mk['traslape_hogares']} multi-amenaza, {mk['cultivos_ha']} ha ({mk['cultivos_mz']} mz) de cultivos.\n"
        f"- Vulnerabilidad ética: {et['hogares_pobreza_extrema']} pobreza extrema, {et['hogares_con_ninez']} con niñez (Ley PINA), "
        f"{et['hogares_jefatura_femenina']} jefatura femenina [Demo], {et['hogares_con_discapacidad']} con discapacidad [Demo].\n"
        f"- Albergues y rutas: capacidad Esfera apta={mk['capacidad_esfera_apta']} plazas, déficit={mk['deficit_albergues']}, comunidades aisladas={mk['comunidades_aisladas_count']}.\n"
        f"- Finanzas ESCUDO ({fin['modo_presupuesto']}, acumulable={fin['acumulable']}): demanda total Q {fin['demanda_total_q']:,.2f}, "
        f"cubierto Q {fin['cubierto_q']:,.2f}, brecha Q {fin['brecha_financiera_q']:,.2f}, estado={act['estado_lote']}.\n"
        f"- Principales comunidades: {'; '.join(top_pobs) or 'N/A'}.\n"
        "Enfatiza prioridad ética, brecha financiera por gestionar y coordinación logística MIDES-MAGA-CONRED."
    )

    low = prompt.lower()
    for marker in _FORBIDDEN_PII_MARKERS:
        if marker in low:
            raise ValueError(f"Violación política Cero PII detectada en prompt Ollama: {marker}")
    if _PII_CUI_RE.search(prompt):
        raise ValueError("Violación política Cero PII detectada en prompt Ollama: patrón de CUI de 13 dígitos.")
    return prompt


async def generate_escudo_interpretation(
    escudo_res: Dict[str, Any],
    user: Dict[str, Any],
    persist_in_activation: bool = True,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Runs asynchronous local Ollama inference (llama3.2:latest) strictly without PII."""
    prompt = build_zero_pii_prompt(escudo_res)
    url = (base_url or OLLAMA_BASE_URL).rstrip("/")
    t0 = time.perf_counter()

    timeout = httpx.Timeout(OLLAMA_GENERATE_TIMEOUT_S, connect=min(OLLAMA_HEALTH_TIMEOUT_S, 0.5))
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            f"{url}/api/generate",
            json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "stream": False,
                "keep_alive": "10m",
                "options": {"temperature": 0.25, "num_predict": 140},
            },
        )
        resp.raise_for_status()
        payload = resp.json()

    texto = (payload.get("response") or "").strip()
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    evento_id = escudo_res["evento"]["evento_id"]

    if persist_in_activation and texto:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE public.activaciones_escudo
                    SET narrativa_ia_texto = %s, actualizado_en = now()
                    WHERE evento_id = %s;
                    """,
                    (texto, evento_id),
                )

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        "OLLAMA_INTERPRETACION_SIN_PII",
        f"Modelo={OLLAMA_MODEL} · Evento={evento_id} · {latency_ms}ms · Cero PII verificado",
        user.get("ip_origen", "127.0.0.1"),
    )

    return {
        "model": OLLAMA_MODEL,
        "latency_ms": latency_ms,
        "zero_pii_verified": True,
        "narrativa_ia_texto": texto,
        "prompt_resumen_agregado": prompt,
    }
