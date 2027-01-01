"""Tests TDD — #437 / ADR 0066: bloque ``health`` de ``b2g status``.

Panel de salud y cobertura del corpus: % con referencias/abstract/DOI,
duplicados probables, % de papers que aportan a cada red y desglose por idioma.
Se calcula con consultas agregadas en DuckDB (sin cargar el corpus en Python).

Marcador: ``unit`` (DuckDB en tmp_path, sin red real).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.cli.commands.status import run_status
from bib2graph.corpus import Corpus
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.service.reads import corpus_health

pytestmark = pytest.mark.unit


def _row(
    id: str,
    *,
    title: str | None = None,
    year: int = 2020,
    language: str | None = "en",
    doi: str | None = None,
    abstract: str | None = None,
    is_seed: bool = True,
    curation_status: str = "candidate",
    references_id: list[str] | None = None,
    cited_by_id: list[str] | None = None,
    authors_id: list[str] | None = None,
    keywords_id: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "source_id": None,
        "doi": doi,
        "title": title or f"Paper {id}",
        "year": year,
        "abstract": abstract,
        "source": None,
        "language": language,
        "publisher": None,
        "research_areas": None,
        "provider": "openalex",
        "is_seed": is_seed,
        "curation_status": curation_status,
        "provenance": None,
        "authors_raw": None,
        "authors_id": authors_id,
        "authors_affiliations": None,
        "keywords_raw": None,
        "keywords_id": keywords_id,
        "institutions_raw": None,
        "institutions_id": None,
        "references_id": references_id,
        "references_doi": None,
        "cited_by_id": cited_by_id,
    }


def _seed(store_path: Path, rows: list[dict[str, Any]]) -> None:
    from bib2graph.stores.duckdb import DuckDBStore

    store = DuckDBStore(store_path)
    try:
        store.persist(
            Corpus.from_arrow(pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA))
        )
    finally:
        store.close()


def _health(store_path: Path) -> dict[str, Any]:
    from bib2graph.stores.duckdb import DuckDBStore

    store = DuckDBStore(store_path)
    try:
        return corpus_health(store.backend)
    finally:
        store.close()


_ROWS = [
    # en: 3 papers; E1 y E2 comparten R1 → entran al acoplamiento.
    _row(
        "E1",
        references_id=["R1", "R2"],
        abstract="abs",
        doi="10.1/e1",
        authors_id=["A1", "A2"],
        cited_by_id=["C1"],
    ),
    _row("E2", references_id=["R1"], abstract="  ", cited_by_id=["C1"]),
    _row("E3", references_id=["R9"], authors_id=["A1", "A1"]),
    # es: 2 papers; S1 con refs propias (aislado), S2 sin refs.
    _row("S1", language="es", references_id=["R7"], abstract="resumen"),
    _row("S2", language="es", references_id=[None], keywords_id=["K1", "K2"]),
    # sin idioma
    _row("N1", language=None),
    # rechazado: fuera del alcance (scope active)
    _row("X1", curation_status="rejected", references_id=["R1"], doi="10.1/x1"),
]


def test_corpus_health_metricas_basicas(tmp_path: Path) -> None:
    store_path = tmp_path / "lib.duckdb"
    _seed(store_path, _ROWS)
    h = _health(store_path)

    assert h["scope"] == "active"
    assert h["total"] == 6  # X1 rechazado excluido
    assert h["with_references"] == {"n": 4, "pct": 66.7}  # S2=[None] no cuenta
    assert h["with_abstract"] == {"n": 2, "pct": 33.3}  # "  " no cuenta
    assert h["with_doi"] == {"n": 1, "pct": 16.7}


def test_corpus_health_cobertura_por_red(tmp_path: Path) -> None:
    store_path = tmp_path / "lib.duckdb"
    _seed(store_path, _ROWS)
    nets = _health(store_path)["networks"]

    # X1 (rechazado) comparte R1 pero no cuenta: E1, E2.
    assert nets["bibliographic_coupling"] == {"n": 2, "pct": 33.3}
    # E3 tiene [A1, A1] → 1 autor distinto, no aporta aristas.
    assert nets["author_collab"] == {"n": 1, "pct": 16.7}
    assert nets["keyword_cooccurrence"] == {"n": 1, "pct": 16.7}
    assert nets["institution_collab"] == {"n": 0, "pct": 0.0}
    # co-citación: base = semillas (las 6 activas son semillas).
    assert nets["cocitation"] == {"n": 2, "pct": 33.3, "base": "seeds"}


def test_corpus_health_desglose_por_idioma(tmp_path: Path) -> None:
    store_path = tmp_path / "lib.duckdb"
    _seed(store_path, _ROWS)
    langs = _health(store_path)["by_language"]

    assert [g["language"] for g in langs] == ["en", "es", None]
    en, es, none = langs
    assert en["total"] == 3
    assert en["with_references"] == {"n": 3, "pct": 100.0}
    assert en["in_bibliographic_coupling"] == {"n": 2, "pct": 66.7}
    assert es["total"] == 2
    assert es["with_references"] == {"n": 1, "pct": 50.0}
    assert es["with_abstract"] == {"n": 1, "pct": 50.0}
    assert es["in_bibliographic_coupling"] == {"n": 0, "pct": 0.0}
    assert none["total"] == 1


def _with_author(row: dict[str, Any], author: str) -> dict[str, Any]:
    return {**row, "authors_raw": [author]}


def test_corpus_health_duplicados_probables(tmp_path: Path) -> None:
    """S-5 / ADR 0077: misma definición que ``curate dedup`` (título difuso +
    primer autor + año ±1); títulos genéricos de otros autores no cuentan."""
    from bib2graph.service.dedup import dedup_versions

    store_path = tmp_path / "lib.duckdb"
    _seed(
        store_path,
        [
            _with_author(
                _row("D1", title="Complejidad económica en América Latina", year=2020),
                "Ana Ejemplo",
            ),
            _with_author(
                _row(
                    "D2",
                    title="COMPLEJIDAD ECONOMICA EN AMERICA LATINA.",
                    year=2021,
                    doi="10.1/d2",
                ),
                "A. Ejemplo",
            ),
            # Mismo título genérico, otros autores y años: obras distintas.
            _with_author(_row("I1", title="Una introducción al tema", year=2001), "X"),
            _with_author(_row("I2", title="Una introducción al tema", year=2015), "Y"),
            _row("U1", title="Un título completamente distinto del resto"),
        ],
    )
    dup = _health(store_path)["probable_duplicates"]
    assert dup == {
        "groups": 1,
        "papers": 2,
        "duplicates": 1,
        "fix_command": "b2g curate dedup",
    }
    report = dedup_versions(store_path)
    assert dup["groups"] == report["groups_count"]
    assert dup["duplicates"] == report["duplicates_count"]


def test_corpus_health_store_vacio(tmp_path: Path) -> None:
    store_path = tmp_path / "lib.duckdb"
    _seed(store_path, [])
    h = _health(store_path)
    assert h["total"] == 0
    assert h["with_references"] == {"n": 0, "pct": 0.0}
    assert h["by_language"] == []
    assert h["probable_duplicates"] == {
        "groups": 0,
        "papers": 0,
        "duplicates": 0,
        "fix_command": None,
    }
    assert h["networks"]["cocitation"] == {"n": 0, "pct": 0.0, "base": "seeds"}


def test_run_status_incluye_health(tmp_path: Path) -> None:
    store_path = tmp_path / "lib.duckdb"
    _seed(store_path, _ROWS)
    data = run_status(store_path)
    assert data["health"]["total"] == 6
    assert "by_language" in data["health"]


def _init_ws(tmp_path: Path) -> Path:
    from bib2graph.workspace import Workspace

    ws_root = tmp_path / "ws"
    ws = Workspace.init(ws_root, name="test")
    _seed(ws.library_path, _ROWS)
    return ws_root


def test_status_json_expone_health(tmp_path: Path) -> None:
    ws_root = _init_ws(tmp_path)
    result = CliRunner().invoke(b2g, ["--workspace", str(ws_root), "status", "--json"])
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.output)
    assert envelope["schema"] == "1"
    health = envelope["data"]["health"]
    assert health["with_references"]["pct"] == 66.7
    assert health["networks"]["bibliographic_coupling"]["n"] == 2


def test_status_humano_resume_health(tmp_path: Path) -> None:
    ws_root = _init_ws(tmp_path)
    result = CliRunner().invoke(b2g, ["--workspace", str(ws_root), "status"])
    assert result.exit_code == 0, result.output
    out = result.output
    assert "Salud del corpus (scope active, 6 papers):" in out
    assert "con referencias 66.7%" in out
    assert "bibliographic_coupling 33.3%" in out
    assert "es 2 (refs 50.0%, acoplamiento 0.0%)" in out
