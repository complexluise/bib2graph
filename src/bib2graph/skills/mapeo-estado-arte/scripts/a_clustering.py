# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "igraph>=0.11",
#     "leidenalg>=0.10",
#     "numpy>=1.26",
#     "pandas>=2.1",
#     "pyarrow>=14",
#     "pyyaml>=6",
# ]
# ///
"""
Artefacto A — Partición canónica + evidencia de calidad + centralidad intra-comunidad.

Entrada : exports/<red.tipo>/{nodos.csv,aristas.csv}  (b2g build + b2g export --format csv
                                       --fields …: comunidad Louvain, título completo,
                                       nº de referencias y citas por nodo, ADR 0065)
          analisis/_b2g/corpus.arrow  (solo si nodos.csv no trae title/n_references,
                                       p. ej. un export viejo sin --fields)
          config/metodo.yaml           (única fuente de verdad de los parámetros)
Salidas : analisis/clusters.csv              (id, comunidad, centralidades, metadata)
          analisis/clustering_evidencia.json (Q ponderada, nulo, barrido multisemilla,
                                              veredicto y, si falla, diagnóstico de remedios)
          analisis/particion_canonica.json   (algoritmo, γ, semilla, criterio, hashes)
          analisis/comunidades_resumen.json  (tamaño + obras centrales por comunidad)

Método (parámetros en config/metodo.yaml → clustering.*):
  1. Respeta la curación: descarta `curation_status == rejected` (y, con corpus.scope =
     accepted, se queda con semillas + aceptados), aunque el build se haya hecho con otro scope.
  2. (opc.) Normaliza el acople: salton = w/√(refs_i·refs_j); asociacion = w·2W/(s_i·s_j).
  3. Barrido multisemilla PRE-REGISTRADO: para cada γ en `resoluciones`, `n_semillas`
     corridas de Leiden (RBConfiguration). Se elige el γ de MÁXIMA Q ponderada mediana
     entre los que tienen ARI mediano entre semillas ≥ `ari_min_mediano` (def. 0.9).
     La partición canónica es la medoide (mayor ARI medio contra las otras semillas).
     `particion: b2g_louvain` reutiliza la columna `community` del build de bib2graph en su lugar.
  4. Q SIEMPRE ponderada (igraph `modularity(weights=…)`, γ=1). leidenalg `.modularity`
     no es comparable entre γ y subestima Q (0.49 vs 0.70 en un corpus real).
  5. Significancia vs. nulo (rewire que preserva grados, mismo γ) → z y p empírico.
  6. Gate: Q ≥ q_min, p < p_max, ARI ≥ ari_min, cluster mayor ≤ max_frac, k ≥ min.
     Si NO pasa: escribe todo, imprime el protocolo de remedios con un diagnóstico
     cuantitativo (min-weight 2/3, normalizaciones, solo aceptados) y sale con código 3.
     b_muestreo.py se niega a muestrear sobre una partición inválida.
  7. Centralidad intra-comunidad: PageRank + betweenness (pesos invertidos como distancia),
     normalizadas [0,1] por comunidad; compuesta = promedio.

Uso (desde la investigación; uv lee las dependencias del bloque PEP 723):
  uv run scripts/a_clustering.py . [--metodo config/metodo.yaml]
Códigos de salida: 0 partición válida · 3 partición inválida (no muestrear) · 1 error.
"""

from __future__ import annotations

import argparse
import itertools
import sys
from pathlib import Path

import igraph as ig
import leidenalg as la
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _comun import (
    CAMPOS_NODOS,
    CORPUS_ARROW,
    cargar_metodo,
    escribir_json,
    leer_corpus,
    leer_nodos,
    requerir_workspace,
    sha256_archivo,
    utf8_stdio,
)


