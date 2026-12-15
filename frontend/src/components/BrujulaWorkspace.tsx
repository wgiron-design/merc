import React, { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";
import { apiDownload, apiFetch } from "../api/client";
import { getActiveBuffersPayload, useMercStore } from "../store/useMercStore";
import type { AggOp, BrujulaAnalysisResponse, BrujulaOutputKind, StratumBasis } from "../types/merc";
import { BufferSmartControl } from "./BufferSmartControl";
import { EdanCorrelationModal } from "./EdanCorrelationModal";
import { MercLoader } from "./MercLoader";
import { RadarMap } from "./RadarMap";

const QuadrantsChart: React.FC<{ quadrants: BrujulaAnalysisResponse["quadrants_4"]; theme: "dark" | "light" }> = ({
  quadrants,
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
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      grid: { left: 8, right: 24, top: 10, bottom: 16, containLabel: true },
      xAxis: {
        type: "value",
        axisLabel: { color: textColor, fontSize: 10 },
        splitLine: { lineStyle: { color: theme === "dark" ? "#1e293b" : "#e2e8f0" } },
      },
      yAxis: {
        type: "category",
        data: quadrants.map((q) => `Q${q.num}`),
        axisLabel: { color: textColor, fontSize: 10, fontWeight: "bold" },
      },
      series: [
        {
          name: "Hogares",
          type: "bar",
          data: quadrants.map((q) => ({ value: q.hogares, itemStyle: { color: q.color } })),
          barMaxWidth: 16,
          label: { show: true, position: "right", color: textColor, fontSize: 10 },
        },
      ],
    });
    const onResize = () => ch.resize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [quadrants, theme]);

  useEffect(() => {
    return () => {
      chartRef.current?.dispose();
      chartRef.current = null;
    };
  }, []);

  return <div ref={ref} className="w-full h-32" />;
};

