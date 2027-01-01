# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "igraph>=0.11",
#     "markdown>=3.5",
#     "matplotlib>=3.8",
#     "numpy>=1.26",
#     "pandas>=2.1",
#     "pyarrow>=14",
#     "pyyaml>=6",
# ]
# ///
"""
Artefacto E — Reporte del estado del arte con figuras tipo-paper (entrega LOCAL).

Consume los artefactos A–D y produce, dentro del workspace:
  reporte/figuras/*.png
  reporte/estado-del-arte.md     (ensamblado, con figuras y tablas)
  reporte/estado-del-arte.html   (HTML autónomo: figuras embebidas, abre con doble clic)

Nada está escrito a mano para un proyecto: título, pregunta, idiomas, chaining, ecuaciones,
Q, % de abstracts, rótulo de relevancia… salen de metodo.yaml, pidt.json,
clustering_evidencia.json, muestra_meta.json, fichas.jsonl y analisis/_b2g/status.json
(`b2g status --json`: ecuaciones, total y el bloque `health` —cobertura de abstract/DOI,
idiomas, duplicados probables—, ADR 0066).

Precondiciones (se verifican):
  - snapshot del corpus en snapshots/ (b2g snapshot create --label informe-v1; cada
    snapshot va a su carpeta y nunca pisa uno anterior) — trazabilidad. Sin snapshot
    el script se niega (override: --sin-snapshot, queda escrito en el reporte).
  - partición válida o aceptada explícitamente (muestra_meta.json).

Figuras: fig1 red por comunidad (paleta de N categorías + rótulos Ck sobre el mapa),
fig2 tamaño y muestreo, fig3 centralidad, fig4 evolución temporal, fig5 tensiones.

Uso (desde la investigación; uv lee las dependencias del bloque PEP 723):
  uv run scripts/e_reporte.py . [--metodo …] [--sin-snapshot]
"""

from __future__ import annotations

import argparse
import base64
import colorsys
import html
import json
import random
import re
import sys
import textwrap
from datetime import datetime
from pathlib import Path

import igraph as ig
import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _comun import (
    CAMPOS_NODOS,
    CORPUS_ARROW,
    cargar_metodo,
    cargar_pidt,
    leer_corpus,
    leer_csv_requerido,
    leer_json_requerido,
    leer_jsonl_requerido,
    leer_status,
    requerir,
    requerir_workspace,
    sha256_archivo,
    utf8_stdio,
)


# ---------------------------------------------------------------- utilidades
def limpiar(t) -> str:
    return re.sub(r"\s+", " ", html.unescape(str(t))).strip()


def paleta(cs) -> dict:
    """Color por comunidad SIN reciclar: tab10 (≤10), tab20 (≤20), si no HSV ángulo áureo."""
    cs = sorted(cs)
    n = len(cs)
    if n <= 10:
        cols = [plt.get_cmap("tab10")(i) for i in range(n)]
    elif n <= 20:
        cols = [plt.get_cmap("tab20")(i) for i in range(n)]
    else:
        cols = [
            colorsys.hls_to_rgb((i * 0.618034) % 1, 0.45 + 0.15 * (i % 3) / 2, 0.75)
            for i in range(n)
        ]
    out = {c: cols[i] for i, c in enumerate(cs)}
    out[-1] = (0.75, 0.75, 0.75, 1.0)
    return out


def _por_comunidad(d: dict) -> dict:
    """{"3": "nombre"} o {"C3": …} → {3: "nombre"}; claves no numéricas se ignoran."""
    out = {}
    for k, v in d.items():
        try:
            out[int(str(k).strip().lstrip("Cc"))] = v
        except ValueError:
            print(f"AVISO: corriente '{k}' no es un número de comunidad; se ignora.")
    return out


