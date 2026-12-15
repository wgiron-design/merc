-- ============================================================================
-- MERC V1.1 - Migracion Idempotente Corte Vertical 2 (Fase 3 BRUJULA P1)
-- Instancia unica: localhost:5433/merc | CRS: EPSG:32616 (UTM 16N)
-- ============================================================================

-- 0. Saneamiento de snapshots semilla en eventos_emergencia
INSERT INTO public.cortes_radar (
    corte_id, evento_id, cod_muns, buffer_m, estrato_base, pesos_json, total_hogares, total_personas, creado_por
)
SELECT
    'CORTE-RADAR-2026-10B',
    'EVT-2026-CIC-03',
    cod_muns,
    buffer_m,
    estrato_base,
    pesos_json,
    total_hogares,
    total_personas,
    'sistema.migracion'
FROM public.cortes_radar
WHERE corte_id = 'CORTE-RADAR-2026-11A'
ON CONFLICT (corte_id) DO NOTHING;

INSERT INTO public.cortes_radar_hogares (
    corte_id, hogar_id, zona_exposicion, severidad_dominante, amenazas, estrato_t0, lpav_score
)
SELECT
    'CORTE-RADAR-2026-10B', hogar_id, zona_exposicion, severidad_dominante, amenazas, estrato_t0, lpav_score
FROM public.cortes_radar_hogares
WHERE corte_id = 'CORTE-RADAR-2026-11A'
ON CONFLICT (corte_id, hogar_id) DO NOTHING;

UPDATE public.eventos_emergencia
SET corte_radar_id = 'CORTE-RADAR-2026-11A',
    tiene_edan = true
WHERE evento_id = 'EVT-2026-POL-01';

UPDATE public.eventos_emergencia
SET corte_radar_id = 'CORTE-RADAR-2026-11A',
    tiene_edan = true
WHERE evento_id = 'EVT-2026-SIS-02';

UPDATE public.eventos_emergencia
SET corte_radar_id = 'CORTE-RADAR-2026-10B',
    estado = 'CANCELADO_SIN_IMPACTO',
    tiene_edan = false
WHERE evento_id = 'EVT-2026-CIC-03';

UPDATE public.eventos_emergencia
SET corte_radar_id = 'CORTE-RADAR-2026-11A',
    estado = 'MODO_ESTIMACION_PARAMETRICA',
    tiene_edan = false
WHERE evento_id = 'EVT-2026-SEQ-04';

-- 1. Contrato Dual 0..3 <-> 0..100% (public.equivalencias_dano_edan)
CREATE TABLE IF NOT EXISTS public.equivalencias_dano_edan (
    codigo_dano SMALLINT PRIMARY KEY CHECK (codigo_dano BETWEEN 0 AND 3),
    etiqueta VARCHAR NOT NULL,
    pct_min NUMERIC(5,2) NOT NULL,
    pct_max NUMERIC(5,2) NOT NULL,
    pct_default NUMERIC(5,2) NOT NULL
);

INSERT INTO public.equivalencias_dano_edan (codigo_dano, etiqueta, pct_min, pct_max, pct_default) VALUES
    (0, 'Sin daño (0)', 0.00, 0.00, 0.00),
    (1, 'Leve (1)', 1.00, 39.90, 25.00),
    (2, 'Moderado (2)', 40.00, 69.90, 55.00),
    (3, 'Severo / Pérdida Total (3)', 70.00, 100.00, 85.00)
ON CONFLICT (codigo_dano) DO UPDATE SET
    etiqueta = EXCLUDED.etiqueta,
    pct_min = EXCLUDED.pct_min,
    pct_max = EXCLUDED.pct_max,
    pct_default = EXCLUDED.pct_default;

-- 2. Programas Anticipatorios y Trazabilidad cobertura_escudo
CREATE TABLE IF NOT EXISTS public.programas_anticipatorios (
    programa_cod VARCHAR PRIMARY KEY,
    institucion VARCHAR NOT NULL,
    nombre_programa VARCHAR NOT NULL,
    monto_unitario_q NUMERIC(10,2) NOT NULL,
    acumulable BOOLEAN NOT NULL DEFAULT true
);

INSERT INTO public.programas_anticipatorios (programa_cod, institucion, nombre_programa, monto_unitario_q, acumulable) VALUES
    ('MIDES_BONO', 'MIDES', 'Bono Anticipatorio de Emergencia MIDES', 800.00, true),
    ('MAGA_INSUMOS', 'MAGA', 'Kit / Insumos Productivos Resilientes MAGA', 650.00, true),
    ('CONRED_KIT', 'CONRED', 'Kit Humanitario / Evacuación Preventiva CONRED', 450.00, true)
ON CONFLICT (programa_cod) DO UPDATE SET
    institucion = EXCLUDED.institucion,
    nombre_programa = EXCLUDED.nombre_programa,
    monto_unitario_q = EXCLUDED.monto_unitario_q,
    acumulable = EXCLUDED.acumulable;

CREATE TABLE IF NOT EXISTS public.cobertura_escudo_hogares (
    cobertura_id BIGSERIAL PRIMARY KEY,
    evento_id VARCHAR NOT NULL REFERENCES public.eventos_emergencia(evento_id) ON DELETE CASCADE,
    activacion_escudo_id VARCHAR NOT NULL,
    hogar_id INTEGER NOT NULL REFERENCES public.rsh_hogares(hogar_id),
    programas_asignados TEXT[] NOT NULL,
    estado_lote VARCHAR NOT NULL CHECK (estado_lote IN ('DESEMBOLSADO', 'EN_TRAMITE', 'SIN_CUPO_BRECHA', 'CANCELADO_SIN_IMPACTO')),
    monto_total_q NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    monto_desembolsado_q NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    monto_mides_desembolsado_q NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (evento_id, hogar_id)
);

