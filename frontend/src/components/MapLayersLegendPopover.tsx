import React from "react";
import { useMercStore } from "../store/useMercStore";
import type { DrawnShapeItem, MapLayerKey } from "../types/merc";

interface MapLayersLegendPopoverProps {
  shapes: DrawnShapeItem[];
  onDeleteShape: (trazoId: number) => void;
  onClearTemporales: () => void;
  onClose: () => void;
}

const LAYER_LEGEND_ITEMS: Array<{
  key: MapLayerKey;
  title: string;
  desc: string;
  swatch: React.ReactNode;
}> = [
  {
    key: "amenazas",
    title: "Amenazas Oficiales (ESC)",
    desc: "ALTA (#e11d48) · MEDIA (#ea580c) · BAJA (#2563eb)",
    swatch: (
      <span className="inline-flex items-center gap-0.5">
        <span className="w-2.5 h-2.5 rounded-sm bg-rose-600 inline-block" />
        <span className="w-2.5 h-2.5 rounded-sm bg-orange-600 inline-block" />
        <span className="w-2.5 h-2.5 rounded-sm bg-blue-600 inline-block" />
      </span>
    ),
  },
  {
    key: "amenazas_usuario",
    title: "Dibujo / WFS / Shapefile",
    desc: "Contorno cian punteado · Severidad y Temporal/Permanente",
    swatch: <span className="w-4 h-3 rounded-sm border-2 border-dashed border-cyan-300 bg-rose-500/40 inline-block" />,
  },
  {
    key: "buffers",
    title: "Anillo de Buffer (m/km)",
    desc: "Área perimetral fuera del núcleo (ST_Difference)",
    swatch: <span className="w-4 h-3 rounded-sm border border-dashed border-orange-400 bg-orange-500/20 inline-block" />,
  },
  {
    key: "h3_hotspots",
    title: "Hotspots Densidad H3 (3D)",
    desc: "Hexágonos res. 7 · Altura proporcional a hogares",
    swatch: (
      <span className="inline-flex items-center gap-0.5">
        <span className="w-2.5 h-2.5 rounded-sm bg-sky-400 inline-block" />
        <span className="w-2.5 h-2.5 rounded-sm bg-amber-400 inline-block" />
        <span className="w-2.5 h-2.5 rounded-sm bg-rose-500 inline-block" />
      </span>
    ),
  },
  {
    key: "hogares_points",
    title: "Viviendas RSH (rsh_hogares)",
    desc: "Puntos de hogar coloreados por severidad dominante",
    swatch: (
      <span className="inline-flex items-center gap-1">
        <span className="w-2.5 h-2.5 rounded-full bg-rose-500 border border-white inline-block" />
        <span className="w-2.5 h-2.5 rounded-full bg-orange-400 border border-white inline-block" />
      </span>
    ),
  },
  {
    key: "albergues",
    title: "Albergues (Semáforo)",
    desc: "Turquesa = ✓ Apto Esfera · Rojo = ✕ En zona de riesgo",
    swatch: (
      <span className="inline-flex items-center gap-1">
        <span className="w-3 h-3 rounded-full bg-teal-600 border border-white inline-block" />
        <span className="w-3 h-3 rounded-full bg-red-600 border border-white inline-block" />
      </span>
    ),
  },
  {
    key: "red_medica",
    title: "Red Médica de Apoyo",
    desc: "Hospitales, CAIMI, centros y puestos de salud",
    swatch: <span className="w-3 h-3 rounded-full bg-teal-400 border border-white inline-block" />,
  },
  {
    key: "lugares_poblados",
    title: "Poblados INE",
    desc: "Polígonos oficiales INE (poblados_ine) · Etiqueta discreta",
    swatch: <span className="w-4 h-3 rounded-sm border border-dashed border-indigo-400 bg-indigo-500/15 inline-block" />,
  },
  {
    key: "cultivos",
    title: "Cultivos [Dato Demo]",
    desc: "Parcelas agrícolas evaluadas por ST_Intersection",
    swatch: <span className="w-4 h-3 rounded-sm border border-teal-400 bg-emerald-500/35 inline-block" />,
  },
  {
    key: "rios",
    title: "Red Hidrográfica (Ríos)",
    desc: "Cauces reales (public.rios) recortados al ámbito",
    swatch: <span className="w-4 h-0.5 bg-sky-400 inline-block" />,
  },
  {
    key: "municipios",
    title: "Límite Municipal (INE)",
    desc: "Perímetro censal de municipios seleccionados",
    swatch: <span className="w-4 h-3 rounded-sm border border-dashed border-sky-400 inline-block" />,
  },
];

