import React, { useEffect, useRef, useState } from "react";
import { formatCompactMeters, getBufferMeters, useMercStore } from "../store/useMercStore";
import type { HazardBufferMap, ThreatType } from "../types/merc";

const BUFFER_PRESETS: Array<{ meters: number; label: string }> = [
  { meters: 0, label: "0m" },
  { meters: 500, label: "500m" },
  { meters: 1000, label: "1km" },
  { meters: 2000, label: "2km" },
  { meters: 5000, label: "5km" },
];

const HAZARD_META: Array<{ key: ThreatType; icon: string; label: string; colorCls: string; accentCls: string }> = [
  { key: "INUNDACION", icon: "🌊", label: "Inundación", colorCls: "text-sky-400", accentCls: "accent-sky-400" },
  { key: "DESLIZAMIENTO", icon: "⛰️", label: "Deslizamiento", colorCls: "text-orange-400", accentCls: "accent-orange-400" },
  { key: "SEQUIA", icon: "☀️", label: "Sequía", colorCls: "text-yellow-400", accentCls: "accent-yellow-400" },
  { key: "SISMO", icon: "🌋", label: "Sismo", colorCls: "text-purple-400", accentCls: "accent-purple-400" },
];

const TECH_PRESET_M: HazardBufferMap = {
  INUNDACION: 1000,
  DESLIZAMIENTO: 500,
  SEQUIA: 0,
  SISMO: 1500,
};

