import json
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

HAZARD_KEYS = ("INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO")


class HazardBufferMap(BaseModel):
    INUNDACION: float = Field(default=1000.0, ge=0.0, le=25000.0)
    DESLIZAMIENTO: float = Field(default=1000.0, ge=0.0, le=25000.0)
    SEQUIA: float = Field(default=1000.0, ge=0.0, le=25000.0)
    SISMO: float = Field(default=1000.0, ge=0.0, le=25000.0)


def resolve_hazard_buffers(buffer_m: float, buffers_by_hazard: Optional[Any] = None) -> Dict[str, float]:
    """Resolve effective buffer meters for each hazard type with safe clamping."""
    base = max(0.0, min(25000.0, float(buffer_m)))
    out: Dict[str, float] = {k: base for k in HAZARD_KEYS}
    if buffers_by_hazard is None:
        return out
    raw: Dict[str, Any] = {}
    if isinstance(buffers_by_hazard, HazardBufferMap):
        raw = buffers_by_hazard.model_dump()
    elif isinstance(buffers_by_hazard, dict):
        raw = buffers_by_hazard
    elif isinstance(buffers_by_hazard, str):
        s = buffers_by_hazard.strip()
        if not s:
            return out
        if s.startswith("{"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict):
                    raw = parsed
            except Exception:
                return out
        else:
            for item in s.split(","):
                if ":" in item:
                    k, v = item.split(":", 1)
                    raw[k.strip().upper()] = v.strip()
    for k in HAZARD_KEYS:
        if k in raw and raw[k] is not None:
            try:
                out[k] = max(0.0, min(25000.0, float(raw[k])))
            except (TypeError, ValueError):
                pass
    return out


def is_distinct_hazard_buffers(buffers_by_hazard: Optional[Any]) -> bool:
    """Return True when caller explicitly supplied per-hazard buffer values."""
    if buffers_by_hazard is None:
        return False
    if isinstance(buffers_by_hazard, str):
        return bool(buffers_by_hazard.strip())
    return True


def hazard_buffer_case_sql(col: str = "tipo_amenaza") -> str:
    return (
        f"CASE {col} WHEN 'INUNDACION' THEN %s WHEN 'DESLIZAMIENTO' THEN %s "
        f"WHEN 'SEQUIA' THEN %s WHEN 'SISMO' THEN %s ELSE %s END"
    )


def hazard_buffer_case_params(buf_map: Dict[str, float], fallback_m: float = 0.0) -> List[float]:
    return [
        float(buf_map["INUNDACION"]),
        float(buf_map["DESLIZAMIENTO"]),
        float(buf_map["SEQUIA"]),
        float(buf_map["SISMO"]),
        float(fallback_m),
    ]


def format_buffer_seal(buffer_m: float, buffers_by_hazard: Optional[Any] = None) -> str:
    if not is_distinct_hazard_buffers(buffers_by_hazard):
        return str(buffer_m)
    m = resolve_hazard_buffers(buffer_m, buffers_by_hazard)
    return f"INUND:{m['INUNDACION']:g}/DESLIZ:{m['DESLIZAMIENTO']:g}/SEQ:{m['SEQUIA']:g}/SISMO:{m['SISMO']:g}"


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=80)
    password: str = Field(..., min_length=1, max_length=128)


class PiiUnlockRequest(BaseModel):
    oficio: str = Field(..., min_length=3, max_length=120)
    motivo: str = Field(..., min_length=4, max_length=300)


class DualGrantPiiRequest(BaseModel):
    target_username: str = Field(..., min_length=3, max_length=80)
    firma2_autorizador: str = Field(..., min_length=4, max_length=160)


class FormulaWeights(BaseModel):
    w_amenaza: float = Field(default=35.0, ge=0.0, le=100.0)
    w_pobreza: float = Field(default=30.0, ge=0.0, le=100.0)
    w_vivienda: float = Field(default=20.0, ge=0.0, le=100.0)
    w_cultivo: float = Field(default=15.0, ge=0.0, le=100.0)
    w_jefatura_femenina: float = Field(default=0.0, ge=0.0, le=100.0)
    w_discapacidad: float = Field(default=0.0, ge=0.0, le=100.0)
    cooc_factor: float = Field(default=1.15, ge=1.0, le=2.0)


