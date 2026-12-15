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
from app.engines.delta_engine import classify_recovery_route
from app.main import app

client = TestClient(app)


def _auth_header(username: str = "analista.mides") -> dict:
    r = client.post("/api/auth/demo-switch", json={"username": username})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}", "X-MERC-Session-Id": "pytest-delta-session"}


def test_delta_chained_parametric_cancelled_and_routes():
    hdr = _auth_header("analista.mides")

    # 1. Pure route classification rules (A, B, C, Integral A+B)
    assert classify_recovery_route(3, 85.0, 3, 3, 85.0, 70.0, True) == "RUTA_INTEGRAL_AB"
    assert classify_recovery_route(3, 85.0, 1, 0, 0.0, 40.0, False) == "RUTA_A"
    assert classify_recovery_route(1, 20.0, 2, 3, 85.0, 50.0, True) == "RUTA_B"
    assert classify_recovery_route(1, 20.0, 1, 0, 0.0, 80.0, False) == "RUTA_C"

    # 2. Chained mode from BRUJULA (EVT-2026-POL-01)
    r_pol = client.post(
        "/api/delta/analyze",
        headers=hdr,
        json={"cod_muns": ["1607", "1909", "2211"], "evento_id": "EVT-2026-POL-01", "page": 1, "page_size": 10},
    )
    assert r_pol.status_code == 200, r_pol.text
    dp = r_pol.json()
    assert dp["evento"]["modo_entrada_efectivo"] == "ENCADENADO_BRUJULA"
    assert dp["evento"]["leyenda_estimacion_preliminar"] is False
    assert dp["kpis"]["hogares_analizados"] > 100
    assert dp["kpis"]["descuento_escudo_desembolsado_q"] > 0.0
    assert dp["kpis"]["inversion_neta_total_q"] < dp["kpis"]["costo_bruto_total_q"]

    # Verify all 4 official routes exist with FOPAVI/UDEVIPO, MAGA/MIDES, MIDES/SESAN labels
    rc_map = {c["ruta_cod"]: c for c in dp["routes_cards"]}
    assert set(rc_map.keys()) == {"RUTA_A", "RUTA_B", "RUTA_C", "RUTA_INTEGRAL_AB"}
    assert "FOPAVI" in rc_map["RUTA_A"]["instituciones_rectoras"] and "UDEVIPO" in rc_map["RUTA_A"]["instituciones_rectoras"]
    assert "MAGA" in rc_map["RUTA_B"]["instituciones_rectoras"] and "MIDES" in rc_map["RUTA_B"]["instituciones_rectoras"]
    assert "MIDES" in rc_map["RUTA_C"]["instituciones_rectoras"] and "SESAN" in rc_map["RUTA_C"]["instituciones_rectoras"]
    assert all(rc_map[k]["hogares"] > 0 for k in rc_map)

    # Verify Sankey excludes SIN_LINEA_BASE_RSH from denominator
    sk = dp["sankey"]
    assert sk["sin_linea_base_excluidos"]["hogares"] >= 15
    assert sk["denominador_con_rsh"] == dp["kpis"]["hogares_analizados"] - sk["sin_linea_base_excluidos"]["hogares"]
    t0_sum = sum(n["hogares"] for n in sk["nodes"] if n["stage"] == "T0")
    t1_sum = sum(n["hogares"] for n in sk["nodes"] if n["stage"] == "T1")
    t3_sum = sum(n["hogares"] for n in sk["nodes"] if n["stage"] == "T3")
    assert t0_sum == t1_sum == t3_sum == sk["denominador_con_rsh"]

    # 3. Autonomous mode: MODO_ESTIMACION_PARAMETRICA (EVT-2026-SEQ-04)
    r_seq = client.post(
        "/api/delta/analyze",
        headers=hdr,
        json={"cod_muns": ["2211"], "evento_id": "EVT-2026-SEQ-04", "page": 1, "page_size": 10},
    )
    assert r_seq.status_code == 200, r_seq.text
    ds = r_seq.json()
    assert ds["evento"]["modo_entrada_efectivo"] == "MODO_ESTIMACION_PARAMETRICA"
    assert ds["evento"]["leyenda_estimacion_preliminar"] is True
    assert ds["kpis"]["hogares_analizados"] > 0
    assert ds["kpis"]["descuento_escudo_desembolsado_q"] == 0.0

    # 4. Cancelled event (CANCELADO_SIN_IMPACTO -> 0 households, Q0 discount)
    r_cic = client.post(
        "/api/delta/analyze",
        headers=hdr,
        json={"cod_muns": ["1607", "1909"], "evento_id": "EVT-2026-CIC-03", "page": 1, "page_size": 10},
    )
    assert r_cic.status_code == 200
    dc = r_cic.json()
    assert dc["evento"]["es_cancelado_sin_impacto"] is True
    assert dc["kpis"]["hogares_analizados"] == 0
    assert dc["kpis"]["descuento_escudo_desembolsado_q"] == 0.0