CREATE INDEX IF NOT EXISTS cobertura_escudo_evento_hogar_idx
    ON public.cobertura_escudo_hogares (evento_id, hogar_id);

-- Sembrar trazabilidad cobertura_escudo para EVT-2026-POL-01 (ESC-2026-09) y EVT-2026-CIC-03 (ESC-2026-07)
INSERT INTO public.cobertura_escudo_hogares (
    evento_id, activacion_escudo_id, hogar_id, programas_asignados, estado_lote,
    monto_total_q, monto_desembolsado_q, monto_mides_desembolsado_q
)
SELECT
    'EVT-2026-POL-01',
    'ESC-2026-09',
    crh.hogar_id,
    ARRAY_REMOVE(ARRAY[
        CASE WHEN rh.pmt_clas <> 'No Pobre' OR rh.menores_hogar >= 2 OR rh.hogar_sin_adulto_registrado THEN 'MIDES_BONO' ELSE NULL END,
        CASE WHEN rh.es_agricola_demo THEN 'MAGA_INSUMOS' ELSE NULL END,
        CASE WHEN crh.severidad_dominante = 'ALTA' THEN 'CONRED_KIT' ELSE NULL END
    ], NULL) AS progs,
    CASE
        WHEN (ABS(hashtext(crh.hogar_id::text || '_esc')) % 100) < 70 THEN 'DESEMBOLSADO'
        WHEN (ABS(hashtext(crh.hogar_id::text || '_esc')) % 100) < 88 THEN 'EN_TRAMITE'
        ELSE 'SIN_CUPO_BRECHA'
    END AS estado,
    (
        (CASE WHEN rh.pmt_clas <> 'No Pobre' OR rh.menores_hogar >= 2 OR rh.hogar_sin_adulto_registrado THEN 800.00 ELSE 0.00 END) +
        (CASE WHEN rh.es_agricola_demo THEN 650.00 ELSE 0.00 END) +
        (CASE WHEN crh.severidad_dominante = 'ALTA' THEN 450.00 ELSE 0.00 END)
    )::numeric(10,2) AS m_tot,
    CASE
        WHEN (ABS(hashtext(crh.hogar_id::text || '_esc')) % 100) < 70 THEN
            (
                (CASE WHEN rh.pmt_clas <> 'No Pobre' OR rh.menores_hogar >= 2 OR rh.hogar_sin_adulto_registrado THEN 800.00 ELSE 0.00 END) +
                (CASE WHEN rh.es_agricola_demo THEN 650.00 ELSE 0.00 END) +
                (CASE WHEN crh.severidad_dominante = 'ALTA' THEN 450.00 ELSE 0.00 END)
            )::numeric(10,2)
        ELSE 0.00
    END AS m_desemb,
    CASE
        WHEN (ABS(hashtext(crh.hogar_id::text || '_esc')) % 100) < 70
         AND (rh.pmt_clas <> 'No Pobre' OR rh.menores_hogar >= 2 OR rh.hogar_sin_adulto_registrado) THEN 800.00
        ELSE 0.00
    END AS m_mides_desemb
FROM public.cortes_radar_hogares crh
JOIN public.rsh_hogares rh ON rh.hogar_id = crh.hogar_id
WHERE crh.corte_id = 'CORTE-RADAR-2026-11A'
ON CONFLICT (evento_id, hogar_id) DO NOTHING;

INSERT INTO public.cobertura_escudo_hogares (
    evento_id, activacion_escudo_id, hogar_id, programas_asignados, estado_lote,
    monto_total_q, monto_desembolsado_q, monto_mides_desembolsado_q
)
SELECT
    'EVT-2026-CIC-03',
    'ESC-2026-07',
    crh.hogar_id,
    ARRAY['MIDES_BONO', 'CONRED_KIT']::text[],
    'CANCELADO_SIN_IMPACTO',
    0.00,
    0.00,
    0.00
FROM public.cortes_radar_hogares crh
WHERE crh.corte_id = 'CORTE-RADAR-2026-10B'
ON CONFLICT (evento_id, hogar_id) DO NOTHING;

