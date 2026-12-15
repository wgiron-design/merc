import React, { useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { apiFetch } from "../api/client";
import {
  formatCompactMeters,
  getActiveBuffersPayload,
  getThreatBufferMeters,
  serializeHazardBuffersQuery,
  useMercStore,
} from "../store/useMercStore";
import type { DrawnShapeItem, DrawTool, MapLayerKey } from "../types/merc";
import { MapGisToolbar } from "./MapGisToolbar";
import { MercLoader } from "./MercLoader";

function computeGeoJsonBounds(fcList: Array<GeoJSON.FeatureCollection | undefined>): maplibregl.LngLatBoundsLike | null {
  let minLng = Infinity, minLat = Infinity, maxLng = -Infinity, maxLat = -Infinity;
  const walk = (coords: any) => {
    if (!Array.isArray(coords)) return;
    if (typeof coords[0] === "number" && typeof coords[1] === "number") {
      minLng = Math.min(minLng, coords[0]);
      minLat = Math.min(minLat, coords[1]);
      maxLng = Math.max(maxLng, coords[0]);
      maxLat = Math.max(maxLat, coords[1]);
    } else {
      coords.forEach(walk);
    }
  };
  fcList.forEach((fc) => {
    fc?.features?.forEach((f) => walk((f.geometry as any)?.coordinates));
  });
  if (!Number.isFinite(minLng)) return null;
  return [
    [minLng, minLat],
    [maxLng, maxLat],
  ];
}

function makeApproxCirclePoly(center: [number, number], radiusM: number, steps = 32): Array<[number, number]> {
  const [lng, lat] = center;
  const rLat = radiusM / 111320.0;
  const rLng = radiusM / (111320.0 * Math.max(0.2, Math.cos((lat * Math.PI) / 180)));
  const ring: Array<[number, number]> = [];
  for (let i = 0; i <= steps; i++) {
    const ang = (i / steps) * 2 * Math.PI;
    ring.push([lng + rLng * Math.cos(ang), lat + rLat * Math.sin(ang)]);
  }
  return ring;
}

const LAYER_IDS_BY_KEY: Record<MapLayerKey, string[]> = {
  municipios: ["municipios-fill", "municipios-line"],
  lugares_poblados: ["lugares-fill", "lugares-line", "lugares-label"],
  cultivos: ["cultivos-fill", "cultivos-line"],
  rios: ["rios-line"],
  buffers: ["buffers-fill", "buffers-line"],
  amenazas: ["amenazas-fill", "amenazas-line"],
  amenazas_usuario: ["amenazas-usr-fill", "amenazas-usr-line"],
  h3_hotspots: ["h3-extrusion"],
  hogares_points: ["hogares-pts"],
  red_medica: ["red-medica-pts"],
  albergues: ["albergues-pts"],
};

const POBLADOS_LABEL_OPACITY_EXPR: maplibregl.ExpressionSpecification = [
  "interpolate",
  ["linear"],
  ["zoom"],
  8.8,
  0.0,
  9.4,
  0.55,
  12.0,
  0.76,
];

export const RadarMap: React.FC = () => {
  const store = useMercStore();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const [mapReady, setMapReady] = useState(false);
  const [draftPts, setDraftPts] = useState<Array<[number, number]>>([]);
  const [hoverPt, setHoverPt] = useState<[number, number] | null>(null);
  const [coordModalOpen, setCoordModalOpen] = useState(false);
  const [exactX, setExactX] = useState("-89.305");
  const [exactY, setExactY] = useState("14.958");
  const [exactSrid, setExactSrid] = useState<4326 | 32616>(4326);
  const [drawnShapesList, setDrawnShapesList] = useState<DrawnShapeItem[]>([]);
  const [layersLoading, setLayersLoading] = useState(false);
  const lastMunsKeyRef = useRef<string>("");

  const drawToolRef = useRef<DrawTool>(store.drawTool);
  drawToolRef.current = store.drawTool;
  const draftPtsRef = useRef<Array<[number, number]>>(draftPts);
  draftPtsRef.current = draftPts;

  const needs2D = store.drawTool !== "select";
  const effective3D = needs2D ? false : store.is3D;
  const { buffer_m: bufMeters, buffers_by_hazard: hazBufs } = getActiveBuffersPayload(store);
  const drawBufMeters = getThreatBufferMeters(store, store.drawHazardType);
  const hzBufQuery = serializeHazardBuffersQuery(hazBufs);

  const submitDrawnShape = async (modo: Exclude<DrawTool, "select">, coordinates: number[][], srid: 4326 | 32616) => {
    try {
      if (store.activePhase === "BRUJULA" || store.activePhase === "DELTA") {
        const endpoint = store.activePhase === "DELTA" ? "/api/delta/footprint/drawn" : "/api/brujula/footprint/drawn";
        await apiFetch(endpoint, {
          method: "POST",
          body: JSON.stringify({
            evento_id: store.eventoId,
            nombre: store.drawName.trim() || `Huella ${store.activePhase} ${modo.toUpperCase()} (${store.user?.institucion || "CONRED"})`,
            modo_dibujo: modo,
            tipo_amenaza: store.drawHazardType,
            nivel_severidad: store.drawSeverity,
            buffer_m: drawBufMeters,
            coordinates,
            coord_srid: srid,
          }),
        });
        setDraftPts([]);
        setHoverPt(null);
        store.setDrawTool("select");
        store.bumpRefresh();
        store.showToast(
          store.activePhase === "DELTA"
            ? "✅ Polígono DELTA proyectado a EPSG:32616 y re-evaluado."
            : "✅ Huella Real post-evento proyectada a EPSG:32616 y contrastada contra corte RADAR.",
          "ok"
        );
        return;
      }

      await apiFetch("/api/radar/drawn-shapes", {
        method: "POST",
        body: JSON.stringify({
          nombre: store.drawName.trim() || `Trazo ${modo.toUpperCase()} (${store.user?.institucion || "MIDES"})`,
          modo_dibujo: modo,
          tipo_amenaza: store.drawHazardType,
          nivel_severidad: store.drawSeverity,
          buffer_m: drawBufMeters,
          persistencia: store.drawPersistence,
          coordinates,
          coord_srid: srid,
        }),
      });
      setDraftPts([]);
      setHoverPt(null);
      store.setDrawTool("select");
      store.bumpRefresh();
      store.showToast(
        `✅ Geometría proyectada a EPSG:32616 (${store.drawPersistence}) y re-cruzada con rsh_hogares.`,
        "ok"
      );
    } catch (err: any) {
      store.showToast(`⛔ ${err.message}`, "error");
    }
  };

  const handleCloseDraft = () => {
    const pts = draftPtsRef.current;
    const tool = drawToolRef.current;
    if (tool === "poly_irr") {
      if (pts.length < 3) {
        store.showToast("El polígono irregular requiere al menos 3 vértices.", "warn");
        return;
      }
      submitDrawnShape("poly_irr", pts, 4326);
    } else if (tool === "line") {
      if (pts.length < 2) {
        store.showToast("La línea/falla requiere al menos 2 vértices.", "warn");
        return;
      }
      submitDrawnShape("line", pts, 4326);
    }
  };

  const handleDeleteShape = async (trazoId: number) => {
    try {
      await apiFetch(`/api/radar/drawn-shapes/${trazoId}`, { method: "DELETE" });
      store.bumpRefresh();
      store.showToast(`🗑️ Capa #${trazoId} eliminada.`, "ok");
    } catch (err: any) {
      store.showToast(`🛡️ ${err.message}`, "error");
    }
  };

  const handleClearTemporales = async () => {
    try {
      const res = await apiFetch<{ cleared: number }>("/api/radar/drawn-shapes/temporales/clear", {
        method: "DELETE",
      });
      store.bumpRefresh();
      store.showToast(`🧹 ${res.cleared} capa(s) temporal(es) limpiada(s).`, "ok");
    } catch (err: any) {
      store.showToast(err.message, "error");
    }
  };

  // Initialize MapLibre GL JS (100% offline local style, zero external CDNs)
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: {
        version: 8,
        sources: {},
        layers: [
          {
            id: "merc-bg",
            type: "background",
            paint: { "background-color": store.theme === "dark" ? "#071324" : "#e2ecf5" },
          },
        ],
      },
      center: [-89.45, 15.15],
      zoom: 8.5,
      pitch: effective3D ? 48 : 0,
      bearing: effective3D ? -10 : 0,
      canvasContextAttributes: { preserveDrawingBuffer: true },
    });

    map.addControl(new maplibregl.NavigationControl(), "bottom-right");

    map.on("load", () => {
      const emptyFC: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
      const sourceNames = [
        "municipios",
        "lugares_poblados",
        "lugares_poblados_labels",
        "cultivos",
        "rios",
        "buffers",
        "amenazas",
        "amenazas_usuario",
        "radar_outline",
        "huella_real",
        "h3_hotspots",
        "albergues",
        "red_medica",
        "hogares_points",
        "brujula_hogares_points",
        "delta_hogares_points",
        "draft_shape",
      ];
      sourceNames.forEach((s) => {
        map.addSource(s, { type: "geojson", data: emptyFC });
      });

      map.addLayer({
        id: "municipios-fill",
        type: "fill",
        source: "municipios",
        paint: { "fill-color": "#0ea5e9", "fill-opacity": 0.05 },
      });
      map.addLayer({
        id: "municipios-line",
        type: "line",
        source: "municipios",
        paint: { "line-color": "#38bdf8", "line-width": 1.6, "line-dasharray": [4, 3] },
      });

      map.addLayer({
        id: "lugares-fill",
        type: "fill",
        source: "lugares_poblados",
        paint: { "fill-color": "#6366f1", "fill-opacity": 0.08 },
      });
      map.addLayer({
        id: "lugares-line",
        type: "line",
        source: "lugares_poblados",
        paint: { "line-color": "#818cf8", "line-width": 0.9, "line-dasharray": [2, 2] },
      });

      map.addLayer({
        id: "cultivos-fill",
        type: "fill",
        source: "cultivos",
        paint: { "fill-color": "#10b981", "fill-opacity": 0.22 },
      });
      map.addLayer({
        id: "cultivos-line",
        type: "line",
        source: "cultivos",
        paint: { "line-color": "#14b8a6", "line-width": 1.1 },
      });

      map.addLayer({
        id: "rios-line",
        type: "line",
        source: "rios",
        paint: { "line-color": "#38bdf8", "line-width": 2.2, "line-opacity": 0.85 },
      });

      map.addLayer({
        id: "buffers-fill",
        type: "fill",
        source: "buffers",
        paint: {
          "fill-color": [
            "match",
            ["get", "tipo_amenaza"],
            "INUNDACION",
            "#0ea5e9",
            "DESLIZAMIENTO",
            "#f97316",
            "SEQUIA",
            "#eab308",
            "SISMO",
            "#a855f7",
            "#f97316",
          ],
          "fill-opacity": 0.14,
        },
      });
      map.addLayer({
        id: "buffers-line",
        type: "line",
        source: "buffers",
        paint: {
          "line-color": [
            "match",
            ["get", "tipo_amenaza"],
            "INUNDACION",
            "#38bdf8",
            "DESLIZAMIENTO",
            "#fb923c",
            "SEQUIA",
            "#facc15",
            "SISMO",
            "#c084fc",
            "#fb923c",
          ],
          "line-width": 1.5,
          "line-dasharray": [4, 3],
        },
      });

      map.addLayer({
        id: "amenazas-fill",
        type: "fill",
        source: "amenazas",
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
          "fill-opacity": 0.26,
        },
      });
      map.addLayer({
        id: "amenazas-line",
        type: "line",
        source: "amenazas",
        paint: {
          "line-color": [
            "match",
            ["get", "nivel_severidad"],
            "ALTA",
            "#fb7185",
            "MEDIA",
            "#fb923c",
            "#60a5fa",
          ],
          "line-width": 1.6,
        },
      });

      // Capas de usuario (Dibujo SIG, WFS externo, Shapefile) con borde cian distintivo
      map.addLayer({
        id: "amenazas-usr-fill",
        type: "fill",
        source: "amenazas_usuario",
        paint: {
          "fill-color": [
            "match",
            ["get", "nivel_severidad"],
            "ALTA",
            "#f43f5e",
            "MEDIA",
            "#fb923c",
            "#3b82f6",
          ],
          "fill-opacity": 0.34,
        },
      });
      map.addLayer({
        id: "amenazas-usr-line",
        type: "line",
        source: "amenazas_usuario",
        paint: { "line-color": "#22d3ee", "line-width": 2.4, "line-dasharray": [4, 2] },
      });

      // Capas exclusivas de Superposición Táctica Directa BRÚJULA (1 sola instancia WebGL)
      map.addLayer({
        id: "radar-outline-fill",
        type: "fill",
        source: "radar_outline",
        layout: { visibility: "none" },
        paint: { "fill-color": "#0ea5e9", "fill-opacity": 0.06 },
      });
      map.addLayer({
        id: "radar-outline-line",
        type: "line",
        source: "radar_outline",
        layout: { visibility: "none" },
        paint: {
          "line-color": [
            "match",
            ["get", "nivel_severidad"],
            "ALTA",
            "#38bdf8",
            "#fb923c",
          ],
          "line-width": 2.2,
          "line-dasharray": [5, 3],
        },
      });
      map.addLayer({
        id: "huella-real-fill",
        type: "fill",
        source: "huella_real",
        layout: { visibility: "none" },
        paint: { "fill-color": "#6366f1", "fill-opacity": 0.25 },
      });
      map.addLayer({
        id: "huella-real-line",
        type: "line",
        source: "huella_real",
        layout: { visibility: "none" },
        paint: { "line-color": "#818cf8", "line-width": 2.4 },
      });
      map.addLayer({
        id: "brujula-anomalies-halo",
        type: "circle",
        source: "brujula_hogares_points",
        layout: { visibility: "none" },
        filter: ["==", ["get", "es_anomalia"], true],
        paint: {
          "circle-radius": 8.5,
          "circle-color": "transparent",
          "circle-stroke-width": 1.8,
          "circle-stroke-color": [
            "match",
            ["get", "cuadrante"],
            "SUBREGISTRO_CRITICO",
            "#fb7185",
            "#fbbf24",
          ],
          "circle-stroke-opacity": 0.85,
        },
      });
      map.addLayer({
        id: "brujula-hogares-pts",
        type: "circle",
        source: "brujula_hogares_points",
        layout: { visibility: "none" },
        paint: {
          "circle-radius": [
            "match",
            ["get", "cuadrante"],
            "SUBREGISTRO_CRITICO",
            5.2,
            "NUEVO_NO_PREVISTO",
            4.8,
            "CONFIRMADO",
            3.8,
            3.0,
          ],
          "circle-color": [
            "match",
            ["get", "cuadrante"],
            "CONFIRMADO",
            "#10b981",
            "NUEVO_NO_PREVISTO",
            "#f59e0b",
            "SUBREGISTRO_CRITICO",
            "#e11d48",
            "#64748b",
          ],
          "circle-opacity": 0.92,
          "circle-stroke-width": ["case", ["get", "sin_linea_base_rsh"], 2.0, 0.9],
          "circle-stroke-color": ["case", ["get", "sin_linea_base_rsh"], "#f472b6", "#ffffff"],
        },
      });

      map.addLayer({
        id: "delta-hogares-pts",
        type: "circle",
        source: "delta_hogares_points",
        layout: { visibility: "none" },
        paint: {
          "circle-radius": [
            "match",
            ["get", "nivel_delta"],
            "Crítica",
            5.4,
            "Alta",
            4.6,
            "Media",
            3.8,
            3.2,
          ],
          "circle-color": [
            "match",
            ["get", "nivel_delta"],
            "Crítica",
            "#e11d48",
            "Alta",
            "#f59e0b",
            "Media",
            "#06b6d4",
            "#10b981",
          ],
          "circle-opacity": 0.92,
          "circle-stroke-width": ["case", ["get", "sin_linea_base_rsh"], 2.0, 0.9],
          "circle-stroke-color": ["case", ["get", "sin_linea_base_rsh"], "#f472b6", "#ffffff"],
        },
      });

      map.addLayer({
        id: "lugares-label",
        type: "symbol",
        source: "lugares_poblados_labels",
        filter: [
          "all",
          ["has", "nombre"],
          ["!=", ["get", "nombre"], ""],
          ["!=", ["upcase", ["get", "nombre"]], "SIN NOMBRE"],
        ],
        layout: {
          "symbol-sort-key": ["coalesce", ["get", "label_rank"], 9999],
          "text-field": ["get", "nombre"],
          "text-font": ["Segoe UI", "Inter", "Arial", "sans-serif"],
          "text-size": ["interpolate", ["linear"], ["zoom"], 9, 9.2, 11.5, 10.2, 14.5, 11.5],
          "text-max-width": 8.5,
          "text-line-height": 1.15,
          "text-letter-spacing": 0.03,
          "text-padding": 12,
          "text-allow-overlap": false,
          "text-ignore-placement": false,
          "text-optional": true,
          "text-pitch-alignment": "viewport",
          "text-rotation-alignment": "viewport",
        },
        paint: {
          "text-color": store.theme === "dark" ? "#c7d2fe" : "#4338ca",
          "text-halo-color": store.theme === "dark" ? "rgba(7, 19, 36, 0.88)" : "rgba(248, 250, 252, 0.90)",
          "text-halo-width": 1.25,
          "text-halo-blur": 0.35,
          "text-opacity": POBLADOS_LABEL_OPACITY_EXPR,
        },
      });

      map.addLayer({
        id: "h3-extrusion",
        type: "fill-extrusion",
        source: "h3_hotspots",
        paint: {
          "fill-extrusion-color": [
            "interpolate",
            ["linear"],
            ["get", "hogares"],
            1,
            "#38bdf8",
            80,
            "#f59e0b",
            250,
            "#e11d48",
          ],
          "fill-extrusion-height": ["get", "height_m"],
          "fill-extrusion-base": 0,
          "fill-extrusion-opacity": 0.55,
        },
      });

      map.addLayer({
        id: "hogares-pts",
        type: "circle",
        source: "hogares_points",
        paint: {
          "circle-radius": 3.5,
          "circle-color": [
            "match",
            ["get", "severidad"],
            "ALTA",
            "#f43f5e",
            "MEDIA",
            "#fb923c",
            "#60a5fa",
          ],
          "circle-stroke-width": 0.8,
          "circle-stroke-color": "#ffffff",
        },
      });

      map.addLayer({
        id: "red-medica-pts",
        type: "circle",
        source: "red_medica",
        paint: {
          "circle-radius": 5,
          "circle-color": "#14b8a6",
          "circle-stroke-width": 1.5,
          "circle-stroke-color": "#ffffff",
        },
      });

      map.addLayer({
        id: "albergues-pts",
        type: "circle",
        source: "albergues",
        paint: {
          "circle-radius": 6.5,
          "circle-color": ["case", ["get", "en_zona_riesgo"], "#dc2626", "#0d9488"],
          "circle-stroke-width": 2,
          "circle-stroke-color": "#ffffff",
        },
      });

      // Borrador vivo en tiempo real (rubber-banding relleno + borde + vértices)
      map.addLayer({
        id: "draft-fill",
        type: "fill",
        source: "draft_shape",
        paint: { "fill-color": "#f43f5e", "fill-opacity": 0.28 },
      });
      map.addLayer({
        id: "draft-line",
        type: "line",
        source: "draft_shape",
        paint: { "line-color": "#fde047", "line-width": 2.6, "line-dasharray": [3, 2] },
      });
      map.addLayer({
        id: "draft-pts",
        type: "circle",
        source: "draft_shape",
        filter: ["==", ["geometry-type"], "Point"],
        paint: { "circle-radius": 5, "circle-color": "#fde047", "circle-stroke-width": 1.5, "circle-stroke-color": "#0f172a" },
      });

      map.on("click", "brujula-hogares-pts", (ev) => {
        if (drawToolRef.current !== "select") return;
        const p = ev.features?.[0]?.properties;
        if (!p) return;
        new maplibregl.Popup()
          .setLngLat(ev.lngLat)
          .setHTML(
            `<div style="color:#0f172a;font-size:11.5px;">
              <b>🧭 Hogar #${p.hogar_id}</b> · ${p.ig6_lugar_poblado}<br/>
              Cuadrante: <b>${p.cuadrante}</b><br/>
              Correlación: <code>${p.metodo_correlacion}</code><br/>
              ${p.sin_linea_base_rsh ? "<b style='color:#db2777'>🆕 SIN_LINEA_BASE_RSH</b><br/>" : ""}
              LPA-V: <b>${p.lpav_congelado}</b> · Daño Max: <b>${p.max_dano_cod}/3</b>
            </div>`
          )
          .addTo(map);
      });
      map.on("mouseenter", "brujula-hogares-pts", () => {
        if (drawToolRef.current === "select") map.getCanvas().style.cursor = "pointer";
      });
      map.on("mouseleave", "brujula-hogares-pts", () => {
        map.getCanvas().style.cursor = drawToolRef.current === "select" ? "" : "crosshair";
      });

      map.on("click", "delta-hogares-pts", (ev) => {
        if (drawToolRef.current !== "select") return;
        const p = ev.features?.[0]?.properties;
        if (!p) return;
        new maplibregl.Popup()
          .setLngLat(ev.lngLat)
          .setHTML(
            `<div style="color:#0f172a;font-size:11.5px;">
              <b>📐 Hogar #${p.hogar_id}</b> · ${p.ig6_lugar_poblado} [${p.ig6_cod_poblado}]<br/>
              Delta: <b>${p.nivel_delta} (${p.delta_pct}% · Cód.${p.delta_cod})</b><br/>
              Ruta: <b>${p.ruta_codigo_corto}</b> · Neto: <b>Q ${Number(p.costo_neto_q).toLocaleString()}</b><br/>
              RSH2: <code>${p.estado_rsh2}</code>
            </div>`
          )
          .addTo(map);
      });
      map.on("mouseenter", "delta-hogares-pts", () => {
        if (drawToolRef.current === "select") map.getCanvas().style.cursor = "pointer";
      });
      map.on("mouseleave", "delta-hogares-pts", () => {
        map.getCanvas().style.cursor = drawToolRef.current === "select" ? "" : "crosshair";
      });

      // Guardia estricta: mientras se dibuja, NO abrir consultas ni popups sobre albergues
      map.on("click", "albergues-pts", (ev) => {
        if (drawToolRef.current !== "select") return;
        const p = ev.features?.[0]?.properties;
        if (!p) return;
        new maplibregl.Popup()
          .setLngLat(ev.lngLat)
          .setHTML(
            `<div style="color:#0f172a;font-size:12px;">
              <b>🏫 ${p.nombre_plantel}</b><br/>
              Estado: <b>${p.en_zona_riesgo ? "⛔ EN ZONA DE RIESGO" : "✓ APTO"}</b><br/>
              Cupo Esfera: <b>${p.capacidad_esfera}</b> (${p.registros_mineduc_fusionados} reg. MINEDUC fusionados)
            </div>`
          )
          .addTo(map);
      });

      map.on("mouseenter", "albergues-pts", () => {
        if (drawToolRef.current === "select") {
          map.getCanvas().style.cursor = "pointer";
        }
      });
      map.on("mouseleave", "albergues-pts", () => {
        map.getCanvas().style.cursor = drawToolRef.current === "select" ? "" : "crosshair";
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

  // Theme background & subtle label contrast sync
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const isDark = store.theme === "dark";
    map.setPaintProperty("merc-bg", "background-color", isDark ? "#071324" : "#e2ecf5");
    if (map.getLayer("lugares-label")) {
      map.setPaintProperty("lugares-label", "text-color", isDark ? "#c7d2fe" : "#4338ca");
      map.setPaintProperty(
        "lugares-label",
        "text-halo-color",
        isDark ? "rgba(7, 19, 36, 0.88)" : "rgba(248, 250, 252, 0.90)"
      );
    }
  }, [store.theme, mapReady]);

  // Cursor, doubleClickZoom block & Auto-leveling 2D when Draw tool is active
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const isDrawing = store.drawTool !== "select";
    map.getCanvas().style.cursor = isDrawing ? "crosshair" : "";
    if (isDrawing) {
      map.doubleClickZoom.disable();
    } else {
      map.doubleClickZoom.enable();
      setHoverPt(null);
    }
    if (map.getLayer("lugares-label")) {
      map.setPaintProperty("lugares-label", "text-opacity", isDrawing ? 0.3 : POBLADOS_LABEL_OPACITY_EXPR);
    }

    map.easeTo({
      pitch: effective3D ? 48 : 0,
      bearing: effective3D ? -10 : 0,
      duration: 420,
    });
  }, [store.drawTool, effective3D, mapReady]);

  // Sync draft fill color with chosen severity
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const fillCol =
      store.drawSeverity === "ALTA" ? "#f43f5e" : store.drawSeverity === "MEDIA" ? "#fb923c" : "#3b82f6";
    map.setPaintProperty("draft-fill", "fill-color", fillCol);
  }, [store.drawSeverity, mapReady]);

  // Sync ON/OFF layer visibility & BRÚJULA Tactical Overlay (1 single WebGL instance)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const isBrujula = store.activePhase === "BRUJULA";
    const isDelta = store.activePhase === "DELTA";
    const isVis = store.user?.rol === "visualizador";

    (Object.keys(LAYER_IDS_BY_KEY) as MapLayerKey[]).forEach((key) => {
      let vis = store.layerVisibility[key];
      if (key === "h3_hotspots") {
        vis = vis && !isDelta && (effective3D || isVis);
      }
      if (key === "hogares_points") {
        vis = vis && !isVis && !isBrujula && !isDelta;
      }
      if ((isBrujula || isDelta) && (key === "amenazas" || key === "amenazas_usuario" || key === "buffers")) {
        vis = false;
      }
      LAYER_IDS_BY_KEY[key].forEach((layerId) => {
        if (map.getLayer(layerId)) {
          map.setLayoutProperty(layerId, "visibility", vis ? "visible" : "none");
        }
      });
    });

    const setVis = (layerId: string, show: boolean) => {
      if (map.getLayer(layerId)) {
        map.setLayoutProperty(layerId, "visibility", show ? "visible" : "none");
      }
    };

    const ov = store.brujulaOverlay;
    setVis("radar-outline-fill", isBrujula && ov.showRadarOutline);
    setVis("radar-outline-line", isBrujula && ov.showRadarOutline);
    setVis("huella-real-fill", (isBrujula && ov.showRealFootprint) || isDelta);
    setVis("huella-real-line", (isBrujula && ov.showRealFootprint) || isDelta);
    setVis("brujula-hogares-pts", isBrujula && !isVis && store.layerVisibility.hogares_points);
    setVis("brujula-anomalies-halo", isBrujula && !isVis && store.layerVisibility.hogares_points);
    setVis("delta-hogares-pts", isDelta && !isVis && store.layerVisibility.hogares_points);

    if (isDelta && map.getLayer("delta-hogares-pts")) {
      const dFilters: any[] = ["all"];
      if (store.deltaRouteFilter) {
        dFilters.push(["==", ["get", "ruta_asignada"], store.deltaRouteFilter]);
      }
      if (store.deltaLevelFilter) {
        dFilters.push(["==", ["get", "nivel_delta"], store.deltaLevelFilter]);
      }
      if (store.deltaOnlySinRsh) {
        dFilters.push(["==", ["get", "sin_linea_base_rsh"], true]);
      }
      map.setFilter("delta-hogares-pts", (dFilters.length > 1 ? dFilters : null) as maplibregl.FilterSpecification | null);
    }

    if (isBrujula && map.getLayer("brujula-hogares-pts")) {
      const filters: any[] = ["all"];
      if (store.brujulaQuadrant) {
        filters.push(["==", ["get", "cuadrante"], store.brujulaQuadrant]);
      }
      if (store.brujulaOnlySinRsh) {
        filters.push(["==", ["get", "sin_linea_base_rsh"], true]);
      }
      const activeFilter = (filters.length > 1 ? filters : null) as maplibregl.FilterSpecification | null;
      map.setFilter("brujula-hogares-pts", activeFilter);

      if (map.getLayer("brujula-anomalies-halo")) {
        const haloFilters: any[] = ["all", ["==", ["get", "es_anomalia"], true]];
        if (store.brujulaQuadrant) {
          haloFilters.push(["==", ["get", "cuadrante"], store.brujulaQuadrant]);
        }
        if (store.brujulaOnlySinRsh) {
          haloFilters.push(["==", ["get", "sin_linea_base_rsh"], true]);
        }
        map.setFilter("brujula-anomalies-halo", haloFilters as maplibregl.FilterSpecification);
      }

      if (ov.anomaliesOnly) {
        map.setPaintProperty("brujula-hogares-pts", "circle-opacity", [
          "case",
          ["==", ["get", "es_anomalia"], true],
          0.98,
          0.14,
        ]);
      } else {
        map.setPaintProperty("brujula-hogares-pts", "circle-opacity", 0.92);
      }
    }
  }, [
    store.activePhase,
    store.layerVisibility,
    store.brujulaOverlay,
    store.brujulaQuadrant,
    store.brujulaOnlySinRsh,
    store.deltaRouteFilter,
    store.deltaLevelFilter,
    store.deltaOnlySinRsh,
    effective3D,
    store.user?.rol,
    mapReady,
  ]);

  // Fetch map layers from PostGIS/FastAPI according to active phase
  useEffect(() => {
    if (!store.token || !mapReady || !mapRef.current) return;
    let cancelled = false;
    const munsParam = store.codMuns.join(",");
    const url =
      store.activePhase === "BRUJULA"
        ? `/api/brujula/map-layers?cod_muns=${encodeURIComponent(munsParam)}&evento_id=${encodeURIComponent(store.eventoId)}&buffer_m=${bufMeters}${hzBufQuery}&hazard_filter=${store.hazardFilter}`
        : store.activePhase === "DELTA"
        ? `/api/delta/map-layers?cod_muns=${encodeURIComponent(munsParam)}&evento_id=${encodeURIComponent(store.eventoId)}&entry_mode=${store.deltaEntryMode}&buffer_m=${bufMeters}${hzBufQuery}&hazard_filter=${store.hazardFilter}`
        : `/api/radar/map-layers?cod_muns=${encodeURIComponent(munsParam)}&buffer_m=${bufMeters}${hzBufQuery}&hazard_filter=${store.hazardFilter}`;

    setLayersLoading(true);
    apiFetch<any>(url)
      .then((data) => {
        if (cancelled) return;
        const map = mapRef.current;
        if (!map) {
          setLayersLoading(false);
          return;
        }
        [
          "municipios",
          "lugares_poblados",
          "lugares_poblados_labels",
          "cultivos",
          "rios",
          "buffers",
          "amenazas",
          "amenazas_usuario",
          "radar_outline",
          "huella_real",
          "h3_hotspots",
          "albergues",
          "red_medica",
          "hogares_points",
          "brujula_hogares_points",
          "delta_hogares_points",
        ].forEach((k) => {
          const src = map.getSource(k) as maplibregl.GeoJSONSource | undefined;
          if (src && data[k]) src.setData(data[k]);
        });
        if (lastMunsKeyRef.current !== munsParam) {
          lastMunsKeyRef.current = munsParam;
          const b = computeGeoJsonBounds([data.municipios]);
          if (b) map.fitBounds(b, { padding: 36, duration: 500, pitch: effective3D ? 48 : 0 });
        }
        setLayersLoading(false);
      })
      .catch(() => {
        if (!cancelled) setLayersLoading(false);
      });

    apiFetch<{ shapes: DrawnShapeItem[] }>("/api/radar/drawn-shapes")
      .then((d) => {
        if (!cancelled) setDrawnShapesList(d.shapes);
      })
      .catch(() => {});

    return () => {
      cancelled = true;
    };
  }, [
    store.token,
    store.activePhase,
    store.eventoId,
    store.deltaEntryMode,
    store.codMuns,
    bufMeters,
    store.bufferPerHazard,
    store.hazardBuffersM,
    store.hazardFilter,
    store.user?.rol,
    store.user?.institucion,
    store.refreshCounter,
    mapReady,
  ]);

  // Live rubber-band preview GeoJSON (vertices + live polygon fill/line + hover cursor preview)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const src = map.getSource("draft_shape") as maplibregl.GeoJSONSource | undefined;
    if (!src) return;

    const feats: GeoJSON.Feature[] = draftPts.map((pt) => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: pt },
      properties: {},
    }));

    if (store.drawTool === "poly_reg" && draftPts.length === 1 && hoverPt) {
      const [x1, y1] = draftPts[0];
      const [x2, y2] = hoverPt;
      feats.push({
        type: "Feature",
        geometry: {
          type: "Polygon",
          coordinates: [
            [
              [x1, y1],
              [x2, y1],
              [x2, y2],
              [x1, y2],
              [x1, y1],
            ],
          ],
        },
        properties: {},
      });
    } else if (store.drawTool === "poly_irr") {
      const liveCoords = hoverPt ? [...draftPts, hoverPt] : [...draftPts];
      if (liveCoords.length >= 3) {
        feats.push({
          type: "Feature",
          geometry: { type: "Polygon", coordinates: [[...liveCoords, liveCoords[0]]] },
          properties: {},
        });
      } else if (liveCoords.length === 2) {
        feats.push({
          type: "Feature",
          geometry: { type: "LineString", coordinates: liveCoords },
          properties: {},
        });
      }
    } else if (store.drawTool === "line") {
      const liveCoords = hoverPt ? [...draftPts, hoverPt] : [...draftPts];
      if (liveCoords.length >= 2) {
        feats.push({
          type: "Feature",
          geometry: { type: "LineString", coordinates: liveCoords },
          properties: {},
        });
      }
    } else if (store.drawTool === "coord" && hoverPt) {
      const ring = makeApproxCirclePoly(hoverPt, Math.max(50, bufMeters));
      feats.push({
        type: "Feature",
        geometry: { type: "Polygon", coordinates: [ring] },
        properties: {},
      });
    }

    src.setData({ type: "FeatureCollection", features: feats });
  }, [draftPts, hoverPt, store.drawTool, bufMeters, mapReady]);

  // Map click, mousemove, dblclick & keyboard handlers for drawing
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;

    const onMouseMove = (ev: maplibregl.MapMouseEvent) => {
      if (drawToolRef.current === "select") return;
      setHoverPt([Number(ev.lngLat.lng.toFixed(6)), Number(ev.lngLat.lat.toFixed(6))]);
    };

    const onClick = async (ev: maplibregl.MapMouseEvent) => {
      const tool = drawToolRef.current;
      if (tool === "select") return;
      if (store.user?.rol === "visualizador") {
        store.showToast("🔒 Rol 'visualizador' no puede trazar áreas de amenaza.", "error");
        return;
      }
      const pt: [number, number] = [Number(ev.lngLat.lng.toFixed(6)), Number(ev.lngLat.lat.toFixed(6))];

      if (tool === "coord") {
        await submitDrawnShape("coord", [pt], 4326);
        return;
      }
      if (tool === "poly_reg") {
        const curPts = draftPtsRef.current;
        if (curPts.length === 0) {
          setDraftPts([pt]);
        } else {
          const [x1, y1] = curPts[0];
          const [x2, y2] = pt;
          const rect: Array<[number, number]> = [
            [x1, y1],
            [x2, y1],
            [x2, y2],
            [x1, y2],
            [x1, y1],
          ];
          setDraftPts([]);
          await submitDrawnShape("poly_reg", rect, 4326);
        }
        return;
      }
      setDraftPts((prev) => [...prev, pt]);
    };

    const onDblClick = (ev: maplibregl.MapMouseEvent) => {
      const tool = drawToolRef.current;
      if (tool !== "poly_irr" && tool !== "line") return;
      ev.preventDefault();
      // Remove duplicate last click caused right before dblclick if very close
      const curPts = draftPtsRef.current;
      const dedup =
        curPts.length >= 2 &&
        Math.abs(curPts[curPts.length - 1][0] - curPts[curPts.length - 2][0]) < 1e-6 &&
        Math.abs(curPts[curPts.length - 1][1] - curPts[curPts.length - 2][1]) < 1e-6
          ? curPts.slice(0, -1)
          : curPts;
      draftPtsRef.current = dedup;
      setDraftPts(dedup);
      handleCloseDraft();
    };

    const onKeyDown = (ev: KeyboardEvent) => {
      const tool = drawToolRef.current;
      if (tool === "select") return;
      if (ev.key === "Escape") {
        setDraftPts([]);
        setHoverPt(null);
        store.setDrawTool("select");
      } else if (ev.key === "Backspace" && (tool === "poly_irr" || tool === "line")) {
        const tag = (ev.target as HTMLElement)?.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA") return;
        ev.preventDefault();
        setDraftPts((prev) => prev.slice(0, -1));
      } else if (ev.key === "Enter" && (tool === "poly_irr" || tool === "line")) {
        const tag = (ev.target as HTMLElement)?.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA") return;
        ev.preventDefault();
        handleCloseDraft();
      }
    };

    map.on("mousemove", onMouseMove);
    map.on("click", onClick);
    map.on("dblclick", onDblClick);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      map.off("mousemove", onMouseMove);
      map.off("click", onClick);
      map.off("dblclick", onDblClick);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [store.user?.rol, store.drawPersistence, store.drawSeverity, store.drawHazardType, store.drawName, bufMeters, mapReady]);

  return (
    <div className="space-y-2">
      {/* Barra SIG Externa + Motor Unificado de Atributos + Gestor Capas/Leyenda */}
      <MapGisToolbar
        draftPtsCount={draftPts.length}
        shapes={drawnShapesList}
        onCloseDraft={handleCloseDraft}
        onUndoDraftPoint={() => setDraftPts((prev) => prev.slice(0, -1))}
        onCancelDraft={() => {
          setDraftPts([]);
          setHoverPt(null);
        }}
        onOpenExactCoordModal={() => setCoordModalOpen(true)}
        onDeleteShape={handleDeleteShape}
        onClearTemporales={handleClearTemporales}
      />

      {/* Lienzo MapLibre 100% despejado sin paneles flotantes que tapen el territorio */}
      <div className="merc-panel relative overflow-hidden" style={{ minHeight: "540px" }}>
        <div ref={containerRef} className="w-full h-[540px]" />
        {layersLoading && (
          <MercLoader
            variant="overlay"
            title="Sincronizando visor geoespacial"
            label="Cargando capas PostGIS EPSG:32616..."
          />
        )}

        {/* Aviso RBAC mínimo no intrusivo en rol visualizador */}
        {store.user?.rol === "visualizador" && (
          <div className="absolute top-2.5 right-2.5 z-10 px-2.5 py-1 rounded-lg bg-rose-600/90 text-white font-bold text-[10px] shadow pointer-events-none">
            👁️ Visualizador: Puntos individuales ocultos
          </div>
        )}

        {/* Barra de Superposición Táctica Directa (Exclusiva BRÚJULA · 1 sola instancia WebGL) */}
        {store.activePhase === "BRUJULA" && (
          <div className="absolute bottom-2.5 left-2.5 right-14 z-10 flex flex-col gap-1.5 pointer-events-none">
            <div className="px-2.5 py-1.5 rounded-xl bg-slate-950/90 border border-indigo-500/50 backdrop-blur flex flex-wrap items-center gap-1.5 text-[11px] pointer-events-auto shadow-xl">
              <span className="font-extrabold text-indigo-300 px-1">Superposición Táctica:</span>
              <button
                type="button"
                onClick={() => store.setBrujulaOverlay({ showRadarOutline: !store.brujulaOverlay.showRadarOutline })}
                className={`px-2 py-1 rounded-lg font-bold border transition ${
                  store.brujulaOverlay.showRadarOutline
                    ? "bg-sky-500/25 border-sky-400 text-sky-200"
                    : "border-slate-700 text-slate-400"
                }`}
              >
                {store.brujulaOverlay.showRadarOutline ? "✓" : "○"} Contorno Pronóstico RADAR
              </button>
              <button
                type="button"
                onClick={() => store.setBrujulaOverlay({ showRealFootprint: !store.brujulaOverlay.showRealFootprint })}
                className={`px-2 py-1 rounded-lg font-bold border transition ${
                  store.brujulaOverlay.showRealFootprint
                    ? "bg-indigo-500/35 border-indigo-400 text-indigo-100"
                    : "border-slate-700 text-slate-400"
                }`}
              >
                {store.brujulaOverlay.showRealFootprint ? "✓" : "○"} Huella Real Evento
              </button>
              <button
                type="button"
                onClick={() => store.setBrujulaOverlay({ anomaliesOnly: !store.brujulaOverlay.anomaliesOnly })}
                className={`px-2.5 py-1 rounded-lg font-extrabold transition ${
                  store.brujulaOverlay.anomaliesOnly
                    ? "bg-rose-600 text-white shadow"
                    : "border border-rose-400/50 text-rose-200 hover:bg-rose-500/20"
                }`}
              >
                ⚡ {store.brujulaOverlay.anomaliesOnly ? "Mostrando Solo Anomalías (Q2 + Q3)" : "Resaltar Solo Anomalías"}
              </button>
            </div>
            <div className="px-2.5 py-1 rounded-lg bg-slate-950/85 border border-slate-800 flex flex-wrap items-center gap-3 text-[10px] text-slate-200 pointer-events-auto">
              <span><strong className="text-emerald-400">●</strong> Q1 Confirmado</span>
              <span><strong className="text-amber-400">●</strong> Q2 Nuevo/Desborde</span>
              <span><strong className="text-rose-500">◎</strong> Q3 Subregistro Crítico</span>
              <span><strong className="text-slate-400">●</strong> Q4 Zona Salvada</span>
              <span><strong className="text-pink-400">◯</strong> SIN_LINEA_BASE_RSH</span>
            </div>
          </div>
        )}

        {/* Mini-leyenda DELTA en esquina */}
        {store.activePhase === "DELTA" && (
          <div className="absolute bottom-2.5 left-2.5 z-10 px-2.5 py-1.5 rounded-xl bg-slate-950/90 border border-emerald-500/50 backdrop-blur flex flex-wrap items-center gap-2.5 text-[10px] text-slate-200 pointer-events-none">
            <span className="font-extrabold text-emerald-300">Intensidad DELTA:</span>
            <span><strong className="text-rose-400">●</strong> Crítica (≥75%)</span>
            <span><strong className="text-amber-400">●</strong> Alta (55–74%)</span>
            <span><strong className="text-cyan-400">●</strong> Media (30–54%)</span>
            <span><strong className="text-emerald-400">●</strong> Baja (&lt;30%)</span>
            <span><strong className="text-pink-400">◯</strong> SIN_LINEA_BASE_RSH</span>
          </div>
        )}

        {/* Mini-leyenda opcional en esquina (activada desde Gestor de Capas y Leyenda) */}
        {store.miniLegendVisible && store.activePhase === "RADAR" && (
          <div className="absolute bottom-2.5 left-2.5 z-10 px-2.5 py-1.5 rounded-xl bg-slate-900/90 border border-slate-700 backdrop-blur flex flex-wrap items-center gap-2.5 text-[10px] text-slate-200 pointer-events-none">
            <span><strong className="text-rose-400">▲</strong> Alta</span>
            <span><strong className="text-orange-400">◆</strong> Media</span>
            <span><strong className="text-blue-400">●</strong> Baja</span>
            <span><strong className="text-cyan-300">▭</strong> Trazo/WFS/Shape</span>
            <span><strong className="text-teal-400">✓</strong> Albergue Apto</span>
            <span><strong className="text-red-400">✕</strong> Albergue Riesgo</span>
            <span className="font-mono text-slate-400">
              {store.bufferPerHazard
                ? `Buffer: 🌊${formatCompactMeters(store.hazardBuffersM.INUNDACION)} ⛰️${formatCompactMeters(
                    store.hazardBuffersM.DESLIZAMIENTO
                  )} ☀️${formatCompactMeters(store.hazardBuffersM.SEQUIA)} 🌋${formatCompactMeters(
                    store.hazardBuffersM.SISMO
                  )}`
                : `Buffer: ${bufMeters}m`}
            </span>
          </div>
        )}
      </div>

      {/* Modal de Coordenada Exacta para modo ◎ Punto */}
      {coordModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4">
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              const rx = Number(exactX);
              const ry = Number(exactY);
              if (!Number.isFinite(rx) || !Number.isFinite(ry)) {
                store.showToast("Coordenada inválida", "error");
                return;
              }
              await submitDrawnShape("coord", [[rx, ry]], exactSrid);
              setCoordModalOpen(false);
            }}
            className="merc-panel w-full max-w-md p-4 space-y-3 text-xs"
          >
            <h3 className="font-bold text-sm">◎ Trazar Amenaza Puntual por Coordenada Exacta</h3>
            <div className="grid grid-cols-3 gap-2">
              <label className="block space-y-1">
                <span>CRS</span>
                <select
                  value={exactSrid}
                  onChange={(e) => setExactSrid(Number(e.target.value) as 4326 | 32616)}
                  className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900"
                >
                  <option value={4326}>WGS84</option>
                  <option value={32616}>UTM 16N</option>
                </select>
              </label>
              <label className="block space-y-1">
                <span>X / Lon</span>
                <input
                  value={exactX}
                  onChange={(e) => setExactX(e.target.value)}
                  className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900 font-mono"
                />
              </label>
              <label className="block space-y-1">
                <span>Y / Lat</span>
                <input
                  value={exactY}
                  onChange={(e) => setExactY(e.target.value)}
                  className="w-full px-2 py-1 rounded border border-slate-700 bg-slate-900 font-mono"
                />
              </label>
            </div>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setCoordModalOpen(false)} className="px-3 py-1 rounded border border-slate-700">
                Cancelar
              </button>
              <button type="submit" className="px-3 py-1 rounded font-bold bg-sky-500 text-slate-950">
                Proyectar y Cruzar
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};
