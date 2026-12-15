import argparse
import io
import json
import os
import sqlite3
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import openpyxl
import psycopg
import pymupdf
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app.config import DB_DSN
from app.main import app

client = TestClient(app)


def _auth_header(username: str, session_id: str) -> Dict[str, str]:
    r = client.post("/api/auth/demo-switch", json={"username": username})
    assert r.status_code == 200, f"Login failed for {username}: {r.text}"
    return {
        "Authorization": f"Bearer {r.json()['access_token']}",
        "X-MERC-Session-Id": session_id,
    }


def _cleanup_event_records(evento_id: str, extra_corte_ids: Optional[List[str]] = None) -> None:
    """Deletes synthetic test artifacts in topological order without touching auditoria_eventos."""
    with psycopg.connect(DB_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT corte_radar_id FROM public.eventos_emergencia WHERE evento_id = %s;", (evento_id,))
            row = cur.fetchone()
            corte_ids = set(extra_corte_ids or [])
            if row and row[0]:
                corte_ids.add(row[0])

            cur.execute(
                "SELECT corte_id FROM public.cortes_radar WHERE evento_id = %s;",
                (evento_id,),
            )
            for cr in cur.fetchall():
                if cr[0]:
                    corte_ids.add(cr[0])

            cur.execute(
                "SELECT lote_edan_id FROM public.edan_lotes_ingesta WHERE evento_id = %s;",
                (evento_id,),
            )
            lote_ids = [r[0] for r in cur.fetchall()]

            cur.execute("DELETE FROM public.seguimiento_rsh2 WHERE evento_id = %s;", (evento_id,))
            cur.execute(
                """
                DELETE FROM public.edan_integrantes_sin_rsh
                WHERE edan_id IN (
                    SELECT edan_id FROM public.edan_hogares_consolidados WHERE evento_id = %s
                );
                """,
                (evento_id,),
            )
            cur.execute("DELETE FROM public.edan_boletas_crudas WHERE evento_id = %s;", (evento_id,))
            cur.execute("DELETE FROM public.edan_hogares_consolidados WHERE evento_id = %s;", (evento_id,))
            cur.execute("DELETE FROM public.edan_lotes_ingesta WHERE evento_id = %s;", (evento_id,))
            cur.execute("DELETE FROM public.huellas_evento_real WHERE evento_id = %s;", (evento_id,))
            cur.execute("DELETE FROM public.cobertura_escudo_hogares WHERE evento_id = %s;", (evento_id,))
            cur.execute(
                "UPDATE public.eventos_emergencia SET corte_radar_id = NULL, activacion_escudo_id = NULL WHERE evento_id = %s;",
                (evento_id,),
            )
            cur.execute("DELETE FROM public.activaciones_escudo WHERE evento_id = %s;", (evento_id,))
            for cid in corte_ids:
                cur.execute("DELETE FROM public.cortes_radar_hogares WHERE corte_id = %s;", (cid,))
                cur.execute("DELETE FROM public.cortes_radar WHERE corte_id = %s;", (cid,))
            if lote_ids:
                cur.execute("DELETE FROM public.cuarentena_importacion WHERE lote_id = ANY(%s);", (lote_ids,))
            cur.execute(
                "DELETE FROM public.cuarentena_importacion WHERE entidad = 'RSH2' AND x_recibido = '999999999';"
            )
            cur.execute("DELETE FROM public.eventos_emergencia WHERE evento_id = %s;", (evento_id,))


def _verify_gpkg_bytes(content: bytes, expected_tables: List[str]) -> Dict[str, Any]:
    with tempfile.NamedTemporaryFile(suffix=".gpkg", delete=False) as tf:
        tf.write(content)
        gpkg_path = tf.name
    try:
        con = sqlite3.connect(gpkg_path)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()}
        content_tables = {r[0] for r in con.execute("SELECT table_name FROM gpkg_contents;").fetchall()}
        srs_ids = {r[0] for r in con.execute("SELECT DISTINCT srs_id FROM gpkg_contents;").fetchall()}
        styles_cnt = con.execute("SELECT COUNT(*) FROM layer_styles;").fetchone()[0] if "layer_styles" in tables else 0
        con.close()
        assert "gpkg_contents" in tables
        assert "layer_styles" in tables
        assert 32616 in srs_ids, f"Expected EPSG:32616 in srs_ids, got {srs_ids}"
        assert styles_cnt >= 1
        for tbl in expected_tables:
            assert tbl in content_tables, f"Missing table {tbl} in GPKG gpkg_contents: {content_tables}"
        return {
            "tables": sorted(content_tables),
            "srs_ids": sorted(srs_ids),
            "layer_styles_count": int(styles_cnt),
            "bytes": len(content),
        }
    finally:
        if os.path.exists(gpkg_path):
            os.remove(gpkg_path)


def _select_partial_footprint(corte_id: str, cod_mun: str, center_x: float, center_y: float) -> Dict[str, Any]:
    """Selects an EPSG:32616 square footprint around (center_x, center_y) covering a strict subset of RADAR snapshot."""
    with psycopg.connect(DB_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*)::int FROM public.cortes_radar_hogares WHERE corte_id = %s;",
                (corte_id,),
            )
            total_radar = cur.fetchone()[0]

            for half_side in (900.0, 1400.0, 2200.0, 3200.0, 650.0, 450.0):
                minx, maxx = center_x - half_side, center_x + half_side
                miny, maxy = center_y - half_side, center_y + half_side
                cur.execute(
                    """
                    SELECT COUNT(*)::int
                    FROM public.cortes_radar_hogares crh
                    JOIN public.rsh_hogares rh ON rh.hogar_id = crh.hogar_id
                    WHERE crh.corte_id = %s
                      AND rh.cod_mun = %s
                      AND ST_Intersects(rh.geom, ST_MakeEnvelope(%s, %s, %s, %s, 32616));
                    """,
                    (corte_id, cod_mun, minx, miny, maxx, maxy),
                )
                cnt = cur.fetchone()[0]
                if 10 <= cnt <= max(15, total_radar - 50):
                    return {
                        "half_side_m": half_side,
                        "minx": round(minx, 2),
                        "miny": round(miny, 2),
                        "maxx": round(maxx, 2),
                        "maxy": round(maxy, 2),
                        "captured_radar_hogares": cnt,
                        "coords": [
                            [minx, miny],
                            [maxx, miny],
                            [maxx, maxy],
                            [minx, maxy],
                            [minx, miny],
                        ],
                    }
    raise RuntimeError(f"Could not find partial footprint around ({center_x}, {center_y}) for corte {corte_id}")


