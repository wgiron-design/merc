-- ============================================================================
-- MERC V1.1 - Migracion Idempotente Corte Vertical 1 (Nucleo + RADAR P1)
-- Instancia unica: localhost:5433/merc | CRS: EPSG:32616 (UTM 16N)
-- ============================================================================

-- 1. public.territorio_municipios (340 filas exactas UTF-8 INE)
CREATE TABLE IF NOT EXISTS public.territorio_municipios (
    cod_mun VARCHAR(4) PRIMARY KEY,
    municipio VARCHAR NOT NULL,
    cod_depto VARCHAR(2) NOT NULL,
    departamento VARCHAR NOT NULL,
    geom geometry(MultiPolygon, 32616) NOT NULL
);

INSERT INTO public.territorio_municipios (cod_mun, municipio, cod_depto, departamento, geom)
WITH muns_mapped AS (
    SELECT
        CASE
            WHEN mc.codigo BETWEEN 101 AND 122 THEN '0101'
            WHEN mc.codigo BETWEEN 123 AND 138 THEN LPAD((mc.codigo - 21)::text, 4, '0')
            ELSE LPAD(mc.codigo::text, 4, '0')
        END AS cod_mun,
        ST_MakeValid(mc.geom) AS geom
    FROM public.municipios_censo mc
    WHERE mc.codigo > 0
),
muns_unioned AS (
    SELECT
        cod_mun,
        ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Union(geom)), 3))::geometry(MultiPolygon, 32616) AS geom
    FROM muns_mapped
    GROUP BY cod_mun
),
ine_clean AS (
    SELECT DISTINCT cod_mun, municipio, cod_depto, departamento
    FROM public.cat_geografia_ine
)
SELECT
    u.cod_mun,
    COALESCE(i.municipio, 'Municipio ' || u.cod_mun),
    COALESCE(i.cod_depto, SUBSTRING(u.cod_mun, 1, 2)),
    COALESCE(i.departamento, 'Departamento ' || SUBSTRING(u.cod_mun, 1, 2)),
    u.geom
FROM muns_unioned u
LEFT JOIN ine_clean i USING (cod_mun)
ON CONFLICT (cod_mun) DO UPDATE SET
    municipio = EXCLUDED.municipio,
    cod_depto = EXCLUDED.cod_depto,
    departamento = EXCLUDED.departamento,
    geom = EXCLUDED.geom;

CREATE INDEX IF NOT EXISTS territorio_municipios_geom_idx
    ON public.territorio_municipios USING gist (geom);

-- 2. public.lugares_poblados_merc (329 filas exactas con ConcaveHull + Buffer 75m para <3 pts)
CREATE TABLE IF NOT EXISTS public.lugares_poblados_merc (
    cod_mun VARCHAR(4) NOT NULL,
    ig6_cod_poblado VARCHAR NOT NULL,
    ig6_lugar_poblado VARCHAR NOT NULL,
    municipio VARCHAR NOT NULL,
    total_hogares INTEGER NOT NULL,
    total_personas INTEGER NOT NULL,
    es_voronoi_lt3 BOOLEAN NOT NULL,
    geom geometry(MultiPolygon, 32616) NOT NULL,
    PRIMARY KEY (cod_mun, ig6_cod_poblado)
);

INSERT INTO public.lugares_poblados_merc (
    cod_mun, ig6_cod_poblado, ig6_lugar_poblado, municipio,
    total_hogares, total_personas, es_voronoi_lt3, geom
)
SELECT
    rh.cod_mun,
    rh.ig6_cod_poblado,
    rh.ig6_lugar_poblado,
    rh.municipio,
    COUNT(*)::INTEGER AS total_hogares,
    SUM(rh.total_personas)::INTEGER AS total_personas,
    (COUNT(*) < 3) AS es_voronoi_lt3,
    CASE
        WHEN COUNT(*) >= 3 THEN
            ST_Multi(ST_CollectionExtract(ST_MakeValid(
                ST_Buffer(ST_ConcaveHull(ST_Collect(rh.geom), 0.85, false), 75.0)
            ), 3))::geometry(MultiPolygon, 32616)
        ELSE
            ST_Multi(ST_CollectionExtract(ST_MakeValid(
                ST_Buffer(ST_Collect(rh.geom), 75.0)
            ), 3))::geometry(MultiPolygon, 32616)
    END AS geom
