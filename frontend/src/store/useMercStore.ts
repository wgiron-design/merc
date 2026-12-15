import { create } from "zustand";
import { persist } from "zustand/middleware";
import type {
  ActivePhase,
  AggOp,
  BrujulaOutputKind,
  BrujulaOverlayConfig,
  BrujulaQuadrant,
  DeltaEntryMode,
  DeltaLevel,
  DeltaRouteCode,
  DeltaSubtab,
  DeltaVectorWeights,
  DrawTool,
  EscudoBudgetMode,
  EscudoNaFilter,
  EscudoOutputKind,
  EthicalWeights,
  FormulaWeights,
  GisPanelMode,
  HazardBufferMap,
  HazardFilter,
  LayerVisibilityMap,
  MapLayerKey,
  MercUser,
  StratumBasis,
  ThreatType,
  ViewMode,
} from "../types/merc";

const AUTH_SESSION_KEY = "merc_v11_auth_session";

function readSessionAuth(): { token: string | null; user: MercUser | null } {
  try {
    if (typeof window === "undefined" || !window.sessionStorage) {
      return { token: null, user: null };
    }
    const raw = window.sessionStorage.getItem(AUTH_SESSION_KEY);
    if (!raw) return { token: null, user: null };
    const parsed = JSON.parse(raw) as { token?: unknown; user?: unknown };
    if (typeof parsed.token === "string" && parsed.token && parsed.user && typeof parsed.user === "object") {
      return { token: parsed.token, user: parsed.user as MercUser };
    }
  } catch {
    // Ignore malformed sessionStorage payload
  }
  return { token: null, user: null };
}

function writeSessionAuth(token: string | null, user: MercUser | null): void {
  try {
    if (typeof window === "undefined" || !window.sessionStorage) return;
    if (token && user) {
      window.sessionStorage.setItem(AUTH_SESSION_KEY, JSON.stringify({ token, user }));
    } else {
      window.sessionStorage.removeItem(AUTH_SESSION_KEY);
    }
  } catch {
    // Ignore storage quota/security errors
  }
}

function clearLegacyLocalAuth(): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) return;
    const raw = window.localStorage.getItem("merc_v11_store");
    if (!raw) return;
    const parsed = JSON.parse(raw) as { state?: Record<string, unknown> };
    if (parsed?.state && ("token" in parsed.state || "user" in parsed.state)) {
      delete parsed.state.token;
      delete parsed.state.user;
      window.localStorage.setItem("merc_v11_store", JSON.stringify(parsed));
    }
  } catch {
    // Ignore malformed localStorage payload
  }
}

clearLegacyLocalAuth();
const initialSessionAuth = readSessionAuth();

const DEFAULT_LAYER_VISIBILITY: LayerVisibilityMap = {
  municipios: true,
  lugares_poblados: true,
  cultivos: true,
  rios: true,
  buffers: true,
  amenazas: true,
  amenazas_usuario: true,
  h3_hotspots: true,
  hogares_points: true,
  red_medica: true,
  albergues: true,
};

