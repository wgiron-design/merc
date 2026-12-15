export type ActivePhase = "RADAR" | "ESCUDO" | "BRUJULA" | "DELTA";
export type DeltaEntryMode = "AUTO" | "CHAINED" | "PARAMETRIC";
export type DeltaSubtab = "TABLERO" | "COMUNITARIA_PRODUCTIVA" | "SIMULADOR" | "SEGUIMIENTO_RSH2";
export type DeltaRouteCode = "RUTA_A" | "RUTA_B" | "RUTA_C" | "RUTA_INTEGRAL_AB";
export type DeltaLevel = "Crítica" | "Alta" | "Media" | "Baja";
export type DeltaOutputKind = "TABLERO_DELTA_RSH2" | "MATRIZ_COMUNITARIA_PRODUCTIVA";

export interface DeltaVectorWeights {
  w_viv: number;
  w_ing: number;
  w_prod: number;
  w_alim: number;
  cooc_factor: number;
}
export type EscudoOutputKind = "BOLETIN_ACTA_MERC_PSA" | "NOMINA_ANTICIPATORIA_NA";
export type EscudoBatchState = "EN_TRAMITE" | "DESEMBOLSADO" | "CANCELADO_SIN_IMPACTO";
export type EscudoBudgetMode = "DEMANDA_TOTAL" | "TECHO_CUPOS_Q";
export type EscudoNaFilter = "ALL" | "CUBIERTO" | "MULTIPROGRAMA" | "BRECHA";

export interface EthicalWeights {
  peso_lpav: number;
  peso_pobreza_extrema: number;
  peso_ninez: number;
  peso_jefatura_femenina: number;
  peso_discapacidad: number;
}

export interface EscudoTriggerItem {
  tipo_amenaza: HazardFilter;
  nombre_escenario: string;
  fuente_oficial: "INSIVUMEH" | "CONRED" | "INSIVUMEH + CONRED";
  regla_umbral: string;
  ventana_valor: number;
  ventana_unidad: "horas" | "días";
  umbral_lpav_min: number;
  actualizado_por?: string;
  actualizado_en?: string;
}

export interface OllamaHealthStatus {
  online: boolean;
  hide_card: boolean;
  model: string;
  model_available: boolean;
  latency_ms: number;
  zero_pii_policy?: boolean;
  detail?: string;
}
export type BrujulaQuadrant =
  | "CONFIRMADO"
  | "NUEVO_NO_PREVISTO"
  | "SUBREGISTRO_CRITICO"
  | "PREVISTO_NO_ALCANZADO";
export type BrujulaOutputKind = "LFHE" | "NE" | "COE_MUNICIPAL";
export type RoleType = "visualizador" | "analista_tecnico" | "validador_pii" | "admin";
export type ViewMode = "map" | "split" | "dashboard";
export type DrawTool = "select" | "poly_reg" | "poly_irr" | "coord" | "line";
export type GisPanelMode = "none" | "wfs" | "shape";
export type ThreatType = "INUNDACION" | "DESLIZAMIENTO" | "SEQUIA" | "SISMO";
export type HazardBufferMap = Record<ThreatType, number>;
export type HazardFilter = "ALL" | ThreatType;
export type StratumBasis = "pmt_clas" | "nbi_clas" | "ipm_mix";
export type AggOp = "SUM" | "COUNT" | "COUNT_GT0" | "AVG" | "MIN" | "MAX" | "PCT";
export type MapLayerKey =
  | "municipios"
  | "lugares_poblados"
  | "cultivos"
  | "rios"
  | "buffers"
  | "amenazas"
  | "amenazas_usuario"
  | "h3_hotspots"
  | "hogares_points"
  | "red_medica"
  | "albergues";

export type LayerVisibilityMap = Record<MapLayerKey, boolean>;

export interface DrawnShapeItem {
  trazo_id: number;
  nombre: string;
  modo_dibujo: string;
  tipo_amenaza: ThreatType;
  nivel_severidad: "ALTA" | "MEDIA" | "BAJA";
  buffer_m: number;
  persistencia: "TEMPORAL" | "PERMANENTE";
  estado_aprobacion: "PROPUESTA" | "VIGENTE";
  institucion_autora: string;
  creado_por: string;
  crs_origen?: string;
  fuente_detalle?: string;
}

