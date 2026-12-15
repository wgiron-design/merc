import React, { useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { apiFetch } from "../api/client";
import { getActiveBuffersPayload, serializeHazardBuffersQuery, useMercStore } from "../store/useMercStore";
import { MercLoader } from "./MercLoader";

interface CommunityPreviewModalProps {
  selectedKey: string;
  pobladosList: Array<{
    composite_key: string;
    cod_mun: string;
    municipio: string;
    ig6_cod_poblado: string;
    ig6_lugar_poblado: string;
    hogares: number;
    personas: number;
  }>;
  onSelectKey: (key: string) => void;
  onExport: (fmt: "pdf" | "jpg") => void;
  onClose: () => void;
}

export const CommunityPreviewModal: React.FC<CommunityPreviewModalProps> = ({
  selectedKey,
  pobladosList,
  onSelectKey,
  onExport,
  onClose,
}) => {
  const store = useMercStore();
  const { buffer_m: bufMeters, buffers_by_hazard: hazBufs } = getActiveBuffersPayload(store);
  const hzBufQuery = serializeHazardBuffersQuery(hazBufs);
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(false);

  const [showAmenazas, setShowAmenazas] = useState(true);
  const [showGrafo, setShowGrafo] = useState(true);
  const [showRuta, setShowRuta] = useState(true);
  const [showAlbergues, setShowAlbergues] = useState(true);
  const [showHogares, setShowHogares] = useState(true);

  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const [mapReady, setMapReady] = useState(false);

  // Fetch dynamic community dossier + road graph cartography
  useEffect(() => {
    if (!selectedKey) return;
    const [codMun, ig6] = selectedKey.split("|");
    if (!codMun || !ig6) return;
    setLoading(true);
    apiFetch<any>(
      `/api/radar/mi-comunidad/${codMun}/${ig6}?buffer_m=${bufMeters}${hzBufQuery}&hazard_filter=${store.hazardFilter}`
    )
      .then((res) => {
        setData(res);
        setLoading(false);
      })
      .catch((err) => {
        setLoading(false);
        store.showToast(err.message, "error");
      });
  }, [selectedKey, bufMeters, store.bufferPerHazard, store.hazardBuffersM, store.hazardFilter, store.refreshCounter]);

  // Initialize dedicated MapLibre map inside the modal preview
  useEffect(() => {
    if (!mapContainerRef.current || mapRef.current) return;
    const map = new maplibregl.Map({
      container: mapContainerRef.current,
      style: {
        version: 8,
        sources: {},
        layers: [
          {
            id: "mc-bg",
            type: "background",
            paint: { "background-color": "#071324" },
          },
        ],
      },
      center: [-89.38, 14.96],
      zoom: 12,
    });
    map.addControl(new maplibregl.NavigationControl(), "bottom-right");

    map.on("load", () => {
      const emptyFC: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
      ["mc_amenazas", "mc_comunidad", "mc_grafo", "mc_ruta", "mc_hogares", "mc_salud", "mc_albergues"].forEach(
        (s) => map.addSource(s, { type: "geojson", data: emptyFC })
      );

      map.addLayer({
        id: "mc-amenazas-fill",
        type: "fill",
        source: "mc_amenazas",
        paint: {
          "fill-color": [
            "match",
            ["get", "nivel_severidad"],
            "ALTA",
            "#e11d48",
            "MEDIA",
            "#ea580c",
            "#2563eb",
          ],
          "fill-opacity": 0.25,
        },
      });
      map.addLayer({
        id: "mc-amenazas-line",
        type: "line",
        source: "mc_amenazas",
        paint: { "line-color": "#fb7185", "line-width": 1.3 },
      });

      map.addLayer({
        id: "mc-comunidad-fill",
        type: "fill",
        source: "mc_comunidad",
        paint: { "fill-color": "#6366f1", "fill-opacity": 0.16 },
      });
      map.addLayer({
        id: "mc-comunidad-line",
        type: "line",
        source: "mc_comunidad",
        paint: { "line-color": "#818cf8", "line-width": 2.2 },
      });

      // Grafo vial completo (habilitado vs cortado por amenaza ALTA sin puente)
      map.addLayer({
        id: "mc-grafo-ok",
        type: "line",
        source: "mc_grafo",
        filter: ["!=", ["get", "cortado_amenaza"], true],
        paint: { "line-color": "#64748b", "line-width": 1.4, "line-opacity": 0.75 },
      });
      map.addLayer({
        id: "mc-grafo-cut",
        type: "line",
        source: "mc_grafo",
        filter: ["==", ["get", "cortado_amenaza"], true],
        paint: { "line-color": "#ef4444", "line-width": 2.2, "line-dasharray": [3, 2] },
      });

      // Ruta optima pgr_dijkstra resaltada con halo + off-road peatonal
      map.addLayer({
        id: "mc-ruta-halo",
        type: "line",
        source: "mc_ruta",
        filter: ["==", ["get", "tipo_tramo"], "RED_VIAL_OPTIMA"],
        paint: { "line-color": "#67e8f9", "line-width": 7, "line-opacity": 0.4 },
      });
      map.addLayer({
        id: "mc-ruta-main",
        type: "line",
        source: "mc_ruta",
        filter: ["==", ["get", "tipo_tramo"], "RED_VIAL_OPTIMA"],
        paint: { "line-color": "#06b6d4", "line-width": 3.5 },
      });
      map.addLayer({
        id: "mc-ruta-offroad",
        type: "line",
        source: "mc_ruta",
        filter: ["!=", ["get", "tipo_tramo"], "RED_VIAL_OPTIMA"],
        paint: { "line-color": "#fbbf24", "line-width": 2.8, "line-dasharray": [3, 2] },
      });

      map.addLayer({
        id: "mc-hogares",
        type: "circle",
        source: "mc_hogares",
        paint: {
          "circle-radius": 3.2,
          "circle-color": [
            "match",
            ["get", "severidad"],
            "ALTA",
            "#f43f5e",
            "MEDIA",
            "#fb923c",
            "BAJA",
            "#60a5fa",
            "#94a3b8",
          ],
          "circle-stroke-width": 0.6,
          "circle-stroke-color": "#ffffff",
        },
      });

      map.addLayer({
        id: "mc-salud",
        type: "circle",
        source: "mc_salud",
        paint: { "circle-radius": 5, "circle-color": "#2dd4bf", "circle-stroke-width": 1.5, "circle-stroke-color": "#ffffff" },
      });

      map.addLayer({
        id: "mc-albergues-halo",
        type: "circle",
        source: "mc_albergues",
        filter: ["==", ["get", "es_destino_optimo"], true],
        paint: {
          "circle-radius": 11,
          "circle-color": "#fde047",
          "circle-opacity": 0.35,
          "circle-stroke-width": 2,
          "circle-stroke-color": "#facc15",
        },
      });
      map.addLayer({
        id: "mc-albergues",
        type: "circle",
        source: "mc_albergues",
        paint: {
          "circle-radius": ["case", ["==", ["get", "es_destino_optimo"], true], 7, 5.5],
          "circle-color": ["case", ["get", "en_zona_riesgo"], "#dc2626", "#10b981"],
          "circle-stroke-width": 2,
          "circle-stroke-color": "#ffffff",
        },
      });

      map.on("click", "mc-albergues", (ev) => {
        const p = ev.features?.[0]?.properties;
        if (!p) return;
        new maplibregl.Popup()
          .setLngLat(ev.lngLat)
          .setHTML(
            `<div style="color:#0f172a;font-size:11px;">
              <b>🏫 ${p.nombre_plantel}</b><br/>
              ${p.es_destino_optimo ? "<b style='color:#0284c7'>★ DESTINO ÓPTIMO pgr_dijkstra</b><br/>" : ""}
              Estado: <b>${p.en_zona_riesgo ? "⛔ EN RIESGO" : "✓ APTO"}</b> · Esfera: <b>${p.capacidad_esfera} pl.</b> (${p.dist_m} m)
            </div>`
          )
          .addTo(map);
      });

      setMapReady(true);
    });

    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
      setMapReady(false);
    };
  }, []);

  // Push GeoJSON data to MapLibre when community changes
  useEffect(() => {
    const map = mapRef.current;
    const cart = data?.cartografia;
    if (!map || !mapReady || !cart) return;

    const pairs: Array<[string, any]> = [
      ["mc_amenazas", cart.amenazas_locales_fc],
      ["mc_comunidad", cart.comunidad_fc],
      ["mc_grafo", cart.grafo_vial_fc],
      ["mc_ruta", cart.ruta_optima_fc],
      ["mc_hogares", cart.hogares_comunidad_fc],
      ["mc_salud", cart.red_medica_fc],
      ["mc_albergues", cart.albergues_entorno_fc],
    ];
    pairs.forEach(([srcName, fc]) => {
      const src = map.getSource(srcName) as maplibregl.GeoJSONSource | undefined;
      if (src && fc) src.setData(fc);
    });

    if (Array.isArray(cart.bbox_4326) && cart.bbox_4326.length === 4) {
      map.fitBounds(
        [
          [cart.bbox_4326[0], cart.bbox_4326[1]],
          [cart.bbox_4326[2], cart.bbox_4326[3]],
        ],
        { padding: 28, duration: 450 }
      );
    }
  }, [data, mapReady]);

  // Sync preview layer toggles
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const vis = (b: boolean) => (b ? "visible" : "none");
    ["mc-amenazas-fill", "mc-amenazas-line"].forEach((id) => map.setLayoutProperty(id, "visibility", vis(showAmenazas)));
    ["mc-grafo-ok", "mc-grafo-cut"].forEach((id) => map.setLayoutProperty(id, "visibility", vis(showGrafo)));
    ["mc-ruta-halo", "mc-ruta-main", "mc-ruta-offroad"].forEach((id) => map.setLayoutProperty(id, "visibility", vis(showRuta)));
    ["mc-albergues-halo", "mc-albergues", "mc-salud"].forEach((id) => map.setLayoutProperty(id, "visibility", vis(showAlbergues)));
    map.setLayoutProperty("mc-hogares", "visibility", vis(showHogares));
  }, [showAmenazas, showGrafo, showRuta, showAlbergues, showHogares, mapReady]);

  const rt = data?.ruta_evacuacion;
  const grafoCount = data?.cartografia?.grafo_vial_fc?.features?.length || 0;
  const rutaEdgeCount = data?.cartografia?.ruta_optima_fc?.features?.length || 0;

  return (
    <div className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-3">
      <div className="merc-panel w-full max-w-6xl max-h-[92vh] overflow-y-auto p-4 space-y-3 text-xs border-t-4 border-t-sky-500">
        {/* Header Vista Previa */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2.5">
          <div>
            <h3 className="font-black text-sm text-sky-300">
              🏘️ Vista Previa Dinámica — Ficha P1 "Mi Comunidad Vista por el MERC"
            </h3>
            <p className="text-[11px] text-slate-400">
              Inspecciona en vivo el grafo vial, rutas hacia albergues, exposición comunitaria y leyenda antes de exportar.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={selectedKey}
              onChange={(e) => onSelectKey(e.target.value)}
              className="px-2.5 py-1.5 rounded-lg border border-slate-700 bg-slate-900 font-bold text-slate-100"
            >
              {pobladosList.map((p) => (
                <option key={p.composite_key} value={p.composite_key}>
                  {p.ig6_lugar_poblado} [{p.ig6_cod_poblado}] — {p.municipio} ({p.hogares} hog.)
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => onExport("pdf")}
              className="px-3 py-1.5 rounded-lg font-extrabold bg-sky-500 text-slate-950 hover:opacity-90"
            >
              📄 Exportar PDF (con Mapa + Leyenda)
            </button>
            <button
              type="button"
              onClick={() => onExport("jpg")}
              className="px-3 py-1.5 rounded-lg border border-slate-700 font-bold hover:border-sky-400"
            >
              🖼️ JPG 300 DPI
            </button>
            <button type="button" onClick={onClose} className="px-2.5 py-1.5 rounded-lg border border-slate-700 font-bold">
              ✕
            </button>
          </div>
        </div>

        {/* Contenido 2 columnas: Dossier Dinámico (izq) + Mapa Grafo de Rutas y Leyenda (der) */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
          {/* Izquierda: Métricas y Ruta */}
          <div className="lg:col-span-5 space-y-2.5 relative">
            {loading && !data && (
              <MercLoader
                variant="panel"
                title="Mi Comunidad"
                label="Calculando grafo de evacuación y albergues cercanos..."
              />
            )}
            {loading && Boolean(data) && (
              <MercLoader
                variant="overlay"
                label="Actualizando grafo de evacuación..."
              />
            )}
            {data && (
              <>
                <div className="grid grid-cols-2 gap-2">
                  <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/50">
                    <div className="text-slate-400 text-[10px]">Comunidad ({data.comunidad?.municipio})</div>
                    <div className="font-bold text-sm">{data.comunidad?.ig6_lugar_poblado}</div>
                    <div className="text-[10px] font-mono text-indigo-300">
                      {data.comunidad?.ig6_cod_poblado} ·{" "}
                      {data.comunidad?.origen_geometria === "POBLADOS_INE"
                        ? "Polígono Oficial INE"
                        : data.comunidad?.es_voronoi_lt3
                        ? "Voronoi 75m (<3 pts)"
                        : "ConcaveHull + 75m"}
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/50">
                    <div className="text-slate-400 text-[10px]">Expuestos / LPA-V Promedio</div>
                    <div className="font-black font-mono text-sm">
                      {data.kpis?.hogares_unicos} hog · {data.kpis?.personas_unicas} p.
                    </div>
                    <div className="text-[11px] font-mono text-rose-400 font-bold">{data.lpav_promedio} / 100 pts</div>
                  </div>
                </div>

                {/* Ruta al Albergue */}
                <div className="p-3 rounded-xl border border-cyan-500/40 bg-cyan-500/10 space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-extrabold text-cyan-300">🧭 Ruta Multimodal hacia Albergue</span>
                    <span className="font-mono text-[10px] text-slate-300">
                      Grafo: {grafoCount} aristas · Ruta: {rutaEdgeCount} tramos
                    </span>
                  </div>
                  {rt ? (
                    <div className="space-y-0.5 text-[11px]">
                      <div>
                        Estado:{" "}
                        <b className={rt.albergue_id ? "text-emerald-300" : "text-rose-400"}>{rt.estado_evacuacion}</b>
                      </div>
                      {rt.nombre_plantel ? (
                        <>
                          <div>
                            Destino óptimo: <b>{rt.nombre_plantel}</b> (Cupo Esfera: <b>{rt.capacidad_esfera}</b> pl.)
                          </div>
                          <div className="font-mono text-slate-300">
                            Caminata acceso: {rt.caminata_acceso_m} m (3.5 km/h) · Tiempo total:{" "}
                            <b className="text-cyan-300">{rt.tiempo_multimodal_min} min</b>
                          </div>
                        </>
                      ) : (
                        <div className="text-rose-300">
                          Pasos terrestres sin puente bloqueados por amenaza ALTA. Evaluar extracción aérea/acuática.
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="text-slate-400">Sin rutas calculadas para esta comunidad.</div>
                  )}
                </div>

                {/* Cuadratura de la comunidad */}
                <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40 space-y-1">
                  <div className="font-bold text-slate-300">Cuadratura Excluyente en la Comunidad (∑ = 100%)</div>
                  {(data.exclusive_hazard_partition || []).map((p: any) => (
                    <div key={p.id} className="flex justify-between text-[11px] py-0.5 border-b border-slate-800/60">
                      <span>{p.label}</span>
                      <span className="font-mono">
                        {p.hogares} hog · {p.personas} pers.
                      </span>
                    </div>
                  ))}
                </div>

                {/* Albergues cercanos */}
                <div className="p-2.5 rounded-lg border border-slate-800 bg-slate-900/40 space-y-1 max-h-40 overflow-y-auto">
                  <div className="font-bold text-slate-300">Albergues y Red Médica en el Entorno</div>
                  {(data.cartografia?.albergues_entorno_fc?.features || []).slice(0, 6).map((f: any) => {
                    const p = f.properties;
                    return (
                      <div key={p.albergue_id} className="flex justify-between text-[11px] py-0.5 border-b border-slate-800/50">
                        <span className="truncate">
                          {p.es_destino_optimo ? "★ " : ""}
                          {p.nombre_plantel} ({p.dist_m}m)
                        </span>
                        <span className={`font-mono font-bold shrink-0 ${p.en_zona_riesgo ? "text-rose-400" : "text-emerald-400"}`}>
                          {p.en_zona_riesgo ? "✕ Riesgo" : `✓ ${p.capacidad_esfera} pl.`}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </div>

          {/* Derecha: Mapa interactivo con Grafo de Rutas Resaltado + Leyenda */}
          <div className="lg:col-span-7 space-y-2">
            {/* Barra externa mini-controles de capas del mapa de comunidad */}
            <div className="flex flex-wrap items-center justify-between gap-1.5 px-2 py-1.5 rounded-lg border border-slate-800 bg-slate-900/70 text-[10px]">
              <span className="font-bold text-slate-300">Capas del Mapa Comunitario:</span>
              <div className="flex flex-wrap gap-1">
                {[
                  { lbl: "Amenazas", val: showAmenazas, set: setShowAmenazas },
                  { lbl: "Grafo Vial", val: showGrafo, set: setShowGrafo },
                  { lbl: "Ruta Óptima", val: showRuta, set: setShowRuta },
                  { lbl: "Albergues", val: showAlbergues, set: setShowAlbergues },
                  { lbl: "Hogares", val: showHogares, set: setShowHogares },
                ].map((c) => (
                  <button
                    key={c.lbl}
                    type="button"
                    onClick={() => c.set(!c.val)}
                    className={`px-2 py-0.5 rounded font-bold border ${
                      c.val ? "border-sky-400 bg-sky-500/20 text-sky-200" : "border-slate-700 text-slate-500"
                    }`}
                  >
                    {c.val ? "👁️ " : ""}
                    {c.lbl}
                  </button>
                ))}
              </div>
            </div>

            <div className="rounded-xl overflow-hidden border border-slate-700 relative">
              <div ref={mapContainerRef} className="w-full h-[380px]" />
            </div>

            {/* Leyenda integrada del Mapa de Mi Comunidad */}
            <div className="p-2.5 rounded-xl border border-slate-800 bg-slate-900/70 grid grid-cols-2 sm:grid-cols-3 gap-x-3 gap-y-1.5 text-[10px]">
              <div className="flex items-center gap-1.5">
                <span className="w-4 h-0.5 bg-cyan-400 inline-block shadow" />
                <span>Ruta óptima pgr_dijkstra</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="w-4 h-0.5 border-t-2 border-dashed border-amber-400 inline-block" />
                <span>Acceso off-road (3.5 km/h)</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="w-4 h-0.5 bg-slate-500 inline-block" />
                <span>Grafo vial habilitado</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="w-4 h-0.5 border-t-2 border-dashed border-red-500 inline-block" />
                <span>Paso cortado (Sin puente ALTA)</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="w-3 h-3 rounded-full bg-emerald-500 border-2 border-yellow-300 inline-block" />
                <span>Albergue destino óptimo</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="inline-flex gap-1">
                  <span className="w-2.5 h-2.5 rounded-full bg-emerald-500 border border-white inline-block" />
                  <span className="w-2.5 h-2.5 rounded-full bg-red-600 border border-white inline-block" />
                </span>
                <span>Albergue Apto / En Riesgo</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="w-3.5 h-2.5 rounded-sm border border-indigo-400 bg-indigo-500/25 inline-block" />
                <span>Polígono Poblado INE</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="w-3.5 h-2.5 rounded-sm border border-rose-400 bg-rose-500/30 inline-block" />
                <span>Amenaza activa local</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-full bg-teal-400 border border-white inline-block" />
                <span>Red médica de apoyo</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