export const MapLayersLegendPopover: React.FC<MapLayersLegendPopoverProps> = ({
  shapes,
  onDeleteShape,
  onClearTemporales,
  onClose,
}) => {
  const store = useMercStore();
  const tempCount = shapes.filter((s) => s.persistencia === "TEMPORAL").length;

  return (
    <div className="merc-panel border border-sky-500/40 shadow-2xl p-3 space-y-2.5 text-[11px] bg-slate-950/95">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
        <div>
          <div className="font-extrabold text-xs text-sky-300">🗂️ Gestor de Capas y Leyenda Cartográfica (EPSG:32616)</div>
          <div className="text-[10px] text-slate-400">Enciende o apaga cada capa del mapa y consulta su simbología exacta.</div>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => store.setAllLayersVisibility(true)}
            className="px-2 py-1 rounded border border-slate-700 hover:border-sky-400 font-semibold"
          >
            Mostrar todas
          </button>
          <button
            type="button"
            onClick={() => store.setAllLayersVisibility(false)}
            className="px-2 py-1 rounded border border-slate-700 hover:border-rose-400 font-semibold"
          >
            Ocultar todas
          </button>
          <label className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-700 cursor-pointer">
            <input
              type="checkbox"
              checked={store.miniLegendVisible}
              onChange={(e) => store.setMiniLegendVisible(e.target.checked)}
            />
            <span>Mini-leyenda fija</span>
          </label>
          <button type="button" onClick={onClose} className="px-2 py-1 rounded border border-slate-700 font-bold">
            ✕
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-1.5">
        {LAYER_LEGEND_ITEMS.map((item) => {
          const on = store.layerVisibility[item.key];
          const hiddenRbac = item.key === "hogares_points" && store.user?.rol === "visualizador";
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => store.toggleLayerVisibility(item.key)}
              className={`flex items-center justify-between gap-2 p-2 rounded-lg border text-left transition ${
                on && !hiddenRbac
                  ? "border-slate-700 bg-slate-900/75 hover:border-sky-400"
                  : "border-slate-800/70 bg-slate-950/50 opacity-55"
              }`}
            >
              <div className="flex items-center gap-2 min-w-0">
                <div className="w-7 flex items-center justify-center shrink-0">{item.swatch}</div>
                <div className="min-w-0">
                  <div className="font-bold truncate text-slate-100">
                    {item.title} {hiddenRbac && <span className="text-rose-400">(RBAC oculto)</span>}
                  </div>
                  <div className="text-[10px] text-slate-400 truncate">{item.desc}</div>
                </div>
              </div>
              <span
                className={`px-1.5 py-0.5 rounded font-mono text-[10px] font-bold shrink-0 ${
                  on && !hiddenRbac ? "bg-emerald-500/20 text-emerald-300" : "bg-slate-800 text-slate-400"
                }`}
              >
                {on && !hiddenRbac ? "ON" : "OFF"}
              </span>
            </button>
          );
        })}
      </div>

      {/* Capas cargadas por Usuario (Dibujo / WFS / Shapefile) */}
      <div className="pt-2 border-t border-slate-800 space-y-1.5">
        <div className="flex items-center justify-between">
          <span className="font-bold text-slate-300">
            Capas Cargadas en RADAR ({shapes.length}) · Dibujo SIG, WFS y Shapefile
          </span>
          {tempCount > 0 && (
            <button
              type="button"
              onClick={onClearTemporales}
              className="px-2 py-0.5 rounded bg-amber-500/20 border border-amber-500/50 text-amber-300 font-bold hover:opacity-90"
            >
              🧹 Limpiar Temporales ({tempCount})
            </button>
          )}
        </div>
        {shapes.length === 0 ? (
          <div className="text-[10px] text-slate-400">No hay trazos manuales, WFS ni Shapefiles cargados en esta sesión.</div>
        ) : (
          <div className="max-h-28 overflow-y-auto grid grid-cols-1 md:grid-cols-2 gap-1.5">
            {shapes.map((s) => (
              <div
                key={s.trazo_id}
                className="flex items-center justify-between gap-2 px-2 py-1 rounded border border-slate-800 bg-slate-900/60"
              >
                <div className="min-w-0">
                  <div className="font-semibold truncate text-slate-100">
                    #{s.trazo_id} {s.nombre}
                  </div>
                  <div className="text-[10px] text-slate-400 font-mono truncate">
                    {s.modo_dibujo.toUpperCase()} · {s.tipo_amenaza} · {s.nivel_severidad} ·{" "}
                    <span className={s.persistencia === "TEMPORAL" ? "text-amber-300" : "text-emerald-300"}>
                      {s.persistencia}
                    </span>
                    {s.crs_origen ? ` · ${s.crs_origen}→32616` : ""}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => onDeleteShape(s.trazo_id)}
                  className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-400 font-bold hover:bg-rose-500/30 shrink-0"
                  title="Eliminar capa"
                >
                  ✕
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