interface MercState {
  activePhase: ActivePhase;
  token: string | null;
  user: MercUser | null;
  theme: "dark" | "light";
  viewMode: ViewMode;
  codMuns: string[];
  eventoId: string;
  activeCorteId: string;
  bufferVal: number;
  bufferUnit: "m" | "km";
  bufferPerHazard: boolean;
  hazardBuffersM: HazardBufferMap;
  hazardFilter: HazardFilter;
  stratumBasis: StratumBasis;
  weights: FormulaWeights;
  mzFactor: number;
  pobladoFilter: string | null;
  sevFilter: "ALTA" | "MEDIA" | "BAJA" | null;
  zoneFilter: "ALL" | "NUCLEO" | "BUFFER" | "OVERLAP";
  aggOp: AggOp;
  compareRsh2: boolean;
  page: number;
  brujulaQuadrant: BrujulaQuadrant | null;
  brujulaOnlySinRsh: boolean;
  brujulaOnlyAmbiguous: boolean;
  brujulaOutputTab: BrujulaOutputKind;
  brujulaOverlay: BrujulaOverlayConfig;
  bonoCriticoQ: number;
  bonoAltoQ: number;
  bonoMedioQ: number;
  ethicalWeights: EthicalWeights;
  escudoBudgetMode: EscudoBudgetMode;
  escudoAcumulable: boolean;
  escudoTechoQ: number;
  escudoCupos: { mides: number; maga: number; conred: number };
  escudoMontos: { mides: number; maga: number; conred: number };
  escudoEnabledProgs: { mides: boolean; maga: boolean; conred: boolean };
  escudoUmbralLpavMin: number;
  escudoNaFilter: EscudoNaFilter;
  escudoOutputTab: EscudoOutputKind;
  escudoViewSource: "AUTO" | "SIMULACION_VIVA" | "BLOQUEADO_DB";
  deltaEntryMode: DeltaEntryMode;
  deltaSubtab: DeltaSubtab;
  deltaRouteFilter: DeltaRouteCode | null;
  deltaLevelFilter: DeltaLevel | null;
  deltaOnlySinRsh: boolean;
  deltaWeights: DeltaVectorWeights;
  is3D: boolean;
  drawTool: DrawTool;
  gisPanel: GisPanelMode;
  drawName: string;
  drawHazardType: ThreatType;
  drawPersistence: "TEMPORAL" | "PERMANENTE";
  drawSeverity: "ALTA" | "MEDIA" | "BAJA";
  layerVisibility: LayerVisibilityMap;
  legendOpen: boolean;
  miniLegendVisible: boolean;
  toast: { text: string; kind?: "ok" | "warn" | "error" } | null;
  refreshCounter: number;

  setActivePhase: (p: ActivePhase) => void;
  setAuth: (token: string | null, user: MercUser | null) => void;
  logout: () => void;
  setTheme: (t: "dark" | "light") => void;
  setViewMode: (v: ViewMode) => void;
  toggleMun: (codMun: string) => void;
  setCodMuns: (muns: string[]) => void;
  setEventoId: (id: string) => void;
  setActiveCorteId: (id: string) => void;
  setBuffer: (val: number, unit?: "m" | "km") => void;
  setBufferPerHazard: (v: boolean) => void;
  setHazardBufferMeters: (threat: ThreatType, meters: number) => void;
  setAllHazardBuffersMeters: (next: HazardBufferMap) => void;
  setHazardFilter: (h: HazardFilter) => void;
  setStratumBasis: (s: StratumBasis) => void;
  setWeights: (w: Partial<FormulaWeights>) => void;
  setPobladoFilter: (k: string | null) => void;
  setSevFilter: (s: "ALTA" | "MEDIA" | "BAJA" | null) => void;
  setZoneFilter: (z: "ALL" | "NUCLEO" | "BUFFER" | "OVERLAP") => void;
  setAggOp: (op: AggOp) => void;
  setCompareRsh2: (c: boolean) => void;
  setPage: (p: number) => void;
  setBrujulaQuadrant: (q: BrujulaQuadrant | null) => void;
  setBrujulaOnlySinRsh: (v: boolean) => void;
  setBrujulaOnlyAmbiguous: (v: boolean) => void;
  setBrujulaOutputTab: (t: BrujulaOutputKind) => void;
  setBrujulaOverlay: (patch: Partial<BrujulaOverlayConfig>) => void;
  setBonoParams: (crit: number, alto: number, medio: number) => void;
  setEthicalWeights: (patch: Partial<EthicalWeights>) => void;
  setEscudoBudgetMode: (m: EscudoBudgetMode) => void;
  setEscudoAcumulable: (a: boolean) => void;
  setEscudoTechoQ: (q: number) => void;
  setEscudoCupos: (patch: Partial<{ mides: number; maga: number; conred: number }>) => void;
  setEscudoMontos: (patch: Partial<{ mides: number; maga: number; conred: number }>) => void;
  setEscudoEnabledProgs: (patch: Partial<{ mides: boolean; maga: boolean; conred: boolean }>) => void;
  setEscudoUmbralLpavMin: (v: number) => void;
  setEscudoNaFilter: (f: EscudoNaFilter) => void;
  setEscudoOutputTab: (t: EscudoOutputKind) => void;
  setEscudoViewSource: (s: "AUTO" | "SIMULACION_VIVA" | "BLOQUEADO_DB") => void;
  setDeltaEntryMode: (m: DeltaEntryMode) => void;
  setDeltaSubtab: (t: DeltaSubtab) => void;
  setDeltaRouteFilter: (r: DeltaRouteCode | null) => void;
  setDeltaLevelFilter: (l: DeltaLevel | null) => void;
  setDeltaOnlySinRsh: (v: boolean) => void;
  setDeltaWeights: (patch: Partial<DeltaVectorWeights>) => void;
  setIs3D: (v: boolean) => void;
  setDrawTool: (t: DrawTool) => void;
  setGisPanel: (m: GisPanelMode) => void;
  setDrawName: (n: string) => void;
  setDrawHazardType: (t: ThreatType) => void;
  setDrawPersistence: (p: "TEMPORAL" | "PERMANENTE") => void;
  setDrawSeverity: (s: "ALTA" | "MEDIA" | "BAJA") => void;
  toggleLayerVisibility: (key: MapLayerKey) => void;
  setAllLayersVisibility: (visible: boolean) => void;
  setLegendOpen: (open: boolean) => void;
  setMiniLegendVisible: (vis: boolean) => void;
  showToast: (text: string, kind?: "ok" | "warn" | "error") => void;
  bumpRefresh: () => void;
}