FROM public.rsh_hogares rh
GROUP BY rh.cod_mun, rh.ig6_cod_poblado, rh.ig6_lugar_poblado, rh.municipio
ON CONFLICT (cod_mun, ig6_cod_poblado) DO UPDATE SET
    ig6_lugar_poblado = EXCLUDED.ig6_lugar_poblado,
    municipio = EXCLUDED.municipio,
    total_hogares = EXCLUDED.total_hogares,
    total_personas = EXCLUDED.total_personas,
    es_voronoi_lt3 = EXCLUDED.es_voronoi_lt3,
    geom = EXCLUDED.geom;

CREATE INDEX IF NOT EXISTS lugares_poblados_merc_geom_idx
    ON public.lugares_poblados_merc USING gist (geom);

-- 3. Columnas semilla deterministas [Dato Demo] en public.rsh_hogares basadas en public.cat_*
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS material_pared_id INTEGER;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS material_techo_id INTEGER;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS material_piso_id INTEGER;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS servicio_agua_id INTEGER;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS rai_vivienda_demo NUMERIC(5,1) NOT NULL DEFAULT 55.0;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS jefatura_femenina_demo INTEGER NOT NULL DEFAULT 0;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS mujeres_hogar_demo INTEGER NOT NULL DEFAULT 1;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS mayores_65_demo INTEGER NOT NULL DEFAULT 0;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS personas_discapacidad_demo INTEGER NOT NULL DEFAULT 0;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS ingreso_mensual_q_demo NUMERIC(10,2) NOT NULL DEFAULT 1800.0;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS es_agricola_demo BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE public.rsh_hogares ADD COLUMN IF NOT EXISTS ha_cultivo_demo NUMERIC(8,2) NOT NULL DEFAULT 0.0;

