import io
import os
import sqlite3
import sys
import tempfile
import zipfile
import openpyxl
import psycopg
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app.config import DB_DSN
from app.main import app

client = TestClient(app)


def _auth_header(username: str = "analista.mides") -> dict:
    r = client.post("/api/auth/demo-switch", json={"username": username})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}", "X-MERC-Session-Id": "pytest-brujula-session"}


def test_o1_multikey_and_exclusion_simulator():
    hdr = _auth_header("analista.mides")

    with psycopg.connect(DB_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT hogar_id FROM public.rsh_hogares WHERE cod_mun='1607' LIMIT 1;")
            hogar_id = cur.fetchone()[0]
            cur.execute("SELECT id, personas_id, hogar_id FROM public.rsh_personas WHERE hogar_id=%s LIMIT 1;", (hogar_id,))
            rsh_pk, pers_id, _ = cur.fetchone()

    # 1. Exact O(1) via hogar_id
    r1 = client.post("/api/brujula/simulate-match", headers=hdr, json={"llave_o1": str(hogar_id)})
    assert r1.status_code == 200
    assert r1.json()["resultado"] == "HOGAR_ID_EXACTO_O1"
    assert r1.json()["hogar_id"] == hogar_id

    # 2. Exact O(1) via personas_id
    r2 = client.post("/api/brujula/simulate-match", headers=hdr, json={"llave_o1": str(pers_id)})
    assert r2.status_code == 200
    assert r2.json()["resultado"] == "PERSONAS_ID_EXACTO_O1"
    assert r2.json()["hogar_id"] == hogar_id

    # 3. Exact O(1) via rsh_personas.id
    r3 = client.post("/api/brujula/simulate-match", headers=hdr, json={"llave_o1": str(rsh_pk)})
    assert r3.status_code == 200
    assert r3.json()["resultado"] == "RSH_PK_ID_EXACTO_O1"
    assert r3.json()["hogar_id"] == hogar_id

    # 4. Literal ****MENOR**** and RESERVADO excluded on <25m multi-household -> AMBIGUO_REQUIERE_REVISION
    for lit in ("****MENOR****", "RESERVADO"):
        r_exc = client.post(
            "/api/brujula/simulate-match",
            headers=hdr,
            json={"cui_campo": lit, "cod_mun_hint": "1607"},
        )
        assert r_exc.status_code == 200
        d = r_exc.json()
        assert d["resultado"] == "AMBIGUO_REQUIERE_REVISION", d
        assert len(d["candidatos"]) >= 2


def test_ingest_max_intrahogar_anticolision_and_resolve():
    hdr = _auth_header("analista.mides")

    # Find a household with >= 3 members NOT yet in EVT-2026-SIS-02 EDAN and a <25m pair
    with psycopg.connect(DB_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT rh.hogar_id, rh.cod_mun, rh.ig6_lugar_poblado, ST_X(rh.geom) AS x, ST_Y(rh.geom) AS y
                FROM public.rsh_hogares rh
                WHERE rh.cod_mun = '1607' AND rh.total_personas >= 3
                  AND NOT EXISTS (
                      SELECT 1 FROM public.edan_hogares_consolidados e
                      WHERE e.evento_id = 'EVT-2026-SIS-02' AND e.hogar_id_rsh = rh.hogar_id
                  )
                LIMIT 1;
            """)
            hid, mun, pob, hx, hy = cur.fetchone()
            cur.execute("SELECT id, personas_id FROM public.rsh_personas WHERE hogar_id=%s ORDER BY id LIMIT 3;", (hid,))
            members = cur.fetchall()
            assert len(members) == 3

            cur.execute("""
                SELECT ST_X(h1.geom) + 2.5 AS ax, ST_Y(h1.geom) + 2.0 AS ay
                FROM public.rsh_hogares h1
                JOIN public.rsh_hogares h2 ON h2.cod_mun = h1.cod_mun AND h2.hogar_id <> h1.hogar_id AND ST_DWithin(h1.geom, h2.geom, 20.0)
                WHERE h1.cod_mun = '1607'
                  AND NOT EXISTS (SELECT 1 FROM public.edan_hogares_consolidados e WHERE e.evento_id = 'EVT-2026-SIS-02' AND e.hogar_id_rsh IN (h1.hogar_id, h2.hogar_id))
                LIMIT 1;
            """)
            ax, ay = cur.fetchone()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([
        "hogar_id", "personas_id", "id", "cod_mun", "ig6_lugar_poblado",
        "cui_anon", "nombre_campo", "utm16n_x", "utm16n_y",
        "dano_vivienda_0a3", "dano_ingresos_0a3", "dano_cultivos_activos_0a3", "dano_alimentacion_0a3",
    ])
    # 3 members of same household via hogar_id, personas_id, rsh_personas.id -> MAX should be (3, 3, 2, 3)
    ws.append([hid, "", "", mun, pob, "", "Miembro 1", hx, hy, 1, 2, 0, 1])
    ws.append(["", members[1][1], "", mun, pob, "", "Miembro 2", hx, hy, 3, 1, 2, 2])
    ws.append(["", "", members[2][0], mun, pob, "", "Miembro 3", hx, hy, 2, 3, 1, 3])
    # Ambiguous <25m with ****MENOR****
    ws.append(["", "", "", mun, pob, "****MENOR****", "Menor campo", ax, ay, 3, 2, 1, 2])
    # Outside RSH -> SIN_LINEA_BASE_RSH
    ws.append(["", "", "", "1607", "ALDEA NUEVA TEST", "****81234****", "Nuevo Sin RSH", 209990.0, 1691350.0, 3, 3, 2, 3])
    # Invalid coordinate -> quarantine
    ws.append(["", "", "", "1607", "BAD COORD", "****91234****", "Mala Coord", "0", "0", 2, 2, 1, 1])

    buf = io.BytesIO()
    wb.save(buf)

    lote_id = None
    try:
        r_ing = client.post(
            "/api/brujula/ingest-edan",
            headers=hdr,
            data={"evento_id": "EVT-2026-SIS-02", "default_cod_mun": "1607"},
            files={"file": ("test_edan_max.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert r_ing.status_code == 200, r_ing.text
        res = r_ing.json()
        lote_id = res["lote_edan_id"]
        assert res["empates_o1_exactos"] == 3
        assert res["hogares_o1_unicos"] == 1
        assert res["consolidados_intrahogar_max"] == 1
        assert res["ambiguos_lt25m"] == 1
        assert res["sin_linea_base_rsh"] == 1
        assert res["cuarentena_filas"] == 1

        # Verify consolidated MAX(0..3) in DB
        with psycopg.connect(DB_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT filas_intrahogar_consolidadas, viv_cod, ing_cod, prod_cod, alim_cod
                    FROM public.edan_hogares_consolidados
                    WHERE evento_id='EVT-2026-SIS-02' AND hogar_id_rsh=%s;
                    """,
                    (hid,),
                )
                row = cur.fetchone()
                assert row == (3, 3, 3, 2, 3), row

                cur.execute(
                    """
                    SELECT edan_id, candidatos_lt25m_json
                    FROM public.edan_hogares_consolidados
                    WHERE lote_edan_id=%s AND metodo_correlacion='AMBIGUO_REQUIERE_REVISION';
                    """,
                    (lote_id,),
                )
                amb_edan_id, cands = cur.fetchone()
                assert len(cands) >= 2
                target_hid = cands[0]["hogar_id"]

        # Resolve ambiguous 1:1 via API
        r_res = client.post(
            f"/api/brujula/ambiguous/{amb_edan_id}/resolve",
            headers=hdr,
            json={"action": "CONFIRM_1A1", "target_hogar_id": target_hid},
        )
        assert r_res.status_code == 200, r_res.text
        assert r_res.json()["metodo_correlacion"] == "VALIDADO_MANUAL_1A1"
        assert r_res.json()["hogar_id_rsh"] == target_hid
    finally:
        if lote_id:
            with psycopg.connect(DB_DSN, autocommit=True) as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM public.edan_hogares_consolidados WHERE lote_edan_id=%s;", (lote_id,))
                    cur.execute("DELETE FROM public.edan_lotes_ingesta WHERE lote_edan_id=%s;", (lote_id,))
                    cur.execute("DELETE FROM public.cuarentena_importacion WHERE lote_id=%s;", (lote_id,))


def test_brujula_4_quadrants_8_kpis_and_event_states():
    hdr = _auth_header("analista.mides")

    # 1. EVT-2026-POL-01 (Complete flow with cobertura_escudo)
    r_pol = client.post(
        "/api/brujula/analyze",
        headers=hdr,
        json={"cod_muns": ["1607", "1909", "2211"], "evento_id": "EVT-2026-POL-01", "page": 1, "page_size": 10},
    )
    assert r_pol.status_code == 200, r_pol.text
    d = r_pol.json()
    assert len(d["kpis_8"]) == 8
    assert len(d["quadrants_4"]) == 4
    q_map = {q["id"]: q for q in d["quadrants_4"]}
    assert q_map["CONFIRMADO"]["hogares"] > 0
    assert q_map["NUEVO_NO_PREVISTO"]["hogares"] > 0
    assert q_map["SUBREGISTRO_CRITICO"]["hogares"] > 0
    assert q_map["PREVISTO_NO_ALCANZADO"]["hogares"] > 0

    # Verify KPI consistency with quadrants
    k_map = {k["key"]: k for k in d["kpis_8"]}
    assert k_map["pers_previstas_radar"]["valor"] == (
        q_map["CONFIRMADO"]["personas"] + q_map["SUBREGISTRO_CRITICO"]["personas"] + q_map["PREVISTO_NO_ALCANZADO"]["personas"]
    )
    assert k_map["pers_afectadas_edan"]["valor"] == (
        q_map["CONFIRMADO"]["personas"] + q_map["NUEVO_NO_PREVISTO"]["personas"]
    )
    assert d["resumen_correlacion"]["sin_linea_base_rsh"] >= 15
    assert d["resumen_correlacion"]["ambiguos_pendientes"] >= 9
    assert d["nomina_emergencia"]["resumen"]["descuento_escudo_desembolsado_q"] > 0

    # 2. EVT-2026-CIC-03 (CANCELADO_SIN_IMPACTO -> all in Q4 Salvados)
    r_cic = client.post(
        "/api/brujula/analyze",
        headers=hdr,
        json={"cod_muns": ["1607", "1909"], "evento_id": "EVT-2026-CIC-03", "page": 1, "page_size": 5},
    )
    assert r_cic.status_code == 200
    dc = r_cic.json()
    assert dc["evento"]["es_cancelado_sin_impacto"] is True
    qc = {q["id"]: q["hogares"] for q in dc["quadrants_4"]}
    assert qc["CONFIRMADO"] == 0 and qc["NUEVO_NO_PREVISTO"] == 0 and qc["SUBREGISTRO_CRITICO"] == 0
    assert qc["PREVISTO_NO_ALCANZADO"] > 0

    # 3. EVT-2026-SEQ-04 (tiene_edan = false)
    r_seq = client.post(
        "/api/brujula/analyze",
        headers=hdr,
        json={"cod_muns": ["2211"], "evento_id": "EVT-2026-SEQ-04", "page": 1, "page_size": 5},
    )
    assert r_seq.status_code == 200
    assert r_seq.json()["evento"]["tiene_edan"] is False


def test_brujula_map_layers_rbac_and_ley_pina():
    hdr_vis = _auth_header("vis.publico")
    r_vis_map = client.get("/api/brujula/map-layers?cod_muns=1607&evento_id=EVT-2026-POL-01", headers=hdr_vis)
    assert r_vis_map.status_code == 200
    dmv = r_vis_map.json()
    assert dmv["rbac_points_hidden"] is True
    assert len(dmv["brujula_hogares_points"]["features"]) == 0
    assert len(dmv["radar_outline"]["features"]) > 0
    assert len(dmv["huella_real"]["features"]) > 0

    hdr_ana = _auth_header("analista.mides")
    r_ana_map = client.get("/api/brujula/map-layers?cod_muns=1607&evento_id=EVT-2026-POL-01", headers=hdr_ana)
    assert r_ana_map.status_code == 200
    dma = r_ana_map.json()
    assert dma["rbac_points_hidden"] is False
    assert len(dma["brujula_hogares_points"]["features"]) > 0

    # Ley PINA double lock on SIN_LINEA_BASE_RSH household even when validador_pii is unlocked
    hdr_val = _auth_header("validador.mides")
    r_un = client.post("/api/security/pii/unlock", headers=hdr_val, json={"oficio": "OF-TEST-2026", "motivo": "Prueba Ley PINA BRUJULA"})
    assert r_un.status_code == 200
    try:
        r_sin = client.post(
            "/api/brujula/analyze",
            headers=hdr_val,
            json={"cod_muns": ["1607"], "evento_id": "EVT-2026-POL-01", "only_sin_rsh": True, "page": 1, "page_size": 5},
        )
        assert r_sin.status_code == 200
        sin_rows = r_sin.json()["lfhe_page"]["rows"]
        assert len(sin_rows) > 0
        hid_sin = sin_rows[0]["hogar_id"]
        r_mem = client.get(f"/api/brujula/household/{hid_sin}/members?evento_id=EVT-2026-POL-01", headers=hdr_val)
        assert r_mem.status_code == 200
        minors = [m for m in r_mem.json()["members"] if m["ley_pina_protegido"]]
        assert len(minors) > 0
        assert all(m["cui_visible"] == "****MENOR****" and m["nombre_visible"] == "PROTEGIDO LEY PINA" for m in minors)
    finally:
        client.post("/api/security/pii/lock", headers=hdr_val)


def test_brujula_all_3_outputs_and_5_formats_plus_rbac():
    hdr_ana = _auth_header("analista.mides")
    hdr_vis = _auth_header("vis.publico")

    base_analysis = {
        "cod_muns": ["1607"],
        "evento_id": "EVT-2026-POL-01",
        "buffer_m": 1000.0,
        "page": 1,
        "page_size": 10,
    }

    # RBAC visualizador blocked from LFHE/NE CSV & XLSX, allowed on COE_MUNICIPAL
    for kind in ("LFHE", "NE"):
        for fmt in ("csv", "xlsx"):
            r_blk = client.post(f"/api/brujula/export/{fmt}", headers=hdr_vis, json={"analysis": base_analysis, "output_kind": kind})
            assert r_blk.status_code == 403

    r_coe_vis = client.post("/api/brujula/export/csv", headers=hdr_vis, json={"analysis": base_analysis, "output_kind": "COE_MUNICIPAL"})
    assert r_coe_vis.status_code == 200

    # All 3 outputs x 5 formats
    for kind in ("LFHE", "NE", "COE_MUNICIPAL"):
        # PDF
        r_pdf = client.post(f"/api/brujula/export/pdf", headers=hdr_ana, json={"analysis": base_analysis, "output_kind": kind})
        assert r_pdf.status_code == 200
        assert r_pdf.content.startswith(b"%PDF")

        # JPG 300 DPI
        r_jpg = client.post(f"/api/brujula/export/jpg", headers=hdr_ana, json={"analysis": base_analysis, "output_kind": kind})
        assert r_jpg.status_code == 200
        assert r_jpg.content[:2] == b"\xff\xd8"

        # CSV with formula injection neutralization
        r_csv = client.post(
            f"/api/brujula/export/csv",
            headers=hdr_ana,
            json={"analysis": base_analysis, "output_kind": kind, "sanitize_test_payload": "=SUM(1+1)"},
        )
        assert r_csv.status_code == 200
        csv_txt = r_csv.content.decode("utf-8-sig")
        assert "'=SUM(1+1)" in csv_txt

        # XLSX
        r_xlsx = client.post(f"/api/brujula/export/xlsx", headers=hdr_ana, json={"analysis": base_analysis, "output_kind": kind})
        assert r_xlsx.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r_xlsx.content)) as z:
            assert "xl/workbook.xml" in z.namelist()

        # GPKG (ogr2ogr EPSG:32616 + QGIS layer_styles)
        r_gpkg = client.post(f"/api/brujula/export/gpkg", headers=hdr_ana, json={"analysis": base_analysis, "output_kind": kind})
        assert r_gpkg.status_code == 200
        with tempfile.NamedTemporaryFile(suffix=".gpkg", delete=False) as tf:
            tf.write(r_gpkg.content)
            gpkg_path = tf.name
        try:
            con = sqlite3.connect(gpkg_path)
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()}
            assert "gpkg_contents" in tables
            assert "layer_styles" in tables
            assert "pronostico_radar_contorno" in tables
            assert "huella_real_evento" in tables
            con.close()
        finally:
            os.remove(gpkg_path)
