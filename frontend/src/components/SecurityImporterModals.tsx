import React, { useEffect, useState } from "react";
import { apiDownload, apiFetch } from "../api/client";
import { useMercStore } from "../store/useMercStore";

export const ImporterModal: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const store = useMercStore();
  const [entidad, setEntidad] = useState("AMENAZAS");
  const [xVal, setXVal] = useState("15.4021");
  const [yVal, setYVal] = useState("-89.6318");
  const [coordRes, setCoordRes] = useState<any>(null);
  const [quarantine, setQuarantine] = useState<any[]>([]);
  const [perfiles, setPerfiles] = useState<any[]>([]);
  const [shapes, setShapes] = useState<any[]>([]);

  const loadAll = () => {
    apiFetch<{ items: any[] }>("/api/importer/quarantine").then((d) => setQuarantine(d.items)).catch(() => {});
    apiFetch<{ perfiles: any[] }>("/api/catalogs/perfiles-mapeo").then((d) => setPerfiles(d.perfiles)).catch(() => {});
    apiFetch<{ shapes: any[] }>("/api/radar/drawn-shapes").then((d) => setShapes(d.shapes)).catch(() => {});
  };

  useEffect(() => {
    loadAll();
  }, []);

  const testCoord = async (persist: boolean) => {
    try {
      const r = await apiFetch<any>("/api/importer/validate-coords", {
        method: "POST",
        body: JSON.stringify({ x: xVal, y: yVal, entidad, persist_quarantine: persist }),
      });
      setCoordRes(r);
      if (persist) loadAll();
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("entidad", entidad);
    fd.append("file", file);
    try {
      const res = await apiFetch<any>("/api/importer/upload", { method: "POST", body: fd });
      store.showToast(`✅ Cargado ${res.archivo}: ${res.validos} válidos, ${res.cuarentena} cuarentena (${res.estado})`, "ok");
      loadAll();
      store.bumpRefresh();
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleApprove = async (trazoId: number) => {
    try {
      await apiFetch(`/api/importer/approve/${trazoId}`, { method: "POST" });
      store.showToast(`✅ Trazo #${trazoId} aprobado a VIGENTE.`, "ok");
      loadAll();
      store.bumpRefresh();
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
      <div className="merc-panel w-full max-w-4xl max-h-[88vh] overflow-y-auto p-4 space-y-3 text-xs">
        <div className="flex items-center justify-between border-b border-slate-800 pb-2">
          <h3 className="font-bold text-sm">📦 Motor 1 — UniversalSpatialImporter (CRS Guatemala + Cuarentena + Aprobación)</h3>
          <button type="button" onClick={onClose} className="px-2 py-1 rounded border border-slate-700 font-bold">✕</button>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="p-3 rounded-xl border border-slate-800 space-y-2">
            <div className="font-bold">1. Detector Automático WGS84 vs EPSG:32616</div>
            <div className="grid grid-cols-3 gap-2">
              <input value={xVal} onChange={(e) => setXVal(e.target.value)} placeholder="X / Lon" className="px-2 py-1 rounded border border-slate-700 bg-slate-900 font-mono" />
              <input value={yVal} onChange={(e) => setYVal(e.target.value)} placeholder="Y / Lat" className="px-2 py-1 rounded border border-slate-700 bg-slate-900 font-mono" />
              <button type="button" onClick={() => testCoord(true)} className="px-2 py-1 rounded font-bold bg-sky-500 text-slate-950">Validar</button>
            </div>
            <div className="flex flex-wrap gap-1">
              <button type="button" onClick={() => { setXVal("-89.45"); setYVal("15.15"); }} className="px-2 py-0.5 rounded border border-slate-700 font-mono">WGS84 OK</button>
              <button type="button" onClick={() => { setXVal("15.4021"); setYVal("-89.6318"); }} className="px-2 py-0.5 rounded border border-slate-700 font-mono">Lat/Lon Invertido</button>
              <button type="button" onClick={() => { setXVal("0"); setYVal("0"); }} className="px-2 py-0.5 rounded border border-slate-700 font-mono">Null Island (0,0)</button>
            </div>
            {coordRes && (
              <div className={`p-2 rounded font-mono text-[11px] border ${coordRes.valid ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300" : "border-rose-500/40 bg-rose-500/10 text-rose-300"}`}>
                {JSON.stringify(coordRes)}
              </div>
            )}
          </div>

          <div className="p-3 rounded-xl border border-slate-800 space-y-2">
            <div className="font-bold">2. Subir Capa (.zip SHP, .gpkg, .geojson, .xlsx, .csv)</div>
            <select value={entidad} onChange={(e) => setEntidad(e.target.value)} className="w-full px-2 py-1.5 rounded border border-slate-700 bg-slate-900 font-bold">
              {perfiles.map((p) => (
                <option key={p.entidad} value={p.entidad}>{p.entidad} — {p.descripcion}</option>
              ))}
            </select>
            <input type="file" accept=".zip,.gpkg,.geojson,.json,.xlsx,.xls,.csv" onChange={handleFileUpload} className="block w-full text-[11px] text-slate-300 file:mr-3 file:px-3 file:py-1 file:rounded-lg file:border file:border-sky-400/60 file:bg-sky-500/20 file:text-sky-200 file:font-bold hover:file:bg-sky-500/30 file:cursor-pointer" />
            <div className="text-[11px] text-slate-400">
              Si carga <code>analista_tecnico</code>, ingresa como <code>PROPUESTA</code> hasta aprobación del <code>admin</code>.
            </div>
          </div>
        </div>

        <div className="p-3 rounded-xl border border-slate-800 space-y-2">
          <div className="flex items-center justify-between">
            <span className="font-bold">3. Bandeja de Cuarentena ({quarantine.length})</span>
            <button type="button" onClick={() => apiDownload("/api/importer/quarantine/csv", "MERC_Cuarentena_Importador.csv")} className="px-2.5 py-1 rounded border border-rose-500/50 bg-rose-500/15 text-rose-300 font-bold">
              📥 Descargar Cuarentena (.csv)
            </button>
          </div>
          <div className="max-h-28 overflow-y-auto font-mono text-[11px] divide-y divide-slate-800">
            {quarantine.slice(0, 8).map((q) => (
              <div key={q.cuarentena_id} className="py-1 flex justify-between">
                <span>#{q.cuarentena_id} [{q.lote_id}] X={q.x_recibido ?? "NULL"} Y={q.y_recibido ?? "NULL"}</span>
                <span className="text-rose-400">{q.motivo}</span>
              </div>
            ))}
            {quarantine.length === 0 && <div className="text-slate-400">Sin registros en cuarentena.</div>}
          </div>
        </div>

        <div className="p-3 rounded-xl border border-slate-800 space-y-1.5">
          <div className="font-bold">4. Trazos y Capas de Usuario ({shapes.length})</div>
          {shapes.slice(0, 8).map((s) => (
            <div key={s.trazo_id} className="flex items-center justify-between py-1 border-b border-slate-800/70">
              <span>#{s.trazo_id} {s.nombre} · {s.institucion_autora} · <b>{s.estado_aprobacion}</b></span>
              {s.estado_aprobacion === "PROPUESTA" && (
                <button type="button" onClick={() => handleApprove(s.trazo_id)} className="px-2 py-0.5 rounded bg-emerald-500 text-slate-950 font-bold">
                  ✓ Aprobar a VIGENTE (Admin)
                </button>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

export const SecurityRbacModal: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const store = useMercStore();
  const [auditEvents, setAuditEvents] = useState<any[]>([]);
  const [testResult, setTestResult] = useState<string>("");
  const [dualTarget, setDualTarget] = useState("mides");
  const [dualSigner2, setDualSigner2] = useState("dir.gobernanza.mides#TOKEN-8841");

  const loadAudit = () => {
    apiFetch<{ events: any[] }>("/api/security/audit-log?limit=30").then((d) => setAuditEvents(d.events)).catch(() => {});
  };

  useEffect(() => {
    loadAudit();
  }, []);

  const testSelfElevation = async () => {
    try {
      await apiFetch("/api/security/dual-grant-pii", {
        method: "POST",
        body: JSON.stringify({ target_username: store.user?.username || "git2026", firma2_autorizador: store.user?.username || "git2026" }),
      });
    } catch (err: any) {
      setTestResult(`⛔ BLOQUEADO POR BACKEND: ${err.message}`);
      loadAudit();
    }
  };

  const testDualGrant = async () => {
    try {
      const r = await apiFetch<any>("/api/security/dual-grant-pii", {
        method: "POST",
        body: JSON.stringify({ target_username: dualTarget, firma2_autorizador: dualSigner2 }),
      });
      setTestResult(`✓ AUTORIZACIÓN DUAL COMPLETADA: ${JSON.stringify(r)}`);
      loadAudit();
    } catch (err: any) {
      setTestResult(`⛔ ${err.message}`);
      loadAudit();
    }
  };

  const testAuditTamper = async () => {
    try {
      const r = await apiFetch<any>("/api/security/test-audit-tamper", { method: "POST" });
      setTestResult(`🔒 TRIGGER APPEND-ONLY VERIFICADO: ${r.postgres_error}`);
      loadAudit();
    } catch (err: any) {
      setTestResult(err.message);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4">
      <div className="merc-panel w-full max-w-4xl max-h-[88vh] overflow-y-auto p-4 space-y-3 text-xs">
        <div className="flex items-center justify-between border-b border-slate-800 pb-2">
          <h3 className="font-bold text-sm">🛡️ Seguridad Endurecida RBAC, Anti-Autoelevación y Bitácora APPEND-ONLY</h3>
          <button type="button" onClick={onClose} className="px-2 py-1 rounded border border-slate-700 font-bold">✕</button>
        </div>

        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={testSelfElevation} className="px-3 py-1.5 rounded-lg border border-rose-500/50 bg-rose-500/15 text-rose-300 font-bold">
            🚫 Probar Auto-Asignación admin ➔ validador_pii
          </button>
          <button type="button" onClick={testAuditTamper} className="px-3 py-1.5 rounded-lg border border-amber-500/50 bg-amber-500/15 text-amber-300 font-bold">
            🔒 Probar DELETE en auditoria_eventos (APPEND-ONLY)
          </button>
          <div className="flex items-center gap-1.5">
            <input value={dualTarget} onChange={(e) => setDualTarget(e.target.value)} className="px-2 py-1 rounded border border-slate-700 bg-slate-900 font-mono w-36" />
            <input value={dualSigner2} onChange={(e) => setDualSigner2(e.target.value)} className="px-2 py-1 rounded border border-slate-700 bg-slate-900 font-mono w-48" />
            <button type="button" onClick={testDualGrant} className="px-3 py-1.5 rounded-lg bg-emerald-500 text-slate-950 font-bold">
              ✍️ Autorización Dual (Admin)
            </button>
          </div>
        </div>

        {testResult && (
          <div className="p-2.5 rounded-lg border border-slate-700 bg-slate-900 font-mono text-[11px]">{testResult}</div>
        )}

        <div className="p-3 rounded-xl border border-slate-800 space-y-1.5">
          <div className="font-bold">Bitácora Inmutable <code>public.auditoria_eventos</code> (Últimos 30 eventos)</div>
          <div className="max-h-60 overflow-y-auto font-mono text-[11px] divide-y divide-slate-800">
            {auditEvents.map((ev) => (
              <div key={ev.evento_auditoria_id} className="py-1.5">
                <div className="flex justify-between text-slate-400">
                  <span>#{ev.evento_auditoria_id} · <b className="text-sky-400">{ev.accion}</b></span>
                  <span>{ev.actor} ({ev.rol}/{ev.institucion})</span>
                </div>
                <div>{ev.detalle}</div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};
