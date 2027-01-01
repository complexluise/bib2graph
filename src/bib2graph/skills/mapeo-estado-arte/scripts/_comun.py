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
            "skill. Copia assets/metodo.yaml a <investigación>/config/ y ajústalo."
        )
        print(f"AVISO: {aviso}", file=sys.stderr)
        if not ruta.is_file():
            # scripts copiados a <investigación>/scripts/: el asset de la skill no está
            # al lado; se usan los defaults internos (= assets/metodo.yaml).
            raw = json.dumps(DEFAULTS, sort_keys=True).encode("utf-8")
            return copy.deepcopy(DEFAULTS), {
                "ruta": "(defaults internos de _comun.py)",
                "sha256": hashlib.sha256(raw).hexdigest()[:16],
                "aviso": aviso,
            }
    if not ruta.is_file():
        raise SystemExit(f"ERROR: no existe el metodo.yaml indicado: {ruta}")
    raw = ruta.read_bytes()
    try:
        leido = yaml.safe_load(raw.decode("utf-8")) or {}
    except yaml.YAMLError as e:
        raise SystemExit(f"ERROR: {ruta} no es YAML válido: {e}") from None
    if not isinstance(leido, dict):
        raise SystemExit(f"ERROR: {ruta} debe ser un mapeo YAML (clave: valor).")
    cfg = _merge(DEFAULTS, leido)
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
            "ERROR: no encuentro 'b2g' en el PATH. Instálalo con "
            "`uv tool install bib2graph` o define B2G_CMD."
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
    for f in ("nodos.csv", "aristas.csv"):
        if not (base / f).is_file():
            raise SystemExit(
                f"ERROR: falta {base / f}. Desde la investigación ejecuta:\n"
                "  b2g build --scope active\n"
                f"  b2g export --format csv --fields {CAMPOS_NODOS}"
            )
    nodos = pd.read_csv(base / "nodos.csv", encoding="utf-8-sig")
    aristas = pd.read_csv(base / "aristas.csv", encoding="utf-8-sig")
    for df, f, cols in (
        (nodos, "nodos.csv", ("id",)),
        (aristas, "aristas.csv", ("source", "target", "weight")),
    ):
        faltan = [c for c in cols if c not in df.columns]
        if faltan:
            raise SystemExit(
                f"ERROR: {base / f} no trae las columnas {faltan}. Reexporta con:\n"
                f"  b2g export --format csv --fields {CAMPOS_NODOS}"
            )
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
            f"ERROR: falta {p}.\nExpórtalo (offline) desde la investigación con:\n"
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
            "Desde la investigación ejecuta:\n"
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


def requerir(p: Path, como: str) -> Path:
    """`p` si existe; si no, sale con un mensaje claro (sin traceback) y cómo producirlo."""
    if not p.is_file():
        raise SystemExit(f"ERROR: falta {p}.\nSe produce con:\n  {como}")
    return p


def requerir_workspace(ws: Path) -> Path:
    """La carpeta de la investigación existe (si no, mensaje claro en vez de traceback)."""
    if not ws.is_dir():
        raise SystemExit(
            f"ERROR: {ws} no es una carpeta. Ejecuta el script desde la carpeta de la investigación "
            "(`cd <investigación>`) y pásale `.` como argumento."
        )
    return ws


def leer_json_requerido(p: Path, como: str) -> Any:
    """JSON de un artefacto previo: mensaje claro si falta o está mal formado."""
    requerir(p, como)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(
            f"ERROR: {p} no es JSON válido (línea {e.lineno}, columna {e.colno}): {e.msg}"
        ) from None


def leer_jsonl_requerido(p: Path, como: str) -> list[Any]:
    """JSON Lines de un artefacto previo (p. ej. fichas.jsonl), con mensaje claro."""
    requerir(p, como)
    out = []
    for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError as e:
            raise SystemExit(
                f"ERROR: {p}, línea {n}: JSON inválido ({e.msg})"
            ) from None
    return out


def leer_csv_requerido(p: Path, como: str, columnas: tuple[str, ...] = ()) -> Any:
    """CSV de un artefacto previo como DataFrame; verifica columnas mínimas."""
    import pandas as pd

    requerir(p, como)
    df = pd.read_csv(p, encoding="utf-8-sig")
    faltan = [c for c in columnas if c not in df.columns]
    if faltan:
        raise SystemExit(
            f"ERROR: {p} no trae las columnas {faltan}. Regenéralo con:\n  {como}"
        )
    return df


# ---------------------------------------------------------------- pidt.json
#: Esquema de analisis/pidt.json (documentado en reference/pipeline.md §Artefacto D y
#: en assets/pidt.ejemplo.json). Lo usan d_pidt.py (valida + renderiza) y e_reporte.py.
PIDT_ESQUEMA = (
    "reference/pipeline.md (sección «Esquema de pidt.json») y assets/pidt.ejemplo.json"
)


def _lista_str(x: Any) -> list[str]:
    if x is None:
        return []
    if isinstance(x, (str, int)):
        return [str(x)]
    return [str(v) for v in x]