export interface MercUser {
  username: string;
  nombre_mostrar: string;
  rol: RoleType;
  institucion: "MIDES" | "MAGA" | "CONRED";
  ambito_territorial: string;
  cod_muns_permitidos: string[];
  pii_unlocked: boolean;
  pii_oficio?: string | null;
  pii_expira_en?: string | null;
}

export interface MunicipioItem {
  cod_mun: string;
  municipio: string;
  cod_depto: string;
  departamento: string;
  hogares_rsh: number;
  personas_rsh: number;
  es_piloto: boolean;
}

export interface EventoItem {
  evento_id: string;
  nombre: string;
  flujo: string;
  estado: string;
  corte_radar_id?: string | null;
  padron_version_id: string;
  activacion_escudo_id?: string | null;
  tiene_edan?: boolean;
}

export interface BrujulaOverlayConfig {
  showRadarOutline: boolean;
  showRealFootprint: boolean;
  anomaliesOnly: boolean;
}

export interface BrujulaHouseholdRow {
  hogar_id: number;
  edan_id?: number | null;
  cod_mun: string;
  municipio: string;
  ig6_cod_poblado: string;
  ig6_lugar_poblado: string;
  titular_visible: string;
  cui_visible: string;
  hogar_sin_adulto_registrado: boolean;
  sin_linea_base_rsh: boolean;
  es_ambiguo: boolean;
  cuadrante: BrujulaQuadrant;
  metodo_correlacion: string;
  filas_intrahogar_consolidadas: number;
  estrato_t0: string;
  lpav_congelado: number;
  personas_reales: number;
  menores_hogar: number;
  vec_viv: { cod: number; pct: number };
  vec_ing: { cod: number; pct: number };
  vec_prod: { cod: number; pct: number };
  vec_alim: { cod: number; pct: number };
  delta_pct: number;
  delta_cod: number;
  lfhe_score: number;
  prioridad_lfhe: string;
  cobertura_escudo: {
    programas: string[];
    estado: string;
    monto_total_q: number;
    monto_desembolsado_q: number;
    descuento_mides_q: number;
  };
  bono_bruto_q: number;
  bono_neto_q: number;
  estado_ne: string;
  utm16n_x: number;
  utm16n_y: number;
}

export interface BrujulaAnalysisResponse {
  evento: {
    evento_id: string;
    nombre: string;
    flujo: string;
    estado: string;
    corte_id: string;
    padron_version_id: string;
    activacion_escudo_id?: string | null;
    tiene_edan: boolean;
    es_cancelado_sin_impacto: boolean;
  };
  kpis_8: Array<{
    num: number;
    key: string;
    label: string;
    valor: number;
    hogares: number;
    sub: string;
  }>;
  quadrants_4: Array<{
    id: BrujulaQuadrant;
    num: number;
    title: string;
    desc: string;
    hogares: number;
    personas: number;
    sin_rsh?: number;
    color: string;
  }>;
  vectors_avg: Array<{
    key: string;
    label: string;
    color: string;
    cod: number;
    pct: number;
  }>;
  resumen_correlacion: {
    ambiguos_pendientes: number;
    sin_linea_base_rsh: number;
    consolidados_intrahogar_max: number;
    lotes_recientes: Array<any>;
  };
  poblados_drilldown: Array<{
    composite_key: string;
    cod_mun: string;
    municipio: string;
    ig6_cod_poblado: string;
    ig6_lugar_poblado: string;
    hogares_activos: number;
    personas_activas: number;
    q1_confirmados: number;
    q2_nuevos: number;
    q3_subregistro: number;
    q4_salvados: number;
    sin_rsh: number;
    dano_severo: number;
    prioridad_critica: number;
    ruta_estado: string;
    tiempo_multimodal_min?: number | null;
    ref_albergue?: string | null;
    accion_coe_recomendada: string;
  }>;
  dynamic_aggregator: RadarAnalysisResponse["dynamic_aggregator"];
  lfhe_page: {
    rbac_masked_view: boolean;
    pii_unlocked: boolean;
    page: number;
    page_size: number;
    total_rows: number;
    total_pages: number;
    rows: BrujulaHouseholdRow[];
  };
  nomina_emergencia: {
    resumen: {
      hogares_elegibles_edan: number;
      aptos_pago: number;
      requieren_alta_rsh: number;
      retenidos_ambiguos_lt25m: number;
      cubiertos_por_escudo: number;
      monto_bruto_q: number;
      descuento_escudo_desembolsado_q: number;
      monto_neto_a_girar_q: number;
      parametros_q: { critica: number; alta: number; media: number };
    };
    page: number;
    total_rows: number;
    total_pages: number;
    rows: BrujulaHouseholdRow[];
  };
  coe_municipal_card: {
    comunidades_prioritarias: BrujulaAnalysisResponse["poblados_drilldown"];
    albergues_resumen: {
      aptos: number;
      en_riesgo: number;
      capacidad_esfera_apta: number;
      red_medica_sedes: number;
      comunidades_aisladas: number;
    };
    albergues_top: Array<any>;
    red_medica: Array<any>;
  };
}

