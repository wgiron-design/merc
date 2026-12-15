-- ============================================================================
-- MERC V1.1 - Migracion Idempotente Corte Vertical 4 (Fase 4 DELTA P2 + RSH2)
-- Instancia unica: localhost:5433/merc | CRS: EPSG:32616 (UTM 16N)
-- Regla estricta: JAMAS sobreescribe public.rsh_hogares ni public.rsh_personas
-- ============================================================================

-- 1. Catalogo Oficial de Rutas de Recuperacion (Ruta A, Ruta B, Ruta C, Ruta Integral A+B)
CREATE TABLE IF NOT EXISTS public.rutas_recuperacion_catalogo (
    ruta_cod VARCHAR PRIMARY KEY CHECK (ruta_cod IN ('RUTA_A', 'RUTA_B', 'RUTA_C', 'RUTA_INTEGRAL_AB')),
    codigo_corto VARCHAR NOT NULL,
    nombre_oficial VARCHAR NOT NULL,
    instituciones_rectoras VARCHAR NOT NULL,
    monto_bruto_base_q NUMERIC(10,2) NOT NULL CHECK (monto_bruto_base_q >= 0),
    factor_recuperacion_180d NUMERIC(4,2) NOT NULL CHECK (factor_recuperacion_180d > 0),
    componentes_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO public.rutas_recuperacion_catalogo (
    ruta_cod, codigo_corto, nombre_oficial, instituciones_rectoras,
    monto_bruto_base_q, factor_recuperacion_180d, componentes_json
) VALUES
    (
        'RUTA_A',
        'Ruta A',
        'Ruta A · Restitución Habitacional',
        'FOPAVI / UDEVIPO',
        6200.00,
        0.90,
        '["Subsidio de reconstrucción / techo mínimo FOPAVI", "Regularización y mejoramiento habitacional UDEVIPO", "Materiales estructurales y módulo sanitario básico"]'::jsonb
    ),
    (
        'RUTA_B',
        'Ruta B',
        'Ruta B · Reactivación Económica',
        'MAGA / MIDES',
        4400.00,
        0.88,
        '["Paquete de semillas certificadas e insumos agrícolas MAGA", "Capital semilla y transferencia productiva condicionada MIDES", "Asistencia técnica de recuperación de medios de vida"]'::jsonb
    ),
    (
        'RUTA_C',
        'Ruta C',
        'Ruta C · Protección Social Temporal',
        'MIDES / SESAN',
        1800.00,
        0.72,
        '["Transferencia monetaria temporal de transición MIDES", "Ración alimentaria y recuperación nutricional SESAN", "Acompañamiento psicosocial y protección de niñez"]'::jsonb
    ),
    (
        'RUTA_INTEGRAL_AB',
        'Ruta Integral A+B',
        'Ruta Integral A+B · Restitución Habitacional + Reactivación Económica',
        'FOPAVI / UDEVIPO + MAGA / MIDES',
        9500.00,
        1.04,
        '["Subsidio integral vivienda FOPAVI / UDEVIPO", "Reactivación agrícola y medios de vida MAGA / MIDES", "Soporte alimentario puente de 180 días"]'::jsonb
    )
ON CONFLICT (ruta_cod) DO UPDATE SET
    codigo_corto = EXCLUDED.codigo_corto,
    nombre_oficial = EXCLUDED.nombre_oficial,
    instituciones_rectoras = EXCLUDED.instituciones_rectoras,
    monto_bruto_base_q = EXCLUDED.monto_bruto_base_q,
    factor_recuperacion_180d = EXCLUDED.factor_recuperacion_180d,
    componentes_json = EXCLUDED.componentes_json,
    actualizado_en = now();

-- 2. Parametros de Umbrales y Pesos DELTA (Editables en BD)
CREATE TABLE IF NOT EXISTS public.parametros_delta_umbrales (
    param_id SMALLINT PRIMARY KEY CHECK (param_id = 1),
    umbral_pobreza_extrema_pc_q NUMERIC(10,2) NOT NULL DEFAULT 280.00,
    umbral_pobreza_general_pc_q NUMERIC(10,2) NOT NULL DEFAULT 520.00,
    peso_vivienda NUMERIC(5,2) NOT NULL DEFAULT 30.00,
    peso_ingresos NUMERIC(5,2) NOT NULL DEFAULT 25.00,
    peso_cultivos_activos NUMERIC(5,2) NOT NULL DEFAULT 25.00,
    peso_alimentacion NUMERIC(5,2) NOT NULL DEFAULT 20.00,
    factor_coocurrencia_multiamenaza NUMERIC(4,2) NOT NULL DEFAULT 1.10,
    ventana_vigencia_escudo_dias INTEGER NOT NULL DEFAULT 180,
    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO public.parametros_delta_umbrales (
    param_id, umbral_pobreza_extrema_pc_q, umbral_pobreza_general_pc_q,
    peso_vivienda, peso_ingresos, peso_cultivos_activos, peso_alimentacion,
    factor_coocurrencia_multiamenaza, ventana_vigencia_escudo_dias
) VALUES (
    1, 280.00, 520.00, 30.00, 25.00, 25.00, 20.00, 1.10, 180
)
ON CONFLICT (param_id) DO NOTHING;

-- 3. Tabla Versionada Longitudinal public.seguimiento_rsh2 (0-180 dias)
--    Jamas modifica ni reemplaza public.rsh_hogares ni public.rsh_personas
CREATE TABLE IF NOT EXISTS public.seguimiento_rsh2 (
    rsh2_id BIGSERIAL PRIMARY KEY,
    evento_id VARCHAR NOT NULL REFERENCES public.eventos_emergencia(evento_id) ON DELETE CASCADE,
    hogar_id_rsh INTEGER REFERENCES public.rsh_hogares(hogar_id),
    edan_id BIGINT REFERENCES public.edan_hogares_consolidados(edan_id) ON DELETE CASCADE,
    sin_linea_base_rsh BOOLEAN NOT NULL DEFAULT false,
    version_num INTEGER NOT NULL DEFAULT 1 CHECK (version_num >= 1),
    es_vigente BOOLEAN NOT NULL DEFAULT true,
    dias_post_evento INTEGER NOT NULL CHECK (dias_post_evento BETWEEN 0 AND 180),
    hito_seguimiento VARCHAR NOT NULL DEFAULT 'DIA_180',
    cod_mun VARCHAR(4) NOT NULL,
    ig6_cod_poblado VARCHAR NOT NULL,
    ig6_lugar_poblado VARCHAR NOT NULL,
    estrato_t0_inmutable VARCHAR NOT NULL,
    estrato_t1_post_choque VARCHAR NOT NULL,
    estrato_t3_rsh2 VARCHAR NOT NULL,
    viv_cod_t1 SMALLINT NOT NULL CHECK (viv_cod_t1 BETWEEN 0 AND 3),
    viv_pct_t1 NUMERIC(5,2) NOT NULL CHECK (viv_pct_t1 BETWEEN 0 AND 100),
    ing_cod_t1 SMALLINT NOT NULL CHECK (ing_cod_t1 BETWEEN 0 AND 3),
    ing_pct_t1 NUMERIC(5,2) NOT NULL CHECK (ing_pct_t1 BETWEEN 0 AND 100),
    prod_cod_t1 SMALLINT NOT NULL CHECK (prod_cod_t1 BETWEEN 0 AND 3),
    prod_pct_t1 NUMERIC(5,2) NOT NULL CHECK (prod_pct_t1 BETWEEN 0 AND 100),
    alim_cod_t1 SMALLINT NOT NULL CHECK (alim_cod_t1 BETWEEN 0 AND 3),
    alim_pct_t1 NUMERIC(5,2) NOT NULL CHECK (alim_pct_t1 BETWEEN 0 AND 100),
    delta_cod SMALLINT NOT NULL CHECK (delta_cod BETWEEN 0 AND 3),
    delta_pct NUMERIC(5,2) NOT NULL CHECK (delta_pct BETWEEN 0 AND 100),
    nivel_delta VARCHAR NOT NULL CHECK (nivel_delta IN ('Crítica', 'Alta', 'Media', 'Baja')),
    vector_resiliencia_t0 NUMERIC(5,2) NOT NULL DEFAULT 50.00,
    ruta_asignada VARCHAR NOT NULL REFERENCES public.rutas_recuperacion_catalogo(ruta_cod),
    costo_bruto_q NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    descuento_escudo_desembolsado_q NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    costo_neto_q NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    ingreso_t0_q NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    ingreso_t1_q NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    ingreso_t3_rsh2_q NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    indice_recuperacion_pct NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    estado_rsh2 VARCHAR NOT NULL CHECK (
        estado_rsh2 IN (
            'SUPERADO_MEJOR_T0',
            'RECUPERADO_LINEA_BASE',
            'EN_RECUPERACION',
            'CRITICO_PERSISTENTE',
            'CANDIDATO_NUEVO_RSH',
            'PROYECCION_PARAMETRICA',
            'PENDIENTE_VERIFICACION',
            'SIN_IMPACTO'
        )
    ),
    fuente_medicion VARCHAR NOT NULL DEFAULT 'SEMILLA_DEMO',
    observaciones_rsh2 TEXT,
    institucion_autora VARCHAR NOT NULL DEFAULT 'MIDES',
    registrado_por VARCHAR NOT NULL DEFAULT 'sistema.migracion',
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS seguimiento_rsh2_vigente_rsh_uidx
    ON public.seguimiento_rsh2 (evento_id, hogar_id_rsh)
    WHERE es_vigente = true AND hogar_id_rsh IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS seguimiento_rsh2_vigente_sinrsh_uidx
    ON public.seguimiento_rsh2 (evento_id, edan_id)
    WHERE es_vigente = true AND hogar_id_rsh IS NULL AND edan_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS seguimiento_rsh2_evento_mun_idx
    ON public.seguimiento_rsh2 (evento_id, cod_mun, es_vigente);

-- Esquema de compatibilidad merc.seguimiento_rsh2 apuntando a public.seguimiento_rsh2
CREATE SCHEMA IF NOT EXISTS merc;
CREATE OR REPLACE VIEW merc.seguimiento_rsh2 AS
SELECT * FROM public.seguimiento_rsh2;

-- 4. Actualizar estado de EVT-2026-POL-01 si sigue en MONITOREO_RADAR (para reflejar ciclo completo hasta DELTA)
UPDATE public.eventos_emergencia
SET estado = 'EN_RECUPERACION_DELTA'
WHERE evento_id = 'EVT-2026-POL-01'
  AND estado = 'MONITOREO_RADAR';

-- 5. Sembrar historial longitudinal versionado RSH2 (v1 Dia 45 + v2 Dia 90-180) para EVT-2026-POL-01 y EVT-2026-SIS-02
DO $$
DECLARE
    evt TEXT;
BEGIN
    FOREACH evt IN ARRAY ARRAY['EVT-2026-POL-01', 'EVT-2026-SIS-02'] LOOP
        IF NOT EXISTS (SELECT 1 FROM public.seguimiento_rsh2 WHERE evento_id = evt) THEN
            WITH base_edan AS (
                SELECT
                    e.edan_id,
                    e.evento_id,
                    e.hogar_id_rsh,
                    e.sin_linea_base_rsh,
                    e.cod_mun,
                    e.ig6_cod_poblado,
                    e.ig6_lugar_poblado,
                    e.viv_cod,
                    e.viv_pct,
                    e.ing_cod,
                    e.ing_pct,
                    e.prod_cod,
                    e.prod_pct,
                    e.alim_cod,
                    e.alim_pct,
                    COALESCE(rh.pmt_clas, 'SIN_LINEA_BASE_RSH') AS estrato_t0,
                    COALESCE(rh.es_agricola_demo, e.es_agricola_edan) AS es_agri,
                    COALESCE(rh.ingreso_mensual_q_demo, 1250.00)::numeric(10,2) AS inc_t0,
                    COALESCE(rh.total_personas, e.personas_edan, 4) AS personas_tot,
                    COALESCE(rh.rai_vivienda_demo, 75.0) AS rai_t0,
                    COALESCE(rh.tiene_bono_social, 0) AS tiene_bono,
                    COALESCE(ce.monto_desembolsado_q, 0.00) AS esc_desemb,
                    COALESCE(ce.estado_lote, 'SIN_ESCUDO') AS esc_estado
                FROM public.edan_hogares_consolidados e
                LEFT JOIN public.rsh_hogares rh ON rh.hogar_id = e.hogar_id_rsh
                LEFT JOIN public.cobertura_escudo_hogares ce
                    ON ce.evento_id = e.evento_id AND ce.hogar_id = e.hogar_id_rsh
                WHERE e.evento_id = evt
                  AND e.metodo_correlacion <> 'AMBIGUO_REQUIERE_REVISION'
            ),
            calc AS (
                SELECT
                    b.*,
                    ROUND((
                        (
                            b.viv_pct * 0.30 +
                            b.ing_pct * 0.25 +
                            b.prod_pct * (CASE WHEN b.es_agri OR b.prod_pct > 0 THEN 0.25 ELSE 0.0 END) +
                            b.alim_pct * 0.20
                        ) / (0.30 + 0.25 + (CASE WHEN b.es_agri OR b.prod_pct > 0 THEN 0.25 ELSE 0.0 END) + 0.20)
                    )::numeric, 1) AS d_pct,
                    ROUND(LEAST(100.0, GREATEST(5.0,
                        (CASE b.estrato_t0 WHEN 'No Pobre' THEN 62.0 WHEN 'Pobreza' THEN 36.0 ELSE 16.0 END)
                        + ((100.0 - b.rai_t0) * 0.22)
                        + (CASE WHEN b.tiene_bono > 0 THEN 8.0 ELSE 0.0 END)
                        + (CASE WHEN b.esc_estado = 'DESEMBOLSADO' THEN 10.0 ELSE 0.0 END)
                    ))::numeric, 1) AS resil_t0,
                    CASE
                        WHEN b.viv_cod >= 3 AND (b.prod_cod >= 3 OR (b.es_agri AND b.prod_cod >= 2 AND b.ing_cod >= 3)) THEN 'RUTA_INTEGRAL_AB'
                        WHEN (b.prod_cod >= 3 AND b.viv_cod <= 2) OR (b.prod_cod >= 2 AND b.prod_pct > b.viv_pct) OR (b.viv_cod <= 1 AND b.es_agri AND (b.prod_cod >= 1 OR b.ing_cod >= 3)) THEN 'RUTA_B'
                        WHEN b.viv_cod >= 3 OR (b.viv_cod = 2 AND NOT (b.prod_cod = 0 AND b.alim_pct >= 75.0 AND b.alim_pct > b.viv_pct)) THEN 'RUTA_A'
                        ELSE 'RUTA_C'
                    END AS ruta_cod,
                    CASE WHEN b.esc_estado = 'DESEMBOLSADO' THEN b.esc_desemb ELSE 0.00 END AS desc_eff
                FROM base_edan b
            ),
            calc2 AS (
                SELECT
                    c.*,
                    CASE WHEN c.d_pct >= 70 THEN 3 WHEN c.d_pct >= 40 THEN 2 WHEN c.d_pct >= 15 THEN 1 ELSE 0 END AS d_cod,
                    CASE WHEN c.d_pct >= 75 THEN 'Crítica' WHEN c.d_pct >= 55 THEN 'Alta' WHEN c.d_pct >= 30 THEN 'Media' ELSE 'Baja' END AS lvl_delta,
                    rrc.monto_bruto_base_q AS bruto_q,
                    GREATEST(0.00, rrc.monto_bruto_base_q - c.desc_eff) AS neto_q,
                    ROUND((c.inc_t0 * GREATEST(0.10, 1.0 - (c.ing_pct / 100.0)))::numeric, 2) AS inc_t1,
                    ROUND((c.inc_t0 * (
                        CASE
                            WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 22 THEN 1.08
                            WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 58 THEN 0.98
                            WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 84 THEN 0.78
                            ELSE 0.52
                        END
                    ))::numeric, 2) AS inc_t3,
                    CASE
                        WHEN c.sin_linea_base_rsh THEN 'CANDIDATO_NUEVO_RSH'
                        WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 22 THEN 'SUPERADO_MEJOR_T0'
                        WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 58 THEN 'RECUPERADO_LINEA_BASE'
                        WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 84 THEN 'EN_RECUPERACION'
                        ELSE 'CRITICO_PERSISTENTE'
                    END AS est_rsh2,
                    90 + ((ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_d')) % 4) * 30) AS dias_v,
                    (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_v')) % 5) = 0 AS has_v1_hist
                FROM calc c
                JOIN public.rutas_recuperacion_catalogo rrc ON rrc.ruta_cod = c.ruta_cod
            ),
            calc3 AS (
                SELECT
                    c2.*,
                    CASE
                        WHEN c2.sin_linea_base_rsh THEN 'Pobreza Extrema'
                        WHEN (c2.inc_t1 / GREATEST(1, c2.personas_tot)) < 280.0 OR c2.d_cod >= 3 OR c2.estrato_t0 = 'Pobreza Extrema' THEN 'Pobreza Extrema'
                        WHEN (c2.inc_t1 / GREATEST(1, c2.personas_tot)) < 520.0 OR c2.d_cod >= 2 OR c2.estrato_t0 = 'Pobreza' THEN 'Pobreza'
                        ELSE 'No Pobre'
                    END AS est_t1,
                    CASE
                        WHEN c2.est_rsh2 = 'SUPERADO_MEJOR_T0' THEN
                            CASE WHEN c2.estrato_t0 = 'Pobreza Extrema' THEN 'Pobreza' ELSE 'No Pobre' END
                        WHEN c2.est_rsh2 = 'RECUPERADO_LINEA_BASE' THEN
                            CASE WHEN c2.sin_linea_base_rsh THEN 'Pobreza' ELSE c2.estrato_t0 END
                        WHEN c2.est_rsh2 = 'EN_RECUPERACION' THEN
                            CASE WHEN c2.estrato_t0 = 'No Pobre' THEN 'Pobreza' ELSE 'Pobreza Extrema' END
                        ELSE 'Pobreza Extrema'
                    END AS est_t3,
                    ROUND(LEAST(125.0, GREATEST(0.0, (c2.inc_t3 / NULLIF(c2.inc_t0, 0)) * 100.0))::numeric, 1) AS rec_pct
                FROM calc2 c2
            )
            -- Insertar version 1 historica (Dia 45) en una muestra de ~20% para demostrar trazabilidad versionada
            INSERT INTO public.seguimiento_rsh2 (
                evento_id, hogar_id_rsh, edan_id, sin_linea_base_rsh,
                version_num, es_vigente, dias_post_evento, hito_seguimiento,
                cod_mun, ig6_cod_poblado, ig6_lugar_poblado,
                estrato_t0_inmutable, estrato_t1_post_choque, estrato_t3_rsh2,
                viv_cod_t1, viv_pct_t1, ing_cod_t1, ing_pct_t1, prod_cod_t1, prod_pct_t1, alim_cod_t1, alim_pct_t1,
                delta_cod, delta_pct, nivel_delta, vector_resiliencia_t0,
                ruta_asignada, costo_bruto_q, descuento_escudo_desembolsado_q, costo_neto_q,
                ingreso_t0_q, ingreso_t1_q, ingreso_t3_rsh2_q, indice_recuperacion_pct,
                estado_rsh2, fuente_medicion, observaciones_rsh2, institucion_autora, registrado_por
            )
            SELECT
                c3.evento_id, c3.hogar_id_rsh, c3.edan_id, c3.sin_linea_base_rsh,
                1, false, 45, 'DIA_45',
                c3.cod_mun, c3.ig6_cod_poblado, c3.ig6_lugar_poblado,
                c3.estrato_t0, c3.est_t1, c3.est_t1,
                c3.viv_cod, c3.viv_pct, c3.ing_cod, c3.ing_pct, c3.prod_cod, c3.prod_pct, c3.alim_cod, c3.alim_pct,
                c3.d_cod, c3.d_pct, c3.lvl_delta, c3.resil_t0,
                c3.ruta_cod, c3.bruto_q, c3.desc_eff, c3.neto_q,
                c3.inc_t0, c3.inc_t1, ROUND(((c3.inc_t1 + c3.inc_t3) / 2.0)::numeric, 2),
                ROUND(LEAST(100.0, GREATEST(0.0, (((c3.inc_t1 + c3.inc_t3) / 2.0) / NULLIF(c3.inc_t0, 0)) * 100.0))::numeric, 1),
                CASE WHEN c3.sin_linea_base_rsh THEN 'CANDIDATO_NUEVO_RSH' ELSE 'EN_RECUPERACION' END,
                'SEMILLA_DEMO', 'Corte longitudinal temprano Día 45 (versión histórica archivada)', 'MIDES', 'sistema.migracion'
            FROM calc3 c3
            WHERE c3.has_v1_hist;

            -- Insertar version vigente (v1 o v2 segun corresponda)
            WITH base_edan AS (
                SELECT
                    e.edan_id,
                    e.evento_id,
                    e.hogar_id_rsh,
                    e.sin_linea_base_rsh,
                    e.cod_mun,
                    e.ig6_cod_poblado,
                    e.ig6_lugar_poblado,
                    e.viv_cod,
                    e.viv_pct,
                    e.ing_cod,
                    e.ing_pct,
                    e.prod_cod,
                    e.prod_pct,
                    e.alim_cod,
                    e.alim_pct,
                    COALESCE(rh.pmt_clas, 'SIN_LINEA_BASE_RSH') AS estrato_t0,
                    COALESCE(rh.es_agricola_demo, e.es_agricola_edan) AS es_agri,
                    COALESCE(rh.ingreso_mensual_q_demo, 1250.00)::numeric(10,2) AS inc_t0,
                    COALESCE(rh.total_personas, e.personas_edan, 4) AS personas_tot,
                    COALESCE(rh.rai_vivienda_demo, 75.0) AS rai_t0,
                    COALESCE(rh.tiene_bono_social, 0) AS tiene_bono,
                    COALESCE(ce.monto_desembolsado_q, 0.00) AS esc_desemb,
                    COALESCE(ce.estado_lote, 'SIN_ESCUDO') AS esc_estado
                FROM public.edan_hogares_consolidados e
                LEFT JOIN public.rsh_hogares rh ON rh.hogar_id = e.hogar_id_rsh
                LEFT JOIN public.cobertura_escudo_hogares ce
                    ON ce.evento_id = e.evento_id AND ce.hogar_id = e.hogar_id_rsh
                WHERE e.evento_id = evt
                  AND e.metodo_correlacion <> 'AMBIGUO_REQUIERE_REVISION'
            ),
            calc AS (
                SELECT
                    b.*,
                    ROUND((
                        (
                            b.viv_pct * 0.30 +
                            b.ing_pct * 0.25 +
                            b.prod_pct * (CASE WHEN b.es_agri OR b.prod_pct > 0 THEN 0.25 ELSE 0.0 END) +
                            b.alim_pct * 0.20
                        ) / (0.30 + 0.25 + (CASE WHEN b.es_agri OR b.prod_pct > 0 THEN 0.25 ELSE 0.0 END) + 0.20)
                    )::numeric, 1) AS d_pct,
                    ROUND(LEAST(100.0, GREATEST(5.0,
                        (CASE b.estrato_t0 WHEN 'No Pobre' THEN 62.0 WHEN 'Pobreza' THEN 36.0 ELSE 16.0 END)
                        + ((100.0 - b.rai_t0) * 0.22)
                        + (CASE WHEN b.tiene_bono > 0 THEN 8.0 ELSE 0.0 END)
                        + (CASE WHEN b.esc_estado = 'DESEMBOLSADO' THEN 10.0 ELSE 0.0 END)
                    ))::numeric, 1) AS resil_t0,
                    CASE
                        WHEN b.viv_cod >= 3 AND (b.prod_cod >= 3 OR (b.es_agri AND b.prod_cod >= 2 AND b.ing_cod >= 3)) THEN 'RUTA_INTEGRAL_AB'
                        WHEN (b.prod_cod >= 3 AND b.viv_cod <= 2) OR (b.prod_cod >= 2 AND b.prod_pct > b.viv_pct) OR (b.viv_cod <= 1 AND b.es_agri AND (b.prod_cod >= 1 OR b.ing_cod >= 3)) THEN 'RUTA_B'
                        WHEN b.viv_cod >= 3 OR (b.viv_cod = 2 AND NOT (b.prod_cod = 0 AND b.alim_pct >= 75.0 AND b.alim_pct > b.viv_pct)) THEN 'RUTA_A'
                        ELSE 'RUTA_C'
                    END AS ruta_cod,
                    CASE WHEN b.esc_estado = 'DESEMBOLSADO' THEN b.esc_desemb ELSE 0.00 END AS desc_eff
                FROM base_edan b
            ),
            calc2 AS (
                SELECT
                    c.*,
                    CASE WHEN c.d_pct >= 70 THEN 3 WHEN c.d_pct >= 40 THEN 2 WHEN c.d_pct >= 15 THEN 1 ELSE 0 END AS d_cod,
                    CASE WHEN c.d_pct >= 75 THEN 'Crítica' WHEN c.d_pct >= 55 THEN 'Alta' WHEN c.d_pct >= 30 THEN 'Media' ELSE 'Baja' END AS lvl_delta,
                    rrc.monto_bruto_base_q AS bruto_q,
                    GREATEST(0.00, rrc.monto_bruto_base_q - c.desc_eff) AS neto_q,
                    ROUND((c.inc_t0 * GREATEST(0.10, 1.0 - (c.ing_pct / 100.0)))::numeric, 2) AS inc_t1,
                    ROUND((c.inc_t0 * (
                        CASE
                            WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 22 THEN 1.08
                            WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 58 THEN 0.98
                            WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 84 THEN 0.78
                            ELSE 0.52
                        END
                    ))::numeric, 2) AS inc_t3,
                    CASE
                        WHEN c.sin_linea_base_rsh THEN 'CANDIDATO_NUEVO_RSH'
                        WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 22 THEN 'SUPERADO_MEJOR_T0'
                        WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 58 THEN 'RECUPERADO_LINEA_BASE'
                        WHEN (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_rsh2')) % 100) < 84 THEN 'EN_RECUPERACION'
                        ELSE 'CRITICO_PERSISTENTE'
                    END AS est_rsh2,
                    90 + ((ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_d')) % 4) * 30) AS dias_v,
                    (ABS(hashtext(COALESCE(c.hogar_id_rsh, c.edan_id)::text || '_v')) % 5) = 0 AS has_v1_hist
                FROM calc c
                JOIN public.rutas_recuperacion_catalogo rrc ON rrc.ruta_cod = c.ruta_cod
            ),
            calc3 AS (
                SELECT
                    c2.*,
                    CASE
                        WHEN c2.sin_linea_base_rsh THEN 'Pobreza Extrema'
                        WHEN (c2.inc_t1 / GREATEST(1, c2.personas_tot)) < 280.0 OR c2.d_cod >= 3 OR c2.estrato_t0 = 'Pobreza Extrema' THEN 'Pobreza Extrema'
                        WHEN (c2.inc_t1 / GREATEST(1, c2.personas_tot)) < 520.0 OR c2.d_cod >= 2 OR c2.estrato_t0 = 'Pobreza' THEN 'Pobreza'
                        ELSE 'No Pobre'
                    END AS est_t1,
                    CASE
                        WHEN c2.est_rsh2 = 'SUPERADO_MEJOR_T0' THEN
                            CASE WHEN c2.estrato_t0 = 'Pobreza Extrema' THEN 'Pobreza' ELSE 'No Pobre' END
                        WHEN c2.est_rsh2 = 'RECUPERADO_LINEA_BASE' THEN
                            CASE WHEN c2.sin_linea_base_rsh THEN 'Pobreza' ELSE c2.estrato_t0 END
                        WHEN c2.est_rsh2 = 'EN_RECUPERACION' THEN
                            CASE WHEN c2.estrato_t0 = 'No Pobre' THEN 'Pobreza' ELSE 'Pobreza Extrema' END
                        ELSE 'Pobreza Extrema'
                    END AS est_t3,
                    ROUND(LEAST(125.0, GREATEST(0.0, (c2.inc_t3 / NULLIF(c2.inc_t0, 0)) * 100.0))::numeric, 1) AS rec_pct
                FROM calc2 c2
            )
            INSERT INTO public.seguimiento_rsh2 (
                evento_id, hogar_id_rsh, edan_id, sin_linea_base_rsh,
                version_num, es_vigente, dias_post_evento, hito_seguimiento,
                cod_mun, ig6_cod_poblado, ig6_lugar_poblado,
                estrato_t0_inmutable, estrato_t1_post_choque, estrato_t3_rsh2,
                viv_cod_t1, viv_pct_t1, ing_cod_t1, ing_pct_t1, prod_cod_t1, prod_pct_t1, alim_cod_t1, alim_pct_t1,
                delta_cod, delta_pct, nivel_delta, vector_resiliencia_t0,
                ruta_asignada, costo_bruto_q, descuento_escudo_desembolsado_q, costo_neto_q,
                ingreso_t0_q, ingreso_t1_q, ingreso_t3_rsh2_q, indice_recuperacion_pct,
                estado_rsh2, fuente_medicion, observaciones_rsh2, institucion_autora, registrado_por
            )
            SELECT
                c3.evento_id, c3.hogar_id_rsh, c3.edan_id, c3.sin_linea_base_rsh,
                CASE WHEN c3.has_v1_hist THEN 2 ELSE 1 END, true, c3.dias_v, 'DIA_' || c3.dias_v::text,
                c3.cod_mun, c3.ig6_cod_poblado, c3.ig6_lugar_poblado,
                c3.estrato_t0, c3.est_t1, c3.est_t3,
                c3.viv_cod, c3.viv_pct, c3.ing_cod, c3.ing_pct, c3.prod_cod, c3.prod_pct, c3.alim_cod, c3.alim_pct,
                c3.d_cod, c3.d_pct, c3.lvl_delta, c3.resil_t0,
                c3.ruta_cod, c3.bruto_q, c3.desc_eff, c3.neto_q,
                c3.inc_t0, c3.inc_t1, c3.inc_t3, c3.rec_pct,
                c3.est_rsh2, 'SEMILLA_DEMO',
                'Medición longitudinal RSH2 (0-180d) en tabla versionada separada; rsh_hogares/personas intactos.',
                'MIDES', 'sistema.migracion'
            FROM calc3 c3;
        END IF;
    END LOOP;
END
$$;

-- 6. Permisos minimos sin PII para merc_geoserver_ro
GRANT SELECT ON public.rutas_recuperacion_catalogo,
    public.parametros_delta_umbrales TO merc_geoserver_ro;