def test_escudo_discount_only_when_desembolsado_and_simulator():
    hdr = _auth_header("analista.mides")

    # In EVT-2026-POL-01, households in EN_TRAMITE must have descuento_escudo_q == 0.0, while DESEMBOLSADO > 0
    with psycopg.connect(DB_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT ce.hogar_id
                FROM public.cobertura_escudo_hogares ce
                JOIN public.edan_hogares_consolidados e
                  ON e.evento_id = ce.evento_id AND e.hogar_id_rsh = ce.hogar_id
                WHERE ce.evento_id = 'EVT-2026-POL-01'
                  AND ce.estado_lote = 'EN_TRAMITE'
                  AND ce.monto_total_q > 0
                LIMIT 1;
            """)
            tramite_hid = cur.fetchone()[0]
            cur.execute("""
                SELECT ce.hogar_id
                FROM public.cobertura_escudo_hogares ce
                JOIN public.edan_hogares_consolidados e
                  ON e.evento_id = ce.evento_id AND e.hogar_id_rsh = ce.hogar_id
                WHERE ce.evento_id = 'EVT-2026-POL-01'
                  AND ce.estado_lote = 'DESEMBOLSADO'
                  AND ce.monto_desembolsado_q > 0
                LIMIT 1;
            """)
            desemb_hid = cur.fetchone()[0]

    r_tr = client.get(f"/api/delta/household/{tramite_hid}?evento_id=EVT-2026-POL-01", headers=hdr)
    assert r_tr.status_code == 200, r_tr.text
    ht = r_tr.json()["hogar"]
    assert ht["escudo_trace"]["estado_lote"] == "EN_TRAMITE"
    assert ht["descuento_escudo_q"] == 0.0
    assert ht["costo_neto_q"] == ht["costo_bruto_q"]

    r_ds = client.get(f"/api/delta/household/{desemb_hid}?evento_id=EVT-2026-POL-01", headers=hdr)
    assert r_ds.status_code == 200, r_ds.text
    hd = r_ds.json()["hogar"]
    assert hd["escudo_trace"]["estado_lote"] == "DESEMBOLSADO"
    assert hd["descuento_escudo_q"] > 0.0
    assert hd["costo_neto_q"] < hd["costo_bruto_q"]

    # Hypothetical simulator: non-agricultural weight redistribution & EN_TRAMITE=0 vs DESEMBOLSADO>0
    sim_base = {
        "estrato_t0": "Pobreza",
        "es_agricola": False,
        "personas_hogar": 5,
        "ingreso_mensual_t0_q": 2200,
        "viv_pct": 85,
        "ing_pct": 75,
        "prod_pct": 80,
        "alim_pct": 70,
        "escudo_monto_q": 1450,
    }
    rs_des = client.post("/api/delta/simulate-case", headers=hdr, json={**sim_base, "escudo_estado": "DESEMBOLSADO"})
    rs_tra = client.post("/api/delta/simulate-case", headers=hdr, json={**sim_base, "escudo_estado": "EN_TRAMITE"})
    assert rs_des.status_code == 200 and rs_tra.status_code == 200
    d_des = rs_des.json()
    d_tra = rs_tra.json()
    assert d_des["vectores_t1"]["prod"]["pct"] == 0.0
    assert d_des["delta"]["pesos_aplicados_pct"]["prod"] == 0.0
    assert d_des["respuesta_y_escudo"]["escudo_descuento_aplicado_q"] == 1450.0
    assert d_tra["respuesta_y_escudo"]["escudo_descuento_aplicado_q"] == 0.0
    assert len(d_des["curva_trayectoria"]) == 6

    # Export Hypothetical Case PDF & JPG
    r_sim_pdf = client.post("/api/delta/simulate-case/export/pdf", headers=hdr, json={**sim_base, "escudo_estado": "DESEMBOLSADO"})
    assert r_sim_pdf.status_code == 200 and r_sim_pdf.content.startswith(b"%PDF")
    r_sim_jpg = client.post("/api/delta/simulate-case/export/jpg", headers=hdr, json={**sim_base, "escudo_estado": "DESEMBOLSADO"})
    assert r_sim_jpg.status_code == 200 and r_sim_jpg.content[:2] == b"\xff\xd8"


def test_individual_ficha_rbac_ley_pina_and_community_matrix_exports():
    hdr_ana = _auth_header("analista.mides")
    hdr_vis = _auth_header("vis.publico")
    hdr_val = _auth_header("validador.mides")

    # Find a household with minors in EVT-2026-POL-01
    with psycopg.connect(DB_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT rh.hogar_id
                FROM public.edan_hogares_consolidados e
                JOIN public.rsh_hogares rh ON rh.hogar_id = e.hogar_id_rsh
                WHERE e.evento_id = 'EVT-2026-POL-01' AND rh.cod_mun = '1607' AND rh.menores_hogar >= 1
                LIMIT 1;
            """)
            hid = cur.fetchone()[0]

    # Visualizador blocked from individual ficha and household CSV/XLSX, allowed on Community Matrix & PDF/JPG
    r_vis_f = client.post(f"/api/delta/household/{hid}/ficha/pdf?evento_id=EVT-2026-POL-01", headers=hdr_vis)
    assert r_vis_f.status_code == 403

    r_vis_csv = client.post(
        "/api/delta/export/csv",
        headers=hdr_vis,
        json={"analysis": {"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01"}, "output_kind": "TABLERO_DELTA_RSH2"},
    )
    assert r_vis_csv.status_code == 403

    r_vis_comm = client.post(
        "/api/delta/export/csv",
        headers=hdr_vis,
        json={"analysis": {"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01"}, "output_kind": "MATRIZ_COMUNITARIA_PRODUCTIVA"},
    )
    assert r_vis_comm.status_code == 200

    # Validador unlocked still protects minors under Ley PINA in Ficha Individual PDF
    client.post("/api/security/pii/unlock", headers=hdr_val, json={"oficio": "OF-DELTA-2026", "motivo": "Prueba Ficha Individual"})
    try:
        r_ficha_pdf = client.post(f"/api/delta/household/{hid}/ficha/pdf?evento_id=EVT-2026-POL-01", headers=hdr_val)
        assert r_ficha_pdf.status_code == 200 and r_ficha_pdf.content.startswith(b"%PDF")
        doc = pymupdf.open(stream=r_ficha_pdf.content, filetype="pdf")
        txt = doc[0].get_text("text")
        doc.close()
        assert "Ficha Individual de Recuperación por Hogar" in txt
        assert "PROTEGIDO LEY PINA" in txt

        r_ficha_jpg = client.post(f"/api/delta/household/{hid}/ficha/jpg?evento_id=EVT-2026-POL-01", headers=hdr_val)
        assert r_ficha_jpg.status_code == 200 and r_ficha_jpg.content[:2] == b"\xff\xd8"
    finally:
        client.post("/api/security/pii/lock", headers=hdr_val)

    # Community Productive Matrix grouped by ig6_cod_poblado & all 5 export formats
    base_an = {"cod_muns": ["1607", "1909"], "evento_id": "EVT-2026-POL-01", "page": 1, "page_size": 10}
    r_an = client.post("/api/delta/analyze", headers=hdr_ana, json=base_an)
    assert r_an.status_code == 200
    comm_rows = r_an.json()["community_productive_matrix"]["rows"]
    assert len(comm_rows) > 0
    assert all(c["ig6_cod_poblado"] for c in comm_rows)

    for kind in ("TABLERO_DELTA_RSH2", "MATRIZ_COMUNITARIA_PRODUCTIVA"):
        r_pdf = client.post("/api/delta/export/pdf", headers=hdr_ana, json={"analysis": base_an, "output_kind": kind})
        assert r_pdf.status_code == 200 and r_pdf.content.startswith(b"%PDF")

        r_jpg = client.post("/api/delta/export/jpg", headers=hdr_ana, json={"analysis": base_an, "output_kind": kind})
        assert r_jpg.status_code == 200 and r_jpg.content[:2] == b"\xff\xd8"

        r_csv = client.post(
            "/api/delta/export/csv",
            headers=hdr_ana,
            json={"analysis": base_an, "output_kind": kind, "sanitize_test_payload": "=HYPERLINK(\"http://evil\")"},
        )
        assert r_csv.status_code == 200
        assert "'=HYPERLINK(" in r_csv.content.decode("utf-8-sig")

        r_xlsx = client.post("/api/delta/export/xlsx", headers=hdr_ana, json={"analysis": base_an, "output_kind": kind})
        assert r_xlsx.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r_xlsx.content)) as zf:
            assert "xl/workbook.xml" in zf.namelist()

        r_gpkg = client.post("/api/delta/export/gpkg", headers=hdr_ana, json={"analysis": base_an, "output_kind": kind})
        assert r_gpkg.status_code == 200
        with tempfile.NamedTemporaryFile(suffix=".gpkg", delete=False) as tf:
            tf.write(r_gpkg.content)
            gpkg_path = tf.name
        try:
            sq = sqlite3.connect(gpkg_path)
            tables = {r[0] for r in sq.execute("SELECT table_name FROM gpkg_contents;").fetchall()}
            srs_ids = {r[0] for r in sq.execute("SELECT DISTINCT srs_id FROM gpkg_contents;").fetchall()}
            styles_n = sq.execute("SELECT COUNT(*) FROM layer_styles;").fetchone()[0]
            sq.close()
            assert "comunidades_perdidas_productivas" in tables
            assert "hogares_rutas_delta_rsh2" in tables
            assert 32616 in srs_ids
            assert styles_n >= 4
        finally:
            os.remove(gpkg_path)


