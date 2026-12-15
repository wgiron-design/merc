import hashlib
import json
from typing import Any, Dict, List, Optional, Tuple
from app.db import get_conn
from app.engines.aggregator import run_rsh_dynamic_aggregator
from app.engines.cross_engine import analyze_radar
from app.models import (
    ActaFirmasPayload,
    EscudoAnalyzeRequest,
    EscudoBatchSaveRequest,
    EscudoUnlockRequest,
    EthicalPrioritizationWeights,
    RadarAnalyzeRequest,
    TriggerUpdateRequest,
)
from app.security import append_audit_event, format_household_identity, format_member_identity

PROG_ORDER = ("MIDES_BONO", "MAGA_INSUMOS", "CONRED_KIT")
PROG_LABELS = {
    "MIDES_BONO": "Bono Anticipatorio MIDES",
    "MAGA_INSUMOS": "Kit Agropecuario MAGA",
    "CONRED_KIT": "Kit Humanitario CONRED",
}


def list_triggers() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT tipo_amenaza, nombre_escenario, fuente_oficial, regla_umbral,
                       ventana_valor, ventana_unidad, umbral_lpav_min,
                       actualizado_por, actualizado_en
                FROM public.triggers_escudo_catalogo
                ORDER BY CASE tipo_amenaza
                    WHEN 'SEQUIA' THEN 1
                    WHEN 'INUNDACION' THEN 2
                    WHEN 'DESLIZAMIENTO' THEN 3
                    WHEN 'SISMO' THEN 4
                    ELSE 5 END;
                """
            )
            rows = cur.fetchall()
            for r in rows:
                r["umbral_lpav_min"] = float(r["umbral_lpav_min"])
                if r.get("actualizado_en"):
                    r["actualizado_en"] = r["actualizado_en"].isoformat()
            return rows


def update_trigger(tipo_amenaza: str, payload: TriggerUpdateRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    if user["rol"] == "visualizador":
        raise PermissionError("RBAC: El rol 'visualizador' no puede editar triggers técnicos ESCUDO.")
    haz = tipo_amenaza.upper()
    if haz not in ("ALL", "SEQUIA", "INUNDACION", "DESLIZAMIENTO", "SISMO"):
        raise ValueError(f"Tipo de amenaza inválido: {tipo_amenaza}")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE public.triggers_escudo_catalogo
                SET nombre_escenario = %s,
                    fuente_oficial = %s,
                    regla_umbral = %s,
                    ventana_valor = %s,
                    ventana_unidad = %s,
                    umbral_lpav_min = %s,
                    actualizado_por = %s,
                    actualizado_en = now()
                WHERE tipo_amenaza = %s
                RETURNING tipo_amenaza, nombre_escenario, fuente_oficial, regla_umbral,
                          ventana_valor, ventana_unidad, umbral_lpav_min, actualizado_por, actualizado_en;
                """,
                (
                    payload.nombre_escenario,
                    payload.fuente_oficial,
                    payload.regla_umbral,
                    payload.ventana_valor,
                    payload.ventana_unidad,
                    payload.umbral_lpav_min,
                    user["username"],
                    haz,
                ),
            )
            row = cur.fetchone()
    if not row:
        raise LookupError(f"Trigger {haz} no encontrado.")
    row["umbral_lpav_min"] = float(row["umbral_lpav_min"])
    if row.get("actualizado_en"):
        row["actualizado_en"] = row["actualizado_en"].isoformat()

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        "EDICION_TRIGGER_ESCUDO",
        f"{haz}: {payload.fuente_oficial} · {payload.ventana_valor} {payload.ventana_unidad} · LPA-V>={payload.umbral_lpav_min}",
        user.get("ip_origen", "127.0.0.1"),
    )
    return row


def compute_ethical_score(
    row: Dict[str, Any],
    lpav_efectivo: float,
    ew: EthicalPrioritizationWeights,
) -> Tuple[float, List[str], Dict[str, float]]:
    """Computes ethical prioritization score (0..100) converging LPA-V + extreme poverty + childhood + female headship + disability."""
    estrato = row.get("estrato_t0") or row.get("estrato_base") or row.get("pmt_clas") or "No Pobre"
    menores = int(row.get("menores_hogar") or 0)
    sin_adulto = bool(row.get("hogar_sin_adulto_registrado"))
    jef_fem = int(row.get("jefatura_femenina_demo") or 0) > 0
    discap = int(row.get("personas_discapacidad_demo") or 0) > 0

    s_lpav = float(lpav_efectivo)
    s_pob = 100.0 if estrato == "Pobreza Extrema" else (55.0 if estrato == "Pobreza" else 10.0)
    if sin_adulto or menores >= 3:
        s_ninez = 100.0
    elif menores == 2:
        s_ninez = 75.0
    elif menores == 1:
        s_ninez = 50.0
    else:
        s_ninez = 0.0
    s_jef = 100.0 if jef_fem else 0.0
    s_disc = 100.0 if discap else 0.0

    raw_weights = {
        "lpav": float(ew.peso_lpav),
        "pobreza_extrema": float(ew.peso_pobreza_extrema),
        "ninez": float(ew.peso_ninez),
        "jefatura_femenina": float(ew.peso_jefatura_femenina),
        "discapacidad": float(ew.peso_discapacidad),
    }
    tot_w = sum(raw_weights.values())
    if tot_w <= 0:
        norm_w = {k: 0.2 for k in raw_weights}
    else:
        norm_w = {k: v / tot_w for k, v in raw_weights.items()}

    score = (
        s_lpav * norm_w["lpav"]
        + s_pob * norm_w["pobreza_extrema"]
        + s_ninez * norm_w["ninez"]
        + s_jef * norm_w["jefatura_femenina"]
        + s_disc * norm_w["discapacidad"]
    )

    criterios: List[str] = []
    if estrato == "Pobreza Extrema":
        criterios.append("POBREZA_EXTREMA")
    if sin_adulto:
        criterios.append("SIN_ADULTO_LEY_PINA")
    elif menores > 0:
        criterios.append("NINEZ")
    if jef_fem:
        criterios.append("JEFATURA_FEMENINA")
    if discap:
        criterios.append("DISCAPACIDAD")

    return round(min(100.0, max(0.0, score)), 2), criterios, {k: round(v * 100.0, 1) for k, v in norm_w.items()}


