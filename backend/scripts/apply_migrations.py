import json
import os
import bcrypt
import psycopg

DB_DSN = os.getenv("MERC_DB_DSN", "host=localhost port=5433 dbname=merc user=postgres password=12345")
SQL_DIR = os.path.join(os.path.dirname(__file__), "..", "sql")
SQL_PATH = os.path.join(SQL_DIR, "01_corte1_nucleo_radar.sql")
SQL_CORTE2_PATH = os.path.join(SQL_DIR, "02_corte2_brujula_p1.sql")
SQL_CORTE3_PATH = os.path.join(SQL_DIR, "03_corte3_escudo_p2.sql")
SQL_CORTE4_PATH = os.path.join(SQL_DIR, "04_corte4_delta_rsh2.sql")


def main():
    with open(SQL_PATH, "r", encoding="utf-8") as f:
        sql_script = f.read()
    with open(SQL_CORTE2_PATH, "r", encoding="utf-8") as f:
        sql_corte2 = f.read()
    with open(SQL_CORTE3_PATH, "r", encoding="utf-8") as f:
        sql_corte3 = f.read()
    with open(SQL_CORTE4_PATH, "r", encoding="utf-8") as f:
        sql_corte4 = f.read()

    with psycopg.connect(DB_DSN, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(sql_script)

            # Sembrar usuarios demo con hashes bcrypt reales (password demo: Merc2026!)
            pw_hash = bcrypt.hashpw(b"Merc2026!", bcrypt.gensalt()).decode("utf-8")
            demo_users = [
                ("vis.publico", "Visualizador Institucional", "visualizador", "CONRED", "NACIONAL", ["1607", "1909", "2211"], None, None),
                ("analista.mides", "Analista Técnico MIDES", "analista_tecnico", "MIDES", "NACIONAL", ["1607", "1909", "2211"], None, None),
                ("analista.conred", "Analista Técnico CONRED", "analista_tecnico", "CONRED", "NACIONAL", ["1607", "1909", "2211"], None, None),
                ("validador.mides", "Validador Nominal PII MIDES", "validador_pii", "MIDES", "NACIONAL", ["1607", "1909", "2211"], "admin.central", "dir.gobernanza.mides#TOKEN-8841"),
                ("admin.central", "Administrador Plataforma MERC", "admin", "MIDES", "NACIONAL", ["1607", "1909", "2211"], None, None),
            ]
            for u in demo_users:
                cur.execute("""
                    INSERT INTO public.usuarios_merc (
                        username, password_hash, nombre_mostrar, rol, institucion,
                        ambito_territorial, cod_muns_permitidos, firma1_admin, firma2_autorizador
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (username) DO UPDATE SET
                        nombre_mostrar = EXCLUDED.nombre_mostrar,
                        rol = EXCLUDED.rol,
                        institucion = EXCLUDED.institucion,
                        ambito_territorial = EXCLUDED.ambito_territorial,
                        cod_muns_permitidos = EXCLUDED.cod_muns_permitidos;
                """, (u[0], pw_hash, u[1], u[2], u[3], u[4], u[5], u[6], u[7]))

            # Sembrar snapshot inicial CORTE-RADAR-2026-11A si no existe
            cur.execute("SELECT 1 FROM public.cortes_radar WHERE corte_id = 'CORTE-RADAR-2026-11A';")
            if not cur.fetchone():
                weights = {"w_amenaza": 35, "w_pobreza": 30, "w_vivienda": 20, "w_cultivo": 15, "w_jefatura_femenina": 0, "w_discapacidad": 0, "cooc_factor": 1.15}
                cur.execute("""
                    WITH imp AS (
                        SELECT
                            rh.hogar_id,
                            rh.pmt_clas,
                            rh.total_personas,
                            rh.rai_vivienda_demo,
                            rh.es_agricola_demo,
                            rh.ha_cultivo_demo,
                            a.tipo_amenaza,
                            CASE a.nivel_severidad WHEN 'ALTA' THEN 3 WHEN 'MEDIA' THEN 2 ELSE 1 END AS sev_rank
                        FROM public.rsh_hogares rh
                        JOIN public.amenazas_escenarios a
                          ON rh.geom && a.geom_analisis AND ST_Intersects(rh.geom, a.geom_analisis)
                        WHERE rh.cod_mun IN ('1607', '1909', '2211')
                    ),
                    dedup AS (
                        SELECT
                            hogar_id, pmt_clas, total_personas, rai_vivienda_demo, es_agricola_demo, ha_cultivo_demo,
                            ARRAY_AGG(DISTINCT tipo_amenaza ORDER BY tipo_amenaza) AS amenazas,
                            CASE MAX(sev_rank) WHEN 3 THEN 'ALTA' WHEN 2 THEN 'MEDIA' ELSE 'BAJA' END AS sev
                        FROM imp
                        GROUP BY 1, 2, 3, 4, 5, 6
                    )
                    SELECT
                        hogar_id,
                        sev,
                        amenazas,
                        pmt_clas,
                        total_personas,
                        ROUND(LEAST(100.0,
                            (
                                ((CASE sev WHEN 'ALTA' THEN 95.0 WHEN 'MEDIA' THEN 65.0 ELSE 35.0 END) * 0.35 +
                                 (CASE pmt_clas WHEN 'Pobreza Extrema' THEN 96.0 WHEN 'Pobreza' THEN 68.0 ELSE 30.0 END) * 0.30 +
                                 rai_vivienda_demo * 0.20 +
                                 (CASE WHEN es_agricola_demo THEN LEAST(100.0, 45.0 + ha_cultivo_demo * 26.0) ELSE 0.0 END) * 0.15)
                                / (CASE WHEN es_agricola_demo THEN 1.0 ELSE 0.85 END)
                            ) * (CASE WHEN CARDINALITY(amenazas) >= 2 THEN 1.15 ELSE 1.0 END)
                        )::numeric, 2) AS lpav
                    FROM dedup;
                """)
                snap_rows = cur.fetchall()
                tot_pers = sum(r[4] for r in snap_rows)
                cur.execute("""
                    INSERT INTO public.cortes_radar (corte_id, evento_id, cod_muns, buffer_m, estrato_base, pesos_json, total_hogares, total_personas, creado_por)
                    VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s);
                """, ("CORTE-RADAR-2026-11A", "EVT-2026-POL-01", ["1607", "1909", "2211"], 0, "pmt_clas", json.dumps(weights), len(snap_rows), tot_pers, "analista.mides"))
                cur.executemany("""
                    INSERT INTO public.cortes_radar_hogares (corte_id, hogar_id, zona_exposicion, severidad_dominante, amenazas, estrato_t0, lpav_score)
                    VALUES ('CORTE-RADAR-2026-11A', %s, 'NUCLEO', %s, %s, %s, %s);
                """, [(r[0], r[1], r[2], r[3], r[5]) for r in snap_rows])

            # Sembrar evento inicial de auditoria si tabla esta vacia
            cur.execute("SELECT COUNT(*) FROM public.auditoria_eventos;")
            if cur.fetchone()[0] == 0:
                cur.execute("""
                    INSERT INTO public.auditoria_eventos (actor, rol, institucion, accion, detalle)
                    VALUES ('sistema.migracion', 'admin', 'MIDES', 'INICIALIZACION_CORTE1_MERC', 'Migracion idempotente Corte Vertical 1 aplicada sobre localhost:5433/merc (340 municipios, 329 lugares poblados, RBAC/APPEND-ONLY).');
                """)

            # Aplicar migracion Corte Vertical 2 (Fase 3 BRUJULA P1)
            cur.execute(sql_corte2)

            # Aplicar migracion Corte Vertical 3 (Fase 2 ESCUDO P2)
            cur.execute(sql_corte3)

            # Aplicar migracion Corte Vertical 4 (Fase 4 DELTA P2 + RSH2)
            cur.execute(sql_corte4)

        conn.commit()

    with psycopg.connect(DB_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            for tbl in [
                "territorio_municipios",
                "lugares_poblados_merc",
                "rsh_hogares",
                "cultivos_demo",
                "cortes_radar_hogares",
                "huellas_evento_real",
                "cobertura_escudo_hogares",
                "activaciones_escudo",
                "triggers_escudo_catalogo",
                "edan_hogares_consolidados",
                "rutas_recuperacion_catalogo",
                "seguimiento_rsh2",
            ]:
                cur.execute(f"ANALYZE public.{tbl};")
            cur.execute("SELECT COUNT(*) FROM public.territorio_municipios;")
            n_mun = cur.fetchone()[0]
            cur.execute("SELECT cod_mun, municipio FROM public.territorio_municipios WHERE cod_mun IN ('0206','0207') ORDER BY 1;")
            m02 = cur.fetchall()
            cur.execute("SELECT COUNT(*), COUNT(*) FILTER (WHERE es_voronoi_lt3) FROM public.lugares_poblados_merc;")
            n_pob = cur.fetchone()
            cur.execute("SELECT COUNT(*) FROM public.cultivos_demo;")
            n_cul = cur.fetchone()[0]
            cur.execute("SELECT total_hogares, total_personas FROM public.cortes_radar WHERE corte_id='CORTE-RADAR-2026-11A';")
            corte = cur.fetchone()
            cur.execute("SELECT COUNT(*), COUNT(*) FILTER (WHERE sin_linea_base_rsh), COUNT(*) FILTER (WHERE metodo_correlacion = 'AMBIGUO_REQUIERE_REVISION') FROM public.edan_hogares_consolidados WHERE evento_id='EVT-2026-POL-01';")
            edan_pol = cur.fetchone()
            cur.execute("SELECT COUNT(*) FROM public.huellas_evento_real;")
            huellas = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM public.triggers_escudo_catalogo;")
            trig_n = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM public.activaciones_escudo;")
            act_n = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM public.rutas_recuperacion_catalogo;")
            rutas_n = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*), COUNT(*) FILTER (WHERE es_vigente) FROM public.seguimiento_rsh2;")
            rsh2_n = cur.fetchone()
            print(f"MIGRATION OK -> municipios={n_mun} {m02} | poblados={n_pob} | cultivos_demo={n_cul} | snapshot={corte} | huellas={huellas} | edan_pol01={edan_pol} | triggers_escudo={trig_n} | activaciones_escudo={act_n} | rutas_recuperacion={rutas_n} | seguimiento_rsh2={rsh2_n}")


if __name__ == "__main__":
    main()
