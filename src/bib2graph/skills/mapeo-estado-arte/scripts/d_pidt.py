# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "pyyaml>=6",
# ]
# ///
"""
Artefacto D — Valida y renderiza la síntesis PID+T (autorada por el LLM/investigador).

- Verifica que todo paper_id citado en pidt.json exista en fichas.jsonl (sin papers
  fantasma) y que toda corriente citada exista en `corrientes`.
- Renderiza analisis/pidt_narrativa.md.

Textos configurables (nada fijo de otro proyecto):
  - título: pidt.json → nodo  (o metodo.yaml → proyecto.nombre)
  - rótulo de la relevancia de cada tensión: pidt.json → etiqueta_relevancia
    (o metodo.yaml → proyecto.etiqueta_relevancia). Clave por tensión: `relevancia`.

Uso:
  uv run scripts/d_pidt.py . [--metodo …]     (desde la investigación; deps PEP 723)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _comun import cargar_metodo, utf8_stdio

ADVERTENCIA = (
    "PID+T es un marco analítico ADAPTADO (no la descomposición de información "
    "parcial formal de Williams & Beer): las fuentes son las comunidades y la "
    "'información' es el contenido de las fichas."
)


def cargar_fichas(ana: Path) -> dict:
    out = {}
    for line in (ana / "fichas.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            f = json.loads(line)
            out[f["paper_id"]] = f
    return out


def ids_citados(p: dict) -> set:
    ids = set()
    for r in p.get("redundancia", []):
        ids |= set(r.get("papers", []))
    for u in p.get("unicidad", {}).values():
        ids |= set(u.get("papers", []))
    for s in p.get("sinergia", []):
        ids |= set(s.get("papers", []))
    for t in p.get("tensiones", []):
        ids |= set(t["polo_a"].get("papers", [])) | set(t["polo_b"].get("papers", []))
    return ids


def corrientes_citadas(p: dict) -> set:
    cs = set()
    for r in p.get("redundancia", []) + p.get("sinergia", []):
        cs |= {str(c) for c in r.get("corrientes", [])}
    cs |= {str(k) for k in p.get("unicidad", {})}
    for t in p.get("tensiones", []):
        cs |= {
            str(c)
            for c in t["polo_a"].get("corrientes", [])
            + t["polo_b"].get("corrientes", [])
        }
    return cs


def main():
    utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("workspace", type=Path)
    ap.add_argument("--metodo", type=Path)
    args = ap.parse_args()
    ana = args.workspace / "analisis"
    cfg, _ = cargar_metodo(args.workspace, args.metodo)

    pidt = json.loads((ana / "pidt.json").read_text(encoding="utf-8"))
    fichas = cargar_fichas(ana)

    fantasma = ids_citados(pidt) - set(fichas)
    if fantasma:
        raise SystemExit(
            f"ERROR: pidt.json cita papers ausentes de fichas.jsonl: {sorted(fantasma)}"
        )
    sin_nombre = corrientes_citadas(pidt) - {str(k) for k in pidt["corrientes"]}
    if sin_nombre:
        raise SystemExit(
            f"ERROR: pidt.json usa corrientes sin nombre en `corrientes`: {sorted(sin_nombre)}"
        )
    print(
        f"Validación OK: {len(ids_citados(pidt))} papers citados, todos presentes en fichas."
    )

    nodo = pidt.get("nodo") or cfg["proyecto"]["nombre"] or args.workspace.name
    etiqueta = pidt.get("etiqueta_relevancia") or cfg["proyecto"]["etiqueta_relevancia"]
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
    for r in pidt.get("redundancia", []):
        cs = ", ".join(f"C{c}" for c in r["corrientes"])
        L.append(f"- **{r['tema']}** _(en {cs})_ — {r['descripcion']}")

    L += ["", "## Unicidad (aporte distintivo de cada corriente)", ""]
    for k, u in pidt.get("unicidad", {}).items():
        L.append(f"- **C{k}** — {u['aporte']}")

    L += ["", "## Sinergia (lo que emerge de cruzar corrientes)", ""]
    for s in pidt.get("sinergia", []):
        cs = ", ".join(f"C{c}" for c in s["corrientes"])
        L.append(f"- _({cs})_ {s['descripcion']}")

    L += ["", "## Tensiones (debates abiertos)", ""]
    for i, t in enumerate(pidt.get("tensiones", []), 1):
        a, b = t["polo_a"], t["polo_b"]
        rel = t.get("relevancia")
        L.append(f"### T{i}. {t['tension']}")
        L.append(
            f"- **Polo A** _(C{','.join(map(str, a['corrientes']))})_: {a['tesis']}"
        )
        L.append(
            f"- **Polo B** _(C{','.join(map(str, b['corrientes']))})_: {b['tesis']}"
        )
        if rel:
            L.append(f"- _{etiqueta}:_ {rel}")
        L.append("")

    L += ["## Vacíos detectados", ""]
    for v in pidt.get("vacios", []):
        L.append(f"- {v}")
    L += ["", "## Narrativa integradora", "", pidt.get("narrativa", ""), ""]

    (ana / "pidt_narrativa.md").write_text("\n".join(L), encoding="utf-8")
    print(f"OK -> {ana / 'pidt_narrativa.md'}")
    print(
        "CHECKPOINT: revisá la síntesis con el usuario (corrientes, tensiones) antes del reporte."
    )


if __name__ == "__main__":
    main()
