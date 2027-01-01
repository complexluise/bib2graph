# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "numpy>=1.26",
#     "pandas>=2.1",
#     "pyarrow>=14",
#     "pyyaml>=6",
# ]
# ///
"""
Artefacto B — Muestreo estratificado por comunidad × centralidad (+ estrato dirigido).

Entrada : analisis/clusters.csv, analisis/clustering_evidencia.json (Artefacto A)
          analisis/_b2g/corpus.arrow (solo para el estrato dirigido: títulos completos y
                                      papers FUERA de la red, p. ej. clásicos sin referencias)
          config/metodo.yaml → muestreo.*
Salida  : analisis/muestra.csv       (id, comunidad, estrato_muestreo, motivo, …)
          analisis/muestra_meta.json (parámetros, asignación, semilla, advertencias)

Diseño:
  - GATE: si clustering_evidencia.json → veredicto.valida es false, NO muestrea (exit 3).
    Solo con --aceptar-particion-debil "<justificación>" (queda registrada y sale en el reporte).
  - Estrato primario = comunidad; asignación proporcional con PISO por cluster.
  - Estrato secundario = terciles de centralidad (núcleo / medio / periferia).
  - Dedup por (título normalizado, año) antes de muestrear: red de seguridad; el dedup
    de fondo es `b2g curate dedup --apply` ANTES del build (ADR 0070).
  - Estrato "dirigido" (opcional, fuera del azar): una etiqueta de curación
    (`b2g curate tag --tag dirigido …`, ADR 0069), ids de un CSV y/o regex sobre el
    título (metaanálisis, revisiones, clásicos). Se registra como estrato propio.
  - Nunca entra un paper rechazado (curation_status == rejected).
  - Semilla fija → reproducible.

Uso (desde la investigación; uv lee las dependencias del bloque PEP 723):
  uv run scripts/b_muestreo.py . [--metodo …] [--aceptar-particion-debil "motivo"]
Flags --n-total/--piso/--seed pisan metodo.yaml (y quedan registrados en muestra_meta.json).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _comun import (
    CORPUS_ARROW,
    cargar_metodo,
    escribir_json,
    leer_corpus,
    leer_csv_requerido,
    leer_etiqueta,
    leer_json_requerido,
    requerir,
    requerir_workspace,
    utf8_stdio,
)

TERCILES = ["nucleo", "medio", "periferia"]


def asignar_por_cluster(sizes: dict, n_total: int, piso: int) -> dict:
    total = sum(sizes.values())
    asign = {c: max(piso, round(n / total * n_total)) for c, n in sizes.items()}
    return {c: min(asign[c], sizes[c]) for c in sizes}


def repartir_en_terciles(n_c: int) -> list[int]:
    base, resto = divmod(n_c, 3)
    return [base + (1 if i < resto else 0) for i in range(3)]


def tercil_de(rango_rel: float) -> str:
    return (
        "nucleo"
        if rango_rel >= 2 / 3
        else "medio"
        if rango_rel >= 1 / 3
        else "periferia"
    )


def norm_titulo(s) -> str:
    return re.sub(r"\W+", " ", str(s)).strip().lower()


def estrato_dirigido(ws, cfg_dir, corpus, clusters, ya):
    """Filas del estrato dirigido (etiqueta, ids_csv y/o patron_titulo).

    Sin rechazados ni repetidos. Los papers etiquetados pueden estar FUERA de la red
    (comunidad -1): p. ej. clásicos materializados con `b2g chain --direction backward
    --materialize` y etiquetados con `b2g curate tag`.
    """
    etiquetados = None
    if cfg_dir.get("etiqueta"):
        etiquetados = leer_etiqueta(ws, cfg_dir["etiqueta"])
        corpus = (
            etiquetados
            if corpus is None
            else pd.concat([corpus, etiquetados]).drop_duplicates("id")
        )
    if corpus is None:
        raise SystemExit(
            f"ERROR: el estrato dirigido necesita {CORPUS_ARROW} "
            "(b2g export --format arrow --scope active --no-network --out-dir "
            "analisis/_b2g)."
        )
    corpus = corpus[corpus["curation_status"].astype(str) != "rejected"]
    ids_corpus = set(corpus["id"])
    com = clusters.set_index("id")["comunidad"].to_dict()
    cen = clusters.set_index("id")["centralidad_compuesta"].to_dict()
    por_doi = {
        str(d).lower(): i
        for i, d in zip(corpus["id"], corpus["doi"], strict=True)
        if isinstance(d, str) and d
    }
    elegidos: dict[str, str] = {}
    if etiquetados is not None:
        for pid in etiquetados["id"]:
            if pid in ids_corpus:
                elegidos.setdefault(pid, f"lista etiqueta '{cfg_dir['etiqueta']}'")
    if cfg_dir.get("ids_csv"):
        p = requerir(
            ws / cfg_dir["ids_csv"],
            "un CSV con columna `id` o `doi` (+ opcional `motivo`); ruta en "
            "metodo.yaml → muestreo.dirigido.ids_csv",
        )
        tabla = pd.read_csv(p, encoding="utf-8-sig")
        for _, r in tabla.iterrows():
            pid = r.get("id") if "id" in tabla.columns else None
            if (pid is None or pid not in ids_corpus) and "doi" in tabla.columns:
                pid = por_doi.get(
                    str(r["doi"]).lower().removeprefix("https://doi.org/")
                )
            if pid in ids_corpus:
                elegidos.setdefault(
                    pid, str(r.get("motivo") or f"lista dirigida ({p.name})")
                )
    if cfg_dir.get("patron_titulo"):
        rx = re.compile(cfg_dir["patron_titulo"], re.I)
        for pid, t in zip(corpus["id"], corpus["title"], strict=False):
            if t and rx.search(str(t)):
                elegidos.setdefault(
                    pid, f"título coincide con /{cfg_dir['patron_titulo']}/"
                )
    meta = corpus.set_index("id")
    filas = []
    for pid, motivo in elegidos.items():
        if pid in ya:
            continue
        filas.append(
            {
                "id": pid,
                "comunidad": int(com.get(pid, -1)),
                "estrato_muestreo": "dirigido",
                "centralidad_compuesta": round(float(cen.get(pid, 0.0)), 4),
                "year": meta.at[pid, "year"],
                "label": meta.at[pid, "title"],
                "doi": meta.at[pid, "doi"],
                "motivo": f"dirigido · {motivo}",
            }
        )
    # prioridad: los que vienen de una lista explícita (etiqueta o CSV), luego centralidad
    filas.sort(
        key=lambda f: (
            not f["motivo"].startswith("dirigido · lista"),
            -f["centralidad_compuesta"],
        )
    )
    return filas[: int(cfg_dir.get("max") or 20)]


def main():
    utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("workspace", type=Path)
    ap.add_argument("--metodo", type=Path)
    ap.add_argument("--n-total", type=int)
    ap.add_argument("--piso", type=int)
    ap.add_argument("--seed", type=int)
    ap.add_argument(
        "--aceptar-particion-debil",
        metavar="JUSTIFICACION",
        help="muestrear aunque la partición no pase el gate (queda registrado)",
    )
    args = ap.parse_args()
    ws = requerir_workspace(args.workspace)
    cfg, proc = cargar_metodo(ws, args.metodo)
    m = cfg["muestreo"]
    n_total = args.n_total or m["n_total"]
    piso = args.piso or m["piso_min_por_cluster"]
    seed = args.seed if args.seed is not None else m["semilla_aleatoria"]
    rng = np.random.default_rng(seed)
    ana = ws / "analisis"

    a_cmd = "uv run scripts/a_clustering.py .  (Artefacto A)"
    evid = leer_json_requerido(ana / "clustering_evidencia.json", a_cmd)
    ver = evid.get("veredicto", {"valida": True, "fallas": []})
    if not ver.get("valida", False):
        if not args.aceptar_particion_debil:
            print(
                "NO SE MUESTREA: la partición no pasó el gate de a_clustering.py:\n  - "
                + "\n  - ".join(ver.get("fallas", []))
                + "\nAplicá el protocolo de remedios (SKILL.md) o, si el usuario lo decide "
                'explícitamente, --aceptar-particion-debil "<justificación>".'
            )
            sys.exit(3)
        print(
            f"AVISO: muestreando sobre partición débil. Justificación registrada: "
            f"{args.aceptar_particion_debil}"
        )

    df = leer_csv_requerido(
        ana / "clusters.csv",
        a_cmd,
        ("id", "comunidad", "centralidad_compuesta", "label", "year", "doi"),
    )
    if df.empty or not (df.comunidad != -1).any():
        raise SystemExit(
            f"ERROR: {ana / 'clusters.csv'} no tiene papers asignados a una comunidad "
            "(todos -1): no hay nada que muestrear. Revisá el gate de a_clustering.py."
        )
    clusters_todos = df.copy()
    if "curation_status" in df.columns:
        df = df[df.curation_status.astype(str) != "rejected"]
    df = df[df.comunidad != -1].copy()
    df["_lbl"] = df["label"].map(norm_titulo)
    n_antes = len(df)
    df = df.sort_values("centralidad_compuesta", ascending=False).drop_duplicates(
        subset=["_lbl", "year"], keep="first"
    )
    n_dups = n_antes - len(df)

    sizes = df.groupby("comunidad").size().to_dict()
    asign = asignar_por_cluster(sizes, n_total, piso)

    filas = []
    for c, sub in df.groupby("comunidad"):
        sub = sub.sort_values("centralidad_compuesta", ascending=False).reset_index(
            drop=True
        )
        k = len(sub)
        sub["_tercil"] = [tercil_de(1 - i / max(k - 1, 1)) for i in range(k)]
        cupos = dict(zip(TERCILES, repartir_en_terciles(asign[c]), strict=False))
        for t in TERCILES:
            pool = sub[sub._tercil == t]
            kk = min(cupos[t], len(pool))
            if kk > 0:
                for _, r in pool.sample(
                    n=kk, random_state=int(rng.integers(1_000_000_000))
                ).iterrows():
                    filas.append(
                        {
                            "id": r["id"],
                            "comunidad": int(c),
                            "estrato_muestreo": t,
                            "centralidad_compuesta": round(
                                float(r["centralidad_compuesta"]), 4
                            ),
                            "year": r["year"],
                            "label": r["label"],
                            "doi": r["doi"],
                            "motivo": f"cluster {c} ({sizes[c]} papers) · tercil {t}",
                        }
                    )

    dirigidos = []
    if any(m["dirigido"].get(k) for k in ("etiqueta", "ids_csv", "patron_titulo")):
        corpus = leer_corpus(ws) if (ws / CORPUS_ARROW).is_file() else None
        dirigidos = estrato_dirigido(
            ws,
            m["dirigido"],
            corpus,
            clusters_todos,
            {f["id"] for f in filas},
        )
        filas += dirigidos

    orden = {t: i for i, t in enumerate([*TERCILES, "dirigido"])}
    muestra = pd.DataFrame(filas)
    muestra = muestra.sort_values(
        ["comunidad", "estrato_muestreo"],
        key=lambda s: s.map(orden) if s.name == "estrato_muestreo" else s,
    )
    muestra.to_csv(ana / "muestra.csv", index=False, encoding="utf-8")
    escribir_json(
        ana / "muestra_meta.json",
        {
            "metodo_yaml": proc,
            "n_total_objetivo": n_total,
            "piso": piso,
            "semilla": seed,
            "asignacion_por_cluster": {str(k): int(v) for k, v in asign.items()},
            "n_estratificada": len(filas) - len(dirigidos),
            "n_dirigida": len(dirigidos),
            "duplicados_descartados": n_dups,
            "dirigido_cfg": m["dirigido"],
            "particion_debil_aceptada": args.aceptar_particion_debil,
        },
    )

    print(
        f"Muestra: {len(muestra)} papers ({len(filas) - len(dirigidos)} estratificados + "
        f"{len(dirigidos)} dirigidos) de {len(df)} (dedup: −{n_dups}) en {len(sizes)} clusters"
    )
    print("Asignación por cluster:", asign)
    print(muestra.groupby(["comunidad", "estrato_muestreo"]).size().to_string())
    print(f"\nOK -> {ana / 'muestra.csv'}\nOK -> {ana / 'muestra_meta.json'}")


if __name__ == "__main__":
    main()
