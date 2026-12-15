from typing import Any, Dict, Optional
from app.models import FormulaWeights


def resolve_stratum(row: Dict[str, Any], stratum_basis: str) -> str:
    pmt = row.get("pmt_clas") or "No Pobre"
    nbi = row.get("nbi_clas") or "No Pobre"
    ipm = row.get("ipm_clas") or ""
    if stratum_basis == "nbi_clas":
        return nbi
    if stratum_basis == "ipm_mix":
        if pmt == "Pobreza Extrema" or (nbi == "Pobreza Extrema" and ipm.startswith("Pobre")):
            return "Pobreza Extrema"
        if pmt == "Pobreza" or nbi == "Pobreza" or ipm.startswith("Pobre"):
            return "Pobreza"
        return "No Pobre"
    return pmt


def normalize_weights(weights: FormulaWeights, is_agricultural: bool) -> Dict[str, float]:
    raw = {
        "amenaza": max(0.0, float(weights.w_amenaza)),
        "pobreza": max(0.0, float(weights.w_pobreza)),
        "vivienda": max(0.0, float(weights.w_vivienda)),
        "cultivo": max(0.0, float(weights.w_cultivo)) if is_agricultural else 0.0,
        "jefatura_femenina": max(0.0, float(weights.w_jefatura_femenina)),
        "discapacidad": max(0.0, float(weights.w_discapacidad)),
    }
    total = sum(raw.values()) or 1.0
    return {k: v / total for k, v in raw.items()}


def compute_lpav_score(row: Dict[str, Any], weights: FormulaWeights, stratum_basis: str) -> Dict[str, Any]:
    is_agri = bool(row.get("es_agricola_demo", True))
    nw = normalize_weights(weights, is_agricultural=is_agri)

    sev = row.get("severidad_dominante") or "BAJA"
    sev_pts = 95.0 if sev == "ALTA" else (65.0 if sev == "MEDIA" else 35.0)

    estrato = resolve_stratum(row, stratum_basis)
    pob_pts = 96.0 if estrato == "Pobreza Extrema" else (68.0 if estrato == "Pobreza" else 30.0)

    viv_pts = float(row.get("rai_vivienda_demo") or 55.0)
    ha = float(row.get("ha_cultivo_demo") or 0.0)
    cult_pts = min(100.0, 45.0 + ha * 26.0) if is_agri else 0.0

    jef_pts = 100.0 if int(row.get("jefatura_femenina_demo") or 0) > 0 else 0.0
    disc_pts = 100.0 if int(row.get("personas_discapacidad_demo") or 0) > 0 else 0.0

    raw_score = (
        sev_pts * nw["amenaza"]
        + pob_pts * nw["pobreza"]
        + viv_pts * nw["vivienda"]
        + cult_pts * nw["cultivo"]
        + jef_pts * nw["jefatura_femenina"]
        + disc_pts * nw["discapacidad"]
    )
    amenazas = row.get("amenazas") or []
    if len(amenazas) >= 2:
        raw_score *= float(weights.cooc_factor)

    lpav = round(min(100.0, raw_score), 2)
    return {
        "lpav": lpav,
        "estrato_base": estrato,
        "pesos_aplicados_pct": {k: round(v * 100.0, 1) for k, v in nw.items()},
    }


DEFAULT_EQ_MAP: Dict[int, float] = {
    0: 0.0,
    1: 25.0,
    2: 55.0,
    3: 85.0,
}


def normalize_dual_vector(
    cod_raw: Any = None,
    pct_raw: Any = None,
    eq_map: Optional[Dict[int, float]] = None,
) -> Dict[str, Any]:
    """Homologates ordinal damage scale (0..3) and continuous percentage (0..100%)."""
    eq = eq_map or DEFAULT_EQ_MAP
    cod_val = None
    pct_val = None

    if cod_raw is not None and str(cod_raw).strip() != "":
        try:
            c_num = int(float(str(cod_raw).strip()))
            cod_val = max(0, min(3, c_num))
        except (ValueError, TypeError):
            cod_val = None

    if pct_raw is not None and str(pct_raw).strip() != "":
        try:
            p_num = float(str(pct_raw).replace("%", "").strip())
            pct_val = round(max(0.0, min(100.0, p_num)), 1)
        except (ValueError, TypeError):
            pct_val = None

    if cod_val is None and pct_val is None:
        return {"cod": 0, "pct": 0.0}
    if cod_val is not None and pct_val is None:
        return {"cod": cod_val, "pct": float(eq.get(cod_val, 0.0))}
    if cod_val is None and pct_val is not None:
        if pct_val >= 70.0:
            c = 3
        elif pct_val >= 40.0:
            c = 2
        elif pct_val > 0.0:
            c = 1
        else:
            c = 0
        return {"cod": c, "pct": pct_val}
    return {"cod": cod_val, "pct": pct_val}


def compute_lfhe_and_delta(
    lpav_congelado: float,
    viv_pct: float,
    ing_pct: float,
    prod_pct: float,
    alim_pct: float,
    is_agri: bool,
    amenazas_count: int = 1,
    sin_linea_base_rsh: bool = False,
    max_cod: int = 0,
    severidad_evento: str = "ALTA",
) -> Dict[str, Any]:
    """Computes dual Delta score (0..100 and 0..3) and LFHE priority index."""
    w_v = 0.30
    w_i = 0.25
    w_p = 0.25 if (is_agri or prod_pct > 0.0) else 0.0
    w_a = 0.20
    tot_w = w_v + w_i + w_p + w_a
    w_v /= tot_w
    w_i /= tot_w
    w_p /= tot_w
    w_a /= tot_w

    raw_delta = (viv_pct * w_v) + (ing_pct * w_i) + (prod_pct * w_p) + (alim_pct * w_a)
    if amenazas_count >= 2:
        raw_delta = min(100.0, raw_delta * 1.10)
    delta_pct = round(min(100.0, max(0.0, raw_delta)), 1)
    delta_cod = 3 if delta_pct >= 70.0 else (2 if delta_pct >= 40.0 else (1 if delta_pct >= 15.0 else 0))

    sev_pts = 95.0 if severidad_evento == "ALTA" else (65.0 if severidad_evento == "MEDIA" else 35.0)
    if sin_linea_base_rsh:
        lfhe_score = round(min(100.0, delta_pct * 0.85 + sev_pts * 0.15), 1)
    else:
        lfhe_score = round(min(100.0, float(lpav_congelado) * 0.45 + delta_pct * 0.55), 1)

    if lfhe_score >= 78.0 or (max_cod >= 3 and sin_linea_base_rsh and delta_pct >= 72.0):
        prioridad = "Crítica"
    elif lfhe_score >= 55.0:
        prioridad = "Alta"
    else:
        prioridad = "Media"

    return {
        "delta_pct": delta_pct,
        "delta_cod": delta_cod,
        "lfhe_score": lfhe_score,
        "prioridad_lfhe": prioridad,
    }