# ---------------------------------------------------------------- carga
def cmd_build(cfg, *, scope=None, min_weight=None):
    """Comandos de bib2graph para reconstruir la red (se corren desde la investigación)."""
    c = cfg["corpus"]
    partes = ["b2g build", f"--scope {scope or c['scope']}"]
    if c.get("etiqueta"):
        partes.append(f"--tag {c['etiqueta']}")
    partes.append(f"--min-weight {min_weight or c['min_weight']}")
    return " ".join(partes) + f" && b2g export --format csv --fields {CAMPOS_NODOS}"


def refs_y_titulos(ws: Path, nodos: pd.DataFrame):
    """(n_refs, títulos) por id: de nodos.csv (--fields, ADR 0065) o, si no, del arrow."""
    if {"n_references", "title"} <= set(nodos.columns):
        nr = pd.to_numeric(nodos["n_references"], errors="coerce").fillna(0).astype(int)
        return (
            dict(zip(nodos["id"], nr, strict=True)),
            dict(zip(nodos["id"], nodos["title"], strict=True)),
        )
    if not (ws / CORPUS_ARROW).is_file():
        return None, {}
    corpus = leer_corpus(ws)
    n_refs = {
        r.id: len(r.references_id) if r.references_id is not None else 0
        for r in corpus[["id", "references_id"]].itertuples()
    }
    return n_refs, dict(zip(corpus["id"], corpus["title"], strict=True))


def filtrar_curacion(nodos: pd.DataFrame, scope: str):
    antes = len(nodos)
    if "curation_status" not in nodos.columns:
        return nodos, {"aviso": "nodos.csv sin curation_status: no se pudo filtrar"}
    st = nodos["curation_status"].astype(str)
    if scope == "accepted":
        seed = nodos.get("is_seed", pd.Series(False, index=nodos.index))
        seed = seed.astype(str).str.lower().isin(["true", "1"])
        keep = (st == "accepted") | (seed & (st != "rejected"))
    else:  # active (default) — nunca se clusteriza un rechazado
        keep = st != "rejected"
    return nodos[keep].copy(), {
        "scope": scope,
        "nodos_en_export": antes,
        "descartados_por_curacion": int((~keep).sum()),
    }


def construir_grafo(nodos, aristas, min_weight=1):
    ids = list(nodos["id"])
    pos = {v: i for i, v in enumerate(ids)}
    e, w = [], []
    for s, t, x in zip(
        aristas["source"], aristas["target"], aristas["weight"], strict=False
    ):
        if s in pos and t in pos and float(x) >= min_weight:
            e.append((pos[s], pos[t]))
            w.append(float(x))
    g = ig.Graph(n=len(ids), edges=e)
    g.vs["name"] = ids
    g.es["weight"] = w
    return g


def normalizar(g, modo: str, n_refs: dict | None):
    if modo in (None, "", "ninguna"):
        return g, None
    g = g.copy()
    w = np.array(g.es["weight"], dtype=float)
    if modo == "salton":
        if not n_refs:
            raise SystemExit(
                "ERROR: normalizacion=salton requiere n_references en nodos.csv "
                f"(b2g export --format csv --fields {CAMPOS_NODOS}) o el corpus.arrow "
                "(nº de referencias por paper)."
            )
        r = np.array([max(n_refs.get(n, 0), 1) for n in g.vs["name"]], dtype=float)
        src = np.array([e.source for e in g.es])
        tgt = np.array([e.target for e in g.es])
        g.es["weight"] = list(w / np.sqrt(r[src] * r[tgt]))
    elif modo == "asociacion":
        s = np.array(g.strength(weights="weight"), dtype=float)
        src = np.array([e.source for e in g.es])
        tgt = np.array([e.target for e in g.es])
        g.es["weight"] = list(w * (2 * w.sum()) / (s[src] * s[tgt]))
    else:
        raise SystemExit(f"ERROR: red.normalizacion desconocida: {modo}")
    return g, modo


# ---------------------------------------------------------------- clustering
def leiden(g, gamma: float, seed: int):
    return la.find_partition(
        g,
        la.RBConfigurationVertexPartition,
        weights="weight",
        resolution_parameter=gamma,
        seed=seed,
    ).membership


