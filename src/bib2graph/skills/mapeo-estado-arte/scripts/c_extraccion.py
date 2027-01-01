# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""
Artefacto C (parte 2/2) — Fusiona metadata bibliométrica + extracción bibliotecaria.

Combina:
  analisis/muestra_datos.json  (metadata + abstract; salida de c_fetch_abstracts)
  analisis/extracciones.json   (campos AUTORADOS por el LLM/investigador leyendo cada
                                abstract; por id)
en:
  analisis/fichas.jsonl        (una ficha estructurada por paper muestreado)

Valida: que todo paper muestreado tenga extracción; que no haya extracciones de papers
fuera de la muestra (si agregaste lecturas, agregalas a la muestra como estrato
"dirigido" en b_muestreo.py, no por fuera); que `confianza_extraccion` esté en [0,1];
y que las fichas SIN abstract no declaren evidencia (no inventar).

Uso:
  uv run scripts/c_extraccion.py .     (desde la investigación; deps en el bloque PEP 723)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _comun import utf8_stdio

CAMPOS = [
    "problema",
    "claim",
    "metodo",
    "evidencia",
    "constructos",
    "limitaciones",
    "postura_valores",
    "se_relaciona_con",
    "confianza_extraccion",
]


def main():
    utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("workspace", type=Path)
    args = ap.parse_args()
    ana = args.workspace / "analisis"

    datos = json.loads((ana / "muestra_datos.json").read_text(encoding="utf-8"))
    extr = json.loads((ana / "extracciones.json").read_text(encoding="utf-8"))

    ids = {d["id"] for d in datos}
    faltantes = [i for i in ids if i not in extr]
    if faltantes:
        raise SystemExit(
            f"ERROR: {len(faltantes)} papers sin extracción: {sorted(faltantes)}"
        )
    sobrantes = sorted(set(extr) - ids)
    avisos = []
    if sobrantes:
        avisos.append(
            f"{len(sobrantes)} extracciones de papers FUERA de la muestra (se ignoran; "
            f"si son lecturas deliberadas, declaralas como estrato dirigido): {sobrantes[:5]}"
        )

    fichas = []
    for d in datos:
        e = extr[d["id"]]
        desconocidos = set(e) - set(CAMPOS)
        if desconocidos:
            avisos.append(f"{d['id']}: campos fuera del esquema {sorted(desconocidos)}")
        conf = e.get("confianza_extraccion")
        if conf is not None and not (0 <= float(conf) <= 1):
            raise SystemExit(
                f"ERROR: {d['id']} confianza_extraccion={conf} fuera de [0,1]"
            )
        tiene_abs = bool((d.get("abstract") or "").strip())
        if not tiene_abs and e.get("evidencia"):
            avisos.append(
                f"{d['id']}: sin abstract pero declara evidencia — revisá (¿inventada?)"
            )
        fichas.append(
            {
                "paper_id": d["id"],
                "doi": d.get("doi"),
                "titulo": d["title"],
                "anio": d.get("year"),
                "venue": d.get("venue"),
                "idioma": d.get("language"),
                "autores": d.get("authors") or d.get("authors_raw") or [],
                "citas_openalex": d.get("citas_openalex"),
                "tipo_obra": d.get("work_type"),
                "cluster": d["comunidad"],
                "centralidad": round(d["centralidad_compuesta"], 4),
                "estrato_muestreo": d["estrato_muestreo"],
                "tiene_abstract": tiene_abs,
                **{
                    k: e.get(
                        k, [] if k in ("constructos", "se_relaciona_con") else None
                    )
                    for k in CAMPOS
                },
            }
        )

    with (ana / "fichas.jsonl").open("w", encoding="utf-8") as f:
        for ficha in fichas:
            f.write(json.dumps(ficha, ensure_ascii=False) + "\n")

    conf = [
        f["confianza_extraccion"]
        for f in fichas
        if f["confianza_extraccion"] is not None
    ]
    print(f"Fichas escritas: {len(fichas)}")
    print(f"Con abstract real: {sum(f['tiene_abstract'] for f in fichas)}")
    if conf:
        print(f"Confianza media de extracción: {sum(conf) / len(conf):.2f}")
        print(f"Fichas de alta confianza (>=0.8): {sum(1 for c in conf if c >= 0.8)}")
    for a in avisos:
        print(f"AVISO: {a}")
    print(f"\nOK -> {ana / 'fichas.jsonl'}")


if __name__ == "__main__":
    main()
