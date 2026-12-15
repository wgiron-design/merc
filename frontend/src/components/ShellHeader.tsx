import React, { useEffect, useState } from "react";
import { apiFetch } from "../api/client";
import { useMercStore } from "../store/useMercStore";
import type { EventoItem, MunicipioItem, RoleType } from "../types/merc";

interface ShellHeaderProps {
  onOpenSecurityModal: () => void;
  onOpenImporterModal: () => void;
}

export const ShellHeader: React.FC<ShellHeaderProps> = ({ onOpenSecurityModal, onOpenImporterModal }) => {
  const store = useMercStore();
  const [munsCatalog, setMunsCatalog] = useState<MunicipioItem[]>([]);
  const [eventos, setEventos] = useState<EventoItem[]>([]);
  const [omniOpen, setOmniOpen] = useState(false);
  const [omniQuery, setOmniQuery] = useState("");
  const [piiModalOpen, setPiiModalOpen] = useState(false);
  const [oficio, setOficio] = useState("OF-MIDES-DGP-2026-0418");
  const [motivo, setMotivo] = useState("Cotejo nominal pre-entrega en campo SIRED/MIDES");
  const [countdown, setCountdown] = useState("15:00");

  useEffect(() => {
    if (!store.token) return;
    apiFetch<{ municipios: MunicipioItem[] }>("/api/catalogs/municipios")
      .then((d) => setMunsCatalog(d.municipios))
      .catch(() => {});
    apiFetch<{ eventos: EventoItem[] }>("/api/catalogs/eventos")
      .then((d) => setEventos(d.eventos))
      .catch(() => {});
  }, [store.token]);

  useEffect(() => {
    if (!store.user?.pii_unlocked || !store.user.pii_expira_en) return;
    const tick = () => {
      const diff = Math.max(0, Math.floor((new Date(store.user!.pii_expira_en!).getTime() - Date.now()) / 1000));
      const mm = String(Math.floor(diff / 60)).padStart(2, "0");
      const ss = String(diff % 60).padStart(2, "0");
      setCountdown(`${mm}:${ss}`);
      if (diff === 0 && store.user) {
        store.setAuth(store.token, { ...store.user, pii_unlocked: false, pii_oficio: null, pii_expira_en: null });
        store.showToast("🔒 Expiró ventana TTL=15m; vista nominal revertida a máscara.", "warn");
      }
    };
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [store.user?.pii_unlocked, store.user?.pii_expira_en]);

  const handleRoleSwitch = async (nextRole: RoleType) => {
    const userMap: Record<RoleType, string> = {
      visualizador: "vis.publico",
      analista_tecnico: store.user?.institucion === "CONRED" ? "analista.conred" : "analista.mides",
      validador_pii: "validador.mides",
      admin: "admin.central",
    };
    try {
      const res = await apiFetch<{ access_token: string; user: any }>("/api/auth/demo-switch", {
        method: "POST",
        body: JSON.stringify({ username: userMap[nextRole] }),
      });
      store.setAuth(res.access_token, res.user);
      store.showToast(`Sesión activa: ${res.user.rol} (${res.user.institucion})`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleInstSwitch = async (inst: "MIDES" | "CONRED") => {
    const uname = inst === "CONRED" ? "analista.conred" : "analista.mides";
    try {
      const res = await apiFetch<{ access_token: string; user: any }>("/api/auth/demo-switch", {
        method: "POST",
        body: JSON.stringify({ username: uname }),
      });
      store.setAuth(res.access_token, res.user);
      store.showToast(`Institución aislada activa: ${res.user.institucion}`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleUnlockPii = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const res = await apiFetch<{ pii_unlocked: boolean; oficio: string; expira_en: string }>("/api/security/pii/unlock", {
        method: "POST",
        body: JSON.stringify({ oficio, motivo }),
      });
      if (store.user) {
        store.setAuth(store.token, {
          ...store.user,
          pii_unlocked: res.pii_unlocked,
          pii_oficio: res.oficio,
          pii_expira_en: res.expira_en,
        });
      }
      setPiiModalOpen(false);
      store.showToast(`🔓 Vista nominal habilitada por 15 min (Oficio ${res.oficio}). Menores permanecen bajo Ley PINA.`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const handleLockPii = async () => {
    try {
      await apiFetch("/api/security/pii/lock", { method: "POST" });
      if (store.user) {
        store.setAuth(store.token, { ...store.user, pii_unlocked: false, pii_oficio: null, pii_expira_en: null });
      }
      store.showToast("🔒 Vista nominal bloqueada.", "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  const pilotQuick = munsCatalog.filter((m) => m.es_piloto);
  const filteredOmni = munsCatalog.filter(
    (m) =>
      !omniQuery.trim() ||
      m.cod_mun.toLowerCase().includes(omniQuery.toLowerCase()) ||
      m.municipio.toLowerCase().includes(omniQuery.toLowerCase()) ||
      m.departamento.toLowerCase().includes(omniQuery.toLowerCase())
  );
  const isBrujula = store.activePhase === "BRUJULA";
  const isEscudo = store.activePhase === "ESCUDO";
  const isDelta = store.activePhase === "DELTA";
  const headerBorderCls = isDelta
    ? "border-t-emerald-500"
    : isEscudo
    ? "border-t-amber-500"
    : isBrujula
    ? "border-t-indigo-500"
    : "border-t-sky-500";

  return (
    <>
      <header className={`merc-panel p-3 space-y-2.5 border-t-4 ${headerBorderCls} text-xs`}>
        <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="px-2.5 py-1 rounded-lg font-black bg-sky-500 text-slate-950">MERC V1.1</span>
            <div className="inline-flex p-0.5 rounded-xl border border-slate-700 bg-slate-900/60 gap-1">
              <button
                type="button"
                onClick={() => store.setActivePhase("RADAR")}
                className={`px-2.5 py-1 rounded-lg font-extrabold transition ${
                  store.activePhase === "RADAR" ? "bg-sky-500 text-slate-950" : "text-slate-300 hover:text-white"
                }`}
              >
                📡 01 · RADAR (T-1 · P1)
              </button>
              <button
                type="button"
                onClick={() => store.setActivePhase("ESCUDO")}
                className={`px-2.5 py-1 rounded-lg font-extrabold transition ${
                  isEscudo ? "bg-amber-500 text-slate-950" : "text-slate-300 hover:text-white"
                }`}
              >
                🛡️ 02 · ESCUDO (T-0 · P2)
              </button>
              <button
                type="button"
                onClick={() => store.setActivePhase("BRUJULA")}
                className={`px-2.5 py-1 rounded-lg font-extrabold transition ${
                  isBrujula ? "bg-indigo-500 text-white" : "text-slate-300 hover:text-white"
                }`}
              >
                🧭 03 · BRÚJULA (T+1 · P1)
              </button>
              <button
                type="button"
                onClick={() => store.setActivePhase("DELTA")}
                className={`px-2.5 py-1 rounded-lg font-extrabold transition ${
                  isDelta ? "bg-emerald-500 text-slate-950" : "text-slate-300 hover:text-white"
                }`}
              >
                📐 04 · DELTA (T+2 · P2)
              </button>
            </div>
            <span className="px-2 py-1 rounded-lg border border-slate-700 text-[11px] text-slate-400 font-mono">
              EPSG:32616 · localhost:5433/merc
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <div className="inline-flex p-0.5 rounded-xl border border-slate-700 bg-slate-900/60">
              {(
                [
                  { id: "map", lbl: "🗺️ Mapa SIG" },
                  { id: "split", lbl: "🌗 Vista Dividida" },
                  { id: "dashboard", lbl: "📊 Dashboard" },
                ] as const
              ).map((v) => (
                <button
                  key={v.id}
                  type="button"
                  onClick={() => store.setViewMode(v.id)}
                  className={`px-2.5 py-1 rounded-lg font-bold transition ${
                    store.viewMode === v.id ? "bg-sky-500 text-slate-950" : "text-slate-400 hover:text-white"
                  }`}
                >
                  {v.lbl}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={onOpenImporterModal}
              className="px-2.5 py-1.5 rounded-lg border border-violet-500/50 bg-violet-500/15 font-bold hover:opacity-90"
            >
              📦 Importador / Cuarentena
            </button>
            <button
              type="button"
              onClick={onOpenSecurityModal}
              className="px-2.5 py-1.5 rounded-lg border border-emerald-500/50 bg-emerald-500/15 font-bold hover:opacity-90"
            >
              🛡️ Seguridad RBAC & Auditoría
            </button>
            <button
              type="button"
              onClick={() => store.setTheme(store.theme === "dark" ? "light" : "dark")}
              className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-semibold"
            >
              {store.theme === "dark" ? "🌙 Oscuro" : "☀️ Claro"}
            </button>
          </div>
        </div>

        <div className="pt-2 border-t border-slate-800 grid grid-cols-1 lg:grid-cols-12 gap-2 items-center">
          {/* Omnibox Multi-Municipio (340 municipios) */}
          <div className="lg:col-span-6 flex flex-wrap items-center gap-1.5">
            <span className="font-bold text-slate-400">Ámbito:</span>
            {pilotQuick.map((m) => {
              const on = store.codMuns.includes(m.cod_mun);
              return (
                <button
                  key={m.cod_mun}
                  type="button"
                  onClick={() => store.toggleMun(m.cod_mun)}
                  className={`px-2 py-1 rounded-full font-bold border transition ${
                    on ? "border-sky-400 bg-sky-500/20 text-sky-300" : "border-slate-700 text-slate-400"
                  }`}
                >
                  {on ? "✓" : "+"} {m.municipio} [{m.cod_mun}]
                </button>
              );
            })}
            <button
              type="button"
              onClick={() => setOmniOpen(true)}
              className="px-2 py-1 rounded-lg border border-slate-700 font-mono text-[11px] hover:border-sky-400"
            >
              🔎 340 Mun ({store.codMuns.length} act.)
            </button>
          </div>

          {/* Evento Rector */}
          <div className="lg:col-span-3">
            <select
              value={store.eventoId}
              onChange={(e) => store.setEventoId(e.target.value)}
              className="w-full px-2 py-1 rounded-lg border border-slate-700 bg-slate-900/70 font-semibold truncate"
            >
              {eventos.map((ev) => (
                <option key={ev.evento_id} value={ev.evento_id}>
                  {ev.evento_id} · {ev.flujo}
                </option>
              ))}
            </select>
          </div>

          {/* RBAC 4 Roles + Candado PII TTL 15 min */}
          <div className="lg:col-span-3 flex flex-wrap items-center justify-end gap-1.5">
            <select
              value={store.user?.rol || "analista_tecnico"}
              onChange={(e) => handleRoleSwitch(e.target.value as RoleType)}
              className="px-2 py-1 rounded-lg border border-slate-700 bg-slate-900/70 font-semibold"
            >
              <option value="visualizador">👁️ visualizador (Sin POINT)</option>
              <option value="analista_tecnico">🛠️ analista_tecnico</option>
              <option value="validador_pii">🛡️ validador_pii (TTL 15m)</option>
              <option value="admin">⚙️ admin (Sin auto-PII)</option>
            </select>

            {store.user?.rol === "analista_tecnico" && (
              <select
                value={store.user.institucion}
                onChange={(e) => handleInstSwitch(e.target.value as "MIDES" | "CONRED")}
                className="px-2 py-1 rounded-lg border border-slate-700 bg-slate-900 font-mono font-bold"
              >
                <option value="MIDES">MIDES</option>
                <option value="CONRED">CONRED</option>
              </select>
            )}

            {store.user?.rol === "validador_pii" &&
              (store.user.pii_unlocked ? (
                <button
                  type="button"
                  onClick={handleLockPii}
                  className="px-2.5 py-1 rounded-lg font-bold bg-rose-600 text-white font-mono"
                >
                  🔒 Bloquear ({countdown})
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => setPiiModalOpen(true)}
                  className="px-2.5 py-1 rounded-lg font-bold border border-amber-500/60 bg-amber-500/15 text-amber-300"
                >
                  🔓 Desbloquear PII
                </button>
              ))}
          </div>
        </div>
      </header>

      {/* Modal Omnibox 340 Municipios */}
      {omniOpen && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4">
          <div className="merc-panel w-full max-w-3xl max-h-[85vh] flex flex-col p-4 space-y-3 text-xs">
            <div className="flex items-center justify-between border-b border-slate-800 pb-2">
              <h3 className="font-bold text-sm">🗺️ Omnibox Nacional — public.territorio_municipios (340 Municipios INE)</h3>
              <button type="button" onClick={() => setOmniOpen(false)} className="px-2 py-1 rounded border border-slate-700 font-bold">
                ✕
              </button>
            </div>
            <div className="flex flex-wrap gap-2">
              <input
                type="search"
                value={omniQuery}
                onChange={(e) => setOmniQuery(e.target.value)}
                placeholder="Buscar por cod_mun, municipio o departamento (ej. 0206 Sansare, 1909 La Unión)..."
                className="flex-1 px-3 py-1.5 rounded-lg border border-slate-700 bg-slate-900"
              />
              <button
                type="button"
                onClick={() => {
                  store.setCodMuns(["1607", "1909", "2211"]);
                  setOmniOpen(false);
                }}
                className="px-3 py-1.5 rounded-lg font-bold bg-sky-500 text-slate-950"
              >
                ✓ Activar 3 Pilotos (29,877 hog. RSH)
              </button>
            </div>
            <div className="overflow-y-auto flex-1">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-slate-800 text-slate-400">
                    <th className="py-1.5 px-2">cod_mun</th>
                    <th className="py-1.5 px-2">Municipio · Departamento</th>
                    <th className="py-1.5 px-2 text-right">rsh_hogares / rsh_personas</th>
                    <th className="py-1.5 px-2 text-right">Ámbito</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {filteredOmni.slice(0, 80).map((m) => {
                    const active = store.codMuns.includes(m.cod_mun);
                    return (
                      <tr key={m.cod_mun}>
                        <td className="py-1.5 px-2 font-mono font-bold">{m.cod_mun}</td>
                        <td className="py-1.5 px-2">
                          {m.municipio} <span className="text-slate-400">· {m.departamento}</span>
                        </td>
                        <td className="py-1.5 px-2 text-right font-mono">
                          {m.hogares_rsh > 0 ? `${m.hogares_rsh.toLocaleString()} / ${m.personas_rsh.toLocaleString()}` : "Catálogo Nacional"}
                        </td>
                        <td className="py-1.5 px-2 text-right">
                          <button
                            type="button"
                            onClick={() => store.toggleMun(m.cod_mun)}
                            className={`px-2 py-0.5 rounded border font-bold ${
                              active ? "bg-sky-500 text-slate-950 border-sky-500" : "border-slate-700"
                            }`}
                          >
                            {active ? "✓ Activo" : "+ Activar"}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* Modal Desbloqueo PII TTL 15 min */}
      {piiModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4">
          <form onSubmit={handleUnlockPii} className="merc-panel w-full max-w-lg p-4 space-y-3 text-xs">
            <div className="flex items-center justify-between border-b border-slate-800 pb-2">
              <h3 className="font-bold text-sm">🛡️ Desbloqueo Nominal Auditado (TTL = 15 min · Ley PINA)</h3>
              <button type="button" onClick={() => setPiiModalOpen(false)} className="px-2 py-1 rounded border border-slate-700">✕</button>
            </div>
            <p className="text-slate-400">
              Registra oficio en <code>public.auditoria_eventos</code> (<code>APPEND-ONLY</code>). Los menores (<code>****MENOR****</code>) permanecen protegidos por Ley PINA.
            </p>
            <label className="block space-y-1">
              <span className="font-bold">Oficio / Expediente *</span>
              <input value={oficio} onChange={(e) => setOficio(e.target.value)} required className="w-full px-2.5 py-1.5 rounded border border-slate-700 bg-slate-900 font-mono" />
            </label>
            <label className="block space-y-1">
              <span className="font-bold">Motivo Operativo *</span>
              <input value={motivo} onChange={(e) => setMotivo(e.target.value)} required className="w-full px-2.5 py-1.5 rounded border border-slate-700 bg-slate-900" />
            </label>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setPiiModalOpen(false)} className="px-3 py-1.5 rounded border border-slate-700">Cancelar</button>
              <button type="submit" className="px-3.5 py-1.5 rounded font-bold bg-amber-500 text-slate-950">🔓 Autorizar TTL 15:00</button>
            </div>
          </form>
        </div>
      )}
    </>
  );
};