class RadarAnalyzeRequest(BaseModel):
    cod_muns: List[str] = Field(default_factory=lambda: ["1607", "1909"], min_length=1)
    evento_id: str = "EVT-2026-POL-01"
    buffer_m: float = Field(default=1000.0, ge=0.0, le=25000.0)
    buffers_by_hazard: Optional[HazardBufferMap] = None
    hazard_filter: Literal["ALL", "INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO"] = "ALL"
    stratum_basis: Literal["pmt_clas", "nbi_clas", "ipm_mix"] = "pmt_clas"
    weights: FormulaWeights = Field(default_factory=FormulaWeights)
    mz_factor: float = Field(default=1.43115, gt=0.1, le=10.0)
    poblado_filter: Optional[str] = None
    sev_filter: Optional[Literal["ALTA", "MEDIA", "BAJA"]] = None
    zone_filter: Literal["ALL", "NUCLEO", "BUFFER", "OVERLAP"] = "ALL"
    agg_op: Literal["SUM", "COUNT", "COUNT_GT0", "AVG", "MIN", "MAX", "PCT"] = "SUM"
    compare_rsh2: bool = False
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=100)


class SnapshotFreezeRequest(BaseModel):
    evento_id: str = "EVT-2026-POL-01"
    cod_muns: List[str] = Field(default_factory=lambda: ["1607", "1909"], min_length=1)
    buffer_m: float = Field(default=1000.0, ge=0.0, le=25000.0)
    buffers_by_hazard: Optional[HazardBufferMap] = None
    hazard_filter: Literal["ALL", "INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO"] = "ALL"
    stratum_basis: Literal["pmt_clas", "nbi_clas", "ipm_mix"] = "pmt_clas"
    weights: FormulaWeights = Field(default_factory=FormulaWeights)


class DrawnShapeRequest(BaseModel):
    nombre: str = Field(default="Polígono Táctico", min_length=2, max_length=120)
    modo_dibujo: Literal["poly_reg", "poly_irr", "coord", "line", "wfs", "shape"] = "poly_irr"
    tipo_amenaza: Literal["INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO"] = "INUNDACION"
    nivel_severidad: Literal["ALTA", "MEDIA", "BAJA"] = "ALTA"
    buffer_m: float = Field(default=500.0, ge=0.0, le=25000.0)
    persistencia: Literal["TEMPORAL", "PERMANENTE"] = "TEMPORAL"
    coordinates: List[List[float]] = Field(..., min_length=1)
    coord_srid: Literal[4326, 32616] = 4326


class WfsCapabilitiesRequest(BaseModel):
    connection_url: str = Field(..., min_length=8, max_length=1200)


class WfsConnectRequest(BaseModel):
    connection_url: str = Field(..., min_length=8, max_length=1200)
    type_name: Optional[str] = Field(default=None, max_length=200)
    nombre: str = Field(default="Capa WFS Externa", min_length=2, max_length=120)
    tipo_amenaza: Literal["INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO"] = "INUNDACION"
    nivel_severidad: Literal["ALTA", "MEDIA", "BAJA"] = "ALTA"
    persistencia: Literal["TEMPORAL", "PERMANENTE"] = "TEMPORAL"
    buffer_m: float = Field(default=0.0, ge=0.0, le=25000.0)
    clip_to_muns: bool = True
    cod_muns: List[str] = Field(default_factory=lambda: ["1607", "1909"])


class CoordValidateRequest(BaseModel):
    x: Optional[str] = None
    y: Optional[str] = None
    entidad: str = "AMENAZAS"
    persist_quarantine: bool = False


class RadarExportRequest(BaseModel):
    analysis: RadarAnalyzeRequest = Field(default_factory=RadarAnalyzeRequest)
    corte_id: Optional[str] = None
    cod_mun_comunidad: Optional[str] = None
    ig6_cod_poblado: Optional[str] = None
    report_kind: Literal["RADAR", "MI_COMUNIDAD", "FICHAS_ZONA"] = "RADAR"
    sanitize_test_payload: Optional[str] = None


class BrujulaOverlayState(BaseModel):
    show_radar_outline: bool = True
    show_real_footprint: bool = True
    anomalies_only: bool = False