def _build_radar_req(req: EscudoAnalyzeRequest) -> RadarAnalyzeRequest:
    return RadarAnalyzeRequest(
        cod_muns=req.cod_muns,
        evento_id=req.evento_id,
        buffer_m=req.buffer_m,
        buffers_by_hazard=req.buffers_by_hazard,
        hazard_filter=req.hazard_filter,
        stratum_basis=req.stratum_basis,
        weights=req.weights,
        mz_factor=req.mz_factor,
        poblado_filter=req.poblado_filter,
        sev_filter=req.sev_filter,
        zone_filter=req.zone_filter,
        agg_op=req.agg_op,
        compare_rsh2=False,
        page=1,
        page_size=10,
    )


def analyze_escudo(req: EscudoAnalyzeRequest, user: Dict[str, Any], include_all_rows: bool = False) -> Dict[str, Any]:
    # 1. Dashboard espejo exacto de RADAR (calculado una sola vez con rol tecnico interno y luego enmascarado segun RBAC)
    radar_req = _build_radar_req(req)
    internal_user = {**user, "rol": "analista_tecnico"}
    radar_res = analyze_radar(radar_req, internal_user)
    exposed_rows: List[Dict[str, Any]] = radar_res.pop("filtered_rows_internal", [])
    radar_res.pop("lpav_page", None)

    is_visualizador = user["rol"] == "visualizador"
    pii_unlocked = bool(user.get("pii_unlocked"))

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT evento_id, nombre, flujo, estado, corte_radar_id, padron_version_id, activacion_escudo_id, tiene_edan
                FROM public.eventos_emergencia
                WHERE evento_id = %s;
                """,
                (req.evento_id,),
            )
            evt = cur.fetchone()
            if not evt:
                evt = {
                    "evento_id": req.evento_id,
                    "nombre": req.evento_id,
                    "flujo": "COMPLETO",
                    "estado": "ACTIVO_ESCUDO",
                    "corte_radar_id": "CORTE-RADAR-2026-11A",
                    "padron_version_id": "RSH-MIDES-2026-Q4",
                    "activacion_escudo_id": None,
                    "tiene_edan": False,
                }

            corte_id = req.corte_id or evt.get("corte_radar_id") or "CORTE-RADAR-2026-11A"

            cur.execute(
                """
                SELECT tipo_amenaza, nombre_escenario, fuente_oficial, regla_umbral,
                       ventana_valor, ventana_unidad, umbral_lpav_min
                FROM public.triggers_escudo_catalogo
                WHERE tipo_amenaza = %s;
                """,
                (req.hazard_filter,),
            )
            trig_cat = cur.fetchone() or {
                "tipo_amenaza": req.hazard_filter,
                "nombre_escenario": "Escenario Multi-Amenaza",
                "fuente_oficial": req.fuente_trigger,
                "regla_umbral": req.regla_trigger or "Boletín Técnico Convergente INSIVUMEH-CONRED",
                "ventana_valor": req.ventana_valor,
                "ventana_unidad": req.ventana_unidad,
                "umbral_lpav_min": req.umbral_lpav_min,
            }

            cur.execute(
                """
                SELECT activacion_id, evento_id, corte_radar_id, cod_muns, tipo_amenaza,
                       fuente_trigger, regla_trigger, ventana_valor, ventana_unidad, umbral_lpav_min,
                       modo_presupuesto, acumulable, techo_presupuesto_q,
                       cupo_mides, cupo_maga, cupo_conred,
                       monto_mides_q, monto_maga_q, monto_conred_q,
                       pesos_eticos_json, estado_lote, listado_bloqueado, folio_hash_bloqueo,
                       bloqueado_por, bloqueado_en, acta_firmas_json, narrativa_ia_texto,
                       resumen_financiero_json, institucion_autora, creado_por, actualizado_en
                FROM public.activaciones_escudo
                WHERE evento_id = %s;
                """,
                (req.evento_id,),
            )
            act_row = cur.fetchone()

            # LPA-V congelada de RADAR para convergencia
            cur.execute(
                """
                SELECT hogar_id, estrato_t0, lpav_score
                FROM public.cortes_radar_hogares
                WHERE corte_id = %s;
                """,
                (corte_id,),
            )
            corte_map = {
                int(r["hogar_id"]): {"estrato_t0": r["estrato_t0"], "lpav_congelado": float(r["lpav_score"])}
                for r in cur.fetchall()
            }

            # Cobertura actualmente persistida en BD para el evento y municipios activos
            cur.execute(
                """
                SELECT ce.hogar_id, ce.activacion_escudo_id, ce.programas_asignados, ce.programas_brecha,
                       ce.estado_lote, ce.monto_total_q, ce.monto_desembolsado_q, ce.monto_brecha_q,
                       ce.puntaje_etico_escudo, ce.criterios_eticos, ce.orden_prioridad, ce.listado_bloqueado
                FROM public.cobertura_escudo_hogares ce
                JOIN public.rsh_hogares rh ON rh.hogar_id = ce.hogar_id
                WHERE ce.evento_id = %s AND rh.cod_mun = ANY(%s);
                """,
                (req.evento_id, req.cod_muns),
            )
            db_cob_map = {int(r["hogar_id"]): r for r in cur.fetchall()}

    effective_regla = (req.regla_trigger or "").strip() or trig_cat["regla_umbral"]
    effective_fuente = req.fuente_trigger or trig_cat["fuente_oficial"]
    effective_umbral_lpav = float(req.umbral_lpav_min)

    montos = {
        "MIDES_BONO": float(req.monto_mides_q) if req.enable_mides else 0.0,
        "MAGA_INSUMOS": float(req.monto_maga_q) if req.enable_maga else 0.0,
        "CONRED_KIT": float(req.monto_conred_q) if req.enable_conred else 0.0,
    }
    cupos = {
        "MIDES_BONO": int(req.cupo_mides),
        "MAGA_INSUMOS": int(req.cupo_maga),
        "CONRED_KIT": int(req.cupo_conred),
    }

    # 2. Convergencia LPA-V congelada + puntaje ético
    norm_weights_pct: Dict[str, float] = {}
    scored_rows: List[Dict[str, Any]] = []
    eth_counts = {
        "pobreza_extrema": 0,
        "ninez": 0,
        "sin_adulto_ley_pina": 0,
        "jefatura_femenina": 0,
        "discapacidad": 0,
        "convergen_lpav": 0,
        "congelados_corte": 0,
    }

    for r in exposed_rows:
        hid = int(r["hogar_id"])
        snap = corte_map.get(hid)
        if snap:
            lpav_eff = float(snap["lpav_congelado"])
            estrato_t0 = snap["estrato_t0"] or r["estrato_base"]
            origen_lpav = "CORTE_CONGELADO"
            eth_counts["congelados_corte"] += 1
        else:
            lpav_eff = float(r["lpav"])
            estrato_t0 = r["estrato_base"]
            origen_lpav = "VIVO_DINAMICO"

        converge_lpav = lpav_eff >= effective_umbral_lpav
        if converge_lpav:
            eth_counts["convergen_lpav"] += 1

        row_copy = dict(r)
        row_copy["lpav_efectivo"] = round(lpav_eff, 2)
        row_copy["estrato_t0"] = estrato_t0
        row_copy["origen_lpav"] = origen_lpav
        row_copy["converge_lpav"] = converge_lpav

        score_et, criterios, norm_weights_pct = compute_ethical_score(row_copy, lpav_eff, req.ethical_weights)
        row_copy["puntaje_etico_escudo"] = score_et
        row_copy["criterios_eticos"] = criterios

        if "POBREZA_EXTREMA" in criterios:
            eth_counts["pobreza_extrema"] += 1
        if "NINEZ" in criterios or "SIN_ADULTO_LEY_PINA" in criterios:
            eth_counts["ninez"] += 1
        if "SIN_ADULTO_LEY_PINA" in criterios:
            eth_counts["sin_adulto_ley_pina"] += 1
        if "JEFATURA_FEMENINA" in criterios:
            eth_counts["jefatura_femenina"] += 1
        if "DISCAPACIDAD" in criterios:
            eth_counts["discapacidad"] += 1

        # Elegibilidad sectorial
        elig: List[str] = []
        if converge_lpav:
            if req.enable_mides and (
                estrato_t0 != "No Pobre"
                or int(row_copy["menores_hogar"] or 0) >= 1
                or bool(row_copy["hogar_sin_adulto_registrado"])
                or int(row_copy["jefatura_femenina_demo"] or 0) > 0
                or int(row_copy["personas_discapacidad_demo"] or 0) > 0
            ):
                elig.append("MIDES_BONO")
            if req.enable_maga and (bool(row_copy["es_agricola_demo"]) or float(row_copy["ha_cultivo_demo"] or 0) > 0):
                elig.append("MAGA_INSUMOS")
            if req.enable_conred and (row_copy["severidad_dominante"] == "ALTA" or row_copy["zona_efectiva"] == "NUCLEO"):
                elig.append("CONRED_KIT")

            if not req.acumulable and len(elig) > 1:
                best_p = max(elig, key=lambda p: (montos[p], -PROG_ORDER.index(p)))
                elig = [best_p]

        row_copy["programas_elegibles"] = elig
        row_copy["demanda_hogar_q"] = round(sum(montos[p] for p in elig), 2)
        scored_rows.append(row_copy)

    # 3. Ordenamiento determinista de prelación ética
    scored_rows.sort(
        key=lambda x: (
            0 if x["converge_lpav"] else 1,
            -float(x["puntaje_etico_escudo"]),
            -float(x["lpav_efectivo"]),
            int(x["hogar_id"]),
        )
    )

    # 4. Asignación acumulable y presupuesto (DEMANDA_TOTAL vs TECHO_CUPOS_Q) o vista BLOQUEADO_DB
    use_db_locked = (
        req.view_source == "BLOQUEADO_DB"
        and act_row is not None
        and bool(act_row["listado_bloqueado"])
        and len(db_cob_map) > 0
    )

    assigned_counts = {p: 0 for p in PROG_ORDER}
    demand_counts = {p: 0 for p in PROG_ORDER}
    gap_counts = {p: 0 for p in PROG_ORDER}
    combo_counts: Dict[str, int] = {}

    demanda_total_q = 0.0
    cubierto_q = 0.0
    brecha_total_q = 0.0
    hogares_elegibles = 0
    hogares_cubiertos_total = 0
    hogares_cubiertos_parcial = 0
    hogares_multiprograma = 0
    hogares_solo_brecha = 0

    techo_q = float(req.techo_presupuesto_q or 0.0)

    for idx, r in enumerate(scored_rows, start=1):
        r["orden_prioridad"] = idx
        hid = int(r["hogar_id"])
        elig = list(r["programas_elegibles"])
        for p in elig:
            demand_counts[p] += 1
        dem_q = float(r["demanda_hogar_q"])
        demanda_total_q += dem_q
        if elig:
            hogares_elegibles += 1

        if use_db_locked and hid in db_cob_map:
            dbc = db_cob_map[hid]
            progs_asig = list(dbc["programas_asignados"] or [])
            progs_gap = list(dbc["programas_brecha"] or [])
            m_asig = float(dbc["monto_total_q"] or 0.0)
            m_gap = float(dbc["monto_brecha_q"] or 0.0)
            estado_fila = dbc["estado_lote"]
            bloqueado_fila = bool(dbc["listado_bloqueado"])
        else:
            progs_asig = []
            progs_gap = []
            m_asig = 0.0
            m_gap = 0.0
            for p in elig:
                m_p = montos[p]
                if req.modo_presupuesto == "DEMANDA_TOTAL":
                    can_assign = True
                else:
                    within_slot = assigned_counts[p] < cupos[p]
                    within_q = (techo_q <= 0.0) or (cubierto_q + m_p <= techo_q + 1e-6)
                    can_assign = within_slot and within_q

                if can_assign:
                    progs_asig.append(p)
                    assigned_counts[p] += 1
                    m_asig += m_p
                    cubierto_q += m_p
                else:
                    progs_gap.append(p)
                    gap_counts[p] += 1
                    m_gap += m_p
                    brecha_total_q += m_p

            estado_fila = (
                "SIN_CUPO_BRECHA"
                if (elig and not progs_asig)
                else (
                    act_row["estado_lote"]
                    if act_row
                    else ("CANCELADO_SIN_IMPACTO" if evt["estado"] == "CANCELADO_SIN_IMPACTO" else "EN_TRAMITE")
                )
            )
            bloqueado_fila = bool(act_row and act_row["listado_bloqueado"])

        if use_db_locked:
            for p in progs_asig:
                assigned_counts[p] = assigned_counts.get(p, 0) + 1
            for p in progs_gap:
                gap_counts[p] = gap_counts.get(p, 0) + 1
            cubierto_q += m_asig
            brecha_total_q += m_gap

        r["programas_asignados"] = progs_asig
        r["programas_brecha"] = progs_gap
        r["monto_asignado_q"] = round(m_asig, 2)
        r["monto_brecha_q"] = round(m_gap, 2)
        r["estado_asignacion"] = estado_fila
        r["bloqueado_fila"] = bloqueado_fila

        if progs_asig:
            hogares_cubiertos_total += 1
            if len(progs_asig) >= 2:
                hogares_multiprograma += 1
            if progs_gap:
                hogares_cubiertos_parcial += 1
            ck = "+".join(progs_asig)
            combo_counts[ck] = combo_counts.get(ck, 0) + 1
        elif elig:
            hogares_solo_brecha += 1

    # 5. Filtro de tabla NA y paginación RBAC
    if req.na_filter == "CUBIERTO":
        na_filtered = [r for r in scored_rows if len(r["programas_asignados"]) > 0]
    elif req.na_filter == "MULTIPROGRAMA":
        na_filtered = [r for r in scored_rows if len(r["programas_asignados"]) >= 2]
    elif req.na_filter == "BRECHA":
        na_filtered = [r for r in scored_rows if len(r["programas_brecha"]) > 0]
    else:
        na_filtered = scored_rows

    total_na = len(na_filtered)
    total_pages = max(1, (total_na + req.page_size - 1) // req.page_size)
    page_num = min(req.page, total_pages)
    start_idx = (page_num - 1) * req.page_size
    page_slice = [] if is_visualizador else na_filtered[start_idx : start_idx + req.page_size]

    formatted_na = []
    for r in page_slice:
        ident = format_household_identity(r, pii_unlocked=pii_unlocked)
        formatted_na.append(
            {
                "orden_prioridad": r["orden_prioridad"],
                "hogar_id": r["hogar_id"],
                "cod_mun": r["cod_mun"],
                "municipio": r["municipio"],
                "ig6_cod_poblado": r["ig6_cod_poblado"],
                "ig6_lugar_poblado": r["ig6_lugar_poblado"],
                "titular_visible": ident["titular_visible"],
                "cui_visible": ident["cui_visible"],
                "hogar_sin_adulto_registrado": bool(r["hogar_sin_adulto_registrado"]),
                "personas_reales": int(r["personas_reales"]),
                "menores_hogar": int(r["menores_hogar"] or 0),
                "estrato_t0": r["estrato_t0"],
                "origen_lpav": r["origen_lpav"],
                "lpav_efectivo": r["lpav_efectivo"],
                "converge_lpav": bool(r["converge_lpav"]),
                "puntaje_etico_escudo": r["puntaje_etico_escudo"],
                "criterios_eticos": r["criterios_eticos"],
                "zona_efectiva": r["zona_efectiva"],
                "severidad_dominante": r["severidad_dominante"],
                "amenazas": r["amenazas"],
                "programas_elegibles": r["programas_elegibles"],
                "programas_asignados": r["programas_asignados"],
                "programas_brecha": r["programas_brecha"],
                "monto_asignado_q": r["monto_asignado_q"],
                "monto_brecha_q": r["monto_brecha_q"],
                "estado_asignacion": r["estado_asignacion"],
                "bloqueado_fila": bool(r["bloqueado_fila"]),
                "utm16n_x": round(float(r["utm16n_x"]), 1),
                "utm16n_y": round(float(r["utm16n_y"]), 1),
            }
        )

    cobertura_pct = round((cubierto_q / demanda_total_q * 100.0), 1) if demanda_total_q > 0 else 100.0

    programs_breakdown = [
        {
            "programa_cod": p,
            "institucion": p.split("_")[0],
            "nombre": PROG_LABELS[p],
            "monto_unitario_q": round(montos[p], 2),
            "cupo_techo": cupos[p] if req.modo_presupuesto == "TECHO_CUPOS_Q" else demand_counts[p],
            "hogares_elegibles": demand_counts[p],
            "hogares_cubiertos": assigned_counts[p],
            "hogares_brecha": gap_counts[p],
            "demanda_q": round(demand_counts[p] * montos[p], 2),
            "cubierto_q": round(assigned_counts[p] * montos[p], 2),
            "brecha_q": round(gap_counts[p] * montos[p], 2),
        }
        for p in PROG_ORDER
    ]

    persisted_desemb_q = sum(float(v["monto_desembolsado_q"] or 0) for v in db_cob_map.values())
    persisted_locked_cnt = sum(1 for v in db_cob_map.values() if v["listado_bloqueado"])

    activacion_vigente = {
        "activacion_id": (act_row["activacion_id"] if act_row else evt.get("activacion_escudo_id")) or None,
        "sin_escudo_subito": evt["flujo"] == "SALTO_SIN_ESCUDO" and act_row is None,
        "estado_lote": (act_row["estado_lote"] if act_row else ("CANCELADO_SIN_IMPACTO" if evt["estado"] == "CANCELADO_SIN_IMPACTO" else "SIMULACION_SIN_GUARDAR")),
        "listado_bloqueado": bool(act_row["listado_bloqueado"]) if act_row else False,
        "folio_hash_bloqueo": act_row["folio_hash_bloqueo"] if act_row else None,
        "bloqueado_por": act_row["bloqueado_por"] if act_row else None,
        "bloqueado_en": act_row["bloqueado_en"].isoformat() if act_row and act_row.get("bloqueado_en") else None,
        "total_hogares_bd": len(db_cob_map),
        "hogares_bloqueados_bd": persisted_locked_cnt,
        "monto_desembolsado_bd_q": round(persisted_desemb_q, 2),
        "acta_firmas": (act_row["acta_firmas_json"] if act_row and act_row.get("acta_firmas_json") else ActaFirmasPayload().model_dump()),
        "narrativa_ia_texto": act_row["narrativa_ia_texto"] if act_row else None,
        "view_source_aplicado": "BLOQUEADO_DB" if use_db_locked else "SIMULACION_VIVA",
    }

    res = {
        "evento": {
            "evento_id": evt["evento_id"],
            "nombre": evt["nombre"],
            "flujo": evt["flujo"],
            "estado": evt["estado"],
            "corte_id": corte_id,
            "padron_version_id": evt["padron_version_id"],
            "activacion_escudo_id": activacion_vigente["activacion_id"],
        },
        "cod_muns": req.cod_muns,
        "trigger_convergente": {
            "tipo_amenaza": req.hazard_filter,
            "nombre_escenario": trig_cat["nombre_escenario"],
            "fuente_oficial": effective_fuente,
            "regla_umbral": effective_regla,
            "ventana_valor": int(req.ventana_valor),
            "ventana_unidad": req.ventana_unidad,
            "umbral_lpav_min": effective_umbral_lpav,
            "corte_radar_usado": corte_id,
            "hogares_con_lpav_congelada": eth_counts["congelados_corte"],
            "hogares_convergentes": eth_counts["convergen_lpav"],
        },
        "priorizacion_etica": {
            "pesos_normalizados_pct": norm_weights_pct,
            "resumen": {
                "hogares_pobreza_extrema": eth_counts["pobreza_extrema"],
                "hogares_con_ninez": eth_counts["ninez"],
                "hogares_sin_adulto_ley_pina": eth_counts["sin_adulto_ley_pina"],
                "hogares_jefatura_femenina": eth_counts["jefatura_femenina"],
                "hogares_con_discapacidad": eth_counts["discapacidad"],
                "puntaje_etico_promedio": round(
                    sum(float(r["puntaje_etico_escudo"]) for r in scored_rows) / len(scored_rows), 1
                )
                if scored_rows
                else 0.0,
            },
        },
        "mirror_radar": radar_res,
        "asignacion_resumen": {
            "modo_presupuesto": req.modo_presupuesto,
            "acumulable": bool(req.acumulable),
            "techo_presupuesto_q": round(techo_q, 2),
            "hogares_elegibles": hogares_elegibles,
            "hogares_cubiertos": hogares_cubiertos_total,
            "hogares_cubiertos_parcial_con_brecha": hogares_cubiertos_parcial,
            "hogares_sin_cupo_brecha_total": hogares_solo_brecha,
            "hogares_multiprograma_2omas": hogares_multiprograma,
            "demanda_total_q": round(demanda_total_q, 2),
            "cubierto_q": round(cubierto_q, 2),
            "brecha_financiera_q": round(brecha_total_q, 2),
            "cobertura_financiera_pct": cobertura_pct,
            "combinaciones_acumulables": [
                {"combo": k, "hogares": v}
                for k, v in sorted(combo_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            ],
        },
        "programas_breakdown": programs_breakdown,
        "activacion_vigente": activacion_vigente,
        "na_page": {
            "rbac_masked_view": is_visualizador,
            "pii_unlocked": pii_unlocked,
            "page": page_num,
            "page_size": req.page_size,
            "total_rows": total_na,
            "total_pages": total_pages,
            "rows": formatted_na,
        },
    }
    if include_all_rows:
        res["rows_internal"] = scored_rows
        res["na_filtered_internal"] = na_filtered
    return res


def save_batch_state(req: EscudoBatchSaveRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    if user["rol"] == "visualizador":
        raise PermissionError("RBAC: El rol 'visualizador' no puede activar ni modificar lotes ESCUDO.")

    evento_id = req.analysis.evento_id
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT activacion_id, listado_bloqueado, folio_hash_bloqueo FROM public.activaciones_escudo WHERE evento_id = %s;",
                (evento_id,),
            )
            existing = cur.fetchone()
            if existing and existing["listado_bloqueado"]:
                raise ValueError(
                    f"LISTADO_BLOQUEADO: La Nómina Anticipatoria (NA) de {evento_id} está bloqueada ({existing['folio_hash_bloqueo']}). "
                    "Requiere desbloqueo auditado por rol admin antes de modificar."
                )

    sim_req = req.analysis.model_copy(update={"view_source": "SIMULACION_VIVA"})
    res = analyze_escudo(sim_req, {**user, "rol": "analista_tecnico"}, include_all_rows=True)
    rows: List[Dict[str, Any]] = res["rows_internal"]
    fin = res["asignacion_resumen"]

    is_cancel = req.estado_lote == "CANCELADO_SIN_IMPACTO"
    is_disbursed = req.estado_lote == "DESEMBOLSADO"
    effective_lock = bool(req.bloquear_listado or is_disbursed)

    activacion_id = (existing["activacion_id"] if existing else None) or f"ESC-{evento_id.replace('EVT-', '')}"

    folio_hash = None
    if effective_lock:
        sig_payload = "|".join(
            f"{r['hogar_id']}:{','.join(r['programas_asignados'])}:{r['monto_asignado_q']}"
            for r in rows[:2000]
            if r["programas_elegibles"]
        )
        raw_sig = f"{evento_id}|{activacion_id}|{req.estado_lote}|{fin['cubierto_q']}|{sig_payload}"
        folio_hash = "SHA256-" + hashlib.sha256(raw_sig.encode("utf-8")).hexdigest()[:20].upper()

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.activaciones_escudo (
                    activacion_id, evento_id, corte_radar_id, cod_muns, tipo_amenaza,
                    fuente_trigger, regla_trigger, ventana_valor, ventana_unidad, umbral_lpav_min,
                    modo_presupuesto, acumulable, techo_presupuesto_q,
                    cupo_mides, cupo_maga, cupo_conred,
                    monto_mides_q, monto_maga_q, monto_conred_q,
                    pesos_eticos_json, estado_lote, listado_bloqueado, folio_hash_bloqueo,
                    bloqueado_por, bloqueado_en, acta_firmas_json, narrativa_ia_texto,
                    resumen_financiero_json, institucion_autora, creado_por, actualizado_en
                )
                VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s::jsonb, %s, %s, %s,
                    %s, CASE WHEN %s THEN now() ELSE NULL END, %s::jsonb, %s,
                    %s::jsonb, %s, %s, now()
                )
                ON CONFLICT (evento_id) DO UPDATE SET
                    corte_radar_id = EXCLUDED.corte_radar_id,
                    cod_muns = EXCLUDED.cod_muns,
                    tipo_amenaza = EXCLUDED.tipo_amenaza,
                    fuente_trigger = EXCLUDED.fuente_trigger,
                    regla_trigger = EXCLUDED.regla_trigger,
                    ventana_valor = EXCLUDED.ventana_valor,
                    ventana_unidad = EXCLUDED.ventana_unidad,
                    umbral_lpav_min = EXCLUDED.umbral_lpav_min,
                    modo_presupuesto = EXCLUDED.modo_presupuesto,
                    acumulable = EXCLUDED.acumulable,
                    techo_presupuesto_q = EXCLUDED.techo_presupuesto_q,
                    cupo_mides = EXCLUDED.cupo_mides,
                    cupo_maga = EXCLUDED.cupo_maga,
                    cupo_conred = EXCLUDED.cupo_conred,
                    monto_mides_q = EXCLUDED.monto_mides_q,
                    monto_maga_q = EXCLUDED.monto_maga_q,
                    monto_conred_q = EXCLUDED.monto_conred_q,
                    pesos_eticos_json = EXCLUDED.pesos_eticos_json,
                    estado_lote = EXCLUDED.estado_lote,
                    listado_bloqueado = EXCLUDED.listado_bloqueado,
                    folio_hash_bloqueo = EXCLUDED.folio_hash_bloqueo,
                    bloqueado_por = EXCLUDED.bloqueado_por,
                    bloqueado_en = EXCLUDED.bloqueado_en,
                    acta_firmas_json = EXCLUDED.acta_firmas_json,
                    narrativa_ia_texto = COALESCE(EXCLUDED.narrativa_ia_texto, public.activaciones_escudo.narrativa_ia_texto),
                    resumen_financiero_json = EXCLUDED.resumen_financiero_json,
                    actualizado_en = now();
                """,
                (
                    activacion_id,
                    evento_id,
                    res["evento"]["corte_id"],
                    req.analysis.cod_muns,
                    req.analysis.hazard_filter,
                    req.analysis.fuente_trigger,
                    res["trigger_convergente"]["regla_umbral"],
                    req.analysis.ventana_valor,
                    req.analysis.ventana_unidad,
                    req.analysis.umbral_lpav_min,
                    req.analysis.modo_presupuesto,
                    req.analysis.acumulable,
                    req.analysis.techo_presupuesto_q,
                    req.analysis.cupo_mides,
                    req.analysis.cupo_maga,
                    req.analysis.cupo_conred,
                    req.analysis.monto_mides_q,
                    req.analysis.monto_maga_q,
                    req.analysis.monto_conred_q,
                    json.dumps(req.analysis.ethical_weights.model_dump()),
                    req.estado_lote,
                    effective_lock,
                    folio_hash,
                    user["username"] if effective_lock else None,
                    effective_lock,
                    json.dumps(req.acta_firmas.model_dump()),
                    req.narrativa_ia_texto,
                    json.dumps(
                        {
                            "demanda_total_q": fin["demanda_total_q"],
                            "cubierto_q": 0.0 if is_cancel else fin["cubierto_q"],
                            "brecha_q": fin["brecha_financiera_q"],
                        }
                    ),
                    user["institucion"],
                    user["username"],
                ),
            )

            # Actualizar public.eventos_emergencia manteniendo consistencia con BRUJULA
            cur.execute("SELECT estado, tiene_edan FROM public.eventos_emergencia WHERE evento_id = %s;", (evento_id,))
            ev_cur = cur.fetchone()
            if ev_cur:
                if is_cancel:
                    next_ev_state = "CANCELADO_SIN_IMPACTO"
                elif ev_cur["estado"] == "CANCELADO_SIN_IMPACTO":
                    next_ev_state = "IMPACTO_BRUJULA" if ev_cur["tiene_edan"] else "ESCUDO_ACTIVO"
                else:
                    next_ev_state = ev_cur["estado"]
                cur.execute(
                    """
                    UPDATE public.eventos_emergencia
                    SET activacion_escudo_id = %s,
                        estado = %s
                    WHERE evento_id = %s;
                    """,
                    (activacion_id, next_ev_state, evento_id),
                )

            # Propagacion viva a public.cobertura_escudo_hogares (consumida directamente por BRUJULA P1)
            cur.execute("DELETE FROM public.cobertura_escudo_hogares WHERE evento_id = %s;", (evento_id,))
            inserts = []
            for r in rows:
                elig = r["programas_elegibles"]
                if not elig:
                    continue
                progs_asig = r["programas_asignados"]
                progs_gap = r["programas_brecha"]
                m_asig = float(r["monto_asignado_q"])
                m_gap = float(r["monto_brecha_q"])

                if is_cancel:
                    row_state = "CANCELADO_SIN_IMPACTO"
                    m_tot_row = 0.0
                    m_des_row = 0.0
                    m_mides_row = 0.0
                elif not progs_asig:
                    row_state = "SIN_CUPO_BRECHA"
                    m_tot_row = 0.0
                    m_des_row = 0.0
                    m_mides_row = 0.0
                else:
                    row_state = req.estado_lote
                    m_tot_row = round(m_asig, 2)
                    if is_disbursed:
                        m_des_row = round(m_asig, 2)
                        m_mides_row = round(float(req.analysis.monto_mides_q) if "MIDES_BONO" in progs_asig else 0.0, 2)
                    else:
                        m_des_row = 0.0
                        m_mides_row = 0.0

                inserts.append(
                    (
                        evento_id,
                        activacion_id,
                        int(r["hogar_id"]),
                        progs_asig,
                        row_state,
                        m_tot_row,
                        m_des_row,
                        m_mides_row,
                        progs_gap,
                        m_gap,
                        float(r["puntaje_etico_escudo"]),
                        r["criterios_eticos"],
                        int(r["orden_prioridad"]),
                        effective_lock,
                    )
                )

            if inserts:
                cur.executemany(
                    """
                    INSERT INTO public.cobertura_escudo_hogares (
                        evento_id, activacion_escudo_id, hogar_id, programas_asignados, estado_lote,
                        monto_total_q, monto_desembolsado_q, monto_mides_desembolsado_q,
                        programas_brecha, monto_brecha_q, puntaje_etico_escudo,
                        criterios_eticos, orden_prioridad, listado_bloqueado
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
                    """,
                    inserts,
                )

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        f"ESCUDO_LOTE_{req.estado_lote}",
        f"{evento_id} ({activacion_id}): {len(inserts)} hogares · bloqueado={effective_lock} · hash={folio_hash or 'N/A'}",
        user.get("ip_origen", "127.0.0.1"),
    )

    return {
        "activacion_id": activacion_id,
        "evento_id": evento_id,
        "estado_lote": req.estado_lote,
        "listado_bloqueado": effective_lock,
        "folio_hash_bloqueo": folio_hash,
        "hogares_sincronizados_bd": len(inserts),
        "monto_desembolsado_q": round(sum(x[6] for x in inserts), 2),
    }


