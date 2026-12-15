-- ============================================================================
-- MERC V1.1 - Migracion Idempotente Corte Vertical 3 (Fase 2 ESCUDO P2)
-- Instancia unica: localhost:5433/merc | CRS: EPSG:32616 (UTM 16N)
-- ============================================================================

-- 1. Catalogo de Triggers Tecnicos Editables (INSIVUMEH / CONRED)
CREATE TABLE IF NOT EXISTS public.triggers_escudo_catalogo (
    tipo_amenaza VARCHAR PRIMARY KEY CHECK (tipo_amenaza IN ('ALL', 'SEQUIA', 'INUNDACION', 'DESLIZAMIENTO', 'SISMO')),
    nombre_escenario VARCHAR NOT NULL,
    fuente_oficial VARCHAR NOT NULL CHECK (fuente_oficial IN ('INSIVUMEH', 'CONRED', 'INSIVUMEH + CONRED')),
    regla_umbral TEXT NOT NULL,
    ventana_valor INTEGER NOT NULL CHECK (ventana_valor > 0),
    ventana_unidad VARCHAR NOT NULL CHECK (ventana_unidad IN ('horas', 'días')),
    umbral_lpav_min NUMERIC(5,2) NOT NULL DEFAULT 0.00 CHECK (umbral_lpav_min >= 0 AND umbral_lpav_min <= 100),
    actualizado_por VARCHAR NOT NULL DEFAULT 'sistema.migracion',
    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO public.triggers_escudo_catalogo (
    tipo_amenaza, nombre_escenario, fuente_oficial, regla_umbral, ventana_valor, ventana_unidad, umbral_lpav_min
) VALUES
    (
        'ALL',
        'Multi-Amenaza Convergente Polochic / Corredor Seco',
        'INSIVUMEH + CONRED',
        'Boletín Especial Conjunto: Lluvia acumulada >130 mm/24h o Crecida Río Polochic + Susceptibilidad Alta + LPA-V Convergente',
        48,
        'horas',
        0.00
    ),
    (
        'SEQUIA',
        'Sequía Agrícola Prolongada — Corredor Seco Comapa',
        'INSIVUMEH',
        'Índice Estandarizado de Precipitación SPI-3 <= -1.8 y déficit hídrico >40% + Canícula prolongada >=18 días consecutivos',
        15,
        'días',
        0.00
    ),
    (
        'INUNDACION',
        'Desborde e Inundación Subcuenca Polochic',
        'INSIVUMEH + CONRED',
        'Lluvia >140 mm/24h en cuenca alta + Nivel Hidrométrico Río Polochic/Teleman en Umbral Alerta Roja CONRED',
        48,
        'horas',
        0.00
    ),
    (
        'DESLIZAMIENTO',
        'Movimientos en Masa y Saturación de Laderas',
        'INSIVUMEH + CONRED',
        'Saturación de suelo >85% en laderas con pendiente >25% + Precipitación acumulada 72h >110 mm',
        36,
        'horas',
        0.00
    ),
    (
        'SISMO',
        'Réplicas o Enjambre Sísmico Estructural',
        'INSIVUMEH + CONRED',
        'Sismo cortical M >= 5.5 o enjambre sísmico local en falla Polochic-Motagua con intensidad Mercalli >= V',
        6,
        'horas',
        0.00
    )
ON CONFLICT (tipo_amenaza) DO NOTHING;

-- 2. Tabla de Activaciones Anticipatorias ESCUDO (convergencia, presupuesto, bloqueo NA, firmas, narrativa IA sin PII)
CREATE TABLE IF NOT EXISTS public.activaciones_escudo (
    activacion_id VARCHAR PRIMARY KEY,
    evento_id VARCHAR NOT NULL REFERENCES public.eventos_emergencia(evento_id) ON DELETE CASCADE,
    corte_radar_id VARCHAR,
    cod_muns TEXT[] NOT NULL,
    tipo_amenaza VARCHAR NOT NULL DEFAULT 'ALL',
    fuente_trigger VARCHAR NOT NULL DEFAULT 'INSIVUMEH + CONRED',
    regla_trigger TEXT NOT NULL,
    ventana_valor INTEGER NOT NULL DEFAULT 48 CHECK (ventana_valor > 0),
    ventana_unidad VARCHAR NOT NULL DEFAULT 'horas' CHECK (ventana_unidad IN ('horas', 'días')),
    umbral_lpav_min NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    modo_presupuesto VARCHAR NOT NULL DEFAULT 'TECHO_CUPOS_Q' CHECK (modo_presupuesto IN ('DEMANDA_TOTAL', 'TECHO_CUPOS_Q')),
    acumulable BOOLEAN NOT NULL DEFAULT true,
    techo_presupuesto_q NUMERIC(12,2) NOT NULL DEFAULT 0.00,
    cupo_mides INTEGER NOT NULL DEFAULT 2500,
    cupo_maga INTEGER NOT NULL DEFAULT 1800,
    cupo_conred INTEGER NOT NULL DEFAULT 2000,
    monto_mides_q NUMERIC(10,2) NOT NULL DEFAULT 800.00,
    monto_maga_q NUMERIC(10,2) NOT NULL DEFAULT 650.00,
    monto_conred_q NUMERIC(10,2) NOT NULL DEFAULT 450.00,
    pesos_eticos_json JSONB NOT NULL DEFAULT '{"peso_lpav":55,"peso_pobreza_extrema":15,"peso_ninez":12,"peso_jefatura_femenina":9,"peso_discapacidad":9}'::jsonb,
    estado_lote VARCHAR NOT NULL CHECK (estado_lote IN ('DESEMBOLSADO', 'EN_TRAMITE', 'CANCELADO_SIN_IMPACTO')),
    listado_bloqueado BOOLEAN NOT NULL DEFAULT false,
    folio_hash_bloqueo VARCHAR,
    bloqueado_por VARCHAR,
    bloqueado_en TIMESTAMPTZ,
    acta_firmas_json JSONB NOT NULL DEFAULT '{"firmante_mides":"Dirección de Asistencia Social · MIDES","firmante_maga":"VISAN / Respuesta Agropecuaria · MAGA","firmante_conred":"Dirección de Respuesta · SE-CONRED","observaciones_acta":""}'::jsonb,
    narrativa_ia_texto TEXT,
    resumen_financiero_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    institucion_autora VARCHAR NOT NULL DEFAULT 'MIDES',
    creado_por VARCHAR NOT NULL DEFAULT 'sistema.migracion',
    actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS activaciones_escudo_evento_uidx
    ON public.activaciones_escudo (evento_id);

-- 3. Ampliar trazabilidad por hogar en public.cobertura_escudo_hogares manteniendo compatibilidad con Corte 2 BRUJULA
ALTER TABLE public.cobertura_escudo_hogares
    ADD COLUMN IF NOT EXISTS programas_brecha TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    ADD COLUMN IF NOT EXISTS monto_brecha_q NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    ADD COLUMN IF NOT EXISTS puntaje_etico_escudo NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    ADD COLUMN IF NOT EXISTS criterios_eticos TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    ADD COLUMN IF NOT EXISTS orden_prioridad INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS listado_bloqueado BOOLEAN NOT NULL DEFAULT false;

-- 4. Sembrar activaciones oficiales correspondientes a ESC-2026-09 (POL-01) y ESC-2026-07 (CIC-03)
INSERT INTO public.activaciones_escudo (
    activacion_id, evento_id, corte_radar_id, cod_muns, tipo_amenaza, fuente_trigger, regla_trigger,
    ventana_valor, ventana_unidad, umbral_lpav_min, modo_presupuesto, acumulable, techo_presupuesto_q,
    cupo_mides, cupo_maga, cupo_conred, monto_mides_q, monto_maga_q, monto_conred_q,
    pesos_eticos_json, estado_lote, listado_bloqueado, folio_hash_bloqueo, bloqueado_por, bloqueado_en,
    acta_firmas_json, narrativa_ia_texto, resumen_financiero_json, institucion_autora, creado_por
) VALUES
    (
        'ESC-2026-09',
        'EVT-2026-POL-01',
        'CORTE-RADAR-2026-11A',
        ARRAY['1607', '1909', '2211'],
        'ALL',
        'INSIVUMEH + CONRED',
        'Lluvia >140 mm/24h + Crecida Río Polochic Alerta Roja + Convergencia LPA-V RADAR',
        48,
        'horas',
        0.00,
        'TECHO_CUPOS_Q',
        true,
        0.00,
        2500,
        1800,
        2000,
        800.00,
        650.00,
        450.00,
        '{"peso_lpav":55,"peso_pobreza_extrema":15,"peso_ninez":12,"peso_jefatura_femenina":9,"peso_discapacidad":9}'::jsonb,
        'DESEMBOLSADO',
        true,
        'SHA256-ESC202609-POL01-INMUTABLE',
        'admin.central',
        now(),
        '{"firmante_mides":"Dirección de Asistencia Social · MIDES","firmante_maga":"VISAN / Respuesta Agropecuaria · MAGA","firmante_conred":"Dirección de Respuesta · SE-CONRED","observaciones_acta":"Activación anticipatoria Polochic con Nómina Anticipatoria (NA) bloqueada y trazable hacia BRÚJULA."}'::jsonb,
        NULL,
        '{"demanda_total_q": 0, "cubierto_q": 0, "brecha_q": 0}'::jsonb,
        'MIDES',
        'analista.mides'
    ),
    (
        'ESC-2026-07',
        'EVT-2026-CIC-03',
        'CORTE-RADAR-2026-10B',
        ARRAY['1607', '1909'],
        'INUNDACION',
        'INSIVUMEH + CONRED',
        'Alerta Ciclónica Preventiva Caribe / Polochic (Disipada sin impacto territorial)',
        72,
        'horas',
        0.00,
        'TECHO_CUPOS_Q',
        true,
        0.00,
        2500,
        1800,
        2000,
        800.00,
        650.00,
        450.00,
        '{"peso_lpav":55,"peso_pobreza_extrema":15,"peso_ninez":12,"peso_jefatura_femenina":9,"peso_discapacidad":9}'::jsonb,
        'CANCELADO_SIN_IMPACTO',
        false,
        NULL,
        NULL,
        NULL,
        '{"firmante_mides":"Dirección de Asistencia Social · MIDES","firmante_maga":"VISAN / Respuesta Agropecuaria · MAGA","firmante_conred":"Dirección de Respuesta · SE-CONRED","observaciones_acta":"Evento cerrado administrativamente sin desembolso efectivo tras disipación del sistema ciclónico."}'::jsonb,
        NULL,
        '{"demanda_total_q": 0, "cubierto_q": 0, "brecha_q": 0}'::jsonb,
        'CONRED',
        'analista.conred'
    )
ON CONFLICT (activacion_id) DO NOTHING;

-- Poblar puntaje_etico_escudo, orden_prioridad y estado listado_bloqueado en cobertura_escudo_hogares semilla sin alterar montos existentes
WITH ranked AS (
    SELECT
        ce.cobertura_id,
        ROUND(LEAST(100.0,
            crh.lpav_score * 0.55 +
            (CASE rh.pmt_clas WHEN 'Pobreza Extrema' THEN 100.0 WHEN 'Pobreza' THEN 55.0 ELSE 10.0 END) * 0.15 +
            (CASE WHEN rh.hogar_sin_adulto_registrado OR rh.menores_hogar >= 3 THEN 100.0 WHEN rh.menores_hogar = 2 THEN 75.0 WHEN rh.menores_hogar = 1 THEN 50.0 ELSE 0.0 END) * 0.12 +
            (CASE WHEN rh.jefatura_femenina_demo > 0 THEN 100.0 ELSE 0.0 END) * 0.09 +
            (CASE WHEN rh.personas_discapacidad_demo > 0 THEN 100.0 ELSE 0.0 END) * 0.09
        )::numeric, 2) AS puntaje,
        ROW_NUMBER() OVER (ORDER BY crh.lpav_score DESC, ce.hogar_id ASC) AS rn
    FROM public.cobertura_escudo_hogares ce
    JOIN public.rsh_hogares rh ON rh.hogar_id = ce.hogar_id
    LEFT JOIN public.cortes_radar_hogares crh
        ON crh.corte_id = 'CORTE-RADAR-2026-11A' AND crh.hogar_id = ce.hogar_id
    WHERE ce.evento_id = 'EVT-2026-POL-01'
)
UPDATE public.cobertura_escudo_hogares ce
SET puntaje_etico_escudo = r.puntaje,
    orden_prioridad = r.rn,
    listado_bloqueado = true
FROM ranked r
WHERE ce.cobertura_id = r.cobertura_id
  AND ce.orden_prioridad = 0;