export interface FormulaWeights {
  w_amenaza: number;
  w_pobreza: number;
  w_vivienda: number;
  w_cultivo: number;
  w_jefatura_femenina: number;
  w_discapacidad: number;
  cooc_factor: number;
}

export interface RadarAnalysisResponse {
  kpis: {
    hogares_unicos: number;
    personas_unicas: number;
    lpav_promedio: number;
    nucleo_hogares: number;
    buffer_hogares: number;
    traslape_hogares: number;
    traslape_personas: number;
    cultivos_ha: number;
    cultivos_mz: number;
    cultivos_pct_ambito: number;
    capacidad_esfera_apta: number;
    deficit_albergues: number;
    alerta_deficit_albergues: boolean;
    comunidades_aisladas_count: number;
    alerta_comunidad_aislada: boolean;
    hogares_limitrofes_preservados: number;
  };
  weights_normalized_pct: Record<string, number>;
  exclusive_hazard_partition: Array<{
    id: string;
    label: string;
    color: string;
    hogares: number;
    personas: number;
    bruto_hogares: number;
  }>;
  severity_breakdown: Array<{
    id: "ALTA" | "MEDIA" | "BAJA";
    label: string;
    hogares: number;
    personas: number;
    pct: number;
  }>;
  poblados_drilldown: Array<{
    composite_key: string;
    cod_mun: string;
    municipio: string;
    ig6_cod_poblado: string;
    ig6_lugar_poblado: string;
    hogares: number;
    personas: number;
    traslape_hog: number;
  }>;
  shelters_and_routing: {
    resumen: {
      planteles_locales_total: number;
      planteles_aptos: number;
      planteles_en_riesgo: number;
      albergues_vecinos_1500m: number;
      capacidad_esfera_apta: number;
      demanda_evacuacion_personas: number;
      deficit_plazas: number;
      red_medica_count: number;
    };
    albergues: Array<{
      albergue_id: number;
      cod_mun: string;
      municipio: string;
      nombre_plantel: string;
      direccion?: string;
      jornadas_consolidadas: string;
      registros_mineduc_fusionados: number;
      capacidad_esfera: number;
      es_apoyo_vecino_1500m: boolean;
      en_zona_riesgo: boolean;
    }>;
    red_medica: Array<{
      salud_id: number;
      cod_mun: string;
      municipio: string;
      servicio: string;
      tipo_serv: string;
    }>;
    rutas_multimodales: Array<{
      cod_mun: string;
      ig6_cod_poblado: string;
      ig6_lugar_poblado: string;
      hogares: number;
      caminata_acceso_m: number;
      albergue_id?: number | null;
      nombre_plantel?: string | null;
      ref_albergue?: string | null;
      capacidad_esfera?: number | null;
      tiempo_multimodal_min?: number | null;
      estado_evacuacion: string;
    }>;
  };
  dynamic_aggregator: Array<{
    columna_key: string;
    etiqueta_ui: string;
    tabla_fuente: string;
    unidad: string;
    es_dato_simulado: boolean;
    valor: number;
    valor_formateado: string;
  }>;
  lpav_page: {
    rbac_masked_view: boolean;
    pii_unlocked: boolean;
    page: number;
    page_size: number;
    total_rows: number;
    total_pages: number;
    rows: Array<{
      hogar_id: number;
      cod_mun: string;
      municipio: string;
      ig6_cod_poblado: string;
      ig6_lugar_poblado: string;
      titular_visible: string;
      cui_visible: string;
      hogar_sin_adulto_registrado: boolean;
      zona_efectiva: string;
      distancia_efectiva_m: number;
      fuera_censo_m: number;
      severidad_dominante: string;
      amenazas: string[];
      estrato_base: string;
      inseguridad_alim: string;
      personas_reales: number;
      menores_hogar: number;
      tiene_bono_social: number;
      personas_con_bono: number;
      rai_vivienda_demo: number;
      jefatura_femenina_demo: number;
      personas_discapacidad_demo: number;
      es_agricola_demo: boolean;
      ha_cultivo_demo: number;
      lpav: number;
      utm16n_x: number;
      utm16n_y: number;
    }>;
  };
}