UPDATE public.rsh_hogares
SET
    material_pared_id = CASE
        WHEN pmt_clas = 'Pobreza Extrema' THEN 4 + (ABS(hashtext(hogar_id::text || '_p')) % 3)
        WHEN pmt_clas = 'Pobreza' THEN 2 + (ABS(hashtext(hogar_id::text || '_p')) % 4)
        ELSE 1 + (ABS(hashtext(hogar_id::text || '_p')) % 2)
    END,
    material_techo_id = CASE
        WHEN pmt_clas = 'Pobreza Extrema' THEN 4 + (ABS(hashtext(hogar_id::text || '_t')) % 2)
        WHEN pmt_clas = 'Pobreza' THEN 1 + (ABS(hashtext(hogar_id::text || '_t')) % 3)
        ELSE 1 + (ABS(hashtext(hogar_id::text || '_t')) % 2)
    END,
    material_piso_id = CASE
        WHEN pmt_clas = 'Pobreza Extrema' THEN 3
        WHEN pmt_clas = 'Pobreza' THEN CASE WHEN (ABS(hashtext(hogar_id::text || '_pi')) % 10) < 6 THEN 3 ELSE 1 END
        ELSE 1 + (ABS(hashtext(hogar_id::text || '_pi')) % 2)
    END,
    servicio_agua_id = CASE
        WHEN pmt_clas = 'Pobreza Extrema' THEN 3 + (ABS(hashtext(hogar_id::text || '_a')) % 2)
        WHEN pmt_clas = 'Pobreza' THEN 2 + (ABS(hashtext(hogar_id::text || '_a')) % 3)
        ELSE 1 + (ABS(hashtext(hogar_id::text || '_a')) % 2)
    END,
    rai_vivienda_demo = LEAST(98.0, GREATEST(18.0, ROUND((
        CASE
            WHEN pmt_clas = 'Pobreza Extrema' THEN 76.0
            WHEN pmt_clas = 'Pobreza' THEN 56.0
            ELSE 28.0
        END + ((ABS(hashtext(hogar_id::text || '_r')) % 21) - 6)
    )::numeric, 1))),
    jefatura_femenina_demo = CASE WHEN (ABS(hashtext(hogar_id::text || '_jf')) % 100) < 28 THEN 1 ELSE 0 END,
    mujeres_hogar_demo = GREATEST(0, LEAST(total_personas, ROUND(total_personas * (0.45 + ((ABS(hashtext(hogar_id::text || '_mj')) % 20) / 100.0)))::INTEGER)),
    mayores_65_demo = CASE WHEN (ABS(hashtext(hogar_id::text || '_my')) % 100) < 22 THEN 1 + (ABS(hashtext(hogar_id::text || '_my2')) % 2) ELSE 0 END,
    personas_discapacidad_demo = CASE WHEN (ABS(hashtext(hogar_id::text || '_dc')) % 100) < 12 THEN 1 ELSE 0 END,
    ingreso_mensual_q_demo = ROUND((
        CASE
            WHEN pmt_clas = 'Pobreza Extrema' THEN 950.0 + (ABS(hashtext(hogar_id::text || '_in')) % 650)
            WHEN pmt_clas = 'Pobreza' THEN 1650.0 + (ABS(hashtext(hogar_id::text || '_in')) % 1150)
            ELSE 2950.0 + (ABS(hashtext(hogar_id::text || '_in')) % 2400)
        END
    )::numeric, 2),
    es_agricola_demo = CASE WHEN (ABS(hashtext(hogar_id::text || '_ag')) % 100) < (CASE WHEN cod_mun = '1607' THEN 78 WHEN cod_mun = '1909' THEN 74 ELSE 80 END) THEN true ELSE false END,
    ha_cultivo_demo = CASE
        WHEN (ABS(hashtext(hogar_id::text || '_ag')) % 100) < (CASE WHEN cod_mun = '1607' THEN 78 WHEN cod_mun = '1909' THEN 74 ELSE 80 END)
            THEN ROUND((0.40 + ((ABS(hashtext(hogar_id::text || '_ha')) % 180) / 100.0))::numeric, 2)
        ELSE 0.0
    END;

-- 4. Catalogo public.metadatos_columnas_rsh (Distingue Oficial vs [Dato Demo])
CREATE TABLE IF NOT EXISTS public.metadatos_columnas_rsh (
    columna_key VARCHAR PRIMARY KEY,
    tabla_fuente VARCHAR NOT NULL,
    columna_sql VARCHAR NOT NULL,
    etiqueta_ui VARCHAR NOT NULL,
    unidad VARCHAR NOT NULL,
    es_dato_simulado BOOLEAN NOT NULL
);

INSERT INTO public.metadatos_columnas_rsh (columna_key, tabla_fuente, columna_sql, etiqueta_ui, unidad, es_dato_simulado) VALUES
    ('total_personas', 'public.rsh_personas', 'COUNT(rp.id)', 'Personas (JOIN rsh_personas)', 'pers.', false),
    ('menores_hogar', 'public.rsh_personas', 'menores_hogar', 'Menores (****MENOR****)', 'niños', false),
    ('personas_con_bono', 'public.rsh_personas', 'personas_con_bono', 'Pers. c/ Bono Social', 'pers.', false),
    ('tiene_bono_social', 'public.rsh_hogares', 'tiene_bono_social', 'Hogares c/ Bono (MAX)', 'hog.', false),
    ('jefatura_femenina_demo', 'public.rsh_hogares', 'jefatura_femenina_demo', 'Jefatura Femenina', 'hog.', true),
    ('mujeres_hogar_demo', 'public.rsh_hogares', 'mujeres_hogar_demo', 'Mujeres (cat_sexo)', 'muj.', true),
    ('mayores_65_demo', 'public.rsh_hogares', 'mayores_65_demo', 'Adultos Mayores >=65', 'pers.', true),
    ('personas_discapacidad_demo', 'public.rsh_hogares', 'personas_discapacidad_demo', 'Pers. c/ Discapacidad', 'pers.', true),
    ('rai_vivienda_demo', 'public.rsh_hogares', 'rai_vivienda_demo', 'Índice RAI Vivienda', 'pts', true),
    ('ingreso_mensual_q_demo', 'public.rsh_hogares', 'ingreso_mensual_q_demo', 'Ingreso Mensual Hogar', 'Q', true),
    ('ha_cultivo_demo', 'public.rsh_hogares', 'ha_cultivo_demo', 'Superficie Agrícola Hogar', 'ha', true)
