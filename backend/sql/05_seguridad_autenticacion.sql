-- ============================================================================
-- MERC V1.1 - Migracion Idempotente 05: Modulo de Seguridad y Autenticacion
-- Endurece public.usuarios_merc y crea tabla de sesiones JWT revocables.
-- ============================================================================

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

ALTER TABLE public.usuarios_merc ADD COLUMN IF NOT EXISTS ultimo_login TIMESTAMPTZ;
ALTER TABLE public.usuarios_merc ADD COLUMN IF NOT EXISTS intentos_fallidos INTEGER NOT NULL DEFAULT 0;
ALTER TABLE public.usuarios_merc ADD COLUMN IF NOT EXISTS bloqueado_hasta TIMESTAMPTZ;
ALTER TABLE public.usuarios_merc ADD COLUMN IF NOT EXISTS actualizado_en TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE UNIQUE INDEX IF NOT EXISTS ux_usuarios_merc_username_lower
    ON public.usuarios_merc (LOWER(username));

CREATE TABLE IF NOT EXISTS public.sesiones_auth_merc (
    jti VARCHAR(64) PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES public.usuarios_merc(usuario_id) ON DELETE CASCADE,
    username VARCHAR NOT NULL,
    ip_origen VARCHAR(64) DEFAULT '127.0.0.1',
    creado_en TIMESTAMPTZ NOT NULL DEFAULT now(),
    expira_en TIMESTAMPTZ NOT NULL,
    revocada BOOLEAN NOT NULL DEFAULT false,
    revocada_en TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_sesiones_auth_merc_user_active
    ON public.sesiones_auth_merc (usuario_id, revocada, expira_en);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'merc_geoserver_ro') THEN
        REVOKE ALL ON public.sesiones_auth_merc FROM merc_geoserver_ro;
        REVOKE ALL ON public.usuarios_merc FROM merc_geoserver_ro;
    END IF;
END
$$;