class BrujulaAnalyzeRequest(BaseModel):
    cod_muns: List[str] = Field(default_factory=lambda: ["1607", "1909"], min_length=1)
    evento_id: str = "EVT-2026-POL-01"
    corte_id: Optional[str] = None
    buffer_m: float = Field(default=1000.0, ge=0.0, le=25000.0)
    buffers_by_hazard: Optional[HazardBufferMap] = None
    hazard_filter: Literal["ALL", "INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO"] = "ALL"
    stratum_basis: Literal["pmt_clas", "nbi_clas", "ipm_mix"] = "pmt_clas"
    weights: FormulaWeights = Field(default_factory=FormulaWeights)
    quadrant_filter: Optional[
        Literal["CONFIRMADO", "NUEVO_NO_PREVISTO", "SUBREGISTRO_CRITICO", "PREVISTO_NO_ALCANZADO"]
    ] = None
    poblado_filter: Optional[str] = None
    only_sin_rsh: bool = False
    only_ambiguous: bool = False
    agg_op: Literal["SUM", "COUNT", "COUNT_GT0", "AVG", "MIN", "MAX", "PCT"] = "SUM"
    bono_critico_q: float = Field(default=1500.0, ge=0.0, le=50000.0)
    bono_alto_q: float = Field(default=1000.0, ge=0.0, le=50000.0)
    bono_medio_q: float = Field(default=600.0, ge=0.0, le=50000.0)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=100)


class EdanSimulateMatchRequest(BaseModel):
    evento_id: str = "EVT-2026-POL-01"
    llave_o1: Optional[str] = None
    cui_campo: Optional[str] = None
    nombre_campo: Optional[str] = None
    x: Optional[str] = None
    y: Optional[str] = None
    cod_mun_hint: str = "1607"


class ResolveAmbiguousRequest(BaseModel):
    action: Literal["CONFIRM_1A1", "MARK_SIN_LINEA_BASE_RSH"] = "CONFIRM_1A1"
    target_hogar_id: Optional[int] = None


class BrujulaFootprintRequest(BaseModel):
    evento_id: str = "EVT-2026-POL-01"
    nombre: str = Field(default="Huella Real Trazada", min_length=2, max_length=120)
    modo_dibujo: Literal["poly_reg", "poly_irr", "coord", "line"] = "poly_irr"
    tipo_amenaza: Literal["INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO"] = "INUNDACION"
    nivel_severidad: Literal["ALTA", "MEDIA", "BAJA"] = "ALTA"
    buffer_m: float = Field(default=0.0, ge=0.0, le=25000.0)
    coordinates: List[List[float]] = Field(..., min_length=1)
    coord_srid: Literal[4326, 32616] = 4326


class BrujulaExportRequest(BaseModel):
    analysis: BrujulaAnalyzeRequest = Field(default_factory=BrujulaAnalyzeRequest)
    output_kind: Literal["LFHE", "NE", "COE_MUNICIPAL"] = "LFHE"
    overlay: BrujulaOverlayState = Field(default_factory=BrujulaOverlayState)
    sanitize_test_payload: Optional[str] = None


class EthicalPrioritizationWeights(BaseModel):
    peso_lpav: float = Field(default=55.0, ge=0.0, le=100.0)
    peso_pobreza_extrema: float = Field(default=15.0, ge=0.0, le=100.0)
    peso_ninez: float = Field(default=12.0, ge=0.0, le=100.0)
    peso_jefatura_femenina: float = Field(default=9.0, ge=0.0, le=100.0)
    peso_discapacidad: float = Field(default=9.0, ge=0.0, le=100.0)


class TriggerUpdateRequest(BaseModel):
    nombre_escenario: str = Field(..., min_length=3, max_length=180)
    fuente_oficial: Literal["INSIVUMEH", "CONRED", "INSIVUMEH + CONRED"] = "INSIVUMEH + CONRED"
    regla_umbral: str = Field(..., min_length=4, max_length=500)
    ventana_valor: int = Field(default=48, ge=1, le=365)
    ventana_unidad: Literal["horas", "días"] = "horas"
    umbral_lpav_min: float = Field(default=0.0, ge=0.0, le=100.0)


class ActaFirmasPayload(BaseModel):
    firmante_mides: str = Field(default="Dirección de Asistencia Social · MIDES", max_length=180)
    firmante_maga: str = Field(default="VISAN / Respuesta Agropecuaria · MAGA", max_length=180)
    firmante_conred: str = Field(default="Dirección de Respuesta · SE-CONRED", max_length=180)
    observaciones_acta: str = Field(default="", max_length=600)