def _f(x, fmt: str = ".3f") -> str:
    """Número formateado, o '—' si falta o no es finito (p. ej. ARI indefinido)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "—"
    return format(v, fmt) if np.isfinite(v) else "—"


def rotulo(nombres, cortos, c, ancho=38) -> str:
    base = cortos.get(c) or nombres.get(c, f"corriente {c}")
    return "\n".join(textwrap.wrap(f"C{c} · {limpiar(base)}", ancho)) or f"C{c}"


def snapshot_mas_reciente(ws: Path):
    mans = sorted(
        (ws / "snapshots").rglob("manifest.json"), key=lambda p: p.stat().st_mtime
    )
    if not mans:
        return None
    p = mans[-1]
    return p, json.loads(p.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- figuras
def fig_red(clusters, aristas, nombres, cortos, col, out):
    cl = clusters.set_index("id")["comunidad"].to_dict()
    ce = clusters.set_index("id")["centralidad_compuesta"].to_dict()
    ids = [i for i in clusters["id"] if cl.get(i, -1) != -1]
    pos = {v: k for k, v in enumerate(ids)}
    pares = [
        (pos[s], pos[t], float(w))
        for s, t, w in zip(aristas.source, aristas.target, aristas.weight, strict=False)
        if s in pos and t in pos
    ]
    g = ig.Graph(n=len(ids), edges=[(a, b) for a, b, _ in pares])
    g.es["weight"] = [w for *_, w in pares]
    random.seed(42)
    ig.set_random_number_generator(random)  # layout reproducible
    lay = np.array(g.layout_fruchterman_reingold(weights="weight", niter=800).coords)
    comu = np.array([cl[i] for i in ids])
    cent = np.array([ce.get(i, 0) for i in ids])
    fig, ax = plt.subplots(figsize=(10, 7.5))
    for a, b, _ in pares:
        ax.plot(lay[[a, b], 0], lay[[a, b], 1], color="#cccccc", lw=0.15, zorder=1)
    for c in sorted(set(comu)):
        m = comu == c
        ax.scatter(
            lay[m, 0],
            lay[m, 1],
            s=18 + 160 * cent[m],
            color=col[c],
            edgecolors="white",
            linewidths=0.3,
            zorder=2,
            label=rotulo(nombres, cortos, c),
        )
        cx, cy = np.median(lay[m, 0]), np.median(lay[m, 1])
        ax.text(
            cx,
            cy,
            f"C{c}",
            fontsize=9,
            fontweight="bold",
            ha="center",
            va="center",
            zorder=4,
            path_effects=[pe.withStroke(linewidth=3, foreground="white")],
        )
    ax.set_title(
        "Red por comunidad (tamaño ∝ centralidad intra-comunidad; Ck = corriente)",
        fontsize=11,
    )
    ax.axis("off")
    ax.legend(
        loc="upper left",
        bbox_to_anchor=(1.0, 1.0),
        fontsize=7,
        frameon=False,
        ncol=1 if len(set(comu)) <= 14 else 2,
    )
    fig.tight_layout()
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)


def fig_tamano(clusters, muestra, nombres, cortos, out):
    tam = clusters[clusters.comunidad != -1].groupby("comunidad").size()
    est = muestra[muestra.estrato_muestreo != "dirigido"].groupby("comunidad").size()
    dir_ = muestra[muestra.estrato_muestreo == "dirigido"].groupby("comunidad").size()
    cs = sorted(tam.index)
    x = np.arange(len(cs))
    fig, ax = plt.subplots(figsize=(max(8, 0.7 * len(cs) + 3), 4.8))
    ax.bar(
        x - 0.2,
        [tam[c] for c in cs],
        0.4,
        label="papers en la corriente",
        color="#4C72B0",
    )
    ax.bar(
        x + 0.2,
        [est.get(c, 0) for c in cs],
        0.4,
        label="muestreados (estratificado)",
        color="#DD8452",
    )
    if len(dir_):
        ax.bar(
            x + 0.2,
            [dir_.get(c, 0) for c in cs],
            0.4,
            bottom=[est.get(c, 0) for c in cs],
            label="muestreados (dirigido)",
            color="#55A868",
        )
    ax.set_xticks(x)
    ax.set_xticklabels([f"C{c}" for c in cs], fontsize=8)
    ax.set_ylabel("nº de papers")
    ax.legend(fontsize=8, frameon=False)
    ax.set_title("Tamaño de cada corriente y cobertura del muestreo", fontsize=11)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def fig_centralidad(clusters, muestra, col, out):
    df = clusters[clusters.comunidad != -1]
    sm = set(muestra.id)
    cs = sorted(df.comunidad.unique())
    rng = np.random.default_rng(7)
    fig, ax = plt.subplots(figsize=(max(8, 0.6 * len(cs) + 3), 4.5))
    for i, c in enumerate(cs):
        sub = df[df.comunidad == c]
        jit = i + (rng.random(len(sub)) - 0.5) * 0.5
        mu = sub.id.isin(sm).values
        ax.scatter(
            jit[~mu],
            sub.centralidad_compuesta.values[~mu],
            s=14,
            color=col[c],
            alpha=0.35,
        )
        ax.scatter(
            jit[mu],
            sub.centralidad_compuesta.values[mu],
            s=42,
            facecolors="none",
            edgecolors="black",
            linewidths=1.1,
            zorder=3,
        )
    ax.set_xticks(range(len(cs)))
    ax.set_xticklabels([f"C{c}" for c in cs])
    ax.set_xlabel("corriente")
    ax.set_ylabel("centralidad intra-comunidad")
    ax.set_title(
        "Distribución de centralidad por corriente (○ = muestreado)", fontsize=11
    )
    ax.legend(
        handles=[
            Line2D(
                [0], [0], marker="o", mfc="none", mec="black", ls="", label="muestreado"
            )
        ],
        fontsize=8,
        frameon=False,
    )
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    plt.close(fig)


def fig_temporal(clusters, nombres, cortos, col, out):
    df = clusters[(clusters.comunidad != -1) & clusters.year.notna()].copy()
    df["bin"] = (df.year // 5 * 5).astype(int)
    cs = sorted(df.comunidad.unique())
    bins = sorted(df.bin.unique())
    M = np.array(
        [[len(df[(df.comunidad == c) & (df.bin == b)]) for b in bins] for c in cs]
    )
    fig, ax = plt.subplots(figsize=(10, 4.8))
    ax.stackplot(
        bins,
        M,
        labels=[rotulo(nombres, cortos, c, 30) for c in cs],
        colors=[col[c] for c in cs],
        alpha=0.9,
    )
    ax.set_xlabel("año (quinquenios)")
    ax.set_ylabel("nº de papers")
    ax.set_title("Evolución temporal de las corrientes", fontsize=11)
    ax.legend(loc="upper left", bbox_to_anchor=(1.0, 1.0), fontsize=7, frameon=False)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    fig.tight_layout()
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)


def fig_tensiones(pidt, out):
    T = pidt.get("tensiones", [])
    fig, ax = plt.subplots(figsize=(11, 1.1 * max(len(T), 1) + 1.5))
    for i, t in enumerate(T):
        y = len(T) - i
        ax.plot([-1, 1], [y, y], color="#888", lw=1, zorder=1)
        ax.scatter([-1, 1], [y, y], s=60, color=["#4C72B0", "#C44E52"], zorder=2)
        ax.text(
            0,
            y + 0.18,
            "\n".join(textwrap.wrap(limpiar(t["tension"]), 70)),
            ha="center",
            va="bottom",
            fontsize=9,
            fontweight="bold",
        )
        for x, ha, polo in ((-1.05, "right", "polo_a"), (1.05, "left", "polo_b")):
            ax.text(
                x,
                y,
                "\n".join(textwrap.wrap(limpiar(t[polo]["tesis"]), 45)),
                ha=ha,
                va="center",
                fontsize=7.5,
            )
    ax.set_xlim(-3.4, 3.4)
    ax.set_ylim(0.3, len(T) + 0.9)
    ax.axis("off")
    ax.set_title("Espectro de tensiones del campo (síntesis PID+T)", fontsize=12)
    fig.tight_layout()
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)


def tabla_centrales(clusters, nombres, top=3):
    df = clusters[clusters.comunidad != -1]
    L = []
    for c in sorted(df.comunidad.unique()):
        sub = df[df.comunidad == c].nlargest(top, "centralidad_compuesta")
        L.append(
            f"\n**C{c} — {limpiar(nombres.get(c, '(sin nombre)'))}** ({len(df[df.comunidad == c])} papers)\n"
        )
        L += ["| Obra | Año | Centralidad |", "|---|---|---|"]
        for _, r in sub.iterrows():
            t = limpiar(r["label"]).replace("|", "/")
            L.append(
                f"| {t[:90]} | {int(r['year']) if pd.notna(r['year']) else '—'} | "
                f"{r['centralidad_compuesta']:.2f} |"
            )
    return "\n".join(L)


# ---------------------------------------------------------------- textos
def nota_rigor(evid, u) -> str:
    sig, ver = evid.get("significancia_vs_nulo") or {}, evid.get("veredicto", {})
    Q, ari = evid["modularidad_Q"], evid["estabilidad_consenso"]["ARI_mediano"]
    partes = [f"Q ponderada = {Q:.3f} (umbral {u['q_min']})"]
    if sig:
        partes.append(
            f"frente al modelo nulo z = {sig['z_score']:.1f}, p = {sig['p_valor_empirico']:.3f}"
        )
    partes.append(
        f"ARI mediano entre {evid['estabilidad_consenso']['n_corridas']} semillas = "
        f"{_f(ari, '.2f')} (umbral {u['ari_min']})"
    )
    frac = evid.get("frac_cluster_mayor")
    if frac is not None:
        partes.append(
            f"cluster mayor = {frac:.0%} de los nodos (máx. {u['max_frac_cluster_mayor']:.0%})"
        )
    limite = [
        p
        for p, ok in (
            ("Q", abs(Q - u["q_min"]) < 0.05),
            ("ARI", _f(ari) != "—" and abs(float(ari) - u["ari_min"]) < 0.03),
            (
                "cluster mayor",
                frac is not None and abs(frac - u["max_frac_cluster_mayor"]) < 0.05,
            ),
        )
        if ok
    ]
    if ver.get("valida") and limite:
        return (
            "> **Evidencia del clustering:** "
            + "; ".join(partes)
            + ". Pasa los criterios "
            f"pre-registrados, pero **al límite** en: {', '.join(limite)}. Leé las corrientes con cautela "
            "y declaralo en las limitaciones."
        )
    if ver.get("valida"):
        return (
            "> **Evidencia del clustering:** "
            + "; ".join(partes)
            + ". La partición pasa todos los criterios pre-registrados en `config/metodo.yaml`."
        )
    return (
        "> **⚠ Partición que NO pasa el gate:** "
        + "; ".join(ver.get("fallas", []))
        + ". Las corrientes de este reporte deben leerse como exploratorias."
    )


def a_html(md_text: str, rep: Path, titulo: str) -> str:
    def embebe(m):
        p = rep / m.group(2)
        if p.is_file():
            b = base64.b64encode(p.read_bytes()).decode()
            return f"![{m.group(1)}](data:image/png;base64,{b})"
        return m.group(0)

    md_emb = re.sub(r"!\[([^\]]*)\]\(([^)]+\.png)\)", embebe, md_text)
    try:
        import markdown

        cuerpo = markdown.markdown(md_emb, extensions=["tables", "fenced_code"])
    except ImportError:
        cuerpo = f"<pre>{html.escape(md_emb)}</pre>"
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(titulo)}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;
line-height:1.5;color:#222}}img{{max-width:100%}}table{{border-collapse:collapse;font-size:.9em}}
td,th{{border:1px solid #ccc;padding:.25rem .5rem}}blockquote{{border-left:4px solid #ccc;
margin-left:0;padding-left:1rem;color:#444}}code{{background:#f4f4f4}}</style>
</head><body>
{cuerpo}
</body></html>
"""


