"""Pipeline A→E de la skill ``mapeo-estado-arte`` sobre un workspace chico (#454, ADR 0073).

Arma, sin red, una investigación sintética con cuatro grupos de acople bien separados,
la instala con ``b2g skill add --skill mapeo-estado-arte`` (copia de la versión vendida),
exporta con la CLI lo que consumen los scripts (``export --format csv --fields``,
``export --format arrow``, ``status --json``, ``curate tag`` + ``export --tag`` para el
estrato dirigido, ``snapshot create --label``) y corre los scripts A-E como subprocesos
con el intérprete actual. Los pasos autorados por el LLM (``extracciones.json``,
``pidt.json``) se rellenan con datos sintéticos: se prueba la mecánica, no la
interpretación.

Las dependencias de los scripts (igraph, leidenalg, pandas, matplotlib, markdown) viven en
el extra ``[mapeo]``: el CI las instala (``uv sync --all-extras``); sin ellas el test se
salta limpio. Marcador: ``integration`` (DuckDB + subprocesos en tmp_path, sin red).
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
import yaml
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.cli.commands.skill import run_skill_add

pytestmark = pytest.mark.integration

for _mod in ("igraph", "leidenalg", "pandas", "matplotlib", "markdown"):
    pytest.importorskip(
        _mod, reason="extra [mapeo] no instalado (uv sync --extra mapeo)"
    )

_FIELDS = (
    "label,title,year,n_references,cited_by_count,doi,is_seed,curation_status,"
    "community,degree_centrality,intra_community_pagerank"
)


def _rows() -> list[dict[str, Any]]:
    """4 grupos x 20 papers; cada uno cita 8 de las 25 referencias de su grupo."""
    from bib2graph.schemas import CORPUS_SCHEMA

    rng = random.Random(7)
    rows: list[dict[str, Any]] = []
    for g in range(4):
        pool = [f"R{g}_{k}" for k in range(25)]
        for i in range(20):
            rows.append(
                dict.fromkeys(CORPUS_SCHEMA.names)
                | {
                    "id": f"W{g}{i:02d}",
                    "title": f"Estudio {i} de la corriente {g}",
                    "year": 2010 + i % 12,
                    "abstract": f"Resumen sintético {g}-{i}." if i % 4 else None,
                    "language": "es" if i % 5 == 0 else "en",
                    "provider": "openalex",
                    "is_seed": True,
                    "curation_status": (
                        "rejected" if (g == 3 and i < 2) else "accepted"
                    ),
                    "authors_raw": [f"Autora {g}{i}"],
                    "source": f"Revista {g}",
                    "doi": f"10.9999/mapeo.{g}.{i}",
                    "references_id": rng.sample(pool, 8),
                }
            )
    return rows


def _b2g(ws: Path, *args: str) -> dict[str, Any]:
    res = CliRunner().invoke(
        b2g, ["--workspace", str(ws), *args, "--json"], catch_exceptions=False
    )
    assert res.exit_code == 0, f"b2g {' '.join(args)} falló: {res.output[-800:]}"
    return dict(json.loads(res.stdout))


def _run(script: Path, ws: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", MPLBACKEND="Agg")
    return subprocess.run(
        [sys.executable, str(script), str(ws), *extra],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=300,
        check=False,
    )


def _ok(r: subprocess.CompletedProcess[str]) -> None:
    """Camino feliz: exit 0 y sin traceback."""
    salida = r.stdout[-2000:] + r.stderr[-2000:]
    assert r.returncode == 0, salida
    assert "Traceback" not in r.stderr, salida


def _falla_clara(r: subprocess.CompletedProcess[str], *needles: str) -> str:
    """Entrada faltante o inválida: exit != 0, mensaje ERROR legible y sin traceback."""
    salida = r.stdout + r.stderr
    assert r.returncode != 0, salida[-2000:]
    assert "Traceback" not in salida, salida[-2000:]
    assert "ERROR" in salida, salida[-2000:]
    for n in needles:
        assert n in salida, f"falta {n!r} en:\n{salida[-2000:]}"
    return salida


@pytest.fixture(scope="module")
def investigacion(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Workspace sintético + exports de b2g + skill instalada y copiada (Paso 0)."""
    from bib2graph.corpus import Corpus
    from bib2graph.schemas import CORPUS_SCHEMA
    from bib2graph.stores.duckdb import DuckDBStore
    from bib2graph.workspace import Workspace

    base = tmp_path_factory.mktemp("mapeo")
    ws = Workspace.init(base / "inv", "inv")
    store = DuckDBStore(ws.library_path)
    store.persist(
        Corpus.from_arrow(pa.Table.from_pylist(_rows(), schema=CORPUS_SCHEMA))
    )
    store.close()
    root = ws.root

    # Skill instalada como la instalaría el usuario (copia de la versión vendida).
    inst = run_skill_add(
        scope="project", force=False, skill="mapeo-estado-arte", cwd=base
    )
    skill = Path(inst["install_path"])
    shutil.copytree(skill / "scripts", root / "scripts")
    (root / "config").mkdir()
    shutil.copy(skill / "assets" / "esquema-extraccion.yaml", root / "config")
    metodo = yaml.safe_load((skill / "assets" / "metodo.yaml").read_text("utf-8"))
    metodo["proyecto"]["nombre"] = "Tema sintético"
    metodo["clustering"] |= {
        "resoluciones": [1.0],
        "n_semillas": 3,
        "nulo_n_remuestreos": 10,
    }
    metodo["muestreo"] |= {"n_total": 12}
    metodo["muestreo"]["dirigido"]["etiqueta"] = "dirigido"
    (root / "config" / "metodo.yaml").write_text(
        yaml.safe_dump(metodo, allow_unicode=True), encoding="utf-8"
    )

    # Corpus y red (b2g nativo, sin red).
    _b2g(root, "build", "--scope", "active")
    _b2g(root, "export", "--format", "csv", "--fields", _FIELDS)
    _b2g(
        root,
        "export",
        "--format",
        "arrow",
        "--scope",
        "active",
        "--no-network",
        "--out-dir",
        str(root / "analisis" / "_b2g"),
    )
    status = _b2g(root, "status")
    (root / "analisis" / "_b2g" / "status.json").write_text(
        json.dumps(status), encoding="utf-8"
    )
    # Estrato dirigido por etiqueta de curación (ADR 0069).
    _b2g(root, "curate", "tag", "--tag", "dirigido", "--ids", "W001", "--ids", "W102")
    _b2g(
        root,
        "export",
        "--format",
        "arrow",
        "--scope",
        "active",
        "--tag",
        "dirigido",
        "--no-network",
        "--out-dir",
        str(root / "analisis" / "_b2g" / "tag-dirigido"),
    )
    return root