-- 3. Huella Real Post-Evento (public.huellas_evento_real) en EPSG:32616
CREATE TABLE IF NOT EXISTS public.huellas_evento_real (
    huella_id SERIAL PRIMARY KEY,
    evento_id VARCHAR NOT NULL REFERENCES public.eventos_emergencia(evento_id) ON DELETE CASCADE,
    cod_mun VARCHAR(4) NOT NULL,
    tipo_amenaza VARCHAR NOT NULL,
    nivel_severidad VARCHAR NOT NULL DEFAULT 'ALTA',
    origen VARCHAR NOT NULL DEFAULT 'OFICIAL_POST_EVENTO',
    nombre VARCHAR NOT NULL,
    institucion_autora VARCHAR NOT NULL DEFAULT 'CONRED',
    creado_por VARCHAR NOT NULL DEFAULT 'sistema.migracion',
    geom_analisis geometry(MultiPolygon, 32616) NOT NULL,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS huellas_evento_real_geom_idx
    ON public.huellas_evento_real USING gist (geom_analisis);
CREATE INDEX IF NOT EXISTS huellas_evento_real_evento_idx
    ON public.huellas_evento_real (evento_id, cod_mun);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.huellas_evento_real WHERE origen = 'OFICIAL_POST_EVENTO') THEN
        -- EVT-2026-POL-01: Huella real cubre zonas ALTA + lobulos de desborde secundario (excluyendo franjas MEDIA salvadas)
        INSERT INTO public.huellas_evento_real (evento_id, cod_mun, tipo_amenaza, nivel_severidad, origen, nombre, geom_analisis)
        SELECT 'EVT-2026-POL-01', a.cod_mun_ref, a.tipo_amenaza, 'ALTA', 'OFICIAL_POST_EVENTO',
               'Huella Real Observada ' || a.cod_mun_ref || ' (' || a.tipo_amenaza || ')',
               ST_Multi(ST_CollectionExtract(ST_MakeValid(a.geom_analisis), 3))::geometry(MultiPolygon, 32616)
        FROM public.amenazas_escenarios a
        WHERE a.nivel_severidad = 'ALTA';

        -- Lobulos de desborde real fuera del pronostico inicial RADAR (generan Cuadrante 2: NUEVO_NO_PREVISTO)
        INSERT INTO public.huellas_evento_real (evento_id, cod_mun, tipo_amenaza, nivel_severidad, origen, nombre, geom_analisis)
        VALUES
            ('EVT-2026-POL-01', '1607', 'INUNDACION', 'ALTA', 'OFICIAL_POST_EVENTO',
             'Desborde Secundario San Julián (Fuera Pronóstico RADAR)',
             ST_Multi(ST_Buffer(ST_SetSRID(ST_MakePoint(209212.3, 1690809.6), 32616), 780.0))::geometry(MultiPolygon, 32616)),
            ('EVT-2026-POL-01', '1909', 'DESLIZAMIENTO', 'ALTA', 'OFICIAL_POST_EVENTO',
             'Deslizamiento Secundario Lampocoy (Fuera Pronóstico RADAR)',
             ST_Multi(ST_Buffer(ST_SetSRID(ST_MakePoint(250134.3, 1654879.4), 32616), 680.0))::geometry(MultiPolygon, 32616)),
            ('EVT-2026-POL-01', '2211', 'INUNDACION', 'ALTA', 'OFICIAL_POST_EVENTO',
             'Afectación Secundaria El Naranjito (Fuera Pronóstico RADAR)',
             ST_Multi(ST_Buffer(ST_SetSRID(ST_MakePoint(187990.1, 1559790.1), 32616), 680.0))::geometry(MultiPolygon, 32616));

        -- EVT-2026-SIS-02: Sismo subito sin alerta ESCUDO (huella cortical sismica + deslizamientos inducidos)
        INSERT INTO public.huellas_evento_real (evento_id, cod_mun, tipo_amenaza, nivel_severidad, origen, nombre, geom_analisis)
        SELECT 'EVT-2026-SIS-02', a.cod_mun_ref, 'SISMO', 'ALTA', 'OFICIAL_POST_EVENTO',
               'Huella Sísmica Motagua M5.9 · ' || a.cod_mun_ref,
               ST_Multi(ST_CollectionExtract(ST_MakeValid(a.geom_analisis), 3))::geometry(MultiPolygon, 32616)
        FROM public.amenazas_escenarios a
        WHERE a.nivel_severidad = 'ALTA';

        INSERT INTO public.huellas_evento_real (evento_id, cod_mun, tipo_amenaza, nivel_severidad, origen, nombre, geom_analisis)
        VALUES
            ('EVT-2026-SIS-02', '1607', 'SISMO', 'ALTA', 'OFICIAL_POST_EVENTO',
             'Réplica Cortical San Julián (Fuera Pronóstico RADAR)',
             ST_Multi(ST_Buffer(ST_SetSRID(ST_MakePoint(209212.3, 1690809.6), 32616), 650.0))::geometry(MultiPolygon, 32616)),
            ('EVT-2026-SIS-02', '1909', 'SISMO', 'ALTA', 'OFICIAL_POST_EVENTO',
             'Licuefacción / Grieta Lampocoy (Fuera Pronóstico RADAR)',
             ST_Multi(ST_Buffer(ST_SetSRID(ST_MakePoint(250134.3, 1654879.4), 32616), 620.0))::geometry(MultiPolygon, 32616)),
            ('EVT-2026-SIS-02', '2211', 'SISMO', 'ALTA', 'OFICIAL_POST_EVENTO',
             'Falla Secundaria El Naranjito (Fuera Pronóstico RADAR)',
             ST_Multi(ST_Buffer(ST_SetSRID(ST_MakePoint(187990.1, 1559790.1), 32616), 620.0))::geometry(MultiPolygon, 32616));

        -- EVT-2026-SEQ-04: Sequia severa sin EDAN
        INSERT INTO public.huellas_evento_real (evento_id, cod_mun, tipo_amenaza, nivel_severidad, origen, nombre, geom_analisis)
        SELECT 'EVT-2026-SEQ-04', a.cod_mun_ref, a.tipo_amenaza, a.nivel_severidad, 'OFICIAL_POST_EVENTO',
               'Polígono Sequía SPI-3 (Vía Autónoma Sin EDAN)',
               ST_Multi(ST_CollectionExtract(ST_MakeValid(a.geom_analisis), 3))::geometry(MultiPolygon, 32616)
        FROM public.amenazas_escenarios a
        WHERE a.tipo_amenaza = 'SEQUIA';
    END IF;
END
$$;