export const BrujulaWorkspace: React.FC = () => {
  const store = useMercStore();
  const [data, setData] = useState<BrujulaAnalysisResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [edanModalOpen, setEdanModalOpen] = useState(false);
  const [expandedHogarId, setExpandedHogarId] = useState<number | null>(null);
  const [membersDetail, setMembersDetail] = useState<Record<number, { members: any[]; boletas_intrahogar: any[] }>>({});

  const { buffer_m: bufMeters, buffers_by_hazard: hazBufs } = getActiveBuffersPayload(store);

  const buildPayload = () => ({
    cod_muns: store.codMuns,
    evento_id: store.eventoId,
    corte_id: null,
    buffer_m: bufMeters,
    buffers_by_hazard: hazBufs,
    hazard_filter: store.hazardFilter,
    stratum_basis: store.stratumBasis,
    weights: store.weights,
    quadrant_filter: store.brujulaQuadrant,
    poblado_filter: store.pobladoFilter,
    only_sin_rsh: store.brujulaOnlySinRsh,
    only_ambiguous: store.brujulaOnlyAmbiguous,
    agg_op: store.aggOp,
    bono_critico_q: store.bonoCriticoQ,
    bono_alto_q: store.bonoAltoQ,
    bono_medio_q: store.bonoMedioQ,
    page: store.page,
    page_size: 8,
  });

  useEffect(() => {
    if (!store.token) return;
    let cancelled = false;
    setLoading(true);
    apiFetch<BrujulaAnalysisResponse>("/api/brujula/analyze", {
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
    bufMeters,
    store.bufferPerHazard,
    store.hazardBuffersM,
    store.hazardFilter,
    store.stratumBasis,
    store.weights,
    store.brujulaQuadrant,
    store.pobladoFilter,
    store.brujulaOnlySinRsh,
    store.brujulaOnlyAmbiguous,
    store.aggOp,
    store.bonoCriticoQ,
    store.bonoAltoQ,
    store.bonoMedioQ,
    store.page,
    store.user?.rol,
    store.user?.pii_unlocked,
    store.refreshCounter,
  ]);

  const toggleExpand = async (hogarId: number) => {
    if (expandedHogarId === hogarId) {
      setExpandedHogarId(null);
      return;
    }
    setExpandedHogarId(hogarId);
    try {
      const res = await apiFetch<{ members: any[]; boletas_intrahogar: any[] }>(
        `/api/brujula/household/${hogarId}/members?evento_id=${encodeURIComponent(store.eventoId)}`
      );
      setMembersDetail((prev) => ({ ...prev, [hogarId]: res }));
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleExport = async (
    fmt: "pdf" | "jpg" | "xlsx" | "csv" | "gpkg",
    overrideKind?: BrujulaOutputKind
  ) => {
    const kind = overrideKind || store.brujulaOutputTab;
    const prefixMap: Record<BrujulaOutputKind, string> = {
      LFHE: `MERC_BRUJULA_LFHE_${store.eventoId}`,
      NE: `MERC_BRUJULA_Nomina_Emergencia_NE_${store.eventoId}`,
      COE_MUNICIPAL: `MERC_BRUJULA_Tarjeta_COE_Municipal_${store.eventoId}`,
    };
    const extSuffix: Record<string, string> = {
      pdf: ".pdf",
      jpg: "_300DPI.jpg",
      xlsx: ".xlsx",
      csv: ".csv",
      gpkg: "_EPSG32616.gpkg",
    };
    const fname = `${prefixMap[kind]}${extSuffix[fmt]}`;
    try {
      await apiDownload(`/api/brujula/export/${fmt}`, fname, {
        method: "POST",
        body: JSON.stringify({
          analysis: buildPayload(),
          output_kind: kind,
          overlay: {
            show_radar_outline: store.brujulaOverlay.showRadarOutline,
            show_real_footprint: store.brujulaOverlay.showRealFootprint,
            anomalies_only: store.brujulaOverlay.anomaliesOnly,
          },
        }),
      });
      store.showToast(`✅ Salida oficial ${kind} exportada (${fname}) con Sello Forense.`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const evt = data?.evento;
  const ambCount = data?.resumen_correlacion?.ambiguos_pendientes || 0;
  const sinRshCount = data?.resumen_correlacion?.sin_linea_base_rsh || 0;
  const neRes = data?.nomina_emergencia?.resumen;
  const coe = data?.coe_municipal_card;

  const mapColCls =
    store.viewMode === "map" ? "lg:col-span-12" : store.viewMode === "dashboard" ? "hidden" : "lg:col-span-5";
  const dashColCls =
    store.viewMode === "dashboard" ? "lg:col-span-12" : store.viewMode === "map" ? "hidden" : "lg:col-span-7";

  return (
    <div className="space-y-3 text-xs">
      {/* Cinta Operativa Fase 3 BRÚJULA */}
      <section className="merc-panel p-3 flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="px-2.5 py-1 rounded-full font-black bg-indigo-500 text-white">
            🧭 FASE 3 · BRÚJULA (T+1 · Contraste Campo EDAN/FIDA · Prioridad P1)
          </span>
          {evt && (
            <span className="px-2 py-0.5 rounded border border-slate-700 font-mono text-[11px]">
              {evt.activacion_escudo_id
                ? `🔗 ESCUDO ${evt.activacion_escudo_id} · Corte ${evt.corte_id}`
                : `⚡ Sin Alerta ESCUDO · Corte ${evt.corte_id}`}
            </span>
          )}
          <select
            value={store.stratumBasis}
            onChange={(e) => store.setStratumBasis(e.target.value as StratumBasis)}
            className="px-2 py-1 rounded border border-slate-700 bg-slate-900 font-bold"
          >
            <option value="pmt_clas">Estrato: pmt_clas</option>
            <option value="nbi_clas">Estrato: nbi_clas</option>
            <option value="ipm_mix">Estrato: PMT+NBI+IPM</option>
          </select>
          <BufferSmartControl />
          {(store.brujulaQuadrant || store.pobladoFilter || store.brujulaOnlySinRsh || store.brujulaOnlyAmbiguous) && (
            <button
              type="button"
              onClick={() => {
                store.setBrujulaQuadrant(null);
                store.setPobladoFilter(null);
                store.setBrujulaOnlySinRsh(false);
                store.setBrujulaOnlyAmbiguous(false);
              }}
              className="px-2 py-0.5 rounded bg-indigo-500/20 text-indigo-300 font-bold border border-indigo-400/50"
            >
              Limpiar filtros ✕
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setEdanModalOpen(true)}
            className="px-2.5 py-1.5 rounded-lg border border-amber-500/50 bg-amber-500/15 text-amber-300 font-bold hover:opacity-90"
          >
            📥 Ingesta EDAN/FIDA + Resolver Ambiguos ({ambCount})
          </button>
          <button
            type="button"
            onClick={() => handleExport("pdf", "COE_MUNICIPAL")}
            className="px-2.5 py-1.5 rounded-lg font-extrabold bg-indigo-500 text-white hover:opacity-90"
          >
            🚨 Tarjeta COE Municipal (PDF)
          </button>
        </div>
      </section>

      {/* Banners de Estado Especial del Evento */}
      {evt?.es_cancelado_sin_impacto && (
        <div className="p-2.5 rounded-xl border border-rose-500/50 bg-rose-500/10 text-rose-300 font-semibold">
          🚫 <strong>Evento {evt.evento_id} cerrado como <code>CANCELADO_SIN_IMPACTO</code>:</strong> El fenómeno se disipó sin golpear territorio (<code>0</code> boletas EDAN). Los hogares previstos pasan automáticamente al <strong>Cuadrante 4 (Previstos No Alcanzados / Zona Salvada)</strong> y NO descuentan en DELTA.
        </div>
      )}
      {evt && !evt.tiene_edan && !evt.es_cancelado_sin_impacto && (
        <div className="p-2.5 rounded-xl border border-amber-500/50 bg-amber-500/10 text-amber-300 font-semibold">
          ⚠️ <strong>Evento {evt.evento_id} sin levantamiento EDAN de campo (<code>tiene_edan = false</code>):</strong> Aún no se han cargado boletas observadas; los hogares dentro de la huella se muestran en <strong>Subregistro / Pendientes de Boleta</strong> (puedes cargar un archivo EDAN arriba).
        </div>
      )}

      {/* Fila de los 8 KPIs Obligatorios de BRÚJULA */}
      {data && (
        <section className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-2">
          {data.kpis_8.map((k) => (
            <div key={k.key} className="merc-panel p-2.5">
              <div className="text-[10px] font-bold text-slate-400 truncate">
                {k.num}. {k.label}
              </div>
              <div className="text-base font-black font-mono mt-0.5 text-indigo-300">{k.valor.toLocaleString()}</div>
              <div className="text-[10px] text-slate-400 truncate">{k.sub}</div>
            </div>
          ))}
        </section>
      )}

      {/* Workspace Principal: Visor Superposición Táctica (1 Instancia WebGL) | Dashboard 4 Cuadrantes */}
      <main className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        <section className={`${mapColCls} space-y-3`}>
          <RadarMap />
        </section>

        <section className={`${dashColCls} space-y-3 relative`}>
          {loading && !data && (
            <MercLoader
              variant="panel"
              phase="BRUJULA"
              title="Fase 03 · BRÚJULA (T+0)"
              label="Correlacionando corte RADAR contra EDAN/FIDA en PostGIS..."
            />
          )}
          {loading && Boolean(data) && (
            <MercLoader
              variant="overlay"
              phase="BRUJULA"
              title="Actualizando BRÚJULA"
              label="Recalculando 4 cuadrantes y brechas EDAN/FIDA..."
            />
          )}

          {data && (
            <>
              <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
                {/* 1. Los 4 Cuadrantes Reales Separados */}
                <div className="md:col-span-6 merc-panel p-3.5 space-y-2 flex flex-col justify-between">
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <h2 className="text-sm font-bold">1. Los 4 Cuadrantes Reales (RADAR vs. EDAN)</h2>
                      <span className="text-[10px] text-slate-400">Clic para filtrar</span>
                    </div>
                    <div className="space-y-1.5">
                      {data.quadrants_4.map((q) => {
                        const on = store.brujulaQuadrant === q.id && !store.brujulaOnlySinRsh;
                        return (
                          <button
                            key={q.id}
                            type="button"
                            onClick={() => store.setBrujulaQuadrant(on ? null : q.id)}
                            className={`w-full text-left p-2 rounded-xl border transition ${
                              on ? "ring-2 ring-indigo-400 bg-slate-800/80 border-indigo-400" : "border-slate-800 bg-slate-900/40 hover:border-indigo-400/60"
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-bold text-[11px]" style={{ color: q.color }}>
                                {q.title}
                              </span>
                              <span className="font-mono font-black shrink-0">
                                {q.hogares.toLocaleString()} hog · {q.personas.toLocaleString()} p
                              </span>
                            </div>
                            <div className="text-[10px] text-slate-400 mt-0.5">{q.desc}</div>
                          </button>
                        );
                      })}
                    </div>
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      <button
                        type="button"
                        onClick={() => store.setBrujulaOnlySinRsh(!store.brujulaOnlySinRsh)}
                        className={`px-2 py-1 rounded-lg border text-[10px] font-bold ${
                          store.brujulaOnlySinRsh ? "bg-pink-500 text-white border-pink-400" : "border-pink-500/40 text-pink-300"
                        }`}
                      >
                        🆕 Solo SIN_LINEA_BASE_RSH ({sinRshCount})
                      </button>
                      <button
                        type="button"
                        onClick={() => store.setBrujulaOnlyAmbiguous(!store.brujulaOnlyAmbiguous)}
                        className={`px-2 py-1 rounded-lg border text-[10px] font-bold ${
                          store.brujulaOnlyAmbiguous ? "bg-amber-500 text-slate-950 border-amber-400" : "border-amber-500/40 text-amber-300"
                        }`}
                      >
                        ⚠ Ambiguos &lt;25m ({ambCount})
                      </button>
                    </div>
                  </div>
                  <QuadrantsChart quadrants={data.quadrants_4} theme={store.theme} />
                </div>

                {/* 2. Daño 4 Vectores Duales (0..3 y %) x Drill-Down Comunitario */}
                <div className="md:col-span-6 merc-panel p-3.5 space-y-2.5 flex flex-col justify-between">
                  <div className="space-y-2">
                    <div>
                      <h2 className="text-sm font-bold">2. Daño 4 Vectores (0–3 y %) × Drill-Down Comunitario</h2>
                      <p className="text-[11px] text-slate-400">
                        Consolidación automática <code>MAX</code> intrahogar ({data.resumen_correlacion.consolidados_intrahogar_max} hog. multi-boleta).
                      </p>
                    </div>
                    <div className="space-y-2">
                      {data.vectors_avg.map((v) => (
                        <div key={v.key} className="space-y-0.5">
                          <div className="flex justify-between font-semibold text-[11px]">
                            <span>{v.label}</span>
                            <span className="font-mono">
                              Cód. {v.cod.toFixed(1)}/3 · <b>{v.pct}%</b>
                            </span>
                          </div>
                          <div className="w-full h-2 rounded-full bg-slate-800 overflow-hidden">
                            <div className="h-full rounded-full" style={{ width: `${Math.min(100, v.pct)}%`, backgroundColor: v.color }} />
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="pt-2 border-t border-slate-800 space-y-1">
                    <div className="font-semibold flex justify-between text-[11px]">
                      <span>Lugar Poblado (Llave ig6_cod_poblado)</span>
                      <span className="text-slate-400">Clic para filtrar</span>
                    </div>
                    <div className="space-y-1 max-h-44 overflow-y-auto pr-1">
                      {data.poblados_drilldown.slice(0, 25).map((p) => (
                        <button
                          key={p.composite_key}
                          type="button"
                          onClick={() => store.setPobladoFilter(store.pobladoFilter === p.composite_key ? null : p.composite_key)}
                          className={`w-full flex justify-between px-2 py-1 rounded-lg border text-left ${
                            store.pobladoFilter === p.composite_key
                              ? "border-indigo-400 bg-slate-800 font-bold"
                              : "border-slate-800 bg-slate-900/40"
                          }`}
                        >
                          <span className="truncate">
                            📍 {p.ig6_lugar_poblado} [{p.ig6_cod_poblado}]
                          </span>
                          <span className="font-mono shrink-0">
                            {p.hogares_activos} hog {p.q3_subregistro > 0 ? `· 🚨${p.q3_subregistro}` : ""}
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              </div>

              {/* 3. Sumarizador Dinámico Dual */}
              <div className="merc-panel p-3.5 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-bold">3. Sumarizador Dual (<code>rsh_hogares + JOIN rsh_personas</code> + EDAN)</h2>
                    <p className="text-slate-400">7 operaciones agregadas sobre el cuadrante y comunidad activos.</p>
                  </div>
                  <select
                    value={store.aggOp}
                    onChange={(e) => store.setAggOp(e.target.value as AggOp)}
                    className="px-2.5 py-1 rounded-lg border border-slate-700 bg-slate-900 font-bold"
                  >
                    <option value="SUM">1. SUMA</option>
                    <option value="COUNT">2. CONTEO FILAS</option>
                    <option value="COUNT_GT0">3. CONTEO &gt; 0</option>
                    <option value="AVG">4. PROMEDIO</option>
                    <option value="MIN">5. MÍNIMO</option>
                    <option value="MAX">6. MÁXIMO</option>
                    <option value="PCT">7. % DEL TOTAL</option>
                  </select>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-6 gap-2">
                  {data.dynamic_aggregator.map((m) => (
                    <div key={m.columna_key} className="p-2 rounded-lg border border-slate-800 bg-slate-900/40">
                      <div className="flex justify-between gap-1 text-[10px]">
                        <span className="truncate text-slate-400">{m.etiqueta_ui}</span>
                        <span className={m.es_dato_simulado ? "text-amber-300 font-bold" : "text-emerald-400 font-mono"}>
                          {m.es_dato_simulado ? "Demo" : "RSH"}
                        </span>
                      </div>
                      <div className="text-sm font-black font-mono mt-0.5">
                        {m.valor_formateado} <span className="text-[10px] font-normal text-slate-400">{m.unidad}</span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}
        </section>
      </main>

      {/* Sección Inferior: 3 Salidas Oficiales (LFHE | NE | Tarjeta COE Municipal) + Exportación 5 Formatos */}
      {data && (
        <section className="merc-panel p-4 space-y-3">
          <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2.5">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-1.5">
                {(
                  [
                    { id: "LFHE", lbl: "📋 Lista Final de Hogares Elegibles (LFHE)" },
                    { id: "NE", lbl: "💳 Nómina de Emergencia (NE)" },
                    { id: "COE_MUNICIPAL", lbl: "🚨 Tarjeta de Acción Rápida para el COE Municipal" },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => store.setBrujulaOutputTab(tab.id)}
                    className={`px-3 py-1.5 rounded-lg font-extrabold border transition ${
                      store.brujulaOutputTab === tab.id
                        ? "bg-indigo-500 text-white border-indigo-400"
                        : "border-slate-700 text-slate-300 hover:border-indigo-400"
                    }`}
                  >
                    {tab.lbl}
                  </button>
                ))}
              </div>
              <p className="text-[11px] text-slate-400">
                ⚖️ Insumo técnico demostrativo; la elegibilidad oficial compete exclusivamente a MIDES, MAGA y CONRED. Cero iniciales; menores bajo doble candado Ley PINA.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <button type="button" onClick={() => handleExport("pdf")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📄 PDF</button>
              <button type="button" onClick={() => handleExport("jpg")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">🖼️ JPG 300DPI</button>
              <button type="button" onClick={() => handleExport("xlsx")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📊 Excel (.xlsx)</button>
              <button type="button" onClick={() => handleExport("csv")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📑 CSV</button>
              <button type="button" onClick={() => handleExport("gpkg")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">🗺️ GPKG (ogr2ogr)</button>
            </div>
          </div>

          {/* TAB 1: LISTA FINAL DE HOGARES ELEGIBLES (LFHE) */}
          {store.brujulaOutputTab === "LFHE" && (
            data.lfhe_page.rbac_masked_view ? (
              <div className="p-4 rounded-xl border border-rose-500/40 bg-rose-500/10 space-y-1">
                <div className="font-bold text-sm">👁️ Protección RBAC (Rol <code>visualizador</code>)</div>
                <p className="text-slate-300">
                  La tabla nominal LFHE está oculta por protección PII. Puedes consultar la pestaña <b>Tarjeta de Acción Rápida para el COE Municipal</b> o cambiar a <code>analista_tecnico</code> / <code>validador_pii</code>.
                </p>
              </div>
            ) : (
              <>
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="border-b border-slate-800 text-slate-400">
                        <th className="py-2 px-2">hogar_id</th>
                        <th className="py-2 px-2">Titular / CUI (RBAC Cero Iniciales)</th>
                        <th className="py-2 px-2">Cuadrante · Método Correlación</th>
                        <th className="py-2 px-2">Trazabilidad cobertura_escudo</th>
                        <th className="py-2 px-2">4 Vectores (0..3 | %)</th>
                        <th className="py-2 px-2 text-right">Prioridad LFHE</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {data.lfhe_page.rows.map((h) => {
                        const isExp = expandedHogarId === h.hogar_id;
                        const detail = membersDetail[h.hogar_id];
                        const esc = h.cobertura_escudo;
                        return (
                          <React.Fragment key={`${h.hogar_id}-${h.edan_id || 0}`}>
                            <tr onClick={() => toggleExpand(h.hogar_id)} className="cursor-pointer hover:bg-slate-800/50">
                              <td className="py-2 px-2 font-mono font-bold text-indigo-400">
                                {isExp ? "▾" : "▸"} {h.hogar_id}
                                {h.sin_linea_base_rsh && (
                                  <div className="text-[9px] px-1.5 py-0.5 mt-0.5 rounded bg-pink-500/20 text-pink-300 inline-block">
                                    SIN_LINEA_BASE_RSH
                                  </div>
                                )}
                              </td>
                              <td className="py-2 px-2">
                                <div className="font-bold">{h.titular_visible}</div>
                                <div className="font-mono text-[11px] text-slate-400">
                                  {h.ig6_lugar_poblado} [{h.ig6_cod_poblado}] · {h.cui_visible}
                                </div>
                              </td>
                              <td className="py-2 px-2">
                                <div className="font-bold">{h.cuadrante}</div>
                                <div className={`text-[11px] ${h.es_ambiguo ? "text-amber-400 font-bold" : "text-slate-400"}`}>
                                  {h.es_ambiguo ? "⚠ AMBIGUO_REQUIERE_REVISION (<25m)" : h.metodo_correlacion}
                                  {h.filas_intrahogar_consolidadas >= 2 && (
                                    <span className="ml-1 px-1 rounded bg-emerald-500/20 text-emerald-300 font-mono text-[10px]">
                                      MAX({h.filas_intrahogar_consolidadas} fil.)
                                    </span>
                                  )}
                                </div>
                              </td>
                              <td className="py-2 px-2">
                                {esc.programas.length > 0 ? (
                                  <span
                                    className={`px-2 py-0.5 rounded font-bold text-[10px] ${
                                      esc.estado === "DESEMBOLSADO"
                                        ? "bg-emerald-500/20 text-emerald-300"
                                        : esc.estado === "CANCELADO_SIN_IMPACTO"
                                        ? "bg-slate-700 text-slate-300"
                                        : "bg-amber-500/20 text-amber-300"
                                    }`}
                                  >
                                    {esc.programas.join("+")} ({esc.estado})
                                  </span>
                                ) : (
                                  <span className="text-slate-400">{esc.estado}</span>
                                )}
                              </td>
                              <td className="py-2 px-2 font-mono text-[11px]">
                                {h.cuadrante === "SUBREGISTRO_CRITICO" ? (
                                  <span className="text-rose-400 font-sans font-bold">🚨 Enviar brigada SIRED/MIDES</span>
                                ) : h.cuadrante === "PREVISTO_NO_ALCANZADO" ? (
                                  <span className="text-slate-400 font-sans">Zona salvada sin daño</span>
                                ) : (
                                  `Viv:${h.vec_viv.cod}(${h.vec_viv.pct}%) · Ing:${h.vec_ing.cod}(${h.vec_ing.pct}%) · Prod:${h.vec_prod.cod}(${h.vec_prod.pct}%) · Alim:${h.vec_alim.cod}(${h.vec_alim.pct}%)`
                                )}
                              </td>
                              <td className="py-2 px-2 text-right">
                                <span
                                  className={`px-2 py-0.5 rounded font-bold text-[11px] ${
                                    h.prioridad_lfhe === "Crítica" || h.prioridad_lfhe === "Verificación Urgente"
                                      ? "bg-rose-500/20 text-rose-300"
                                      : h.prioridad_lfhe.startsWith("Descartado")
                                      ? "bg-slate-700 text-slate-300"
                                      : "bg-amber-500/20 text-amber-300"
                                  }`}
                                >
                                  {h.prioridad_lfhe} ({h.lfhe_score})
                                </span>
                              </td>
                            </tr>
                            {isExp && (
                              <tr className="bg-slate-900/60">
                                <td colSpan={6} className="p-3 space-y-2">
                                  <div className={`text-[11px] font-bold ${h.sin_linea_base_rsh ? "text-pink-400" : "text-indigo-400"}`}>
                                    {h.sin_linea_base_rsh
                                      ? "🆕 Integrantes captados en boleta EDAN/FIDA (SIN_LINEA_BASE_RSH · Candidato a nuevo RSH · Doble Candado Ley PINA):"
                                      : `👨‍👩‍👧 Integrantes en public.rsh_personas (hogar_id = ${h.hogar_id} · Doble Candado Ley PINA):`}
                                  </div>
                                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                                    {(detail?.members || []).map((m) => (
                                      <div key={m.id} className="p-2 rounded border border-slate-800 bg-slate-950/60 text-[11px]">
                                        <div className="font-bold">{m.nombre_visible}</div>
                                        <div className="font-mono text-slate-400">
                                          personas_id={m.personas_id} · CUI: {m.cui_visible}
                                        </div>
                                      </div>
                                    ))}
                                  </div>
                                  {(detail?.boletas_intrahogar?.length || 0) >= 2 && (
                                    <div className="pt-1 border-t border-slate-800 text-[10px] font-mono text-emerald-300">
                                      Consolidación MAX intrahogar sobre {detail.boletas_intrahogar.length} boletas crudas (
                                      {detail.boletas_intrahogar.map((b) => `${b.tipo_llave_o1}:${b.llave_recibida}`).join(", ")})
                                    </div>
                                  )}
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
                    Paginación Server-Side · Página {data.lfhe_page.page} de {data.lfhe_page.total_pages} ({data.lfhe_page.total_rows.toLocaleString()} hogares en vista)
                  </span>
                  <div className="flex gap-1.5">
                    <button type="button" onClick={() => store.setPage(data.lfhe_page.page - 1)} className="px-2.5 py-1 rounded border border-slate-700 font-bold">◀ Anterior</button>
                    <button type="button" onClick={() => store.setPage(data.lfhe_page.page + 1)} className="px-2.5 py-1 rounded border border-slate-700 font-bold">Siguiente ▶</button>
                  </div>
                </div>
              </>
            )
          )}

          {/* TAB 2: NÓMINA DE EMERGENCIA (NE) */}
          {store.brujulaOutputTab === "NE" && neRes && (
            data.lfhe_page.rbac_masked_view ? (
              <div className="p-4 rounded-xl border border-rose-500/40 bg-rose-500/10 space-y-1">
                <div className="font-bold text-sm">👁️ Protección RBAC (Rol <code>visualizador</code>)</div>
                <p className="text-slate-300">La Nómina de Emergencia (NE) nominal está oculta por protección PII.</p>
              </div>
            ) : (
              <div className="space-y-3">
                <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-7 gap-2">
                  <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                    <div className="text-[10px] text-slate-400">Elegibles EDAN</div>
                    <div className="text-base font-black font-mono">{neRes.hogares_elegibles_edan.toLocaleString()}</div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                    <div className="text-[10px] text-slate-400">Aptos Pago NE</div>
                    <div className="text-base font-black font-mono text-emerald-400">{neRes.aptos_pago.toLocaleString()}</div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                    <div className="text-[10px] text-slate-400">Alta RSH Campo</div>
                    <div className="text-base font-black font-mono text-pink-300">{neRes.requieren_alta_rsh.toLocaleString()}</div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                    <div className="text-[10px] text-slate-400">Retenidos &lt;25m</div>
                    <div className="text-base font-black font-mono text-amber-300">{neRes.retenidos_ambiguos_lt25m.toLocaleString()}</div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                    <div className="text-[10px] text-slate-400">Bruto Bono (Q)</div>
                    <div className="text-base font-black font-mono">Q {neRes.monto_bruto_q.toLocaleString()}</div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                    <div className="text-[10px] text-slate-400">Desc. ESCUDO DESEMB.</div>
                    <div className="text-base font-black font-mono text-sky-400">- Q {neRes.descuento_escudo_desembolsado_q.toLocaleString()}</div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-indigo-500/50 bg-indigo-500/15">
                    <div className="text-[10px] text-indigo-200 font-bold">Neto a Girar (Q)</div>
                    <div className="text-base font-black font-mono text-white">Q {neRes.monto_neto_a_girar_q.toLocaleString()}</div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2 p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                  <span className="font-bold text-slate-300">Parámetros Bono Emergencia (Q):</span>
                  <label className="inline-flex items-center gap-1">
                    <span className="text-slate-400">Crítica:</span>
                    <input
                      type="number"
                      step={50}
                      value={store.bonoCriticoQ}
                      onChange={(e) => store.setBonoParams(Number(e.target.value) || 0, store.bonoAltoQ, store.bonoMedioQ)}
                      className="w-20 px-2 py-0.5 rounded border border-slate-700 bg-slate-950 font-mono font-bold"
                    />
                  </label>
                  <label className="inline-flex items-center gap-1">
                    <span className="text-slate-400">Alta:</span>
                    <input
                      type="number"
                      step={50}
                      value={store.bonoAltoQ}
                      onChange={(e) => store.setBonoParams(store.bonoCriticoQ, Number(e.target.value) || 0, store.bonoMedioQ)}
                      className="w-20 px-2 py-0.5 rounded border border-slate-700 bg-slate-950 font-mono font-bold"
                    />
                  </label>
                  <label className="inline-flex items-center gap-1">
                    <span className="text-slate-400">Media:</span>
                    <input
                      type="number"
                      step={50}
                      value={store.bonoMedioQ}
                      onChange={(e) => store.setBonoParams(store.bonoCriticoQ, store.bonoAltoQ, Number(e.target.value) || 0)}
                      className="w-20 px-2 py-0.5 rounded border border-slate-700 bg-slate-950 font-mono font-bold"
                    />
                  </label>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="border-b border-slate-800 text-slate-400">
                        <th className="py-2 px-2">hogar_id</th>
                        <th className="py-2 px-2">Titular RBAC</th>
                        <th className="py-2 px-2">Prioridad LFHE</th>
                        <th className="py-2 px-2">cobertura_escudo</th>
                        <th className="py-2 px-2 text-right">Bono Bruto</th>
                        <th className="py-2 px-2 text-right">Desc. ESCUDO</th>
                        <th className="py-2 px-2 text-right">Neto NE (Q)</th>
                        <th className="py-2 px-2 text-right">Estado NE</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {data.nomina_emergencia.rows.map((r) => (
                        <tr key={`ne-${r.hogar_id}-${r.edan_id || 0}`}>
                          <td className="py-1.5 px-2 font-mono font-bold text-indigo-400">{r.hogar_id}</td>
                          <td className="py-1.5 px-2">{r.titular_visible}</td>
                          <td className="py-1.5 px-2 font-semibold">{r.prioridad_lfhe} ({r.lfhe_score})</td>
                          <td className="py-1.5 px-2 font-mono text-[10px]">
                            {r.cobertura_escudo.programas.join("+") || "SIN"} ({r.cobertura_escudo.estado})
                          </td>
                          <td className="py-1.5 px-2 text-right font-mono">Q {r.bono_bruto_q.toLocaleString()}</td>
                          <td className="py-1.5 px-2 text-right font-mono text-sky-400">- Q {r.cobertura_escudo.descuento_mides_q.toLocaleString()}</td>
                          <td className="py-1.5 px-2 text-right font-mono font-black">Q {r.bono_neto_q.toLocaleString()}</td>
                          <td className="py-1.5 px-2 text-right font-mono text-[10px]">{r.estado_ne}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="flex items-center justify-between text-[11px] text-slate-400 pt-2">
                  <span>
                    Paginación Server-Side · Página {data.nomina_emergencia.page} de {data.nomina_emergencia.total_pages} ({data.nomina_emergencia.total_rows.toLocaleString()} hogares en NE)
                  </span>
                  <div className="flex gap-1.5">
                    <button type="button" onClick={() => store.setPage(data.nomina_emergencia.page - 1)} className="px-2.5 py-1 rounded border border-slate-700 font-bold">◀ Anterior</button>
                    <button type="button" onClick={() => store.setPage(data.nomina_emergencia.page + 1)} className="px-2.5 py-1 rounded border border-slate-700 font-bold">Siguiente ▶</button>
                  </div>
                </div>
              </div>
            )
          )}

          {/* TAB 3: TARJETA DE ACCIÓN RÁPIDA PARA EL COE MUNICIPAL */}
          {store.brujulaOutputTab === "COE_MUNICIPAL" && coe && (
            <div className="space-y-3">
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                  <div className="text-[10px] text-slate-400">Albergues Aptos (Esfera)</div>
                  <div className="text-base font-black font-mono text-teal-400">
                    {coe.albergues_resumen.aptos} ({coe.albergues_resumen.capacidad_esfera_apta.toLocaleString()} pl.)
                  </div>
                </div>
                <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                  <div className="text-[10px] text-slate-400">Albergues en Huella Real</div>
                  <div className="text-base font-black font-mono text-rose-400">{coe.albergues_resumen.en_riesgo}</div>
                </div>
                <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                  <div className="text-[10px] text-slate-400">Comunidades Aisladas</div>
                  <div className="text-base font-black font-mono text-rose-400">{coe.albergues_resumen.comunidades_aisladas}</div>
                </div>
                <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                  <div className="text-[10px] text-slate-400">Red Médica de Apoyo</div>
                  <div className="text-base font-black font-mono text-sky-400">{coe.albergues_resumen.red_medica_sedes} sedes</div>
                </div>
                <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40">
                  <div className="text-[10px] text-slate-400">Nuevos SIN_LINEA_BASE_RSH</div>
                  <div className="text-base font-black font-mono text-pink-300">{sinRshCount} hog.</div>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-slate-800 text-slate-400">
                      <th className="py-2 px-2">Municipio · Lugar Poblado</th>
                      <th className="py-2 px-2 text-right">Q1 Conf.</th>
                      <th className="py-2 px-2 text-right">Q2 Nuev.</th>
                      <th className="py-2 px-2 text-right">Q3 Subreg.</th>
                      <th className="py-2 px-2 text-right">Q4 Salv.</th>
                      <th className="py-2 px-2">Ruta Evacuación / Albergue</th>
                      <th className="py-2 px-2">Orden Operativa COE Municipal</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {coe.comunidades_prioritarias.map((c) => (
                      <tr key={c.composite_key}>
                        <td className="py-1.5 px-2 font-semibold">
                          {c.municipio} · {c.ig6_lugar_poblado} <span className="font-mono text-slate-400">[{c.ig6_cod_poblado}]</span>
                        </td>
                        <td className="py-1.5 px-2 text-right font-mono text-emerald-400">{c.q1_confirmados}</td>
                        <td className="py-1.5 px-2 text-right font-mono text-amber-400">
                          {c.q2_nuevos} {c.sin_rsh > 0 && <span className="text-pink-300">(+{c.sin_rsh} sin RSH)</span>}
                        </td>
                        <td className="py-1.5 px-2 text-right font-mono font-black text-rose-400">{c.q3_subregistro}</td>
                        <td className="py-1.5 px-2 text-right font-mono text-slate-400">{c.q4_salvados}</td>
                        <td className="py-1.5 px-2 text-[11px]">
                          {c.ref_albergue ? `${c.ref_albergue} (${c.tiempo_multimodal_min} min)` : c.ruta_estado}
                        </td>
                        <td className="py-1.5 px-2 font-bold text-indigo-300">{c.accion_coe_recomendada}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      )}

      {edanModalOpen && <EdanCorrelationModal onClose={() => setEdanModalOpen(false)} />}
    </div>
  );
};