def test_pipeline_a_e_produce_reporte(investigacion: Path) -> None:
    ws = investigacion
    sc = ws / "scripts"
    ana = ws / "analisis"

    # A — partición canónica + gate.
    r = _run(sc / "a_clustering.py", ws)
    _ok(r)
    evid = json.loads((ana / "clustering_evidencia.json").read_text("utf-8"))
    assert evid["veredicto"]["valida"] is True
    assert evid["n_comunidades"] == 4
    assert evid["curacion"]["descartados_por_curacion"] == 0  # build --scope active
    assert evid["comparacion_b2g"] is not None  # community del export (ADR 0065)
    assert (ana / "particion_canonica.json").is_file()

    # B — muestreo estratificado + dirigido por etiqueta.
    r = _run(sc / "b_muestreo.py", ws)
    _ok(r)
    meta = json.loads((ana / "muestra_meta.json").read_text("utf-8"))
    assert meta["n_estratificada"] >= 12
    muestra = (ana / "muestra.csv").read_text("utf-8")
    assert "lista etiqueta 'dirigido'" in muestra

    # C — abstracts del arrow (sin abrir library.duckdb) + fichas.
    r = _run(sc / "c_fetch_abstracts.py", ws)
    _ok(r)
    datos = json.loads((ana / "muestra_datos.json").read_text("utf-8"))
    extr = {
        d["id"]: {
            "problema": "p",
            "claim": "c",
            "metodo": "m",
            "evidencia": "e" if d["abstract"] else None,
            "constructos": ["x"],
            "limitaciones": None,
            "postura_valores": None,
            "se_relaciona_con": [],
            "confianza_extraccion": 0.8 if d["abstract"] else 0.3,
        }
        for d in datos
    }
    (ana / "extracciones.json").write_text(json.dumps(extr), encoding="utf-8")
    r = _run(sc / "c_extraccion.py", ws)
    _ok(r)

    # D — PID+T validado (sin papers fantasma).
    por_c: dict[int, str] = {}
    for d in datos:
        if d["comunidad"] != -1:
            por_c.setdefault(d["comunidad"], d["id"])
    cs = sorted(por_c)
    pidt = {
        "nodo": "Tema sintético",
        "corrientes": {str(c): f"Corriente {c}" for c in cs},
        "redundancia": [
            {
                "tema": "t",
                "corrientes": cs[:2],
                "descripcion": "d",
                "papers": [por_c[cs[0]]],
            }
        ],
        "unicidad": {str(c): {"aporte": "a", "papers": [por_c[c]]} for c in cs},
        "sinergia": [{"corrientes": cs[1:3], "descripcion": "s", "papers": []}],
        "tensiones": [
            {
                "tension": "A frente a B",
                "polo_a": {
                    "tesis": "a",
                    "corrientes": [cs[0]],
                    "papers": [por_c[cs[0]]],
                },
                "polo_b": {
                    "tesis": "b",
                    "corrientes": [cs[1]],
                    "papers": [por_c[cs[1]]],
                },
                "relevancia": "r",
            }
        ],
        "vacios": ["v"],
        "narrativa": "n",
    }
    (ana / "pidt.json").write_text(json.dumps(pidt), encoding="utf-8")
    r = _run(sc / "d_pidt.py", ws)
    _ok(r)

    # E — se niega sin snapshot; con snapshot etiquetado produce md + html autónomo.
    r = _run(sc / "e_reporte.py", ws)
    assert r.returncode != 0 and "snapshot" in (r.stdout + r.stderr)
    _b2g(ws, "snapshot", "create", "--label", "informe-v1")
    r = _run(sc / "e_reporte.py", ws)
    _ok(r)
    md = (ws / "reporte" / "estado-del-arte.md").read_text("utf-8")
    assert "snapshots/informe-v1" in md
    assert "Salud del corpus" in md  # bloque health de status --json (ADR 0066)
    assert "corridos desde FUERA" not in md  # scripts dentro de la investigación
    html = (ws / "reporte" / "estado-del-arte.html").read_text("utf-8")
    assert html.startswith("<!DOCTYPE html>") and "data:image/png;base64," in html
    assert len(list((ws / "reporte" / "figuras").glob("*.png"))) == 5

    # Gate: sobre una partición inválida B no muestrea (exit 3).
    evid["veredicto"] = {"valida": False, "fallas": ["forzada por el test"]}
    (ana / "clustering_evidencia.json").write_text(json.dumps(evid), encoding="utf-8")
    r = _run(sc / "b_muestreo.py", ws)
    assert r.returncode == 3, r.stdout[-2000:] + r.stderr[-2000:]
    assert "NO SE MUESTREA" in r.stdout