-- 4. Tablas de Ingesta EDAN/FIDA, Consolidacion Intrahogar MAX y Ambiguos <25m
CREATE TABLE IF NOT EXISTS public.edan_lotes_ingesta (
    lote_edan_id VARCHAR PRIMARY KEY,
    evento_id VARCHAR NOT NULL REFERENCES public.eventos_emergencia(evento_id) ON DELETE CASCADE,
    archivo_origen VARCHAR NOT NULL,
    total_filas_leidas INTEGER NOT NULL,
    empates_o1_exactos INTEGER NOT NULL DEFAULT 0,
    consolidados_intrahogar_max INTEGER NOT NULL DEFAULT 0,
    empates_cascada_1a1 INTEGER NOT NULL DEFAULT 0,
    ambiguos_lt25m INTEGER NOT NULL DEFAULT 0,
    sin_linea_base_rsh INTEGER NOT NULL DEFAULT 0,
    cuarentena_filas INTEGER NOT NULL DEFAULT 0,
    institucion_autora VARCHAR NOT NULL,
    creado_por VARCHAR NOT NULL,
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.edan_boletas_crudas (
    boleta_cruda_id BIGSERIAL PRIMARY KEY,
    lote_edan_id VARCHAR NOT NULL REFERENCES public.edan_lotes_ingesta(lote_edan_id) ON DELETE CASCADE,
    evento_id VARCHAR NOT NULL,
    fila_num INTEGER NOT NULL,
    llave_recibida TEXT,
    tipo_llave_o1 VARCHAR,
    hogar_id_resuelto INTEGER,
    personas_id_origen INTEGER,
    rsh_pk_id_origen INTEGER,
    cui_recibido VARCHAR,
    nombre_recibido VARCHAR,
    viv_cod SMALLINT NOT NULL DEFAULT 0,
    viv_pct NUMERIC(5,2) NOT NULL DEFAULT 0,
    ing_cod SMALLINT NOT NULL DEFAULT 0,
    ing_pct NUMERIC(5,2) NOT NULL DEFAULT 0,
    prod_cod SMALLINT NOT NULL DEFAULT 0,
    prod_pct NUMERIC(5,2) NOT NULL DEFAULT 0,
    alim_cod SMALLINT NOT NULL DEFAULT 0,
    alim_pct NUMERIC(5,2) NOT NULL DEFAULT 0,
    geom geometry(Point, 32616)
);

CREATE TABLE IF NOT EXISTS public.edan_hogares_consolidados (
    edan_id BIGSERIAL PRIMARY KEY,
    evento_id VARCHAR NOT NULL REFERENCES public.eventos_emergencia(evento_id) ON DELETE CASCADE,
    lote_edan_id VARCHAR REFERENCES public.edan_lotes_ingesta(lote_edan_id) ON DELETE SET NULL,
    hogar_id_rsh INTEGER REFERENCES public.rsh_hogares(hogar_id),
    sin_linea_base_rsh BOOLEAN NOT NULL DEFAULT false,
    metodo_correlacion VARCHAR NOT NULL CHECK (
        metodo_correlacion IN (
            'HOGAR_ID_EXACTO_O1',
            'PERSONAS_ID_EXACTO_O1',
            'RSH_PK_ID_EXACTO_O1',
            'CASCADA_CUI_FUZZY_1A1',
            'CASCADA_ESPACIAL_UNICO_1A1',
            'AMBIGUO_REQUIERE_REVISION',
            'VALIDADO_MANUAL_1A1',
            'SIN_LINEA_BASE_RSH'
        )
    ),
    llave_o1_usada TEXT,
    filas_intrahogar_consolidadas INTEGER NOT NULL DEFAULT 1,
    candidatos_lt25m_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    cod_mun VARCHAR(4) NOT NULL,
    municipio VARCHAR NOT NULL,
    ig6_cod_poblado VARCHAR NOT NULL,
    ig6_lugar_poblado VARCHAR NOT NULL,
    titular_edan_nombre VARCHAR,
    titular_edan_cui_anon VARCHAR,
    personas_edan INTEGER NOT NULL DEFAULT 1,
    menores_edan INTEGER NOT NULL DEFAULT 0,
    hogar_sin_adulto_edan BOOLEAN NOT NULL DEFAULT false,
    es_agricola_edan BOOLEAN NOT NULL DEFAULT false,
    viv_cod SMALLINT NOT NULL CHECK (viv_cod BETWEEN 0 AND 3),
    viv_pct NUMERIC(5,2) NOT NULL CHECK (viv_pct BETWEEN 0 AND 100),
    ing_cod SMALLINT NOT NULL CHECK (ing_cod BETWEEN 0 AND 3),
    ing_pct NUMERIC(5,2) NOT NULL CHECK (ing_pct BETWEEN 0 AND 100),
    prod_cod SMALLINT NOT NULL CHECK (prod_cod BETWEEN 0 AND 3),
    prod_pct NUMERIC(5,2) NOT NULL CHECK (prod_pct BETWEEN 0 AND 100),
    alim_cod SMALLINT NOT NULL CHECK (alim_cod BETWEEN 0 AND 3),
    alim_pct NUMERIC(5,2) NOT NULL CHECK (alim_pct BETWEEN 0 AND 100),
    observaciones_campo TEXT,
    institucion_autora VARCHAR NOT NULL DEFAULT 'CONRED',
    resuelto_por VARCHAR,
    resuelto_en TIMESTAMPTZ,
    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    geom geometry(Point, 32616) NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS edan_hogares_1a1_rsh_uk
    ON public.edan_hogares_consolidados (evento_id, hogar_id_rsh)
    WHERE hogar_id_rsh IS NOT NULL;
CREATE INDEX IF NOT EXISTS edan_hogares_evento_mun_idx
    ON public.edan_hogares_consolidados (evento_id, cod_mun);
CREATE INDEX IF NOT EXISTS edan_hogares_geom_idx
    ON public.edan_hogares_consolidados USING gist (geom);

CREATE TABLE IF NOT EXISTS public.edan_integrantes_sin_rsh (
    integrante_edan_id BIGSERIAL PRIMARY KEY,
    edan_id BIGINT NOT NULL REFERENCES public.edan_hogares_consolidados(edan_id) ON DELETE CASCADE,
    rol_parentesco VARCHAR NOT NULL,
    edad INTEGER,
    es_menor BOOLEAN NOT NULL DEFAULT false,
    nombre_edan VARCHAR,
    cui_edan_anon VARCHAR NOT NULL DEFAULT 'SIN_DATO'
);

-- 5. Semilla realista inicial de EDAN/FIDA para EVT-2026-POL-01 y EVT-2026-SIS-02
DO $$
DECLARE
    evt TEXT;
    lote_id TEXT;
    v_amb RECORD;
    v_edan_id BIGINT;
    v_pob RECORD;
    idx_s INTEGER;
BEGIN
    FOREACH evt IN ARRAY ARRAY['EVT-2026-POL-01', 'EVT-2026-SIS-02'] LOOP
        lote_id := CASE WHEN evt = 'EVT-2026-POL-01' THEN 'LOTE-SEED-POL01' ELSE 'LOTE-SEED-SIS02' END;

        IF NOT EXISTS (SELECT 1 FROM public.edan_lotes_ingesta WHERE lote_edan_id = lote_id) THEN
            INSERT INTO public.edan_lotes_ingesta (
                lote_edan_id, evento_id, archivo_origen, total_filas_leidas,
                empates_o1_exactos, consolidados_intrahogar_max, empates_cascada_1a1,
                ambiguos_lt25m, sin_linea_base_rsh, cuarentena_filas, institucion_autora, creado_por
            ) VALUES (
                lote_id, evt, 'SIRED_FIDA_Campo_' || evt || '.xlsx', 0,
                0, 0, 0, 9, 15, 0, 'CONRED', 'sistema.migracion'
            );

            -- A) Seleccionar 3 pares reales <25m por municipio (9 casos) para bandeja AMBIGUO_REQUIERE_REVISION
            CREATE TEMP TABLE IF NOT EXISTS tmp_amb_pairs (
                cod_mun VARCHAR(4),
                h1_id INTEGER,
                h2_id INTEGER,
                dist_m NUMERIC(6,2),
                cui1 VARCHAR,
                cui2 VARCHAR,
                pmt1 VARCHAR,
                pmt2 VARCHAR,
                pers1 INTEGER,
                pers2 INTEGER,
                ig6_cod VARCHAR,
                ig6_nom VARCHAR,
                mun_nom VARCHAR,
                geom geometry(Point, 32616)
            ) ON COMMIT DROP;
            TRUNCATE tmp_amb_pairs;

            INSERT INTO tmp_amb_pairs
            SELECT DISTINCT ON (h1.cod_mun, h1.hogar_id)
                h1.cod_mun, h1.hogar_id, h2.hogar_id,
                ROUND(ST_Distance(h1.geom, h2.geom)::numeric, 2),
                h1.titular_cui_anon, h2.titular_cui_anon,
                h1.pmt_clas, h2.pmt_clas,
                h1.total_personas, h2.total_personas,
                h1.ig6_cod_poblado, h1.ig6_lugar_poblado, h1.municipio,
                ST_Translate(h1.geom, 3.5, 2.5)
            FROM (
                SELECT * FROM (
                    SELECT rh.*, ROW_NUMBER() OVER (PARTITION BY rh.cod_mun ORDER BY rh.hogar_id) AS rn
                    FROM public.rsh_hogares rh
                    JOIN public.cortes_radar_hogares crh ON crh.hogar_id = rh.hogar_id AND crh.corte_id = 'CORTE-RADAR-2026-11A'
                    WHERE rh.cod_mun IN ('1607', '1909', '2211')
                ) s WHERE rn <= 400
            ) h1
            JOIN public.rsh_hogares h2
              ON h2.cod_mun = h1.cod_mun
             AND h2.hogar_id <> h1.hogar_id
             AND ST_DWithin(h1.geom, h2.geom, 22.0)
            ORDER BY h1.cod_mun, h1.hogar_id, ST_Distance(h1.geom, h2.geom) ASC;

            -- Quedar exactamente 3 ambiguos por municipio (9 total)
            DELETE FROM tmp_amb_pairs a
            WHERE a.h1_id NOT IN (
                SELECT h1_id FROM (
                    SELECT h1_id, ROW_NUMBER() OVER (PARTITION BY cod_mun ORDER BY dist_m ASC, h1_id ASC) AS rn
                    FROM tmp_amb_pairs
                ) x WHERE rn <= 3
            );

            -- B) Cuadrante 1: CONFIRMADO (Hogares en CORTE-RADAR-2026-11A dentro de huellas_evento_real, excluyendo ~18% para SUBREGISTRO_CRITICO y los reservados para ambiguos)
            WITH huella_sub AS (
                SELECT ST_Subdivide(geom_analisis, 128) AS geom
                FROM public.huellas_evento_real
                WHERE evento_id = evt
            ),
            candidatos_q1 AS (
                SELECT DISTINCT
                    rh.hogar_id, rh.cod_mun, rh.municipio, rh.ig6_cod_poblado, rh.ig6_lugar_poblado,
                    rh.titular_personas_id, rh.titular_rsh_id, rh.total_personas, rh.menores_hogar,
                    rh.hogar_sin_adulto_registrado, rh.es_agricola_demo, rh.geom,
                    crh.severidad_dominante
                FROM public.cortes_radar_hogares crh
                JOIN public.rsh_hogares rh ON rh.hogar_id = crh.hogar_id
                JOIN huella_sub hs ON rh.geom && hs.geom AND ST_Intersects(rh.geom, hs.geom)
                WHERE crh.corte_id = 'CORTE-RADAR-2026-11A'
                  AND rh.hogar_id NOT IN (SELECT h1_id FROM tmp_amb_pairs UNION SELECT h2_id FROM tmp_amb_pairs)
                  AND (ABS(hashtext(rh.hogar_id::text || '_' || evt || '_sub')) % 100) < 82
            )
            INSERT INTO public.edan_hogares_consolidados (
                evento_id, lote_edan_id, hogar_id_rsh, sin_linea_base_rsh, metodo_correlacion,
                llave_o1_usada, filas_intrahogar_consolidadas, cod_mun, municipio,
                ig6_cod_poblado, ig6_lugar_poblado, personas_edan, menores_edan,
                hogar_sin_adulto_edan, es_agricola_edan,
                viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct,
                observaciones_campo, institucion_autora, geom
            )
            SELECT
                evt, lote_id, c.hogar_id, false,
                CASE
                    WHEN (ABS(hashtext(c.hogar_id::text || '_m')) % 10) < 5 THEN 'HOGAR_ID_EXACTO_O1'
                    WHEN (ABS(hashtext(c.hogar_id::text || '_m')) % 10) < 7 THEN 'PERSONAS_ID_EXACTO_O1'
                    WHEN (ABS(hashtext(c.hogar_id::text || '_m')) % 10) < 9 THEN 'RSH_PK_ID_EXACTO_O1'
                    ELSE 'CASCADA_CUI_FUZZY_1A1'
                END,
                CASE
                    WHEN (ABS(hashtext(c.hogar_id::text || '_m')) % 10) < 5 THEN c.hogar_id::text
                    WHEN (ABS(hashtext(c.hogar_id::text || '_m')) % 10) < 7 THEN c.titular_personas_id::text
                    WHEN (ABS(hashtext(c.hogar_id::text || '_m')) % 10) < 9 THEN c.titular_rsh_id::text
                    ELSE NULL
                END,
                CASE WHEN (ABS(hashtext(c.hogar_id::text || '_max')) % 10) = 0 AND c.total_personas >= 2 THEN 2 ELSE 1 END,
                c.cod_mun, c.municipio, c.ig6_cod_poblado, c.ig6_lugar_poblado,
                c.total_personas, c.menores_hogar, c.hogar_sin_adulto_registrado, c.es_agricola_demo,
                -- Vectores duales realistas (sequia sin dano estructural vivienda; sismo/inundacion con dano)
                CASE WHEN c.cod_mun = '2211' AND evt = 'EVT-2026-POL-01' THEN 1 WHEN (ABS(hashtext(c.hogar_id::text || '_v')) % 10) < 6 THEN 3 ELSE 2 END,
                CASE WHEN c.cod_mun = '2211' AND evt = 'EVT-2026-POL-01' THEN 20.0 WHEN (ABS(hashtext(c.hogar_id::text || '_v')) % 10) < 6 THEN 86.0 ELSE 55.0 END,
                CASE WHEN (ABS(hashtext(c.hogar_id::text || '_i')) % 10) < 5 THEN 3 ELSE 2 END,
                CASE WHEN (ABS(hashtext(c.hogar_id::text || '_i')) % 10) < 5 THEN 82.0 ELSE 58.0 END,
                CASE WHEN NOT c.es_agricola_demo THEN 0 WHEN (ABS(hashtext(c.hogar_id::text || '_p')) % 10) < 6 THEN 3 ELSE 2 END,
                CASE WHEN NOT c.es_agricola_demo THEN 0.0 WHEN (ABS(hashtext(c.hogar_id::text || '_p')) % 10) < 6 THEN 88.0 ELSE 60.0 END,
                CASE WHEN (ABS(hashtext(c.hogar_id::text || '_a')) % 10) < 6 THEN 3 ELSE 2 END,
                CASE WHEN (ABS(hashtext(c.hogar_id::text || '_a')) % 10) < 6 THEN 85.0 ELSE 55.0 END,
                'Boleta EDAN/FIDA verificada en terreno', 'CONRED', c.geom
            FROM candidatos_q1 c
            ON CONFLICT DO NOTHING;

            -- C) Cuadrante 2: NUEVO_NO_PREVISTO (Hogares RSH en lobulo de desborde fuera de CORTE-RADAR-2026-11A)
            WITH huella_sub AS (
                SELECT ST_Subdivide(geom_analisis, 128) AS geom
                FROM public.huellas_evento_real
                WHERE evento_id = evt
            ),
            candidatos_q2 AS (
                SELECT DISTINCT
                    rh.hogar_id, rh.cod_mun, rh.municipio, rh.ig6_cod_poblado, rh.ig6_lugar_poblado,
                    rh.titular_personas_id, rh.total_personas, rh.menores_hogar,
                    rh.hogar_sin_adulto_registrado, rh.es_agricola_demo, rh.geom
                FROM public.rsh_hogares rh
                JOIN huella_sub hs ON rh.geom && hs.geom AND ST_Intersects(rh.geom, hs.geom)
                WHERE rh.cod_mun IN ('1607', '1909', '2211')
                  AND NOT EXISTS (
                      SELECT 1 FROM public.cortes_radar_hogares crh
                      WHERE crh.corte_id = 'CORTE-RADAR-2026-11A' AND crh.hogar_id = rh.hogar_id
                  )
                  AND rh.hogar_id NOT IN (SELECT h1_id FROM tmp_amb_pairs UNION SELECT h2_id FROM tmp_amb_pairs)
            )
            INSERT INTO public.edan_hogares_consolidados (
                evento_id, lote_edan_id, hogar_id_rsh, sin_linea_base_rsh, metodo_correlacion,
                llave_o1_usada, filas_intrahogar_consolidadas, cod_mun, municipio,
                ig6_cod_poblado, ig6_lugar_poblado, personas_edan, menores_edan,
                hogar_sin_adulto_edan, es_agricola_edan,
                viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct,
                observaciones_campo, institucion_autora, geom
            )
            SELECT
                evt, lote_id, c.hogar_id, false,
                CASE WHEN (c.hogar_id % 2) = 0 THEN 'CASCADA_CUI_FUZZY_1A1' ELSE 'HOGAR_ID_EXACTO_O1' END,
                CASE WHEN (c.hogar_id % 2) = 0 THEN NULL ELSE c.hogar_id::text END,
                1, c.cod_mun, c.municipio, c.ig6_cod_poblado, c.ig6_lugar_poblado,
                c.total_personas, c.menores_hogar, c.hogar_sin_adulto_registrado, c.es_agricola_demo,
                3, 84.0, 3, 78.0,
                CASE WHEN c.es_agricola_demo THEN 2 ELSE 0 END,
                CASE WHEN c.es_agricola_demo THEN 62.0 ELSE 0.0 END,
                3, 80.0,
                'Afectación fuera del pronóstico inicial RADAR (desborde secundario)', 'CONRED', c.geom
            FROM candidatos_q2 c
            ON CONFLICT DO NOTHING;

            -- D) Insertar registros de edan_boletas_crudas demostrando consolidacion MAX intrahogar (2 integrantes por hogar en muestra)
            INSERT INTO public.edan_boletas_crudas (
                lote_edan_id, evento_id, fila_num, llave_recibida, tipo_llave_o1, hogar_id_resuelto,
                personas_id_origen, rsh_pk_id_origen, cui_recibido, nombre_recibido,
                viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct, geom
            )
            SELECT
                lote_id, evt, ROW_NUMBER() OVER (ORDER BY e.edan_id, rp.id)::int,
                rp.personas_id::text, 'PERSONAS_ID_EXACTO_O1', e.hogar_id_rsh,
                rp.personas_id, rp.id, rp.cui_anon, 'Integrante #' || rp.personas_id::text,
                GREATEST(1, e.viv_cod - (ROW_NUMBER() OVER (PARTITION BY e.edan_id ORDER BY rp.id) - 1)::int),
                GREATEST(25.0, e.viv_pct - 20.0 * (ROW_NUMBER() OVER (PARTITION BY e.edan_id ORDER BY rp.id) - 1)),
                e.ing_cod, e.ing_pct, e.prod_cod, e.prod_pct, e.alim_cod, e.alim_pct, e.geom
            FROM public.edan_hogares_consolidados e
            JOIN public.rsh_personas rp ON rp.hogar_id = e.hogar_id_rsh
            WHERE e.evento_id = evt AND e.filas_intrahogar_consolidadas >= 2
            LIMIT 40;

            -- E) Insertar los 9 casos AMBIGUO_REQUIERE_REVISION (<25m) con candidatos reales
            FOR v_amb IN SELECT * FROM tmp_amb_pairs LOOP
                INSERT INTO public.edan_hogares_consolidados (
                    evento_id, lote_edan_id, hogar_id_rsh, sin_linea_base_rsh, metodo_correlacion,
                    llave_o1_usada, filas_intrahogar_consolidadas, candidatos_lt25m_json,
                    cod_mun, municipio, ig6_cod_poblado, ig6_lugar_poblado,
                    titular_edan_nombre, titular_edan_cui_anon,
                    personas_edan, menores_edan, hogar_sin_adulto_edan, es_agricola_edan,
                    viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct,
                    observaciones_campo, institucion_autora, geom
                ) VALUES (
                    evt, lote_id, NULL, false, 'AMBIGUO_REQUIERE_REVISION',
                    NULL, 1,
                    jsonb_build_array(
                        jsonb_build_object(
                            'hogar_id', v_amb.h1_id,
                            'dist_m', v_amb.dist_m,
                            'cui_anon', COALESCE(v_amb.cui1, 'SIN_DATO'),
                            'pmt_clas', v_amb.pmt1,
                            'total_personas', v_amb.pers1,
                            'ig6_lugar_poblado', v_amb.ig6_nom,
                            'similitud_fonetica', 0.91
                        ),
                        jsonb_build_object(
                            'hogar_id', v_amb.h2_id,
                            'dist_m', ROUND((v_amb.dist_m + 3.4)::numeric, 2),
                            'cui_anon', COALESCE(v_amb.cui2, 'RESERVADO'),
                            'pmt_clas', v_amb.pmt2,
                            'total_personas', v_amb.pers2,
                            'ig6_lugar_poblado', v_amb.ig6_nom,
                            'similitud_fonetica', 0.84
                        )
                    ),
                    v_amb.cod_mun, v_amb.mun_nom, v_amb.ig6_cod, v_amb.ig6_nom,
                    'Damnificado Campo (' || v_amb.ig6_nom || ')',
                    CASE WHEN (v_amb.h1_id % 2) = 0 THEN '****MENOR****' ELSE 'RESERVADO' END,
                    GREATEST(2, v_amb.pers1), 1, false, true,
                    3, 85.0, 2, 60.0, 2, 55.0, 3, 80.0,
                    'Colisión espacial <25m (vivienda multi-hogar / CUI excluido MENOR o RESERVADO)',
                    'CONRED', v_amb.geom
                );
            END LOOP;

            -- F) Insertar 15 hogares nuevos SIN_LINEA_BASE_RSH (5 por municipio piloto) con integrantes Ley PINA
            FOR v_pob IN
                SELECT * FROM (
                    VALUES
                        ('1607', 'Panzós', '1607148', 'SAN JULIAN', 209280.0, 1690850.0),
                        ('1909', 'La Unión', '1909064', 'LAMPOCOY, LOS RAMIREZ', 250160.0, 1654910.0),
                        ('2211', 'Comapa', '2211025', 'EL NARANJITO', 188020.0, 1559830.0)
                ) AS t(cod_mun, mun_nom, ig6_cod, ig6_nom, cx, cy)
            LOOP
                FOR idx_s IN 1..5 LOOP
                    INSERT INTO public.edan_hogares_consolidados (
                        evento_id, lote_edan_id, hogar_id_rsh, sin_linea_base_rsh, metodo_correlacion,
                        llave_o1_usada, filas_intrahogar_consolidadas,
                        cod_mun, municipio, ig6_cod_poblado, ig6_lugar_poblado,
                        titular_edan_nombre, titular_edan_cui_anon,
                        personas_edan, menores_edan, hogar_sin_adulto_edan, es_agricola_edan,
                        viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct,
                        observaciones_campo, institucion_autora, geom
                    ) VALUES (
                        evt, lote_id, NULL, true, 'SIN_LINEA_BASE_RSH',
                        NULL, 1,
                        v_pob.cod_mun, v_pob.mun_nom, v_pob.ig6_cod, v_pob.ig6_nom,
                        'Damnificado Nuevo Campo #' || idx_s || ' (' || v_pob.ig6_nom || ')',
                        '****' || LPAD((71000 + idx_s * 137 + v_pob.cod_mun::int)::text, 5, '0') || '****',
                        4 + (idx_s % 2), 2, false, true,
                        3, 86.0, 3, 80.0, 2, 65.0, 3, 82.0,
                        'Levantamiento nuevo en campo sin registro previo en public.rsh_hogares (Candidato RSH)',
                        'CONRED',
                        ST_SetSRID(ST_MakePoint(v_pob.cx + (idx_s * 45.0), v_pob.cy + (idx_s * 30.0)), 32616)
                    ) RETURNING edan_id INTO v_edan_id;

                    INSERT INTO public.edan_integrantes_sin_rsh (edan_id, rol_parentesco, edad, es_menor, nombre_edan, cui_edan_anon)
                    VALUES
                        (v_edan_id, 'Jefe de Hogar (EDAN)', 38 + idx_s, false, 'Jefe Nuevo #' || idx_s, '****' || LPAD((71000 + idx_s * 137 + v_pob.cod_mun::int)::text, 5, '0') || '****'),
                        (v_edan_id, 'Cónyuge (EDAN)', 34 + idx_s, false, 'Cónyuge Nuevo #' || idx_s, '****' || LPAD((82000 + idx_s * 91)::text, 5, '0') || '****'),
                        (v_edan_id, 'Hijo Menor (EDAN)', 9, true, 'PROTEGIDO', '****MENOR****'),
                        (v_edan_id, 'Hija Menor (EDAN)', 5, true, 'PROTEGIDO', '****MENOR****');
                END LOOP;
            END LOOP;

            -- Actualizar contadores reales del lote semilla
            UPDATE public.edan_lotes_ingesta l
            SET
                total_filas_leidas = (SELECT COUNT(*) FROM public.edan_hogares_consolidados e WHERE e.lote_edan_id = l.lote_edan_id),
                empates_o1_exactos = (SELECT COUNT(*) FROM public.edan_hogares_consolidados e WHERE e.lote_edan_id = l.lote_edan_id AND e.metodo_correlacion IN ('HOGAR_ID_EXACTO_O1', 'PERSONAS_ID_EXACTO_O1', 'RSH_PK_ID_EXACTO_O1')),
                consolidados_intrahogar_max = (SELECT COUNT(*) FROM public.edan_hogares_consolidados e WHERE e.lote_edan_id = l.lote_edan_id AND e.filas_intrahogar_consolidadas >= 2),
                empates_cascada_1a1 = (SELECT COUNT(*) FROM public.edan_hogares_consolidados e WHERE e.lote_edan_id = l.lote_edan_id AND e.metodo_correlacion IN ('CASCADA_CUI_FUZZY_1A1', 'CASCADA_ESPACIAL_UNICO_1A1')),
                ambiguos_lt25m = (SELECT COUNT(*) FROM public.edan_hogares_consolidados e WHERE e.lote_edan_id = l.lote_edan_id AND e.metodo_correlacion = 'AMBIGUO_REQUIERE_REVISION'),
                sin_linea_base_rsh = (SELECT COUNT(*) FROM public.edan_hogares_consolidados e WHERE e.lote_edan_id = l.lote_edan_id AND e.sin_linea_base_rsh)
            WHERE l.lote_edan_id = lote_id;
        END IF;
    END LOOP;
END
$$;

-- 6. Permisos minimos sin PII para rol merc_geoserver_ro
GRANT SELECT ON public.huellas_evento_real,
    public.equivalencias_dano_edan,
    public.programas_anticipatorios,
    public.cobertura_escudo_hogares TO merc_geoserver_ro;