def q_w(g, memb) -> float:
    return float(g.modularity(memb, weights="weight")) if g.ecount() else 0.0


def frac_mayor(memb) -> float:
    return float(np.bincount(memb).max() / len(memb)) if len(memb) else 1.0


def k_grandes(memb, min_size) -> int:
    return int(sum(1 for c in np.bincount(memb) if c >= min_size))


def trivial(memb) -> bool:
    """Partición degenerada: una sola comunidad o todos los nodos sueltos."""
    k = len(set(memb))
    return k <= 1 or k == len(memb)


def ari(a, b) -> float:
    """ARI sin nan. Entre dos particiones triviales el ARI es 0/0 (indefinido): se toma
    1.0 si son la misma partición y 0.0 si no (convención de scikit-learn)."""
    v = float(ig.compare_communities(a, b, method="adjusted_rand"))
    if np.isfinite(v):
        return v
    return 1.0 if ig.compare_communities(a, b, method="vi") < 1e-12 else 0.0


def barrido(g, resoluciones, n_semillas, semilla0, min_size):
    filas, parts = [], {}
    for gm in resoluciones:
        mems = [leiden(g, gm, semilla0 + s) for s in range(n_semillas)]
        aris = [ari(a, b) for a, b in itertools.combinations(mems, 2)] or [1.0]
        qs = [q_w(g, m) for m in mems]
        parts[gm] = mems
        filas.append(
            {
                "gamma": gm,
                "Q_ponderada_mediana": round(float(np.median(qs)), 4),
                "ARI_mediano": round(float(np.median(aris)), 4),
                "ARI_min": round(float(np.min(aris)), 4),
                "k_mediano_grandes": float(
                    np.median([k_grandes(m, min_size) for m in mems])
                ),
                "frac_cluster_mayor_mediana": round(
                    float(np.median([frac_mayor(m) for m in mems])), 3
                ),
                # todas las semillas dan 1 comunidad (o todo suelto): el ARI no informa
                # estabilidad y esa γ no es candidata (no hay corrientes que estabilizar)
                "degenerada": all(trivial(m) for m in mems),
            }
        )
    return filas, parts


def no_degeneradas(filas):
    return [f for f in filas if not f.get("degenerada")]


def elegir_gamma(filas, ari_min):
    validas = [f for f in no_degeneradas(filas) if f["ARI_mediano"] >= ari_min]
    if not validas:
        return None
    return max(validas, key=lambda f: (f["Q_ponderada_mediana"], -f["gamma"]))["gamma"]


def ari_max_observado(filas):
    """Máximo ARI mediano entre las γ no degeneradas (None si todas lo son)."""
    vals = [f["ARI_mediano"] for f in no_degeneradas(filas)]
    return max(vals) if vals else None


def medoide(mems):
    if len(mems) == 1:
        return 0
    m = np.zeros((len(mems), len(mems)))
    for i, j in itertools.combinations(range(len(mems)), 2):
        m[i, j] = m[j, i] = ari(mems[i], mems[j])
    return int(np.argmax(m.sum(axis=1)))


def significancia_nula(g, gamma, q_obs, n, semilla0):
    qs, m = [], g.ecount()
    w0 = [float(x) for x in g.es["weight"]]
    rng = np.random.default_rng(semilla0)
    for i in range(n):
        gr = g.copy()
        gr.rewire(n=10 * m)  # preserva la secuencia de grados
        gr.es["weight"] = list(rng.permutation(w0))
        qs.append(q_w(gr, leiden(gr, gamma, semilla0 + i)))
    qs = np.array(qs)
    mu, sd = float(qs.mean()), float(qs.std())
    return {
        "nulo_media_Q": mu,
        "nulo_std_Q": sd,
        "z_score": (q_obs - mu) / sd if sd > 0 else float("inf"),
        "p_valor_empirico": float((qs >= q_obs).mean()),
        "n_remuestreos": n,
        "modelo": "rewire preservando grados (10·|E| swaps) + permutación de pesos; "
        "mismo γ; Q ponderada",
    }