# ---------------------------------------------------------------------------
# Robustez de los scripts (simulaciones pre-release 0.18): entradas faltantes o
# con otra forma → mensaje claro, nunca traceback; ARI sin nan en casos degenerados.
# ---------------------------------------------------------------------------

_SCRIPTS = (
    "a_clustering.py",
    "b_muestreo.py",
    "c_fetch_abstracts.py",
    "c_extraccion.py",
    "d_pidt.py",
    "e_reporte.py",
)


@pytest.fixture(scope="module")
def hasta_c(investigacion: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Copia limpia de la investigación con A, B y C corridos (fichas.jsonl listo)."""
    dst = tmp_path_factory.mktemp("mapeo_c") / "inv"
    shutil.copytree(
        investigacion,
        dst,
        ignore=shutil.ignore_patterns("reporte", "snapshots", "__pycache__"),
    )
    ana = dst / "analisis"
    for p in ana.iterdir():
        if p.is_file():
            p.unlink()
    sc = dst / "scripts"
    for s in ("a_clustering.py", "b_muestreo.py", "c_fetch_abstracts.py"):
        _ok(_run(sc / s, dst))
    datos = json.loads((ana / "muestra_datos.json").read_text("utf-8"))
    extr = {
        d["id"]: {"problema": "p", "claim": "c", "confianza_extraccion": 0.5}
        for d in datos
    }
    (ana / "extracciones.json").write_text(json.dumps(extr), encoding="utf-8")
    _ok(_run(sc / "c_extraccion.py", dst))
    return dst


def _copia(src: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "inv"
    shutil.copytree(src, dst)
    return dst


def _ids_por_comunidad(ws: Path) -> dict[int, str]:
    por_c: dict[int, str] = {}
    for line in (ws / "analisis" / "fichas.jsonl").read_text("utf-8").splitlines():
        f = json.loads(line)
        if f["cluster"] != -1:
            por_c.setdefault(f["cluster"], f["paper_id"])
    return por_c


@pytest.mark.parametrize("script", _SCRIPTS)
def test_script_sin_entradas_falla_con_mensaje_claro(
    script: str, investigacion: Path, tmp_path: Path
) -> None:
    """Cada script A-E sobre una investigación vacía: ERROR legible, sin traceback."""
    vacia = tmp_path / "vacia"
    (vacia / "analisis").mkdir(parents=True)
    r = _run(investigacion / "scripts" / script, vacia)
    _falla_clara(r, "falta")


@pytest.mark.parametrize("script", _SCRIPTS)
def test_script_workspace_inexistente_falla_con_mensaje_claro(
    script: str, investigacion: Path, tmp_path: Path
) -> None:
    r = _run(investigacion / "scripts" / script, tmp_path / "no-existe")
    _falla_clara(r)


def test_pidt_forma_tolerada_unicidad_lista_e_idea(
    hasta_c: Path, tmp_path: Path
) -> None:
    """La forma que escribió un agente en la simulación (unicidad como lista, `idea` en
    vez de `tema`, corrientes enteras) se normaliza; d y e corren sin traceback."""
    ws = _copia(hasta_c, tmp_path)
    por_c = _ids_por_comunidad(ws)
    cs = sorted(por_c)
    pidt = {
        "corrientes": {str(c): f"Corriente {c}" for c in cs},
        "redundancia": [
            {"idea": "consenso", "corrientes": cs[:2], "papers": [por_c[cs[0]]]}
        ],
        "unicidad": [
            {"corriente": c, "idea": "aporte propio", "papers": [por_c[c]]} for c in cs
        ],
        "sinergia": [{"idea": "cruce", "corrientes": cs[:2]}],
        "tensiones": [
            {
                "tension": "A frente a B",
                "polo_a": {"tesis": "a", "corrientes": cs[0], "papers": por_c[cs[0]]},
                "polo_b": {"tesis": "b", "corrientes": [cs[1]]},
            }
        ],
    }
    (ws / "analisis" / "pidt.json").write_text(json.dumps(pidt), encoding="utf-8")
    sc = ws / "scripts"
    _ok(_run(sc / "d_pidt.py", ws))
    narr = (ws / "analisis" / "pidt_narrativa.md").read_text("utf-8")
    assert "aporte propio" in narr and "consenso" in narr
    _ok(_run(sc / "e_reporte.py", ws, "--sin-snapshot"))
    assert (ws / "reporte" / "estado-del-arte.md").is_file()


def test_pidt_ejemplo_del_asset_es_valido(hasta_c: Path, tmp_path: Path) -> None:
    """``assets/pidt.ejemplo.json`` (el esquema documentado) pasa la validación de forma
    de d_pidt.py; solo falla por citar papers que no están en las fichas."""
    inst = Path(
        run_skill_add(
            scope="project", force=False, skill="mapeo-estado-arte", cwd=tmp_path
        )["install_path"]
    )
    ws = _copia(hasta_c, tmp_path)
    shutil.copy(inst / "assets" / "pidt.ejemplo.json", ws / "analisis" / "pidt.json")
    r = _run(ws / "scripts" / "d_pidt.py", ws)
    salida = _falla_clara(r, "papers ausentes de fichas.jsonl")
    assert "no respeta el esquema" not in salida


def test_pidt_sin_corrientes_lista_todos_los_errores(
    hasta_c: Path, tmp_path: Path
) -> None:
    ws = _copia(hasta_c, tmp_path)
    pidt = {
        "redundancia": [{"corrientes": ["0"]}],
        "unicidad": {"0": {"papers": []}},
        "tensiones": [{"polo_a": {"tesis": "a"}}],
    }
    (ws / "analisis" / "pidt.json").write_text(json.dumps(pidt), encoding="utf-8")
    r = _run(ws / "scripts" / "d_pidt.py", ws)
    _falla_clara(
        r,
        "no respeta el esquema",
        "`corrientes`",
        "redundancia[1]: falta `tema`",
        "unicidad[0]: falta `aporte`",
        "tensiones[1]: falta `tension`",
        "falta `polo_b`",
        "pidt.ejemplo.json",
    )


def test_pidt_json_mal_formado_falla_con_mensaje_claro(
    hasta_c: Path, tmp_path: Path
) -> None:
    ws = _copia(hasta_c, tmp_path)
    (ws / "analisis" / "pidt.json").write_text("{corrientes: ", encoding="utf-8")
    _falla_clara(_run(ws / "scripts" / "d_pidt.py", ws), "no es JSON válido")


def test_e_reporte_sin_narrativa_pide_correr_d(hasta_c: Path, tmp_path: Path) -> None:
    """Sin pidt_narrativa.md, e_reporte dice que falta correr d_pidt.py."""
    ws = _copia(hasta_c, tmp_path)
    por_c = _ids_por_comunidad(ws)
    pidt = {"corrientes": {str(c): f"C {c}" for c in por_c}}
    (ws / "analisis" / "pidt.json").write_text(json.dumps(pidt), encoding="utf-8")
    r = _run(ws / "scripts" / "e_reporte.py", ws, "--sin-snapshot")
    _falla_clara(r, "pidt_narrativa.md", "d_pidt.py")


# --- ARI nan en resoluciones degeneradas -------------------------------------------------


def _modulo_a(investigacion: Path) -> Any:
    import importlib.util

    sc = investigacion / "scripts"
    sys.path.insert(0, str(sc))
    try:
        spec = importlib.util.spec_from_file_location(
            "a_clustering_test", sc / "a_clustering.py"
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(sc))
    return mod


def test_ari_entre_particiones_triviales_no_es_nan(investigacion: Path) -> None:
    a = _modulo_a(investigacion)
    assert a.ari([0] * 6, [0] * 6) == 1.0  # idénticas (0/0 → 1, como scikit-learn)
    assert a.ari([0] * 6, list(range(6))) == 0.0
    assert a.ari([0, 0, 1, 1], [1, 1, 0, 0]) == pytest.approx(1.0)


def test_barrido_marca_gamma_degenerada_y_no_envenena_el_maximo(
    investigacion: Path,
) -> None:
    """Resolución muy baja → 1 comunidad en todas las semillas: se marca `degenerada`,
    no es candidata y el "máximo observado" sale de las no degeneradas (nunca nan)."""
    import math

    import igraph as ig

    a = _modulo_a(investigacion)
    g = ig.Graph.Famous("Zachary")
    g.es["weight"] = [1.0] * g.ecount()
    filas, _ = a.barrido(g, [0.0001, 1.0], 3, 42, 2)
    deg = {f["gamma"]: f["degenerada"] for f in filas}
    assert deg == {0.0001: True, 1.0: False}
    assert all(math.isfinite(f["ARI_mediano"]) for f in filas)
    assert a.elegir_gamma(filas, 0.0) == 1.0
    maximo = a.ari_max_observado(filas)
    assert maximo is not None and math.isfinite(maximo)
    assert a.ari_max_observado([filas[0]]) is None