# ---------------------------------------------------------------- main
def main():
    utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("workspace", type=Path)
    ap.add_argument("--metodo", type=Path)
    ap.add_argument(
        "--sin-snapshot",
        action="store_true",
        help="generar aunque no haya snapshot (queda escrito en el reporte)",
    )
    args = ap.parse_args()
    ws = requerir_workspace(args.workspace)
    cfg, proc = cargar_metodo(ws, args.metodo)
    ana = ws / "analisis"
    a_cmd = "uv run scripts/a_clustering.py .  (Artefacto A)"
    b_cmd = "uv run scripts/b_muestreo.py .  (Artefacto B)"
    clusters = leer_csv_requerido(
        ana / "clusters.csv",
        a_cmd,
        ("id", "comunidad", "centralidad_compuesta", "label", "year"),
    )
    muestra = leer_csv_requerido(
        ana / "muestra.csv", b_cmd, ("id", "comunidad", "estrato_muestreo")
    )
    evid = leer_json_requerido(ana / "clustering_evidencia.json", a_cmd)
    mmeta_p = ana / "muestra_meta.json"
    mmeta = leer_json_requerido(mmeta_p, b_cmd) if mmeta_p.is_file() else {}
    fichas = leer_jsonl_requerido(
        ana / "fichas.jsonl", "uv run scripts/c_extraccion.py .  (Artefacto C)"
    )
    pidt = cargar_pidt(ana)
    narrativa_p = requerir(
        ana / "pidt_narrativa.md",
        "uv run scripts/d_pidt.py .  (Artefacto D: valida pidt.json y escribe la narrativa)",
    )
    aristas = leer_csv_requerido(
        ws / "exports" / cfg["red"]["tipo"] / "aristas.csv",
        f"b2g export --format csv --fields {CAMPOS_NODOS}",
        ("source", "target", "weight"),
    )
    status = leer_status(ws)

    snap = snapshot_mas_reciente(ws)
    if snap is None and not args.sin_snapshot:
        raise SystemExit(
            "ERROR: no hay snapshot. Congelá el corpus ANTES del informe:\n"
            f"  b2g --workspace {ws} snapshot create\n(o --sin-snapshot, queda escrito)."
        )

    nombres = _por_comunidad(pidt["corrientes"])
    cortos = _por_comunidad(pidt["corrientes_cortas"])
    col = paleta(set(clusters.comunidad) - {-1})
    rep = ws / "reporte"
    figs = rep / "figuras"
    figs.mkdir(parents=True, exist_ok=True)

    print("Generando figuras…")
    fig_red(clusters, aristas, nombres, cortos, col, figs / "fig1_red_comunidades.png")
    fig_tamano(clusters, muestra, nombres, cortos, figs / "fig2_tamano_muestreo.png")
    fig_centralidad(clusters, muestra, col, figs / "fig3_centralidad.png")
    fig_temporal(clusters, nombres, cortos, col, figs / "fig4_temporal.png")
    fig_tensiones(pidt, figs / "fig5_tensiones.png")

    narrativa = "\n".join(
        x
        for x in narrativa_p.read_text(encoding="utf-8").splitlines()
        if not x.startswith("# ")
    )
    nodo = pidt.get("nodo") or cfg["proyecto"]["nombre"] or ws.name
    pregunta = pidt.get("pregunta") or cfg["proyecto"]["pregunta"]
    u = cfg["clustering"]["umbrales"]
    c_corpus = cfg["corpus"]
    idiomas = ", ".join(c_corpus.get("idiomas") or []) or "sin filtro"
    chaining = c_corpus.get("chaining") or "ninguno"
    proveedores = ", ".join(sorted(status.get("providers") or {})) or "openalex"
    total = status.get("total_papers") or pidt.get("corpus_total")
    cob_abs = (
        round(100 * sum(bool(f.get("tiene_abstract")) for f in fichas) / len(fichas))
        if fichas
        else 0
    )
    n_dir = int((muestra.estrato_muestreo == "dirigido").sum())
    ecuaciones = status.get("equations") or []
    health = status.get("health") or {}
    idioma_txt = ""
    if health.get("by_language") and health.get("total"):
        idioma_txt = ", ".join(
            f"{b.get('language') or 's/d'} {b['total'] / health['total']:.0%}"
            for b in health["by_language"][:4]
        )
    elif (ws / CORPUS_ARROW).is_file():
        lang = leer_corpus(ws)["language"].fillna("s/d").value_counts(normalize=True)
        idioma_txt = ", ".join(f"{k} {v:.0%}" for k, v in lang.head(4).items())
    salud_txt = ""
    if health:
        dup = health.get("probable_duplicates") or {}
        salud_txt = (
            f"Salud del corpus (`b2g status`, scope {health.get('scope')}): "
            f"{(health.get('with_abstract') or {}).get('pct', '—')}% con abstract, "
            f"{(health.get('with_doi') or {}).get('pct', '—')}% con DOI, "
            f"{(health.get('with_references') or {}).get('pct', '—')}% con referencias; "
            f"{dup.get('groups', 0)} grupos de duplicados probables "
            f"({dup.get('papers', 0)} papers; `b2g curate dedup` los revisa)."
        )
    mapa_campo = pidt.get("mapa_campo") or (
        f"{evid['n_comunidades']} corrientes estructuran la red (nombres y obras centrales abajo)."
    )
    red_txt = (
        f"{evid['red']['tipo']}"
        + (
            f", normalización {evid['red']['normalizacion']}"
            if evid["red"]["normalizacion"] != "ninguna"
            else ""
        )
        + (
            f", min-weight {evid['red']['min_weight']}"
            if int(evid["red"]["min_weight"]) > 1
            else ""
        )
    )
    sig = evid.get("significancia_vs_nulo") or {}

    avisos = []
    if mmeta.get("particion_debil_aceptada"):
        avisos.append(
            f"> **⚠ Muestreo sobre una partición que no pasó el gate.** Justificación "
            f"registrada: «{mmeta['particion_debil_aceptada']}»."
        )
    if snap is None:
        avisos.append(
            "> **⚠ Reporte generado SIN snapshot del corpus**: no es reproducible."
        )
    scripts_dir = Path(__file__).resolve().parent
    dentro = (
        ws.resolve() in scripts_dir.parents
        or ws.resolve().parent in scripts_dir.parents
    )
    scripts = {p.name: sha256_archivo(p) for p in sorted(scripts_dir.glob("*.py"))}

    enc = [f"# Estado del arte — {limpiar(nodo)}", ""]
    if cfg["proyecto"].get("autoria"):
        enc.append(f"**Autoría:** {cfg['proyecto']['autoria']}  ")
    enc.append(
        f"_Generado el {datetime.now().astimezone():%Y-%m-%d} con el pipeline "
        f"mapeo-estado-arte sobre bib2graph {cfg.get('bib2graph_version') or '(versión no registrada)'}._"
    )
    if pregunta:
        enc += ["", f"> Pregunta orientadora: *«{limpiar(pregunta)}»*"]
    fila_nulo = (
        (
            f"| Significancia vs. modelo nulo | z = {sig['z_score']:.1f}, p = "
            f"{sig['p_valor_empirico']:.3f} ({sig['n_remuestreos']} remuestreos) |"
        )
        if sig
        else "| Significancia vs. modelo nulo | no calculada (partición inestable) |"
    )
    muestreo_fila = f"{len(muestra) - n_dir} estratificados (corriente × tercil)" + (
        f" + {n_dir} dirigidos" if n_dir else ""
    )
    md = (
        "\n".join([*enc, "", *avisos, ""])
        + f"""
## 1. Resumen del método

| Etapa | Resultado |
|---|---|
| Corpus ({proveedores}; idiomas: {idiomas}; chaining: {chaining}) | {total if total else "—"} papers en el workspace; {evid["n_nodos"]} en la red ({evid["curacion"].get("descartados_por_curacion", 0)} rechazados excluidos, scope `{evid["curacion"].get("scope")}`) |
| Red | {red_txt} · {evid["n_aristas"]} aristas |
| Partición canónica | {evid["algoritmo"]}; γ = {evid["gamma"]}, semilla = {evid.get("semilla")} → **{evid["n_comunidades"]} corrientes** |
| Modularidad | Q ponderada = {evid["modularidad_Q"]:.3f} |
{fila_nulo}
| Estabilidad | ARI mediano = {_f(evid["estabilidad_consenso"]["ARI_mediano"])} ({evid["estabilidad_consenso"]["n_corridas"]} semillas) |
| Muestreo | {muestreo_fila} |
| Extracción + PID+T | {len(fichas)} fichas ({cob_abs}% con abstract) + síntesis redundancia/unicidad/sinergia/tensiones |

{nota_rigor(evid, u)}

## 2. Mapa del campo

![Red por comunidad](figuras/fig1_red_comunidades.png)

{mapa_campo}

![Tamaño y muestreo](figuras/fig2_tamano_muestreo.png)

## 3. Muestreo (cómo se eligió qué leer)

Estratificado por corriente (proporcional al tamaño, piso de {mmeta.get("piso", "—")} por corriente,
semilla {mmeta.get("semilla", "—")}) y, dentro de cada corriente, por terciles de centralidad
(núcleo/medio/periferia) para capturar la distribución y no solo los hubs.{" Se agregó un estrato **dirigido** de " + str(n_dir) + " trabajos elegidos fuera del azar (ver `muestra.csv → motivo`)." if n_dir else ""}

![Centralidad y muestreo](figuras/fig3_centralidad.png)

## 4. Evolución temporal

![Evolución temporal](figuras/fig4_temporal.png)

## 5. Obras centrales por corriente
{tabla_centrales(clusters, nombres)}

## 6. Síntesis PID+T

![Espectro de tensiones](figuras/fig5_tensiones.png)

{narrativa}

## 7. Trazabilidad y reproducibilidad

- **Snapshot del corpus**: {f"`{snap[0].relative_to(ws).as_posix()}` (corpus_hash `{str(snap[1].get('corpus_hash'))[:12]}…`, {snap[1].get('created_at')}, b2g {snap[1].get('lib_version')})" if snap else "NINGUNO"}.
- **Ecuaciones registradas en el workspace** ({len(ecuaciones)}): {"; ".join(f"`{limpiar(e.get('raw_query'))[:160]}`" for e in ecuaciones[:6]) or "ninguna registrada (corpus sin procedencia de ecuación)"}{" …" if len(ecuaciones) > 6 else ""}
- **Parámetros**: `{Path(proc["ruta"]).name}` (sha256 `{proc["sha256"]}`){" — ⚠ defaults de la skill, no hay config/metodo.yaml en la investigación" if proc.get("aviso") else ""}.
- **Partición canónica**: `analisis/particion_canonica.json` (la columna `community_b2g` de `clusters.csv` es el Louvain de `b2g build`, solo de referencia{f"; ARI entre ambas = {evid['comparacion_b2g']['ARI_canonica_vs_louvain_b2g']:.2f}" if evid.get("comparacion_b2g") else ""}).
- **Artefactos**: `analisis/clusters.csv`, `clustering_evidencia.json`, `muestra.csv`, `muestra_meta.json`, `fichas.jsonl`, `pidt.json`.
- **Scripts** (sha256): {", ".join(f"`{k}` {v}" for k, v in scripts.items())}{"" if dentro else " — ⚠ corridos desde FUERA de la investigación: copialos a `<investigación>/scripts/` para que el informe sea auditable"}.
- **Limitaciones**: cobertura de abstract {cob_abs}% en la muestra (extracción marcada por confianza);{" " + salud_txt if salud_txt else ""}
  chaining: {chaining}; idiomas del corpus: {idioma_txt or idiomas}; duplicados de OpenAlex deduplicados
  por título+año ({mmeta.get("duplicados_descartados", "—")} descartados). Ver `pidt.json → vacios`.
"""
    )
    (rep / "estado-del-arte.md").write_text(md, encoding="utf-8")
    print(f"OK -> {rep / 'estado-del-arte.md'}")
    if "html" in (cfg["reporte"].get("formatos") or []):
        (rep / "estado-del-arte.html").write_text(
            a_html(md, rep, f"Estado del arte — {nodo}"), encoding="utf-8"
        )
        print(f"OK -> {rep / 'estado-del-arte.html'} (autónomo; abrir con doble clic)")
    print(f"OK -> {figs}/ (5 figuras)")
    if not dentro:
        print(
            "AVISO: los scripts no están dentro de la investigación; copialos a <investigación>/scripts/."
        )
    print(
        "Entrega LOCAL: no publiques el reporte como Artifact ni en servicios externos."
    )


if __name__ == "__main__":
    main()