def evaluar(g, cfg_cl, particion_memb=None):
    """Barrido + elección; devuelve dict con γ, partición y métricas (sin nulo)."""
    filas, parts = barrido(
        g,
        cfg_cl["resoluciones"],
        cfg_cl["n_semillas"],
        cfg_cl["semilla_aleatoria"],
        cfg_cl["min_tamano_cluster"],
    )
    gm = elegir_gamma(filas, cfg_cl["ari_min_mediano"])
    res = {"barrido": filas, "gamma": gm, "membership": None, "semilla": None}
    if particion_memb is not None:
        res["membership"] = particion_memb
    elif gm is not None:
        k = medoide(parts[gm])
        res["membership"], res["semilla"] = (
            parts[gm][k],
            cfg_cl["semilla_aleatoria"] + k,
        )
    fila = next((f for f in filas if f["gamma"] == gm), None)
    res["ARI_mediano"] = fila["ARI_mediano"] if fila else ari_max_observado(filas)
    if res["membership"] is not None:
        res["Q"] = q_w(g, res["membership"])
        res["frac_mayor"] = frac_mayor(res["membership"])
        res["k"] = k_grandes(res["membership"], cfg_cl["min_tamano_cluster"])
    return res


def veredicto(Q, p, ari, frac, k, u):
    fallas = []
    if u["q_min"] > Q:
        fallas.append(f"Q ponderada {Q:.3f} < {u['q_min']}")
    if p is not None and p >= u["p_max"]:
        fallas.append(f"p vs nulo {p:.3f} ≥ {u['p_max']}")
    if ari is None:
        fallas.append(
            "todas las γ del barrido dan una partición trivial (1 comunidad): "
            "la estabilidad no es medible"
        )
    elif ari < u["ari_min"]:
        fallas.append(f"ARI mediano {ari:.3f} < {u['ari_min']} (partición inestable)")
    if frac > u["max_frac_cluster_mayor"]:
        fallas.append(
            f"cluster mayor = {frac:.0%} de los nodos > {u['max_frac_cluster_mayor']:.0%} "
            "(un solo bloque, no hay corrientes)"
        )
    if k < u["min_comunidades"]:
        fallas.append(f"{k} comunidades ≥ min_tamano < {u['min_comunidades']}")
    return {"valida": not fallas, "fallas": fallas, "umbrales": u}


def diagnostico_remedios(nodos_todos, nodos_ok, aristas, cfg, n_refs):
    """Prueba los remedios del protocolo sin nulo (rápido) para orientar la decisión."""
    cl = cfg["clustering"]
    out = []

    def probar(nombre, nodos, mw, norm, comando):
        g = construir_grafo(nodos, aristas, mw)
        g = g.subgraph([v.index for v in g.vs if v.degree() > 0])
        if g.vcount() < 10 or g.ecount() == 0:
            out.append(
                {
                    "remedio": nombre,
                    "nodos": g.vcount(),
                    "nota": "red demasiado pequeña",
                }
            )
            return
        g, _ = normalizar(g, norm, n_refs)
        r = evaluar(g, cl)
        fila = {
            "remedio": nombre,
            "comando": comando,
            "nodos": g.vcount(),
            "aristas": g.ecount(),
            "gamma": r["gamma"],
            "ARI_mediano": r["ARI_mediano"],
        }
        if r["membership"] is not None:
            fila |= {
                "Q_ponderada": round(r["Q"], 4),
                "frac_cluster_mayor": round(r["frac_mayor"], 3),
                "k": r["k"],
            }
        out.append(fila)

    mw0 = int(cfg["corpus"]["min_weight"])
    for mw in (max(2, mw0 + 1), max(3, mw0 + 2)):
        probar(
            f"subir min-weight a {mw}",
            nodos_ok,
            mw,
            cfg["red"]["normalizacion"],
            f"{cmd_build(cfg, min_weight=mw)}  (y corpus.min_weight: {mw})",
        )
    for norm in ("salton", "asociacion"):
        if norm == cfg["red"]["normalizacion"] or (norm == "salton" and not n_refs):
            continue
        probar(
            f"normalizar acople ({norm})",
            nodos_ok,
            mw0,
            norm,
            f"red.normalizacion: {norm} en config/metodo.yaml",
        )
    if "curation_status" in nodos_todos.columns:
        acc = nodos_todos[nodos_todos["curation_status"].astype(str) == "accepted"]
        if len(acc) >= 10:
            probar(
                "restringir a aceptados",
                acc,
                mw0,
                cfg["red"]["normalizacion"],
                f"{cmd_build(cfg, scope='accepted')}  (y corpus.scope: accepted)",
            )
    return out


