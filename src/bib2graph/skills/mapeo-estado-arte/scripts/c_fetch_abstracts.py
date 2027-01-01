# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "pandas>=2.1",
#     "pyarrow>=14",
#     "pyyaml>=6",
# ]
# ///
"""
Artefacto C (parte 1/2) — Reúne abstract + metadata de los papers muestreados.

Fuente: analisis/_b2g/corpus.arrow, exportado OFFLINE por
  b2g export --format arrow --scope active --no-network --out-dir analisis/_b2g
(una sola llamada; trae abstract, autores, venue, idioma, referencias y curación).
Fallback (si no hay arrow): `b2g read show --id <id> --json` por paper (lento).
Nunca se abre library.duckdb.

Entrada : analisis/muestra.csv
Salida  : analisis/muestra_datos.json + cobertura de abstract por cluster y estrato.

Uso:
  uv run scripts/c_fetch_abstracts.py .     (desde la investigación; deps en el bloque PEP 723)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _comun import (
    CORPUS_ARROW,
    b2g,
    escribir_json,
    leer_corpus,
    leer_csv_requerido,
    requerir_workspace,
    utf8_stdio,
)


def _lista(x):
    if x is None:
        return []
    try:
        return [str(v) for v in list(x)]
    except TypeError:
        return [str(x)]


def _s(v):
    """None para None/NaN (pandas convierte los nulos de texto en NaN)."""
    return None if v is None or (isinstance(v, float) and v != v) else v


def _anio(*vals):
    for v in vals:
        if v is not None and not pd.isna(v):
            return int(v)
    return None


#: Primer conteo de citas presente (``0`` es un valor), o ``None``: misma regla que ``_anio``.
_citas = _anio


def main():
    utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("workspace", type=Path)
    args = ap.parse_args()
    ws = requerir_workspace(args.workspace)
    ana = ws / "analisis"
    muestra = leer_csv_requerido(
        ana / "muestra.csv",
        "uv run scripts/b_muestreo.py .  (Artefacto B)",
        ("id", "comunidad", "estrato_muestreo", "centralidad_compuesta"),
    )
    if muestra.empty:
        raise SystemExit(
            f"ERROR: {ana / 'muestra.csv'} está vacía: rehacé el muestreo."
        )

    corpus = leer_corpus(ws).set_index("id") if (ws / CORPUS_ARROW).is_file() else None
    if corpus is None:
        print(f"AVISO: no hay {CORPUS_ARROW}; uso `b2g read show` por paper (lento).")
    citas = {}
    cl = ana / "clusters.csv"
    if cl.is_file():
        c = pd.read_csv(cl, encoding="utf-8")
        if "cited_by_count" in c.columns:
            citas = c.set_index("id")["cited_by_count"].dropna().to_dict()

    datos, faltan = [], []
    for _, row in muestra.iterrows():
        pid = row["id"]
        if corpus is not None and pid in corpus.index:
            fila = corpus.loc[pid]
            d = {
                k: _s(v) if not hasattr(v, "__len__") or isinstance(v, str) else v
                for k, v in (fila.iloc[0] if isinstance(fila, pd.DataFrame) else fila)
                .to_dict()
                .items()
            }
        elif corpus is None:
            d = b2g(ws, "read", "show", "--id", pid).get("data") or {}
        else:
            d = {}
            faltan.append(pid)
        datos.append(
            {
                "id": pid,
                "comunidad": int(row["comunidad"]),
                "estrato_muestreo": row["estrato_muestreo"],
                "centralidad_compuesta": float(row["centralidad_compuesta"]),
                "title": d.get("title") or _s(row.get("label")) or "",
                "year": _anio(d.get("year"), row.get("year")),
                "doi": d.get("doi") or _s(row.get("doi")),
                "venue": d.get("source"),
                "language": d.get("language"),
                "authors": _lista(d.get("authors_raw")),
                "curation_status": d.get("curation_status"),
                # citas: columna `cited_by_count` del arrow (citas globales del
                # proveedor, ADR 0072); si falta, la de nodos.csv vía clusters.csv.
                "citas_openalex": _citas(d.get("cited_by_count"), citas.get(pid)),
                "work_type": d.get("work_type"),
                "n_referencias": len(_lista(d.get("references_id"))),
                "abstract": (d.get("abstract") or "").strip(),
            }
        )
    if faltan:
        print(
            f"AVISO: {len(faltan)} ids de la muestra no están en corpus.arrow "
            f"(¿exportaste con otro --scope?): {faltan[:5]}…"
        )

    escribir_json(ana / "muestra_datos.json", datos)
    df = pd.DataFrame(datos)
    df["tiene_abstract"] = df["abstract"].str.len() > 0
    print(f"Papers en muestra: {len(df)}")
    print(
        f"Con abstract: {df.tiene_abstract.sum()} ({100 * df.tiene_abstract.mean():.0f}%)"
    )
    print("\nCobertura de abstract por cluster / estrato:")
    print(df.groupby(["comunidad"])["tiene_abstract"].agg(["sum", "count"]).to_string())
    print(
        df.groupby(["estrato_muestreo"])["tiene_abstract"]
        .agg(["sum", "count"])
        .to_string()
    )
    print(f"\nOK -> {ana / 'muestra_datos.json'}")
    print(
        "CHECKPOINT: ahora el LLM LEE cada abstract y autora analisis/extracciones.json "
        "(no por regex ni plantillas). Sin abstract → ficha title-only, confianza baja."
    )


if __name__ == "__main__":
    main()
