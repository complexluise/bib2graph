# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "pyyaml>=6",
# ]
# ///
"""
Artefacto D — Valida y renderiza la síntesis PID+T (autorada por el LLM/investigador).

- Valida la FORMA de analisis/pidt.json (esquema en reference/pipeline.md y en
  assets/pidt.ejemplo.json): si algo falta, lista todos los errores juntos, sin traceback.
- Verifica que todo paper_id citado en pidt.json exista en fichas.jsonl (sin papers
  fantasma) y que toda corriente citada exista en `corrientes`.
- Renderiza analisis/pidt_narrativa.md (lo consume e_reporte.py).

Textos configurables (nada fijo de otro proyecto):
  - título: pidt.json → nodo  (o metodo.yaml → proyecto.nombre)
  - rótulo de la relevancia de cada tensión: pidt.json → etiqueta_relevancia
    (o metodo.yaml → proyecto.etiqueta_relevancia). Clave por tensión: `relevancia`.

Uso:
  uv run scripts/d_pidt.py . [--metodo …]     (desde la investigación; deps PEP 723)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _comun import (
    PIDT_ESQUEMA,
    cargar_metodo,
    cargar_pidt,
    leer_jsonl_requerido,
    pidt_corrientes_citadas,
    pidt_ids_citados,
    requerir_workspace,
    utf8_stdio,
)

ADVERTENCIA = (
    "PID+T es un marco analítico ADAPTADO (no la descomposición de información "
    "parcial formal de Williams & Beer): las fuentes son las comunidades y la "
    "'información' es el contenido de las fichas."
)


def cargar_fichas(ana: Path) -> dict:
    fichas = leer_jsonl_requerido(
        ana / "fichas.jsonl", "uv run scripts/c_extraccion.py .  (Artefacto C)"
    )
    return {f["paper_id"]: f for f in fichas if isinstance(f, dict) and "paper_id" in f}


def _cs(cs) -> str:
    return ", ".join(f"C{c}" for c in cs) or "sin corriente"


def renderizar(pidt: dict, nodo: str, etiqueta: str) -> str:
    L = [
        f"# Síntesis PID+T — {nodo}",
        "",
        "> " + (pidt.get("advertencia_metodologica") or ADVERTENCIA),
        "",
        "## Corrientes (comunidades de la red)",
        "",
    ]
    for k, v in pidt["corrientes"].items():
        L.append(f"- **C{k}** — {v}")

    L += ["", "## Redundancia (consenso entre corrientes)", ""]
    for r in pidt["redundancia"]:
        desc = f" — {r['descripcion']}" if r["descripcion"] else ""
        L.append(f"- **{r['tema']}** _(en {_cs(r['corrientes'])})_{desc}")

    L += ["", "## Unicidad (aporte distintivo de cada corriente)", ""]
    for k, u in pidt["unicidad"].items():
        L.append(f"- **C{k}** — {u['aporte']}")

    L += ["", "## Sinergia (lo que emerge de cruzar corrientes)", ""]
    for s in pidt["sinergia"]:
        texto = " — ".join(x for x in (s["tema"], s["descripcion"]) if x)
        L.append(f"- _({_cs(s['corrientes'])})_ {texto}")

    L += ["", "## Tensiones (debates abiertos)", ""]
    for i, t in enumerate(pidt["tensiones"], 1):
        a, b = t["polo_a"], t["polo_b"]
        rel = t.get("relevancia")
        L.append(f"### T{i}. {t['tension']}")
        L.append(f"- **Polo A** _({_cs(a['corrientes'])})_: {a['tesis']}")
        L.append(f"- **Polo B** _({_cs(b['corrientes'])})_: {b['tesis']}")
        if rel:
            L.append(f"- _{etiqueta}:_ {rel}")
        L.append("")

    L += ["## Vacíos detectados", ""]
    for v in pidt["vacios"]:
        L.append(f"- {v}")
    L += ["", "## Narrativa integradora", "", pidt["narrativa"], ""]
    return "\n".join(L)


def main():
    utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("workspace", type=Path)
    ap.add_argument("--metodo", type=Path)
    args = ap.parse_args()
    ws = requerir_workspace(args.workspace)
    ana = ws / "analisis"
    cfg, _ = cargar_metodo(ws, args.metodo)

    pidt = cargar_pidt(ana)
    fichas = cargar_fichas(ana)

    citados = pidt_ids_citados(pidt)
    fantasma = citados - set(fichas)
    if fantasma:
        raise SystemExit(
            f"ERROR: pidt.json cita papers ausentes de fichas.jsonl: {sorted(fantasma)}"
        )
    sin_nombre = pidt_corrientes_citadas(pidt) - set(pidt["corrientes"])
    if sin_nombre:
        raise SystemExit(
            "ERROR: pidt.json usa corrientes sin nombre en `corrientes`: "
            f"{sorted(sin_nombre)}\nEsquema: {PIDT_ESQUEMA}"
        )
    print(f"Validación OK: {len(citados)} papers citados, todos presentes en fichas.")

    nodo = pidt.get("nodo") or cfg["proyecto"]["nombre"] or ws.resolve().name
    etiqueta = pidt.get("etiqueta_relevancia") or cfg["proyecto"]["etiqueta_relevancia"]
    (ana / "pidt_narrativa.md").write_text(
        renderizar(pidt, nodo, etiqueta), encoding="utf-8"
    )
    print(f"OK -> {ana / 'pidt_narrativa.md'}")
    print(
        "CHECKPOINT: revisá la síntesis con el usuario (corrientes, tensiones) antes del reporte."
    )


if __name__ == "__main__":
    main()