PROTOCOLO = """
================  PARTICIÓN INVÁLIDA — NO MUESTREAR  ================
Fallas: {fallas}

Protocolo (en orden; cada intento = nueva corrida de a_clustering.py, queda en la bitácora):
  1. Subir el umbral de acople: `b2g build --min-weight 2` (o 3) → `b2g export --format csv
     --fields …` y registrar `corpus.min_weight` en metodo.yaml.
  2. Normalizar el acople (red.normalizacion: salton | asociacion): neutraliza papers con
     listas de referencias enormes que pegan todo con todo.
  3. Restringir a lo curado: `b2g curate reject …`/`accept …`, `b2g curate dedup --apply`
     (versiones del mismo trabajo) y `b2g build --scope accepted` (corpus.scope: accepted),
     o una capa: `b2g curate tag --tag nucleo …` + `b2g build --tag nucleo`
     (corpus.etiqueta: nucleo). Un corpus con ruido de dominio no tiene corrientes.
  4. Cambiar de red: co-citación (`b2g chain --direction forward` + build; `red.tipo:
     cocitation`) o revisar la ecuación (suele ser un bloque AND demasiado genérico).
  5. Si nada funciona: declarar que el corpus NO tiene estructura de comunidades y reportar
     descriptivos (sin muestreo estratificado). Es un resultado, no un fracaso.
Diagnóstico rápido de remedios (sin nulo; ver clustering_evidencia.json → diagnostico):
{diag}
CHECKPOINT: muéstrale esto al usuario y decidan juntos el remedio antes de seguir.
=====================================================================
"""


# ---------------------------------------------------------------- centralidad
def centralidad_intra(g, comunidades):
    n = g.vcount()
    pr = np.zeros(n)
    bt = np.zeros(n)

    def norm(a):
        if a.size == 0 or a.max() == a.min():
            return np.zeros_like(a)
        return (a - a.min()) / (a.max() - a.min())

    for c in sorted(set(comunidades)):
        if c == -1:
            continue
        idx = [i for i in range(n) if comunidades[i] == c]
        sub = g.subgraph(idx)
        if sub.ecount():
            pr_c = np.array(sub.pagerank(weights="weight"))
            bt_c = np.array(
                sub.betweenness(weights=[1.0 / x for x in sub.es["weight"]])
            )
        else:
            pr_c = bt_c = np.zeros(sub.vcount())
        for k, i in enumerate(idx):
            pr[i], bt[i] = norm(pr_c)[k], norm(bt_c)[k]
    return pr, bt, (pr + bt) / 2.0


def filtrar_micro(membership, min_size):
    vals, counts = np.unique(membership, return_counts=True)
    tam = dict(zip(vals, counts, strict=False))
    orden = sorted((v for v in vals if tam[v] >= min_size), key=lambda v: -tam[v])
    remap = {v: i for i, v in enumerate(orden)}
    return [remap.get(m, -1) for m in membership]


