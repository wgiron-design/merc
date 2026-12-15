import React, { useRef, useState } from "react";
import { apiFetch } from "../api/client";
import { getThreatBufferMeters, useMercStore } from "../store/useMercStore";
import type { DrawnShapeItem, DrawTool, ThreatType } from "../types/merc";
import { MapLayersLegendPopover } from "./MapLayersLegendPopover";
import { MercSpinner } from "./MercLoader";

interface MapGisToolbarProps {
  draftPtsCount: number;
  shapes: DrawnShapeItem[];
  onCloseDraft: () => void;
  onUndoDraftPoint: () => void;
  onCancelDraft: () => void;
  onOpenExactCoordModal: () => void;
  onDeleteShape: (trazoId: number) => void;
  onClearTemporales: () => void;
}

export const MapGisToolbar: React.FC<MapGisToolbarProps> = ({
  draftPtsCount,
  shapes,
  onCloseDraft,
  onUndoDraftPoint,
  onCancelDraft,
  onOpenExactCoordModal,
  onDeleteShape,
  onClearTemporales,
}) => {
  const store = useMercStore();
  const bufMeters = getThreatBufferMeters(store, store.drawHazardType);
  const needs2D = store.drawTool !== "select";
  const effective3D = needs2D ? false : store.is3D;
  const tempCount = shapes.filter((s) => s.persistencia === "TEMPORAL").length;

  // WFS Connector local state
  const [wfsUrl, setWfsUrl] = useState("");
  const [wfsLayers, setWfsLayers] = useState<Array<{ name: string; title: string; default_crs?: string | null }>>([]);
  const [wfsSelectedLayer, setWfsSelectedLayer] = useState("");
  const [wfsExploring, setWfsExploring] = useState(false);
  const [wfsConnecting, setWfsConnecting] = useState(false);

  // Shapefile local state
  const shapeInputRef = useRef<HTMLInputElement | null>(null);
  const [shapeFiles, setShapeFiles] = useState<File[]>([]);
  const [shapeDragActive, setShapeDragActive] = useState(false);
  const [shapeUploading, setShapeUploading] = useState(false);
  const [clipToMuns, setClipToMuns] = useState(true);

  const applySelectedShapeFiles = (picked: File[]) => {
    if (picked.length === 0) return;
    setShapeFiles(picked);
    if (!store.drawName.trim()) {
      store.setDrawName(`Shape ${picked[0].name.replace(/\.[^.]+$/, "")}`);
    }
  };

  const ensureEditAllowed = () => {
    if (store.user?.rol === "visualizador") {
      store.showToast("🔒 RBAC: El rol 'visualizador' no puede dibujar ni importar capas al mapa.", "error");
      return false;
    }
    return true;
  };

  const handleSelectDrawTool = (tool: DrawTool) => {
    if (tool !== "select" && !ensureEditAllowed()) return;
    onCancelDraft();
    store.setDrawTool(tool);
  };

  const handleTogglePanel = (panel: "wfs" | "shape") => {
    if (!ensureEditAllowed()) return;
    onCancelDraft();
    store.setGisPanel(store.gisPanel === panel ? "none" : panel);
    store.setLegendOpen(false);
  };

  const handleExploreWfs = async () => {
    if (!wfsUrl.trim()) {
      store.showToast("Ingresa la URL del servicio WFS primero.", "warn");
      return;
    }
    setWfsExploring(true);
    try {
      const res = await apiFetch<{ preselected_type?: string | null; layers: Array<{ name: string; title: string; default_crs?: string | null }> }>(
        "/api/importer/wfs/capabilities",
        {
          method: "POST",
          body: JSON.stringify({ connection_url: wfsUrl.trim() }),
        }
      );
      setWfsLayers(res.layers || []);
      const picked = res.preselected_type || res.layers?.[0]?.name || "";
      setWfsSelectedLayer(picked);
      if (!store.drawName.trim() && picked) {
        store.setDrawName(`WFS ${picked.split(":").pop()}`);
      }
      store.showToast(`🌐 WFS explorado: ${res.layers?.length || 0} capa(s) encontradas.`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    } finally {
      setWfsExploring(false);
    }
  };

  const handleConnectWfs = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!wfsUrl.trim()) {
      store.showToast("Ingresa el string/URL de conexión WFS.", "warn");
      return;
    }
    setWfsConnecting(true);
    try {
      const res = await apiFetch<any>("/api/importer/wfs/connect", {
        method: "POST",
        body: JSON.stringify({
          connection_url: wfsUrl.trim(),
          type_name: wfsSelectedLayer.trim() || null,
          nombre: store.drawName.trim() || `WFS ${wfsSelectedLayer || store.drawHazardType}`,
          tipo_amenaza: store.drawHazardType,
          nivel_severidad: store.drawSeverity,
          persistencia: store.drawPersistence,
          buffer_m: bufMeters,
          clip_to_muns: clipToMuns,
          cod_muns: store.codMuns,
        }),
      });
      store.setGisPanel("none");
      store.bumpRefresh();
      store.showToast(
        `🌐 WFS conectado (${res.features_importados} geom · ${res.crs_origen} → EPSG:32616 · ${store.drawPersistence}).`,
        "ok"
      );
    } catch (err: any) {
      store.showToast(err.message, "error");
    } finally {
      setWfsConnecting(false);
    }
  };

  const handleUploadShape = async (e: React.FormEvent) => {
    e.preventDefault();
    if (shapeFiles.length === 0) {
      store.showToast("Selecciona un archivo .zip (Shapefile) o los archivos .shp + .shx + .dbf + .prj.", "warn");
      return;
    }
    setShapeUploading(true);
    try {
      const fd = new FormData();
      fd.append("nombre", store.drawName.trim() || `Shape ${shapeFiles[0].name.replace(/\.[^.]+$/, "")}`);
      fd.append("tipo_amenaza", store.drawHazardType);
      fd.append("nivel_severidad", store.drawSeverity);
      fd.append("persistencia", store.drawPersistence);
      fd.append("buffer_m", String(bufMeters));
      fd.append("clip_to_muns", String(clipToMuns));
      fd.append("cod_muns", store.codMuns.join(","));
      shapeFiles.forEach((f) => fd.append("files", f));

      const res = await apiFetch<any>("/api/importer/shape/upload", {
        method: "POST",
        body: fd,
      });
      setShapeFiles([]);
      store.setGisPanel("none");
      store.bumpRefresh();
      store.showToast(
        `📂 Shapefile cargado (${res.features_importados} geom · ${res.crs_origen} → EPSG:32616 · ${store.drawPersistence}).`,
        "ok"
      );
    } catch (err: any) {
      store.showToast(err.message, "error");
    } finally {
      setShapeUploading(false);
    }
  };

  const showUnifiedDrawer = store.drawTool !== "select" || store.gisPanel !== "none";

  return (
    <div className="space-y-2 text-[11px]">
      {/* Barra SIG Externa de 1 línea: 0% obstrucción sobre el mapa */}
      <div className="merc-panel p-2 flex flex-wrap items-center justify-between gap-2">
        {/* Filtro de amenaza + Vista 3D/2D */}
        <div className="flex flex-wrap items-center gap-1">
          {(
            [
              { id: "ALL", lbl: "🌐 Todas" },
              { id: "INUNDACION", lbl: "🌊 Inund." },
              { id: "DESLIZAMIENTO", lbl: "⛰️ Desliz." },
              { id: "SEQUIA", lbl: "☀️ Sequía" },
              { id: "SISMO", lbl: "🌋 Sismo" },
            ] as const
          ).map((hz) => (
            <button
              key={hz.id}
              type="button"
              onClick={() => store.setHazardFilter(hz.id)}
              className={`px-2 py-1 rounded-lg font-bold transition ${
                store.hazardFilter === hz.id
                  ? "bg-sky-400 text-slate-950"
                  : "border border-slate-700/80 text-slate-300 hover:border-sky-400"
              }`}
            >
              {hz.lbl}
            </button>
          ))}

          <button
            type="button"
            onClick={() => {
              if (needs2D) {
                onCancelDraft();
                store.setDrawTool("select");
                store.setIs3D(true);
              } else {
                store.setIs3D(!store.is3D);
              }
            }}
            className={`ml-1 px-2 py-1 rounded-lg font-bold border transition ${
              effective3D
                ? "border-sky-400 bg-sky-500/20 text-sky-300"
                : "border-slate-700 text-slate-300 hover:border-sky-400"
            }`}
            title="Alternar vista 3D H3 vs 2D Cenital"
          >
            {effective3D ? "🏔️ 3D H3" : needs2D ? "📐 2D Auto" : "📐 2D"}
          </button>
        </div>

        {/* Grupo Trazar SIG + Conectar WFS + Agregar Shape + Limpiar Temp + Capas/Leyenda */}
        <div className="flex flex-wrap items-center gap-1">
          <span className="text-[10px] font-extrabold uppercase text-slate-400 mr-0.5">Trazar:</span>
          {(
            [
              { id: "select", lbl: "↖ Navegar" },
              { id: "poly_reg", lbl: "▭ Rect." },
              { id: "poly_irr", lbl: "⬠ Polígono" },
              { id: "coord", lbl: "◎ Punto" },
              { id: "line", lbl: "╱ Línea" },
            ] as const
          ).map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => handleSelectDrawTool(t.id)}
              className={`px-2 py-1 rounded-lg font-bold transition ${
                store.drawTool === t.id && store.gisPanel === "none"
                  ? "bg-amber-400 text-slate-950"
                  : "border border-slate-700/80 text-slate-200 hover:border-amber-400"
              }`}
            >
              {t.lbl}
            </button>
          ))}

          <button
            type="button"
            onClick={() => handleTogglePanel("wfs")}
            className={`ml-1 px-2.5 py-1 rounded-lg font-bold border transition ${
              store.gisPanel === "wfs"
                ? "border-cyan-400 bg-cyan-400 text-slate-950"
                : "border-cyan-500/50 bg-cyan-500/15 text-cyan-300 hover:bg-cyan-500/25"
            }`}
          >
            🌐 Conectar WFS
          </button>

          <button
            type="button"
            onClick={() => handleTogglePanel("shape")}
            className={`px-2.5 py-1 rounded-lg font-bold border transition ${
              store.gisPanel === "shape"
                ? "border-violet-400 bg-violet-400 text-slate-950"
                : "border-violet-500/50 bg-violet-500/15 text-violet-300 hover:bg-violet-500/25"
            }`}
          >
            📂 Agregar Shape
          </button>

          {tempCount > 0 && (
            <button
              type="button"
              onClick={onClearTemporales}
              className="px-2 py-1 rounded-lg border border-amber-500/50 bg-amber-500/15 text-amber-300 font-bold hover:bg-amber-500/25"
              title="Eliminar capas temporales de la sesión actual"
            >
              🧹 Temp ({tempCount})
            </button>
          )}

          <button
            type="button"
            onClick={() => store.setLegendOpen(!store.legendOpen)}
            className={`px-2.5 py-1 rounded-lg font-bold border transition ${
              store.legendOpen
                ? "border-emerald-400 bg-emerald-400 text-slate-950"
                : "border-emerald-500/50 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25"
            }`}
          >
            🗂️ Capas y Leyenda
          </button>
        </div>
      </div>

      {/* Motor Unificado de Atributos + Subpanel Contextual (fuera del mapa) */}
      {showUnifiedDrawer && (
        <div className="merc-panel p-3 border border-sky-500/40 space-y-2.5">
          {/* Fila compartida de atributos para Dibujo, WFS y Shapefile */}
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 items-end">
            <label className="block space-y-0.5 sm:col-span-2">
              <span className="text-[10px] font-bold text-slate-400">Nombre de capa / escenario</span>
              <input
                value={store.drawName}
                onChange={(e) => store.setDrawName(e.target.value)}
                placeholder={
                  store.gisPanel === "wfs"
                    ? "Ej. Alerta WFS INSIVUMEH"
                    : store.gisPanel === "shape"
                      ? "Ej. Polígono Shapefile CONRED"
                      : `Trazo ${store.drawHazardType}`
                }
                className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900 font-semibold text-slate-100"
              />
            </label>

            <label className="block space-y-0.5">
              <span className="text-[10px] font-bold text-slate-400">Tipo de Amenaza</span>
              <select
                value={store.drawHazardType}
                onChange={(e) => store.setDrawHazardType(e.target.value as ThreatType)}
                className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900 font-bold text-slate-100"
              >
                <option value="INUNDACION">🌊 Inundación</option>
                <option value="DESLIZAMIENTO">⛰️ Deslizamiento</option>
                <option value="SEQUIA">☀️ Sequía</option>
                <option value="SISMO">🌋 Sismo</option>
              </select>
            </label>

            <label className="block space-y-0.5">
              <span className="text-[10px] font-bold text-slate-400">Severidad</span>
              <select
                value={store.drawSeverity}
                onChange={(e) => store.setDrawSeverity(e.target.value as "ALTA" | "MEDIA" | "BAJA")}
                className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900 font-bold text-slate-100"
              >
                <option value="ALTA">▲ Alta</option>
                <option value="MEDIA">◆ Media</option>
                <option value="BAJA">● Baja</option>
              </select>
            </label>

            <label className="block space-y-0.5">
              <span className="text-[10px] font-bold text-slate-400">Persistencia</span>
              <select
                value={store.drawPersistence}
                onChange={(e) => store.setDrawPersistence(e.target.value as "TEMPORAL" | "PERMANENTE")}
                className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900 font-bold text-slate-100"
              >
                <option value="TEMPORAL">⏱ Temporal (solo sesión)</option>
                <option value="PERMANENTE">💾 Permanente (PostGIS)</option>
              </select>
            </label>
          </div>

          {/* Controles Dibujo Vivo */}
          {store.drawTool !== "select" && (
            <div className="pt-2 border-t border-slate-800 flex flex-wrap items-center justify-between gap-2">
              <div className="text-slate-300">
                <span className="px-2 py-0.5 rounded bg-amber-400 text-slate-950 font-extrabold mr-2">
                  📐 DIBUJO VIVO ({store.drawTool.toUpperCase()})
                </span>
                {store.drawTool === "poly_reg" &&
                  "1er clic = esquina inicial · Mueve el mouse para previsualizar · 2do clic = cierra y cruza."}
                {store.drawTool === "poly_irr" &&
                  "Clic = agregar vértice · Doble clic o Enter = cerrar · Backspace = deshacer · Esc = cancelar (popups silenciados)."}
                {store.drawTool === "line" &&
                  `Clic = vértice · Doble clic o Enter = finalizar falla/corredor (buffer ${Math.max(50, bufMeters)} m).`}
                {store.drawTool === "coord" &&
                  `Clic en el mapa o ingresa X/Y exacto · Radio proyectado: ${Math.max(50, bufMeters)} m.`}
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                {(store.drawTool === "poly_irr" || store.drawTool === "line") && (
                  <>
                    <button
                      type="button"
                      onClick={onCloseDraft}
                      className="px-2.5 py-1 rounded bg-emerald-400 text-slate-950 font-extrabold"
                    >
                      ✓ Finalizar ({draftPtsCount} pts)
                    </button>
                    <button
                      type="button"
                      onClick={onUndoDraftPoint}
                      disabled={draftPtsCount === 0}
                      className="px-2 py-1 rounded border border-slate-700 font-semibold disabled:opacity-40"
                    >
                      ↶ Deshacer
                    </button>
                  </>
                )}
                {store.drawTool === "coord" && (
                  <button
                    type="button"
                    onClick={onOpenExactCoordModal}
                    className="px-2.5 py-1 rounded border border-sky-400/60 bg-sky-500/20 text-sky-200 font-bold"
                  >
                    ⌨️ Ingresar X/Y Exacto
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => {
                    onCancelDraft();
                    store.setDrawTool("select");
                  }}
                  className="px-2 py-1 rounded border border-slate-700 text-rose-300 font-bold"
                >
                  ✕ Salir de Dibujo
                </button>
              </div>
            </div>
          )}

          {/* Panel Conectar WFS */}
          {store.gisPanel === "wfs" && (
            <form onSubmit={handleConnectWfs} className="pt-2 border-t border-slate-800 space-y-2">
              <div className="flex flex-col md:flex-row gap-2">
                <input
                  value={wfsUrl}
                  onChange={(e) => setWfsUrl(e.target.value)}
                  placeholder="String de conexión WFS (ej. https://servidor/geoserver/ows?service=WFS o URL GetFeature completa)"
                  className="flex-1 px-2.5 py-1.5 rounded border border-slate-700 bg-slate-900 font-mono text-slate-100"
                />
                <button
                  type="button"
                  onClick={handleExploreWfs}
                  disabled={wfsExploring}
                  className="px-3 py-1.5 rounded border border-cyan-500/60 bg-cyan-500/20 text-cyan-200 font-bold shrink-0"
                >
                  {wfsExploring ? "Consultando..." : "🔍 Explorar Capas"}
                </button>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2 flex-1">
                  {wfsLayers.length > 0 ? (
                    <select
                      value={wfsSelectedLayer}
                      onChange={(e) => setWfsSelectedLayer(e.target.value)}
                      className="px-2 py-1 rounded border border-slate-700 bg-slate-900 font-mono font-bold text-slate-100 max-w-xs"
                    >
                      {wfsLayers.map((l) => (
                        <option key={l.name} value={l.name}>
                          {l.title} ({l.name}) {l.default_crs ? `[${l.default_crs}]` : ""}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      value={wfsSelectedLayer}
                      onChange={(e) => setWfsSelectedLayer(e.target.value)}
                      placeholder="Nombre capa / typeName (opcional si URL ya trae GetFeature)"
                      className="px-2.5 py-1 rounded border border-slate-700 bg-slate-900 font-mono text-slate-100 w-80"
                    />
                  )}
                  <label className="inline-flex items-center gap-1.5 text-slate-300 cursor-pointer">
                    <input type="checkbox" checked={clipToMuns} onChange={(e) => setClipToMuns(e.target.checked)} />
                    <span>Recortar al ámbito municipal activo ({store.codMuns.join(", ")})</span>
                  </label>
                </div>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => store.setGisPanel("none")}
                    className="px-2.5 py-1 rounded border border-slate-700"
                  >
                    Cancelar
                  </button>
                  <button
                    type="submit"
                    disabled={wfsConnecting}
                    className="px-3 py-1 rounded bg-cyan-400 text-slate-950 font-extrabold"
                  >
                    {wfsConnecting ? "Transformando a 32616..." : "🌐 Conectar WFS (→ EPSG:32616)"}
                  </button>
                </div>
              </div>
            </form>
          )}

          {/* Panel Agregar Shapefile */}
          {store.gisPanel === "shape" && (
            <form onSubmit={handleUploadShape} className="pt-2 border-t border-slate-800 space-y-2.5">
              <input
                ref={shapeInputRef}
                type="file"
                multiple
                accept=".zip,.shp,.shx,.dbf,.prj,.cpg,.gpkg,.geojson,.json"
                className="hidden"
                onChange={(e) => {
                  applySelectedShapeFiles(Array.from(e.target.files || []));
                  e.target.value = "";
                }}
              />

              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setShapeDragActive(true);
                }}
                onDragLeave={() => setShapeDragActive(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setShapeDragActive(false);
                  applySelectedShapeFiles(Array.from(e.dataTransfer.files || []));
                }}
                className={`p-2.5 rounded-lg border border-dashed transition flex flex-wrap items-center justify-between gap-2 ${
                  shapeDragActive
                    ? "border-violet-400 bg-violet-500/20"
                    : "border-slate-700 bg-slate-900/60"
                }`}
              >
                <div className="flex flex-wrap items-center gap-2.5 flex-1 min-w-[240px]">
                  <button
                    type="button"
                    onClick={() => shapeInputRef.current?.click()}
                    className="px-3 py-1.5 rounded-lg border border-violet-400 bg-violet-500/25 hover:bg-violet-500/40 text-violet-100 font-extrabold inline-flex items-center gap-1.5 cursor-pointer transition shrink-0"
                  >
                    📁 Seleccionar archivo(s)…
                  </button>

                  {shapeFiles.length === 0 ? (
                    <span className="text-[11px] text-slate-300">
                      Ningún archivo seleccionado — elige un <code>.zip</code> o varios archivos (<code>.shp + .shx + .dbf + .prj</code>) o arrástralos aquí (proyección nativa → <code>EPSG:32616</code>)
                    </span>
                  ) : (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[11px] font-bold text-emerald-300">
                        ✓ {shapeFiles.length} archivo(s) listo(s):
                      </span>
                      {shapeFiles.map((f) => (
                        <span
                          key={f.name}
                          className="px-2 py-0.5 rounded bg-slate-800 border border-slate-700 font-mono text-[10px] text-violet-200"
                        >
                          {f.name} ({Math.max(1, Math.round(f.size / 1024)).toLocaleString()} KB)
                        </span>
                      ))}
                      <button
                        type="button"
                        onClick={() => setShapeFiles([])}
                        className="px-2 py-0.5 rounded border border-slate-700 text-[10px] text-rose-300 hover:border-rose-400 font-bold"
                      >
                        ✕ Limpiar
                      </button>
                    </div>
                  )}
                </div>

                <label className="inline-flex items-center gap-1.5 text-slate-300 cursor-pointer shrink-0">
                  <input type="checkbox" checked={clipToMuns} onChange={(e) => setClipToMuns(e.target.checked)} />
                  <span>Recortar al ámbito ({store.codMuns.join(", ")})</span>
                </label>
              </div>

              <div className="flex justify-end gap-1.5">
                <button
                  type="button"
                  onClick={() => {
                    setShapeFiles([]);
                    store.setGisPanel("none");
                  }}
                  className="px-2.5 py-1 rounded border border-slate-700"
                >
                  Cancelar
                </button>
                <button
                  type="submit"
                  disabled={shapeUploading}
                  className="px-3 py-1 rounded bg-violet-400 text-slate-950 font-extrabold disabled:opacity-50"
                >
                  {shapeUploading ? (
                    <span className="inline-flex items-center gap-1.5">
                      <MercSpinner size="xs" className="text-slate-950" /> Proyectando a EPSG:32616...
                    </span>
                  ) : (
                    "📂 Importar Shape y Cruzar"
                  )}
                </button>
              </div>
            </form>
          )}
        </div>
      )}

      {/* Popover / Bandeja de Capas y Leyenda */}
      {store.legendOpen && (
        <MapLayersLegendPopover
          shapes={shapes}
          onDeleteShape={onDeleteShape}
          onClearTemporales={onClearTemporales}
          onClose={() => store.setLegendOpen(false)}
        />
      )}
    </div>
  );
};