def normalizar_pidt(p: Any) -> tuple[dict[str, Any], list[str]]:
    """Valida la FORMA de pidt.json y la normaliza; devuelve (pidt, errores).

    Tolerancias (formas que un LLM escribe a menudo y no son ambiguas):
      - `unicidad` como lista `[{corriente, aporte, papers}]` → dict `{k: {aporte, papers}}`;
      - `idea` como sinónimo de `tema` (redundancia/sinergia) y de `aporte` (unicidad);
      - corrientes/papers como escalar → lista; claves de corriente siempre str.
    Todo lo demás que falte se reporta como error legible (nunca KeyError).
    """
    errores: list[str] = []
    if not isinstance(p, dict):
        return {}, ["la raíz de pidt.json debe ser un objeto JSON {…}"]
    out = dict(p)

    cor = p.get("corrientes")
    if not isinstance(cor, dict) or not cor:
        errores.append(
            'falta `corrientes` (objeto {"0": "nombre de la corriente", …}, una '
            "entrada por comunidad de clusters.csv)"
        )
        cor = {}
    out["corrientes"] = {str(k): str(v) for k, v in cor.items()}
    cortas = p.get("corrientes_cortas") or {}
    out["corrientes_cortas"] = (
        {str(k): str(v) for k, v in cortas.items()} if isinstance(cortas, dict) else {}
    )

    def items(clave: str) -> list[dict[str, Any]]:
        v = p.get(clave) or []
        if not isinstance(v, list) or not all(isinstance(x, dict) for x in v):
            errores.append(f"`{clave}` debe ser una lista de objetos")
            return []
        return v

    red = []
    for i, r in enumerate(items("redundancia"), 1):
        tema = r.get("tema") or r.get("idea")
        if not tema:
            errores.append(f"redundancia[{i}]: falta `tema`")
        red.append(
            {
                **r,
                "tema": str(tema or ""),
                "descripcion": str(r.get("descripcion") or ""),
                "corrientes": _lista_str(r.get("corrientes")),
                "papers": _lista_str(r.get("papers")),
            }
        )
    out["redundancia"] = red

    sin = []
    for r in items("sinergia"):
        sin.append(
            {
                **r,
                "tema": str(r.get("tema") or r.get("idea") or ""),
                "descripcion": str(r.get("descripcion") or ""),
                "corrientes": _lista_str(r.get("corrientes")),
                "papers": _lista_str(r.get("papers")),
            }
        )
    out["sinergia"] = sin

    uni_raw = p.get("unicidad") or {}
    uni: dict[str, dict[str, Any]] = {}
    if isinstance(uni_raw, list):
        for i, u in enumerate(uni_raw, 1):
            if not isinstance(u, dict) or u.get("corriente") is None:
                errores.append(
                    f"unicidad[{i}]: en forma de lista cada elemento necesita `corriente` "
                    '(o usa la forma objeto {"<k>": {"aporte": …, "papers": […]}})'
                )
                continue
            uni[str(u["corriente"])] = u
    elif isinstance(uni_raw, dict):
        for k, u in uni_raw.items():
            uni[str(k)] = u if isinstance(u, dict) else {"aporte": u}
    else:
        errores.append('`unicidad` debe ser un objeto {"<k>": {aporte, papers}}')
    out["unicidad"] = {}
    for k, u in uni.items():
        aporte = u.get("aporte") or u.get("idea") or u.get("descripcion")
        if not aporte:
            errores.append(f"unicidad[{k}]: falta `aporte`")
        out["unicidad"][k] = {
            **u,
            "aporte": str(aporte or ""),
            "papers": _lista_str(u.get("papers")),
        }

    ten = []
    for i, t in enumerate(items("tensiones"), 1):
        if not t.get("tension"):
            errores.append(f"tensiones[{i}]: falta `tension` (el debate en una frase)")
        polos = {}
        for polo in ("polo_a", "polo_b"):
            x = t.get(polo)
            if not isinstance(x, dict):
                errores.append(
                    f"tensiones[{i}]: falta `{polo}` {{tesis, corrientes, papers}}"
                )
                x = {}
            if x and not x.get("tesis"):
                errores.append(f"tensiones[{i}].{polo}: falta `tesis`")
            polos[polo] = {
                **x,
                "tesis": str(x.get("tesis") or ""),
                "corrientes": _lista_str(x.get("corrientes")),
                "papers": _lista_str(x.get("papers")),
            }
        ten.append({**t, "tension": str(t.get("tension") or ""), **polos})
    out["tensiones"] = ten

    vac = p.get("vacios") or []
    out["vacios"] = [str(v) for v in vac] if isinstance(vac, list) else [str(vac)]
    out["narrativa"] = str(p.get("narrativa") or "")
    return out, errores


def pidt_ids_citados(p: dict[str, Any]) -> set[str]:
    """paper_id citados en un pidt normalizado."""
    ids: set[str] = set()
    for r in p["redundancia"] + p["sinergia"]:
        ids |= set(r["papers"])
    for u in p["unicidad"].values():
        ids |= set(u["papers"])
    for t in p["tensiones"]:
        ids |= set(t["polo_a"]["papers"]) | set(t["polo_b"]["papers"])
    return ids


def pidt_corrientes_citadas(p: dict[str, Any]) -> set[str]:
    """Corrientes (claves) citadas en un pidt normalizado."""
    cs: set[str] = set(p["unicidad"])
    for r in p["redundancia"] + p["sinergia"]:
        cs |= set(r["corrientes"])
    for t in p["tensiones"]:
        cs |= set(t["polo_a"]["corrientes"]) | set(t["polo_b"]["corrientes"])
    return cs


def cargar_pidt(ana: Path) -> dict[str, Any]:
    """Lee y normaliza analisis/pidt.json; sale con TODOS los errores de forma juntos."""
    crudo = leer_json_requerido(
        ana / "pidt.json",
        "REDACTA analisis/pidt.json (el LLM/investigador, tras leer las fichas); "
        f"esquema en {PIDT_ESQUEMA}",
    )
    pidt, errores = normalizar_pidt(crudo)
    if errores:
        raise SystemExit(
            "ERROR: pidt.json no respeta el esquema:\n  - "
            + "\n  - ".join(errores)
            + f"\nEsquema: {PIDT_ESQUEMA}"
        )
    return pidt


def escribir_json(path: Path, obj: Any) -> None:
    path.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )


def sha256_archivo(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]
