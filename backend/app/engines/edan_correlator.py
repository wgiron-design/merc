import io
import json
import os
import re
import subprocess
import tempfile
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple
import openpyxl
import pandas as pd
from app.config import OGR2OGR_BIN
from app.db import get_conn
from app.engines.formula_engine import normalize_dual_vector
from app.engines.spatial_importer import _gdal_env, record_quarantine, validate_coordinate_pair
from app.models import EdanSimulateMatchRequest, ResolveAmbiguousRequest
from app.security import append_audit_event, is_minor_protected

EXCLUDED_CUI_LITERALS = {"", "NULL", "NONE", "N/A", "NA", "RESERVADO", "SIN_DATO", "MENOR", "****MENOR****"}


def _clean_int_key(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(\.0+)?", s):
        val = int(float(s))
        return val if val > 0 else None
    return None


def _is_excluded_cui(raw: Optional[str]) -> Tuple[bool, str]:
    s = (raw or "").strip().upper()
    if not s or s in EXCLUDED_CUI_LITERALS or "MENOR" in s or "RESERVADO" in s:
        reason = "****MENOR****" if "MENOR" in s else ("RESERVADO" if "RESERVADO" in s else "VACIO_O_NULO")
        return True, reason
    digits = re.sub(r"\D", "", s)
    if len(digits) < 4:
        return True, "SIN_DIGITOS_CUI"
    return False, reason_ok_mid5(digits)


def reason_ok_mid5(digits: str) -> str:
    if len(digits) == 13:
        return digits[4:9]
    if len(digits) >= 5:
        return digits[-5:]
    return digits


def _cui_matches(cui_campo_mid5: str, cui_rsh_raw: Optional[str]) -> bool:
    if not cui_campo_mid5 or not cui_rsh_raw:
        return False
    excl, rsh_mid5 = _is_excluded_cui(cui_rsh_raw)
    if excl:
        return False
    return cui_campo_mid5 == rsh_mid5


def _load_eq_map(cur) -> Dict[int, float]:
    cur.execute("SELECT codigo_dano, pct_default FROM public.equivalencias_dano_edan ORDER BY codigo_dano;")
    rows = cur.fetchall()
    if not rows:
        return {0: 0.0, 1: 25.0, 2: 55.0, 3: 85.0}
    return {int(r["codigo_dano"]): float(r["pct_default"]) for r in rows}


def _resolve_single_o1(cur, llave_o1: Optional[int], hogar_id: Optional[int], personas_id: Optional[int], rsh_pk_id: Optional[int]) -> Optional[Dict[str, Any]]:
    """O(1) resolution against unique/PK indexes on public.rsh_hogares and public.rsh_personas."""
    def _fetch_hogar_by_id(hid: int) -> Optional[Dict[str, Any]]:
        cur.execute(
            """
            SELECT hogar_id, cod_mun, municipio, ig6_cod_poblado, ig6_lugar_poblado,
                   total_personas, menores_hogar, hogar_sin_adulto_registrado, es_agricola_demo,
                   titular_cui_anon, ST_X(geom) AS utm_x, ST_Y(geom) AS utm_y
            FROM public.rsh_hogares
            WHERE hogar_id = %s;
            """,
            (hid,),
        )
        return cur.fetchone()

    if hogar_id is not None:
        h = _fetch_hogar_by_id(hogar_id)
        if h:
            return {"hogar": h, "metodo": "HOGAR_ID_EXACTO_O1", "llave": str(hogar_id), "personas_id": None, "rsh_pk_id": None}

    if personas_id is not None:
        cur.execute(
            "SELECT id, personas_id, hogar_id FROM public.rsh_personas WHERE personas_id = %s;",
            (personas_id,),
        )
        p = cur.fetchone()
        if p:
            h = _fetch_hogar_by_id(p["hogar_id"])
            if h:
                return {"hogar": h, "metodo": "PERSONAS_ID_EXACTO_O1", "llave": str(personas_id), "personas_id": p["personas_id"], "rsh_pk_id": p["id"]}

    if rsh_pk_id is not None:
        cur.execute(
            "SELECT id, personas_id, hogar_id FROM public.rsh_personas WHERE id = %s;",
            (rsh_pk_id,),
        )
        p = cur.fetchone()
        if p:
            h = _fetch_hogar_by_id(p["hogar_id"])
            if h:
                return {"hogar": h, "metodo": "RSH_PK_ID_EXACTO_O1", "llave": str(rsh_pk_id), "personas_id": p["personas_id"], "rsh_pk_id": p["id"]}

    if llave_o1 is not None:
        h = _fetch_hogar_by_id(llave_o1)
        if h:
            return {"hogar": h, "metodo": "HOGAR_ID_EXACTO_O1", "llave": str(llave_o1), "personas_id": None, "rsh_pk_id": None}
        cur.execute("SELECT id, personas_id, hogar_id FROM public.rsh_personas WHERE personas_id = %s;", (llave_o1,))
        p = cur.fetchone()
        if p:
            h = _fetch_hogar_by_id(p["hogar_id"])
            if h:
                return {"hogar": h, "metodo": "PERSONAS_ID_EXACTO_O1", "llave": str(llave_o1), "personas_id": p["personas_id"], "rsh_pk_id": p["id"]}
        cur.execute("SELECT id, personas_id, hogar_id FROM public.rsh_personas WHERE id = %s;", (llave_o1,))
        p2 = cur.fetchone()
        if p2:
            h = _fetch_hogar_by_id(p2["hogar_id"])
            if h:
                return {"hogar": h, "metodo": "RSH_PK_ID_EXACTO_O1", "llave": str(llave_o1), "personas_id": p2["personas_id"], "rsh_pk_id": p2["id"]}
    return None


def _spatial_candidates_50m(
    cur,
    utm_x: float,
    utm_y: float,
    nombre_campo: str,
    occupied_hogares: Set[int],
) -> List[Dict[str, Any]]:
    nom_clean = (nombre_campo or "").strip()
    cur.execute(
        """
        WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 32616) AS g)
        SELECT
            rh.hogar_id,
            rh.cod_mun,
            rh.municipio,
            rh.ig6_cod_poblado,
            rh.ig6_lugar_poblado,
            rh.pmt_clas,
            rh.total_personas,
            rh.menores_hogar,
            rh.hogar_sin_adulto_registrado,
            rh.es_agricola_demo,
            rh.titular_cui_anon,
            rh.titular_nombre,
            ST_X(rh.geom) AS utm_x,
            ST_Y(rh.geom) AS utm_y,
            ROUND(ST_Distance(rh.geom, pt.g)::numeric, 2)::float AS dist_m,
            CASE
                WHEN %s = '' THEN 0.0
                ELSE ROUND(GREATEST(0.0,
                    1.0 - (levenshtein(LOWER(LEFT(COALESCE(rh.titular_nombre, ''), 80)), LOWER(LEFT(%s, 80)))::float
                           / GREATEST(1, LENGTH(COALESCE(rh.titular_nombre, '')), LENGTH(%s)))
                )::numeric, 2)::float
            END AS similitud_fonetica,
            CASE
                WHEN %s <> '' AND soundex(COALESCE(rh.titular_nombre, '')) = soundex(%s) THEN true
                ELSE false
            END AS soundex_match
        FROM public.rsh_hogares rh
        CROSS JOIN pt
        WHERE ST_DWithin(rh.geom, pt.g, 50.0)
        ORDER BY ST_Distance(rh.geom, pt.g) ASC
        LIMIT 12;
        """,
        (utm_x, utm_y, nom_clean, nom_clean, nom_clean, nom_clean, nom_clean),
    )
    rows = cur.fetchall()
    return [r for r in rows if int(r["hogar_id"]) not in occupied_hogares]


def _resolve_mun_poblado_for_point(cur, utm_x: float, utm_y: float, default_cod_mun: str) -> Dict[str, str]:
    cur.execute(
        """
        WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 32616) AS g)
        SELECT lp.cod_mun, lp.ig6_cod_poblado, lp.ig6_lugar_poblado, lp.municipio
        FROM public.lugares_poblados_merc lp CROSS JOIN pt
        ORDER BY lp.geom <-> pt.g
        LIMIT 1;
        """,
        (utm_x, utm_y),
    )
    lp = cur.fetchone()
    if lp:
        return {
            "cod_mun": lp["cod_mun"],
            "municipio": lp["municipio"],
            "ig6_cod_poblado": lp["ig6_cod_poblado"],
            "ig6_lugar_poblado": lp["ig6_lugar_poblado"],
        }
    return {
        "cod_mun": default_cod_mun,
        "municipio": default_cod_mun,
        "ig6_cod_poblado": f"{default_cod_mun}999",
        "ig6_lugar_poblado": "AREA RURAL SIN CARTOGRAFIA",
    }


def _col_lookup(df: pd.DataFrame, candidates: Tuple[str, ...]) -> Optional[str]:
    lower_map = {str(c).strip().lower(): c for c in df.columns}
    for cand in candidates:
        if cand in lower_map:
            return lower_map[cand]
    return None


def _parse_edan_dataframe(filename: str, content: bytes) -> pd.DataFrame:
    ext = os.path.splitext(filename.lower())[1]
    if ext == ".csv":
        return pd.read_csv(io.BytesIO(content), dtype=str, keep_default_na=False)
    if ext in (".xlsx", ".xls"):
        return pd.read_excel(io.BytesIO(content), dtype=str, keep_default_na=False)
    if ext in (".geojson", ".json", ".gpkg", ".zip"):
        geojson_obj: Optional[Dict[str, Any]] = None
        if ext in (".geojson", ".json"):
            geojson_obj = json.loads(content.decode("utf-8"))
        else:
            if not OGR2OGR_BIN or not os.path.exists(OGR2OGR_BIN):
                raise ValueError(f"No se encontró ogr2ogr en {OGR2OGR_BIN}")
            with tempfile.TemporaryDirectory() as tmpd:
                src_p = os.path.join(tmpd, f"edan{ext}")
                out_gj = os.path.join(tmpd, "edan_32616.geojson")
                with open(src_p, "wb") as f:
                    f.write(content)
                ogr_src = f"/vsizip/{src_p}" if ext == ".zip" else src_p
                proc = subprocess.run(
                    [OGR2OGR_BIN, "-f", "GeoJSON", "-lco", "RFC7946=NO", "-t_srs", "EPSG:32616", out_gj, ogr_src],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env=_gdal_env(),
                )
                if proc.returncode != 0 or not os.path.exists(out_gj):
                    raise ValueError(f"Error ogr2ogr leyendo archivo EDAN {filename}: {proc.stderr or proc.stdout}")
                with open(out_gj, "r", encoding="utf-8") as gf:
                    geojson_obj = json.load(gf)
        rows = []
        for feat in (geojson_obj or {}).get("features", []):
            props = dict(feat.get("properties") or {})
            geom = feat.get("geometry") or {}
            if geom.get("type") == "Point" and isinstance(geom.get("coordinates"), list) and len(geom["coordinates"]) >= 2:
                props.setdefault("x", geom["coordinates"][0])
                props.setdefault("y", geom["coordinates"][1])
            rows.append(props)
        return pd.DataFrame(rows)
    raise ValueError(f"Formato EDAN no soportado '{ext}'. Usa .xlsx, .csv, .geojson, .gpkg o .zip (SHP).")


def ingest_edan_file(
    filename: str,
    content: bytes,
    evento_id: str,
    default_cod_mun: str,
    user: Dict[str, Any],
) -> Dict[str, Any]:
    df = _parse_edan_dataframe(filename, content)
    if df.empty:
        raise ValueError("El archivo EDAN/FIDA no contiene filas de datos.")

    lote_id = f"EDAN-{uuid.uuid4().hex[:8].upper()}"

    col_llave = _col_lookup(df, ("llave_o1", "llave", "clave_rsh"))
    col_hogar = _col_lookup(df, ("hogar_id", "id_hogar", "cod_hogar"))
    col_pers = _col_lookup(df, ("personas_id", "titular_personas_id", "persona_id"))
    col_rsh_pk = _col_lookup(df, ("id", "rsh_id", "titular_rsh_id", "rsh_personas_id"))
    col_cui = _col_lookup(df, ("cui_anon", "cui", "dpi", "cui_campo", "referencia_cui"))
    col_nom = _col_lookup(df, ("nombre_persona", "titular_nombre", "nombre", "nombre_campo", "titular"))
    col_x = _col_lookup(df, ("utm16n_x", "x", "lon", "lng", "longitud", "este_x", "utm_x"))
    col_y = _col_lookup(df, ("utm16n_y", "y", "lat", "latitud", "norte_y", "utm_y"))
    col_mun = _col_lookup(df, ("cod_mun", "codigo_municipio"))
    col_pob = _col_lookup(df, ("ig6_lugar_poblado", "lugar_poblado", "comunidad", "aldea"))
    col_pers_tot = _col_lookup(df, ("personas_edan", "total_personas", "personas"))
    col_men = _col_lookup(df, ("menores_edan", "menores_hogar", "menores"))
    col_agri = _col_lookup(df, ("es_agricola", "es_agricola_demo", "agricola"))
    col_obs = _col_lookup(df, ("observaciones_campo_sired", "observaciones_campo", "observaciones"))

    # 4 Vectores (codigo 0..3 y porcentaje 0..100 + columna global opcional)
    col_vc = _col_lookup(df, ("viv_cod", "dano_vivienda_0a3", "dano_vivienda", "dan_viv"))
    col_vp = _col_lookup(df, ("viv_pct", "dano_vivienda_pct", "pct_vivienda"))
    col_ic = _col_lookup(df, ("ing_cod", "dano_ingresos_0a3", "dano_ingresos", "dan_ing"))
    col_ip = _col_lookup(df, ("ing_pct", "dano_ingresos_pct", "pct_ingresos"))
    col_pc = _col_lookup(df, ("prod_cod", "dano_cultivos_activos_0a3", "dano_cultivos", "dano_prod", "dan_prod"))
    col_pp = _col_lookup(df, ("prod_pct", "dano_cultivos_pct", "pct_cultivos"))
    col_ac = _col_lookup(df, ("alim_cod", "dano_alimentacion_0a3", "dano_alimentacion", "dan_alim"))
    col_ap = _col_lookup(df, ("alim_pct", "dano_alimentacion_pct", "pct_alimentacion"))
    col_global = _col_lookup(df, ("dano_global", "severidad_edan", "nivel_dano"))

    raw_records_db: List[Tuple[Any, ...]] = []
    o1_groups: Dict[int, Dict[str, Any]] = {}
    cascade_rows: List[Dict[str, Any]] = []
    quarantine_count = 0
    empates_o1_rows = 0

    with get_conn() as conn:
        with conn.cursor() as cur:
            eq_map = _load_eq_map(cur)

            # Cargar hogares ya asignados en este evento para respetar estricto 1:1
            cur.execute(
                "SELECT hogar_id_rsh FROM public.edan_hogares_consolidados WHERE evento_id = %s AND hogar_id_rsh IS NOT NULL;",
                (evento_id,),
            )
            occupied_hogares: Set[int] = {int(r["hogar_id_rsh"]) for r in cur.fetchall()}

            for idx, row in df.iterrows():
                fila_num = int(idx) + 1
                k_llave = _clean_int_key(row[col_llave]) if col_llave else None
                k_hogar = _clean_int_key(row[col_hogar]) if col_hogar else None
                k_pers = _clean_int_key(row[col_pers]) if col_pers else None
                k_pk = _clean_int_key(row[col_rsh_pk]) if col_rsh_pk else None

                glob_raw = row[col_global] if col_global else None
                vv = normalize_dual_vector(row[col_vc] if col_vc else glob_raw, row[col_vp] if col_vp else None, eq_map)
                vi = normalize_dual_vector(row[col_ic] if col_ic else glob_raw, row[col_ip] if col_ip else None, eq_map)
                vp = normalize_dual_vector(row[col_pc] if col_pc else glob_raw, row[col_pp] if col_pp else None, eq_map)
                va = normalize_dual_vector(row[col_ac] if col_ac else glob_raw, row[col_ap] if col_ap else None, eq_map)

                cui_raw = str(row[col_cui]).strip() if col_cui else ""
                nom_raw = str(row[col_nom]).strip() if col_nom else ""
                obs_raw = str(row[col_obs]).strip() if col_obs else ""
                mun_hint = str(row[col_mun]).strip() if col_mun and str(row[col_mun]).strip() else default_cod_mun

                # Paso 1: Empate O(1) Multi-Llave (hogar_id | personas_id | rsh_personas.id)
                hit = _resolve_single_o1(cur, k_llave, k_hogar, k_pers, k_pk)
                if hit:
                    empates_o1_rows += 1
                    h = hit["hogar"]
                    hid = int(h["hogar_id"])
                    occupied_hogares.add(hid)
                    raw_records_db.append((
                        lote_id, evento_id, fila_num, hit["llave"], hit["metodo"], hid,
                        hit["personas_id"], hit["rsh_pk_id"], cui_raw[:60], nom_raw[:120],
                        vv["cod"], vv["pct"], vi["cod"], vi["pct"], vp["cod"], vp["pct"], va["cod"], va["pct"],
                        float(h["utm_x"]), float(h["utm_y"]),
                    ))
                    grp = o1_groups.get(hid)
                    if not grp:
                        o1_groups[hid] = {
                            "hogar": h,
                            "metodo": hit["metodo"],
                            "llave": hit["llave"],
                            "count": 1,
                            "vv": dict(vv),
                            "vi": dict(vi),
                            "vp": dict(vp),
                            "va": dict(va),
                            "obs": obs_raw,
                        }
                    else:
                        grp["count"] += 1
                        for k_vec, incoming in (("vv", vv), ("vi", vi), ("vp", vp), ("va", va)):
                            if incoming["cod"] > grp[k_vec]["cod"]:
                                grp[k_vec]["cod"] = incoming["cod"]
                            if incoming["pct"] > grp[k_vec]["pct"]:
                                grp[k_vec]["pct"] = incoming["pct"]
                        if obs_raw and obs_raw not in grp["obs"]:
                            grp["obs"] = f"{grp['obs']} | {obs_raw}".strip(" |")
                    continue

                # Paso 2 & 3: Sin llave O(1) -> validar coordenada para Cascada Anti-Colision <25m
                vx = str(row[col_x]).strip() if col_x else ""
                vy = str(row[col_y]).strip() if col_y else ""
                chk = validate_coordinate_pair(vx, vy)
                if not chk["valid"]:
                    quarantine_count += 1
                    record_quarantine(
                        lote_id,
                        "EDAN",
                        fila_num,
                        vx or None,
                        vy or None,
                        chk["motivo"],
                        {"archivo": filename, "evento_id": evento_id, "cui": cui_raw},
                    )
                    continue

                # Convertir WGS84 -> UTM 16N si vino en 4326
                if chk["srid"] == 4326:
                    cur.execute(
                        "SELECT ST_X(g) AS ux, ST_Y(g) AS uy FROM (SELECT ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), 32616) AS g) q;",
                        (chk["x"], chk["y"]),
                    )
                    pt_utm = cur.fetchone()
                    ux, uy = float(pt_utm["ux"]), float(pt_utm["uy"])
                else:
                    ux, uy = float(chk["x"]), float(chk["y"])

                cascade_rows.append({
                    "fila_num": fila_num,
                    "cui_raw": cui_raw,
                    "nom_raw": nom_raw,
                    "mun_hint": mun_hint,
                    "pob_hint": str(row[col_pob]).strip() if col_pob else "",
                    "personas_edan": max(1, (_clean_int_key(row[col_pers_tot]) if col_pers_tot else None) or 4),
                    "menores_edan": (_clean_int_key(row[col_men]) if col_men else None) or (1 if is_minor_protected(cui_raw) else 0),
                    "es_agricola_edan": str(row[col_agri]).strip().lower() in ("1", "true", "si", "sí", "yes") if col_agri else (vp["pct"] > 0),
                    "vv": vv,
                    "vi": vi,
                    "vp": vp,
                    "va": va,
                    "obs": obs_raw,
                    "ux": ux,
                    "uy": uy,
                })

            # Insertar registro de lote antes de insertar crudos/consolidados
            cur.execute(
                """
                INSERT INTO public.edan_lotes_ingesta (
                    lote_edan_id, evento_id, archivo_origen, total_filas_leidas,
                    empates_o1_exactos, consolidados_intrahogar_max, empates_cascada_1a1,
                    ambiguos_lt25m, sin_linea_base_rsh, cuarentena_filas,
                    institucion_autora, creado_por
                ) VALUES (%s, %s, %s, %s, 0, 0, 0, 0, 0, %s, %s, %s);
                """,
                (lote_id, evento_id, filename[:160], len(df), quarantine_count, user["institucion"], user["username"]),
            )

            # Persistir grupos O(1) consolidados con MAX intrahogar
            consolidados_max_count = 0
            for hid, grp in o1_groups.items():
                h = grp["hogar"]
                if grp["count"] >= 2:
                    consolidados_max_count += 1
                cur.execute(
                    """
                    INSERT INTO public.edan_hogares_consolidados (
                        evento_id, lote_edan_id, hogar_id_rsh, sin_linea_base_rsh, metodo_correlacion,
                        llave_o1_usada, filas_intrahogar_consolidadas, cod_mun, municipio,
                        ig6_cod_poblado, ig6_lugar_poblado, personas_edan, menores_edan,
                        hogar_sin_adulto_edan, es_agricola_edan,
                        viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct,
                        observaciones_campo, institucion_autora, geom
                    ) VALUES (
                        %s, %s, %s, false, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        ST_SetSRID(ST_MakePoint(%s, %s), 32616)
                    )
                    ON CONFLICT (evento_id, hogar_id_rsh) WHERE hogar_id_rsh IS NOT NULL DO UPDATE SET
                        lote_edan_id = EXCLUDED.lote_edan_id,
                        filas_intrahogar_consolidadas = public.edan_hogares_consolidados.filas_intrahogar_consolidadas + EXCLUDED.filas_intrahogar_consolidadas,
                        viv_cod = GREATEST(public.edan_hogares_consolidados.viv_cod, EXCLUDED.viv_cod),
                        viv_pct = GREATEST(public.edan_hogares_consolidados.viv_pct, EXCLUDED.viv_pct),
                        ing_cod = GREATEST(public.edan_hogares_consolidados.ing_cod, EXCLUDED.ing_cod),
                        ing_pct = GREATEST(public.edan_hogares_consolidados.ing_pct, EXCLUDED.ing_pct),
                        prod_cod = GREATEST(public.edan_hogares_consolidados.prod_cod, EXCLUDED.prod_cod),
                        prod_pct = GREATEST(public.edan_hogares_consolidados.prod_pct, EXCLUDED.prod_pct),
                        alim_cod = GREATEST(public.edan_hogares_consolidados.alim_cod, EXCLUDED.alim_cod),
                        alim_pct = GREATEST(public.edan_hogares_consolidados.alim_pct, EXCLUDED.alim_pct),
                        actualizado_en = now();
                    """,
                    (
                        evento_id, lote_id, hid, grp["metodo"], grp["llave"], grp["count"],
                        h["cod_mun"], h["municipio"], h["ig6_cod_poblado"], h["ig6_lugar_poblado"],
                        h["total_personas"], h["menores_hogar"], h["hogar_sin_adulto_registrado"], h["es_agricola_demo"],
                        grp["vv"]["cod"], grp["vv"]["pct"], grp["vi"]["cod"], grp["vi"]["pct"],
                        grp["vp"]["cod"], grp["vp"]["pct"], grp["va"]["cod"], grp["va"]["pct"],
                        grp["obs"] or "Ingesta EDAN/FIDA O(1)", user["institucion"],
                        float(h["utm_x"]), float(h["utm_y"]),
                    ),
                )

            # Persistir cascada anti-colision <25m (1:1) y SIN_LINEA_BASE_RSH
            cascada_1a1_count = 0
            ambiguos_count = 0
            sin_rsh_count = 0

            for cr in cascade_rows:
                cui_excluded, cui_mid5_or_reason = _is_excluded_cui(cr["cui_raw"])
                cands = _spatial_candidates_50m(cur, cr["ux"], cr["uy"], cr["nom_raw"], occupied_hogares)
                cands_lt25 = [c for c in cands if float(c["dist_m"]) < 25.0]

                matched_hogar: Optional[Dict[str, Any]] = None
                metodo_final = ""

                if len(cands_lt25) >= 2:
                    # Defensa anti-colision <25m: solo desempata automaticamente si hay 1 candidato exacto con CUI valido + nombre >= 0.82
                    strong_hits = []
                    if not cui_excluded:
                        for c in cands_lt25:
                            if _cui_matches(cui_mid5_or_reason, c.get("titular_cui_anon")) and float(c["similitud_fonetica"]) >= 0.82:
                                strong_hits.append(c)
                    if len(strong_hits) == 1:
                        matched_hogar = strong_hits[0]
                        metodo_final = "CASCADA_CUI_FUZZY_1A1"
                    else:
                        # Enviar a bandeja AMBIGUO_REQUIERE_REVISION
                        ambiguos_count += 1
                        amb_json = [
                            {
                                "hogar_id": int(c["hogar_id"]),
                                "dist_m": float(c["dist_m"]),
                                "cui_anon": c["titular_cui_anon"] or "SIN_DATO",
                                "pmt_clas": c["pmt_clas"],
                                "total_personas": int(c["total_personas"]),
                                "ig6_lugar_poblado": c["ig6_lugar_poblado"],
                                "similitud_fonetica": float(c["similitud_fonetica"]),
                            }
                            for c in cands_lt25[:5]
                        ]
                        c0 = cands_lt25[0]
                        cur.execute(
                            """
                            INSERT INTO public.edan_hogares_consolidados (
                                evento_id, lote_edan_id, hogar_id_rsh, sin_linea_base_rsh, metodo_correlacion,
                                filas_intrahogar_consolidadas, candidatos_lt25m_json,
                                cod_mun, municipio, ig6_cod_poblado, ig6_lugar_poblado,
                                titular_edan_nombre, titular_edan_cui_anon,
                                personas_edan, menores_edan, hogar_sin_adulto_edan, es_agricola_edan,
                                viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct,
                                observaciones_campo, institucion_autora, geom
                            ) VALUES (
                                %s, %s, NULL, false, 'AMBIGUO_REQUIERE_REVISION', 1, %s::jsonb,
                                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                ST_SetSRID(ST_MakePoint(%s, %s), 32616)
                            );
                            """,
                            (
                                evento_id, lote_id, json.dumps(amb_json),
                                c0["cod_mun"], c0["municipio"], c0["ig6_cod_poblado"], c0["ig6_lugar_poblado"],
                                cr["nom_raw"][:120] or f"Registro EDAN #{cr['fila_num']}",
                                cr["cui_raw"][:40] or ("****MENOR****" if cui_excluded else f"****{cui_mid5_or_reason}****"),
                                cr["personas_edan"], cr["menores_edan"], cui_mid5_or_reason == "****MENOR****", cr["es_agricola_edan"],
                                cr["vv"]["cod"], cr["vv"]["pct"], cr["vi"]["cod"], cr["vi"]["pct"],
                                cr["vp"]["cod"], cr["vp"]["pct"], cr["va"]["cod"], cr["va"]["pct"],
                                f"Colisión <25m ({len(cands_lt25)} candidatos; CUI={'EXCLUIDO_' + cui_mid5_or_reason if cui_excluded else 'VALIDO'}). {cr['obs']}".strip(),
                                user["institucion"], cr["ux"], cr["uy"],
                            ),
                        )
                        raw_records_db.append((
                            lote_id, evento_id, cr["fila_num"], None, "AMBIGUO_REQUIERE_REVISION", None,
                            None, None, cr["cui_raw"][:60], cr["nom_raw"][:120],
                            cr["vv"]["cod"], cr["vv"]["pct"], cr["vi"]["cod"], cr["vi"]["pct"],
                            cr["vp"]["cod"], cr["vp"]["pct"], cr["va"]["cod"], cr["va"]["pct"],
                            cr["ux"], cr["uy"],
                        ))
                        continue

                elif len(cands_lt25) == 1:
                    matched_hogar = cands_lt25[0]
                    cui_hit = (not cui_excluded) and _cui_matches(cui_mid5_or_reason, matched_hogar.get("titular_cui_anon"))
                    metodo_final = "CASCADA_CUI_FUZZY_1A1" if (cui_hit or float(matched_hogar["similitud_fonetica"]) >= 0.70) else "CASCADA_ESPACIAL_UNICO_1A1"
                elif len(cands) >= 1:
                    # Vecino unico entre 25m y 50m con CUI o similitud compatible
                    cand0 = cands[0]
                    cui_hit = (not cui_excluded) and _cui_matches(cui_mid5_or_reason, cand0.get("titular_cui_anon"))
                    if cui_hit or (len(cands) == 1 and float(cand0["dist_m"]) <= 35.0):
                        matched_hogar = cand0
                        metodo_final = "CASCADA_CUI_FUZZY_1A1" if cui_hit else "CASCADA_ESPACIAL_UNICO_1A1"

                if matched_hogar:
                    hid = int(matched_hogar["hogar_id"])
                    occupied_hogares.add(hid)
                    cascada_1a1_count += 1
                    cur.execute(
                        """
                        INSERT INTO public.edan_hogares_consolidados (
                            evento_id, lote_edan_id, hogar_id_rsh, sin_linea_base_rsh, metodo_correlacion,
                            filas_intrahogar_consolidadas, cod_mun, municipio, ig6_cod_poblado, ig6_lugar_poblado,
                            personas_edan, menores_edan, hogar_sin_adulto_edan, es_agricola_edan,
                            viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct,
                            observaciones_campo, institucion_autora, geom
                        ) VALUES (
                            %s, %s, %s, false, %s, 1, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            ST_SetSRID(ST_MakePoint(%s, %s), 32616)
                        )
                        ON CONFLICT (evento_id, hogar_id_rsh) WHERE hogar_id_rsh IS NOT NULL DO UPDATE SET
                            viv_cod = GREATEST(public.edan_hogares_consolidados.viv_cod, EXCLUDED.viv_cod),
                            viv_pct = GREATEST(public.edan_hogares_consolidados.viv_pct, EXCLUDED.viv_pct),
                            ing_cod = GREATEST(public.edan_hogares_consolidados.ing_cod, EXCLUDED.ing_cod),
                            ing_pct = GREATEST(public.edan_hogares_consolidados.ing_pct, EXCLUDED.ing_pct),
                            prod_cod = GREATEST(public.edan_hogares_consolidados.prod_cod, EXCLUDED.prod_cod),
                            prod_pct = GREATEST(public.edan_hogares_consolidados.prod_pct, EXCLUDED.prod_pct),
                            alim_cod = GREATEST(public.edan_hogares_consolidados.alim_cod, EXCLUDED.alim_cod),
                            alim_pct = GREATEST(public.edan_hogares_consolidados.alim_pct, EXCLUDED.alim_pct),
                            actualizado_en = now();
                        """,
                        (
                            evento_id, lote_id, hid, metodo_final,
                            matched_hogar["cod_mun"], matched_hogar["municipio"],
                            matched_hogar["ig6_cod_poblado"], matched_hogar["ig6_lugar_poblado"],
                            matched_hogar["total_personas"], matched_hogar["menores_hogar"],
                            matched_hogar["hogar_sin_adulto_registrado"], matched_hogar["es_agricola_demo"],
                            cr["vv"]["cod"], cr["vv"]["pct"], cr["vi"]["cod"], cr["vi"]["pct"],
                            cr["vp"]["cod"], cr["vp"]["pct"], cr["va"]["cod"], cr["va"]["pct"],
                            cr["obs"] or f"Cascada 1:1 ({matched_hogar['dist_m']} m)", user["institucion"],
                            float(matched_hogar["utm_x"]), float(matched_hogar["utm_y"]),
                        ),
                    )
                    raw_records_db.append((
                        lote_id, evento_id, cr["fila_num"], None, metodo_final, hid,
                        None, None, cr["cui_raw"][:60], cr["nom_raw"][:120],
                        cr["vv"]["cod"], cr["vv"]["pct"], cr["vi"]["cod"], cr["vi"]["pct"],
                        cr["vp"]["cod"], cr["vp"]["pct"], cr["va"]["cod"], cr["va"]["pct"],
                        float(matched_hogar["utm_x"]), float(matched_hogar["utm_y"]),
                    ))
                else:
                    # 0 candidatos -> SIN_LINEA_BASE_RSH
                    sin_rsh_count += 1
                    geo_ref = _resolve_mun_poblado_for_point(cur, cr["ux"], cr["uy"], cr["mun_hint"])
                    cui_display = "****MENOR****" if cui_mid5_or_reason == "****MENOR****" else ("RESERVADO" if cui_mid5_or_reason == "RESERVADO" else (f"****{cui_mid5_or_reason}****" if not cui_excluded else "SIN_DATO"))
                    cur.execute(
                        """
                        INSERT INTO public.edan_hogares_consolidados (
                            evento_id, lote_edan_id, hogar_id_rsh, sin_linea_base_rsh, metodo_correlacion,
                            filas_intrahogar_consolidadas, cod_mun, municipio, ig6_cod_poblado, ig6_lugar_poblado,
                            titular_edan_nombre, titular_edan_cui_anon,
                            personas_edan, menores_edan, hogar_sin_adulto_edan, es_agricola_edan,
                            viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct,
                            observaciones_campo, institucion_autora, geom
                        ) VALUES (
                            %s, %s, NULL, true, 'SIN_LINEA_BASE_RSH', 1, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            ST_SetSRID(ST_MakePoint(%s, %s), 32616)
                        ) RETURNING edan_id;
                        """,
                        (
                            evento_id, lote_id,
                            geo_ref["cod_mun"], geo_ref["municipio"], geo_ref["ig6_cod_poblado"],
                            cr["pob_hint"] or geo_ref["ig6_lugar_poblado"],
                            cr["nom_raw"][:120] or f"Damnificado EDAN #{cr['fila_num']} [Sin RSH]",
                            cui_display,
                            cr["personas_edan"], cr["menores_edan"], cui_mid5_or_reason == "****MENOR****", cr["es_agricola_edan"],
                            cr["vv"]["cod"], cr["vv"]["pct"], cr["vi"]["cod"], cr["vi"]["pct"],
                            cr["vp"]["cod"], cr["vp"]["pct"], cr["va"]["cod"], cr["va"]["pct"],
                            cr["obs"] or "Sin línea base en public.rsh_hogares; candidato a levantamiento RSH.",
                            user["institucion"], cr["ux"], cr["uy"],
                        ),
                    )
                    new_edan_id = cur.fetchone()["edan_id"]
                    cur.execute(
                        """
                        INSERT INTO public.edan_integrantes_sin_rsh (edan_id, rol_parentesco, edad, es_menor, nombre_edan, cui_edan_anon)
                        VALUES (%s, 'Jefe Damnificado (EDAN)', 38, %s, %s, %s);
                        """,
                        (new_edan_id, cui_mid5_or_reason == "****MENOR****", cr["nom_raw"][:120] or f"Jefe EDAN #{new_edan_id}", cui_display),
                    )
                    if cr["menores_edan"] > 0:
                        cur.execute(
                            """
                            INSERT INTO public.edan_integrantes_sin_rsh (edan_id, rol_parentesco, edad, es_menor, nombre_edan, cui_edan_anon)
                            VALUES (%s, 'Menor Dependiente (EDAN)', 9, true, 'PROTEGIDO', '****MENOR****');
                            """,
                            (new_edan_id,),
                        )
                    raw_records_db.append((
                        lote_id, evento_id, cr["fila_num"], None, "SIN_LINEA_BASE_RSH", None,
                        None, None, cr["cui_raw"][:60], cr["nom_raw"][:120],
                        cr["vv"]["cod"], cr["vv"]["pct"], cr["vi"]["cod"], cr["vi"]["pct"],
                        cr["vp"]["cod"], cr["vp"]["pct"], cr["va"]["cod"], cr["va"]["pct"],
                        cr["ux"], cr["uy"],
                    ))

            if raw_records_db:
                cur.executemany(
                    """
                    INSERT INTO public.edan_boletas_crudas (
                        lote_edan_id, evento_id, fila_num, llave_recibida, tipo_llave_o1, hogar_id_resuelto,
                        personas_id_origen, rsh_pk_id_origen, cui_recibido, nombre_recibido,
                        viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct, geom
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        ST_SetSRID(ST_MakePoint(%s, %s), 32616)
                    );
                    """,
                    raw_records_db,
                )

            cur.execute(
                """
                UPDATE public.edan_lotes_ingesta
                SET empates_o1_exactos = %s,
                    consolidados_intrahogar_max = %s,
                    empates_cascada_1a1 = %s,
                    ambiguos_lt25m = %s,
                    sin_linea_base_rsh = %s
                WHERE lote_edan_id = %s;
                """,
                (empates_o1_rows, consolidados_max_count, cascada_1a1_count, ambiguos_count, sin_rsh_count, lote_id),
            )
            cur.execute(
                "UPDATE public.eventos_emergencia SET tiene_edan = true WHERE evento_id = %s AND estado <> 'CANCELADO_SIN_IMPACTO';",
                (evento_id,),
            )

    append_audit_event(
        user["username"],
        user["rol"],
        user["institucion"],
        "INGESTA_EDAN_FIDA",
        f"Lote {lote_id} ({filename}) en {evento_id}: O(1)={empates_o1_rows}, MAX_intrahogar={consolidados_max_count}, cascada={cascada_1a1_count}, ambiguos={ambiguos_count}, sin_rsh={sin_rsh_count}, cuarentena={quarantine_count}",
        user.get("ip_origen", "127.0.0.1"),
    )
    return {
        "lote_edan_id": lote_id,
        "evento_id": evento_id,
        "archivo": filename,
        "total_filas_leidas": len(df),
        "empates_o1_exactos": empates_o1_rows,
        "hogares_o1_unicos": len(o1_groups),
        "consolidados_intrahogar_max": consolidados_max_count,
        "empates_cascada_1a1": cascada_1a1_count,
        "ambiguos_lt25m": ambiguos_count,
        "sin_linea_base_rsh": sin_rsh_count,
        "cuarentena_filas": quarantine_count,
    }


def simulate_edan_match(req: EdanSimulateMatchRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            k_int = _clean_int_key(req.llave_o1)
            if k_int is not None:
                hit = _resolve_single_o1(cur, k_int, None, None, None)
                if hit:
                    h = hit["hogar"]
                    return {
                        "resultado": hit["metodo"],
                        "estado": "EMPATE_O1_EXACTO",
                        "hogar_id": h["hogar_id"],
                        "cod_mun": h["cod_mun"],
                        "ig6_lugar_poblado": h["ig6_lugar_poblado"],
                        "mensaje": f"✓ EMPATE MULTI-LLAVE O(1) ({hit['metodo']}={k_int}): Resuelto 1:1 a public.rsh_hogares.hogar_id={h['hogar_id']} ({h['ig6_lugar_poblado']}). Consolida MAX(0..3 y %) intrahogar si ingresan más integrantes.",
                        "candidatos": [],
                    }
                return {
                    "resultado": "LLAVE_O1_NO_ENCONTRADA",
                    "estado": "PASA_A_CASCADA",
                    "mensaje": f"⚠ La llave '{k_int}' no existe en rsh_hogares.hogar_id ni rsh_personas.(personas_id|id). Pasa a cascada espacial 1:1.",
                    "candidatos": [],
                }

            cui_excl, cui_info = _is_excluded_cui(req.cui_campo)
            # Resolver coordenada si se envio; si no, buscar un punto real multi-vivienda <25m en el municipio indicado
            if req.x and req.y:
                chk = validate_coordinate_pair(req.x, req.y)
                if not chk["valid"]:
                    return {
                        "resultado": chk["motivo"],
                        "estado": "CUARENTENA",
                        "mensaje": f"⛔ Coordenada inválida ({chk['motivo']}): enviada a cuarentena.",
                        "candidatos": [],
                    }
                if chk["srid"] == 4326:
                    cur.execute("SELECT ST_X(g) AS ux, ST_Y(g) AS uy FROM (SELECT ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), 32616) AS g) q;", (chk["x"], chk["y"]))
                    pt = cur.fetchone()
                    ux, uy = float(pt["ux"]), float(pt["uy"])
                else:
                    ux, uy = float(chk["x"]), float(chk["y"])
            else:
                # Usar punto real con colision <25m del municipio hint para demostrar defensa anti-colision
                cur.execute(
                    """
                    SELECT ST_X(h1.geom) + 3.0 AS ux, ST_Y(h1.geom) + 2.0 AS uy
                    FROM public.rsh_hogares h1
                    JOIN public.rsh_hogares h2 ON h2.cod_mun = h1.cod_mun AND h2.hogar_id <> h1.hogar_id AND ST_DWithin(h1.geom, h2.geom, 20.0)
                    WHERE h1.cod_mun = %s
                    LIMIT 1;
                    """,
                    (req.cod_mun_hint,),
                )
                pt_col = cur.fetchone()
                if not pt_col:
                    return {"resultado": "SIN_DATOS", "estado": "SIN_LINEA_BASE_RSH", "mensaje": "Sin coordenadas ni vecinos en rango.", "candidatos": []}
                ux, uy = float(pt_col["ux"]), float(pt_col["uy"])

            cands = _spatial_candidates_50m(cur, ux, uy, req.nombre_campo or "", set())
            cands_lt25 = [c for c in cands if float(c["dist_m"]) < 25.0]
            show_cui = user["rol"] != "visualizador"
            cands_clean = [
                {
                    "hogar_id": int(c["hogar_id"]),
                    "dist_m": float(c["dist_m"]),
                    "cui_anon": (c["titular_cui_anon"] or "SIN_DATO") if show_cui else "OCULTO_RBAC",
                    "pmt_clas": c["pmt_clas"],
                    "ig6_lugar_poblado": c["ig6_lugar_poblado"],
                    "similitud_fonetica": float(c["similitud_fonetica"]),
                }
                for c in cands_lt25[:5]
            ]

            if len(cands_lt25) >= 2:
                if not cui_excl:
                    strong = [c for c in cands_lt25 if _cui_matches(cui_info, c.get("titular_cui_anon")) and float(c["similitud_fonetica"]) >= 0.82]
                    if len(strong) == 1:
                        return {
                            "resultado": "CASCADA_CUI_FUZZY_1A1",
                            "estado": "EMPATE_CASCADA_1A1",
                            "hogar_id": strong[0]["hogar_id"],
                            "mensaje": f"✓ CASCADA 1:1 DESEMPATADA (<25m): Coincidencia CUI + Levenshtein ({strong[0]['similitud_fonetica']}) sobre Hogar #{strong[0]['hogar_id']} a {strong[0]['dist_m']} m.",
                            "candidatos": cands_clean,
                        }
                return {
                    "resultado": "AMBIGUO_REQUIERE_REVISION",
                    "estado": "AMBIGUO_REQUIERE_REVISION",
                    "mensaje": f"🛡️ LITERAL '{cui_info if cui_excl else 'COLISION_CUI'}' EXCLUIDO + {len(cands_lt25)} VECINOS RSH A <25m: Enviado a bandeja AMBIGUO_REQUIERE_REVISION evitando producto cartesiano falso.",
                    "candidatos": cands_clean,
                }
            if len(cands_lt25) == 1:
                c0 = cands_lt25[0]
                return {
                    "resultado": "CASCADA_ESPACIAL_UNICO_1A1" if cui_excl else "CASCADA_CUI_FUZZY_1A1",
                    "estado": "EMPATE_CASCADA_1A1",
                    "hogar_id": c0["hogar_id"],
                    "mensaje": f"✓ EMPATE 1:1 ÚNICO (<25m): Asignado a Hogar #{c0['hogar_id']} a {c0['dist_m']} m (Literal CUI excluido={cui_excl}).",
                    "candidatos": cands_clean,
                }
            return {
                "resultado": "SIN_LINEA_BASE_RSH",
                "estado": "SIN_LINEA_BASE_RSH",
                "mensaje": "🆕 SIN_LINEA_BASE_RSH: 0 hogares en public.rsh_hogares a <50m. Pasa a LFHE y DELTA como candidato a nuevo levantamiento RSH.",
                "candidatos": [],
            }


def list_ambiguous_and_batches(evento_id: str, cod_muns: List[str], user: Dict[str, Any]) -> Dict[str, Any]:
    is_vis = user["rol"] == "visualizador"
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT edan_id, evento_id, cod_mun, municipio, ig6_cod_poblado, ig6_lugar_poblado,
                       titular_edan_nombre, titular_edan_cui_anon, personas_edan, menores_edan,
                       viv_cod, viv_pct, ing_cod, ing_pct, prod_cod, prod_pct, alim_cod, alim_pct,
                       candidatos_lt25m_json, observaciones_campo, actualizado_en
                FROM public.edan_hogares_consolidados
                WHERE evento_id = %s
                  AND cod_mun = ANY(%s)
                  AND metodo_correlacion = 'AMBIGUO_REQUIERE_REVISION'
                ORDER BY edan_id ASC
                LIMIT 100;
                """,
                (evento_id, cod_muns),
            )
            amb_rows = cur.fetchall()

            cur.execute(
                """
                SELECT lote_edan_id, evento_id, archivo_origen, total_filas_leidas,
                       empates_o1_exactos, consolidados_intrahogar_max, empates_cascada_1a1,
                       ambiguos_lt25m, sin_linea_base_rsh, cuarentena_filas,
                       institucion_autora, creado_por, creado_en
                FROM public.edan_lotes_ingesta
                WHERE evento_id = %s
                ORDER BY creado_en DESC
                LIMIT 15;
                """,
                (evento_id,),
            )
            lotes = cur.fetchall()

    formatted_amb = []
    for r in amb_rows:
        cands = r["candidatos_lt25m_json"] or []
        if is_vis:
            formatted_amb.append({
                "edan_id": r["edan_id"],
                "cod_mun": r["cod_mun"],
                "municipio": r["municipio"],
                "ig6_lugar_poblado": r["ig6_lugar_poblado"],
                "personas_edan": r["personas_edan"],
                "rbac_masked": True,
                "candidatos": [],
            })
        else:
            # Cero iniciales por defecto; menores siempre protegidos
            cands_masked = []
            for c in cands:
                cui_c = str(c.get("cui_anon") or "SIN_DATO")
                cands_masked.append({
                    "hogar_id": c.get("hogar_id"),
                    "dist_m": c.get("dist_m"),
                    "cui_visible": "****MENOR****" if is_minor_protected(cui_c) else cui_c,
                    "pmt_clas": c.get("pmt_clas"),
                    "total_personas": c.get("total_personas"),
                    "ig6_lugar_poblado": c.get("ig6_lugar_poblado"),
                    "similitud_fonetica": c.get("similitud_fonetica"),
                })
            formatted_amb.append({
                "edan_id": r["edan_id"],
                "cod_mun": r["cod_mun"],
                "municipio": r["municipio"],
                "ig6_cod_poblado": r["ig6_cod_poblado"],
                "ig6_lugar_poblado": r["ig6_lugar_poblado"],
                "titular_visible": f"Boleta Ambigua #{r['edan_id']}",
                "cui_recibido": r["titular_edan_cui_anon"],
                "personas_edan": r["personas_edan"],
                "viv_cod": r["viv_cod"],
                "ing_cod": r["ing_cod"],
                "prod_cod": r["prod_cod"],
                "alim_cod": r["alim_cod"],
                "observaciones_campo": r["observaciones_campo"],
                "rbac_masked": False,
                "candidatos": cands_masked,
            })

    return {"total_ambiguos": len(amb_rows), "ambiguos": formatted_amb, "lotes": lotes}


def resolve_ambiguous_match(edan_id: int, req: ResolveAmbiguousRequest, user: Dict[str, Any]) -> Dict[str, Any]:
    if user["rol"] == "visualizador":
        raise PermissionError("RBAC: El rol 'visualizador' no puede resolver correlaciones EDAN.")

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM public.edan_hogares_consolidados WHERE edan_id = %s;",
                (edan_id,),
            )
            amb = cur.fetchone()
            if not amb:
                raise LookupError(f"Registro EDAN #{edan_id} no encontrado.")

            evento_id = amb["evento_id"]
            if req.action == "MARK_SIN_LINEA_BASE_RSH":
                cur.execute(
                    """
                    UPDATE public.edan_hogares_consolidados
                    SET hogar_id_rsh = NULL,
                        sin_linea_base_rsh = true,
                        metodo_correlacion = 'SIN_LINEA_BASE_RSH',
                        resuelto_por = %s,
                        resuelto_en = now(),
                        actualizado_en = now()
                    WHERE edan_id = %s;
                    """,
                    (user["username"], edan_id),
                )
                cur.execute(
                    """
                    INSERT INTO public.edan_integrantes_sin_rsh (edan_id, rol_parentesco, edad, es_menor, nombre_edan, cui_edan_anon)
                    SELECT %s, 'Jefe Damnificado (EDAN)', 40, false, COALESCE(%s, 'Damnificado EDAN'), COALESCE(%s, 'SIN_DATO')
                    WHERE NOT EXISTS (SELECT 1 FROM public.edan_integrantes_sin_rsh WHERE edan_id = %s);
                    """,
                    (edan_id, amb["titular_edan_nombre"], amb["titular_edan_cui_anon"], edan_id),
                )
                append_audit_event(
                    user["username"], user["rol"], user["institucion"],
                    "RESOLUCION_EDAN_SIN_RSH",
                    f"Boleta #{edan_id} ({evento_id}) clasificada manualmente como SIN_LINEA_BASE_RSH.",
                    user.get("ip_origen", "127.0.0.1"),
                )
                return {"edan_id": edan_id, "metodo_correlacion": "SIN_LINEA_BASE_RSH", "hogar_id_rsh": None}

            # CONFIRM_1A1
            cands = amb["candidatos_lt25m_json"] or []
            target_hid = req.target_hogar_id or (int(cands[0]["hogar_id"]) if cands else None)
            if not target_hid:
                raise ValueError("Debes indicar target_hogar_id para confirmar empate 1:1.")

            cur.execute(
                """
                SELECT hogar_id, cod_mun, municipio, ig6_cod_poblado, ig6_lugar_poblado,
                       total_personas, menores_hogar, hogar_sin_adulto_registrado, es_agricola_demo, geom
                FROM public.rsh_hogares
                WHERE hogar_id = %s;
                """,
                (target_hid,),
            )
            rh = cur.fetchone()
            if not rh:
                raise LookupError(f"Hogar RSH #{target_hid} no existe en public.rsh_hogares.")

            cur.execute(
                "SELECT edan_id FROM public.edan_hogares_consolidados WHERE evento_id = %s AND hogar_id_rsh = %s AND edan_id <> %s;",
                (evento_id, target_hid, edan_id),
            )
            existing = cur.fetchone()
            if existing:
                # Ya existia boleta para ese hogar: consolidar MAX intrahogar sobre el existente y eliminar la duplicada
                cur.execute(
                    """
                    UPDATE public.edan_hogares_consolidados
                    SET filas_intrahogar_consolidadas = filas_intrahogar_consolidadas + %s,
                        viv_cod = GREATEST(viv_cod, %s), viv_pct = GREATEST(viv_pct, %s),
                        ing_cod = GREATEST(ing_cod, %s), ing_pct = GREATEST(ing_pct, %s),
                        prod_cod = GREATEST(prod_cod, %s), prod_pct = GREATEST(prod_pct, %s),
                        alim_cod = GREATEST(alim_cod, %s), alim_pct = GREATEST(alim_pct, %s),
                        resuelto_por = %s, resuelto_en = now(), actualizado_en = now()
                    WHERE edan_id = %s;
                    """,
                    (
                        amb["filas_intrahogar_consolidadas"],
                        amb["viv_cod"], amb["viv_pct"], amb["ing_cod"], amb["ing_pct"],
                        amb["prod_cod"], amb["prod_pct"], amb["alim_cod"], amb["alim_pct"],
                        user["username"], existing["edan_id"],
                    ),
                )
                cur.execute("DELETE FROM public.edan_hogares_consolidados WHERE edan_id = %s;", (edan_id,))
            else:
                cur.execute(
                    """
                    UPDATE public.edan_hogares_consolidados
                    SET hogar_id_rsh = %s,
                        sin_linea_base_rsh = false,
                        metodo_correlacion = 'VALIDADO_MANUAL_1A1',
                        cod_mun = %s,
                        municipio = %s,
                        ig6_cod_poblado = %s,
                        ig6_lugar_poblado = %s,
                        personas_edan = %s,
                        menores_edan = %s,
                        hogar_sin_adulto_edan = %s,
                        es_agricola_edan = %s,
                        geom = %s,
                        resuelto_por = %s,
                        resuelto_en = now(),
                        actualizado_en = now()
                    WHERE edan_id = %s;
                    """,
                    (
                        target_hid, rh["cod_mun"], rh["municipio"], rh["ig6_cod_poblado"], rh["ig6_lugar_poblado"],
                        rh["total_personas"], rh["menores_hogar"], rh["hogar_sin_adulto_registrado"], rh["es_agricola_demo"],
                        rh["geom"], user["username"], edan_id,
                    ),
                )

    append_audit_event(
        user["username"], user["rol"], user["institucion"],
        "RESOLUCION_EMPATE_EDAN_1A1",
        f"Boleta EDAN #{edan_id} ({evento_id}) validada manualmente 1:1 contra public.rsh_hogares.hogar_id={target_hid}.",
        user.get("ip_origen", "127.0.0.1"),
    )
    return {"edan_id": edan_id, "metodo_correlacion": "VALIDADO_MANUAL_1A1", "hogar_id_rsh": target_hid}


def generate_sample_edan_xlsx(cod_muns: List[str]) -> bytes:
    """Generates a realistic EDAN/FIDA .xlsx test batch demonstrating O(1), MAX intrahogar, <25m anti-collision & SIN_LINEA_BASE_RSH."""
    muns = cod_muns or ["1607", "1909"]
    with get_conn() as conn:
        with conn.cursor() as cur:
            # 1) Hogar con >=2 integrantes para demostrar consolidacion MAX por personas_id y rsh_personas.id
            cur.execute(
                """
                SELECT rh.hogar_id, rh.cod_mun, rh.ig6_lugar_poblado, ST_X(rh.geom) AS x, ST_Y(rh.geom) AS y,
                       rp.id AS rsh_pk, rp.personas_id, rp.cui_anon
                FROM public.rsh_hogares rh
                JOIN public.rsh_personas rp ON rp.hogar_id = rh.hogar_id
                WHERE rh.cod_mun = ANY(%s) AND rh.total_personas >= 2
                ORDER BY rh.hogar_id, rp.id
                LIMIT 6;
                """,
                (muns,),
            )
            multi_rows = cur.fetchall()

            # 2) Par real <25m para demostrar AMBIGUO_REQUIERE_REVISION con ****MENOR****
            cur.execute(
                """
                SELECT h1.cod_mun, h1.ig6_lugar_poblado, ST_X(h1.geom) + 3.0 AS x, ST_Y(h1.geom) + 2.0 AS y
                FROM public.rsh_hogares h1
                JOIN public.rsh_hogares h2 ON h2.cod_mun = h1.cod_mun AND h2.hogar_id <> h1.hogar_id AND ST_DWithin(h1.geom, h2.geom, 20.0)
                WHERE h1.cod_mun = ANY(%s)
                LIMIT 1;
                """,
                (muns,),
            )
            amb_pt = cur.fetchone()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "FIDA_EDAN_Lote_Prueba"
    ws.append([
        "hogar_id", "personas_id", "id", "cod_mun", "ig6_lugar_poblado",
        "cui_anon", "nombre_campo", "utm16n_x", "utm16n_y",
        "dano_vivienda_0a3", "dano_ingresos_0a3", "dano_cultivos_activos_0a3", "dano_alimentacion_0a3",
        "observaciones_campo_sired",
    ])

    if multi_rows:
        hid0 = multi_rows[0]["hogar_id"]
        same_h = [r for r in multi_rows if r["hogar_id"] == hid0]
        if len(same_h) >= 2:
            r0, r1 = same_h[0], same_h[1]
            ws.append(["", r0["personas_id"], "", r0["cod_mun"], r0["ig6_lugar_poblado"], r0["cui_anon"], "Integrante 1", round(r0["x"], 2), round(r0["y"], 2), 1, 3, 0, 1, "Empate O(1) personas_id (fila 1 intrahogar)"])
            ws.append(["", "", r1["rsh_pk"], r1["cod_mun"], r1["ig6_lugar_poblado"], r1["cui_anon"], "Integrante 2", round(r1["x"], 2), round(r1["y"], 2), 3, 1, 2, 3, "Empate O(1) rsh_personas.id (consolida MAX intrahogar)"])
        else:
            r0 = multi_rows[0]
            ws.append([r0["hogar_id"], "", "", r0["cod_mun"], r0["ig6_lugar_poblado"], r0["cui_anon"], "Titular", round(r0["x"], 2), round(r0["y"], 2), 3, 2, 2, 3, "Empate O(1) hogar_id"])

    if amb_pt:
        ws.append(["", "", "", amb_pt["cod_mun"], amb_pt["ig6_lugar_poblado"], "****MENOR****", "Menor sin llave", round(amb_pt["x"], 2), round(amb_pt["y"], 2), 3, 2, 1, 3, "Exclusion MENOR + colision <25m -> AMBIGUO_REQUIERE_REVISION"])

    # Registro fuera de RSH -> SIN_LINEA_BASE_RSH
    ws.append(["", "", "", muns[0], "NUEVO ASENTAMIENTO CAMPO", "****77412****", "Damnificado Nuevo Campo", 209850.0, 1691250.0, 3, 3, 2, 3, "Sin linea base RSH -> SIN_LINEA_BASE_RSH"])

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