export const BufferSmartControl: React.FC = () => {
  const store = useMercStore();
  const [open, setOpen] = useState(false);
  const [draftVal, setDraftVal] = useState<number>(store.bufferVal);
  const [draftHazards, setDraftHazards] = useState<HazardBufferMap>(store.hazardBuffersM);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  const currentMeters = getBufferMeters(store.bufferVal, store.bufferUnit);
  const maxVal = store.bufferUnit === "km" ? 25 : 25000;
  const fineStep = store.bufferUnit === "km" ? 0.25 : 250;
  const sliderStep = store.bufferUnit === "km" ? 0.1 : 50;

  useEffect(() => {
    setDraftVal(store.bufferVal);
  }, [store.bufferVal, store.bufferUnit]);

  useEffect(() => {
    setDraftHazards(store.hazardBuffersM);
  }, [store.hazardBuffersM]);

  useEffect(() => {
    if (!open) return;
    const onDocDown = (ev: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(ev.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDocDown);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const applyMeters = (meters: number) => {
    const val = store.bufferUnit === "km" ? Number((meters / 1000).toFixed(3)) : meters;
    store.setBuffer(val, store.bufferUnit);
  };

  const commitValue = (rawVal: number) => {
    const clamped = Math.max(0, Math.min(maxVal, Number.isFinite(rawVal) ? rawVal : 0));
    const rounded = store.bufferUnit === "km" ? Number(clamped.toFixed(2)) : Math.round(clamped);
    setDraftVal(rounded);
    store.setBuffer(rounded, store.bufferUnit);
  };

  const switchUnit = (nextUnit: "m" | "km") => {
    if (nextUnit === store.bufferUnit) return;
    const meters = getBufferMeters(draftVal, store.bufferUnit);
    const converted = nextUnit === "km" ? Number((meters / 1000).toFixed(3)) : meters;
    setDraftVal(converted);
    store.setBuffer(converted, nextUnit);
  };

  const metersToUnit = (m: number) => (store.bufferUnit === "km" ? Number((m / 1000).toFixed(2)) : Math.round(m));
  const unitToMeters = (uVal: number) => {
    const clamped = Math.max(0, Math.min(maxVal, Number.isFinite(uVal) ? uVal : 0));
    return store.bufferUnit === "km" ? Math.round(clamped * 1000) : Math.round(clamped);
  };

  const hb = store.hazardBuffersM;

  return (
    <div ref={wrapRef} className="relative inline-flex items-center">
      <div className="inline-flex flex-wrap items-center rounded-xl border border-slate-700 bg-slate-900/80 p-0.5 gap-0.5 text-[11px]">
        <span className="px-2 font-bold text-slate-400 select-none">🎯 Buffer:</span>

        <button
          type="button"
          onClick={() => {
            const next = !store.bufferPerHazard;
            store.setBufferPerHazard(next);
            if (next) setOpen(true);
          }}
          title="Alternar entre buffer uniforme o radio independiente por tipo de amenaza"
          className={`px-2 py-0.5 rounded-lg font-extrabold transition ${
            store.bufferPerHazard
              ? "bg-amber-400 text-slate-950"
              : "text-slate-300 hover:bg-slate-800 border border-slate-700/70"
          }`}
        >
          ⚡ Por Amenaza
        </button>

        {!store.bufferPerHazard ? (
          <>
            {BUFFER_PRESETS.map((p) => {
              const active = currentMeters === p.meters;
              return (
                <button
                  key={p.meters}
                  type="button"
                  onClick={() => applyMeters(p.meters)}
                  title={p.meters === 0 ? "Solo Núcleo Directo (0 m)" : `Radio de buffer ${p.label}`}
                  className={`px-2 py-0.5 rounded-lg font-mono font-bold transition ${
                    active
                      ? p.meters === 0
                        ? "bg-sky-400 text-slate-950"
                        : "bg-orange-400 text-slate-950"
                      : "text-slate-300 hover:bg-slate-800"
                  }`}
                >
                  {p.label}
                </button>
              );
            })}

            <button
              type="button"
              onClick={() => setOpen((v) => !v)}
              className={`ml-0.5 px-2.5 py-0.5 rounded-lg border font-mono font-extrabold transition ${
                open
                  ? "border-orange-400 bg-orange-500/25 text-orange-200"
                  : "border-slate-700 bg-slate-950/70 text-orange-300 hover:border-orange-400"
              }`}
              title="Abrir slider y ajuste exacto m/km"
            >
              {store.bufferVal} {store.bufferUnit} ▾
            </button>
          </>
        ) : (
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            className={`ml-0.5 px-2.5 py-0.5 rounded-lg border font-mono font-bold transition ${
              open
                ? "border-amber-400 bg-amber-500/20 text-amber-200"
                : "border-slate-700 bg-slate-950/70 text-slate-200 hover:border-amber-400"
            }`}
            title="Configurar niveles de buffer por cada tipo de amenaza"
          >
            🌊 {formatCompactMeters(hb.INUNDACION)} · ⛰️ {formatCompactMeters(hb.DESLIZAMIENTO)} · ☀️{" "}
            {formatCompactMeters(hb.SEQUIA)} · 🌋 {formatCompactMeters(hb.SISMO)} ▾
          </button>
        )}
      </div>

      {open && (
        <div className="absolute left-0 top-full mt-1.5 z-40 w-80 sm:w-96 merc-panel border border-orange-500/45 shadow-2xl p-3 space-y-2.5 text-xs bg-slate-950/95">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
            <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5 text-[11px] font-bold">
              <button
                type="button"
                onClick={() => store.setBufferPerHazard(false)}
                className={`px-2.5 py-0.5 rounded-md transition ${
                  !store.bufferPerHazard ? "bg-orange-400 text-slate-950" : "text-slate-400 hover:text-white"
                }`}
              >
                Uniforme
              </button>
              <button
                type="button"
                onClick={() => store.setBufferPerHazard(true)}
                className={`px-2.5 py-0.5 rounded-md transition ${
                  store.bufferPerHazard ? "bg-amber-400 text-slate-950" : "text-slate-400 hover:text-white"
                }`}
              >
                Por Amenaza
              </button>
            </div>

            <div className="inline-flex rounded-lg border border-slate-700 bg-slate-900 p-0.5 font-mono text-[11px] font-bold">
              {(["m", "km"] as const).map((u) => (
                <button
                  key={u}
                  type="button"
                  onClick={() => switchUnit(u)}
                  className={`px-2 py-0.5 rounded-md transition ${
                    store.bufferUnit === u ? "bg-orange-400 text-slate-950" : "text-slate-400 hover:text-white"
                  }`}
                >
                  {u}
                </button>
              ))}
            </div>
          </div>

          {!store.bufferPerHazard ? (
            <>
              <div className="space-y-1">
                <div className="flex justify-between font-mono text-[11px]">
                  <span className="text-slate-400">0 {store.bufferUnit} (Núcleo)</span>
                  <span className="font-black text-orange-300">
                    {draftVal} {store.bufferUnit} ({getBufferMeters(draftVal, store.bufferUnit).toLocaleString()} m)
                  </span>
                  <span className="text-slate-400">
                    {maxVal.toLocaleString()} {store.bufferUnit}
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={maxVal}
                  step={sliderStep}
                  value={draftVal}
                  onChange={(e) => setDraftVal(Number(e.target.value))}
                  onMouseUp={(e) => commitValue(Number((e.target as HTMLInputElement).value))}
                  onTouchEnd={(e) => commitValue(Number((e.target as HTMLInputElement).value))}
                  onKeyUp={(e) => commitValue(Number((e.target as HTMLInputElement).value))}
                  className="w-full accent-orange-400 cursor-pointer"
                />
              </div>

              <div className="flex items-center justify-between gap-1.5 pt-1 border-t border-slate-800">
                <span className="text-[11px] text-slate-400 font-semibold">Exacto:</span>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => commitValue(draftVal - fineStep)}
                    className="px-2 py-1 rounded border border-slate-700 font-bold hover:border-orange-400"
                  >
                    −
                  </button>
                  <input
                    type="number"
                    min={0}
                    max={maxVal}
                    step={sliderStep}
                    value={draftVal}
                    onChange={(e) => setDraftVal(Number(e.target.value) || 0)}
                    onBlur={() => commitValue(draftVal)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        commitValue(draftVal);
                        setOpen(false);
                      }
                    }}
                    className="w-20 px-2 py-1 rounded border border-slate-700 bg-slate-900 font-mono font-bold text-center text-slate-100"
                  />
                  <button
                    type="button"
                    onClick={() => commitValue(draftVal + fineStep)}
                    className="px-2 py-1 rounded border border-slate-700 font-bold hover:border-orange-400"
                  >
                    +
                  </button>
                </div>
              </div>
            </>
          ) : (
            <div className="space-y-2.5">
              {HAZARD_META.map((hm) => {
                const mVal = draftHazards[hm.key];
                const uVal = metersToUnit(mVal);
                return (
                  <div key={hm.key} className="p-2 rounded-lg border border-slate-800 bg-slate-900/60 space-y-1">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className={`font-bold ${hm.colorCls}`}>
                        {hm.icon} {hm.label}
                      </span>
                      <span className="font-mono font-extrabold text-slate-200">
                        {uVal} {store.bufferUnit}{" "}
                        <span className="text-slate-400 font-normal">({mVal.toLocaleString()} m)</span>
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <input
                        type="range"
                        min={0}
                        max={maxVal}
                        step={sliderStep}
                        value={uVal}
                        onChange={(e) =>
                          setDraftHazards((prev) => ({
                            ...prev,
                            [hm.key]: unitToMeters(Number(e.target.value)),
                          }))
                        }
                        onMouseUp={(e) =>
                          store.setHazardBufferMeters(hm.key, unitToMeters(Number((e.target as HTMLInputElement).value)))
                        }
                        onTouchEnd={(e) =>
                          store.setHazardBufferMeters(hm.key, unitToMeters(Number((e.target as HTMLInputElement).value)))
                        }
                        onKeyUp={(e) =>
                          store.setHazardBufferMeters(hm.key, unitToMeters(Number((e.target as HTMLInputElement).value)))
                        }
                        className={`flex-1 cursor-pointer ${hm.accentCls}`}
                      />
                      <input
                        type="number"
                        min={0}
                        max={maxVal}
                        step={sliderStep}
                        value={uVal}
                        onChange={(e) =>
                          setDraftHazards((prev) => ({
                            ...prev,
                            [hm.key]: unitToMeters(Number(e.target.value) || 0),
                          }))
                        }
                        onBlur={() => store.setHazardBufferMeters(hm.key, draftHazards[hm.key])}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            store.setHazardBufferMeters(hm.key, draftHazards[hm.key]);
                          }
                        }}
                        className="w-16 px-1.5 py-0.5 rounded border border-slate-700 bg-slate-950 font-mono text-[11px] font-bold text-center text-slate-100"
                      />
                      <button
                        type="button"
                        onClick={() => {
                          setDraftHazards((prev) => ({ ...prev, [hm.key]: 0 }));
                          store.setHazardBufferMeters(hm.key, 0);
                        }}
                        className="px-1.5 py-0.5 rounded border border-slate-700 font-mono text-[10px] text-slate-300 hover:border-sky-400"
                        title="Solo núcleo (0 m)"
                      >
                        0m
                      </button>
                    </div>
                  </div>
                );
              })}

              <div className="flex flex-wrap items-center justify-between gap-1.5 pt-1 border-t border-slate-800 text-[10px]">
                <button
                  type="button"
                  onClick={() => {
                    setDraftHazards(TECH_PRESET_M);
                    store.setAllHazardBuffersMeters(TECH_PRESET_M);
                  }}
                  className="px-2 py-1 rounded border border-amber-500/50 bg-amber-500/15 text-amber-200 font-bold hover:opacity-90"
                >
                  📐 Técnico
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const m = currentMeters;
                    const eq: HazardBufferMap = { INUNDACION: m, DESLIZAMIENTO: m, SEQUIA: m, SISMO: m };
                    setDraftHazards(eq);
                    store.setAllHazardBuffersMeters(eq);
                  }}
                  className="px-2 py-1 rounded border border-slate-700 font-bold text-slate-200 hover:border-orange-400"
                >
                  🟰 Igualar a {store.bufferVal}
                  {store.bufferUnit}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    const zeros: HazardBufferMap = { INUNDACION: 0, DESLIZAMIENTO: 0, SEQUIA: 0, SISMO: 0 };
                    setDraftHazards(zeros);
                    store.setAllHazardBuffersMeters(zeros);
                  }}
                  className="px-2 py-1 rounded border border-slate-700 font-bold text-slate-300 hover:border-sky-400"
                >
                  0m Todos
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