ON CONFLICT (columna_key) DO UPDATE SET
    tabla_fuente = EXCLUDED.tabla_fuente,
    columna_sql = EXCLUDED.columna_sql,
    etiqueta_ui = EXCLUDED.etiqueta_ui,
    unidad = EXCLUDED.unidad,
    es_dato_simulado = EXCLUDED.es_dato_simulado;

-- 5. public.cultivos_demo (Poligonos agricolas [Dato Demo] en 1607, 1909, 2211 para ST_Intersection)
DROP TABLE IF EXISTS public.cultivos_demo CASCADE;
CREATE TABLE public.cultivos_demo (
    parcela_id SERIAL PRIMARY KEY,
    cod_mun VARCHAR(4) NOT NULL,
    tipo_cultivo VARCHAR NOT NULL,
    es_dato_simulado BOOLEAN NOT NULL DEFAULT true,
    geom geometry(MultiPolygon, 32616) NOT NULL
);

INSERT INTO public.cultivos_demo (cod_mun, tipo_cultivo, geom)
WITH top_pobs AS (
    SELECT
        cod_mun,
        ig6_cod_poblado,
        ST_Centroid(ST_Collect(geom)) AS cgeom,
        ROW_NUMBER() OVER (PARTITION BY cod_mun ORDER BY COUNT(*) DESC) AS rn
    FROM public.rsh_hogares
    WHERE cod_mun IN ('1607', '1909', '2211')
    GROUP BY cod_mun, ig6_cod_poblado
)
SELECT
    cod_mun,
    CASE
        WHEN cod_mun = '1607' AND rn % 2 = 1 THEN 'Maíz / Frijol Aluvial [Dato Demo]'
        WHEN cod_mun = '1607' THEN 'Arroz / Cardamomo [Dato Demo]'
        WHEN cod_mun = '1909' AND rn % 2 = 1 THEN 'Café bajo Sombra [Dato Demo]'
        WHEN cod_mun = '1909' THEN 'Maíz / Frijol Ladera [Dato Demo]'
        WHEN cod_mun = '2211' AND rn % 2 = 1 THEN 'Maíz / Frijol Corredor Seco [Dato Demo]'
        ELSE 'Sorgo / Pastos [Dato Demo]'
    END AS tipo_cultivo,
    ST_Multi(ST_MakeValid(ST_Buffer(ST_Translate(cgeom, 180.0 * (CASE WHEN rn % 2 = 0 THEN 1 ELSE -1 END), 120.0), 520.0)))::geometry(MultiPolygon, 32616) AS geom
FROM top_pobs
WHERE rn <= 10;

CREATE INDEX IF NOT EXISTS cultivos_demo_geom_idx ON public.cultivos_demo USING gist (geom);

