"""Utilidades compartidas por los artefactos A–E de mapeo-estado-arte.

- `utf8_stdio()`    : fuerza stdout/stderr UTF-8 (Windows usa cp1252 por defecto).
- `cargar_metodo()` : lee config/metodo.yaml (única fuente de verdad de los parámetros).
- `leer_nodos()`    : lee exports/<red>/{nodos,aristas}.csv (`b2g export --format csv
                      --fields …`, ADR 0065: comunidad, título completo, nº de referencias,
                      citas y metadatos por nodo).
- `leer_corpus()`   : lee el corpus exportado por `b2g export --format arrow` (abstract,
                      autores, venue, idioma…). La frontera con bib2graph es SIEMPRE un
                      archivo exportado por la CLI: nunca se abre library.duckdb.
- `leer_status()`   : `b2g status --json` guardado (ecuaciones, conteos, bloque `health`).
- `b2g()`           : invoca la CLI de bib2graph (respeta B2G_CMD) y devuelve el envelope.

Sin dependencias fuera de la stdlib salvo `yaml` (pyyaml), `pandas` (leer_nodos) y
`pyarrow` (leer_corpus), que se importan solo cuando se usan.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

SKILL_DIR = Path(__file__).resolve().parent.parent
# donde viven los archivos que exporta bib2graph para la skill
B2G_DIR = "analisis/_b2g"
CORPUS_ARROW = f"{B2G_DIR}/corpus.arrow"
STATUS_JSON = f"{B2G_DIR}/status.json"

#: Campos de `b2g export --format csv --fields …` que usan los scripts (ADR 0065).
CAMPOS_NODOS = (
    "label,title,year,n_references,cited_by_count,doi,is_seed,curation_status,"
    "community,degree_centrality,intra_community_pagerank"
)

# Defaults = assets/metodo.yaml. Se usan solo para claves ausentes en el metodo.yaml del
# proyecto (y se registra qué archivo se usó y su hash).
DEFAULTS: dict[str, Any] = {
    "proyecto": {
        "nombre": None,
        "pregunta": None,
        "autoria": None,
        "etiqueta_relevancia": "Relevancia para la pregunta de investigación",
    },
    "bib2graph_version": None,
    "corpus": {
        "idiomas": ["en", "es"],
        "rango_anios_default": [2015, 2025],
        "max_results_seed": 400,
        "chaining": "ninguno",
        "scope": "active",
        "min_weight": 1,
        "etiqueta": None,
    },
    "red": {"tipo": "bibliographic_coupling", "normalizacion": "ninguna"},
    "clustering": {
        "particion": "leiden_barrido",
        "resoluciones": [0.5, 0.75, 1.0, 1.25, 1.5],
        "n_semillas": 10,
        "ari_min_mediano": 0.9,
        "min_tamano_cluster": 5,
        "nulo_n_remuestreos": 100,
        "semilla_aleatoria": 42,
        "umbrales": {
            "q_min": 0.3,
            "p_max": 0.05,
            "ari_min": 0.9,
            "max_frac_cluster_mayor": 0.5,
            "min_comunidades": 2,
        },
    },
    "muestreo": {
        "n_total": 40,
        "piso_min_por_cluster": 3,
        "semilla_aleatoria": 42,
        "dirigido": {
            "ids_csv": None,
            "etiqueta": None,
            "patron_titulo": None,
            "max": 20,
        },
    },
    "reporte": {"formatos": ["md", "html"]},
}


def utf8_stdio() -> None:
    """stdout/stderr en UTF-8 aunque la consola sea cp1252."""
    for s in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]


def _merge(base: dict[str, Any], extra: dict[str, Any] | None) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def buscar_metodo(ws: Path, explicito: Path | None = None) -> Path | None:
    if explicito:
        return explicito
    for cand in (
        ws / "config" / "metodo.yaml",
        ws / "metodo.yaml",
        ws.parent / "config" / "metodo.yaml",
        ws.parent.parent / "config" / "metodo.yaml",
    ):
        if cand.is_file():
            return cand
    return None


def cargar_metodo(
    ws: Path, explicito: Path | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Devuelve (cfg, procedencia). procedencia = {ruta, sha256, aviso}."""
    import yaml  # pyyaml

    ruta = buscar_metodo(ws, explicito)
    aviso = None
    if ruta is None:
        ruta = SKILL_DIR / "assets" / "metodo.yaml"
        aviso = (
            "No hay config/metodo.yaml en la investigación: se usan los defaults de la "
            "skill. Copiá assets/metodo.yaml a <investigación>/config/ y ajustalo."
        )
        print(f"AVISO: {aviso}", file=sys.stderr)
    raw = ruta.read_bytes()
    cfg = _merge(DEFAULTS, yaml.safe_load(raw.decode("utf-8")) or {})
    proc = {
        "ruta": str(ruta),
        "sha256": hashlib.sha256(raw).hexdigest()[:16],
        "aviso": aviso,
    }
    return cfg, proc