def test_seguimiento_rsh2_versioning_preserves_immutable_rsh():
    hdr = _auth_header("analista.mides")

    with psycopg.connect(DB_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*)::int FROM public.rsh_hogares;")
            rsh_hog_before = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*)::int FROM public.rsh_personas;")
            rsh_per_before = cur.fetchone()[0]

            cur.execute("""
                SELECT hogar_id_rsh, MAX(version_num)
                FROM public.seguimiento_rsh2
                WHERE evento_id = 'EVT-2026-POL-01' AND hogar_id_rsh IS NOT NULL AND es_vigente = true
                GROUP BY hogar_id_rsh
                LIMIT 1;
            """)
            hid, prev_ver = cur.fetchone()
            cur.execute("SELECT pmt_clas, ingreso_mensual_q_demo FROM public.rsh_hogares WHERE hogar_id = %s;", (hid,))
            orig_pmt, orig_inc = cur.fetchone()

    try:
        # 1. Record new version via API
        r_rec = client.post(
            "/api/delta/rsh2/record",
            headers=hdr,
            json={
                "evento_id": "EVT-2026-POL-01",
                "hogar_id": hid,
                "dias_post_evento": 180,
                "ingreso_t3_rsh2_q": 3450.0,
                "observaciones_rsh2": "TEST_CORTE4_RSH2_VERSIONING",
            },
        )
        assert r_rec.status_code == 200, r_rec.text
        rec = r_rec.json()["rsh2_record"]
        assert rec["version_num"] == prev_ver + 1
        assert r_rec.json()["rsh_base_intacto"] is True

        # 2. Verify history has old version es_vigente=false and new version es_vigente=true
        r_hist = client.get(f"/api/delta/rsh2/history/{hid}?evento_id=EVT-2026-POL-01", headers=hdr)
        assert r_hist.status_code == 200
        versions = r_hist.json()["versions"]
        assert len(versions) >= 2
        assert versions[0]["version_num"] == prev_ver + 1 and versions[0]["es_vigente"] is True
        assert any(v["version_num"] == prev_ver and v["es_vigente"] is False for v in versions)

        # 3. Batch ingest sample RSH2 Excel with 1 invalid row -> quarantine
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["hogar_id", "dias_post_evento", "ingreso_t3_rsh2_q", "observaciones_rsh2"])
        ws.append([hid, 180, 3600.0, "TEST_CORTE4_BATCH_OK"])
        ws.append([999999999, 180, 1000.0, "TEST_CORTE4_BATCH_BAD"])
        buf = io.BytesIO()
        wb.save(buf)

        r_ing = client.post(
            "/api/delta/rsh2/ingest",
            headers=hdr,
            data={"evento_id": "EVT-2026-POL-01"},
            files={"file": ("test_rsh2_batch.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert r_ing.status_code == 200, r_ing.text
        d_ing = r_ing.json()
        assert d_ing["validos"] == 1
        assert d_ing["cuarentena"] == 1

        # 4. Strict immutability proof: rsh_hogares and rsh_personas NEVER changed
        with psycopg.connect(DB_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*)::int FROM public.rsh_hogares;")
                assert cur.fetchone()[0] == rsh_hog_before
                cur.execute("SELECT COUNT(*)::int FROM public.rsh_personas;")
                assert cur.fetchone()[0] == rsh_per_before
                cur.execute("SELECT pmt_clas, ingreso_mensual_q_demo FROM public.rsh_hogares WHERE hogar_id = %s;", (hid,))
                assert cur.fetchone() == (orig_pmt, orig_inc)
    finally:
        # Clean test rows in seguimiento_rsh2 and cuarentena_importacion ONLY (never touch auditoria_eventos)
        with psycopg.connect(DB_DSN, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM public.seguimiento_rsh2 WHERE evento_id='EVT-2026-POL-01' AND hogar_id_rsh=%s AND version_num > %s;",
                    (hid, prev_ver),
                )
                cur.execute(
                    "UPDATE public.seguimiento_rsh2 SET es_vigente=true WHERE evento_id='EVT-2026-POL-01' AND hogar_id_rsh=%s AND version_num=%s;",
                    (hid, prev_ver),
                )
                cur.execute("DELETE FROM public.cuarentena_importacion WHERE entidad='RSH2' AND x_recibido='999999999';")
