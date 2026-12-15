import React, { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";
import { apiDownload, apiFetch } from "../api/client";
import { getActiveBuffersPayload, useMercStore } from "../store/useMercStore";
import type {
  AggOp,
  DeltaAnalysisResponse,
  DeltaEntryMode,
  DeltaHouseholdRow,
  DeltaLevel,
  DeltaOutputKind,
  DeltaRouteCode,
  HypotheticalSimResult,
  StratumBasis,
} from "../types/merc";
import { BufferSmartControl } from "./BufferSmartControl";
import { MercLoader } from "./MercLoader";
import { RadarMap } from "./RadarMap";

const SankeyChart: React.FC<{ sankey: DeltaAnalysisResponse["sankey"]; theme: "dark" | "light" }> = ({ sankey, theme }) => {
  const ref = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    if (!chartRef.current) chartRef.current = echarts.init(ref.current);
    const ch = chartRef.current;

    const colors: Record<string, string> = {
      "No Pobre": "#0d9488",
      Pobreza: "#f59e0b",
      "Pobreza Extrema": "#e11d48",
    };

    const nodesMap = new Map<string, any>();
    sankey.nodes.forEach((n) => {
      if (n.hogares > 0 || sankey.links.some((l) => l.source === n.id || l.target === n.id)) {
        nodesMap.set(n.id, {
          name: n.id,
          value: n.hogares,
          itemStyle: { color: colors[n.stratum] || "#64748b" },
          label: {
            formatter: () => `${n.stage} · ${n.stratum}\n${n.hogares.toLocaleString()} (${n.pct}%)`,
            color: theme === "dark" ? "#e2e8f0" : "#0f172a",
            fontSize: 10,
            fontWeight: "bold",
          },
        });
      }
    });

    if (nodesMap.size === 0 || sankey.links.length === 0) {
      ch.clear();
      return;
    }

    ch.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "item",
        triggerOn: "mousemove",
        formatter: (p: any) => {
          if (p.dataType === "edge") {
            return `${p.data.source} ➔ ${p.data.target}<br/><b>${p.data.value.toLocaleString()} hogares</b> (${p.data.pct}%)`;
          }
          return `${p.name}: <b>${(p.value || 0).toLocaleString()} hogares</b>`;
        },
      },
      series: [
        {
          type: "sankey",
          left: 12,
          right: 130,
          top: 12,
          bottom: 12,
          nodeWidth: 16,
          nodeGap: 14,
          draggable: false,
          emphasis: { focus: "adjacency" },
          data: Array.from(nodesMap.values()),
          links: sankey.links.map((l) => ({
            source: l.source,
            target: l.target,
            value: l.value,
            pct: l.pct,
            lineStyle: { color: "gradient", opacity: 0.42, curveness: 0.5 },
          })),
        },
      ],
    });

    const onResize = () => ch.resize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [sankey, theme]);

  useEffect(() => {
    return () => {
      chartRef.current?.dispose();
      chartRef.current = null;
    };
  }, []);

  if (sankey.denominador_con_rsh === 0) {
    return (
      <div className="p-4 rounded-xl border border-slate-800 text-slate-400 text-center">
        Sin hogares con línea base RSH en el filtro actual para trazar flujos T0 ➔ T1 ➔ T3.
      </div>
    );
  }
  return <div ref={ref} className="w-full h-56" />;
};

const TrajectoryChart: React.FC<{ curva: HypotheticalSimResult["curva_trayectoria"]; theme: "dark" | "light" }> = ({
  curva,
  theme,
}) => {
  const ref = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    if (!chartRef.current) chartRef.current = echarts.init(ref.current);
    const ch = chartRef.current;
    const textColor = theme === "dark" ? "#cbd5e1" : "#1e293b";

    ch.setOption({
      backgroundColor: "transparent",
      tooltip: { trigger: "axis" },
      legend: {
        data: ["Con Ruta Estatal", "Sin Intervención (Contrafactual)", "Línea Base T0"],
        textStyle: { color: textColor, fontSize: 10 },
        top: 2,
      },
      grid: { left: 48, right: 20, top: 34, bottom: 26 },
      xAxis: {
        type: "category",
        data: curva.map((c) => `Día ${c.dia}`),
        axisLabel: { color: textColor, fontSize: 10 },
      },
      yAxis: {
        type: "value",
        axisLabel: { color: textColor, fontSize: 10, formatter: (v: number) => `Q${v}` },
        splitLine: { lineStyle: { color: theme === "dark" ? "#1e293b" : "#e2e8f0" } },
      },
      series: [
        {
          name: "Con Ruta Estatal",
          type: "line",
          smooth: true,
          data: curva.map((c) => c.con_intervencion_q),
          lineStyle: { color: "#10b981", width: 3 },
          itemStyle: { color: "#10b981" },
          areaStyle: { color: "rgba(16, 185, 129, 0.14)" },
        },
        {
          name: "Sin Intervención (Contrafactual)",
          type: "line",
          smooth: true,
          data: curva.map((c) => c.sin_intervencion_q),
          lineStyle: { color: "#94a3b8", width: 2, type: "dashed" },
          itemStyle: { color: "#94a3b8" },
        },
        {
          name: "Línea Base T0",
          type: "line",
          data: curva.map((c) => c.linea_base_t0_q),
          lineStyle: { color: "#0ea5e9", width: 1.5, type: "dotted" },
          itemStyle: { color: "#0ea5e9" },
        },
      ],
    });

    const onResize = () => ch.resize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [curva, theme]);

  useEffect(() => {
    return () => {
      chartRef.current?.dispose();
      chartRef.current = null;
    };
  }, []);

  return <div ref={ref} className="w-full h-56" />;
};

