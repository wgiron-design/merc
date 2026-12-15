import React, { useEffect, useState } from "react";
import { apiDownload, apiFetch } from "../api/client";
import { getActiveBuffersPayload, useMercStore } from "../store/useMercStore";
import type {
  AggOp,
  EscudoAnalysisResponse,
  EscudoBatchState,
  EscudoOutputKind,
  EscudoTriggerItem,
  HazardFilter,
  OllamaHealthStatus,
  StratumBasis,
} from "../types/merc";
import { BufferSmartControl } from "./BufferSmartControl";
import { CommunityPreviewModal } from "./CommunityPreviewModal";
import { MercLoader, MercSpinner } from "./MercLoader";
import { RadarChart } from "./RadarChart";
import { RadarMap } from "./RadarMap";

export const EscudoWorkspace: React.FC = () => {
  const store = useMercStore();
  const [data, setData] = useState<EscudoAnalysisResponse | null>(null);
  const [loading, setLoading] = useState(false);

  // Editable Technical Triggers (INSIVUMEH/CONRED)
  const [triggersCatalog, setTriggersCatalog] = useState<EscudoTriggerItem[]>([]);
  const [trigSource, setTrigSource] = useState<"INSIVUMEH" | "CONRED" | "INSIVUMEH + CONRED">("INSIVUMEH + CONRED");
  const [trigNombre, setTrigNombre] = useState("Multi-Amenaza Convergente Polochic / Corredor Seco");
  const [trigRegla, setTrigRegla] = useState("");
  const [trigVentanaVal, setTrigVentanaVal] = useState<number>(48);
  const [trigVentanaUni, setTrigVentanaUni] = useState<"horas" | "días">("horas");
  const [savingTrigger, setSavingTrigger] = useState(false);

  // Acta Digital & Batch Lifecycle
  const [firmanteMides, setFirmanteMides] = useState("Dirección de Asistencia Social · MIDES");
  const [firmanteMaga, setFirmanteMaga] = useState("VISAN / Respuesta Agropecuaria · MAGA");
  const [firmanteConred, setFirmanteConred] = useState("Dirección de Respuesta · SE-CONRED");
  const [observacionesActa, setObservacionesActa] = useState("");
  const [savingBatch, setSavingBatch] = useState(false);

  // Ollama local connector (500ms healthcheck; hidden card if offline)
  const [ollamaHealth, setOllamaHealth] = useState<OllamaHealthStatus | null>(null);
  const [ollamaText, setOllamaText] = useState<string>("");
  const [ollamaLoading, setOllamaLoading] = useState(false);

  // Community preview & member drilldown
  const [miComunidadOpen, setMiComunidadOpen] = useState(false);
  const [selectedPobKey, setSelectedPobKey] = useState<string>("");
  const [expandedHogarId, setExpandedHogarId] = useState<number | null>(null);
  const [membersByHogar, setMembersByHogar] = useState<Record<number, any[]>>({});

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
    mz_factor: store.mzFactor,
    poblado_filter: store.pobladoFilter,
    sev_filter: store.sevFilter,
    zone_filter: store.zoneFilter,
    agg_op: store.aggOp,
    fuente_trigger: trigSource,
    regla_trigger: trigRegla || null,
    ventana_valor: trigVentanaVal,
    ventana_unidad: trigVentanaUni,
    umbral_lpav_min: store.escudoUmbralLpavMin,
    ethical_weights: store.ethicalWeights,
    acumulable: store.escudoAcumulable,
    modo_presupuesto: store.escudoBudgetMode,
    techo_presupuesto_q: store.escudoTechoQ,
    enable_mides: store.escudoEnabledProgs.mides,
    enable_maga: store.escudoEnabledProgs.maga,
    enable_conred: store.escudoEnabledProgs.conred,
    monto_mides_q: store.escudoMontos.mides,
    monto_maga_q: store.escudoMontos.maga,
    monto_conred_q: store.escudoMontos.conred,
    cupo_mides: store.escudoCupos.mides,
    cupo_maga: store.escudoCupos.maga,
    cupo_conred: store.escudoCupos.conred,
    na_filter: store.escudoNaFilter,
    view_source: store.escudoViewSource,
    page: store.page,
    page_size: 8,
  });

  // Load trigger catalog + check 500ms Ollama health on mount/token
  useEffect(() => {
    if (!store.token) return;
    apiFetch<{ triggers: EscudoTriggerItem[] }>("/api/escudo/triggers")
      .then((res) => {
        setTriggersCatalog(res.triggers);
        const match = res.triggers.find((t) => t.tipo_amenaza === store.hazardFilter) || res.triggers[0];
        if (match) {
          setTrigNombre(match.nombre_escenario);
          setTrigSource(match.fuente_oficial);
          setTrigRegla(match.regla_umbral);
          setTrigVentanaVal(match.ventana_valor);
          setTrigVentanaUni(match.ventana_unidad);
        }
      })
      .catch(() => {});

    apiFetch<OllamaHealthStatus>("/api/escudo/ollama-health")
      .then((h) => setOllamaHealth(h))
      .catch(() => setOllamaHealth({ online: false, hide_card: true, model: "llama3.2:latest", model_available: false, latency_ms: 500 }));
  }, [store.token]);

  // Sync trigger defaults when hazardFilter changes
  useEffect(() => {
    const match = triggersCatalog.find((t) => t.tipo_amenaza === store.hazardFilter);
    if (match) {
      setTrigNombre(match.nombre_escenario);
      setTrigSource(match.fuente_oficial);
      setTrigRegla(match.regla_umbral);
      setTrigVentanaVal(match.ventana_valor);
      setTrigVentanaUni(match.ventana_unidad);
      store.setEscudoUmbralLpavMin(match.umbral_lpav_min);
    }
  }, [store.hazardFilter, triggersCatalog.length]);

  // Main analysis fetch
  useEffect(() => {
    if (!store.token) return;
    let cancelled = false;
    setLoading(true);
    apiFetch<EscudoAnalysisResponse>("/api/escudo/analyze", {
      method: "POST",
      body: JSON.stringify(buildPayload()),
    })
      .then((res) => {
        if (cancelled) return;
        setData(res);
        setLoading(false);
        const av = res.activacion_vigente;
        if (av?.acta_firmas) {
          setFirmanteMides(av.acta_firmas.firmante_mides || "Dirección de Asistencia Social · MIDES");
          setFirmanteMaga(av.acta_firmas.firmante_maga || "VISAN / Respuesta Agropecuaria · MAGA");
          setFirmanteConred(av.acta_firmas.firmante_conred || "Dirección de Respuesta · SE-CONRED");
          if (av.acta_firmas.observaciones_acta) setObservacionesActa(av.acta_firmas.observaciones_acta);
        }
        if (av?.narrativa_ia_texto && !ollamaText) {
          setOllamaText(av.narrativa_ia_texto);
        }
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
    store.ethicalWeights,
    store.escudoBudgetMode,
    store.escudoAcumulable,
    store.escudoTechoQ,
    store.escudoCupos,
    store.escudoMontos,
    store.escudoEnabledProgs,
    store.escudoUmbralLpavMin,
    store.escudoNaFilter,
    store.escudoViewSource,
    store.page,
    store.user?.rol,
    store.user?.pii_unlocked,
    store.refreshCounter,
  ]);

  const applyPreset = (preset: "SEQUIA_COMAPA" | "INUND_POLOCHIC" | "CIC_DISIPADO" | "SIS_SUBITO") => {
    if (preset === "SEQUIA_COMAPA") {
      store.setEventoId("EVT-2026-SEQ-04");
      store.setCodMuns(["2211"]);
      store.setHazardFilter("SEQUIA");
      store.setBuffer(1, "km");
      store.showToast("🌾 Preset Sequía Comapa [2211] aplicado (ventana 15 días · Corredor Seco).", "ok");
    } else if (preset === "INUND_POLOCHIC") {
      store.setEventoId("EVT-2026-POL-01");
      store.setCodMuns(["1607", "1909"]);
      store.setHazardFilter("INUNDACION");
      store.setBuffer(1, "km");
      store.showToast("🌊 Preset Inundación Polochic [1607+1909] aplicado (ventana 48 horas).", "ok");
    } else if (preset === "CIC_DISIPADO") {
      store.setEventoId("EVT-2026-CIC-03");
      store.setCodMuns(["1607", "1909"]);
      store.setHazardFilter("ALL");
      store.showToast("🌀 Evento EVT-2026-CIC-03 (CANCELADO_SIN_IMPACTO) cargado.", "ok");
    } else {
      store.setEventoId("EVT-2026-SIS-02");
      store.setCodMuns(["1607", "1909", "2211"]);
      store.setHazardFilter("ALL");
      store.showToast("⚡ Evento súbito EVT-2026-SIS-02 (SIN_ESCUDO previo) cargado.", "warn");
    }
  };

  const handleSaveTrigger = async () => {
    setSavingTrigger(true);
    try {
      const res = await apiFetch<{ trigger: EscudoTriggerItem }>(`/api/escudo/triggers/${store.hazardFilter}`, {
        method: "PUT",
        body: JSON.stringify({
          nombre_escenario: trigNombre,
          fuente_oficial: trigSource,
          regla_umbral: trigRegla || "Regla técnica convergente",
          ventana_valor: trigVentanaVal,
          ventana_unidad: trigVentanaUni,
          umbral_lpav_min: store.escudoUmbralLpavMin,
        }),
      });
      setTriggersCatalog((prev) =>
        prev.map((t) => (t.tipo_amenaza === res.trigger.tipo_amenaza ? res.trigger : t))
      );
      store.bumpRefresh();
      store.showToast(`💾 Trigger ${res.trigger.tipo_amenaza} (${res.trigger.ventana_valor} ${res.trigger.ventana_unidad}) guardado en PostgreSQL.`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    } finally {
      setSavingTrigger(false);
    }
  };

  const handleSaveBatchState = async (estadoLote: EscudoBatchState, bloquearListado: boolean) => {
    setSavingBatch(true);
    try {
      const res = await apiFetch<{
        activacion_id: string;
        estado_lote: string;
        listado_bloqueado: boolean;
        folio_hash_bloqueo?: string;
        hogares_sincronizados_bd: number;
      }>("/api/escudo/batch-state", {
        method: "POST",
        body: JSON.stringify({
          analysis: buildPayload(),
          estado_lote: estadoLote,
          bloquear_listado: bloquearListado,
          acta_firmas: {
            firmante_mides: firmanteMides,
            firmante_maga: firmanteMaga,
            firmante_conred: firmanteConred,
            observaciones_acta: observacionesActa,
          },
          narrativa_ia_texto: ollamaText || null,
        }),
      });
      store.bumpRefresh();
      store.showToast(
        `✅ Lote ${res.activacion_id} guardado (${res.estado_lote}, ${res.hogares_sincronizados_bd} hogares sincronizados hacia BRÚJULA${res.listado_bloqueado ? " · LISTADO NA BLOQUEADO" : ""}).`,
        "ok"
      );
    } catch (err: any) {
      store.showToast(err.message, "error");
    } finally {
      setSavingBatch(false);
    }
  };

  const handleUnlockListado = async () => {
    const motivo = window.prompt(
      `Desbloquear Nómina Anticipatoria (NA) de ${store.eventoId} (solo Admin · queda auditado). Ingrese motivo:`,
      "Ajuste técnico autorizado por mesa MIDES-MAGA-CONRED"
    );
    if (!motivo || motivo.trim().length < 5) return;
    try {
      await apiFetch("/api/escudo/unlock-listado", {
        method: "POST",
        body: JSON.stringify({ evento_id: store.eventoId, motivo: motivo.trim() }),
      });
      store.setEscudoViewSource("SIMULACION_VIVA");
      store.bumpRefresh();
      store.showToast("🔓 Listado NA desbloqueado por Admin y auditado en bitácora APPEND-ONLY.", "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleOllamaInterpret = async () => {
    setOllamaLoading(true);
    try {
      const res = await apiFetch<{ narrativa_ia_texto: string; latency_ms: number; zero_pii_verified: boolean }>(
        "/api/escudo/ollama-interpret",
        {
          method: "POST",
          body: JSON.stringify({ analysis: buildPayload(), persist_in_activation: true }),
        }
      );
      setOllamaText(res.narrativa_ia_texto);
      store.showToast(`✨ Interpretación IA Ollama generada en ${res.latency_ms} ms (Cero PII verificado).`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    } finally {
      setOllamaLoading(false);
    }
  };

  const toggleExpandHogar = async (hogarId: number) => {
    if (expandedHogarId === hogarId) {
      setExpandedHogarId(null);
      return;
    }
    setExpandedHogarId(hogarId);
    try {
      const res = await apiFetch<{ members: any[] }>(`/api/escudo/household/${hogarId}/members`);
      setMembersByHogar((prev) => ({ ...prev, [hogarId]: res.members }));
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleExport = async (
    fmt: "pdf" | "jpg" | "xlsx" | "csv" | "gpkg" | "boleta-edan-xlsx" | "boleta-edan-csv",
    overrideKind?: EscudoOutputKind
  ) => {
    const kind = overrideKind || store.escudoOutputTab;
    const prefixMap: Record<EscudoOutputKind, string> = {
      BOLETIN_ACTA_MERC_PSA: `MERC_ESCUDO_Boletin_Acta_MERC_PSA_${store.eventoId}`,
      NOMINA_ANTICIPATORIA_NA: `MERC_ESCUDO_Nomina_Anticipatoria_NA_${store.eventoId}`,
    };
    const fname =
      fmt === "boleta-edan-xlsx"
        ? `MERC_ESCUDO_Boleta_PreCargada_EDAN.xlsx`
        : fmt === "boleta-edan-csv"
        ? `MERC_ESCUDO_Boleta_PreCargada_EDAN.csv`
        : `${prefixMap[kind]}${fmt === "jpg" ? "_300DPI.jpg" : fmt === "gpkg" ? "_EPSG32616.gpkg" : `.${fmt}`}`;

    try {
      await apiDownload(`/api/escudo/export/${fmt}`, fname, {
        method: "POST",
        body: JSON.stringify({
          analysis: buildPayload(),
          output_kind: kind,
          acta_firmas: {
            firmante_mides: firmanteMides,
            firmante_maga: firmanteMaga,
            firmante_conred: firmanteConred,
            observaciones_acta: observacionesActa,
          },
          narrativa_ia_texto: ollamaText || null,
        }),
      });
      store.showToast(`✅ Exportado ${fname} con Sello Forense y Acta Digital.`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const evt = data?.evento;
  const av = data?.activacion_vigente;
  const mk = data?.mirror_radar?.kpis;
  const fin = data?.asignacion_resumen;
  const et = data?.priorizacion_etica?.resumen;
  const sh = data?.mirror_radar?.shelters_and_routing;

  const mapColCls =
    store.viewMode === "map" ? "lg:col-span-12" : store.viewMode === "dashboard" ? "hidden" : "lg:col-span-5";
  const dashColCls =
    store.viewMode === "dashboard" ? "lg:col-span-12" : store.viewMode === "map" ? "hidden" : "lg:col-span-7";

  return (
    <div className="space-y-3 text-xs">
      {/* Cinta Operativa Fase 2 ESCUDO (Ámbar solo como identidad de fase) */}
      <section className="merc-panel p-3 space-y-2.5 border-l-4 border-l-amber-500">
        <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="px-2.5 py-1 rounded-full font-black bg-amber-500 text-slate-950">
              🛡️ FASE 2 · ESCUDO (T-0 · Acción Anticipatoria · P2)
            </span>
            {evt && (
              <span className="px-2 py-1 rounded-lg border border-slate-700 font-semibold">
                Corte RADAR Convergente: <b className="font-mono text-amber-400">{evt.corte_id}</b>
              </span>
            )}
            {av?.listado_bloqueado ? (
              <span className="px-2.5 py-1 rounded-full bg-emerald-500/20 border border-emerald-500/60 text-emerald-300 font-black">
                🔒 LISTADO NA BLOQUEADO · {av.folio_hash_bloqueo}
              </span>
            ) : (
              <span className="px-2 py-1 rounded-full bg-slate-800 border border-slate-600 text-slate-200 font-bold">
                Estado Lote: {av?.estado_lote || "SIMULACIÓN"}
              </span>
            )}
            {av?.sin_escudo_subito && (
              <span className="px-2.5 py-1 rounded-full bg-rose-500/20 border border-rose-500/60 text-rose-200 font-bold">
                ⚡ Evento Súbito SIN_ESCUDO (puede simular o activar lote anticipatorio)
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <button type="button" onClick={() => applyPreset("SEQUIA_COMAPA")} className="px-2 py-1 rounded-lg border border-slate-700 hover:border-amber-400 font-bold">
              🌾 Sequía Comapa (15 días)
            </button>
            <button type="button" onClick={() => applyPreset("INUND_POLOCHIC")} className="px-2 py-1 rounded-lg border border-slate-700 hover:border-amber-400 font-bold">
              🌊 Polochic (48 horas)
            </button>
            <button type="button" onClick={() => applyPreset("CIC_DISIPADO")} className="px-2 py-1 rounded-lg border border-slate-700 hover:border-amber-400 font-bold">
              🌀 Ciclón Disipado
            </button>
            <button type="button" onClick={() => applyPreset("SIS_SUBITO")} className="px-2 py-1 rounded-lg border border-slate-700 hover:border-amber-400 font-bold">
              ⚡ Súbito Sin Escudo
            </button>
          </div>
        </div>

        {/* Triggers Técnicos Editables (INSIVUMEH/CONRED) + Acciones Ciclo de Lote */}
        <div className="pt-2 border-t border-slate-800 grid grid-cols-1 xl:grid-cols-12 gap-2 items-end">
          <div className="xl:col-span-2">
            <label className="block text-[10px] font-bold text-slate-400 uppercase mb-1">Amenaza Trigger</label>
            <select
              value={store.hazardFilter}
              onChange={(e) => store.setHazardFilter(e.target.value as HazardFilter)}
              className="w-full px-2 py-1.5 rounded-lg border border-slate-700 bg-slate-900/70 font-semibold"
            >
              <option value="ALL">ALL · Multi-Amenaza</option>
              <option value="SEQUIA">SEQUIA · Corredor Seco</option>
              <option value="INUNDACION">INUNDACION · Polochic</option>
              <option value="DESLIZAMIENTO">DESLIZAMIENTO</option>
              <option value="SISMO">SISMO</option>
            </select>
          </div>
          <div className="xl:col-span-2">
            <label className="block text-[10px] font-bold text-slate-400 uppercase mb-1">Fuente Oficial</label>
            <select
              value={trigSource}
              onChange={(e) => setTrigSource(e.target.value as any)}
              className="w-full px-2 py-1.5 rounded-lg border border-slate-700 bg-slate-900/70 font-semibold"
            >
              <option value="INSIVUMEH + CONRED">INSIVUMEH + CONRED</option>
              <option value="INSIVUMEH">INSIVUMEH</option>
              <option value="CONRED">CONRED</option>
            </select>
          </div>
          <div className="xl:col-span-3">
            <label className="block text-[10px] font-bold text-slate-400 uppercase mb-1">Umbral Técnico Editable</label>
            <input
              type="text"
              value={trigRegla}
              onChange={(e) => setTrigRegla(e.target.value)}
              className="w-full px-2 py-1.5 rounded-lg border border-slate-700 bg-slate-900/70 font-semibold"
            />
          </div>
          <div className="xl:col-span-2 flex gap-1">
            <div className="w-20">
              <label className="block text-[10px] font-bold text-slate-400 uppercase mb-1">Ventana</label>
              <input
                type="number"
                min={1}
                max={365}
                value={trigVentanaVal}
                onChange={(e) => setTrigVentanaVal(Math.max(1, Number(e.target.value) || 1))}
                className="w-full px-2 py-1.5 rounded-lg border border-slate-700 bg-slate-900/70 font-mono font-bold"
              />
            </div>
            <div className="flex-1">
              <label className="block text-[10px] font-bold text-slate-400 uppercase mb-1">Unidad</label>
              <select
                value={trigVentanaUni}
                onChange={(e) => setTrigVentanaUni(e.target.value as "horas" | "días")}
                className="w-full px-2 py-1.5 rounded-lg border border-slate-700 bg-slate-900/70 font-semibold"
              >
                <option value="horas">horas</option>
                <option value="días">días</option>
              </select>
            </div>
          </div>
          <div className="xl:col-span-1">
            <label className="block text-[10px] font-bold text-slate-400 uppercase mb-1">LPA-V ≥</label>
            <input
              type="number"
              min={0}
              max={100}
              value={store.escudoUmbralLpavMin}
              onChange={(e) => store.setEscudoUmbralLpavMin(Math.max(0, Math.min(100, Number(e.target.value) || 0)))}
              className="w-full px-2 py-1.5 rounded-lg border border-slate-700 bg-slate-900/70 font-mono font-bold"
            />
          </div>
          <div className="xl:col-span-2 flex gap-1">
            <button
              type="button"
              disabled={savingTrigger}
              onClick={handleSaveTrigger}
              className="flex-1 px-2 py-1.5 rounded-lg bg-amber-500 text-slate-950 font-black hover:opacity-90 disabled:opacity-50"
            >
              💾 Trigger
            </button>
          </div>
        </div>

        {/* Acciones de Estado de Lote + Sincronización Viva hacia BRÚJULA */}
        <div className="pt-2 border-t border-slate-800 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <BufferSmartControl />
            <button
              type="button"
              disabled={savingBatch || Boolean(av?.listado_bloqueado)}
              onClick={() => handleSaveBatchState("EN_TRAMITE", false)}
              className="px-2.5 py-1.5 rounded-lg border border-sky-500/60 bg-sky-500/15 font-bold hover:opacity-90 disabled:opacity-40"
            >
              ⏳ Guardar EN_TRAMITE
            </button>
            <button
              type="button"
              disabled={savingBatch || Boolean(av?.listado_bloqueado)}
              onClick={() => handleSaveBatchState("DESEMBOLSADO", true)}
              className="px-2.5 py-1.5 rounded-lg bg-emerald-600 text-white font-black hover:opacity-90 disabled:opacity-40"
            >
              🔒 DESEMBOLSADO (Bloquear Listado NA)
            </button>
            <button
              type="button"
              disabled={savingBatch || Boolean(av?.listado_bloqueado)}
              onClick={() => handleSaveBatchState("CANCELADO_SIN_IMPACTO", false)}
              className="px-2.5 py-1.5 rounded-lg border border-rose-500/60 bg-rose-500/15 font-bold hover:opacity-90 disabled:opacity-40"
            >
              ✕ CANCELADO_SIN_IMPACTO
            </button>
            {av?.listado_bloqueado && store.user?.rol === "admin" && (
              <button
                type="button"
                onClick={handleUnlockListado}
                className="px-2.5 py-1.5 rounded-lg border border-amber-400 bg-amber-500/20 text-amber-200 font-black hover:opacity-90"
              >
                🔓 Desbloquear Listado (Admin)
              </button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <button type="button" onClick={() => handleExport("boleta-edan-xlsx")} className="px-2.5 py-1 rounded-lg border border-emerald-500/60 font-bold">
              📋 Boleta EDAN Pre-Cargada (.xlsx)
            </button>
            <button type="button" onClick={() => handleExport("boleta-edan-csv")} className="px-2.5 py-1 rounded-lg border border-emerald-500/60 font-bold">
              📋 Boleta (.csv)
            </button>
          </div>
        </div>
      </section>

      {/* Grid Principal: 1 WebGL RadarMap + Dashboard Espejo & ESCUDO P2 */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 items-start">
        <div className={`${mapColCls} merc-panel overflow-hidden`}>
          <div className="px-3 py-2 border-b border-slate-800 flex items-center justify-between">
            <span className="font-extrabold">🗺️ Visor Geoespacial Espejo RADAR (1 Instancia WebGL)</span>
            <span className="text-[11px] text-amber-400 font-bold">
              {loading ? (
                <span className="inline-flex items-center gap-1.5">
                  <MercSpinner size="xs" phase="ESCUDO" /> Recalculando...
                </span>
              ) : (
                `${mk?.hogares_unicos?.toLocaleString() ?? 0} hog. expuestos`
              )}
            </span>
          </div>
          <RadarMap />
        </div>

        <div className={`${dashColCls} space-y-3 relative`}>
          {loading && !data && (
            <MercLoader
              variant="panel"
              phase="ESCUDO"
              title="Fase 02 · ESCUDO (T-0)"
              label="Simulando asignación ética LPA-V, techos presupuestarios y padrón..."
            />
          )}
          {loading && Boolean(data) && (
            <MercLoader
              variant="overlay"
              phase="ESCUDO"
              title="Actualizando ESCUDO"
              label="Recalculando simulación presupuestaria y elegibilidad..."
            />
          )}
          {/* 1. Dashboard Espejo de RADAR (KPIs + Cultivos + Albergues/Rutas) */}
          <section className="merc-panel p-3 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-black text-sm">📡 Dashboard Espejo de RADAR (Convergencia T-1 → T-0)</h3>
              <select
                value={store.stratumBasis}
                onChange={(e) => store.setStratumBasis(e.target.value as StratumBasis)}
                className="px-2 py-1 rounded-lg border border-slate-700 bg-slate-900/70 font-semibold"
              >
                <option value="pmt_clas">Estrato t0: PMT Oficial</option>
                <option value="nbi_clas">Estrato t0: NBI</option>
                <option value="ipm_mix">Estrato t0: IPM Mixto</option>
              </select>
            </div>

            {mk && (
              <div className="grid grid-cols-2 md:grid-cols-5 gap-2">
                <div className="merc-card p-2.5">
                  <div className="text-[10px] font-bold text-slate-400">Hogares Únicos</div>
                  <div className="text-lg font-black text-sky-400">{mk.hogares_unicos.toLocaleString()}</div>
                  <div className="text-[10px] text-slate-400">
                    Núcleo {mk.nucleo_hogares.toLocaleString()} · Buf {mk.buffer_hogares.toLocaleString()}
                  </div>
                </div>
                <div className="merc-card p-2.5">
                  <div className="text-[10px] font-bold text-slate-400">Personas (rsh_personas)</div>
                  <div className="text-lg font-black text-emerald-400">{mk.personas_unicas.toLocaleString()}</div>
                  <div className="text-[10px] text-slate-400">LPA-V Prom: {mk.lpav_promedio}</div>
                </div>
                <div className="merc-card p-2.5">
                  <div className="text-[10px] font-bold text-slate-400">Traslape Multi-Amenaza</div>
                  <div className="text-lg font-black text-rose-400">{mk.traslape_hogares.toLocaleString()}</div>
                  <div className="text-[10px] text-slate-400">{mk.traslape_personas.toLocaleString()} personas</div>
                </div>
                <div className="merc-card p-2.5">
                  <div className="text-[10px] font-bold text-slate-400">Cultivos [Dato Demo]</div>
                  <div className="text-lg font-black text-emerald-300">{mk.cultivos_ha} ha</div>
                  <div className="text-[10px] text-slate-400">{mk.cultivos_mz} mz ({mk.cultivos_pct_ambito}%)</div>
                </div>
                <div className="merc-card p-2.5">
                  <div className="text-[10px] font-bold text-slate-400">Albergues Esfera</div>
                  <div className="text-lg font-black text-teal-400">{mk.capacidad_esfera_apta.toLocaleString()}</div>
                  <div className="text-[10px] text-rose-300">
                    Déficit: {mk.deficit_albergues.toLocaleString()} · Aisladas: {mk.comunidades_aisladas_count}
                  </div>
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-12 gap-2.5 items-center">
              <div className="md:col-span-6">
                {data?.mirror_radar?.exclusive_hazard_partition && (
                  <RadarChart partition={data.mirror_radar.exclusive_hazard_partition} theme={store.theme} />
                )}
              </div>
              <div className="md:col-span-6 space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="font-bold text-slate-300">Comunidades Espejo (ig6_cod_poblado)</span>
                  <button
                    type="button"
                    onClick={() => {
                      const first = data?.mirror_radar?.poblados_drilldown?.[0]?.composite_key;
                      if (first) {
                        setSelectedPobKey(store.pobladoFilter || first);
                        setMiComunidadOpen(true);
                      }
                    }}
                    className="px-2 py-0.5 rounded-lg bg-sky-500/20 border border-sky-500/50 text-sky-300 font-bold"
                  >
                    🏘️ Mi Comunidad + pgRouting
                  </button>
                </div>
                <div className="max-h-32 overflow-y-auto space-y-1 pr-1">
                  {(data?.mirror_radar?.poblados_drilldown || []).slice(0, 6).map((p) => (
                    <div key={p.composite_key} className="flex items-center justify-between px-2 py-1 rounded border border-slate-800 bg-slate-900/40">
                      <span className="truncate font-semibold">
                        {p.municipio} · {p.ig6_lugar_poblado} <span className="text-slate-500 font-mono">[{p.ig6_cod_poblado}]</span>
                      </span>
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedPobKey(p.composite_key);
                          setMiComunidadOpen(true);
                        }}
                        className="ml-2 text-sky-400 font-bold shrink-0 hover:underline"
                      >
                        {p.hogares} hog.
                      </button>
                    </div>
                  ))}
                </div>
                {sh && (
                  <div className="text-[11px] text-slate-400">
                    🏥 Red médica ámbito: <b>{sh.resumen.red_medica_count}</b> sedes · Planteles aptos: <b>{sh.resumen.planteles_aptos}</b> ({sh.resumen.planteles_en_riesgo} en riesgo)
                  </div>
                )}
              </div>
            </div>
          </section>

          {/* 2. Priorización Ética Editable */}
          <section className="merc-panel p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-black text-sm">⚖️ Priorización Ética Convergente (0–100 pts)</h3>
              {et && (
                <div className="flex flex-wrap gap-1.5 text-[11px]">
                  <span className="px-2 py-0.5 rounded-full bg-rose-500/20 text-rose-200 font-bold">Pobr. Extrema: {et.hogares_pobreza_extrema.toLocaleString()}</span>
                  <span className="px-2 py-0.5 rounded-full bg-amber-500/20 text-amber-200 font-bold">Niñez (Ley PINA): {et.hogares_con_ninez.toLocaleString()}</span>
                  <span className="px-2 py-0.5 rounded-full bg-fuchsia-500/20 text-fuchsia-200 font-bold">Jef. Femenina [Demo]: {et.hogares_jefatura_femenina.toLocaleString()}</span>
                  <span className="px-2 py-0.5 rounded-full bg-violet-500/20 text-violet-200 font-bold">Discapacidad [Demo]: {et.hogares_con_discapacidad.toLocaleString()}</span>
                </div>
              )}
            </div>

            <div className="grid grid-cols-2 md:grid-cols-5 gap-2">
              {(
                [
                  { k: "peso_lpav", lbl: "LPA-V Congelada" },
                  { k: "peso_pobreza_extrema", lbl: "Pobreza Extrema" },
                  { k: "peso_ninez", lbl: "Niñez / Sin Adulto" },
                  { k: "peso_jefatura_femenina", lbl: "Jef. Femenina [Demo]" },
                  { k: "peso_discapacidad", lbl: "Discapacidad [Demo]" },
                ] as const
              ).map((item) => (
                <div key={item.k} className="merc-card p-2">
                  <div className="flex justify-between text-[10px] font-bold mb-1">
                    <span className="truncate">{item.lbl}</span>
                    <span className="text-amber-400 font-mono">
                      {data?.priorizacion_etica?.pesos_normalizados_pct?.[item.k.replace("peso_", "")] ?? store.ethicalWeights[item.k]}%
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    value={store.ethicalWeights[item.k]}
                    onChange={(e) => store.setEthicalWeights({ [item.k]: Number(e.target.value) })}
                    className="w-full accent-amber-500"
                  />
                </div>
              ))}
            </div>
          </section>

          {/* 3. Asignación Acumulable MIDES + MAGA + CONRED & Brecha Presupuestaria */}
          <section className="merc-panel p-3 space-y-2.5">
            <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-2">
              <h3 className="font-black text-sm">💰 Asignación Acumulable MIDES + MAGA + CONRED y Cálculo de Brecha</h3>
              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex items-center gap-1.5 font-bold cursor-pointer">
                  <input
                    type="checkbox"
                    checked={store.escudoAcumulable}
                    onChange={(e) => store.setEscudoAcumulable(e.target.checked)}
                    className="accent-amber-500"
                  />
                  Acumulable en 1 hogar
                </label>
                <div className="inline-flex rounded-lg border border-slate-700 overflow-hidden">
                  <button
                    type="button"
                    onClick={() => store.setEscudoBudgetMode("DEMANDA_TOTAL")}
                    className={`px-2 py-1 font-bold ${store.escudoBudgetMode === "DEMANDA_TOTAL" ? "bg-emerald-600 text-white" : "text-slate-300"}`}
                  >
                    Demanda Total (100%)
                  </button>
                  <button
                    type="button"
                    onClick={() => store.setEscudoBudgetMode("TECHO_CUPOS_Q")}
                    className={`px-2 py-1 font-bold ${store.escudoBudgetMode === "TECHO_CUPOS_Q" ? "bg-amber-500 text-slate-950" : "text-slate-300"}`}
                  >
                    Techo de Cupos / Presupuesto Q.
                  </button>
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-4 gap-2">
              {(
                [
                  { key: "mides", lbl: "MIDES Bono", color: "border-sky-500/40" },
                  { key: "maga", lbl: "MAGA Insumos", color: "border-emerald-500/40" },
                  { key: "conred", lbl: "CONRED Kit", color: "border-orange-500/40" },
                ] as const
              ).map((p) => (
                <div key={p.key} className={`merc-card p-2 border ${p.color} space-y-1`}>
                  <label className="flex items-center justify-between font-black">
                    <span>{p.lbl}</span>
                    <input
                      type="checkbox"
                      checked={store.escudoEnabledProgs[p.key]}
                      onChange={(e) => store.setEscudoEnabledProgs({ [p.key]: e.target.checked })}
                      className="accent-amber-500"
                    />
                  </label>
                  <div className="grid grid-cols-2 gap-1 text-[10px]">
                    <div>
                      <span className="text-slate-400">Monto Q</span>
                      <input
                        type="number"
                        min={0}
                        value={store.escudoMontos[p.key]}
                        onChange={(e) => store.setEscudoMontos({ [p.key]: Math.max(0, Number(e.target.value) || 0) })}
                        className="w-full px-1.5 py-0.5 rounded border border-slate-700 bg-slate-900/70 font-mono"
                      />
                    </div>
                    <div>
                      <span className="text-slate-400">Cupo Hog.</span>
                      <input
                        type="number"
                        min={0}
                        disabled={store.escudoBudgetMode === "DEMANDA_TOTAL"}
                        value={store.escudoCupos[p.key]}
                        onChange={(e) => store.setEscudoCupos({ [p.key]: Math.max(0, Number(e.target.value) || 0) })}
                        className="w-full px-1.5 py-0.5 rounded border border-slate-700 bg-slate-900/70 font-mono disabled:opacity-40"
                      />
                    </div>
                  </div>
                </div>
              ))}
              <div className="merc-card p-2 space-y-1">
                <div className="font-black">Techo Presupuesto Global Q</div>
                <input
                  type="number"
                  min={0}
                  step={50000}
                  disabled={store.escudoBudgetMode === "DEMANDA_TOTAL"}
                  value={store.escudoTechoQ}
                  onChange={(e) => store.setEscudoTechoQ(Number(e.target.value) || 0)}
                  placeholder="0 = solo por cupos"
                  className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900/70 font-mono disabled:opacity-40"
                />
                <div className="text-[10px] text-slate-400">0 = aplica solo cupos institucionales</div>
              </div>
            </div>

            {fin && (
              <div className="space-y-1.5">
                <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
                  <div className="px-2.5 py-1.5 rounded-lg bg-slate-900/60 border border-slate-800">
                    <div className="text-[10px] text-slate-400">Demanda Total Requerida</div>
                    <div className="font-black text-sm">Q {fin.demanda_total_q.toLocaleString("en-US", { minimumFractionDigits: 2 })}</div>
                  </div>
                  <div className="px-2.5 py-1.5 rounded-lg bg-emerald-950/40 border border-emerald-500/40">
                    <div className="text-[10px] text-emerald-300">Presupuesto Cubierto ({fin.cobertura_financiera_pct}%)</div>
                    <div className="font-black text-sm text-emerald-300">Q {fin.cubierto_q.toLocaleString("en-US", { minimumFractionDigits: 2 })}</div>
                  </div>
                  <div className="px-2.5 py-1.5 rounded-lg bg-rose-950/40 border border-rose-500/40">
                    <div className="text-[10px] text-rose-300">Brecha Financiera</div>
                    <div className="font-black text-sm text-rose-300">Q {fin.brecha_financiera_q.toLocaleString("en-US", { minimumFractionDigits: 2 })}</div>
                  </div>
                  <div className="px-2.5 py-1.5 rounded-lg bg-slate-900/60 border border-slate-800">
                    <div className="text-[10px] text-slate-400">Multiprograma (≥2 progs.)</div>
                    <div className="font-black text-sm text-sky-300">{fin.hogares_multiprograma_2omas.toLocaleString()} hogares</div>
                  </div>
                </div>
                <div className="w-full h-2.5 rounded-full bg-rose-900/50 overflow-hidden">
                  <div
                    className="h-full bg-emerald-500 transition-all"
                    style={{ width: `${Math.min(100, Math.max(0, fin.cobertura_financiera_pct))}%` }}
                  />
                </div>
              </div>
            )}

            {/* Agregador Dinámico 7 Operaciones + Tarjeta Condicional Ollama (Oculta si offline) */}
            <div className="grid grid-cols-1 md:grid-cols-12 gap-2 pt-1">
              <div className={`${ollamaHealth?.online ? "md:col-span-6" : "md:col-span-12"} merc-card p-2.5 space-y-1.5`}>
                <div className="flex items-center justify-between">
                  <span className="font-black">📊 RshDynamicAggregator (7 Operaciones)</span>
                  <select
                    value={store.aggOp}
                    onChange={(e) => store.setAggOp(e.target.value as AggOp)}
                    className="px-2 py-0.5 rounded border border-slate-700 bg-slate-900/70 font-bold"
                  >
                    {(["SUM", "COUNT", "COUNT_GT0", "AVG", "MIN", "MAX", "PCT"] as const).map((op) => (
                      <option key={op} value={op}>{op}</option>
                    ))}
                  </select>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
                  {(data?.mirror_radar?.dynamic_aggregator || []).slice(0, 6).map((ag) => (
                    <div key={ag.columna_key} className="px-2 py-1 rounded border border-slate-800 bg-slate-900/40">
                      <div className="text-[10px] text-slate-400 truncate">{ag.etiqueta_ui}</div>
                      <div className="font-black text-sky-300">{ag.valor_formateado}</div>
                    </div>
                  ))}
                </div>
              </div>

              {ollamaHealth?.online && (
                <div className="md:col-span-6 merc-card p-2.5 border border-amber-500/40 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-black text-amber-300">
                      🤖 Asistente Analítico Local ({ollamaHealth.model} · {ollamaHealth.latency_ms} ms)
                    </span>
                    <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 text-[10px] font-bold">
                      Cero PII (Solo Agregados)
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={ollamaLoading || store.user?.rol === "visualizador"}
                      onClick={handleOllamaInterpret}
                      className="px-2.5 py-1 rounded-lg bg-amber-500 text-slate-950 font-black hover:opacity-90 disabled:opacity-40"
                    >
                      {ollamaLoading ? (
                        <span className="inline-flex items-center gap-1.5">
                          <MercSpinner size="xs" className="text-slate-950" /> Generando síntesis Ollama...
                        </span>
                      ) : (
                        "✨ Generar Interpretación IA (Sin PII)"
                      )}
                    </button>
                  </div>
                  {ollamaText && (
                    <div className="p-2 rounded border border-amber-500/30 bg-slate-900/70 text-[11px] leading-relaxed">
                      {ollamaText}
                    </div>
                  )}
                </div>
              )}
            </div>
          </section>
        </div>
      </div>

      {/* Salidas Oficiales ESCUDO P2 */}
      <section className="merc-panel p-3 space-y-2.5">
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-2">
          <div className="inline-flex rounded-xl border border-slate-700 bg-slate-900/60 p-0.5 gap-1">
            <button
              type="button"
              onClick={() => store.setEscudoOutputTab("BOLETIN_ACTA_MERC_PSA")}
              className={`px-3 py-1.5 rounded-lg font-extrabold ${
                store.escudoOutputTab === "BOLETIN_ACTA_MERC_PSA" ? "bg-amber-500 text-slate-950" : "text-slate-300"
              }`}
            >
              📜 Boletín y Acta Digital de Activación MERC-PSA
            </button>
            <button
              type="button"
              onClick={() => store.setEscudoOutputTab("NOMINA_ANTICIPATORIA_NA")}
              className={`px-3 py-1.5 rounded-lg font-extrabold ${
                store.escudoOutputTab === "NOMINA_ANTICIPATORIA_NA" ? "bg-amber-500 text-slate-950" : "text-slate-300"
              }`}
            >
              🔒 Nómina Anticipatoria (NA) con listado bloqueado
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {(["pdf", "jpg", "xlsx", "csv", "gpkg"] as const).map((fmt) => (
              <button
                key={fmt}
                type="button"
                onClick={() => handleExport(fmt)}
                className="px-2.5 py-1 rounded-lg border border-amber-500/50 bg-amber-500/15 font-black uppercase hover:opacity-90"
              >
                ⬇ {fmt === "jpg" ? "JPG 300DPI" : fmt === "gpkg" ? "GPKG (32616)" : fmt}
              </button>
            ))}
          </div>
        </div>

        {store.escudoOutputTab === "BOLETIN_ACTA_MERC_PSA" ? (
          <div className="space-y-2.5">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
              <div>
                <label className="block text-[10px] font-bold text-slate-400 uppercase mb-1">Firmante MIDES</label>
                <input
                  type="text"
                  value={firmanteMides}
                  onChange={(e) => setFirmanteMides(e.target.value)}
                  className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900/70"
                />
              </div>
              <div>
                <label className="block text-[10px] font-bold text-slate-400 uppercase mb-1">Firmante MAGA</label>
                <input
                  type="text"
                  value={firmanteMaga}
                  onChange={(e) => setFirmanteMaga(e.target.value)}
                  className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900/70"
                />
              </div>
              <div>
                <label className="block text-[10px] font-bold text-slate-400 uppercase mb-1">Firmante CONRED</label>
                <input
                  type="text"
                  value={firmanteConred}
                  onChange={(e) => setFirmanteConred(e.target.value)}
                  className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900/70"
                />
              </div>
            </div>
            <div>
              <label className="block text-[10px] font-bold text-slate-400 uppercase mb-1">Observaciones del Acta Digital de Activación MERC-PSA</label>
              <input
                type="text"
                value={observacionesActa}
                onChange={(e) => setObservacionesActa(e.target.value)}
                placeholder="Ej. Activación conjunta aprobada tras boletín INSIVUMEH y convergencia LPA-V."
                className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900/70"
              />
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-slate-800 text-slate-400">
                    <th className="py-1.5">Programa Institucional</th>
                    <th className="py-1.5 text-right">Monto Unit.</th>
                    <th className="py-1.5 text-right">Elegibles</th>
                    <th className="py-1.5 text-right">Cubiertos</th>
                    <th className="py-1.5 text-right">En Brecha</th>
                    <th className="py-1.5 text-right">Cubierto (Q)</th>
                    <th className="py-1.5 text-right">Brecha (Q)</th>
                  </tr>
                </thead>
                <tbody>
                  {(data?.programas_breakdown || []).map((pb) => (
                    <tr key={pb.programa_cod} className="border-b border-slate-800/60">
                      <td className="py-1.5 font-bold">{pb.nombre}</td>
                      <td className="py-1.5 text-right font-mono">Q {pb.monto_unitario_q.toLocaleString()}</td>
                      <td className="py-1.5 text-right font-mono">{pb.hogares_elegibles.toLocaleString()}</td>
                      <td className="py-1.5 text-right font-mono text-emerald-400 font-bold">{pb.hogares_cubiertos.toLocaleString()}</td>
                      <td className="py-1.5 text-right font-mono text-rose-400 font-bold">{pb.hogares_brecha.toLocaleString()}</td>
                      <td className="py-1.5 text-right font-mono">Q {pb.cubierto_q.toLocaleString()}</td>
                      <td className="py-1.5 text-right font-mono text-rose-300">Q {pb.brecha_q.toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-1.5">
                {(["ALL", "CUBIERTO", "MULTIPROGRAMA", "BRECHA"] as const).map((f) => (
                  <button
                    key={f}
                    type="button"
                    onClick={() => store.setEscudoNaFilter(f)}
                    className={`px-2 py-1 rounded-lg border font-bold ${
                      store.escudoNaFilter === f ? "border-amber-400 bg-amber-500/20 text-amber-300" : "border-slate-700 text-slate-400"
                    }`}
                  >
                    {f}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-1.5">
                <span className="text-slate-400 font-semibold">Fuente:</span>
                <select
                  value={store.escudoViewSource}
                  onChange={(e) => store.setEscudoViewSource(e.target.value as any)}
                  className="px-2 py-1 rounded border border-slate-700 bg-slate-900/70 font-bold"
                >
                  <option value="AUTO">Simulación Parametrizable</option>
                  <option value="BLOQUEADO_DB">Listado Bloqueado Guardado en BD</option>
                </select>
              </div>
            </div>

            {data?.na_page.rbac_masked_view ? (
              <div className="p-4 rounded-xl border border-amber-500/40 bg-amber-500/10 text-amber-200 font-bold">
                🔒 RBAC (visualizador): La tabla nominal de la Nómina Anticipatoria (NA) y sus exportaciones CSV/XLSX están bloqueadas. Puede exportar el Boletín y Acta Digital MERC-PSA en PDF/JPG/GPKG.
              </div>
            ) : (
              <>
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="border-b border-slate-800 text-slate-400">
                        <th className="py-1.5">#</th>
                        <th className="py-1.5">Hogar · Titular (RBAC)</th>
                        <th className="py-1.5">Comunidad</th>
                        <th className="py-1.5 text-right">LPA-V</th>
                        <th className="py-1.5 text-right">Puntaje Ético</th>
                        <th className="py-1.5">Programas Asignados</th>
                        <th className="py-1.5">Brecha</th>
                        <th className="py-1.5 text-right">Monto Q</th>
                        <th className="py-1.5">Estado</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(data?.na_page.rows || []).map((r) => (
                        <React.Fragment key={r.hogar_id}>
                          <tr className="border-b border-slate-800/60 hover:bg-slate-900/40">
                            <td className="py-1.5 font-mono text-slate-400">{r.orden_prioridad}</td>
                            <td className="py-1.5">
                              <button type="button" onClick={() => toggleExpandHogar(r.hogar_id)} className="text-left font-bold text-sky-300 hover:underline">
                                #{r.hogar_id} · {r.titular_visible}
                              </button>
                              <div className="text-[10px] text-slate-400">
                                {r.cui_visible} · {r.personas_reales} pers. ({r.menores_hogar} menores)
                                {r.hogar_sin_adulto_registrado && <span className="ml-1 text-rose-300 font-black">LEY PINA</span>}
                              </div>
                            </td>
                            <td className="py-1.5">
                              {r.ig6_lugar_poblado} <span className="text-slate-500 font-mono">[{r.cod_mun}]</span>
                            </td>
                            <td className="py-1.5 text-right font-mono">{r.lpav_efectivo}</td>
                            <td className="py-1.5 text-right font-mono font-black text-amber-400">{r.puntaje_etico_escudo}</td>
                            <td className="py-1.5 font-bold text-emerald-300">{r.programas_asignados.join(" + ") || "—"}</td>
                            <td className="py-1.5 text-rose-300">{r.programas_brecha.join(" + ") || "—"}</td>
                            <td className="py-1.5 text-right font-mono">Q {r.monto_asignado_q.toLocaleString()}</td>
                            <td className="py-1.5 font-bold">
                              {r.bloqueado_fila ? "🔒 " : ""}{r.estado_asignacion}
                            </td>
                          </tr>
                          {expandedHogarId === r.hogar_id && (
                            <tr className="bg-slate-950/60">
                              <td colSpan={9} className="p-2">
                                <div className="font-bold text-slate-300 mb-1">Integrantes RSH (public.rsh_personas · doble candado Ley PINA):</div>
                                <div className="grid grid-cols-1 md:grid-cols-3 gap-1.5">
                                  {(membersByHogar[r.hogar_id] || []).map((m) => (
                                    <div key={m.id} className="px-2 py-1 rounded border border-slate-800 text-[11px]">
                                      <b>{m.nombre_visible}</b> · CUI {m.cui_visible}
                                      {m.es_menor_ley_pina && <span className="ml-1 text-rose-300 font-bold">[MENOR LEY PINA]</span>}
                                    </div>
                                  ))}
                                </div>
                              </td>
                            </tr>
                          )}
                        </React.Fragment>
                      ))}
                    </tbody>
                  </table>
                </div>

                {data && (
                  <div className="flex items-center justify-between pt-1">
                    <span className="text-slate-400">
                      Página {data.na_page.page} de {data.na_page.total_pages} ({data.na_page.total_rows.toLocaleString()} hogares)
                    </span>
                    <div className="flex gap-1.5">
                      <button
                        type="button"
                        disabled={data.na_page.page <= 1}
                        onClick={() => store.setPage(data.na_page.page - 1)}
                        className="px-2.5 py-1 rounded border border-slate-700 disabled:opacity-40"
                      >
                        ◀ Anterior
                      </button>
                      <button
                        type="button"
                        disabled={data.na_page.page >= data.na_page.total_pages}
                        onClick={() => store.setPage(data.na_page.page + 1)}
                        className="px-2.5 py-1 rounded border border-slate-700 disabled:opacity-40"
                      >
                        Siguiente ▶
                      </button>
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </section>

      {miComunidadOpen && selectedPobKey && data?.mirror_radar?.poblados_drilldown && (
        <CommunityPreviewModal
          selectedKey={selectedPobKey}
          pobladosList={data.mirror_radar.poblados_drilldown}
          onSelectKey={(k) => setSelectedPobKey(k)}
          onExport={(fmt) => handleExport(fmt, "BOLETIN_ACTA_MERC_PSA")}
          onClose={() => setMiComunidadOpen(false)}
        />
      )}
    </div>
  );
};