def run_multihazard_4phases_audit(
    cod_mun: str = "2211",
    telemetry_out_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Executes an isolated E2E audit across Phases 1..4 (RADAR -> ESCUDO -> BRUJULA -> DELTA + RSH2) and cleans up."""
    t0 = time.perf_counter()
    evento_id = f"EVT-TEST-{cod_mun}-E2E"
    session_id = f"e2e-audit-{cod_mun}"
    corte_ids_created: List[str] = []

    with psycopg.connect(DB_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT municipio, departamento FROM public.territorio_municipios WHERE cod_mun = %s;", (cod_mun,))
            mun_row = cur.fetchone()
            assert mun_row is not None, f"Municipio {cod_mun} not found in public.territorio_municipios"
            municipio_nombre, depto_nombre = mun_row

            cur.execute("SELECT COUNT(*)::int FROM public.rsh_hogares;")
            rsh_hog_total_before = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*)::int FROM public.rsh_hogares WHERE cod_mun = %s;", (cod_mun,))
            rsh_hog_mun_before = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*)::int FROM public.rsh_personas;")
            rsh_per_total_before = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*)::int FROM public.rsh_personas WHERE cod_mun = %s;", (cod_mun,))
            rsh_per_mun_before = cur.fetchone()[0]

    # Pre-clean if a previous run crashed
    _cleanup_event_records(evento_id)

    telemetry: Dict[str, Any] = {
        "meta": {
            "evento_id": evento_id,
            "cod_mun": cod_mun,
            "municipio": municipio_nombre,
            "departamento": depto_nombre,
            "executed_at_utc": datetime.now(timezone.utc).isoformat(),
            "baseline_rsh": {
                "rsh_hogares_total": rsh_hog_total_before,
                "rsh_hogares_mun": rsh_hog_mun_before,
                "rsh_personas_total": rsh_per_total_before,
                "rsh_personas_mun": rsh_per_mun_before,
            },
        },
        "checks": [],
    }

    def record_check(phase: str, name: str, passed: bool, detail: str) -> None:
        telemetry["checks"].append({"phase": phase, "name": name, "status": "PASS" if passed else "FAIL", "detail": detail})
        assert passed, f"[{phase}] {name} FAILED: {detail}"

    try:
        # Create isolated event in DB
        with psycopg.connect(DB_DSN, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO public.eventos_emergencia (
                        evento_id, nombre, flujo, estado, corte_radar_id, padron_version_id, activacion_escudo_id, tiene_edan
                    ) VALUES (
                        %s, %s, 'COMPLETO', 'MONITOREO_RADAR', NULL, 'RSH-MIDES-2026-Q4', NULL, false
                    );
                    """,
                    (evento_id, f"Auditoría E2E Multiamenaza {municipio_nombre} ({cod_mun})"),
                )

        hdr_ana = _auth_header("analista.mides", session_id)
        hdr_vis = _auth_header("vis.publico", session_id)
        hdr_val = _auth_header("validador.mides", session_id)
        hdr_adm = _auth_header("admin.central", session_id)

        # =====================================================================
        # FASE 1: RADAR (P1)
        # =====================================================================
        radar_req = {
            "cod_muns": [cod_mun],
            "evento_id": evento_id,
            "buffer_m": 1000.0,
            "hazard_filter": "ALL",
            "stratum_basis": "pmt_clas",
            "page": 1,
            "page_size": 15,
        }
        r_rad = client.post("/api/radar/analyze", headers=hdr_ana, json=radar_req)
        assert r_rad.status_code == 200, r_rad.text
        d_rad = r_rad.json()
        rk = d_rad["kpis"]
        part = d_rad["exclusive_hazard_partition"]

        part_hog_sum = sum(p["hogares"] for p in part)
        part_per_sum = sum(p["personas"] for p in part)
        hazards_present = {p["id"] for p in part if p["bruto_hogares"] > 0}

        record_check(
            "FASE 1 RADAR",
            "Cobertura multiamenaza y traslape (>=2 amenazas)",
            {"SOLO_DESLIZ", "SOLO_INUND", "SOLO_SEQUIA", "TRASLAPE_MULTI"}.issubset(hazards_present)
            and rk["traslape_hogares"] > 0,
            f"Amenazas={sorted(hazards_present)}, traslape={rk['traslape_hogares']} hog / {rk['traslape_personas']} pers",
        )
        record_check(
            "FASE 1 RADAR",
            "Cuadratura excluyente 100% (hogares y personas)",
            part_hog_sum == rk["hogares_unicos"] and part_per_sum == rk["personas_unicas"],
            f"Suma partición={part_hog_sum} hog / {part_per_sum} pers == KPI={rk['hogares_unicos']} hog / {rk['personas_unicas']} pers",
        )

        # Fichas zona & Mi Comunidad
        r_fz = client.get(f"/api/radar/fichas-zona?cod_muns={cod_mun}", headers=hdr_ana)
        assert r_fz.status_code == 200, r_fz.text
        d_fz = r_fz.json()
        assert len(d_fz["fichas_zona"]) >= 3
        assert d_fz["ficha_especial_traslape"]["hogares_traslape"] > 0

        top_pob = d_rad["poblados_drilldown"][0]
        r_mc = client.get(
            f"/api/radar/mi-comunidad/{cod_mun}/{top_pob['ig6_cod_poblado']}?buffer_m=1000&hazard_filter=ALL",
            headers=hdr_ana,
        )
        assert r_mc.status_code == 200, r_mc.text
        d_mc = r_mc.json()

        # RBAC Map layers
        r_rmap_vis = client.get(f"/api/radar/map-layers?cod_muns={cod_mun}&buffer_m=1000", headers=hdr_vis)
        r_rmap_ana = client.get(f"/api/radar/map-layers?cod_muns={cod_mun}&buffer_m=1000", headers=hdr_ana)
        assert r_rmap_vis.status_code == 200 and r_rmap_ana.status_code == 200
        record_check(
            "FASE 1 RADAR",
            "RBAC cartográfico oculta POINT vivienda a visualizador",
            r_rmap_vis.json()["rbac_points_hidden"] is True
            and len(r_rmap_vis.json()["hogares_points"]["features"]) == 0
            and r_rmap_ana.json()["rbac_points_hidden"] is False
            and len(r_rmap_ana.json()["hogares_points"]["features"]) > 0,
            f"visualizador_pts={len(r_rmap_vis.json()['hogares_points']['features'])}, analista_pts={len(r_rmap_ana.json()['hogares_points']['features'])}",
        )

        # Freeze immutable snapshot
        r_frz = client.post(
            "/api/radar/snapshots/freeze",
            headers=hdr_ana,
            json={"evento_id": evento_id, "cod_muns": [cod_mun], "buffer_m": 1000.0, "hazard_filter": "ALL", "stratum_basis": "pmt_clas"},
        )
        assert r_frz.status_code == 200, r_frz.text
        frz = r_frz.json()
        corte_id = frz["corte_id"]
        corte_ids_created.append(corte_id)
        with psycopg.connect(DB_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*)::int FROM public.cortes_radar_hogares WHERE corte_id = %s;", (corte_id,))
                snap_db_cnt = cur.fetchone()[0]
                cur.execute("SELECT corte_radar_id FROM public.eventos_emergencia WHERE evento_id = %s;", (evento_id,))
                evt_corte_db = cur.fetchone()[0]

        record_check(
            "FASE 1 RADAR",
            "Snapshot inmutable congelado en cortes_radar_hogares",
            frz["total_hogares"] == rk["hogares_unicos"] == snap_db_cnt
            and frz["total_personas"] == rk["personas_unicas"]
            and evt_corte_db == corte_id,
            f"corte_id={corte_id}, hogares={snap_db_cnt}, personas={frz['total_personas']}",
        )

        # RADAR exports (5 formats + Boleta Pre-Cargada + RBAC)
        r_rbol = client.post(
            "/api/radar/export/boleta-edan-xlsx",
            headers=hdr_ana,
            json={"analysis": radar_req, "corte_id": corte_id},
        )
        assert r_rbol.status_code == 200
        wb_bol = openpyxl.load_workbook(io.BytesIO(r_rbol.content))
        ws_bol = wb_bol.active
        assert ws_bol.max_row >= 10

        r_rvis_blk = client.post("/api/radar/export/csv", headers=hdr_vis, json={"analysis": radar_req, "corte_id": corte_id})
        r_rvis_bol = client.post("/api/radar/export/boleta-edan-xlsx", headers=hdr_vis, json={"analysis": radar_req, "corte_id": corte_id})
        r_rvis_pdf = client.post("/api/radar/export/pdf", headers=hdr_vis, json={"analysis": radar_req, "corte_id": corte_id})
        assert r_rvis_blk.status_code == 403 and r_rvis_bol.status_code == 403 and r_rvis_pdf.status_code == 200

        r_rpdf = client.post("/api/radar/export/pdf", headers=hdr_ana, json={"analysis": radar_req, "corte_id": corte_id})
        r_rjpg = client.post("/api/radar/export/jpg", headers=hdr_ana, json={"analysis": radar_req, "corte_id": corte_id})
        r_rxlsx = client.post("/api/radar/export/xlsx", headers=hdr_ana, json={"analysis": radar_req, "corte_id": corte_id})
        r_rcsv = client.post(
            "/api/radar/export/csv",
            headers=hdr_ana,
            json={"analysis": radar_req, "corte_id": corte_id, "sanitize_test_payload": "=SUM(1+1)"},
        )
        r_rgpkg = client.post("/api/radar/export/gpkg", headers=hdr_ana, json={"analysis": radar_req, "corte_id": corte_id})
        assert r_rpdf.status_code == 200 and r_rpdf.content.startswith(b"%PDF")
        assert r_rjpg.status_code == 200 and r_rjpg.content[:2] == b"\xff\xd8"
        assert r_rxlsx.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r_rxlsx.content)) as zf:
            assert "xl/workbook.xml" in zf.namelist()
        assert r_rcsv.status_code == 200 and "'=SUM(1+1)" in r_rcsv.content.decode("utf-8-sig")
        rad_gpkg_info = _verify_gpkg_bytes(r_rgpkg.content, ["rsh_hogares_lpav", "albergues_semaforo", "amenazas_zonas"])

        record_check(
            "FASE 1 RADAR",
            "Exportaciones 5 formatos + Boleta EDAN + RBAC",
            True,
            f"PDF({len(r_rpdf.content)}B), JPG({len(r_rjpg.content)}B), XLSX({len(r_rxlsx.content)}B), CSV sanitizado, GPKG EPSG:32616({rad_gpkg_info['layer_styles_count']} estilos), Boleta({ws_bol.max_row} filas)",
        )

        telemetry["fase1_radar"] = {
            "corte_id": corte_id,
            "kpis": rk,
            "exclusive_hazard_partition": part,
            "severity_breakdown": d_rad["severity_breakdown"],
            "shelters_resumen": d_rad["shelters_and_routing"]["resumen"],
            "routing_sample": d_rad["shelters_and_routing"]["rutas_multimodales"][:5],
            "fichas_zona_count": len(d_fz["fichas_zona"]),
            "ficha_especial_traslape": d_fz["ficha_especial_traslape"],
            "mi_comunidad_top": {
                "ig6_cod_poblado": top_pob["ig6_cod_poblado"],
                "ig6_lugar_poblado": top_pob["ig6_lugar_poblado"],
                "hogares": d_mc["kpis"]["hogares_unicos"],
                "personas": d_mc["kpis"]["personas_unicas"],
                "ruta_evacuacion": d_mc.get("ruta_evacuacion"),
            },
            "boleta_precargada_rows": ws_bol.max_row - 1,
            "gpkg": rad_gpkg_info,
        }

        # =====================================================================
        # FASE 2: ESCUDO (P2)
        # =====================================================================
        escudo_req = {
            "cod_muns": [cod_mun],
            "evento_id": evento_id,
            "corte_id": corte_id,
            "buffer_m": 1000.0,
            "hazard_filter": "ALL",
            "stratum_basis": "pmt_clas",
            "modo_presupuesto": "TECHO_CUPOS_Q",
            "acumulable": True,
            "techo_presupuesto_q": 250000.0,
            "cupo_mides": 150,
            "cupo_maga": 100,
            "cupo_conred": 100,
            "page": 1,
            "page_size": 15,
        }
        r_esc = client.post("/api/escudo/analyze", headers=hdr_ana, json=escudo_req)
        assert r_esc.status_code == 200, r_esc.text
        d_esc = r_esc.json()
        ek_mir = d_esc["mirror_radar"]["kpis"]
        fin = d_esc["asignacion_resumen"]

        record_check(
            "FASE 2 ESCUDO",
            "Espejo exacto RADAR == ESCUDO y herencia de snapshot",
            ek_mir["hogares_unicos"] == rk["hogares_unicos"]
            and ek_mir["personas_unicas"] == rk["personas_unicas"]
            and ek_mir["cultivos_ha"] == rk["cultivos_ha"]
            and ek_mir["cultivos_mz"] == rk["cultivos_mz"]
            and d_esc["trigger_convergente"]["hogares_con_lpav_congelada"] == rk["hogares_unicos"],
            f"Mirror={ek_mir['hogares_unicos']} hog / {ek_mir['personas_unicas']} pers, congelados={d_esc['trigger_convergente']['hogares_con_lpav_congelada']}",
        )

        eth_scores = [row["puntaje_etico_escudo"] for row in d_esc["na_page"]["rows"]]
        record_check(
            "FASE 2 ESCUDO",
            "Prelación ética, acumulación multiprograma y cuadratura techo/brecha",
            eth_scores == sorted(eth_scores, reverse=True)
            and fin["hogares_multiprograma_2omas"] > 0
            and fin["cubierto_q"] <= 250000.0
            and fin["brecha_financiera_q"] > 0
            and abs((fin["cubierto_q"] + fin["brecha_financiera_q"]) - fin["demanda_total_q"]) < 0.05,
            f"Demanda=Q{fin['demanda_total_q']:,.2f}, Cubierto=Q{fin['cubierto_q']:,.2f}, Brecha=Q{fin['brecha_financiera_q']:,.2f}, Multiprograma={fin['hogares_multiprograma_2omas']}",
        )

        # Batch lifecycle: EN_TRAMITE -> DESEMBOLSADO + LOCK SHA256
        r_b1 = client.post(
            "/api/escudo/batch-state",
            headers=hdr_ana,
            json={"analysis": escudo_req, "estado_lote": "EN_TRAMITE", "bloquear_listado": False},
        )
        assert r_b1.status_code == 200, r_b1.text
        assert r_b1.json()["monto_desembolsado_q"] == 0.0

        r_b2 = client.post(
            "/api/escudo/batch-state",
            headers=hdr_ana,
            json={"analysis": escudo_req, "estado_lote": "DESEMBOLSADO", "bloquear_listado": True},
        )
        assert r_b2.status_code == 200, r_b2.text
        d_b2 = r_b2.json()
        r_b_conflict = client.post(
            "/api/escudo/batch-state",
            headers=hdr_ana,
            json={"analysis": escudo_req, "estado_lote": "EN_TRAMITE", "bloquear_listado": False},
        )
        r_un_forbid = client.post(
            "/api/escudo/unlock-listado",
            headers=hdr_ana,
            json={"evento_id": evento_id, "motivo": "Prueba bloqueo analista"},
        )
        record_check(
            "FASE 2 ESCUDO",
            "Bloqueo SHA256 al desembolsar (409 mutación / 403 unlock analista)",
            d_b2["listado_bloqueado"] is True
            and d_b2["folio_hash_bloqueo"].startswith("SHA256-")
            and d_b2["monto_desembolsado_q"] > 0
            and r_b_conflict.status_code == 409
            and r_un_forbid.status_code == 403,
            f"Folio={d_b2['folio_hash_bloqueo']}, Desembolsado=Q{d_b2['monto_desembolsado_q']:,.2f}",
        )

        # Ollama Health & Zero-PII interpretation
        r_oh = client.get("/api/escudo/ollama-health", headers=hdr_ana)
        assert r_oh.status_code == 200
        d_oh = r_oh.json()
        assert d_oh["online"] is True and d_oh["model_available"] is True, d_oh

        r_oi = client.post(
            "/api/escudo/ollama-interpret",
            headers=hdr_ana,
            json={"analysis": escudo_req, "persist_in_activation": True},
        )
        assert r_oi.status_code == 200, r_oi.text
        d_oi = r_oi.json()
        record_check(
            "FASE 2 ESCUDO",
            "Conector IA Ollama local Zero-PII operativo",
            d_oi["zero_pii_verified"] is True and len(d_oi["narrativa_ia_texto"]) > 25,
            f"Modelo={d_oh.get('model')}, latencia_health={d_oh.get('latency_ms')}ms, chars={len(d_oi['narrativa_ia_texto'])}",
        )

        # ESCUDO exports (5 formats + RBAC)
        r_evis_csv = client.post("/api/escudo/export/csv", headers=hdr_vis, json={"analysis": escudo_req, "output_kind": "NOMINA_ANTICIPATORIA_NA"})
        r_evis_pdf = client.post("/api/escudo/export/pdf", headers=hdr_vis, json={"analysis": escudo_req, "output_kind": "BOLETIN_ACTA_MERC_PSA"})
        assert r_evis_csv.status_code == 403 and r_evis_pdf.status_code == 200

        r_epdf = client.post("/api/escudo/export/pdf", headers=hdr_ana, json={"analysis": escudo_req, "output_kind": "NOMINA_ANTICIPATORIA_NA"})
        r_ejpg = client.post("/api/escudo/export/jpg", headers=hdr_ana, json={"analysis": escudo_req, "output_kind": "NOMINA_ANTICIPATORIA_NA"})
        r_exlsx = client.post("/api/escudo/export/xlsx", headers=hdr_ana, json={"analysis": escudo_req, "output_kind": "NOMINA_ANTICIPATORIA_NA"})
        r_ecsv = client.post(
            "/api/escudo/export/csv",
            headers=hdr_ana,
            json={"analysis": escudo_req, "output_kind": "NOMINA_ANTICIPATORIA_NA", "sanitize_test_payload": "=CMD|' /C calc'!A0"},
        )
        r_egpkg = client.post("/api/escudo/export/gpkg", headers=hdr_ana, json={"analysis": escudo_req, "output_kind": "NOMINA_ANTICIPATORIA_NA"})
        assert r_epdf.status_code == 200 and r_epdf.content.startswith(b"%PDF")
        assert r_ejpg.status_code == 200 and r_ejpg.content[:2] == b"\xff\xd8"
        assert r_exlsx.status_code == 200
        assert r_ecsv.status_code == 200 and "'=CMD|" in r_ecsv.content.decode("utf-8")
        esc_gpkg_info = _verify_gpkg_bytes(r_egpkg.content, ["nomina_anticipatoria_na_hogares", "comunidades_espejo_radar"])

        record_check(
            "FASE 2 ESCUDO",
            "Exportaciones 5 formatos + RBAC boletín/nómina",
            True,
            f"PDF({len(r_epdf.content)}B), JPG({len(r_ejpg.content)}B), XLSX({len(r_exlsx.content)}B), CSV sanitizado, GPKG EPSG:32616",
        )

        # Select Witness Household (DESEMBOLSADO, >=3 members, >=1 minor, agricultural preferred) & Control Household (SIN_CUPO_BRECHA)
        with psycopg.connect(DB_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT rh.hogar_id, rh.cod_mun, rh.ig6_cod_poblado, rh.ig6_lugar_poblado,
                           rh.pmt_clas, rh.total_personas, rh.menores_hogar, rh.es_agricola_demo,
                           rh.ingreso_mensual_q_demo, ST_X(rh.geom) AS ux, ST_Y(rh.geom) AS uy,
                           ce.programas_asignados, ce.monto_desembolsado_q, crh.lpav_score, crh.amenazas
                    FROM public.cobertura_escudo_hogares ce
                    JOIN public.rsh_hogares rh ON rh.hogar_id = ce.hogar_id
                    JOIN public.cortes_radar_hogares crh ON crh.corte_id = %s AND crh.hogar_id = ce.hogar_id
                    WHERE ce.evento_id = %s
                      AND rh.cod_mun = %s
                      AND ce.estado_lote = 'DESEMBOLSADO'
                      AND ce.monto_desembolsado_q > 0
                      AND rh.total_personas >= 3
                      AND rh.menores_hogar >= 1
                    ORDER BY rh.es_agricola_demo DESC, ce.monto_desembolsado_q DESC, rh.hogar_id ASC
                    LIMIT 1;
                    """,
                    (corte_id, evento_id, cod_mun),
                )
                w_row = cur.fetchone()
                assert w_row is not None, "No witness household found in DESEMBOLSADO state"
                witness_hid = int(w_row[0])
                witness = {
                    "hogar_id": witness_hid,
                    "cod_mun": w_row[1],
                    "ig6_cod_poblado": w_row[2],
                    "ig6_lugar_poblado": w_row[3],
                    "pmt_clas": w_row[4],
                    "total_personas": int(w_row[5]),
                    "menores_hogar": int(w_row[6]),
                    "es_agricola_demo": bool(w_row[7]),
                    "ingreso_t0_q": float(w_row[8]),
                    "utm_x": float(w_row[9]),
                    "utm_y": float(w_row[10]),
                    "escudo_programas": list(w_row[11]),
                    "escudo_desembolsado_q": float(w_row[12]),
                    "lpav_congelado": float(w_row[13]),
                    "amenazas_radar": list(w_row[14]),
                }
                cur.execute(
                    "SELECT id, personas_id FROM public.rsh_personas WHERE hogar_id = %s ORDER BY id ASC LIMIT 3;",
                    (witness_hid,),
                )
                witness_members = cur.fetchall()
                assert len(witness_members) >= 2

                # Control household: in RADAR snapshot, SIN_CUPO_BRECHA (0 disbursed), outside witness immediate pair
                cur.execute(
                    """
                    SELECT rh.hogar_id, rh.ig6_lugar_poblado, ST_X(rh.geom), ST_Y(rh.geom),
                           ce.estado_lote, ce.monto_total_q, ce.monto_desembolsado_q
                    FROM public.cobertura_escudo_hogares ce
                    JOIN public.rsh_hogares rh ON rh.hogar_id = ce.hogar_id
                    WHERE ce.evento_id = %s
                      AND rh.cod_mun = %s
                      AND ce.estado_lote = 'SIN_CUPO_BRECHA'
                      AND ce.monto_desembolsado_q = 0
                      AND rh.hogar_id <> %s
                    ORDER BY rh.hogar_id ASC
                    LIMIT 1;
                    """,
                    (evento_id, cod_mun, witness_hid),
                )
                c_row = cur.fetchone()
                assert c_row is not None, "No control household (SIN_CUPO_BRECHA) found"
                control_hid = int(c_row[0])
                control = {
                    "hogar_id": control_hid,
                    "ig6_lugar_poblado": c_row[1],
                    "utm_x": float(c_row[2]),
                    "utm_y": float(c_row[3]),
                    "estado_lote": c_row[4],
                    "monto_desembolsado_q": float(c_row[6]),
                }
                cur.execute("SELECT id, personas_id FROM public.rsh_personas WHERE hogar_id = %s ORDER BY id ASC LIMIT 1;", (control_hid,))
                control_member = cur.fetchone()

        telemetry["fase2_escudo"] = {
            "activacion_id": d_b2["activacion_id"],
            "folio_hash_bloqueo": d_b2["folio_hash_bloqueo"],
            "trigger_convergente": d_esc["trigger_convergente"],
            "asignacion_resumen": fin,
            "programas_breakdown": d_esc["programas_breakdown"],
            "ollama": {
                "model": d_oh.get("model"),
                "health_latency_ms": d_oh.get("latency_ms"),
                "zero_pii_verified": d_oi["zero_pii_verified"],
                "narrativa_preview": d_oi["narrativa_ia_texto"][:260],
            },
            "gpkg": esc_gpkg_info,
        }

        # =====================================================================
        # FASE 3: BRÚJULA (P1)
        # =====================================================================
        fp_info = _select_partial_footprint(corte_id, cod_mun, witness["utm_x"], witness["utm_y"])
        r_fp = client.post(
            "/api/brujula/footprint/drawn",
            headers=hdr_ana,
            json={
                "evento_id": evento_id,
                "nombre": f"Huella Real Verificada {municipio_nombre}",
                "modo_dibujo": "poly_reg",
                "tipo_amenaza": "INUNDACION",
                "nivel_severidad": "ALTA",
                "buffer_m": 0.0,
                "coordinates": fp_info["coords"],
                "coord_srid": 32616,
            },
        )
        assert r_fp.status_code == 200, r_fp.text

        # Query dynamic households for EDAN batch (all 4 quadrants + 4 routes + cascade + <25m ambiguous + SIN_LINEA_BASE_RSH)
        used_hids = {witness_hid, control_hid}
        with psycopg.connect(DB_DSN) as conn:
            with conn.cursor() as cur:
                # 2 agricultural & non-agricultural households inside footprint & RADAR snapshot for Route B and Route C
                cur.execute(
                    """
                    SELECT rh.hogar_id, rh.ig6_lugar_poblado, ST_X(rh.geom), ST_Y(rh.geom), rh.es_agricola_demo
                    FROM public.cortes_radar_hogares crh
                    JOIN public.rsh_hogares rh ON rh.hogar_id = crh.hogar_id
                    WHERE crh.corte_id = %s
                      AND rh.cod_mun = %s
                      AND rh.hogar_id <> ALL(%s)
                      AND ST_Intersects(rh.geom, ST_MakeEnvelope(%s, %s, %s, %s, 32616))
                    ORDER BY rh.es_agricola_demo DESC, rh.hogar_id ASC
                    LIMIT 15;
                    """,
                    (corte_id, cod_mun, list(used_hids), fp_info["minx"], fp_info["miny"], fp_info["maxx"], fp_info["maxy"]),
                )
                in_fp_rows = cur.fetchall()
                assert len(in_fp_rows) >= 2
                route_b_row = in_fp_rows[0]
                route_c_row = in_fp_rows[-1]
                used_hids.update({int(route_b_row[0]), int(route_c_row[0])})

                # 2 households in cod_mun OUTSIDE RADAR snapshot (Q2 NUEVO_NO_PREVISTO):
                # 1st for O(1) hogar_id match, 2nd isolated (>30m from neighbors) for CASCADA_CUI_FUZZY_1A1
                cur.execute(
                    """
                    SELECT rh.hogar_id, rh.ig6_lugar_poblado, rh.titular_cui_anon, rh.titular_nombre,
                           ST_X(rh.geom) AS ux, ST_Y(rh.geom) AS uy
                    FROM public.rsh_hogares rh
                    WHERE rh.cod_mun = %s
                      AND rh.hogar_id <> ALL(%s)
                      AND NOT EXISTS (
                          SELECT 1 FROM public.cortes_radar_hogares crh
                          WHERE crh.corte_id = %s AND crh.hogar_id = rh.hogar_id
                      )
                      AND rh.titular_cui_anon NOT IN ('****MENOR****', 'RESERVADO')
                      AND NOT EXISTS (
                          SELECT 1 FROM public.rsh_hogares h2
                          WHERE h2.hogar_id <> rh.hogar_id AND ST_DWithin(rh.geom, h2.geom, 30.0)
                      )
                    ORDER BY rh.hogar_id ASC
                    LIMIT 2;
                    """,
                    (cod_mun, list(used_hids), corte_id),
                )
                out_radar_rows = cur.fetchall()
                assert len(out_radar_rows) == 2, "Expected 2 isolated non-RADAR households in municipality"
                nuevo_o1 = out_radar_rows[0]
                nuevo_cascada = out_radar_rows[1]
                used_hids.update({int(nuevo_o1[0]), int(nuevo_cascada[0])})

                # 2 distinct <20m household pairs for AMBIGUO_REQUIERE_REVISION
                cur.execute(
                    """
                    SELECT h1.hogar_id, h2.hogar_id, h1.ig6_lugar_poblado,
                           ST_X(h1.geom) + 2.0 AS ax, ST_Y(h1.geom) + 1.5 AS ay
                    FROM public.rsh_hogares h1
                    JOIN public.rsh_hogares h2
                      ON h2.cod_mun = h1.cod_mun AND h2.hogar_id > h1.hogar_id AND ST_DWithin(h1.geom, h2.geom, 18.0)
                    WHERE h1.cod_mun = %s
                      AND h1.hogar_id <> ALL(%s)
                      AND h2.hogar_id <> ALL(%s)
                    ORDER BY h1.hogar_id ASC
                    LIMIT 20;
                    """,
                    (cod_mun, list(used_hids), list(used_hids)),
                )
                amb_pairs = []
                seen_amb_ids = set(used_hids)
                for pr in cur.fetchall():
                    if int(pr[0]) not in seen_amb_ids and int(pr[1]) not in seen_amb_ids:
                        amb_pairs.append(pr)
                        seen_amb_ids.update({int(pr[0]), int(pr[1])})
                    if len(amb_pairs) == 2:
                        break
                assert len(amb_pairs) == 2, "Expected 2 disjoint <18m pairs for ambiguity check"

                # 2 coordinates inside municipio with NO rsh_hogares within 80m -> SIN_LINEA_BASE_RSH
                cur.execute(
                    """
                    WITH pts AS (
                        SELECT (ST_Dump(ST_GeneratePoints(tm.geom, 120))).geom AS pt
                        FROM public.territorio_municipios tm
                        WHERE tm.cod_mun = %s
                    )
                    SELECT ST_X(pt) AS ux, ST_Y(pt) AS uy
                    FROM pts
                    WHERE NOT EXISTS (
                        SELECT 1 FROM public.rsh_hogares rh WHERE ST_DWithin(rh.geom, pt, 80.0)
                    )
                    LIMIT 2;
                    """,
                    (cod_mun,),
                )
                sin_rsh_pts = cur.fetchall()
                assert len(sin_rsh_pts) == 2, "Expected 2 empty points inside municipality for SIN_LINEA_BASE_RSH"

        # Build EDAN Excel workbook
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append([
            "hogar_id", "personas_id", "id", "cod_mun", "ig6_lugar_poblado",
            "cui_anon", "nombre_campo", "utm16n_x", "utm16n_y", "menores_edan",
            "dano_vivienda_0a3", "dano_ingresos_0a3", "dano_cultivos_activos_0a3", "dano_alimentacion_0a3",
        ])
        # 1) Witness household x2 intra-household rows (hogar_id + personas_id) -> MAX consolidates to (3, 3, 3, 2) -> RUTA_INTEGRAL_AB
        ws.append([witness_hid, "", "", cod_mun, witness["ig6_lugar_poblado"], "", "Testigo Miembro 1", witness["utm_x"], witness["utm_y"], witness["menores_hogar"], 1, 2, 1, 2])
        ws.append(["", witness_members[1][1], "", cod_mun, witness["ig6_lugar_poblado"], "", "Testigo Miembro 2", witness["utm_x"], witness["utm_y"], witness["menores_hogar"], 3, 3, 3, 2])
        # 2) Control household via rsh_personas.id (RSH_PK_ID_EXACTO_O1) -> (3, 1, 0, 1) -> RUTA_A
        ws.append(["", "", control_member[0], cod_mun, control["ig6_lugar_poblado"], "", "Control RSH PK", control["utm_x"], control["utm_y"], 1, 3, 1, 0, 1])
        # 3) Route B & Route C households inside RADAR + footprint
        ws.append([int(route_b_row[0]), "", "", cod_mun, route_b_row[1], "", "Hogar Ruta B", float(route_b_row[2]), float(route_b_row[3]), 1, 1, 2, 3, 2])
        ws.append([int(route_c_row[0]), "", "", cod_mun, route_c_row[1], "", "Hogar Ruta C", float(route_c_row[2]), float(route_c_row[3]), 0, 1, 1, 0, 3])
        # 4) Q2 NUEVO_NO_PREVISTO (1 via hogar_id, 1 via CASCADA 1:1)
        ws.append([int(nuevo_o1[0]), "", "", cod_mun, nuevo_o1[1], "", "Nuevo O1", float(nuevo_o1[4]), float(nuevo_o1[5]), 1, 2, 2, 1, 2])
        ws.append(["", "", "", cod_mun, nuevo_cascada[1], nuevo_cascada[2], nuevo_cascada[3], float(nuevo_cascada[4]) + 3.0, float(nuevo_cascada[5]) + 3.0, 1, 2, 1, 0, 2])
        # 5) 2 SIN_LINEA_BASE_RSH with minors (Ley PINA)
        ws.append(["", "", "", cod_mun, "COMUNIDAD NUEVA E2E-1", "****88111****", "Damnificado Sin RSH 1", float(sin_rsh_pts[0][0]), float(sin_rsh_pts[0][1]), 2, 3, 3, 2, 3])
        ws.append(["", "", "", cod_mun, "COMUNIDAD NUEVA E2E-2", "****88222****", "Damnificado Sin RSH 2", float(sin_rsh_pts[1][0]), float(sin_rsh_pts[1][1]), 2, 2, 2, 0, 2])
        # 6) 2 Ambiguous <25m rows with ****MENOR****
        ws.append(["", "", "", cod_mun, amb_pairs[0][2], "****MENOR****", "Menor Ambiguo 1", float(amb_pairs[0][3]), float(amb_pairs[0][4]), 1, 3, 2, 1, 2])
        ws.append(["", "", "", cod_mun, amb_pairs[1][2], "****MENOR****", "Menor Ambiguo 2", float(amb_pairs[1][3]), float(amb_pairs[1][4]), 1, 2, 2, 0, 2])
        # 7) 1 Invalid coordinate row -> Quarantine
        ws.append(["", "", "", cod_mun, "COORD INVALIDA", "****99111****", "Mala Coord E2E", "0", "0", 0, 2, 2, 1, 1])

        buf_edan = io.BytesIO()
        wb.save(buf_edan)

        r_ing = client.post(
            "/api/brujula/ingest-edan",
            headers=hdr_ana,
            data={"evento_id": evento_id, "default_cod_mun": cod_mun},
            files={"file": (f"edan_e2e_{cod_mun}.xlsx", buf_edan.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert r_ing.status_code == 200, r_ing.text
        d_ing = r_ing.json()
        record_check(
            "FASE 3 BRÚJULA",
            "Ingesta EDAN multillave O(1) + MAX intrahogar + cascada + ambiguos + sin RSH + cuarentena",
            d_ing["empates_o1_exactos"] == 6
            and d_ing["hogares_o1_unicos"] == 5
            and d_ing["consolidados_intrahogar_max"] == 1
            and d_ing["empates_cascada_1a1"] == 1
            and d_ing["ambiguos_lt25m"] == 2
            and d_ing["sin_linea_base_rsh"] == 2
            and d_ing["cuarentena_filas"] == 1,
            json.dumps(d_ing, ensure_ascii=False),
        )

        # Resolve 1 ambiguous match 1:1, leave 1 pending
        with psycopg.connect(DB_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT filas_intrahogar_consolidadas, viv_cod, ing_cod, prod_cod, alim_cod
                    FROM public.edan_hogares_consolidados
                    WHERE evento_id = %s AND hogar_id_rsh = %s;
                    """,
                    (evento_id, witness_hid),
                )
                w_edan = cur.fetchone()
                assert w_edan == (2, 3, 3, 3, 2), f"Expected consolidated MAX (2,3,3,3,2), got {w_edan}"

                cur.execute(
                    """
                    SELECT edan_id, candidatos_lt25m_json
                    FROM public.edan_hogares_consolidados
                    WHERE lote_edan_id = %s AND metodo_correlacion = 'AMBIGUO_REQUIERE_REVISION'
                    ORDER BY edan_id ASC;
                    """,
                    (d_ing["lote_edan_id"],),
                )
                amb_rows = cur.fetchall()
                assert len(amb_rows) == 2
                amb1_id, amb1_cands = amb_rows[0]

        r_res_amb = client.post(
            f"/api/brujula/ambiguous/{amb1_id}/resolve",
            headers=hdr_ana,
            json={"action": "CONFIRM_1A1", "target_hogar_id": amb1_cands[0]["hogar_id"]},
        )
        assert r_res_amb.status_code == 200, r_res_amb.text

        # Analyze BRUJULA
        bruj_req = {
            "cod_muns": [cod_mun],
            "evento_id": evento_id,
            "corte_id": corte_id,
            "buffer_m": 1000.0,
            "hazard_filter": "ALL",
            "page": 1,
            "page_size": 15,
        }
        r_brj = client.post("/api/brujula/analyze", headers=hdr_ana, json=bruj_req)
        assert r_brj.status_code == 200, r_brj.text
        d_brj = r_brj.json()
        q_map = {q["id"]: q for q in d_brj["quadrants_4"]}
        k8_map = {k["key"]: k for k in d_brj["kpis_8"]}

        q1, q2, q3, q4 = (
            q_map["CONFIRMADO"],
            q_map["NUEVO_NO_PREVISTO"],
            q_map["SUBREGISTRO_CRITICO"],
            q_map["PREVISTO_NO_ALCANZADO"],
        )
        record_check(
            "FASE 3 BRÚJULA",
            "4 cuadrantes poblados y conservación exacta RADAR -> BRÚJULA",
            all(q["hogares"] > 0 for q in (q1, q2, q3, q4))
            and (q1["hogares"] + q3["hogares"] + q4["hogares"]) == rk["hogares_unicos"]
            and (q1["personas"] + q3["personas"] + q4["personas"]) == rk["personas_unicas"]
            and (q1["hogares"] + q2["hogares"]) == k8_map["hogares_confirmados_tot"]["valor"]
            and (q1["personas"] + q2["personas"]) == k8_map["pers_afectadas_edan"]["valor"],
            f"Q1={q1['hogares']}, Q2={q2['hogares']}, Q3={q3['hogares']}, Q4={q4['hogares']} | Q1+Q3+Q4={q1['hogares']+q3['hogares']+q4['hogares']} == RADAR={rk['hogares_unicos']}",
        )

        # Verify Ley PINA double lock with validador_pii unlocked on witness and SIN_LINEA_BASE_RSH
        r_sin_brj = client.post(
            "/api/brujula/analyze",
            headers=hdr_val,
            json={**bruj_req, "only_sin_rsh": True},
        )
        assert r_sin_brj.status_code == 200
        sin_display_id = r_sin_brj.json()["lfhe_page"]["rows"][0]["hogar_id"]

        r_un = client.post("/api/security/pii/unlock", headers=hdr_val, json={"oficio": "OF-E2E-2026", "motivo": "Auditoría Ley PINA"})
        assert r_un.status_code == 200
        try:
            r_mw = client.get(f"/api/brujula/household/{witness_hid}/members?evento_id={evento_id}", headers=hdr_val)
            r_ms = client.get(f"/api/brujula/household/{sin_display_id}/members?evento_id={evento_id}", headers=hdr_val)
            assert r_mw.status_code == 200 and r_ms.status_code == 200
            minors_w = [m for m in r_mw.json()["members"] if m["ley_pina_protegido"]]
            minors_s = [m for m in r_ms.json()["members"] if m["ley_pina_protegido"]]
            record_check(
                "FASE 3 BRÚJULA",
                "Doble candado Ley PINA con validador_pii desbloqueado",
                len(minors_w) > 0
                and len(minors_s) > 0
                and all(m["cui_visible"] == "****MENOR****" and m["nombre_visible"] == "PROTEGIDO LEY PINA" for m in minors_w + minors_s),
                f"Menores protegidos en hogar testigo={len(minors_w)}, en SIN_LINEA_BASE_RSH={len(minors_s)}",
            )
        finally:
            client.post("/api/security/pii/lock", headers=hdr_val)

        # BRUJULA map RBAC + 5 exports
        r_bmap_vis = client.get(f"/api/brujula/map-layers?cod_muns={cod_mun}&evento_id={evento_id}", headers=hdr_vis)
        assert r_bmap_vis.status_code == 200 and r_bmap_vis.json()["rbac_points_hidden"] is True
        r_bvis_blk = client.post("/api/brujula/export/csv", headers=hdr_vis, json={"analysis": bruj_req, "output_kind": "LFHE"})
        assert r_bvis_blk.status_code == 403

        r_bpdf = client.post("/api/brujula/export/pdf", headers=hdr_ana, json={"analysis": bruj_req, "output_kind": "COE_MUNICIPAL"})
        r_bjpg = client.post("/api/brujula/export/jpg", headers=hdr_ana, json={"analysis": bruj_req, "output_kind": "COE_MUNICIPAL"})
        r_bxlsx = client.post("/api/brujula/export/xlsx", headers=hdr_ana, json={"analysis": bruj_req, "output_kind": "LFHE"})
        r_bcsv = client.post(
            "/api/brujula/export/csv",
            headers=hdr_ana,
            json={"analysis": bruj_req, "output_kind": "LFHE", "sanitize_test_payload": "=2+2"},
        )
        r_bgpkg = client.post("/api/brujula/export/gpkg", headers=hdr_ana, json={"analysis": bruj_req, "output_kind": "LFHE"})
        assert r_bpdf.status_code == 200 and r_bpdf.content.startswith(b"%PDF")
        assert r_bjpg.status_code == 200 and r_bjpg.content[:2] == b"\xff\xd8"
        assert r_bxlsx.status_code == 200
        assert r_bcsv.status_code == 200 and "'=2+2" in r_bcsv.content.decode("utf-8-sig")
        brj_gpkg_info = _verify_gpkg_bytes(r_bgpkg.content, ["pronostico_radar_contorno", "huella_real_evento", "lfhe_hogares_elegibles"])

        record_check(
            "FASE 3 BRÚJULA",
            "Exportaciones 5 formatos + RBAC mapa/LFHE",
            True,
            f"PDF({len(r_bpdf.content)}B), JPG({len(r_bjpg.content)}B), XLSX({len(r_bxlsx.content)}B), CSV sanitizado, GPKG EPSG:32616",
        )

        telemetry["fase3_brujula"] = {
            "huella_real": fp_info,
            "ingesta_edan": d_ing,
            "quadrants_4": d_brj["quadrants_4"],
            "kpis_8": d_brj["kpis_8"],
            "resumen_correlacion": d_brj["resumen_correlacion"],
            "nomina_emergencia_resumen": d_brj["nomina_emergencia"]["resumen"],
            "gpkg": brj_gpkg_info,
        }

        # =====================================================================
        # FASE 4: DELTA (P2) + SEGUIMIENTO RSH2
        # =====================================================================
        delta_req = {
            "cod_muns": [cod_mun],
            "evento_id": evento_id,
            "corte_id": corte_id,
            "entry_mode": "AUTO",
            "buffer_m": 1000.0,
            "hazard_filter": "ALL",
            "page": 1,
            "page_size": 15,
        }
        r_del = client.post("/api/delta/analyze", headers=hdr_ana, json=delta_req)
        assert r_del.status_code == 200, r_del.text
        d_del = r_del.json()
        dk = d_del["kpis"]
        sk = d_del["sankey"]
        rc_map = {c["ruta_cod"]: c for c in d_del["routes_cards"]}

        # 1 unresolved ambiguous household is retained in BRUJULA (ambiguos_retenidos_brujula=1) and excluded from DELTA packages
        expected_delta_hogares = (q1["hogares"] + q2["hogares"]) - dk["ambiguos_retenidos_brujula"]
        t0_sum = sum(n["hogares"] for n in sk["nodes"] if n["stage"] == "T0")
        t1_sum = sum(n["hogares"] for n in sk["nodes"] if n["stage"] == "T1")
        t3_sum = sum(n["hogares"] for n in sk["nodes"] if n["stage"] == "T3")

        record_check(
            "FASE 4 DELTA",
            "Modo encadenado BRÚJULA -> DELTA, 4 rutas activas y cuadratura Sankey",
            d_del["evento"]["modo_entrada_efectivo"] == "ENCADENADO_BRUJULA"
            and d_del["evento"]["leyenda_estimacion_preliminar"] is False
            and dk["ambiguos_retenidos_brujula"] == 1
            and dk["hogares_analizados"] == expected_delta_hogares
            and sum(c["hogares"] for c in d_del["routes_cards"]) == dk["hogares_analizados"]
            and all(rc_map[r]["hogares"] >= 1 for r in ("RUTA_A", "RUTA_B", "RUTA_C", "RUTA_INTEGRAL_AB"))
            and sk["sin_linea_base_excluidos"]["hogares"] == 2
            and sk["denominador_con_rsh"] == dk["hogares_analizados"] - 2
            and t0_sum == t1_sum == t3_sum == sk["denominador_con_rsh"],
            f"Hogares={dk['hogares_analizados']} (retenidos_ambiguos={dk['ambiguos_retenidos_brujula']}), Q1+Q2={q1['hogares']+q2['hogares']}, Rutas={{A:{rc_map['RUTA_A']['hogares']}, B:{rc_map['RUTA_B']['hogares']}, C:{rc_map['RUTA_C']['hogares']}, AB:{rc_map['RUTA_INTEGRAL_AB']['hogares']}}}, Sankey_denom={sk['denominador_con_rsh']} (excluidos SIN_RSH={sk['sin_linea_base_excluidos']['hogares']})",
        )

        # Trace witness household (DESEMBOLSADO -> discount > 0) vs control household (SIN_CUPO_BRECHA -> discount == 0)
        r_dw = client.get(f"/api/delta/household/{witness_hid}?evento_id={evento_id}", headers=hdr_ana)
        r_dc = client.get(f"/api/delta/household/{control_hid}?evento_id={evento_id}", headers=hdr_ana)
        assert r_dw.status_code == 200 and r_dc.status_code == 200
        hw = r_dw.json()["hogar"]
        hc = r_dc.json()["hogar"]

        record_check(
            "FASE 4 DELTA",
            "Descuento trazable ESCUDO solo en DESEMBOLSADO (Testigo vs Control)",
            hw["escudo_trace"]["estado_lote"] == "DESEMBOLSADO"
            and hw["descuento_escudo_q"] == witness["escudo_desembolsado_q"]
            and abs(hw["costo_neto_q"] - max(0.0, hw["costo_bruto_q"] - hw["descuento_escudo_q"])) < 0.01
            and hc["escudo_trace"]["estado_lote"] == "SIN_CUPO_BRECHA"
            and hc["descuento_escudo_q"] == 0.0
            and hc["costo_neto_q"] == hc["costo_bruto_q"],
            f"Testigo #{witness_hid} ({hw['ruta_asignada']}): bruto=Q{hw['costo_bruto_q']}, desc=Q{hw['descuento_escudo_q']}, neto=Q{hw['costo_neto_q']} | Control #{control_hid}: desc=Q{hc['descuento_escudo_q']}",
        )

        # Autonomous parametric mode verification
        r_par = client.post(
            "/api/delta/analyze",
            headers=hdr_ana,
            json={**delta_req, "entry_mode": "PARAMETRIC"},
        )
        assert r_par.status_code == 200
        d_par = r_par.json()
        record_check(
            "FASE 4 DELTA",
            "Vía autónoma paramétrica operativa",
            d_par["evento"]["modo_entrada_efectivo"] == "MODO_ESTIMACION_PARAMETRICA"
            and d_par["evento"]["leyenda_estimacion_preliminar"] is True
            and d_par["kpis"]["hogares_analizados"] > 0,
            f"Modo={d_par['evento']['modo_entrada_efectivo']}, hogares_estimados={d_par['kpis']['hogares_analizados']}",
        )

        # RSH2 longitudinal versioning (v1 -> v2) + batch ingest + immutability check
        r_v1 = client.post(
            "/api/delta/rsh2/record",
            headers=hdr_ana,
            json={"evento_id": evento_id, "hogar_id": witness_hid, "dias_post_evento": 90, "ingreso_t3_rsh2_q": 2600.0, "observaciones_rsh2": "E2E Hito 90d"},
        )
        r_v2 = client.post(
            "/api/delta/rsh2/record",
            headers=hdr_ana,
            json={"evento_id": evento_id, "hogar_id": witness_hid, "dias_post_evento": 180, "ingreso_t3_rsh2_q": 3400.0, "observaciones_rsh2": "E2E Hito 180d"},
        )
        assert r_v1.status_code == 200 and r_v2.status_code == 200
        r_hist = client.get(f"/api/delta/rsh2/history/{witness_hid}?evento_id={evento_id}", headers=hdr_ana)
        assert r_hist.status_code == 200
        versions = r_hist.json()["versions"]

        wb_r2 = openpyxl.Workbook()
        ws_r2 = wb_r2.active
        ws_r2.append(["hogar_id", "dias_post_evento", "ingreso_t3_rsh2_q", "observaciones_rsh2"])
        ws_r2.append([control_hid, 180, 2900.0, "E2E_BATCH_OK"])
        ws_r2.append([999999999, 180, 1200.0, "E2E_BATCH_BAD"])
        buf_r2 = io.BytesIO()
        wb_r2.save(buf_r2)
        r_r2_ing = client.post(
            "/api/delta/rsh2/ingest",
            headers=hdr_ana,
            data={"evento_id": evento_id},
            files={"file": ("rsh2_e2e.xlsx", buf_r2.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert r_r2_ing.status_code == 200, r_r2_ing.text
        d_r2_ing = r_r2_ing.json()

        with psycopg.connect(DB_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*)::int FROM public.rsh_hogares;")
                rsh_hog_mid = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*)::int FROM public.rsh_personas;")
                rsh_per_mid = cur.fetchone()[0]
                cur.execute("SELECT pmt_clas, ingreso_mensual_q_demo FROM public.rsh_hogares WHERE hogar_id = %s;", (witness_hid,))
                w_pmt_now, w_inc_now = cur.fetchone()

        record_check(
            "FASE 4 DELTA",
            "Versionamiento RSH2 (v1->v2), lote mixto e inmutabilidad RSH",
            len(versions) == 2
            and versions[0]["version_num"] == 2 and versions[0]["es_vigente"] is True
            and versions[1]["version_num"] == 1 and versions[1]["es_vigente"] is False
            and d_r2_ing["validos"] == 1 and d_r2_ing["cuarentena"] == 1
            and rsh_hog_mid == rsh_hog_total_before
            and rsh_per_mid == rsh_per_total_before
            and w_pmt_now == witness["pmt_clas"]
            and float(w_inc_now) == witness["ingreso_t0_q"],
            f"Versiones={len(versions)} (v2 vigente, v1 histórica), RSH2 batch validos=1/cuarentena=1, rsh_hogares={rsh_hog_mid}, rsh_personas={rsh_per_mid}",
        )

        # DELTA exports (5 formats + Ficha Individual Ley PINA + Simulador)
        r_dvis_blk = client.post("/api/delta/export/csv", headers=hdr_vis, json={"analysis": delta_req, "output_kind": "TABLERO_DELTA_RSH2"})
        r_dvis_ok = client.post("/api/delta/export/csv", headers=hdr_vis, json={"analysis": delta_req, "output_kind": "MATRIZ_COMUNITARIA_PRODUCTIVA"})
        assert r_dvis_blk.status_code == 403 and r_dvis_ok.status_code == 200

        r_dpdf = client.post("/api/delta/export/pdf", headers=hdr_ana, json={"analysis": delta_req, "output_kind": "TABLERO_DELTA_RSH2"})
        r_djpg = client.post("/api/delta/export/jpg", headers=hdr_ana, json={"analysis": delta_req, "output_kind": "TABLERO_DELTA_RSH2"})
        r_dxlsx = client.post("/api/delta/export/xlsx", headers=hdr_ana, json={"analysis": delta_req, "output_kind": "TABLERO_DELTA_RSH2"})
        r_dcsv = client.post(
            "/api/delta/export/csv",
            headers=hdr_ana,
            json={"analysis": delta_req, "output_kind": "TABLERO_DELTA_RSH2", "sanitize_test_payload": "=1+1"},
        )
        r_dgpkg = client.post("/api/delta/export/gpkg", headers=hdr_ana, json={"analysis": delta_req, "output_kind": "TABLERO_DELTA_RSH2"})
        assert r_dpdf.status_code == 200 and r_dpdf.content.startswith(b"%PDF")
        assert r_djpg.status_code == 200 and r_djpg.content[:2] == b"\xff\xd8"
        assert r_dxlsx.status_code == 200
        assert r_dcsv.status_code == 200 and "'=1+1" in r_dcsv.content.decode("utf-8-sig")
        del_gpkg_info = _verify_gpkg_bytes(r_dgpkg.content, ["comunidades_perdidas_productivas", "hogares_rutas_delta_rsh2"])

        client.post("/api/security/pii/unlock", headers=hdr_val, json={"oficio": "OF-E2E-DELTA", "motivo": "Ficha Individual Testigo"})
        try:
            r_fpdf = client.post(f"/api/delta/household/{witness_hid}/ficha/pdf?evento_id={evento_id}", headers=hdr_val)
            assert r_fpdf.status_code == 200 and r_fpdf.content.startswith(b"%PDF")
            doc_f = pymupdf.open(stream=r_fpdf.content, filetype="pdf")
            f_txt = doc_f[0].get_text("text")
            doc_f.close()
            assert "PROTEGIDO LEY PINA" in f_txt
        finally:
            client.post("/api/security/pii/lock", headers=hdr_val)

        r_sim_pdf = client.post(
            "/api/delta/simulate-case/export/pdf",
            headers=hdr_ana,
            json={"estrato_t0": "Pobreza", "es_agricola": True, "escudo_estado": "DESEMBOLSADO", "escudo_monto_q": 1450.0},
        )
        assert r_sim_pdf.status_code == 200 and r_sim_pdf.content.startswith(b"%PDF")

        record_check(
            "FASE 4 DELTA",
            "Exportaciones 5 formatos + Ficha Individual Ley PINA + Simulador",
            True,
            f"PDF({len(r_dpdf.content)}B), JPG({len(r_djpg.content)}B), XLSX({len(r_dxlsx.content)}B), CSV sanitizado, GPKG EPSG:32616, Ficha Individual Ley PINA OK",
        )

        # Re-read final witness state after RSH2 v2
        r_dw_final = client.get(f"/api/delta/household/{witness_hid}?evento_id={evento_id}", headers=hdr_ana)
        hw_final = r_dw_final.json()["hogar"]

        telemetry["fase4_delta"] = {
            "kpis": dk,
            "routes_cards": d_del["routes_cards"],
            "levels_breakdown": d_del["levels_breakdown"],
            "sankey": sk,
            "parametric_mode_hogares": d_par["kpis"]["hogares_analizados"],
            "rsh2_versions_witness": versions,
            "rsh2_ingest": d_r2_ing,
            "gpkg": del_gpkg_info,
        }
        telemetry["trazabilidad_hogares"] = {
            "witness": {
                **witness,
                "edan_consolidado": {"filas": w_edan[0], "viv_cod": w_edan[1], "ing_cod": w_edan[2], "prod_cod": w_edan[3], "alim_cod": w_edan[4]},
                "delta": {
                    "ruta_asignada": hw_final["ruta_asignada"],
                    "delta_pct": hw_final["delta_pct"],
                    "delta_cod": hw_final["delta_cod"],
                    "costo_bruto_q": hw_final["costo_bruto_q"],
                    "descuento_escudo_q": hw_final["descuento_escudo_q"],
                    "costo_neto_q": hw_final["costo_neto_q"],
                    "estrato_t0": hw_final["estrato_t0"],
                    "estrato_t1": hw_final["estrato_t1"],
                    "estrato_t3_rsh2": hw_final["estrato_t3_rsh2"],
                    "rsh2_version": hw_final["rsh2_version"],
                    "estado_rsh2": hw_final["estado_rsh2"],
                },
            },
            "control": {
                **control,
                "delta": {
                    "ruta_asignada": hc["ruta_asignada"],
                    "delta_pct": hc["delta_pct"],
                    "costo_bruto_q": hc["costo_bruto_q"],
                    "descuento_escudo_q": hc["descuento_escudo_q"],
                    "costo_neto_q": hc["costo_neto_q"],
                },
            },
        }
    finally:
        _cleanup_event_records(evento_id, extra_corte_ids=corte_ids_created)

    # Post-cleanup integrity check
    with psycopg.connect(DB_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*)::int FROM public.eventos_emergencia WHERE evento_id = %s;", (evento_id,))
            evt_left = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*)::int FROM public.rsh_hogares;")
            rsh_hog_after = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*)::int FROM public.rsh_personas;")
            rsh_per_after = cur.fetchone()[0]

    record_check(
        "LIMPIEZA POST-PRUEBA",
        "Restauración íntegra de BD (evento eliminado e inmutabilidad RSH)",
        evt_left == 0 and rsh_hog_after == rsh_hog_total_before and rsh_per_after == rsh_per_total_before,
        f"evento_restante={evt_left}, rsh_hogares={rsh_hog_after}=={rsh_hog_total_before}, rsh_personas={rsh_per_after}=={rsh_per_total_before}",
    )

    telemetry["meta"]["duration_s"] = round(time.perf_counter() - t0, 2)
    telemetry["meta"]["post_cleanup"] = {
        "evento_restante": evt_left,
        "rsh_hogares_after": rsh_hog_after,
        "rsh_personas_after": rsh_per_after,
    }

    if telemetry_out_path:
        os.makedirs(os.path.dirname(os.path.abspath(telemetry_out_path)), exist_ok=True)
        with open(telemetry_out_path, "w", encoding="utf-8") as f:
            json.dump(telemetry, f, ensure_ascii=False, indent=2, default=str)

    return telemetry


def test_e2e_comapa_2211_4_fases_completo():
    tel = run_multihazard_4phases_audit(cod_mun="2211")
    assert all(c["status"] == "PASS" for c in tel["checks"])
    assert tel["meta"]["post_cleanup"]["evento_restante"] == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Auditoría E2E Multiamenaza 4 Fases MERC")
    parser.add_argument("--cod-mun", default="2211")
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    result = run_multihazard_4phases_audit(cod_mun=args.cod_mun, telemetry_out_path=args.out)
    print(f"E2E Audit PASSED ({len(result['checks'])} checks) in {result['meta']['duration_s']}s")