export const useMercStore = create<MercState>()(
  persist(
    (set, get) => ({
      activePhase: "RADAR",
      token: initialSessionAuth.token,
      user: initialSessionAuth.user,
      theme: "dark",
      viewMode: "split",
      codMuns: ["1607", "1909", "2211"],
      eventoId: "EVT-2026-POL-01",
      activeCorteId: "CORTE-RADAR-2026-11A",
      bufferVal: 1.0,
      bufferUnit: "km",
      bufferPerHazard: false,
      hazardBuffersM: { INUNDACION: 1000, DESLIZAMIENTO: 500, SEQUIA: 0, SISMO: 1500 },
      hazardFilter: "ALL",
      stratumBasis: "pmt_clas",
      weights: {
        w_amenaza: 35,
        w_pobreza: 30,
        w_vivienda: 20,
        w_cultivo: 15,
        w_jefatura_femenina: 0,
        w_discapacidad: 0,
        cooc_factor: 1.15,
      },
      mzFactor: 1.43115,
      pobladoFilter: null,
      sevFilter: null,
      zoneFilter: "ALL",
      aggOp: "SUM",
      compareRsh2: false,
      page: 1,
      brujulaQuadrant: null,
      brujulaOnlySinRsh: false,
      brujulaOnlyAmbiguous: false,
      brujulaOutputTab: "LFHE",
      brujulaOverlay: {
        showRadarOutline: true,
        showRealFootprint: true,
        anomaliesOnly: false,
      },
      bonoCriticoQ: 1500,
      bonoAltoQ: 1000,
      bonoMedioQ: 600,
      ethicalWeights: {
        peso_lpav: 55,
        peso_pobreza_extrema: 15,
        peso_ninez: 12,
        peso_jefatura_femenina: 9,
        peso_discapacidad: 9,
      },
      escudoBudgetMode: "TECHO_CUPOS_Q",
      escudoAcumulable: true,
      escudoTechoQ: 0,
      escudoCupos: { mides: 2500, maga: 1800, conred: 2000 },
      escudoMontos: { mides: 800, maga: 650, conred: 450 },
      escudoEnabledProgs: { mides: true, maga: true, conred: true },
      escudoUmbralLpavMin: 0,
      escudoNaFilter: "ALL",
      escudoOutputTab: "BOLETIN_ACTA_MERC_PSA",
      escudoViewSource: "AUTO",
      deltaEntryMode: "AUTO",
      deltaSubtab: "TABLERO",
      deltaRouteFilter: null,
      deltaLevelFilter: null,
      deltaOnlySinRsh: false,
      deltaWeights: { w_viv: 30, w_ing: 25, w_prod: 25, w_alim: 20, cooc_factor: 1.1 },
      is3D: true,
      drawTool: "select",
      gisPanel: "none",
      drawName: "",
      drawHazardType: "INUNDACION",
      drawPersistence: "TEMPORAL",
      drawSeverity: "ALTA",
      layerVisibility: DEFAULT_LAYER_VISIBILITY,
      legendOpen: false,
      miniLegendVisible: false,
      toast: null,
      refreshCounter: 0,

      setActivePhase: (activePhase) => set({ activePhase, page: 1, drawTool: "select", gisPanel: "none" }),
      setAuth: (token, user) => {
        writeSessionAuth(token, user);
        set({ token, user });
      },
      logout: () => {
        writeSessionAuth(null, null);
        set({ token: null, user: null });
      },
      setTheme: (theme) => {
        document.documentElement.classList.toggle("dark", theme === "dark");
        document.documentElement.classList.toggle("light", theme === "light");
        set({ theme });
      },
      setViewMode: (viewMode) => set({ viewMode }),
      toggleMun: (codMun) => {
        const cur = get().codMuns;
        if (cur.includes(codMun)) {
          if (cur.length <= 1) {
            get().showToast("El ámbito municipal requiere al menos 1 municipio activo.", "warn");
            return;
          }
          set({ codMuns: cur.filter((c) => c !== codMun), pobladoFilter: null, page: 1 });
        } else {
          set({ codMuns: [...cur, codMun], pobladoFilter: null, page: 1 });
        }
      },
      setCodMuns: (codMuns) => set({ codMuns: codMuns.length ? codMuns : ["1607"], pobladoFilter: null, page: 1 }),
      setEventoId: (eventoId) => set({ eventoId }),
      setActiveCorteId: (activeCorteId) => set({ activeCorteId }),
      setBuffer: (val, unit) => {
        const nextUnit = unit ?? get().bufferUnit;
        const max = nextUnit === "km" ? 25 : 25000;
        set({ bufferVal: Math.max(0, Math.min(max, val)), bufferUnit: nextUnit, page: 1 });
      },
      setBufferPerHazard: (bufferPerHazard) => set({ bufferPerHazard, page: 1 }),
      setHazardBufferMeters: (threat, meters) =>
        set({
          hazardBuffersM: {
            ...get().hazardBuffersM,
            [threat]: Math.max(0, Math.min(25000, Math.round(meters))),
          },
          page: 1,
        }),
      setAllHazardBuffersMeters: (next) =>
        set({
          hazardBuffersM: {
            INUNDACION: Math.max(0, Math.min(25000, Math.round(next.INUNDACION))),
            DESLIZAMIENTO: Math.max(0, Math.min(25000, Math.round(next.DESLIZAMIENTO))),
            SEQUIA: Math.max(0, Math.min(25000, Math.round(next.SEQUIA))),
            SISMO: Math.max(0, Math.min(25000, Math.round(next.SISMO))),
          },
          page: 1,
        }),
      setHazardFilter: (hazardFilter) => set({ hazardFilter, page: 1 }),
      setStratumBasis: (stratumBasis) => set({ stratumBasis, page: 1 }),
      setWeights: (w) => set({ weights: { ...get().weights, ...w }, page: 1 }),
      setPobladoFilter: (pobladoFilter) => set({ pobladoFilter, page: 1 }),
      setSevFilter: (sevFilter) => set({ sevFilter, page: 1 }),
      setZoneFilter: (zoneFilter) => set({ zoneFilter, page: 1 }),
      setAggOp: (aggOp) => set({ aggOp }),
      setCompareRsh2: (compareRsh2) => set({ compareRsh2 }),
      setPage: (page) => set({ page: Math.max(1, page) }),
      setBrujulaQuadrant: (brujulaQuadrant) => set({ brujulaQuadrant, brujulaOnlySinRsh: false, brujulaOnlyAmbiguous: false, page: 1 }),
      setBrujulaOnlySinRsh: (brujulaOnlySinRsh) => set({ brujulaOnlySinRsh, brujulaQuadrant: brujulaOnlySinRsh ? "NUEVO_NO_PREVISTO" : get().brujulaQuadrant, brujulaOnlyAmbiguous: false, page: 1 }),
      setBrujulaOnlyAmbiguous: (brujulaOnlyAmbiguous) => set({ brujulaOnlyAmbiguous, brujulaOnlySinRsh: false, page: 1 }),
      setBrujulaOutputTab: (brujulaOutputTab) => set({ brujulaOutputTab, page: 1 }),
      setBrujulaOverlay: (patch) => set({ brujulaOverlay: { ...get().brujulaOverlay, ...patch } }),
      setBonoParams: (bonoCriticoQ, bonoAltoQ, bonoMedioQ) => set({ bonoCriticoQ, bonoAltoQ, bonoMedioQ }),
      setEthicalWeights: (patch) => set({ ethicalWeights: { ...get().ethicalWeights, ...patch }, page: 1 }),
      setEscudoBudgetMode: (escudoBudgetMode) => set({ escudoBudgetMode, page: 1 }),
      setEscudoAcumulable: (escudoAcumulable) => set({ escudoAcumulable, page: 1 }),
      setEscudoTechoQ: (escudoTechoQ) => set({ escudoTechoQ: Math.max(0, escudoTechoQ), page: 1 }),
      setEscudoCupos: (patch) => set({ escudoCupos: { ...get().escudoCupos, ...patch }, page: 1 }),
      setEscudoMontos: (patch) => set({ escudoMontos: { ...get().escudoMontos, ...patch }, page: 1 }),
      setEscudoEnabledProgs: (patch) => set({ escudoEnabledProgs: { ...get().escudoEnabledProgs, ...patch }, page: 1 }),
      setEscudoUmbralLpavMin: (escudoUmbralLpavMin) => set({ escudoUmbralLpavMin, page: 1 }),
      setEscudoNaFilter: (escudoNaFilter) => set({ escudoNaFilter, page: 1 }),
      setEscudoOutputTab: (escudoOutputTab) => set({ escudoOutputTab }),
      setEscudoViewSource: (escudoViewSource) => set({ escudoViewSource, page: 1 }),
      setDeltaEntryMode: (deltaEntryMode) => set({ deltaEntryMode, page: 1 }),
      setDeltaSubtab: (deltaSubtab) => set({ deltaSubtab }),
      setDeltaRouteFilter: (deltaRouteFilter) => set({ deltaRouteFilter, page: 1 }),
      setDeltaLevelFilter: (deltaLevelFilter) => set({ deltaLevelFilter, page: 1 }),
      setDeltaOnlySinRsh: (deltaOnlySinRsh) => set({ deltaOnlySinRsh, page: 1 }),
      setDeltaWeights: (patch) => set({ deltaWeights: { ...get().deltaWeights, ...patch }, page: 1 }),
      setIs3D: (is3D) => set({ is3D }),
      setDrawTool: (drawTool) =>
        set({
          drawTool,
          gisPanel: drawTool !== "select" ? "none" : get().gisPanel,
        }),
      setGisPanel: (gisPanel) =>
        set({
          gisPanel,
          drawTool: gisPanel !== "none" ? "select" : get().drawTool,
        }),
      setDrawName: (drawName) => set({ drawName }),
      setDrawHazardType: (drawHazardType) => set({ drawHazardType }),
      setDrawPersistence: (drawPersistence) => set({ drawPersistence }),
      setDrawSeverity: (drawSeverity) => set({ drawSeverity }),
      toggleLayerVisibility: (key) =>
        set({
          layerVisibility: {
            ...get().layerVisibility,
            [key]: !get().layerVisibility[key],
          },
        }),
      setAllLayersVisibility: (visible) =>
        set({
          layerVisibility: {
            municipios: visible,
            lugares_poblados: visible,
            cultivos: visible,
            rios: visible,
            buffers: visible,
            amenazas: visible,
            amenazas_usuario: visible,
            h3_hotspots: visible,
            hogares_points: visible,
            red_medica: visible,
            albergues: visible,
          },
        }),
      setLegendOpen: (legendOpen) => set({ legendOpen }),
      setMiniLegendVisible: (miniLegendVisible) => set({ miniLegendVisible }),
      showToast: (text, kind = "ok") => {
        set({ toast: { text, kind } });
        setTimeout(() => {
          if (get().toast?.text === text) set({ toast: null });
        }, 4200);
      },
      bumpRefresh: () => set({ refreshCounter: get().refreshCounter + 1 }),
    }),
    {
      name: "merc_v11_store",
      partialize: (st) => ({
        activePhase: st.activePhase,
        theme: st.theme,
        viewMode: st.viewMode,
        codMuns: st.codMuns,
        eventoId: st.eventoId,
        bufferVal: st.bufferVal,
        bufferUnit: st.bufferUnit,
        bufferPerHazard: st.bufferPerHazard,
        hazardBuffersM: st.hazardBuffersM,
        stratumBasis: st.stratumBasis,
        weights: st.weights,
        brujulaOverlay: st.brujulaOverlay,
        is3D: st.is3D,
      }),
    }
  )
);