export interface EscudoHouseholdRow {
  orden_prioridad: number;
  hogar_id: number;
  cod_mun: string;
  municipio: string;
  ig6_cod_poblado: string;
  ig6_lugar_poblado: string;
  titular_visible: string;
  cui_visible: string;
  hogar_sin_adulto_registrado: boolean;
  personas_reales: number;
  menores_hogar: number;
  estrato_t0: string;
  origen_lpav: string;
  lpav_efectivo: number;
  converge_lpav: boolean;
  puntaje_etico_escudo: number;
  criterios_eticos: string[];
  zona_efectiva: string;
  severidad_dominante: string;
  amenazas: string[];
  programas_elegibles: string[];
  programas_asignados: string[];
  programas_brecha: string[];
  monto_asignado_q: number;
  monto_brecha_q: number;
  estado_asignacion: string;
  bloqueado_fila: boolean;
  utm16n_x: number;
  utm16n_y: number;
}

export interface EscudoAnalysisResponse {
  evento: {
    evento_id: string;
    nombre: string;
    flujo: string;
    estado: string;
    corte_id: string;
    padron_version_id: string;
    activacion_escudo_id?: string | null;
  };
  cod_muns: string[];
  trigger_convergente: {
    tipo_amenaza: HazardFilter;
    nombre_escenario: string;
    fuente_oficial: "INSIVUMEH" | "CONRED" | "INSIVUMEH + CONRED";
    regla_umbral: string;
    ventana_valor: number;
    ventana_unidad: "horas" | "días";
    umbral_lpav_min: number;
    corte_radar_usado: string;
    hogares_con_lpav_congelada: number;
    hogares_convergentes: number;
  };
  priorizacion_etica: {
    pesos_normalizados_pct: Record<string, number>;
    resumen: {
      hogares_pobreza_extrema: number;
      hogares_con_ninez: number;
      hogares_sin_adulto_ley_pina: number;
      hogares_jefatura_femenina: number;
      hogares_con_discapacidad: number;
      puntaje_etico_promedio: number;
    };
  };
  mirror_radar: Omit<RadarAnalysisResponse, "lpav_page">;
  asignacion_resumen: {
    modo_presupuesto: EscudoBudgetMode;
    acumulable: boolean;
    techo_presupuesto_q: number;
    hogares_elegibles: number;
    hogares_cubiertos: number;
    hogares_cubiertos_parcial_con_brecha: number;
    hogares_sin_cupo_brecha_total: number;
    hogares_multiprograma_2omas: number;
    demanda_total_q: number;
    cubierto_q: number;
    brecha_financiera_q: number;
    cobertura_financiera_pct: number;
    combinaciones_acumulables: Array<{ combo: string; hogares: number }>;
  };
  programas_breakdown: Array<{
    programa_cod: string;
    institucion: string;
    nombre: string;
    monto_unitario_q: number;
    cupo_techo: number;
    hogares_elegibles: number;
    hogares_cubiertos: number;
    hogares_brecha: number;
    demanda_q: number;
    cubierto_q: number;
    brecha_q: number;
  }>;
  activacion_vigente: {
    activacion_id?: string | null;
    sin_escudo_subito: boolean;
    estado_lote: string;
    listado_bloqueado: boolean;
    folio_hash_bloqueo?: string | null;
    bloqueado_por?: string | null;
    bloqueado_en?: string | null;
    total_hogares_bd: number;
    hogares_bloqueados_bd: number;
    monto_desembolsado_bd_q: number;
    acta_firmas: {
      firmante_mides: string;
      firmante_maga: string;
      firmante_conred: string;
      observaciones_acta: string;
    };
    narrativa_ia_texto?: string | null;
    view_source_aplicado: "BLOQUEADO_DB" | "SIMULACION_VIVA";
  };
  na_page: {
    rbac_masked_view: boolean;
    pii_unlocked: boolean;
    page: number;
    page_size: number;
    total_rows: number;
    total_pages: number;
    rows: EscudoHouseholdRow[];
  };
}