export const DeltaWorkspace: React.FC = () => {
  const store = useMercStore();
  const [data, setData] = useState<DeltaAnalysisResponse | null>(null);
  const [loading, setLoading] = useState(false);

  // Drill-down detail & RSH2 version modal
  const [expandedHogarId, setExpandedHogarId] = useState<number | null>(null);
  const [detailByHogar, setDetailByHogar] = useState<Record<number, any>>({});
  const [rsh2ModalRow, setRsh2ModalRow] = useState<DeltaHouseholdRow | null>(null);
  const [rsh2Days, setRsh2Days] = useState<number>(180);
  const [rsh2Income, setRsh2Income] = useState<number>(2100);
  const [rsh2Obs, setRsh2Obs] = useState<string>("Verificación longitudinal 0–180 días en campo");
  const [savingRsh2, setSavingRsh2] = useState(false);
  const [ingestingRsh2, setIngestingRsh2] = useState(false);

  // Hypothetical Simulator state
  const [simReq, setSimReq] = useState({
    estrato_t0: "Pobreza" as "No Pobre" | "Pobreza" | "Pobreza Extrema",
    es_agricola: true,
    personas_hogar: 5,
    menores_hogar: 2,
    ingreso_mensual_t0_q: 2100,
    rai_vivienda_t0: 68,
    ha_cultivo_t0: 1.2,
    umbral_extrema_pc_q: 280,
    umbral_pobreza_pc_q: 520,
    viv_pct: 85,
    ing_pct: 75,
    prod_pct: 80,
    alim_pct: 70,
    multiamenaza: false,
    escudo_estado: "DESEMBOLSADO" as "DESEMBOLSADO" | "EN_TRAMITE" | "CANCELADO_SIN_IMPACTO" | "SIN_ESCUDO",
    escudo_monto_q: 1450,
    ruta_override: "AUTO" as "AUTO" | "RUTA_INTEGRAL_AB" | "RUTA_A" | "RUTA_B" | "RUTA_C" | "SIN_INTERVENCION",
    dias_seguimiento: 180,
    referencia_hogar_id: null as number | null,
  });
  const [simRes, setSimRes] = useState<HypotheticalSimResult | null>(null);
  const [simLoading, setSimLoading] = useState(false);

  const { buffer_m: bufMeters, buffers_by_hazard: hazBufs } = getActiveBuffersPayload(store);

  const buildPayload = () => ({
    cod_muns: store.codMuns,
    evento_id: store.eventoId,
    corte_id: null,
    entry_mode: store.deltaEntryMode,
    buffer_m: bufMeters,
    buffers_by_hazard: hazBufs,
    hazard_filter: store.hazardFilter,
    stratum_basis: store.stratumBasis,
    weights: store.weights,
    delta_weights: store.deltaWeights,
    mz_factor: store.mzFactor,
    umbral_extrema_pc_q: 280.0,
    umbral_pobreza_pc_q: 520.0,
    route_filter: store.deltaRouteFilter,
    level_filter: store.deltaLevelFilter,
    poblado_filter: store.pobladoFilter,
    only_sin_rsh: store.deltaOnlySinRsh,
    agg_op: store.aggOp,
    page: store.page,
    page_size: 8,
  });

  useEffect(() => {
    if (!store.token) return;
    let cancelled = false;
    setLoading(true);
    apiFetch<DeltaAnalysisResponse>("/api/delta/analyze", {
      method: "POST",
      body: JSON.stringify(buildPayload()),
    })
      .then((res) => {
        if (cancelled) return;
        setData(res);
        setLoading(false);
      })
      .catch((err) => {
        if (cancelled) return;
        setLoading(false);
        store.showToast(err.message, "error");
      });
    return () => {
      cancelled = true;
    };
  }, [
    store.token,
    store.codMuns,
    store.eventoId,
    store.deltaEntryMode,
    bufMeters,
    store.bufferPerHazard,
    store.hazardBuffersM,
    store.hazardFilter,
    store.stratumBasis,
    store.weights,
    store.deltaWeights,
    store.deltaRouteFilter,
    store.deltaLevelFilter,
    store.pobladoFilter,
    store.deltaOnlySinRsh,
    store.aggOp,
    store.page,
    store.user?.rol,
    store.user?.pii_unlocked,
    store.refreshCounter,
  ]);

  useEffect(() => {
    if (!store.token || store.deltaSubtab !== "SIMULADOR") return;
    let cancelled = false;
    setSimLoading(true);
    apiFetch<HypotheticalSimResult>("/api/delta/simulate-case", {
      method: "POST",
      body: JSON.stringify({ ...simReq, delta_weights: store.deltaWeights }),
    })
      .then((res) => {
        if (cancelled) return;
        setSimRes(res);
        setSimLoading(false);
      })
      .catch(() => {
        if (!cancelled) setSimLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [store.token, store.deltaSubtab, simReq, store.deltaWeights]);

  const toggleExpandHogar = async (hogarId: number) => {
    if (expandedHogarId === hogarId) {
      setExpandedHogarId(null);
      return;
    }
    setExpandedHogarId(hogarId);
    try {
      const res = await apiFetch<any>(
        `/api/delta/household/${hogarId}?evento_id=${encodeURIComponent(store.eventoId)}&entry_mode=${store.deltaEntryMode}`
      );
      setDetailByHogar((prev) => ({ ...prev, [hogarId]: res }));
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleDownloadIndividualFicha = async (hogarId: number, fmt: "pdf" | "jpg") => {
    const ext = fmt === "pdf" ? "pdf" : "jpg";
    try {
      await apiDownload(
        `/api/delta/household/${hogarId}/ficha/${fmt}?evento_id=${encodeURIComponent(store.eventoId)}&entry_mode=${store.deltaEntryMode}`,
        `MERC_DELTA_Ficha_Hogar_${hogarId}_${store.eventoId}.${ext}`,
        { method: "POST" }
      );
      store.showToast(`✅ Ficha Individual de Recuperación Hogar #${hogarId} (${fmt.toUpperCase()}) descargada.`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleLoadIntoSim = (h: DeltaHouseholdRow) => {
    setSimReq({
      estrato_t0:
        h.estrato_t0 === "No Pobre" || h.estrato_t0 === "Pobreza" || h.estrato_t0 === "Pobreza Extrema"
          ? h.estrato_t0
          : "Pobreza Extrema",
      es_agricola: h.es_agricola_demo,
      personas_hogar: Math.max(1, h.personas_reales),
      menores_hogar: h.menores_hogar,
      ingreso_mensual_t0_q: Math.max(300, Math.round(h.ingreso_t0_q)),
      rai_vivienda_t0: 70,
      ha_cultivo_t0: h.ha_cultivo_demo,
      umbral_extrema_pc_q: 280,
      umbral_pobreza_pc_q: 520,
      viv_pct: h.vec_viv.pct,
      ing_pct: h.vec_ing.pct,
      prod_pct: h.vec_prod.pct,
      alim_pct: h.vec_alim.pct,
      multiamenaza: false,
      escudo_estado:
        h.escudo_trace.estado_lote === "DESEMBOLSADO"
          ? "DESEMBOLSADO"
          : h.escudo_trace.estado_lote === "EN_TRAMITE"
          ? "EN_TRAMITE"
          : h.escudo_trace.estado_lote === "CANCELADO_SIN_IMPACTO"
          ? "CANCELADO_SIN_IMPACTO"
          : "SIN_ESCUDO",
      escudo_monto_q: h.descuento_escudo_q > 0 ? h.descuento_escudo_q : h.escudo_trace.monto_en_tramite_q || 1450,
      ruta_override: "AUTO",
      dias_seguimiento: 180,
      referencia_hogar_id: h.hogar_id,
    });
    store.setDeltaSubtab("SIMULADOR");
    store.showToast(`🧪 Hogar #${h.hogar_id} cargado en el Simulador de Caso Hipotético.`, "ok");
  };

  const handleSaveRsh2Version = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rsh2ModalRow) return;
    setSavingRsh2(true);
    try {
      const res = await apiFetch<any>("/api/delta/rsh2/record", {
        method: "POST",
        body: JSON.stringify({
          evento_id: store.eventoId,
          hogar_id: rsh2ModalRow.hogar_id,
          dias_post_evento: rsh2Days,
          ingreso_t3_rsh2_q: rsh2Income,
          observaciones_rsh2: rsh2Obs,
        }),
      });
      setRsh2ModalRow(null);
      store.bumpRefresh();
      store.showToast(
        `✅ Registrada versión v${res.rsh2_record.version_num} en public.seguimiento_rsh2 (${res.rsh2_record.estado_rsh2}). RSH T0 intacto.`,
        "ok"
      );
    } catch (err: any) {
      store.showToast(err.message, "error");
    } finally {
      setSavingRsh2(false);
    }
  };

  const handleIngestRsh2 = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setIngestingRsh2(true);
    try {
      const fd = new FormData();
      fd.append("evento_id", store.eventoId);
      fd.append("file", file);
      const res = await apiFetch<any>("/api/delta/rsh2/ingest", { method: "POST", body: fd });
      store.bumpRefresh();
      store.showToast(`✅ Lote RSH2 ${res.lote_id}: ${res.validos} versiones nuevas, ${res.cuarentena} cuarentena.`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    } finally {
      setIngestingRsh2(false);
    }
  };

  const handleExport = async (fmt: "pdf" | "jpg" | "xlsx" | "csv" | "gpkg", kind: DeltaOutputKind) => {
    const ext = fmt === "gpkg" ? "EPSG32616.gpkg" : fmt;
    const prefix = kind === "MATRIZ_COMUNITARIA_PRODUCTIVA" ? `MERC_DELTA_Matriz_Comunitaria_${store.eventoId}` : `MERC_DELTA_RSH2_${store.eventoId}`;
    try {
      await apiDownload(`/api/delta/export/${fmt}`, `${prefix}.${ext}`, {
        method: "POST",
        body: JSON.stringify({
          analysis: buildPayload(),
          output_kind: kind,
        }),
      });
      store.showToast(`✅ Exportado ${prefix}.${ext} con Sello Forense.`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleExportSim = async (fmt: "pdf" | "jpg") => {
    try {
      await apiDownload(`/api/delta/simulate-case/export/${fmt}`, `MERC_DELTA_Caso_Hipotetico.${fmt}`, {
        method: "POST",
        body: JSON.stringify({ ...simReq, delta_weights: store.deltaWeights }),
      });
      store.showToast(`✅ Informe Simulador Caso Hipotético (${fmt.toUpperCase()}) descargado.`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const evt = data?.evento;
  const k = data?.kpis;
  const mapColCls = store.viewMode === "map" ? "lg:col-span-12" : store.viewMode === "dashboard" ? "hidden" : "lg:col-span-5";
  const dashColCls = store.viewMode === "dashboard" ? "lg:col-span-12" : store.viewMode === "map" ? "hidden" : "lg:col-span-7";

  return (
    <div className="space-y-3 text-xs">
      {/* Cinta Operativa Fase 4 DELTA */}
      <section className="merc-panel p-3 space-y-2 border-t-2 border-emerald-500/60">
        <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="px-2.5 py-1 rounded-full font-black bg-emerald-500 text-slate-950">
              📐 FASE 4 · DELTA (T+2 · 0–180 Días · Recuperación y RSH2)
            </span>

            <select
              value={store.deltaEntryMode}
              onChange={(e) => store.setDeltaEntryMode(e.target.value as DeltaEntryMode)}
              className="px-2 py-1 rounded border border-slate-700 bg-slate-900 font-bold"
            >
              <option value="AUTO">Vía: Automática según Evento</option>
              <option value="CHAINED">🔗 Encadenada desde BRÚJULA (EDAN/LFHE)</option>
              <option value="PARAMETRIC">📐 Autónoma Polígono (Estimación Paramétrica)</option>
            </select>

            <select
              value={store.stratumBasis}
              onChange={(e) => store.setStratumBasis(e.target.value as StratumBasis)}
              className="px-2 py-1 rounded border border-slate-700 bg-slate-900 font-bold"
            >
              <option value="pmt_clas">Estrato: pmt_clas (Default)</option>
              <option value="nbi_clas">Estrato: nbi_clas</option>
              <option value="ipm_mix">Estrato: Combinado PMT+NBI+IPM</option>
            </select>

            <BufferSmartControl />
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                { id: "TABLERO", lbl: "📊 1. Sankey, Rutas A/B/C y Matriz" },
                { id: "COMUNITARIA_PRODUCTIVA", lbl: "🌾 2. Matriz Comunitaria Productiva" },
                { id: "SIMULADOR", lbl: "🧪 3. Simulador Caso Hipotético" },
                { id: "SEGUIMIENTO_RSH2", lbl: "📈 4. Seguimiento RSH2 (0–180d)" },
              ] as const
            ).map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => store.setDeltaSubtab(t.id)}
                className={`px-2.5 py-1.5 rounded-lg font-extrabold border transition ${
                  store.deltaSubtab === t.id
                    ? "bg-emerald-500 text-slate-950 border-emerald-400"
                    : "border-slate-700 text-slate-300 hover:border-emerald-400"
                }`}
              >
                {t.lbl}
              </button>
            ))}
          </div>
        </div>

        {/* Banners de Estado / Excepciones */}
        {evt?.es_cancelado_sin_impacto && (
          <div className="p-2.5 rounded-xl border border-rose-500/60 bg-rose-500/15 text-rose-300 font-semibold">
            🚫 <strong>Evento {evt.evento_id} cerrado como <code>CANCELADO_SIN_IMPACTO</code>:</strong> Fenómeno disipado sin hogares damnificados. No se asignan Rutas A/B/C ni se descuenta saldo de <code>ESCUDO</code>.
          </div>
        )}
        {evt?.leyenda_estimacion_preliminar && !evt.es_cancelado_sin_impacto && (
          <div className="p-2.5 rounded-xl border border-amber-500/60 bg-amber-500/15 text-amber-200 font-semibold">
            ⚠️ <strong>MODO_ESTIMACION_PARAMETRICA ACTIVO (Vía Autónoma sin EDAN):</strong> Los 4 vectores duales (<code>0..3</code> y <code>%</code>) se imputan según severidad del polígono y cruce SIG con <code>cultivos_demo</code>. Todas las salidas llevan sello <em>“Estimación Preliminar sin EDAN”</em>.
          </div>
        )}
      </section>

      {/* =================================================================== */}
      {/* SUBPESTAÑA 1: TABLERO PRINCIPAL (MAPA + SANKEY + RUTAS + MATRIZ)    */}
      {/* =================================================================== */}
      {store.deltaSubtab === "TABLERO" && (
        <div className="space-y-3">
          <main className="grid grid-cols-1 lg:grid-cols-12 gap-3">
            <section className={`${mapColCls} space-y-3`}>
              <RadarMap />

              {/* Motor de Pesos de los 4 Vectores Duales */}
              <div className="merc-panel p-3 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-bold">⚙️ Ponderación 4 Vectores DELTA (Redistribuye en No-Agrícolas)</span>
                  <span className="font-mono text-[11px] text-emerald-300">
                    RSH Base Intacto: {data?.inmutabilidad_rsh.rsh_hogares_intacto.toLocaleString() || "29,877"} hog.
                  </span>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                  {[
                    { k: "w_viv", lbl: "Vivienda" },
                    { k: "w_ing", lbl: "Ingresos" },
                    { k: "w_prod", lbl: "Cultivos/Act." },
                    { k: "w_alim", lbl: "Alimentación" },
                    { k: "cooc_factor", lbl: "Factor Multi" },
                  ].map((f) => (
                    <label key={f.k} className="p-2 rounded-lg border border-slate-800 bg-slate-900/50 block">
                      <span className="text-[10px] text-slate-400 block">{f.lbl}</span>
                      <input
                        type="number"
                        step={f.k === "cooc_factor" ? 0.05 : 5}
                        min={f.k === "cooc_factor" ? 1 : 0}
                        max={f.k === "cooc_factor" ? 2 : 100}
                        value={(store.deltaWeights as any)[f.k]}
                        onChange={(e) => store.setDeltaWeights({ [f.k]: Number(e.target.value) || 0 })}
                        className="mt-0.5 w-full bg-transparent font-mono font-bold focus:outline-none"
                      />
                    </label>
                  ))}
                </div>
              </div>
            </section>

            <section className={`${dashColCls} space-y-3 relative`}>
              {loading && !data && (
                <MercLoader
                  variant="panel"
                  phase="DELTA"
                  title="Fase 04 · DELTA (Recuperación)"
                  label="Calculando Delta multidimensional y trayectorias RSH2..."
                />
              )}
              {loading && Boolean(data) && (
                <MercLoader
                  variant="overlay"
                  phase="DELTA"
                  title="Actualizando DELTA"
                  label="Recalculando intensidad multidimensional, descuento ESCUDO y rutas..."
                />
              )}

              {data && k && (
                <>
                  {/* KPIs de Intensidad + Liquidación Neta con Descuento Exclusivo ESCUDO DESEMBOLSADO */}
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                    {data.levels_breakdown.map((lv) => {
                      const on = store.deltaLevelFilter === lv.nivel;
                      return (
                        <button
                          key={lv.nivel}
                          type="button"
                          onClick={() => store.setDeltaLevelFilter(on ? null : lv.nivel)}
                          className={`merc-panel p-2.5 text-left transition ${
                            on ? "ring-2 ring-emerald-400 bg-slate-800/80" : "hover:border-emerald-400/60"
                          }`}
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-bold" style={{ color: lv.color }}>● Delta {lv.nivel}</span>
                            <span className="font-mono text-[10px] text-slate-400">{lv.pct}%</span>
                          </div>
                          <div className="text-lg font-black font-mono mt-0.5">{lv.hogares.toLocaleString()} <span className="text-[11px] font-normal">hog.</span></div>
                          <div className="text-[10px] text-slate-400">{lv.personas.toLocaleString()} pers.</div>
                        </button>
                      );
                    })}
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                    <div className="merc-panel p-3">
                      <div className="text-slate-400">Hogares Analizados ({evt?.modo_entrada_efectivo})</div>
                      <div className="text-xl font-black font-mono mt-0.5">
                        {k.hogares_analizados.toLocaleString()} <span className="text-xs font-normal">({k.personas_analizadas.toLocaleString()} p)</span>
                      </div>
                      <div className="text-[11px] text-slate-400">
                        Delta media: <b>{k.delta_promedio_pct}%</b> · Resiliencia T0: <b>{k.vector_resiliencia_promedio}</b>
                      </div>
                    </div>
                    <div className="merc-panel p-3">
                      <div className="text-slate-400">Descuento ESCUDO (Solo <code>DESEMBOLSADO</code>)</div>
                      <div className="text-xl font-black font-mono mt-0.5 text-amber-400">
                        - Q {k.descuento_escudo_desembolsado_q.toLocaleString()}
                      </div>
                      <div className="text-[11px] text-slate-400">
                        Lote: <code>{evt?.estado_lote_escudo}</code> · En trámite (Q0 desc.): Q {k.monto_escudo_en_tramite_no_descontado_q.toLocaleString()}
                      </div>
                    </div>
                    <div className="merc-panel p-3">
                      <div className="text-slate-400">Inversión Neta Rutas A/B/C/A+B</div>
                      <div className="text-xl font-black font-mono mt-0.5 text-emerald-400">
                        Q {k.inversion_neta_total_q.toLocaleString()}
                      </div>
                      <div className="text-[11px] text-slate-400">
                        Bruto: Q {k.costo_bruto_total_q.toLocaleString()} · Recup. RSH2: {k.hogares_recuperados_o_superados}/{k.hogares_analizados}
                      </div>
                    </div>
                  </div>

                  {/* Diagrama Sankey T0 -> T1 -> T3 RSH2 */}
                  <div className="merc-panel p-3.5 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h2 className="text-sm font-bold">1. Diagrama Sankey Longitudinal (T0 RSH Inmutable ➔ T1 ➔ T3 RSH2)</h2>
                        <p className="text-slate-400">
                          <code>public.seguimiento_rsh2</code> versionada: <strong>jamás sobreescribe <code>rsh_hogares</code> ni <code>rsh_personas</code></strong>.
                          Denominador Sankey = <b>{data.sankey.denominador_con_rsh.toLocaleString()}</b> hogares con línea base RSH.
                        </p>
                      </div>
                      {(store.deltaRouteFilter || store.deltaLevelFilter || store.deltaOnlySinRsh) && (
                        <button
                          type="button"
                          onClick={() => {
                            store.setDeltaRouteFilter(null);
                            store.setDeltaLevelFilter(null);
                            store.setDeltaOnlySinRsh(false);
                          }}
                          className="px-2 py-1 rounded bg-emerald-500/20 text-emerald-300 font-bold"
                        >
                          Limpiar filtros ✕
                        </button>
                      )}
                    </div>

                    <SankeyChart sankey={data.sankey} theme={store.theme} />

                    {data.sankey.sin_linea_base_excluidos.hogares > 0 && (
                      <div className="px-2.5 py-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 text-[11px] text-amber-200 flex flex-wrap items-center justify-between gap-2">
                        <span>
                          🆕 <strong>+{data.sankey.sin_linea_base_excluidos.hogares} hogares ({data.sankey.sin_linea_base_excluidos.personas} pers.) con etiqueta <code>SIN_LINEA_BASE_RSH</code></strong>: priorizados en Rutas y Matriz abajo, pero <strong>excluidos del denominador del Sankey</strong> para no sesgar tasas.
                        </span>
                        <button
                          type="button"
                          onClick={() => store.setDeltaOnlySinRsh(!store.deltaOnlySinRsh)}
                          className={`px-2 py-0.5 rounded font-bold border ${
                            store.deltaOnlySinRsh ? "bg-amber-400 text-slate-950 border-amber-300" : "border-amber-400/60 text-amber-200"
                          }`}
                        >
                          {store.deltaOnlySinRsh ? "✓ Solo SIN_LINEA_BASE_RSH" : "Filtrar SIN_LINEA_BASE_RSH"}
                        </button>
                      </div>
                    )}
                  </div>

                  {/* 4 Rutas Oficiales de Clasificación (A, B, C, Integral A+B) */}
                  <div className="merc-panel p-3.5 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h2 className="text-sm font-bold">2. Clasificación Oficial de Respuesta Estatal (Rutas A, B, C e Integral A+B)</h2>
                        <p className="text-slate-400">Pulsa una ruta para filtrar la Matriz Diferencial y el mapa.</p>
                      </div>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-2">
                      {data.routes_cards.map((rc) => {
                        const on = store.deltaRouteFilter === rc.ruta_cod;
                        return (
                          <button
                            key={rc.ruta_cod}
                            type="button"
                            onClick={() => store.setDeltaRouteFilter(on ? null : (rc.ruta_cod as DeltaRouteCode))}
                            className={`text-left p-2.5 rounded-xl border transition ${
                              on ? "ring-2 ring-emerald-400 border-emerald-400 bg-slate-800/80" : "border-slate-800 bg-slate-900/50 hover:border-emerald-500/50"
                            }`}
                          >
                            <div className="font-extrabold text-emerald-300">{rc.codigo_corto}</div>
                            <div className="font-bold text-[11px] truncate">{rc.nombre_oficial.replace(`${rc.codigo_corto} · `, "")}</div>
                            <div className="text-[10px] text-slate-400 truncate">{rc.instituciones_rectoras}</div>
                            <div className="font-mono font-black text-sm mt-1">
                              {rc.hogares.toLocaleString()} hog · Q {rc.costo_neto_q.toLocaleString()}
                            </div>
                            {rc.descuento_escudo_q > 0 && (
                              <div className="text-[10px] text-amber-300 font-mono">-Q {rc.descuento_escudo_q.toLocaleString()} ESCUDO</div>
                            )}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </>
              )}
            </section>
          </main>

          {/* Matriz Diferencial de Impacto por Hogar + Descarga Directa Ficha Individual */}
          {data && (
            <section className="merc-panel p-4 space-y-3">
              <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2.5">
                <div>
                  <h2 className="text-sm font-bold">
                    3. Matriz Diferencial de Impacto por Hogar (T0 RSH ➔ 4 Vectores 0..3/% ➔ Ruta A/B/C ➔ RSH2)
                  </h2>
                  <p className="text-slate-400">
                    Descarga directa de <strong>Ficha Individual de Recuperación</strong> por hogar (PDF / JPG 300 DPI), simulación instantánea y versionamiento en <code>public.seguimiento_rsh2</code>.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <button type="button" onClick={() => handleExport("pdf", "TABLERO_DELTA_RSH2")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📄 PDF</button>
                  <button type="button" onClick={() => handleExport("jpg", "TABLERO_DELTA_RSH2")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">🖼️ JPG 300DPI</button>
                  <button type="button" onClick={() => handleExport("xlsx", "TABLERO_DELTA_RSH2")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📊 Excel (.xlsx)</button>
                  <button type="button" onClick={() => handleExport("csv", "TABLERO_DELTA_RSH2")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📑 CSV</button>
                  <button type="button" onClick={() => handleExport("gpkg", "TABLERO_DELTA_RSH2")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">🗺️ GPKG (ogr2ogr)</button>
                </div>
              </div>

              {data.delta_page.rbac_masked_view ? (
                <div className="p-4 rounded-xl border border-rose-500/40 bg-rose-500/10">
                  👁️ <strong>Rol visualizador:</strong> La matriz nominal y las fichas individuales por hogar están ocultas por protección PII.
                  Puedes consultar el Sankey agregado, las 4 tarjetas de Rutas A/B/C/A+B, la pestaña <strong>Matriz Comunitaria Productiva</strong> y el <strong>Simulador de Caso Hipotético</strong>.
                </div>
              ) : (
                <>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse">
                      <thead>
                        <tr className="border-b border-slate-800 text-slate-400">
                          <th className="py-2 px-2">Hogar (RBAC)</th>
                          <th className="py-2 px-2">Traza T0 ➔ T1 ➔ T3</th>
                          <th className="py-2 px-2">4 Vectores (0..3 y %)</th>
                          <th className="py-2 px-2">Delta / Resil.</th>
                          <th className="py-2 px-2">Ruta Oficial y Desc. ESCUDO</th>
                          <th className="py-2 px-2">Seguimiento RSH2</th>
                          <th className="py-2 px-2 text-right">Acciones Directas</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70">
                        {data.delta_page.rows.map((h) => {
                          const isExp = expandedHogarId === h.hogar_id;
                          const det = detailByHogar[h.hogar_id];
                          return (
                            <React.Fragment key={h.hogar_id}>
                              <tr className="hover:bg-slate-800/50">
                                <td className="py-2 px-2">
                                  <button type="button" onClick={() => toggleExpandHogar(h.hogar_id)} className="font-bold text-left text-emerald-300">
                                    {isExp ? "▾" : "▸"} {h.titular_visible}
                                  </button>
                                  <div className="font-mono text-[10.5px] text-slate-400">
                                    {h.municipio} · {h.ig6_lugar_poblado} [{h.ig6_cod_poblado}] · {h.cui_visible}
                                  </div>
                                </td>
                                <td className="py-2 px-2 text-[11px]">
                                  <div>
                                    <strong>T0:</strong>{" "}
                                    {h.sin_linea_base_rsh ? <span className="text-amber-300 font-bold">🆕 SIN_LINEA_BASE_RSH</span> : h.estrato_t0}
                                  </div>
                                  <div>
                                    <strong>T1:</strong> <span className="text-rose-400">{h.estrato_t1}</span> ➔{" "}
                                    <strong>T3:</strong> <span className="text-emerald-400">{h.estrato_t3_rsh2}</span>
                                  </div>
                                </td>
                                <td className="py-2 px-2 font-mono text-[10.5px]">
                                  V:{h.vec_viv.cod}({h.vec_viv.pct}%) · I:{h.vec_ing.cod}({h.vec_ing.pct}%)
                                  <br />
                                  P:{h.vec_prod.cod}({h.vec_prod.pct}%) · A:{h.vec_alim.cod}({h.vec_alim.pct}%)
                                </td>
                                <td className="py-2 px-2 font-mono">
                                  <span
                                    className={`px-2 py-0.5 rounded font-bold ${
                                      h.nivel_delta === "Crítica"
                                        ? "bg-rose-500/20 text-rose-300"
                                        : h.nivel_delta === "Alta"
                                        ? "bg-amber-500/20 text-amber-300"
                                        : h.nivel_delta === "Media"
                                        ? "bg-cyan-500/20 text-cyan-300"
                                        : "bg-emerald-500/20 text-emerald-300"
                                    }`}
                                  >
                                    Cód.{h.delta_cod} · {h.delta_pct}%
                                  </span>
                                  <div className="text-[10px] text-slate-400 mt-0.5">Resil. T0: {h.vector_resiliencia_t0}</div>
                                </td>
                                <td className="py-2 px-2">
                                  <div className="font-bold text-emerald-300">{h.ruta_nombre_oficial}</div>
                                  <div className="text-[10px] text-slate-400">{h.ruta_instituciones}</div>
                                  <div className="font-mono text-[10.5px]">
                                    Bruto Q{h.costo_bruto_q.toLocaleString()}
                                    {h.descuento_escudo_q > 0 ? (
                                      <span className="text-amber-300 font-bold"> - ESCUDO Q{h.descuento_escudo_q.toLocaleString()}</span>
                                    ) : h.escudo_trace.estado_lote === "EN_TRAMITE" ? (
                                      <span className="text-slate-400"> (ESCUDO EN_TRAMITE: Q0 desc.)</span>
                                    ) : null}{" "}
                                    = <strong>Q{h.costo_neto_q.toLocaleString()}</strong>
                                  </div>
                                </td>
                                <td className="py-2 px-2">
                                  <span className="px-2 py-0.5 rounded font-mono text-[10px] font-bold bg-slate-800 border border-slate-700">
                                    {h.estado_rsh2}
                                  </span>
                                  <div className="font-mono text-[10px] text-slate-400 mt-0.5">
                                    v{h.rsh2_version} · {h.rsh2_dias}d ({h.indice_recuperacion_pct}%)
                                  </div>
                                </td>
                                <td className="py-2 px-2 text-right">
                                  <div className="inline-flex flex-wrap justify-end gap-1">
                                    <button
                                      type="button"
                                      onClick={() => handleDownloadIndividualFicha(h.hogar_id, "pdf")}
                                      className="px-2 py-1 rounded border border-emerald-500/60 bg-emerald-500/15 text-emerald-200 font-bold hover:opacity-90"
                                      title="Descargar Ficha Individual de Recuperación (PDF)"
                                    >
                                      📄 Ficha
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => handleDownloadIndividualFicha(h.hogar_id, "jpg")}
                                      className="px-2 py-1 rounded border border-slate-700 font-bold"
                                      title="Descargar Ficha Individual (JPG 300 DPI)"
                                    >
                                      🖼️
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => handleLoadIntoSim(h)}
                                      className="px-2 py-1 rounded border border-sky-500/50 bg-sky-500/15 text-sky-200 font-bold"
                                      title="Cargar hogar en Simulador de Caso Hipotético"
                                    >
                                      🧪
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setRsh2ModalRow(h);
                                        setRsh2Days(Math.min(180, Math.max(45, (h.rsh2_dias || 90) + 30)));
                                        setRsh2Income(Math.round(h.ingreso_t3_rsh2_q || h.ingreso_t0_q));
                                      }}
                                      className="px-2 py-1 rounded border border-amber-500/50 bg-amber-500/15 text-amber-200 font-bold"
                                      title="Registrar nueva versión RSH2"
                                    >
                                      📈 RSH2
                                    </button>
                                  </div>
                                </td>
                              </tr>
                              {isExp && det && (
                                <tr className="bg-slate-900/70">
                                  <td colSpan={7} className="p-3 space-y-2">
                                    <div className="text-[11px] font-bold text-emerald-300">
                                      👨‍👩‍👧 Integrantes ({det.members.length} · Ley PINA) & Historial Versionado <code>public.seguimiento_rsh2</code> ({det.rsh2_history.length} vers.):
                                    </div>
                                    <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                                      <div className="space-y-1">
                                        {det.members.map((m: any, i: number) => (
                                          <div key={i} className="px-2 py-1 rounded border border-slate-800 bg-slate-950/60 font-mono text-[10.5px]">
                                            {m.nombre_visible} · CUI: {m.cui_visible} {m.ley_pina_protegido ? "🔒" : ""}
                                          </div>
                                        ))}
                                      </div>
                                      <div className="space-y-1">
                                        {det.rsh2_history.map((v: any) => (
                                          <div key={v.rsh2_id} className="px-2 py-1 rounded border border-slate-800 bg-slate-950/60 font-mono text-[10.5px]">
                                            <b>v{v.version_num}</b> ({v.es_vigente ? "VIGENTE" : "HIST"}) · {v.hito_seguimiento} · {v.estrato_t3_rsh2} · Q{Number(v.ingreso_t3_rsh2_q).toLocaleString()} ({v.estado_rsh2})
                                          </div>
                                        ))}
                                      </div>
                                    </div>
                                  </td>
                                </tr>
                              )}
                            </React.Fragment>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>

                  <div className="flex items-center justify-between text-[11px] text-slate-400 pt-2">
                    <span>
                      Paginación Server-Side · Página {data.delta_page.page} de {data.delta_page.total_pages} ({data.delta_page.total_rows.toLocaleString()} hogares)
                    </span>
                    <div className="flex gap-1.5">
                      <button type="button" onClick={() => store.setPage(data.delta_page.page - 1)} className="px-2.5 py-1 rounded border border-slate-700 font-bold">◀ Anterior</button>
                      <button type="button" onClick={() => store.setPage(data.delta_page.page + 1)} className="px-2.5 py-1 rounded border border-slate-700 font-bold">Siguiente ▶</button>
                    </div>
                  </div>
                </>
              )}
            </section>
          )}
        </div>
      )}

      {/* =================================================================== */}
      {/* SUBPESTAÑA 2: MATRIZ COMUNITARIA DE PÉRDIDAS PRODUCTIVAS (ig6)      */}
      {/* =================================================================== */}
      {store.deltaSubtab === "COMUNITARIA_PRODUCTIVA" && loading && !data && (
        <MercLoader
          variant="panel"
          phase="DELTA"
          title="Matriz Comunitaria Productiva"
          label="Consolidando pérdidas agrícolas y rutas por comunidad..."
        />
      )}
      {store.deltaSubtab === "COMUNITARIA_PRODUCTIVA" && data && (
        <section className="merc-panel p-4 space-y-3 relative">
          {loading && (
            <MercLoader
              variant="overlay"
              phase="DELTA"
              title="Actualizando Matriz Comunitaria"
              label="Recalculando cruces SIG y pérdidas productivas..."
            />
          )}
          <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2.5">
            <div>
              <h2 className="text-sm font-bold">
                🌾 Matriz Comunitaria de Pérdidas Productivas y Prioridades (Agrupada por <code>ig6_cod_poblado</code>)
              </h2>
              <p className="text-slate-400">
                Consolidación libre de homónimos por llave compuesta <code>(cod_mun, ig6_cod_poblado, ig6_lugar_poblado)</code>, cruce SIG con <code>cultivos_demo</code> y desglose por Rutas A/B/C/A+B.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <button type="button" onClick={() => handleExport("pdf", "MATRIZ_COMUNITARIA_PRODUCTIVA")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📄 PDF</button>
              <button type="button" onClick={() => handleExport("jpg", "MATRIZ_COMUNITARIA_PRODUCTIVA")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">🖼️ JPG 300DPI</button>
              <button type="button" onClick={() => handleExport("xlsx", "MATRIZ_COMUNITARIA_PRODUCTIVA")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📊 Excel (.xlsx)</button>
              <button type="button" onClick={() => handleExport("csv", "MATRIZ_COMUNITARIA_PRODUCTIVA")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📑 CSV</button>
              <button type="button" onClick={() => handleExport("gpkg", "MATRIZ_COMUNITARIA_PRODUCTIVA")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">🗺️ GPKG</button>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
            <div className="merc-panel p-3">
              <div className="text-slate-400">Comunidades Afectadas</div>
              <div className="text-xl font-black font-mono">{data.community_productive_matrix.resumen.comunidades_total}</div>
              <div className="text-[11px] text-rose-300">Críticas: {data.community_productive_matrix.resumen.comunidades_criticas}</div>
            </div>
            <div className="merc-panel p-3">
              <div className="text-slate-400">Hogares Agrícolas</div>
              <div className="text-xl font-black font-mono">{data.community_productive_matrix.resumen.hogares_agricolas_total.toLocaleString()}</div>
              <div className="text-[11px] text-slate-400">Superficie perdida pond.</div>
            </div>
            <div className="merc-panel p-3">
              <div className="text-slate-400">Pérdida Hectáreas / Manzanas</div>
              <div className="text-xl font-black font-mono text-emerald-400">
                {data.community_productive_matrix.resumen.ha_perdidas_hogares.toLocaleString()} ha
              </div>
              <div className="text-[11px] text-slate-400">
                {data.community_productive_matrix.resumen.mz_perdidas_hogares.toLocaleString()} mz · SIG Demo: {data.community_productive_matrix.resumen.cultivos_demo_sig_ha} ha
              </div>
            </div>
            <div className="merc-panel p-3">
              <div className="text-slate-400">Pérdida Productiva Est. [Demo]</div>
              <div className="text-xl font-black font-mono text-amber-400">
                Q {data.community_productive_matrix.resumen.perdida_economica_total_q.toLocaleString()}
              </div>
              <div className="text-[11px] text-slate-400">Base MAGA/MIDES para Ruta B</div>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-800 text-slate-400">
                  <th className="py-2 px-2">Municipio · Lugar Poblado [ig6_cod_poblado]</th>
                  <th className="py-2 px-2 text-right">Hog. (Agric.)</th>
                  <th className="py-2 px-2 text-right">Pérdida ha / mz</th>
                  <th className="py-2 px-2 text-right">Daño Prod. Prom.</th>
                  <th className="py-2 px-2 text-right">Pérdida Est. Q</th>
                  <th className="py-2 px-2 text-center">Rutas (A / B / C / A+B)</th>
                  <th className="py-2 px-2 text-right">Inversión Neta</th>
                  <th className="py-2 px-2 text-center">Prioridad</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {data.community_productive_matrix.rows.map((c) => (
                  <tr key={c.composite_key} className="hover:bg-slate-800/50">
                    <td className="py-2 px-2">
                      <div className="font-bold">{c.ig6_lugar_poblado}</div>
                      <div className="font-mono text-[10.5px] text-slate-400">
                        {c.municipio} ({c.cod_mun}) · <code>ig6={c.ig6_cod_poblado}</code>
                      </div>
                    </td>
                    <td className="py-2 px-2 text-right font-mono">
                      {c.hogares_afectados} <span className="text-emerald-300">({c.hogares_agricolas} agr.)</span>
                    </td>
                    <td className="py-2 px-2 text-right font-mono">
                      <b>{c.ha_perdidas_ponderadas} ha</b>
                      <div className="text-[10px] text-slate-400">{c.mz_perdidas_ponderadas} mz · SIG {c.ha_cultivos_demo_sig} ha</div>
                    </td>
                    <td className="py-2 px-2 text-right font-mono">
                      Cód.{c.prod_cod_promedio} · <b>{c.prod_pct_promedio}%</b>
                    </td>
                    <td className="py-2 px-2 text-right font-mono text-amber-300">
                      Q {c.perdida_economica_estimada_q.toLocaleString()}
                    </td>
                    <td className="py-2 px-2 text-center font-mono text-[11px]">
                      {c.ruta_a_hog} / <b className="text-emerald-300">{c.ruta_b_hog}</b> / {c.ruta_c_hog} / <b className="text-rose-300">{c.ruta_integral_hog}</b>
                    </td>
                    <td className="py-2 px-2 text-right font-mono font-bold text-emerald-300">
                      Q {c.inversion_neta_q.toLocaleString()}
                    </td>
                    <td className="py-2 px-2 text-center">
                      <span
                        className={`px-2 py-0.5 rounded font-bold text-[10.5px] ${
                          c.prioridad_comunitaria === "Crítica"
                            ? "bg-rose-500/20 text-rose-300"
                            : c.prioridad_comunitaria === "Alta"
                            ? "bg-amber-500/20 text-amber-300"
                            : "bg-emerald-500/20 text-emerald-300"
                        }`}
                      >
                        {c.prioridad_comunitaria}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* =================================================================== */}
      {/* SUBPESTAÑA 3: SIMULADOR DE CASO HIPOTÉTICO (T0 ➔ T1 ➔ RSH2)        */}
      {/* =================================================================== */}
      {store.deltaSubtab === "SIMULADOR" && (
        <section className="grid grid-cols-1 lg:grid-cols-12 gap-3">
          <div className="lg:col-span-5 merc-panel p-4 space-y-3">
            <div className="flex items-center justify-between border-b border-slate-800 pb-2">
              <div>
                <h2 className="text-sm font-bold">🧪 Simulador de Caso Hipotético (Contrato Dual 0–3 y %)</h2>
                <p className="text-slate-400">
                  {simReq.referencia_hogar_id
                    ? `Basado en Hogar real #${simReq.referencia_hogar_id}`
                    : "Configura línea base RSH T0, choque en 4 vectores, ESCUDO y Ruta estatal."}
                </p>
              </div>
              <button
                type="button"
                onClick={() =>
                  setSimReq({
                    estrato_t0: "Pobreza",
                    es_agricola: true,
                    personas_hogar: 5,
                    menores_hogar: 2,
                    ingreso_mensual_t0_q: 2100,
                    rai_vivienda_t0: 68,
                    ha_cultivo_t0: 1.2,
                    umbral_extrema_pc_q: 280,
                    umbral_pobreza_pc_q: 520,
                    viv_pct: 85,
                    ing_pct: 75,
                    prod_pct: 80,
                    alim_pct: 70,
                    multiamenaza: false,
                    escudo_estado: "DESEMBOLSADO",
                    escudo_monto_q: 1450,
                    ruta_override: "AUTO",
                    dias_seguimiento: 180,
                    referencia_hogar_id: null,
                  })
                }
                className="px-2.5 py-1 rounded border border-slate-700 font-bold"
              >
                Restablecer
              </button>
            </div>

            <div className="p-3 rounded-xl border border-slate-800 space-y-2">
              <div className="font-bold text-sky-400">1. Línea Base Pre-Desastre (RSH T0 Inmutable)</div>
              <div className="grid grid-cols-2 gap-2">
                <label className="block space-y-1">
                  <span className="text-slate-400">Estrato Inicial</span>
                  <select
                    value={simReq.estrato_t0}
                    onChange={(e) => setSimReq({ ...simReq, estrato_t0: e.target.value as any })}
                    className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900 font-bold"
                  >
                    <option value="No Pobre">No Pobre</option>
                    <option value="Pobreza">Pobreza</option>
                    <option value="Pobreza Extrema">Pobreza Extrema</option>
                  </select>
                </label>
                <label className="block space-y-1">
                  <span className="text-slate-400">Medio de Vida</span>
                  <select
                    value={simReq.es_agricola ? "1" : "0"}
                    onChange={(e) => setSimReq({ ...simReq, es_agricola: e.target.value === "1" })}
                    className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900 font-bold"
                  >
                    <option value="1">Agrícola (4 vectores)</option>
                    <option value="0">No Agrícola (Redistribuye)</option>
                  </select>
                </label>
                <label className="block space-y-1">
                  <span>Ingreso T0: <b>Q {simReq.ingreso_mensual_t0_q.toLocaleString()}</b></span>
                  <input
                    type="range"
                    min={600}
                    max={6000}
                    step={100}
                    value={simReq.ingreso_mensual_t0_q}
                    onChange={(e) => setSimReq({ ...simReq, ingreso_mensual_t0_q: Number(e.target.value) })}
                    className="w-full accent-emerald-400"
                  />
                </label>
                <label className="block space-y-1">
                  <span>Integrantes: <b>{simReq.personas_hogar}</b> · Umbral Q {simReq.umbral_extrema_pc_q}</span>
                  <input
                    type="range"
                    min={1}
                    max={12}
                    step={1}
                    value={simReq.personas_hogar}
                    onChange={(e) => setSimReq({ ...simReq, personas_hogar: Number(e.target.value) })}
                    className="w-full accent-sky-400"
                  />
                </label>
              </div>
            </div>

            <div className="p-3 rounded-xl border border-slate-800 space-y-2">
              <div className="font-bold text-amber-400">2. Choque T1 en los 4 Vectores (0..3 y %)</div>
              <div className="grid grid-cols-2 gap-2">
                {[
                  { k: "viv_pct", lbl: "1. Vivienda", cls: "accent-rose-500" },
                  { k: "ing_pct", lbl: "2. Ingresos", cls: "accent-orange-500" },
                  { k: "prod_pct", lbl: "3. Cultivos/Act.", cls: "accent-teal-500" },
                  { k: "alim_pct", lbl: "4. Alimentación", cls: "accent-indigo-500" },
                ].map((v) => (
                  <label key={v.k} className="block space-y-1">
                    <span>
                      {v.lbl}: <b>{v.k === "prod_pct" && !simReq.es_agricola ? "0% (No Agríc.)" : `${(simReq as any)[v.k]}%`}</b>
                    </span>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      step={5}
                      disabled={v.k === "prod_pct" && !simReq.es_agricola}
                      value={v.k === "prod_pct" && !simReq.es_agricola ? 0 : (simReq as any)[v.k]}
                      onChange={(e) => setSimReq({ ...simReq, [v.k]: Number(e.target.value) })}
                      className={`w-full ${v.cls}`}
                    />
                  </label>
                ))}
              </div>
            </div>

            <div className="p-3 rounded-xl border border-slate-800 space-y-2">
              <div className="font-bold text-emerald-400">3. Descuento ESCUDO, Ruta y Horizonte RSH2</div>
              <div className="grid grid-cols-2 gap-2">
                <label className="block space-y-1">
                  <span className="text-slate-400">Estado Apoyo ESCUDO</span>
                  <select
                    value={simReq.escudo_estado}
                    onChange={(e) => setSimReq({ ...simReq, escudo_estado: e.target.value as any })}
                    className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900 font-bold"
                  >
                    <option value="DESEMBOLSADO">DESEMBOLSADO (Sí descuenta)</option>
                    <option value="EN_TRAMITE">EN_TRAMITE (NO descuenta)</option>
                    <option value="CANCELADO_SIN_IMPACTO">CANCELADO_SIN_IMPACTO (Q 0)</option>
                    <option value="SIN_ESCUDO">Sin ESCUDO (Q 0)</option>
                  </select>
                </label>
                <label className="block space-y-1">
                  <span className="text-slate-400">Ruta Aplicada</span>
                  <select
                    value={simReq.ruta_override}
                    onChange={(e) => setSimReq({ ...simReq, ruta_override: e.target.value as any })}
                    className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900 font-bold"
                  >
                    <option value="AUTO">Clasificación Automática Oficial</option>
                    <option value="RUTA_INTEGRAL_AB">Ruta Integral A+B (Q 9,500)</option>
                    <option value="RUTA_A">Ruta A · FOPAVI/UDEVIPO (Q 6,200)</option>
                    <option value="RUTA_B">Ruta B · MAGA/MIDES (Q 4,400)</option>
                    <option value="RUTA_C">Ruta C · MIDES/SESAN (Q 1,800)</option>
                    <option value="SIN_INTERVENCION">Contrafactual: Sin Intervención</option>
                  </select>
                </label>
                <label className="block space-y-1">
                  <span>Monto ESCUDO Q: <b>Q {simReq.escudo_monto_q}</b></span>
                  <input
                    type="range"
                    min={0}
                    max={2500}
                    step={50}
                    value={simReq.escudo_monto_q}
                    onChange={(e) => setSimReq({ ...simReq, escudo_monto_q: Number(e.target.value) })}
                    className="w-full accent-amber-400"
                  />
                </label>
                <label className="block space-y-1">
                  <span>Seguimiento RSH2: <b>Día {simReq.dias_seguimiento}</b></span>
                  <input
                    type="range"
                    min={15}
                    max={180}
                    step={15}
                    value={simReq.dias_seguimiento}
                    onChange={(e) => setSimReq({ ...simReq, dias_seguimiento: Number(e.target.value) })}
                    className="w-full accent-emerald-400"
                  />
                </label>
              </div>
            </div>
          </div>

          <div className="lg:col-span-7 merc-panel p-4 flex flex-col justify-between space-y-3 relative">
            {simLoading && !simRes && (
              <MercLoader
                variant="panel"
                phase="DELTA"
                title="Simulador Hipotético DELTA"
                label="Calculando trayectoria T0 → T1 → RSH2..."
              />
            )}
            {simLoading && Boolean(simRes) && (
              <MercLoader
                variant="overlay"
                phase="DELTA"
                title="Simulando escenario"
                label="Recalculando vectores y trayectoria RSH2..."
              />
            )}
            {simRes && (
              <>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                  <div className="p-3 rounded-xl border border-slate-800 bg-slate-900/50">
                    <div className="text-slate-400">Delta Multidimensional</div>
                    <div className="text-xl font-black font-mono text-rose-400">
                      Cód. {simRes.delta.delta_cod}/3 · {simRes.delta.delta_pct}%
                    </div>
                    <div className="text-[11px] text-slate-400">
                      Nivel: <b>{simRes.delta.nivel_delta}</b> · Resil. T0: <b>{simRes.linea_base_t0.vector_resiliencia_t0}</b>
                    </div>
                  </div>
                  <div className="p-3 rounded-xl border border-slate-800 bg-slate-900/50">
                    <div className="text-slate-400">{simRes.respuesta_y_escudo.codigo_corto}</div>
                    <div className="text-xl font-black font-mono text-emerald-400">
                      Neto Q {simRes.respuesta_y_escudo.costo_neto_q.toLocaleString()}
                    </div>
                    <div className="text-[11px] text-slate-400">
                      Bruto Q{simRes.respuesta_y_escudo.costo_bruto_q.toLocaleString()} − Q{simRes.respuesta_y_escudo.escudo_descuento_aplicado_q.toLocaleString()}
                    </div>
                  </div>
                  <div className="p-3 rounded-xl border border-slate-800 bg-slate-900/50">
                    <div className="text-slate-400">Diagnóstico RSH2 (Día {simRes.seguimiento_rsh2.dias_seguimiento})</div>
                    <div className="text-sm font-black text-emerald-300 mt-0.5">{simRes.seguimiento_rsh2.estado_rsh2}</div>
                    <div className="text-[11px] text-slate-400 font-mono">
                      {simRes.seguimiento_rsh2.estrato_t3_rsh2} · Q {simRes.seguimiento_rsh2.ingreso_t3_q.toLocaleString()} ({simRes.seguimiento_rsh2.indice_recuperacion_pct}%)
                    </div>
                  </div>
                </div>

                <div className="p-3 rounded-xl border border-slate-800 bg-slate-900/40 space-y-1">
                  <div className="font-bold">Curva de Trayectoria Socioeconómica (0–180 Días)</div>
                  <TrajectoryChart curva={simRes.curva_trayectoria} theme={store.theme} />
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800">
                  <span className="text-[11px] text-slate-400">
                    {simRes.respuesta_y_escudo.escudo_nota} · {simRes.respuesta_y_escudo.instituciones_rectoras}
                  </span>
                  <div className="flex gap-1.5">
                    <button type="button" onClick={() => handleExportSim("pdf")} className="px-3 py-1.5 rounded-lg bg-emerald-500 text-slate-950 font-extrabold">
                      📄 Informe Simulador (PDF)
                    </button>
                    <button type="button" onClick={() => handleExportSim("jpg")} className="px-3 py-1.5 rounded-lg border border-slate-700 font-bold">
                      🖼️ JPG 300DPI
                    </button>
                  </div>
                </div>
              </>
            )}
          </div>
        </section>
      )}

      {/* =================================================================== */}
      {/* SUBPESTAÑA 4: SEGUIMIENTO LONGITUDINAL VERSIONADO RSH2 (0–180 DÍAS) */}
      {/* =================================================================== */}
      {store.deltaSubtab === "SEGUIMIENTO_RSH2" && loading && !data && (
        <MercLoader
          variant="panel"
          phase="DELTA"
          title="Monitoreo Longitudinal RSH2"
          label="Cargando historial versionado de seguimiento..."
        />
      )}
      {store.deltaSubtab === "SEGUIMIENTO_RSH2" && data && (
        <section className="merc-panel p-4 space-y-3 relative">
          {loading && (
            <MercLoader
              variant="overlay"
              phase="DELTA"
              title="Actualizando Seguimiento RSH2"
              label="Sincronizando versiones longitudinales..."
            />
          )}
          <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2.5">
            <div>
              <h2 className="text-sm font-bold">
                📈 Monitoreo Longitudinal Versionado <code>public.seguimiento_rsh2</code> (0–180 Días)
              </h2>
              <p className="text-slate-400">
                Arquitectura versionada estricta (<code>v1 ➔ v2 ➔ vN</code> con histórico inmutable). Jamás sobreescribe{" "}
                <code>public.rsh_hogares</code> ({data.inmutabilidad_rsh.rsh_hogares_intacto.toLocaleString()} filas) ni{" "}
                <code>public.rsh_personas</code> ({data.inmutabilidad_rsh.rsh_personas_intacto.toLocaleString()} filas).
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() =>
                  apiDownload(
                    `/api/delta/rsh2/sample-xlsx?cod_muns=${encodeURIComponent(store.codMuns.join(","))}&evento_id=${encodeURIComponent(store.eventoId)}`,
                    `Plantilla_Seguimiento_RSH2_${store.eventoId}.xlsx`
                  )
                }
                className="px-3 py-1.5 rounded-lg border border-emerald-500/50 bg-emerald-500/15 text-emerald-200 font-bold"
              >
                📥 Descargar Plantilla Lote RSH2 (.xlsx)
              </button>
              <label className="px-3 py-1.5 rounded-lg bg-emerald-500 text-slate-950 font-extrabold cursor-pointer">
                {ingestingRsh2 ? "Versionando..." : "📤 Importar Lote RSH2 (.xlsx/.csv)"}
                <input type="file" accept=".xlsx,.xls,.csv" onChange={handleIngestRsh2} className="hidden" />
              </label>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
            {data.rsh2_breakdown.map((r2) => (
              <div key={r2.estado} className="p-3 rounded-xl border border-slate-800 bg-slate-900/50">
                <div className="text-[11px] text-slate-400 font-mono truncate">{r2.estado}</div>
                <div className="text-xl font-black font-mono mt-0.5 text-emerald-300">{r2.hogares.toLocaleString()} hog.</div>
              </div>
            ))}
          </div>

          <div className="p-3 rounded-xl border border-emerald-500/40 bg-emerald-500/10 text-[11px] flex flex-wrap items-center justify-between gap-2">
            <span>
              ✅ <strong>Integridad Verificada:</strong> Total versionados vigentes en evento <b>{data.evento.evento_id}</b>:{" "}
              <code>{data.kpis.hogares_con_rsh2_versionado.toLocaleString()}</code> · Tasa de recuperación media:{" "}
              <b>{data.kpis.indice_recuperacion_promedio_pct}%</b> · Base oficial intacta (<code>rsh_hogares={data.inmutabilidad_rsh.rsh_hogares_intacto.toLocaleString()}</code>).
            </span>
          </div>
        </section>
      )}

      {/* Modal para registrar nueva versión longitudinal RSH2 sobre un hogar */}
      {rsh2ModalRow && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <form onSubmit={handleSaveRsh2Version} className="merc-panel w-full max-w-md p-4 space-y-3 text-xs">
            <div className="flex items-center justify-between border-b border-slate-800 pb-2">
              <h3 className="font-bold text-sm">📈 Nueva Medición Versionada RSH2 · Hogar #{rsh2ModalRow.hogar_id}</h3>
              <button type="button" onClick={() => setRsh2ModalRow(null)} className="px-2 py-1 rounded border border-slate-700">✕</button>
            </div>
            <p className="text-slate-400">
              Se creará la versión <b>v{(rsh2ModalRow.rsh2_version || 0) + 1}</b> en <code>public.seguimiento_rsh2</code> sin alterar <code>public.rsh_hogares</code> ni <code>public.rsh_personas</code>.
            </p>
            <div className="grid grid-cols-2 gap-2">
              <label className="block space-y-1">
                <span className="font-bold">Días Post-Evento (0–180)</span>
                <input type="number" min={0} max={180} value={rsh2Days} onChange={(e) => setRsh2Days(Number(e.target.value))} className="w-full px-2 py-1.5 rounded border border-slate-700 bg-slate-900 font-mono" required />
              </label>
              <label className="block space-y-1">
                <span className="font-bold">Ingreso Observado T3 (Q)</span>
                <input type="number" min={0} step="10" value={rsh2Income} onChange={(e) => setRsh2Income(Number(e.target.value))} className="w-full px-2 py-1.5 rounded border border-slate-700 bg-slate-900 font-mono" required />
              </label>
            </div>
            <label className="block space-y-1">
              <span className="font-bold">Observaciones de Seguimiento</span>
              <input value={rsh2Obs} onChange={(e) => setRsh2Obs(e.target.value)} className="w-full px-2 py-1.5 rounded border border-slate-700 bg-slate-900" />
            </label>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setRsh2ModalRow(null)} className="px-3 py-1.5 rounded border border-slate-700">Cancelar</button>
              <button type="submit" disabled={savingRsh2} className="px-3.5 py-1.5 rounded bg-emerald-500 text-slate-950 font-extrabold">
                {savingRsh2 ? "Guardando..." : "💾 Guardar Versión RSH2"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};