-- 6. Gobernanza RBAC, Sesiones PII, Eventos, Cortes, Trazos, Importador y Auditoria APPEND-ONLY
CREATE TABLE IF NOT EXISTS public.usuarios_merc (
    usuario_id SERIAL PRIMARY KEY,
    username VARCHAR UNIQUE NOT NULL,
    password_hash VARCHAR NOT NULL,
    nombre_mostrar VARCHAR NOT NULL,
    rol VARCHAR NOT NULL CHECK (rol IN ('visualizador', 'analista_tecnico', 'validador_pii', 'admin')),
    institucion VARCHAR NOT NULL CHECK (institucion IN ('MIDES', 'MAGA', 'CONRED')),
    ambito_territorial VARCHAR NOT NULL CHECK (ambito_territorial IN ('NACIONAL', 'DEPARTAMENTAL', 'MUNICIPAL')),
    cod_muns_permitidos TEXT[] NOT NULL DEFAULT ARRAY['1607','1909','2211']::TEXT[],
    firma1_admin VARCHAR,
    firma2_autorizador VARCHAR,
    activo BOOLEAN NOT NULL DEFAULT true,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.sesiones_pii_unlock (
    unlock_id VARCHAR PRIMARY KEY,
    username VARCHAR NOT NULL,
    oficio VARCHAR NOT NULL,
    motivo VARCHAR NOT NULL,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    expira_en TIMESTAMPTZ NOT NULL,
    filas_descargadas INTEGER NOT NULL DEFAULT 0,
    bloqueada_manual BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS public.eventos_emergencia (
    evento_id VARCHAR PRIMARY KEY,
    nombre VARCHAR NOT NULL,
    flujo VARCHAR NOT NULL,
    estado VARCHAR NOT NULL,
    corte_radar_id VARCHAR,
    padron_version_id VARCHAR NOT NULL DEFAULT 'RSH-MIDES-2026-Q4',
    activacion_escudo_id VARCHAR,
    tiene_edan BOOLEAN NOT NULL DEFAULT false,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO public.eventos_emergencia (evento_id, nombre, flujo, estado, corte_radar_id, padron_version_id, activacion_escudo_id, tiene_edan) VALUES
    ('EVT-2026-POL-01', 'Depresión Hidrometeorológica Polochic-Oriente', 'COMPLETO', 'MONITOREO_RADAR', 'CORTE-RADAR-2026-11A', 'RSH-MIDES-2026-Q4', 'ESC-2026-09', true),
    ('EVT-2026-SIS-02', 'Sismo Cortical Falla del Motagua M5.9 (Súbito)', 'SALTO_SIN_ESCUDO', 'IMPACTO_BRUJULA', 'CORTE-RADAR-2026-11A', 'RSH-MIDES-2026-Q4', NULL, true),
    ('EVT-2026-CIC-03', 'Onda Tropical Caribe Norte (Trayectoria Desviada)', 'ALERTA_DISIPADA', 'CANCELADO_SIN_IMPACTO', 'CORTE-RADAR-2026-10B', 'RSH-MIDES-2026-Q4', 'ESC-2026-07', false),
    ('EVT-2026-SEQ-04', 'Canícula Severa Corredor Seco (Vía Autónoma Polígono)', 'AUTONOMO_PARAMETRICO', 'MODO_ESTIMACION_PARAMETRICA', 'CORTE-RADAR-2026-11A', 'RSH-MIDES-2026-Q4', NULL, false)
ON CONFLICT (evento_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS public.cortes_radar (
    corte_id VARCHAR PRIMARY KEY,
    evento_id VARCHAR NOT NULL,
    cod_muns TEXT[] NOT NULL,
    buffer_m NUMERIC NOT NULL,
    estrato_base VARCHAR NOT NULL,
    pesos_json JSONB NOT NULL,
    total_hogares INTEGER NOT NULL,
    total_personas INTEGER NOT NULL,
    creado_por VARCHAR NOT NULL,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.cortes_radar_hogares (
    corte_id VARCHAR NOT NULL REFERENCES public.cortes_radar(corte_id) ON DELETE CASCADE,
    hogar_id INTEGER NOT NULL REFERENCES public.rsh_hogares(hogar_id),
    zona_exposicion VARCHAR NOT NULL,
    severidad_dominante VARCHAR NOT NULL,
    amenazas TEXT[] NOT NULL,
    estrato_t0 VARCHAR NOT NULL,
    lpav_score NUMERIC(5,2) NOT NULL,
    PRIMARY KEY (corte_id, hogar_id)
);

CREATE TABLE IF NOT EXISTS public.trazos_amenaza_usuario (
    trazo_id SERIAL PRIMARY KEY,
    nombre VARCHAR NOT NULL,
    modo_dibujo VARCHAR NOT NULL CHECK (modo_dibujo IN ('poly_reg', 'poly_irr', 'coord', 'line', 'importado', 'wfs', 'shape')),
    tipo_amenaza VARCHAR NOT NULL DEFAULT 'INUNDACION',
    nivel_severidad VARCHAR NOT NULL CHECK (nivel_severidad IN ('ALTA', 'MEDIA', 'BAJA')),
    buffer_m NUMERIC NOT NULL DEFAULT 0,
    persistencia VARCHAR NOT NULL CHECK (persistencia IN ('TEMPORAL', 'PERMANENTE')),
    estado_aprobacion VARCHAR NOT NULL CHECK (estado_aprobacion IN ('PROPUESTA', 'VIGENTE')),
    institucion_autora VARCHAR NOT NULL,
    creado_por VARCHAR NOT NULL,
    sesion_id VARCHAR,
    crs_origen VARCHAR DEFAULT 'EPSG:4326',
    fuente_detalle TEXT,
    geom_origen geometry(Geometry, 32616) NOT NULL,
    geom_analisis geometry(MultiPolygon, 32616) NOT NULL,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE public.trazos_amenaza_usuario ADD COLUMN IF NOT EXISTS sesion_id VARCHAR;
ALTER TABLE public.trazos_amenaza_usuario ADD COLUMN IF NOT EXISTS crs_origen VARCHAR DEFAULT 'EPSG:4326';
ALTER TABLE public.trazos_amenaza_usuario ADD COLUMN IF NOT EXISTS fuente_detalle TEXT;
ALTER TABLE public.trazos_amenaza_usuario DROP CONSTRAINT IF EXISTS trazos_amenaza_usuario_modo_dibujo_check;
ALTER TABLE public.trazos_amenaza_usuario ADD CONSTRAINT trazos_amenaza_usuario_modo_dibujo_check CHECK (modo_dibujo IN ('poly_reg', 'poly_irr', 'coord', 'line', 'importado', 'wfs', 'shape'));

CREATE INDEX IF NOT EXISTS trazos_amenaza_usuario_geom_idx
    ON public.trazos_amenaza_usuario USING gist (geom_analisis);
CREATE INDEX IF NOT EXISTS trazos_amenaza_usuario_sesion_idx
    ON public.trazos_amenaza_usuario (persistencia, sesion_id);

CREATE TABLE IF NOT EXISTS public.perfiles_mapeo_capas (
    perfil_id SERIAL PRIMARY KEY,
    entidad VARCHAR UNIQUE NOT NULL CHECK (entidad IN ('AMENAZAS', 'ALBERGUES', 'CULTIVOS', 'EDAN', 'RSH', 'RSH2')),
    descripcion VARCHAR NOT NULL,
    mapeo_json JSONB NOT NULL,
    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO public.perfiles_mapeo_capas (entidad, descripcion, mapeo_json) VALUES
    ('AMENAZAS', 'Polígonos/Líneas/Puntos de Amenazas CONRED/INSIVUMEH', '{"nivel_severidad":"NIV_RIESGO","tipo_amenaza":"TIPO_FEN","geom":"geom_origen -> geom_analisis (32616)"}'::jsonb),
    ('ALBERGUES', 'Albergues consolidados CONRED/MINEDUC', '{"nombre_plantel":"ESTABLECIMIENTO","capacidad_esfera":"CAPACIDAD_MAX","geom":"EPSG:32616"}'::jsonb),
    ('CULTIVOS', 'Parcelas productivas MAGA', '{"tipo_cultivo":"CULTIVO","geom":"ST_MakeValid -> 32616"}'::jsonb),
    ('EDAN', 'Boletas campo EDAN/FIDA', '{"llave_o1":"hogar_id|personas_id|id","vectores":"DAN_VIV,DAN_ING,DAN_PROD,DAN_ALIM"}'::jsonb),
    ('RSH', 'Actualización Padrón Dual RSH', '{"hogares":"public.rsh_hogares","personas":"public.rsh_personas"}'::jsonb),
    ('RSH2', 'Seguimiento Longitudinal 0-180d', '{"llave":"hogar_id+evento_id","tabla":"seguimiento_rsh2"}'::jsonb)
ON CONFLICT (entidad) DO UPDATE SET mapeo_json = EXCLUDED.mapeo_json;

CREATE TABLE IF NOT EXISTS public.cuarentena_importacion (
    cuarentena_id SERIAL PRIMARY KEY,
    lote_id VARCHAR NOT NULL,
    entidad VARCHAR NOT NULL,
    fila_origen INTEGER NOT NULL,
    x_recibido TEXT,
    y_recibido TEXT,
    motivo VARCHAR NOT NULL,
    payload_json JSONB,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.auditoria_eventos (
    evento_auditoria_id BIGSERIAL PRIMARY KEY,
    ts_utc TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor VARCHAR NOT NULL,
    rol VARCHAR NOT NULL,
    institucion VARCHAR NOT NULL,
    accion VARCHAR NOT NULL,
    detalle TEXT NOT NULL,
    ip_origen VARCHAR DEFAULT '127.0.0.1'
);

CREATE OR REPLACE FUNCTION public.fn_forzar_append_only_auditoria()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'BLOQUEO_SEGURIDAD_APPEND_ONLY: No se permite % sobre public.auditoria_eventos', TG_OP;
END;
$$;

DROP TRIGGER IF EXISTS trg_auditoria_append_only ON public.auditoria_eventos;
CREATE TRIGGER trg_auditoria_append_only
    BEFORE UPDATE OR DELETE ON public.auditoria_eventos
    FOR EACH ROW EXECUTE FUNCTION public.fn_forzar_append_only_auditoria();

REVOKE UPDATE, DELETE ON public.auditoria_eventos FROM PUBLIC;

-- 7. Vista sin PII para GeoServer y rol de minimo privilegio merc_geoserver_ro
CREATE OR REPLACE VIEW public.vw_geoserver_rsh_hogares_sin_pii AS
SELECT
    hogar_id,
    cod_depto,
    cod_mun,
    municipio,
    ig6_cod_poblado,
    ig6_lugar_poblado,
    pmt_clas,
    nbi_clas,
    ipm_clas,
    inseguridad_alim,
    tiene_bono_social,
    personas_con_bono,
    total_personas,
    menores_hogar,
    rai_vivienda_demo,
    jefatura_femenina_demo,
    personas_discapacidad_demo,
    es_agricola_demo,
    ha_cultivo_demo,
    geom
FROM public.rsh_hogares;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'merc_geoserver_ro') THEN
        CREATE ROLE merc_geoserver_ro LOGIN PASSWORD 'MercGeoReadOnly2026!';
    END IF;
END
$$;

REVOKE ALL ON public.rsh_personas FROM merc_geoserver_ro;
REVOKE ALL ON public.usuarios_merc FROM merc_geoserver_ro;
REVOKE ALL ON public.sesiones_pii_unlock FROM merc_geoserver_ro;
GRANT USAGE ON SCHEMA public TO merc_geoserver_ro;
GRANT SELECT ON public.vw_geoserver_rsh_hogares_sin_pii,
    public.territorio_municipios,
    public.lugares_poblados_merc,
    public.amenazas_escenarios,
    public.albergues_merc,
    public.red_medica_apoyo,
    public.cultivos_demo TO merc_geoserver_ro;

DO $$
BEGIN
    IF to_regclass('public.poblados_ine') IS NOT NULL THEN
        GRANT SELECT ON public.poblados_ine TO merc_geoserver_ro;
    END IF;
END
$$;