def b2g_cmd() -> list[str]:
    """Comando base de la CLI. B2G_CMD permite p. ej. 'uv run --project env b2g'."""
    env = os.environ.get("B2G_CMD")
    if env:
        return shlex.split(env, posix=(os.name != "nt"))
    exe = shutil.which("b2g")
    if not exe:
        raise SystemExit(
            "ERROR: no encuentro 'b2g' en el PATH. Instalalo con "
            "`uv tool install bib2graph` o definí B2G_CMD."
        )
    return [exe]


def b2g(ws: Path, *args: str) -> dict[str, Any]:
    """Corre `b2g --workspace ws <args> --json` y devuelve el envelope (sin shell=True)."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    out = subprocess.run(
        [*b2g_cmd(), "--workspace", str(ws), *args, "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    try:
        return dict(json.loads(out.stdout))
    except json.JSONDecodeError:
        return {"ok": False, "exit_code": out.returncode, "error": out.stderr[-500:]}


def leer_nodos(ws: Path, tipo: str) -> tuple[Any, Any]:
    """(nodos, aristas) de `exports/<tipo>/` como DataFrames."""
    import pandas as pd

    base = ws / "exports" / tipo
    if not (base / "nodos.csv").is_file():
        raise SystemExit(
            f"ERROR: falta {base / 'nodos.csv'}. Desde la investigación corré:\n"
            "  b2g build --scope active\n"
            f"  b2g export --format csv --fields {CAMPOS_NODOS}"
        )
    nodos = pd.read_csv(base / "nodos.csv", encoding="utf-8-sig")
    aristas = pd.read_csv(base / "aristas.csv", encoding="utf-8-sig")
    return nodos, aristas


def leer_arrow(p: Path) -> Any:
    """Un `.arrow` (IPC file) exportado por b2g, como DataFrame."""
    import pyarrow.ipc as ipc

    with open(p, "rb") as f:
        tabla = ipc.open_file(f).read_all()
    return tabla.to_pandas()


def leer_corpus(ws: Path) -> Any:
    """Corpus completo (abstract, autores, referencias, curación, idioma…) como DataFrame.

    Fuente: `b2g export --format arrow --scope active --no-network --out-dir analisis/_b2g`.
    NUNCA se abre library.duckdb: si falta el archivo, se indica el comando.
    """
    p = ws / CORPUS_ARROW
    if not p.is_file():
        raise SystemExit(
            f"ERROR: falta {p}.\nExportalo (offline) desde la investigación con:\n"
            f"  b2g export --format arrow --scope active --no-network --out-dir {B2G_DIR}"
        )
    return leer_arrow(p)


def dir_etiqueta(tag: str) -> str:
    """Carpeta del arrow de una etiqueta de curación (`b2g curate tag`, ADR 0069)."""
    return f"{B2G_DIR}/tag-{tag}"


def leer_etiqueta(ws: Path, tag: str) -> Any:
    """Papers con la etiqueta `tag`, exportados con `b2g export --format arrow --tag`."""
    p = ws / dir_etiqueta(tag) / "corpus.arrow"
    if not p.is_file():
        raise SystemExit(
            f"ERROR: falta {p} (estrato dirigido por etiqueta '{tag}').\n"
            "Desde la investigación corré:\n"
            f"  b2g export --format arrow --scope active --tag {tag} --no-network "
            f"--out-dir {dir_etiqueta(tag)}"
        )
    return leer_arrow(p)


def leer_status(ws: Path) -> dict[str, Any]:
    p = ws / STATUS_JSON
    if p.is_file():
        try:
            return dict(json.loads(p.read_text(encoding="utf-8")).get("data") or {})
        except json.JSONDecodeError:
            return {}
    return {}


def escribir_json(path: Path, obj: Any) -> None:
    path.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )


def sha256_archivo(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]
