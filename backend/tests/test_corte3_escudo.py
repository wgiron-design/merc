import io
import os
import sqlite3
import sys
import tempfile
import zipfile
import openpyxl
import psycopg
import pymupdf
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app.config import DB_DSN
from app.engines.ollama_connector import build_zero_pii_prompt, check_ollama_health
from app.main import app

client = TestClient(app)


def _auth_header(username: str = "analista.mides") -> dict:
    r = client.post("/api/auth/demo-switch", json={"username": username})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}", "X-MERC-Session-Id": "pytest-escudo-session"}


def test_triggers_convergence_and_ethical_prioritization():
    hdr = _auth_header("analista.mides")
    hdr_vis = _auth_header("vis.publico")

    r_trig = client.get("/api/escudo/triggers", headers=hdr)
    assert r_trig.status_code == 200, r_trig.text
    trigs = {t["tipo_amenaza"]: t for t in r_trig.json()["triggers"]}
    assert "SEQUIA" in trigs and trigs["SEQUIA"]["ventana_unidad"] == "días"
    assert "INUNDACION" in trigs and trigs["INUNDACION"]["ventana_unidad"] == "horas"

    # Visualizador cannot edit triggers
    r_vis_put = client.put(
        "/api/escudo/triggers/SEQUIA",
        headers=hdr_vis,
        json={
            "nombre_escenario": "Hack",
            "fuente_oficial": "INSIVUMEH",
            "regla_umbral": "Hack",
            "ventana_valor": 10,
            "ventana_unidad": "días",
            "umbral_lpav_min": 0,
        },
    )
    assert r_vis_put.status_code == 403

    # Edit and restore trigger in hours & days
    orig_seq = trigs["SEQUIA"]
    try:
        r_upd = client.put(
            "/api/escudo/triggers/SEQUIA",
            headers=hdr,
            json={
                "nombre_escenario": orig_seq["nombre_escenario"],
                "fuente_oficial": "INSIVUMEH + CONRED",
                "regla_umbral": "SPI-3 <= -1.9 + Canícula >= 20 días",
                "ventana_valor": 14,
                "ventana_unidad": "días",
                "umbral_lpav_min": 35.0,
            },
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["trigger"]["ventana_valor"] == 14
    finally:
        client.put(
            "/api/escudo/triggers/SEQUIA",
            headers=hdr,
            json={
                "nombre_escenario": orig_seq["nombre_escenario"],
                "fuente_oficial": orig_seq["fuente_oficial"],
                "regla_umbral": orig_seq["regla_umbral"],
                "ventana_valor": orig_seq["ventana_valor"],
                "ventana_unidad": orig_seq["ventana_unidad"],
                "umbral_lpav_min": orig_seq["umbral_lpav_min"],
            },
        )

    # Ethical prioritization weighting: verify descending order and responsiveness to childhood/female/disability
    r_eth = client.post(
        "/api/escudo/analyze",
        headers=hdr,
        json={
            "cod_muns": ["1607", "1909"],
            "evento_id": "EVT-2026-POL-01",
            "ethical_weights": {
                "peso_lpav": 25,
                "peso_pobreza_extrema": 25,
                "peso_ninez": 20,
                "peso_jefatura_femenina": 15,
                "peso_discapacidad": 15,
            },
            "page": 1,
            "page_size": 15,
        },
    )
    assert r_eth.status_code == 200, r_eth.text
    d = r_eth.json()
    assert d["trigger_convergente"]["hogares_con_lpav_congelada"] > 0
    rows = d["na_page"]["rows"]
    assert len(rows) == 15
    scores = [r["puntaje_etico_escudo"] for r in rows]
    assert scores == sorted(scores, reverse=True)
    # Top rows must capture extreme poverty / childhood / disability criteria
    assert any("DISCAPACIDAD" in r["criterios_eticos"] or "POBREZA_EXTREMA" in r["criterios_eticos"] for r in rows[:5])


def test_mirror_radar_and_cumulative_allocation_gap():
    hdr = _auth_header("analista.mides")

    # Compare mirror_radar KPIs with RADAR endpoint directly
    common = {
        "cod_muns": ["2211"],
        "evento_id": "EVT-2026-SEQ-04",
        "buffer_m": 1000.0,
        "hazard_filter": "SEQUIA",
        "stratum_basis": "pmt_clas",
    }
    r_rad = client.post("/api/radar/analyze", headers=hdr, json=common)
    assert r_rad.status_code == 200, r_rad.text
    k_rad = r_rad.json()["kpis"]

    r_tot = client.post(
        "/api/escudo/analyze",
        headers=hdr,
        json={**common, "modo_presupuesto": "DEMANDA_TOTAL", "acumulable": True},
    )
    assert r_tot.status_code == 200, r_tot.text
    d_tot = r_tot.json()
    k_mir = d_tot["mirror_radar"]["kpis"]

    assert k_mir["hogares_unicos"] == k_rad["hogares_unicos"]
    assert k_mir["personas_unicas"] == k_rad["personas_unicas"]
    assert k_mir["cultivos_ha"] == k_rad["cultivos_ha"]
    assert k_mir["cultivos_mz"] == k_rad["cultivos_mz"]

    # DEMANDA_TOTAL -> 0 gap and cumulative >= 2 programs allowed
    fin_tot = d_tot["asignacion_resumen"]
    assert fin_tot["brecha_financiera_q"] == 0.0
    assert abs(fin_tot["cubierto_q"] - fin_tot["demanda_total_q"]) < 0.01
    assert fin_tot["hogares_elegibles"] > 0

    # Strict Q budget ceiling in TECHO_CUPOS_Q -> exact positive gap
    r_cap = client.post(
        "/api/escudo/analyze",
        headers=hdr,
        json={
            **common,
            "modo_presupuesto": "TECHO_CUPOS_Q",
            "acumulable": True,
            "techo_presupuesto_q": 250000.0,
            "cupo_mides": 200,
            "cupo_maga": 150,
            "cupo_conred": 150,
        },
    )
    assert r_cap.status_code == 200
    fin_cap = r_cap.json()["asignacion_resumen"]
    assert fin_cap["cubierto_q"] <= 250000.0
    assert fin_cap["brecha_financiera_q"] > 0.0
    assert abs((fin_cap["cubierto_q"] + fin_cap["brecha_financiera_q"]) - fin_cap["demanda_total_q"]) < 0.1


def test_batch_lifecycle_locked_na_and_brujula_propagation():
    hdr_ana = _auth_header("analista.mides")
    hdr_adm = _auth_header("admin.central")

    # Save initial state of EVT-2026-SIS-02 to restore cleanly in finally (never touching auditoria_eventos)
    with psycopg.connect(DB_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT estado, activacion_escudo_id FROM public.eventos_emergencia WHERE evento_id='EVT-2026-SIS-02';")
            orig_estado, orig_act_id = cur.fetchone()

    base_analysis = {
        "cod_muns": ["1607", "1909"],
        "evento_id": "EVT-2026-SIS-02",
        "buffer_m": 1000.0,
        "hazard_filter": "ALL",
        "modo_presupuesto": "TECHO_CUPOS_Q",
        "cupo_mides": 120,
        "cupo_maga": 80,
        "cupo_conred": 80,
    }

    try:
        # 1. EN_TRAMITE -> visible in BRUJULA as EN_TRAMITE with 0 disbursed discount
        r1 = client.post(
            "/api/escudo/batch-state",
            headers=hdr_ana,
            json={"analysis": base_analysis, "estado_lote": "EN_TRAMITE", "bloquear_listado": False},
        )
        assert r1.status_code == 200, r1.text
        assert r1.json()["monto_desembolsado_q"] == 0.0

        rb1 = client.post("/api/brujula/analyze", headers=hdr_ana, json={"cod_muns": ["1607", "1909"], "evento_id": "EVT-2026-SIS-02"})
        assert rb1.status_code == 200
        assert rb1.json()["nomina_emergencia"]["resumen"]["descuento_escudo_desembolsado_q"] == 0.0

        # 2. DESEMBOLSADO + locked list -> BRUJULA NE discount > 0 & further batch-state mutations blocked with 409
        r2 = client.post(
            "/api/escudo/batch-state",
            headers=hdr_ana,
            json={"analysis": base_analysis, "estado_lote": "DESEMBOLSADO", "bloquear_listado": True},
        )
        assert r2.status_code == 200, r2.text
        d2 = r2.json()
        assert d2["listado_bloqueado"] is True
        assert d2["folio_hash_bloqueo"].startswith("SHA256-")
        assert d2["monto_desembolsado_q"] > 0.0

        r_conflict = client.post(
            "/api/escudo/batch-state",
            headers=hdr_ana,
            json={"analysis": base_analysis, "estado_lote": "EN_TRAMITE", "bloquear_listado": False},
        )
        assert r_conflict.status_code == 409

        rb2 = client.post("/api/brujula/analyze", headers=hdr_ana, json={"cod_muns": ["1607", "1909"], "evento_id": "EVT-2026-SIS-02"})
        assert rb2.status_code == 200
        assert rb2.json()["nomina_emergencia"]["resumen"]["descuento_escudo_desembolsado_q"] > 0.0

        # 3. Only admin can unlock locked NA
        r_un_forbid = client.post(
            "/api/escudo/unlock-listado",
            headers=hdr_ana,
            json={"evento_id": "EVT-2026-SIS-02", "motivo": "Intento analista sin privilegio admin"},
        )
        assert r_un_forbid.status_code == 403

        r_un_adm = client.post(
            "/api/escudo/unlock-listado",
            headers=hdr_adm,
            json={"evento_id": "EVT-2026-SIS-02", "motivo": "Prueba cierre sin impacto en suite automatizada"},
        )
        assert r_un_adm.status_code == 200
        assert r_un_adm.json()["listado_bloqueado"] is False

        # 4. Transition to CANCELADO_SIN_IMPACTO -> reflected cleanly in BRUJULA
        r3 = client.post(
            "/api/escudo/batch-state",
            headers=hdr_ana,
            json={"analysis": base_analysis, "estado_lote": "CANCELADO_SIN_IMPACTO", "bloquear_listado": False},
        )
        assert r3.status_code == 200
        rb3 = client.post("/api/brujula/analyze", headers=hdr_ana, json={"cod_muns": ["1607", "1909"], "evento_id": "EVT-2026-SIS-02"})
        assert rb3.status_code == 200
        assert rb3.json()["evento"]["es_cancelado_sin_impacto"] is True
        assert rb3.json()["nomina_emergencia"]["resumen"]["descuento_escudo_desembolsado_q"] == 0.0
    finally:
        with psycopg.connect(DB_DSN, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM public.cobertura_escudo_hogares WHERE evento_id='EVT-2026-SIS-02';")
                cur.execute("DELETE FROM public.activaciones_escudo WHERE evento_id='EVT-2026-SIS-02';")
                cur.execute(
                    "UPDATE public.eventos_emergencia SET estado=%s, activacion_escudo_id=%s WHERE evento_id='EVT-2026-SIS-02';",
                    (orig_estado, orig_act_id),
                )


def test_ollama_health_500ms_and_zero_pii_connector():
    import asyncio

    hdr = _auth_header("analista.mides")

    # 1. Offline fallback in < 500ms budget returns online=False, hide_card=True
    off = asyncio.run(check_ollama_health(base_url="http://127.0.0.1:19999", timeout_s=0.3))
    assert off["online"] is False
    assert off["hide_card"] is True

    # 2. Live healthcheck on localhost:11434
    r_h = client.get("/api/escudo/ollama-health", headers=hdr)
    assert r_h.status_code == 200
    dh = r_h.json()
    assert dh["online"] is True
    assert dh["hide_card"] is False
    assert dh["latency_ms"] <= 500.0
    assert dh["model_available"] is True

    # 3. Verify Zero-PII prompt & live async generation with llama3.2:latest
    r_an = client.post("/api/escudo/analyze", headers=hdr, json={"cod_muns": ["2211"], "evento_id": "EVT-2026-SEQ-04", "hazard_filter": "SEQUIA"})
    prompt = build_zero_pii_prompt(r_an.json())
    assert "hogar_id" not in prompt.lower()
    assert "****" not in prompt

    r_gen = client.post(
        "/api/escudo/ollama-interpret",
        headers=hdr,
        json={"analysis": {"cod_muns": ["2211"], "evento_id": "EVT-2026-SEQ-04", "hazard_filter": "SEQUIA"}, "persist_in_activation": False},
    )
    assert r_gen.status_code == 200, r_gen.text
    dg = r_gen.json()
    assert dg["zero_pii_verified"] is True
    assert len(dg["narrativa_ia_texto"]) > 25


def test_escudo_official_exports_rbac_and_pina():
    hdr_ana = _auth_header("analista.mides")
    hdr_vis = _auth_header("vis.publico")

    # 1. Visualizador blocked from NOMINA_ANTICIPATORIA_NA CSV/XLSX and Boleta EDAN
    r_vis_csv = client.post(
        "/api/escudo/export/csv",
        headers=hdr_vis,
        json={"analysis": {"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01"}, "output_kind": "NOMINA_ANTICIPATORIA_NA"},
    )
    assert r_vis_csv.status_code == 403

    r_vis_bol = client.post(
        "/api/escudo/export/boleta-edan-xlsx",
        headers=hdr_vis,
        json={"analysis": {"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01"}},
    )
    assert r_vis_bol.status_code == 403

    # 2. Visualizador CAN download Boletín y Acta Digital MERC-PSA PDF & JPG & GPKG (without household points)
    r_vis_pdf = client.post(
        "/api/escudo/export/pdf",
        headers=hdr_vis,
        json={"analysis": {"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01"}, "output_kind": "BOLETIN_ACTA_MERC_PSA"},
    )
    assert r_vis_pdf.status_code == 200
    assert r_vis_pdf.content.startswith(b"%PDF")
    doc_vis = pymupdf.open(stream=r_vis_pdf.content, filetype="pdf")
    txt_vis = doc_vis[0].get_text("text")
    assert "Boletín y Acta Digital de Activación MERC-PSA" in txt_vis
    doc_vis.close()

    r_vis_gpkg = client.post(
        "/api/escudo/export/gpkg",
        headers=hdr_vis,
        json={"analysis": {"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01"}, "output_kind": "BOLETIN_ACTA_MERC_PSA"},
    )
    assert r_vis_gpkg.status_code == 200
    with tempfile.NamedTemporaryFile(suffix=".gpkg", delete=False) as tf:
        tf.write(r_vis_gpkg.content)
        tmp_vis_path = tf.name
    try:
        sq = sqlite3.connect(tmp_vis_path)
        tables_vis = {r[0] for r in sq.execute("SELECT table_name FROM gpkg_contents;").fetchall()}
        sq.close()
        assert "nomina_anticipatoria_na_hogares" not in tables_vis
        assert "comunidades_espejo_radar" in tables_vis
    finally:
        os.unlink(tmp_vis_path)

    # 3. Analyst exports NA in CSV (sanitized), XLSX, PDF, JPG 300 DPI and GPKG EPSG:32616
    r_na_csv = client.post(
        "/api/escudo/export/csv",
        headers=hdr_ana,
        json={
            "analysis": {"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01"},
            "output_kind": "NOMINA_ANTICIPATORIA_NA",
            "sanitize_test_payload": "=CMD|' /C calc'!A0",
        },
    )
    assert r_na_csv.status_code == 200
    csv_txt = r_na_csv.content.decode("utf-8")
    assert "Nómina Anticipatoria (NA) con listado bloqueado" in csv_txt
    assert "'=CMD|" in csv_txt

    r_na_xlsx = client.post(
        "/api/escudo/export/xlsx",
        headers=hdr_ana,
        json={"analysis": {"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01"}, "output_kind": "NOMINA_ANTICIPATORIA_NA"},
    )
    assert r_na_xlsx.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_na_xlsx.content)) as zf:
        assert "xl/workbook.xml" in zf.namelist()
    wb = openpyxl.load_workbook(io.BytesIO(r_na_xlsx.content))
    assert "Nomina_Anticipatoria_NA" in wb.sheetnames
    assert "Acta_y_Firmas_MERC_PSA" in wb.sheetnames

    r_na_jpg = client.post(
        "/api/escudo/export/jpg",
        headers=hdr_ana,
        json={"analysis": {"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01"}, "output_kind": "NOMINA_ANTICIPATORIA_NA"},
    )
    assert r_na_jpg.status_code == 200
    assert r_na_jpg.content[:2] == b"\xff\xd8"

    r_na_gpkg = client.post(
        "/api/escudo/export/gpkg",
        headers=hdr_ana,
        json={"analysis": {"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01"}, "output_kind": "NOMINA_ANTICIPATORIA_NA"},
    )
    assert r_na_gpkg.status_code == 200
    with tempfile.NamedTemporaryFile(suffix=".gpkg", delete=False) as tf:
        tf.write(r_na_gpkg.content)
        tmp_ana_path = tf.name
    try:
        sq = sqlite3.connect(tmp_ana_path)
        tables = {r[0] for r in sq.execute("SELECT table_name FROM gpkg_contents;").fetchall()}
        srs_ids = {r[0] for r in sq.execute("SELECT DISTINCT srs_id FROM gpkg_contents;").fetchall()}
        styles = sq.execute("SELECT COUNT(*) FROM layer_styles;").fetchone()[0]
        sq.close()
        assert "nomina_anticipatoria_na_hogares" in tables
        assert 32616 in srs_ids
        assert styles >= 5
    finally:
        os.unlink(tmp_ana_path)