export interface DeltaHouseholdRow {
  hogar_id: number;
  hogar_id_rsh?: number | null;
  edan_id?: number | null;
  cod_mun: string;
  municipio: string;
  ig6_cod_poblado: string;
  ig6_lugar_poblado: string;
  titular_visible: string;
  cui_visible: string;
  hogar_sin_adulto_registrado: boolean;
  sin_linea_base_rsh: boolean;
  origen_dato: string;
  estrato_t0: string;
  estrato_t1: string;
  estrato_t3_rsh2: string;
  personas_reales: number;
  menores_hogar: number;
  es_agricola_demo: boolean;
  ha_cultivo_demo: number;
  vec_viv: { cod: number; pct: number };
  vec_ing: { cod: number; pct: number };
  vec_prod: { cod: number; pct: number };
  vec_alim: { cod: number; pct: number };
  delta_pct: number;
  delta_cod: number;
  nivel_delta: DeltaLevel;
  vector_resiliencia_t0: number;
  ruta_asignada: DeltaRouteCode;
  ruta_codigo_corto: string;
  ruta_nombre_oficial: string;
  ruta_instituciones: string;
  costo_bruto_q: number;
  descuento_escudo_q: number;
  costo_neto_q: number;
  escudo_trace: {
    programas: string[];
    estado_lote: string;
    descuento_aplicable: boolean;
    descuento_q: number;
    monto_en_tramite_q: number;
    motivo: string;
  };
  ingreso_t0_q: number;
  ingreso_t1_q: number;
  ingreso_t3_rsh2_q: number;
  indice_recuperacion_pct: number;
  estado_rsh2: string;
  rsh2_version: number;
  rsh2_dias: number;
  rsh2_hito: string;
  utm16n_x: number;
  utm16n_y: number;
}

export interface DeltaCommunityProductiveRow {
  composite_key: string;
  cod_mun: string;
  municipio: string;
  ig6_cod_poblado: string;
  ig6_lugar_poblado: string;
  hogares_afectados: number;
  personas_afectadas: number;
  hogares_agricolas: number;
  sin_linea_base_rsh: number;
  ha_parcelas_hogar: number;
  ha_perdidas_ponderadas: number;
  mz_perdidas_ponderadas: number;
  ha_cultivos_demo_sig: number;
  prod_cod_promedio: number;
  prod_pct_promedio: number;
  delta_pct_promedio: number;
  perdida_economica_estimada_q: number;
  ruta_a_hog: number;
  ruta_b_hog: number;
  ruta_c_hog: number;
  ruta_integral_hog: number;
  inversion_bruta_q: number;
  descuento_escudo_q: number;
  inversion_neta_q: number;
  puntaje_prioridad_productiva: number;
  prioridad_comunitaria: DeltaLevel;
}

export interface DeltaRouteCard {
  ruta_cod: DeltaRouteCode;
  codigo_corto: string;
  nombre_oficial: string;
  instituciones_rectoras: string;
  monto_bruto_base_q: number;
  factor_recuperacion_180d: number;
  componentes: string[];
  hogares: number;
  personas: number;
  costo_bruto_q: number;
  descuento_escudo_q: number;
  costo_neto_q: number;
}

export interface DeltaSankeyData {
  denominador_con_rsh: number;
  sin_linea_base_excluidos: { hogares: number; personas: number };
  empeoraron_t0_t1_hogares: number;
  empeoraron_t0_t1_pct: number;
  recuperados_t3_hogares: number;
  recuperados_t3_pct: number;
  nodes: Array<{ id: string; stage: string; stage_label: string; stratum: string; hogares: number; pct: number }>;
  links: Array<{ source: string; target: string; value: number; pct: number }>;
}