export function getBufferMeters(val: number, unit: "m" | "km"): number {
  return unit === "km" ? Math.round(val * 1000) : Math.round(val);
}

export function formatCompactMeters(m: number): string {
  if (m === 0) return "0m";
  return m >= 1000 && m % 100 === 0 ? `${+(m / 1000).toFixed(1)}km` : `${Math.round(m)}m`;
}

export function getActiveBuffersPayload(st: {
  bufferVal: number;
  bufferUnit: "m" | "km";
  bufferPerHazard: boolean;
  hazardBuffersM: HazardBufferMap;
}): { buffer_m: number; buffers_by_hazard: HazardBufferMap | null } {
  if (!st.bufferPerHazard) {
    return { buffer_m: getBufferMeters(st.bufferVal, st.bufferUnit), buffers_by_hazard: null };
  }
  const vals = Object.values(st.hazardBuffersM);
  return { buffer_m: Math.max(0, ...vals), buffers_by_hazard: st.hazardBuffersM };
}

export function getThreatBufferMeters(
  st: { bufferVal: number; bufferUnit: "m" | "km"; bufferPerHazard: boolean; hazardBuffersM: HazardBufferMap },
  threat: ThreatType
): number {
  return st.bufferPerHazard ? st.hazardBuffersM[threat] : getBufferMeters(st.bufferVal, st.bufferUnit);
}

export function serializeHazardBuffersQuery(map: HazardBufferMap | null): string {
  if (!map) return "";
  const raw = `INUNDACION:${map.INUNDACION},DESLIZAMIENTO:${map.DESLIZAMIENTO},SEQUIA:${map.SEQUIA},SISMO:${map.SISMO}`;
  return `&buffers_by_hazard=${encodeURIComponent(raw)}`;
}