def unlock_batch_listado(req: EscudoUnlockRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    if user["rol"] != "admin":
        raise PermissionError("RBAC: Solo el rol 'admin' puede desbloquear un listado inmutable de Nómina Anticipatoria (NA).")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE public.activaciones_escudo
                SET listado_bloqueado = false,
                    actualizado_en = now()
                WHERE evento_id = %s
                RETURNING activacion_id, estado_lote, folio_hash_bloqueo;
                """,
                (req.evento_id,),
            )
            row = cur.fetchone()
            if not row:
                raise LookupError(f"No existe activación ESCUDO registrada para {req.evento_id}.")

            cur.execute(
                """
                UPDATE public.cobertura_escudo_hogares
                SET listado_bloqueado = false,
                    actualizado_en = now()
                WHERE evento_id = %s;
                """,
                (req.evento_id,),
            )

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        "DESBLOQUEO_LISTADO_NA_ADMIN",
        f"Evento {req.evento_id} ({row['activacion_id']}) · Folio anterior={row['folio_hash_bloqueo']} · Motivo: {req.motivo}",
        user.get("ip_origen", "127.0.0.1"),
    )
    return {
        "evento_id": req.evento_id,
        "activacion_id": row["activacion_id"],
        "listado_bloqueado": False,
        "motivo": req.motivo,
    }


def get_escudo_household_members(hogar_id: int, user: Dict[str, Any]) -> Dict[str, Any]:
    if user["rol"] == "visualizador":
        raise PermissionError("RBAC: El rol 'visualizador' no tiene acceso al padrón nominal de integrantes.")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, personas_id, hogar_id, cui_anon, nombre_persona, bono_social
                FROM public.rsh_personas
                WHERE hogar_id = %s
                ORDER BY id ASC;
                """,
                (hogar_id,),
            )
            members = cur.fetchall()
    if not members:
        raise LookupError(f"Hogar #{hogar_id} no encontrado en public.rsh_personas.")

    pii_unlocked = bool(user.get("pii_unlocked"))
    return {
        "hogar_id": hogar_id,
        "pii_unlocked": pii_unlocked,
        "members": [format_member_identity(m, pii_unlocked=pii_unlocked) for m in members],
    }
