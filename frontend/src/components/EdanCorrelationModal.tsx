import React, { useEffect, useState } from "react";
import { apiDownload, apiFetch } from "../api/client";
import { useMercStore } from "../store/useMercStore";
import { MercSpinner } from "./MercLoader";

interface EdanCorrelationModalProps {
  onClose: () => void;
}

export const EdanCorrelationModal: React.FC<EdanCorrelationModalProps> = ({ onClose }) => {
  const store = useMercStore();
  const [ambData, setAmbData] = useState<{ total_ambiguos: number; ambiguos: any[]; lotes: any[] }>({
    total_ambiguos: 0,
    ambiguos: [],
    lotes: [],
  });
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [ingestResult, setIngestResult] = useState<any>(null);

  // Simulador vivo O(1) + Anti-colision
  const [simKey, setSimKey] = useState("");
  const [simCui, setSimCui] = useState("****MENOR****");
  const [simName, setSimName] = useState("");
  const [simX, setSimX] = useState("");
  const [simY, setSimY] = useState("");
  const [simResult, setSimResult] = useState<any>(null);
  const [simBusy, setSimBusy] = useState(false);

  const loadAmbiguous = () => {
    setLoading(true);
    apiFetch<{ total_ambiguos: number; ambiguos: any[]; lotes: any[] }>(
      `/api/brujula/ambiguous?evento_id=${encodeURIComponent(store.eventoId)}&cod_muns=${encodeURIComponent(store.codMuns.join(","))}`
    )
      .then((res) => {
        setAmbData(res);
        setLoading(false);
      })
      .catch(() => setLoading(false));
  };

  useEffect(() => {
    loadAmbiguous();
  }, [store.eventoId, store.codMuns, store.refreshCounter]);

  const handleUploadEdan = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    const fd = new FormData();
    fd.append("evento_id", store.eventoId);
    fd.append("default_cod_mun", store.codMuns[0] || "1607");
    fd.append("file", file);
    try {
      const res = await apiFetch<any>("/api/brujula/ingest-edan", {
        method: "POST",
        body: fd,
      });
      setIngestResult(res);
      store.bumpRefresh();
      loadAmbiguous();
      store.showToast(
        `✅ Lote ${res.lote_edan_id} procesado: O(1)=${res.empates_o1_exactos}, MAX intrahogar=${res.consolidados_intrahogar_max}, ambiguos=${res.ambiguos_lt25m}, sin RSH=${res.sin_linea_base_rsh}.`,
        "ok"
      );
    } catch (err: any) {
      store.showToast(err.message, "error");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const handleSimulateMatch = async (e: React.FormEvent) => {
    e.preventDefault();
    setSimBusy(true);
    try {
      const res = await apiFetch<any>("/api/brujula/simulate-match", {
        method: "POST",
        body: JSON.stringify({
          evento_id: store.eventoId,
          llave_o1: simKey.trim() || null,
          cui_campo: simCui.trim() || null,
          nombre_campo: simName.trim() || null,
          x: simX.trim() || null,
          y: simY.trim() || null,
          cod_mun_hint: store.codMuns[0] || "1607",
        }),
      });
      setSimResult(res);
    } catch (err: any) {
      store.showToast(err.message, "error");
    } finally {
      setSimBusy(false);
    }
  };

  const handleResolve = async (edanId: number, action: "CONFIRM_1A1" | "MARK_SIN_LINEA_BASE_RSH", targetHogarId?: number) => {
    try {
      await apiFetch(`/api/brujula/ambiguous/${edanId}/resolve`, {
        method: "POST",
        body: JSON.stringify({ action, target_hogar_id: targetHogarId ?? null }),
      });
      store.bumpRefresh();
      loadAmbiguous();
      store.showToast(
        action === "CONFIRM_1A1"
          ? `✅ Boleta #${edanId} empatada 1:1 con Hogar #${targetHogarId} y auditada.`
          : `🆕 Boleta #${edanId} marcada como SIN_LINEA_BASE_RSH.`,
        "ok"
      );
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const isVis = store.user?.rol === "visualizador";

  return (
    <div className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-3">
      <div className="merc-panel w-full max-w-5xl max-h-[90vh] overflow-y-auto p-4 space-y-3 text-xs border-t-4 border-t-indigo-500">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2.5">
          <div>
            <h3 className="font-black text-sm text-indigo-300">
              📥 Motor de Ingesta y Correlación Anti-Colisión EDAN / FIDA (O(1) + MAX Intrahogar + Cascada &lt; 25 m)
            </h3>
            <p className="text-[11px] text-slate-400">
              Evento activo: <b>{store.eventoId}</b> · Ámbito: [{store.codMuns.join(", ")}]
            </p>
          </div>
          <button type="button" onClick={onClose} className="px-2.5 py-1 rounded-lg border border-slate-700 font-bold">
            ✕
          </button>
        </div>

        {/* 3 Reglas del Motor */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
          <div className="p-2.5 rounded-xl border border-emerald-500/40 bg-emerald-500/10 space-y-1">
            <div className="font-bold text-emerald-300">Paso 1 · Empate Multi-Llave O(1) + MAX</div>
            <p className="text-[11px] text-slate-300">
              Acepta <code>hogar_id</code> (<code>rsh_hogares</code>), <code>personas_id</code> o <code>id</code> (<code>rsh_personas</code>). Si ingresan ≥2 integrantes del mismo hogar, consolida <code>MAX(0..3 y %)</code>.
            </p>
          </div>
          <div className="p-2.5 rounded-xl border border-sky-500/40 bg-sky-500/10 space-y-1">
            <div className="font-bold text-sky-300">Paso 2 · Exclusión ****MENOR**** y RESERVADO</div>
            <p className="text-[11px] text-slate-300">
              Excluye explícitamente <code>'****MENOR****'</code> (60,767 filas) y <code>'RESERVADO'</code> (8,629 filas) en <code>rsh_personas</code> para impedir productos cartesianos falsos.
            </p>
          </div>
          <div className="p-2.5 rounded-xl border border-amber-500/40 bg-amber-500/10 space-y-1">
            <div className="font-bold text-amber-300">Paso 3 · Cascada &lt;25 m + SIN_LINEA_BASE_RSH</div>
            <p className="text-[11px] text-slate-300">
              Múltiples viviendas RSH a &lt;25 m pasan a <code>AMBIGUO_REQUIERE_REVISION</code>; hogares fuera de RSH reciben <code>SIN_LINEA_BASE_RSH</code>.
            </p>
          </div>
        </div>

        {isVis ? (
          <div className="p-3.5 rounded-xl border border-rose-500/40 bg-rose-500/10 font-semibold">
            👁️ <strong>Protección RBAC (Rol <code>visualizador</code>):</strong> La carga de padrones y los identificadores candidatos en bandeja <code>AMBIGUO_REQUIERE_REVISION</code> están ocultos. Total agregado pendiente en ámbito: <b>{ambData.total_ambiguos} registro(s)</b>.
          </div>
        ) : (
          <>
            {/* Carga real de archivo EDAN/FIDA */}
            <div className="p-3 rounded-xl border border-slate-800 bg-slate-900/50 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-bold text-slate-200">1. Cargar Archivo EDAN / FIDA Real (.xlsx, .csv, .geojson, .gpkg, .zip SHP)</div>
                <button
                  type="button"
                  onClick={() =>
                    apiDownload(
                      `/api/brujula/sample-edan-xlsx?cod_muns=${encodeURIComponent(store.codMuns.join(","))}`,
                      "Lote_Demo_EDAN_FIDA_MultiLlave.xlsx"
                    )
                  }
                  className="px-2.5 py-1 rounded-lg border border-indigo-400/50 bg-indigo-500/15 text-indigo-200 font-bold hover:bg-indigo-500/25"
                >
                  📥 Descargar Lote Ejemplo Multi-Llave (.xlsx)
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="file"
                  accept=".xlsx,.xls,.csv,.geojson,.json,.gpkg,.zip"
                  disabled={uploading}
                  onChange={handleUploadEdan}
                  className="block flex-1 text-[11px] text-slate-300 file:mr-3 file:px-3 file:py-1.5 file:rounded-lg file:border file:border-indigo-400/60 file:bg-indigo-500/25 file:text-indigo-100 file:font-bold hover:file:bg-indigo-500/35 file:cursor-pointer"
                />
                {uploading && (
                  <span className="inline-flex items-center gap-1.5 text-indigo-300 font-bold">
                    <MercSpinner size="xs" phase="BRUJULA" /> Correlacionando en PostGIS...
                  </span>
                )}
              </div>

              {ingestResult && (
                <div className="p-2.5 rounded-lg border border-emerald-500/40 bg-emerald-500/10 font-mono text-[11px] grid grid-cols-2 sm:grid-cols-4 gap-2">
                  <div>Lote: <b>{ingestResult.lote_edan_id}</b></div>
                  <div>Empates O(1): <b>{ingestResult.empates_o1_exactos}</b> ({ingestResult.hogares_o1_unicos} hog.)</div>
                  <div>MAX Intrahogar: <b>{ingestResult.consolidados_intrahogar_max}</b></div>
                  <div>Cascada 1:1: <b>{ingestResult.empates_cascada_1a1}</b></div>
                  <div>Ambiguos &lt;25m: <b className="text-amber-300">{ingestResult.ambiguos_lt25m}</b></div>
                  <div>SIN_LINEA_BASE_RSH: <b className="text-pink-300">{ingestResult.sin_linea_base_rsh}</b></div>
                  <div>Cuarentena: <b className="text-rose-300">{ingestResult.cuarentena_filas}</b></div>
                  <div>Total Filas: <b>{ingestResult.total_filas_leidas}</b></div>
                </div>
              )}
            </div>

            {/* Simulador vivo Multi-Llave contra PostgreSQL */}
            <form onSubmit={handleSimulateMatch} className="p-3 rounded-xl border border-slate-800 bg-slate-900/50 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-bold">2. Probador Vivo Multi-Llave O(1) + Anti-Colisión contra PostgreSQL (<code>5433/merc</code>)</span>
                <div className="flex flex-wrap gap-1">
                  <button
                    type="button"
                    onClick={() => { setSimKey("142573"); setSimCui(""); setSimX(""); setSimY(""); }}
                    className="px-2 py-0.5 rounded border border-slate-700 font-mono text-[10px]"
                  >
                    hogar_id=142573
                  </button>
                  <button
                    type="button"
                    onClick={() => { setSimKey("1429505"); setSimCui(""); setSimX(""); setSimY(""); }}
                    className="px-2 py-0.5 rounded border border-slate-700 font-mono text-[10px]"
                  >
                    personas_id=1429505
                  </button>
                  <button
                    type="button"
                    onClick={() => { setSimKey("1"); setSimCui(""); setSimX(""); setSimY(""); }}
                    className="px-2 py-0.5 rounded border border-slate-700 font-mono text-[10px]"
                  >
                    rsh_personas.id=1
                  </button>
                  <button
                    type="button"
                    onClick={() => { setSimKey(""); setSimCui("****MENOR****"); setSimX(""); setSimY(""); }}
                    className="px-2 py-0.5 rounded border border-amber-500/40 text-amber-300 font-mono text-[10px]"
                  >
                    ****MENOR**** (&lt;25m)
                  </button>
                  <button
                    type="button"
                    onClick={() => { setSimKey(""); setSimCui("****77412****"); setSimX("209850"); setSimY("1691250"); }}
                    className="px-2 py-0.5 rounded border border-pink-500/40 text-pink-300 font-mono text-[10px]"
                  >
                    Fuera RSH (Nuevo)
                  </button>
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-6 gap-2 items-end">
                <label className="block space-y-0.5">
                  <span className="text-[10px] text-slate-400">Llave O(1)</span>
                  <input value={simKey} onChange={(e) => setSimKey(e.target.value)} placeholder="hogar/pers/id" className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-950 font-mono" />
                </label>
                <label className="block space-y-0.5">
                  <span className="text-[10px] text-slate-400">CUI Campo</span>
                  <input value={simCui} onChange={(e) => setSimCui(e.target.value)} placeholder="****MENOR****" className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-950 font-mono" />
                </label>
                <label className="block space-y-0.5">
                  <span className="text-[10px] text-slate-400">Nombre (Opcional)</span>
                  <input value={simName} onChange={(e) => setSimName(e.target.value)} placeholder="Levenshtein" className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-950" />
                </label>
                <label className="block space-y-0.5">
                  <span className="text-[10px] text-slate-400">X / Lon</span>
                  <input value={simX} onChange={(e) => setSimX(e.target.value)} placeholder="Auto <25m" className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-950 font-mono" />
                </label>
                <label className="block space-y-0.5">
                  <span className="text-[10px] text-slate-400">Y / Lat</span>
                  <input value={simY} onChange={(e) => setSimY(e.target.value)} placeholder="Auto <25m" className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-950 font-mono" />
                </label>
                <button type="submit" disabled={simBusy} className="px-3 py-1.5 rounded-lg bg-indigo-500 text-white font-extrabold">
                  {simBusy ? "Probando..." : "Probar Empate"}
                </button>
              </div>
              {simResult && (
                <div className="p-2.5 rounded-lg border border-slate-700 bg-slate-950/70 space-y-1">
                  <div className="font-bold text-indigo-300">{simResult.mensaje}</div>
                  {simResult.candidatos?.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 pt-1 font-mono text-[10px]">
                      {simResult.candidatos.map((c: any) => (
                        <span key={c.hogar_id} className="px-2 py-0.5 rounded border border-slate-700 bg-slate-900">
                          Hogar #{c.hogar_id} ({c.dist_m} m · {c.cui_anon} · {c.pmt_clas})
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </form>

            {/* Bandeja de Resolucion Manual AMBIGUO_REQUIERE_REVISION */}
            <div className="p-3 rounded-xl border border-slate-800 bg-slate-900/50 space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-bold">
                  3. Bandeja de Resolución Manual <code>AMBIGUO_REQUIERE_REVISION</code> (&lt; 25 m) — {ambData.total_ambiguos} pendiente(s)
                </span>
                {loading && (
                  <span className="inline-flex items-center gap-1.5 text-slate-400">
                    <MercSpinner size="xs" phase="BRUJULA" /> Cargando...
                  </span>
                )}
              </div>

              {ambData.ambiguos.length === 0 ? (
                <div className="text-slate-400 py-2">0 registros ambiguos pendientes en el evento y ámbito seleccionados.</div>
              ) : (
                <div className="space-y-2 max-h-60 overflow-y-auto pr-1">
                  {ambData.ambiguos.map((amb) => (
                    <div key={amb.edan_id} className="p-2.5 rounded-xl border border-amber-500/40 bg-slate-950/70 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <span className="font-bold text-amber-300">{amb.titular_visible}</span> · {amb.municipio} ({amb.ig6_lugar_poblado}) ·{" "}
                          <code>CUI: {amb.cui_recibido}</code> · Daños: Viv {amb.viv_cod} / Ing {amb.ing_cod} / Prod {amb.prod_cod} / Alim {amb.alim_cod}
                        </div>
                        <button
                          type="button"
                          onClick={() => handleResolve(amb.edan_id, "MARK_SIN_LINEA_BASE_RSH")}
                          className="px-2.5 py-1 rounded-lg border border-pink-500/50 bg-pink-500/15 text-pink-200 font-bold text-[11px]"
                        >
                          🆕 Marcar SIN_LINEA_BASE_RSH
                        </button>
                      </div>
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-1.5">
                        {(amb.candidatos || []).map((c: any) => (
                          <div key={c.hogar_id} className="p-2 rounded-lg border border-slate-800 bg-slate-900/70 flex items-center justify-between gap-2">
                            <div className="text-[11px]">
                              <div className="font-mono font-bold text-sky-300">
                                Hogar #{c.hogar_id} · {c.dist_m} m
                              </div>
                              <div className="text-slate-400 font-mono">
                                {c.cui_visible} · {c.pmt_clas} · {c.total_personas} p · Sim: {c.similitud_fonetica}
                              </div>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleResolve(amb.edan_id, "CONFIRM_1A1", c.hogar_id)}
                              className="px-2.5 py-1 rounded-lg bg-indigo-500 text-white font-bold text-[11px] shrink-0"
                            >
                              ✓ Confirmar 1:1
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Lotes recientes */}
            {ambData.lotes.length > 0 && (
              <div className="p-2.5 rounded-xl border border-slate-800 bg-slate-900/40 space-y-1">
                <div className="font-bold text-slate-300">Historial de Lotes EDAN/FIDA en {store.eventoId}</div>
                <div className="max-h-28 overflow-y-auto divide-y divide-slate-800 font-mono text-[10px]">
                  {ambData.lotes.map((l) => (
                    <div key={l.lote_edan_id} className="py-1 flex flex-wrap justify-between gap-2">
                      <span><b>{l.lote_edan_id}</b> · {l.archivo_origen} ({l.total_filas_leidas} filas)</span>
                      <span className="text-slate-300">
                        O(1)={l.empates_o1_exactos} · MAX={l.consolidados_intrahogar_max} · Cascada={l.empates_cascada_1a1} · Amb={l.ambiguos_lt25m} · SinRSH={l.sin_linea_base_rsh}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
};