# ---------------------------------------------------------------- main
def main():
    utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("workspace", type=Path)
    ap.add_argument("--metodo", type=Path, default=None, help="ruta a metodo.yaml")
    args = ap.parse_args()
    ws = requerir_workspace(args.workspace)
    cfg, proc = cargar_metodo(ws, args.metodo)
    cl, u = cfg["clustering"], cfg["clustering"]["umbrales"]
    out = ws / "analisis"
    out.mkdir(exist_ok=True)

    nodos_todos, aristas = leer_nodos(ws, cfg["red"]["tipo"])
    nodos, info_cur = filtrar_curacion(nodos_todos, cfg["corpus"]["scope"])
    print(
        f"Curación: scope={cfg['corpus']['scope']}, "
        f"{info_cur.get('descartados_por_curacion', 0)} nodos descartados (rechazados)"
    )

    n_refs, titulos = refs_y_titulos(ws, nodos_todos)

    g = construir_grafo(nodos, aristas, int(cfg["corpus"]["min_weight"]))
    if g.vcount() == 0 or g.ecount() == 0:
        raise SystemExit(
            f"ERROR: la red queda vacía ({g.vcount()} nodos, {g.ecount()} aristas) tras "
            f"filtrar curación (scope {cfg['corpus']['scope']}) y min_weight "
            f"{cfg['corpus']['min_weight']}. Revisa el build/export:\n  {cmd_build(cfg)}"
        )
    g, norm_usada = normalizar(g, cfg["red"]["normalizacion"], n_refs)
    comps = g.connected_components(mode="weak")
    print(
        f"Grafo: {g.vcount()} nodos, {g.ecount()} aristas, {len(comps)} componentes "
        f"(mayor: {max(comps.sizes())})"
    )

    # --- partición canónica
    b2g_memb = None
    if "community" in nodos.columns:
        cc = pd.to_numeric(nodos["community"], errors="coerce").fillna(-1).astype(int)
        b2g_memb = list(pd.factorize(cc)[0])
    if cl["particion"] == "b2g_louvain":
        if b2g_memb is None:
            raise SystemExit(
                "ERROR: particion=b2g_louvain pero nodos.csv no trae 'community'."
            )
        r = evaluar(g, cl, particion_memb=b2g_memb)
        algoritmo = (
            "Louvain de b2g build (python-louvain; random_state derivado del "
            "corpus_hash; resolución 1.0) — REUTILIZADA"
        )
        gamma = 1.0
    else:
        print(
            f"Barrido multisemilla: γ∈{cl['resoluciones']} × {cl['n_semillas']} semillas…"
        )
        r = evaluar(g, cl)
        algoritmo = (
            "Leiden RBConfiguration (leidenalg) — REEMPLAZA la partición Louvain de b2g"
        )
        gamma = r["gamma"]
    for f in r["barrido"]:
        print(
            f"  γ={f['gamma']:<5} Q_w={f['Q_ponderada_mediana']:.3f} ARI={f['ARI_mediano']:.3f} "
            f"k={f['k_mediano_grandes']:.0f} mayor={f['frac_cluster_mayor_mediana']:.0%}"
            + ("  (degenerada: 1 comunidad; no candidata)" if f["degenerada"] else "")
        )

    evidencia = {
        "metodo_yaml": proc,
        "curacion": info_cur,
        "red": {
            "tipo": cfg["red"]["tipo"],
            "normalizacion": norm_usada or "ninguna",
            "min_weight": cfg["corpus"]["min_weight"],
            "etiqueta": cfg["corpus"].get("etiqueta"),
        },
        "n_nodos": g.vcount(),
        "n_aristas": g.ecount(),
        "n_componentes": len(comps),
        "barrido_multisemilla": {
            "filas": r["barrido"],
            "n_semillas": cl["n_semillas"],
            "criterio_preregistrado": f"máx Q ponderada mediana entre γ con "
            f"ARI mediano ≥ {cl['ari_min_mediano']}; partición = medoide",
        },
    }
    if r["membership"] is None:
        degeneradas = [f["gamma"] for f in r["barrido"] if f.get("degenerada")]
        nota_deg = (
            f"; excluidas por dar 1 sola comunidad: γ {', '.join(map(str, degeneradas))}"
            if degeneradas
            else ""
        )
        if r["ARI_mediano"] is None:
            falla = (
                "todas las γ del barrido dan una sola comunidad: la red no tiene "
                "estructura de comunidades con esta configuración"
            )
        else:
            falla = (
                f"ningún γ alcanza ARI mediano ≥ {cl['ari_min_mediano']} "
                f"(máximo observado {r['ARI_mediano']:.3f}{nota_deg}): "
                "partición inestable"
            )
        ver = {"valida": False, "umbrales": u, "fallas": [falla]}
        evidencia |= {"algoritmo": algoritmo, "veredicto": ver}
        memb = leiden(g, 1.0, cl["semilla_aleatoria"])  # solo para diagnóstico/figuras
        q_obs, sig = q_w(g, memb), None
    else:
        memb, q_obs = r["membership"], r["Q"]
        print(
            f"Partición canónica: γ={gamma}, semilla={r['semilla']}, Q_w={q_obs:.4f}, "
            f"k={r['k']}, cluster mayor={r['frac_mayor']:.0%}"
        )
        print(f"Nulo ({cl['nulo_n_remuestreos']} remuestreos)…")
        sig = significancia_nula(
            g, gamma, q_obs, cl["nulo_n_remuestreos"], cl["semilla_aleatoria"]
        )
        print(f"  z={sig['z_score']:.2f}, p={sig['p_valor_empirico']:.3f}")
        ver = veredicto(
            q_obs, sig["p_valor_empirico"], r["ARI_mediano"], r["frac_mayor"], r["k"], u
        )
        evidencia |= {"algoritmo": algoritmo}

    comunidades = filtrar_micro(memb, cl["min_tamano_cluster"])
    n_com = len({c for c in comunidades if c != -1})
    comparacion = None
    if b2g_memb is not None:
        comparacion = {
            "Q_ponderada_louvain_b2g": round(q_w(g, b2g_memb), 4),
            "ARI_canonica_vs_louvain_b2g": round(ari(memb, b2g_memb), 4),
            "n_comunidades_louvain_b2g": len(set(b2g_memb)),
        }
    evidencia |= {
        "gamma": gamma,
        "semilla": r.get("semilla"),
        "modularidad_Q": q_obs,
        "modularidad_Q_tipo": "ponderada (igraph, γ=1)",
        "n_comunidades": n_com,
        "min_tamano_cluster": cl["min_tamano_cluster"],
        "frac_cluster_mayor": round(frac_mayor(memb), 4),
        "n_no_asignados": sum(1 for c in comunidades if c == -1),
        "significancia_vs_nulo": sig,
        "estabilidad_consenso": {
            "ARI_mediano": r["ARI_mediano"],
            "n_corridas": cl["n_semillas"],
        },
        "comparacion_b2g": comparacion,
        "veredicto": ver,
    }

    # --- centralidad + salidas
    pr, bt, comp = centralidad_intra(g, comunidades)
    meta = nodos.set_index("id")
    ids = g.vs["name"]

    def col(c):
        return [meta[c].get(i) if c in meta.columns else None for i in ids]

    df = pd.DataFrame(
        {
            "id": ids,
            "comunidad": comunidades,
            "pagerank_intra": pr,
            "betweenness_intra": bt,
            "centralidad_compuesta": comp,
            "label": [titulos.get(i) or meta["label"].get(i) for i in ids],
            "year": col("year"),
            "is_seed": col("is_seed"),
            "curation_status": col("curation_status"),
            "community_b2g": col("community"),
            "cited_by_count": col("cited_by_count"),
            "degree_centrality": col("degree_centrality"),
            "doi": col("doi"),
        }
    )
    df = df.sort_values(["comunidad", "centralidad_compuesta"], ascending=[True, False])
    df.to_csv(out / "clusters.csv", index=False, encoding="utf-8")

    resumen = {}
    for c in sorted({x for x in comunidades if x != -1}):
        sub = df[df.comunidad == c]
        resumen[str(c)] = {
            "tamano": len(sub),
            "anio_min": int(sub.year.min()) if sub.year.notna().any() else None,
            "anio_max": int(sub.year.max()) if sub.year.notna().any() else None,
            "obras_centrales": sub.head(8)[
                ["id", "label", "year", "centralidad_compuesta"]
            ].to_dict("records"),
        }
    escribir_json(out / "comunidades_resumen.json", resumen)

    escribir_json(
        out / "particion_canonica.json",
        {
            "algoritmo": algoritmo,
            "gamma": gamma,
            "semilla": r.get("semilla"),
            "criterio": evidencia["barrido_multisemilla"]["criterio_preregistrado"],
            "red": evidencia["red"],
            "curacion": info_cur,
            "metodo_yaml": proc,
            "exports_sha256": {
                p: sha256_archivo(ws / "exports" / cfg["red"]["tipo"] / p)
                for p in ("nodos.csv", "aristas.csv")
            },
            "script_sha256": sha256_archivo(Path(__file__)),
            "valida": ver["valida"],
            "nota": "Esta es LA partición del informe. La columna community del export de b2g "
            "(Louvain) queda como referencia en clusters.csv:community_b2g.",
        },
    )

    if not ver["valida"]:
        print("Diagnosticando remedios…")
        evidencia["diagnostico"] = diagnostico_remedios(
            nodos_todos, nodos, aristas, cfg, n_refs
        )
    escribir_json(out / "clustering_evidencia.json", evidencia)

    print(
        f"\nOK -> {out / 'clusters.csv'}\nOK -> {out / 'clustering_evidencia.json'}\n"
        f"OK -> {out / 'particion_canonica.json'}\nOK -> {out / 'comunidades_resumen.json'}"
    )
    if comparacion:
        print(
            f"Louvain de b2g: Q_w={comparacion['Q_ponderada_louvain_b2g']:.3f}, "
            f"ARI vs canónica={comparacion['ARI_canonica_vs_louvain_b2g']:.3f}"
        )
    if not ver["valida"]:

        def linea(d):
            if "Q_ponderada" not in d:
                a = d.get("ARI_mediano")
                return (
                    f"  - {d['remedio']}: {d.get('nodos')} nodos → sin γ estable "
                    f"(ARI máx {'—' if a is None else f'{a:.3f}'}) {d.get('nota', '')}"
                )
            pasa = (
                d["Q_ponderada"] >= u["q_min"]
                and d["ARI_mediano"] >= u["ari_min"]
                and d["frac_cluster_mayor"] <= u["max_frac_cluster_mayor"]
                and d["k"] >= u["min_comunidades"]
            )
            return (
                f"  - {d['remedio']}: {d['nodos']} nodos, γ={d['gamma']}, Q_w={d['Q_ponderada']:.3f}, "
                f"ARI={d['ARI_mediano']:.3f}, mayor={d['frac_cluster_mayor']:.0%}, k={d['k']} "
                f"→ {'CANDIDATO (falta nulo)' if pasa else 'no alcanza'}\n      {d['comando']}"
            )

        diag = (
            "\n".join(linea(d) for d in evidencia["diagnostico"])
            or "  (sin remedios probables)"
        )
        print(PROTOCOLO.format(fallas="; ".join(ver["fallas"]), diag=diag))
        sys.exit(3)
    print(
        "\nVeredicto: partición VÁLIDA. CHECKPOINT: lee comunidades_resumen.json, "
        "interpreta cada corriente y valídalo con el usuario antes de muestrear."
    )


if __name__ == "__main__":
    main()