class EscudoAnalyzeRequest(BaseModel):
    cod_muns: List[str] = Field(default_factory=lambda: ["1607", "1909"], min_length=1)
    evento_id: str = "EVT-2026-POL-01"
    corte_id: Optional[str] = None
    buffer_m: float = Field(default=1000.0, ge=0.0, le=25000.0)
    buffers_by_hazard: Optional[HazardBufferMap] = None
    hazard_filter: Literal["ALL", "INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO"] = "ALL"
    stratum_basis: Literal["pmt_clas", "nbi_clas", "ipm_mix"] = "pmt_clas"
    weights: FormulaWeights = Field(default_factory=FormulaWeights)
    mz_factor: float = Field(default=1.43115, gt=0.1, le=10.0)
    poblado_filter: Optional[str] = None
    sev_filter: Optional[Literal["ALTA", "MEDIA", "BAJA"]] = None
    zone_filter: Literal["ALL", "NUCLEO", "BUFFER", "OVERLAP"] = "ALL"
    agg_op: Literal["SUM", "COUNT", "COUNT_GT0", "AVG", "MIN", "MAX", "PCT"] = "SUM"

    # Trigger técnico editable convergente con LPA-V congelada de RADAR
    fuente_trigger: Literal["INSIVUMEH", "CONRED", "INSIVUMEH + CONRED"] = "INSIVUMEH + CONRED"
    regla_trigger: Optional[str] = None
    ventana_valor: int = Field(default=48, ge=1, le=365)
    ventana_unidad: Literal["horas", "días"] = "horas"
    umbral_lpav_min: float = Field(default=0.0, ge=0.0, le=100.0)

    # Priorización ética (pobreza extrema, niñez, jefatura femenina, discapacidad)
    ethical_weights: EthicalPrioritizationWeights = Field(default_factory=EthicalPrioritizationWeights)

    # Asignación acumulable MIDES + MAGA + CONRED y modo presupuesto
    acumulable: bool = True
    modo_presupuesto: Literal["DEMANDA_TOTAL", "TECHO_CUPOS_Q"] = "TECHO_CUPOS_Q"
    techo_presupuesto_q: float = Field(default=0.0, ge=0.0, le=500000000.0)
    enable_mides: bool = True
    enable_maga: bool = True
    enable_conred: bool = True
    monto_mides_q: float = Field(default=800.0, ge=0.0, le=50000.0)
    monto_maga_q: float = Field(default=650.0, ge=0.0, le=50000.0)
    monto_conred_q: float = Field(default=450.0, ge=0.0, le=50000.0)
    cupo_mides: int = Field(default=2500, ge=0, le=500000)
    cupo_maga: int = Field(default=1800, ge=0, le=500000)
    cupo_conred: int = Field(default=2000, ge=0, le=500000)

    na_filter: Literal["ALL", "CUBIERTO", "MULTIPROGRAMA", "BRECHA"] = "ALL"
    view_source: Literal["AUTO", "SIMULACION_VIVA", "BLOQUEADO_DB"] = "AUTO"
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=100)


class EscudoBatchSaveRequest(BaseModel):
    analysis: EscudoAnalyzeRequest = Field(default_factory=EscudoAnalyzeRequest)
    estado_lote: Literal["EN_TRAMITE", "DESEMBOLSADO", "CANCELADO_SIN_IMPACTO"] = "EN_TRAMITE"
    bloquear_listado: bool = False
    acta_firmas: ActaFirmasPayload = Field(default_factory=ActaFirmasPayload)
    narrativa_ia_texto: Optional[str] = None


class EscudoUnlockRequest(BaseModel):
    evento_id: str = Field(..., min_length=3, max_length=80)
    motivo: str = Field(..., min_length=5, max_length=300)


class OllamaInterpretRequest(BaseModel):
    analysis: EscudoAnalyzeRequest = Field(default_factory=EscudoAnalyzeRequest)
    persist_in_activation: bool = True


class EscudoExportRequest(BaseModel):
    analysis: EscudoAnalyzeRequest = Field(default_factory=EscudoAnalyzeRequest)
    output_kind: Literal["BOLETIN_ACTA_MERC_PSA", "NOMINA_ANTICIPATORIA_NA"] = "BOLETIN_ACTA_MERC_PSA"
    acta_firmas: ActaFirmasPayload = Field(default_factory=ActaFirmasPayload)
    narrativa_ia_texto: Optional[str] = None
    sanitize_test_payload: Optional[str] = None


class DeltaVectorWeights(BaseModel):
    w_viv: float = Field(default=30.0, ge=0.0, le=100.0)
    w_ing: float = Field(default=25.0, ge=0.0, le=100.0)
    w_prod: float = Field(default=25.0, ge=0.0, le=100.0)
    w_alim: float = Field(default=20.0, ge=0.0, le=100.0)
    cooc_factor: float = Field(default=1.10, ge=1.0, le=2.0)


