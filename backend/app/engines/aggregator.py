from typing import Any, Dict, List
from app.db import get_conn

ALLOWED_OPS = {"SUM", "COUNT", "COUNT_GT0", "AVG", "MIN", "MAX", "PCT"}


def run_rsh_dynamic_aggregator(rows: List[Dict[str, Any]], op: str) -> List[Dict[str, Any]]:
    """Introspects public.metadatos_columnas_rsh + information_schema and computes 7 aggregation ops."""
    op_norm = op.upper() if op.upper() in ALLOWED_OPS else "SUM"
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT m.columna_key, m.tabla_fuente, m.columna_sql, m.etiqueta_ui, m.unidad, m.es_dato_simulado
                FROM public.metadatos_columnas_rsh m
                WHERE m.columna_key = 'total_personas'
                   OR EXISTS (
                       SELECT 1 FROM information_schema.columns c
                       WHERE c.table_schema = 'public'
                         AND c.table_name = 'rsh_hogares'
                         AND c.column_name = m.columna_key
                   )
                ORDER BY m.es_dato_simulado ASC, m.columna_key ASC;
                """
            )
            meta_cols = cur.fetchall()

    n = len(rows)
    out: List[Dict[str, Any]] = []
    for col in meta_cols:
        key = col["columna_key"]
        # Use personas_reales (from JOIN public.rsh_personas) when aggregating total_personas
        row_key = "personas_reales" if key == "total_personas" else key
        vals = [float(r.get(row_key) or 0.0) for r in rows]
        if n == 0:
            formatted = "0"
            raw_val = 0.0
        elif op_norm == "SUM":
            raw_val = sum(vals)
            formatted = f"{raw_val:,.1f}" if key == "ha_cultivo_demo" else f"{round(raw_val):,}"
        elif op_norm == "COUNT":
            raw_val = float(n)
            formatted = f"{n:,}"
        elif op_norm == "COUNT_GT0":
            raw_val = float(sum(1 for v in vals if v > 0))
            formatted = f"{int(raw_val):,}"
        elif op_norm == "AVG":
            raw_val = sum(vals) / n
            formatted = f"{raw_val:,.1f}"
        elif op_norm == "MIN":
            raw_val = min(vals)
            formatted = f"{raw_val:,.1f}" if key == "ha_cultivo_demo" else f"{round(raw_val):,}"
        elif op_norm == "MAX":
            raw_val = max(vals)
            formatted = f"{raw_val:,.1f}" if key == "ha_cultivo_demo" else f"{round(raw_val):,}"
        else:  # PCT
            gt0 = sum(1 for v in vals if v > 0)
            raw_val = (gt0 / n) * 100.0
            formatted = f"{round(raw_val)}%"

        out.append(
            {
                "columna_key": key,
                "etiqueta_ui": col["etiqueta_ui"],
                "tabla_fuente": col["tabla_fuente"],
                "unidad": "" if op_norm == "PCT" else col["unidad"],
                "es_dato_simulado": bool(col["es_dato_simulado"]),
                "valor": round(raw_val, 2),
                "valor_formateado": formatted,
            }
        )
    return out
