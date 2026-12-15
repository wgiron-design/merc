import React, { useEffect, useState } from "react";
import { apiDownload, apiFetch } from "../api/client";
import { getActiveBuffersPayload, useMercStore } from "../store/useMercStore";
import type { AggOp, RadarAnalysisResponse, StratumBasis } from "../types/merc";
import { RadarChart } from "./RadarChart";
import { RadarMap } from "./RadarMap";
import { CommunityPreviewModal } from "./CommunityPreviewModal";
import { BufferSmartControl } from "./BufferSmartControl";
import { MercLoader } from "./MercLoader";

export const RadarWorkspace: React.FC = () => {
  const store = useMercStore();
  const [data, setData] = useState<RadarAnalysisResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [expandedHogarId, setExpandedHogarId] = useState<number | null>(null);
  const [membersByHogar, setMembersByHogar] = useState<Record<number, any[]>>({});
  const [miComunidadOpen, setMiComunidadOpen] = useState(false);
  const [selectedPobKey, setSelectedPobKey] = useState<string>("");
  const [fichasZonaOpen, setFichasZonaOpen] = useState(false);
  const [fichasZonaData, setFichasZonaData] = useState<any>(null);

  const { buffer_m: bufMeters, buffers_by_hazard: hazBufs } = getActiveBuffersPayload(store);

  const buildAnalyzePayload = () => ({
    cod_muns: store.codMuns,
    evento_id: store.eventoId,
    buffer_m: bufMeters,
    buffers_by_hazard: hazBufs,
    hazard_filter: store.hazardFilter,
    stratum_basis: store.stratumBasis,
    weights: store.weights,
    mz_factor: store.mzFactor,
    poblado_filter: store.pobladoFilter,
    sev_filter: store.sevFilter,
    zone_filter: store.zoneFilter,
    agg_op: store.aggOp,
    compare_rsh2: store.compareRsh2,
    page: store.page,
    page_size: 8,
  });

  useEffect(() => {
    if (!store.token) return;
    let cancelled = false;
    setLoading(true);
    apiFetch<RadarAnalysisResponse>("/api/radar/analyze", {
      method: "POST",
      body: JSON.stringify(buildAnalyzePayload()),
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
    store.pobladoFilter,
    store.sevFilter,
    store.zoneFilter,
    store.aggOp,
    store.compareRsh2,
    store.page,
    store.user?.rol,
    store.user?.pii_unlocked,
    store.refreshCounter,
  ]);

  const toggleExpandHogar = async (hogarId: number) => {
    if (expandedHogarId === hogarId) {
      setExpandedHogarId(null);
      return;
    }
    setExpandedHogarId(hogarId);
    try {
      const res = await apiFetch<{ members: any[] }>(`/api/radar/household/${hogarId}/members`);
      setMembersByHogar((prev) => ({ ...prev, [hogarId]: res.members }));
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const openMiComunidad = (compositeKey?: string) => {
    const list = data?.poblados_drilldown || [];
    const target = compositeKey || store.pobladoFilter || list[0]?.composite_key;
    if (!target) {
      store.showToast("No hay comunidades expuestas bajo el filtro actual.", "warn");
      return;
    }
    setSelectedPobKey(target);
    setMiComunidadOpen(true);
  };

  const openFichasZona = async () => {
    setFichasZonaOpen(true);
    try {
      const res = await apiFetch<any>(`/api/radar/fichas-zona?cod_muns=${encodeURIComponent(store.codMuns.join(","))}`);
      setFichasZonaData(res);
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleFreezeSnapshot = async () => {
    try {
      const res = await apiFetch<{ corte_id: string; total_hogares: number; total_personas: number }>("/api/radar/snapshots/freeze", {
        method: "POST",
        body: JSON.stringify({
          evento_id: store.eventoId,
          cod_muns: store.codMuns,
          buffer_m: bufMeters,
          buffers_by_hazard: hazBufs,
          hazard_filter: store.hazardFilter,
          stratum_basis: store.stratumBasis,
          weights: store.weights,
        }),
      });
      store.setActiveCorteId(res.corte_id);
      store.showToast(`❄️ Snapshot ${res.corte_id} congelado (${res.total_hogares.toLocaleString()} hog. / ${res.total_personas.toLocaleString()} pers.).`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleExport = async (
    fmt: "csv" | "xlsx" | "boleta-edan-csv" | "boleta-edan-xlsx" | "pdf" | "jpg" | "gpkg",
    reportKind: "RADAR" | "MI_COMUNIDAD" | "FICHAS_ZONA" = "RADAR"
  ) => {
    const extMap: Record<string, string> = {
      csv: `MERC_RADAR_LPAV_${store.eventoId}.csv`,
      xlsx: `MERC_RADAR_LPAV_${store.eventoId}.xlsx`,
      "boleta-edan-csv": `Boleta_PreCargada_EDAN_FIDA_${store.eventoId}.csv`,
      "boleta-edan-xlsx": `Boleta_PreCargada_EDAN_FIDA_${store.eventoId}.xlsx`,
      pdf: `MERC_RADAR_${reportKind}.pdf`,
      jpg: `MERC_RADAR_${reportKind}_300DPI.jpg`,
      gpkg: `MERC_RADAR_EPSG32616.gpkg`,
    };
    const [codMunCom, ig6Com] = (selectedPobKey || "").split("|");
    try {
      await apiDownload(`/api/radar/export/${fmt}`, extMap[fmt], {
        method: "POST",
        body: JSON.stringify({
          analysis: buildAnalyzePayload(),
          corte_id: store.activeCorteId,
          report_kind: reportKind,
          cod_mun_comunidad: codMunCom || null,
          ig6_cod_poblado: ig6Com || null,
        }),
      });
      store.showToast(`✅ Exportado ${extMap[fmt]} con Sello Forense.`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const k = data?.kpis;
  const shRes = data?.shelters_and_routing?.resumen;
  const normPct = data?.weights_normalized_pct || {};

  const mapColCls =
    store.viewMode === "map" ? "lg:col-span-12" : store.viewMode === "dashboard" ? "hidden" : "lg:col-span-6";
  const dashColCls =
    store.viewMode === "dashboard" ? "lg:col-span-12" : store.viewMode === "map" ? "hidden" : "lg:col-span-6";

  return (
    <div className="space-y-3 text-xs">
      {/* Cinta Operativa Fase 1 RADAR */}
      <section className="merc-panel p-3 flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="px-2.5 py-1 rounded-full font-black bg-sky-500 text-slate-950">
            📡 FASE 1 · RADAR (T-1 · En Calma · Prioridad P1)
          </span>
          <span className="px-2 py-0.5 rounded border border-slate-700 font-mono text-[11px]">
            Snapshot: <b>{store.activeCorteId}</b>
          </span>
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
          <label className="inline-flex items-center gap-1.5 px-2 py-1 rounded border border-emerald-500/40 bg-emerald-500/10 cursor-pointer font-bold text-emerald-300">
            <input
              type="checkbox"
              checked={store.compareRsh2}
              onChange={(e) => store.setCompareRsh2(e.target.checked)}
            />
            <span>Comparar RSH2 (T0 vs T3)</span>
          </label>
          {store.pobladoFilter && (
            <button type="button" onClick={() => store.setPobladoFilter(null)} className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 font-bold">
              📍 {store.pobladoFilter} ✕
            </button>
          )}
          {store.sevFilter && (
            <button type="button" onClick={() => store.setSevFilter(null)} className="px-2 py-0.5 rounded bg-rose-500/20 text-rose-300 font-bold">
              Sev: {store.sevFilter} ✕
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button type="button" onClick={() => openMiComunidad()} className="px-2.5 py-1.5 rounded-lg border border-sky-500/50 bg-sky-500/15 font-bold hover:opacity-90">
            🏘️ Ficha "Mi Comunidad" (P1)
          </button>
          <button type="button" onClick={openFichasZona} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold hover:border-sky-400">
            📑 Fichas por Zona (ST_Union) + Traslape
          </button>
          <button type="button" onClick={() => handleExport("boleta-edan-xlsx")} className="px-2.5 py-1.5 rounded-lg font-extrabold bg-sky-500 text-slate-950 hover:opacity-90">
            📥 Boleta Pre-Cargada EDAN/FIDA (.xlsx)
          </button>
          <button type="button" onClick={handleFreezeSnapshot} className="px-2.5 py-1.5 rounded-lg border border-amber-500/50 bg-amber-500/15 text-amber-300 font-bold">
            ❄️ Congelar Corte
          </button>
        </div>
      </section>

      {/* Workspace Principal: Mapa SIG | Vista Dividida | Dashboard */}
      <main className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        <section className={`${mapColCls} space-y-3`}>
          <RadarMap />

          {/* Motor 3: DynamicFormulaEngine (6 pesos + factor traslape) */}
          <div className="merc-panel p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-bold">⚙️ Motor Fórmula LPA-V (DynamicFormulaEngine · Auto-normaliza SUM = 100%)</span>
              <span className="px-2 py-0.5 rounded bg-slate-800 font-mono text-[11px]">
                Norm: A {normPct.amenaza ?? 35}% · P {normPct.pobreza ?? 30}% · V {normPct.vivienda ?? 20}% · C {normPct.cultivo ?? 15}% · JF {normPct.jefatura_femenina ?? 0}% · D {normPct.discapacidad ?? 0}%
              </span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-7 gap-2">
              {[
                { k: "w_amenaza", lbl: "Amenaza", step: 5 },
                { k: "w_pobreza", lbl: "Estrato RSH", step: 5 },
                { k: "w_vivienda", lbl: "RAI Viv. [Demo]", step: 5 },
                { k: "w_cultivo", lbl: "Cultivos [Demo]", step: 5 },
                { k: "w_jefatura_femenina", lbl: "Jef. Fem. [Demo]", step: 5 },
                { k: "w_discapacidad", lbl: "Discap. [Demo]", step: 5 },
                { k: "cooc_factor", lbl: "Factor Traslape", step: 0.05 },
              ].map((fld) => (
                <label key={fld.k} className="p-2 rounded-lg border border-slate-800 bg-slate-900/50 block">
                  <span className="text-[10px] text-slate-400 block truncate">{fld.lbl}</span>
                  <input
                    type="number"
                    min={fld.k === "cooc_factor" ? 1 : 0}
                    max={fld.k === "cooc_factor" ? 2 : 100}
                    step={fld.step}
                    value={(store.weights as any)[fld.k]}
                    onChange={(e) => store.setWeights({ [fld.k]: Number(e.target.value) || 0 })}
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
              phase="RADAR"
              title="Fase 01 · RADAR (T-1)"
              label="Calculando cruces espaciales EPSG:32616 en PostGIS..."
            />
          )}
          {loading && Boolean(data) && (
            <MercLoader
              variant="overlay"
              phase="RADAR"
              title="Actualizando RADAR"
              label="Recalculando cruces espaciales y KPIs en PostGIS..."
            />
          )}

          {data && k && shRes && (
            <>
              {(data as any).rsh2_comparativa && (
                <div className="merc-panel p-2.5 border border-emerald-500/50 bg-emerald-500/10 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <span>
                    📈 <strong>Comparativa Opcional RSH2 (<code>public.seguimiento_rsh2</code> · rsh_hogares T0 intacto):</strong>{" "}
                    <b>{(data as any).rsh2_comparativa.total_versionados.toLocaleString()}</b> hogares seguidos ·{" "}
                    <span className="text-emerald-300 font-bold">{(data as any).rsh2_comparativa.recuperados.toLocaleString()} recuperados/superados</span> ·{" "}
                    <span className="text-rose-300 font-bold">{(data as any).rsh2_comparativa.criticos_persistentes.toLocaleString()} críticos persistentes</span>
                  </span>
                  <span className="font-mono font-bold text-emerald-300">
                    Índice recup. medio: {(data as any).rsh2_comparativa.indice_recuperacion_prom}%
                  </span>
                </div>
              )}
              {/* 6 KPIs Deduplicados */}
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                <div className="merc-panel p-3">
                  <div className="text-slate-400">Hogares SIG (<code>rsh_hogares</code>)</div>
                  <div className="text-xl font-black font-mono mt-0.5">
                    {k.hogares_unicos.toLocaleString()} <span className="text-xs font-normal">({k.personas_unicas.toLocaleString()} pers.)</span>
                  </div>
                  <div className="text-[11px] text-slate-400">Núcleo: <b>{k.nucleo_hogares.toLocaleString()}</b> · +Buffer: <b>{k.buffer_hogares.toLocaleString()}</b></div>
                </div>
                <div className="merc-panel p-3">
                  <div className="text-slate-400">Traslape Multi-Amenaza</div>
                  <div className="text-xl font-black font-mono mt-0.5 text-rose-400">⚡ {k.traslape_hogares.toLocaleString()} hog.</div>
                  <div className="text-[11px] text-slate-400">{k.traslape_personas.toLocaleString()} pers. · ×{store.weights.cooc_factor.toFixed(2)}</div>
                </div>
                <div className="merc-panel p-3">
                  <div className="text-slate-400">Cultivos ST_Intersection <span className="text-amber-300">[Dato Demo]</span></div>
                  <div className="text-xl font-black font-mono mt-0.5">{k.cultivos_ha.toLocaleString()} ha</div>
                  <div className="text-[11px] text-slate-400">{k.cultivos_mz.toLocaleString()} mz ({k.cultivos_pct_ambito}% del ámbito)</div>
                </div>
                <div className="merc-panel p-3">
                  <div className="text-slate-400">Capacidad Albergues vs Demanda</div>
                  <div className={`text-xl font-black font-mono mt-0.5 ${k.alerta_deficit_albergues ? "text-purple-400" : "text-teal-400"}`}>
                    {k.alerta_deficit_albergues ? `⚠ -${k.deficit_albergues.toLocaleString()} pl.` : `✓ +${(k.capacidad_esfera_apta - k.personas_unicas).toLocaleString()}`}
                  </div>
                  <div className="text-[11px] text-slate-400">Apto: {k.capacidad_esfera_apta.toLocaleString()} ({shRes.planteles_aptos} edif.)</div>
                </div>
                <div className="merc-panel p-3">
                  <div className="text-slate-400">Comunidades Aisladas</div>
                  <div className={`text-xl font-black font-mono mt-0.5 ${k.alerta_comunidad_aislada ? "text-rose-400" : "text-teal-400"}`}>
                    {k.alerta_comunidad_aislada ? `⛔ ${k.comunidades_aisladas_count} sin ruta` : "0 aisladas"}
                  </div>
                  <div className="text-[11px] text-slate-400">Multimodal 3.5 km/h + pgr_dijkstra</div>
                </div>
                <div className="merc-panel p-3">
                  <div className="text-slate-400">Hogares fuera del Municipio</div>
                  <div className="text-xl font-black font-mono mt-0.5 text-sky-400">{k.hogares_limitrofes_preservados.toLocaleString()} hog.</div>
                  <div className="text-[11px] text-slate-400">LPA-V Promedio: <b>{k.lpav_promedio}</b> pts</div>
                </div>
              </div>

              {/* Panel Doble: Cuadratura Multi-Amenaza + Drill-Down vs Albergues + Red Médica */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div className="merc-panel p-3.5 space-y-2">
                  <h2 className="text-sm font-bold">1. Cuadratura Multi-Amenaza (∑ = 100%) y Poblados</h2>
                  <div className="space-y-1">
                    {data.severity_breakdown.map((s) => (
                      <button
                        key={s.id}
                        type="button"
                        onClick={() => store.setSevFilter(store.sevFilter === s.id ? null : s.id)}
                        className={`w-full flex justify-between px-2.5 py-1.5 rounded-lg border ${
                          store.sevFilter === s.id ? "border-sky-400 bg-slate-800" : "border-slate-800 bg-slate-900/40"
                        }`}
                      >
                        <span className="font-bold">{s.label}</span>
                        <span className="font-mono">{s.hogares.toLocaleString()} hog. ({s.pct}%)</span>
                      </button>
                    ))}
                  </div>

                  <RadarChart partition={data.exclusive_hazard_partition} theme={store.theme} />

                  <div className="space-y-1 max-h-36 overflow-y-auto pr-1 border-t border-slate-800 pt-2">
                    <div className="font-semibold text-slate-400">Drill-Down por Llave Compuesta (ig6_cod_poblado):</div>
                    {data.poblados_drilldown.slice(0, 20).map((p) => (
                      <button
                        key={p.composite_key}
                        type="button"
                        onClick={() => store.setPobladoFilter(store.pobladoFilter === p.composite_key ? null : p.composite_key)}
                        className={`w-full flex justify-between px-2 py-1 rounded border text-left ${
                          store.pobladoFilter === p.composite_key ? "border-sky-400 bg-slate-800 font-bold" : "border-slate-800"
                        }`}
                      >
                        <span className="truncate">📍 {p.ig6_lugar_poblado} [{p.ig6_cod_poblado}]</span>
                        <span className="font-mono shrink-0">{p.hogares} hog · {p.personas} p</span>
                      </button>
                    ))}
                  </div>
                </div>

                <div className="merc-panel p-3.5 space-y-2">
                  <h2 className="text-sm font-bold">2. Albergues (<code>albergues_merc</code>), Rutas y Red Médica</h2>
                  {k.alerta_comunidad_aislada && (
                    <div className="p-2 rounded-lg bg-rose-500/20 border border-rose-500/50 text-rose-300 font-bold text-[11px]">
                      ⛔ <code>COMUNIDAD_AISLADA_SIN_RUTA_TERRESTRE</code> detectada por pgr_dijkstra.
                    </div>
                  )}
                  {k.alerta_deficit_albergues && (
                    <div className="p-2 rounded-lg bg-purple-500/20 border border-purple-500/50 text-purple-300 font-bold text-[11px]">
                      ⚠ <code>DEFICIT_CAPACIDAD_ALBERGUES</code>: faltan {k.deficit_albergues.toLocaleString()} plazas Esfera.
                    </div>
                  )}

                  <div className="space-y-1 max-h-36 overflow-y-auto pr-1">
                    {data.shelters_and_routing.rutas_multimodales.map((rt) => (
                      <div key={rt.ig6_cod_poblado} className="p-2 rounded border border-slate-800 bg-slate-900/40 flex justify-between gap-2">
                        <div className="min-w-0">
                          <div className="font-bold truncate">{rt.ig6_lugar_poblado} [{rt.ig6_cod_poblado}]</div>
                          <div className="text-[11px] text-slate-400 truncate">
                            {rt.ref_albergue ? `→ ${rt.ref_albergue} (+${rt.caminata_acceso_m}m off-road)` : "Pasos sin puente cortados por amenaza"}
                          </div>
                        </div>
                        <span className={`px-2 py-0.5 rounded font-mono text-[10px] font-bold shrink-0 self-center ${
                          rt.estado_evacuacion === "RUTA_TERRESTRE_HABILITADA" ? "bg-teal-500/20 text-teal-300" : "bg-rose-500/20 text-rose-300"
                        }`}>
                          {rt.tiempo_multimodal_min ? `${rt.tiempo_multimodal_min} min` : "AISLADA"}
                        </span>
                      </div>
                    ))}
                  </div>

                  <div className="space-y-1 max-h-28 overflow-y-auto pr-1 border-t border-slate-800 pt-2">
                    <div className="font-semibold text-slate-400">Albergues Deduplicados ({shRes.planteles_aptos} aptos / {shRes.planteles_en_riesgo} en riesgo):</div>
                    {data.shelters_and_routing.albergues.slice(0, 10).map((a) => (
                      <div key={a.albergue_id} className="flex justify-between text-[11px] py-0.5 border-b border-slate-800/60">
                        <span className="truncate">{a.nombre_plantel} ({a.registros_mineduc_fusionados} reg.)</span>
                        <span className={`font-mono font-bold shrink-0 ${a.en_zona_riesgo ? "text-rose-400" : "text-teal-400"}`}>
                          {a.en_zona_riesgo ? "✕ Riesgo" : `✓ ${a.capacidad_esfera} pl.`}
                        </span>
                      </div>
                    ))}
                  </div>

                  <div className="border-t border-slate-800 pt-2">
                    <div className="font-semibold text-teal-400 mb-1">🏥 Red Médica de Apoyo (<code>red_medica_apoyo</code> · Separada: {shRes.red_medica_count} sedes)</div>
                    <div className="flex flex-wrap gap-1">
                      {data.shelters_and_routing.red_medica.slice(0, 8).map((m) => (
                        <span key={m.salud_id} className="px-2 py-0.5 rounded border border-slate-700 text-[10px]">
                          {m.servicio} [{m.cod_mun}]
                        </span>
                      ))}
                    </div>
                  </div>
                </div>
              </div>

              {/* Motor 4: RshDynamicAggregator (7 Operaciones) */}
              <div className="merc-panel p-3.5 space-y-2">
                <div className="flex items-center justify-between">
                  <div>
                    <h2 className="text-sm font-bold">3. Sumarizador Dinámico RSH (<code>rsh_hogares + JOIN rsh_personas</code>)</h2>
                    <p className="text-slate-400">Introspección segura con distinción Oficial RSH vs <code>[Dato Demo]</code>.</p>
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

              {/* Perfil Territorial Integrado y Desagregación por Sexo (EPSG:32616) */}
              {(() => {
                const aggMap = new Map((data.dynamic_aggregator || []).map((m) => [m.columna_key, m]));
                const mujeresVal = Number(aggMap.get("mujeres_hogar_demo")?.valor || 0);
                const hombresVal = Math.max(0, k.personas_unicas - mujeresVal);
                const pctMuj = k.personas_unicas > 0 ? ((mujeresVal / k.personas_unicas) * 100).toFixed(1) : "0.0";
                const pctHom = k.personas_unicas > 0 ? ((hombresVal / k.personas_unicas) * 100).toFixed(1) : "0.0";
                const jefFemVal = Number(aggMap.get("jefatura_femenina_demo")?.valor || 0);
                const pctJef = k.hogares_unicos > 0 ? ((jefFemVal / k.hogares_unicos) * 100).toFixed(1) : "0.0";
                const menoresVal = Number(aggMap.get("menores_hogar")?.valor || 0);
                const mayoresVal = Number(aggMap.get("mayores_65_demo")?.valor || 0);
                const discapVal = Number(aggMap.get("personas_discapacidad_demo")?.valor || 0);
                const bonoHog = Number(aggMap.get("tiene_bono_social")?.valor || 0);
                const bonoPers = Number(aggMap.get("personas_con_bono")?.valor || 0);
                const isSum = store.aggOp === "SUM";

                return (
                  <div className="merc-panel p-3.5 space-y-2 border-l-4 border-l-sky-500">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h2 className="text-sm font-bold">4. Perfil Territorial Integrado y Desagregación por Sexo (<code>EPSG:32616</code>)</h2>
                        <p className="text-[11px] text-slate-400">
                          Síntesis territorial de amenazas, exposición, vulnerabilidad, población priorizada (sexo/edad/discapacidad) y capacidades.
                        </p>
                      </div>
                      <span className="px-2 py-0.5 rounded bg-sky-500/15 border border-sky-500/40 text-sky-300 font-mono text-[10px] font-bold">
                        Ámbito: {store.codMuns.join(", ")} · LPA-V {k.lpav_promedio} pts
                      </span>
                    </div>

                    {!isSum ? (
                      <div className="p-2 rounded-lg border border-amber-500/40 bg-amber-500/10 text-[11px] text-amber-200">
                        Operación activa en Sumarizador: <b>{store.aggOp}</b>. Cambia a <b>1. SUMA</b> para visualizar los totales absolutos y porcentajes desagregados por sexo.
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                        <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/50 space-y-1">
                          <div className="text-[10px] font-bold text-pink-300 uppercase tracking-wide">Desagregación por Sexo</div>
                          <div className="flex justify-between text-[11px]">
                            <span>♀ Mujeres <span className="text-amber-300">[Demo]</span></span>
                            <span className="font-mono font-bold">{Math.round(mujeresVal).toLocaleString()} ({pctMuj}%)</span>
                          </div>
                          <div className="flex justify-between text-[11px]">
                            <span>♂ Hombres <span className="text-amber-300">[Est.]</span></span>
                            <span className="font-mono font-bold">{Math.round(hombresVal).toLocaleString()} ({pctHom}%)</span>
                          </div>
                          <div className="flex justify-between text-[11px] border-t border-slate-800 pt-1">
                            <span>👩‍👧 Jefatura Femenina</span>
                            <span className="font-mono font-bold text-pink-300">{Math.round(jefFemVal).toLocaleString()} hog. ({pctJef}%)</span>
                          </div>
                        </div>

                        <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/50 space-y-1">
                          <div className="text-[10px] font-bold text-amber-300 uppercase tracking-wide">Población Priorizada y Vulnerabilidad</div>
                          <div className="flex justify-between text-[11px]">
                            <span>Niñez (Ley PINA)</span>
                            <span className="font-mono font-bold">{Math.round(menoresVal).toLocaleString()} pers.</span>
                          </div>
                          <div className="flex justify-between text-[11px]">
                            <span>Adultos ≥65 / Discapacidad</span>
                            <span className="font-mono font-bold">{Math.round(mayoresVal).toLocaleString()} / {Math.round(discapVal).toLocaleString()}</span>
                          </div>
                          <div className="flex justify-between text-[11px] border-t border-slate-800 pt-1">
                            <span>Con Bono Social (RSH)</span>
                            <span className="font-mono font-bold text-emerald-300">{Math.round(bonoHog).toLocaleString()} hog. ({Math.round(bonoPers).toLocaleString()} p.)</span>
                          </div>
                        </div>

                        <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/50 space-y-1">
                          <div className="text-[10px] font-bold text-teal-300 uppercase tracking-wide">Capacidades Territoriales</div>
                          <div className="flex justify-between text-[11px]">
                            <span>Albergues Aptos (Esfera)</span>
                            <span className="font-mono font-bold text-teal-300">{shRes.planteles_aptos} ({k.capacidad_esfera_apta.toLocaleString()} pl.)</span>
                          </div>
                          <div className="flex justify-between text-[11px]">
                            <span>En Riesgo / Red Médica</span>
                            <span className="font-mono font-bold">{shRes.planteles_en_riesgo} riesgo · {shRes.red_medica_count} sedes</span>
                          </div>
                          <div className="flex justify-between text-[11px] border-t border-slate-800 pt-1">
                            <span>Rutas pgRouting Aisladas</span>
                            <span className={`font-mono font-bold ${k.comunidades_aisladas_count > 0 ? "text-rose-400" : "text-teal-300"}`}>
                              {k.comunidades_aisladas_count} comunidades
                            </span>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })()}
            </>
          )}
        </section>
      </main>

      {/* Sección Inferior: Tabla Paginada LPA-V + Drill-Down rsh_personas + Exportador Unificado */}
      {data && (
        <section className="merc-panel p-4 space-y-3">
          <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold">Lista Prevalidada de Vulnerabilidad (LPA-V) — Drill-Down a <code>public.rsh_personas</code></h2>
              <p className="text-slate-400">
                ⚖️ Prefocalización técnica demostrativa sujeta a validación institucional (MIDES/CONRED); no constituye elegibilidad oficial definitiva.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <select
                value={store.zoneFilter}
                onChange={(e) => store.setZoneFilter(e.target.value as any)}
                className="px-2.5 py-1.5 rounded-lg border border-slate-700 bg-slate-900 font-semibold"
              >
                <option value="ALL">Ubicación: Núcleo + Buffer</option>
                <option value="NUCLEO">Solo Núcleo Directo</option>
                <option value="BUFFER">Solo +Anillo Buffer</option>
                <option value="OVERLAP">⚡ Solo Traslape (≥2)</option>
              </select>
              <button type="button" onClick={() => handleExport("pdf")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📄 PDF</button>
              <button type="button" onClick={() => handleExport("jpg")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">🖼️ JPG 300DPI</button>
              <button type="button" onClick={() => handleExport("xlsx")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📊 Excel (.xlsx)</button>
              <button type="button" onClick={() => handleExport("csv")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">📑 CSV</button>
              <button type="button" onClick={() => handleExport("gpkg")} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">🗺️ GPKG (ogr2ogr)</button>
            </div>
          </div>

          {data.lpav_page.rbac_masked_view ? (
            <div className="p-4 rounded-xl border border-rose-500/40 bg-rose-500/10 space-y-1">
              <div className="font-bold text-sm">👁️ Protección RBAC Activa (Rol: <code>visualizador</code>)</div>
              <p className="text-slate-300">
                Los datos nominales y coordenadas individuales están ocultos. Cambia a <code>analista_tecnico</code> o <code>validador_pii</code> para inspeccionar filas o descargar listados.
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
                      <th className="py-2 px-2">Municipio · Lugar Poblado</th>
                      <th className="py-2 px-2">Exposición (EPSG:32616)</th>
                      <th className="py-2 px-2">Estrato T0</th>
                      <th className="py-2 px-2 text-right">Personas / Bono</th>
                      <th className="py-2 px-2 text-right">LPA-V</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {data.lpav_page.rows.map((h) => {
                      const isExp = expandedHogarId === h.hogar_id;
                      const members = membersByHogar[h.hogar_id] || [];
                      return (
                        <React.Fragment key={h.hogar_id}>
                          <tr onClick={() => toggleExpandHogar(h.hogar_id)} className="cursor-pointer hover:bg-slate-800/50">
                            <td className="py-2 px-2 font-mono font-bold text-sky-400">{isExp ? "▾" : "▸"} {h.hogar_id}</td>
                            <td className="py-2 px-2">
                              <div className="font-bold">{h.titular_visible}</div>
                              <div className="font-mono text-[11px] text-slate-400">{h.cui_visible}</div>
                            </td>
                            <td className="py-2 px-2">
                              <div className="font-semibold">{h.municipio} · {h.ig6_lugar_poblado} [{h.ig6_cod_poblado}]</div>
                              <div className="text-[11px] text-slate-400">
                                {h.fuera_censo_m > 0 ? <span className="text-amber-400 font-semibold">⚠ Limítrofe (+{h.fuera_censo_m}m fuera censo)</span> : `RAI Viv: ${h.rai_vivienda_demo} pts [Demo]`}
                              </div>
                            </td>
                            <td className="py-2 px-2">
                              <span className={`px-2 py-0.5 rounded font-bold text-[11px] ${
                                h.severidad_dominante === "ALTA" ? "bg-rose-500/20 text-rose-300" : h.severidad_dominante === "MEDIA" ? "bg-orange-500/20 text-orange-300" : "bg-blue-500/20 text-blue-300"
                              }`}>
                                {h.severidad_dominante}
                              </span>
                              <span className="ml-1 font-mono text-[11px]">{h.zona_efectiva}</span>
                              <div className="text-[10px] text-slate-400">{h.amenazas.join(" + ")}</div>
                            </td>
                            <td className="py-2 px-2 font-semibold">{h.estrato_base}</td>
                            <td className="py-2 px-2 text-right font-mono">
                              <div>{h.personas_reales} pers · {h.menores_hogar} men.</div>
                              <div className="text-[11px] text-slate-400">Bono MAX={h.tiene_bono_social} (SUM={h.personas_con_bono})</div>
                            </td>
                            <td className="py-2 px-2 text-right font-mono font-black text-sm">{h.lpav.toFixed(1)}</td>
                          </tr>
                          {isExp && (
                            <tr className="bg-slate-900/60">
                              <td colSpan={7} className="p-3">
                                <div className="text-[11px] font-bold text-sky-400 mb-1.5">
                                  👨‍👩‍👧 Integrantes en <code>public.rsh_personas</code> (<code>hogar_id = {h.hogar_id}</code> · Doble Candado Ley PINA):
                                </div>
                                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                                  {members.map((m) => (
                                    <div key={m.id} className="p-2 rounded border border-slate-800 bg-slate-950/50 text-[11px]">
                                      <div className="font-bold">{m.nombre_visible}</div>
                                      <div className="font-mono text-slate-400">
                                        personas_id={m.personas_id} · CUI: {m.cui_visible} · Bono: {m.bono_social}
                                      </div>
                                    </div>
                                  ))}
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
                <span>Paginación Server-Side · Página {data.lpav_page.page} de {data.lpav_page.total_pages} ({data.lpav_page.total_rows.toLocaleString()} hogares únicos)</span>
                <div className="flex gap-1.5">
                  <button type="button" onClick={() => store.setPage(data.lpav_page.page - 1)} className="px-2.5 py-1 rounded border border-slate-700 font-bold">◀ Anterior</button>
                  <button type="button" onClick={() => store.setPage(data.lpav_page.page + 1)} className="px-2.5 py-1 rounded border border-slate-700 font-bold">Siguiente ▶</button>
                </div>
              </div>
            </>
          )}
        </section>
      )}

      {/* Modal Vista Previa Dinámica "Mi Comunidad Vista por el MERC" (P1) */}
      {miComunidadOpen && (
        <CommunityPreviewModal
          selectedKey={selectedPobKey}
          pobladosList={data?.poblados_drilldown || []}
          onSelectKey={(key) => setSelectedPobKey(key)}
          onExport={(fmt) => handleExport(fmt, "MI_COMUNIDAD")}
          onClose={() => setMiComunidadOpen(false)}
        />
      )}

      {/* Modal Fichas por Zona ST_Union + Traslape */}
      {fichasZonaOpen && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
          <div className="merc-panel w-full max-w-3xl max-h-[85vh] overflow-y-auto p-4 space-y-3 text-xs">
            <div className="flex items-center justify-between border-b border-slate-800 pb-2">
              <h3 className="font-bold text-sm">📑 Consolidación ST_Union: Fichas por Zona + Ficha Especial Traslape</h3>
              <button type="button" onClick={() => setFichasZonaOpen(false)} className="px-2 py-1 rounded border border-slate-700 font-bold">✕</button>
            </div>
            <div className="flex justify-end gap-1.5">
              <button type="button" onClick={() => handleExport("pdf", "FICHAS_ZONA")} className="px-3 py-1.5 rounded font-bold bg-sky-500 text-slate-950">📄 Descargar PDF</button>
              <button type="button" onClick={() => handleExport("jpg", "FICHAS_ZONA")} className="px-3 py-1.5 rounded border border-slate-700 font-bold">🖼️ JPG 300DPI</button>
            </div>
            {fichasZonaData && (
              <div className="space-y-2.5">
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                  {(fichasZonaData.fichas_zona || []).map((z: any, idx: number) => (
                    <div key={idx} className="p-2.5 rounded border border-slate-800 bg-slate-900/50">
                      <div className="flex justify-between font-bold">
                        <span>{z.municipio} [{z.cod_mun}] · {z.tipo_amenaza}</span>
                        <span>{z.nivel_severidad}</span>
                      </div>
                      <div className="font-mono text-slate-300 mt-1">{z.hogares} hog · {z.personas} pers · {z.area_ha} ha</div>
                    </div>
                  ))}
                </div>
                <div className="p-3 rounded-xl border-2 border-rose-500/60 bg-rose-500/10">
                  <div className="font-extrabold text-rose-300">⚡ Ficha Especial de Traslape Multi-Amenaza (≥ 2 amenazas)</div>
                  <div className="font-mono mt-1">
                    {fichasZonaData.ficha_especial_traslape?.hogares_traslape || 0} hogares únicos ({fichasZonaData.ficha_especial_traslape?.personas_traslape || 0} personas)
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