class DeltaAnalyzeRequest(BaseModel):
    cod_muns: List[str] = Field(default_factory=lambda: ["1607", "1909"], min_length=1)
    evento_id: str = "EVT-2026-POL-01"
    corte_id: Optional[str] = None
    entry_mode: Literal["AUTO", "CHAINED", "PARAMETRIC"] = "AUTO"
    buffer_m: float = Field(default=1000.0, ge=0.0, le=25000.0)
    buffers_by_hazard: Optional[HazardBufferMap] = None
    hazard_filter: Literal["ALL", "INUNDACION", "DESLIZAMIENTO", "SEQUIA", "SISMO"] = "ALL"
    stratum_basis: Literal["pmt_clas", "nbi_clas", "ipm_mix"] = "pmt_clas"
    weights: FormulaWeights = Field(default_factory=FormulaWeights)
    delta_weights: DeltaVectorWeights = Field(default_factory=DeltaVectorWeights)
    mz_factor: float = Field(default=1.43115, gt=0.1, le=10.0)
    umbral_extrema_pc_q: float = Field(default=280.0, ge=100.0, le=2000.0)
    umbral_pobreza_pc_q: float = Field(default=520.0, ge=150.0, le=4000.0)
    route_filter: Optional[Literal["RUTA_A", "RUTA_B", "RUTA_C", "RUTA_INTEGRAL_AB"]] = None
    level_filter: Optional[Literal["Crítica", "Alta", "Media", "Baja"]] = None
    rsh2_filter: Optional[str] = None
    poblado_filter: Optional[str] = None
    only_sin_rsh: bool = False
    agg_op: Literal["SUM", "COUNT", "COUNT_GT0", "AVG", "MIN", "MAX", "PCT"] = "SUM"
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=100)


class HypotheticalCaseRequest(BaseModel):
    estrato_t0: Literal["No Pobre", "Pobreza", "Pobreza Extrema"] = "Pobreza"
    es_agricola: bool = True
    personas_hogar: int = Field(default=5, ge=1, le=20)
    menores_hogar: int = Field(default=2, ge=0, le=18)
    ingreso_mensual_t0_q: float = Field(default=2100.0, ge=200.0, le=50000.0)
    rai_vivienda_t0: float = Field(default=68.0, ge=0.0, le=100.0)
    ha_cultivo_t0: float = Field(default=1.2, ge=0.0, le=100.0)
    umbral_extrema_pc_q: float = Field(default=280.0, ge=100.0, le=2000.0)
    umbral_pobreza_pc_q: float = Field(default=520.0, ge=150.0, le=4000.0)
    viv_pct: float = Field(default=85.0, ge=0.0, le=100.0)
    ing_pct: float = Field(default=75.0, ge=0.0, le=100.0)
    prod_pct: float = Field(default=80.0, ge=0.0, le=100.0)
    alim_pct: float = Field(default=70.0, ge=0.0, le=100.0)
    multiamenaza: bool = False
    delta_weights: DeltaVectorWeights = Field(default_factory=DeltaVectorWeights)
    escudo_estado: Literal["DESEMBOLSADO", "EN_TRAMITE", "CANCELADO_SIN_IMPACTO", "SIN_ESCUDO"] = "DESEMBOLSADO"
    escudo_monto_q: float = Field(default=1450.0, ge=0.0, le=25000.0)
    ruta_override: Literal["AUTO", "RUTA_INTEGRAL_AB", "RUTA_A", "RUTA_B", "RUTA_C", "SIN_INTERVENCION"] = "AUTO"
    dias_seguimiento: int = Field(default=180, ge=15, le=180)
    referencia_hogar_id: Optional[int] = None


class Rsh2RecordRequest(BaseModel):
    evento_id: str = "EVT-2026-POL-01"
    hogar_id: int
    dias_post_evento: int = Field(default=180, ge=0, le=180)
    ingreso_t3_rsh2_q: float = Field(..., ge=0.0, le=100000.0)
    estrato_t3_rsh2: Optional[Literal["No Pobre", "Pobreza", "Pobreza Extrema"]] = None
    estado_rsh2: Optional[
        Literal[
            "SUPERADO_MEJOR_T0",
            "RECUPERADO_LINEA_BASE",
            "EN_RECUPERACION",
            "CRITICO_PERSISTENTE",
            "CANDIDATO_NUEVO_RSH",
        ]
    ] = None
    observaciones_rsh2: str = Field(default="", max_length=500)


class DeltaExportRequest(BaseModel):
    analysis: DeltaAnalyzeRequest = Field(default_factory=DeltaAnalyzeRequest)
    output_kind: Literal["TABLERO_DELTA_RSH2", "MATRIZ_COMUNITARIA_PRODUCTIVA"] = "TABLERO_DELTA_RSH2"
    sanitize_test_payload: Optional[str] = None