export interface DeltaAnalysisResponse {
  evento: {
    evento_id: string;
    nombre: string;
    flujo: string;
    estado: string;
    corte_id: string;
    padron_version_id: string;
    activacion_escudo_id?: string | null;
    estado_lote_escudo: string;
    tiene_edan: boolean;
    es_cancelado_sin_impacto: boolean;
    modo_entrada_efectivo: string;
    leyenda_estimacion_preliminar: boolean;
  };
  kpis: {
    hogares_analizados: number;
    personas_analizadas: number;
    sin_linea_base_rsh: number;
    ambiguos_retenidos_brujula: number;
    delta_promedio_pct: number;
    vector_resiliencia_promedio: number;
    indice_recuperacion_promedio_pct: number;
    costo_bruto_total_q: number;
    descuento_escudo_desembolsado_q: number;
    monto_escudo_en_tramite_no_descontado_q: number;
    inversion_neta_total_q: number;
    hogares_con_rsh2_versionado: number;
    hogares_recuperados_o_superados: number;
  };
  inmutabilidad_rsh: {
    rsh_hogares_intacto: number;
    rsh_personas_intacto: number;
    tabla_versionada: string;
    regla: string;
  };
  levels_breakdown: Array<{ nivel: DeltaLevel; color: string; hogares: number; personas: number; pct: number }>;
  vectors_avg: Array<{ key: string; label: string; color: string; cod: number; pct: number }>;
  sankey: DeltaSankeyData;
  routes_cards: DeltaRouteCard[];
  rsh2_breakdown: Array<{ estado: string; hogares: number }>;
  community_productive_matrix: {
    resumen: {
      comunidades_total: number;
      hogares_agricolas_total: number;
      ha_perdidas_hogares: number;
      mz_perdidas_hogares: number;
      cultivos_demo_sig_ha: number;
      cultivos_demo_sig_mz: number;
      perdida_economica_total_q: number;
      comunidades_criticas: number;
    };
    rows: DeltaCommunityProductiveRow[];
  };
  dynamic_aggregator: RadarAnalysisResponse["dynamic_aggregator"];
  delta_page: {
    rbac_masked_view: boolean;
    pii_unlocked: boolean;
    page: number;
    page_size: number;
    total_rows: number;
    total_pages: number;
    rows: DeltaHouseholdRow[];
  };
}

export interface HypotheticalSimResult {
  referencia_hogar_id?: number | null;
  linea_base_t0: {
    estrato_t0: string;
    es_agricola: boolean;
    personas_hogar: number;
    menores_hogar: number;
    ingreso_mensual_t0_q: number;
    ingreso_pc_t0_q: number;
    rai_vivienda_t0: number;
    ha_cultivo_t0: number;
    vector_resiliencia_t0: number;
  };
  vectores_t1: {
    viv: { cod: number; pct: number };
    ing: { cod: number; pct: number };
    prod: { cod: number; pct: number };
    alim: { cod: number; pct: number };
  };
  delta: {
    delta_pct: number;
    delta_cod: number;
    nivel_delta: DeltaLevel;
    pesos_aplicados_pct: Record<string, number>;
    estrato_t1: string;
    ingreso_t1_q: number;
    ingreso_pc_t1_q: number;
  };
  respuesta_y_escudo: {
    ruta_cod: string;
    codigo_corto: string;
    nombre_oficial: string;
    instituciones_rectoras: string;
    componentes: string[];
    costo_bruto_q: number;
    escudo_estado: string;
    escudo_descuento_aplicado_q: number;
    escudo_nota: string;
    costo_neto_q: number;
  };
  seguimiento_rsh2: {
    dias_seguimiento: number;
    ingreso_t3_q: number;
    ingreso_pc_t3_q: number;
    estrato_t3_rsh2: string;
    estado_rsh2: string;
    indice_recuperacion_pct: number;
    umbral_extrema_pc_q: number;
    umbral_pobreza_pc_q: number;
  };
  curva_trayectoria: Array<{
    dia: number;
    hito: string;
    con_intervencion_q: number;
    sin_intervencion_q: number;
    linea_base_t0_q: number;
  }>;
}
