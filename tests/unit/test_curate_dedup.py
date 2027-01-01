"""Tests de ``curate dedup`` (#441, ADR 0070): servicio y CLI.

``--preview`` (default) no escribe; ``--apply`` rechaza las versiones no
canónicas con ``source = dedup:duplicado_de:<canónico>``.  Los rechazados
previos no participan y una segunda corrida es no-op (idempotente).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.service.dedup import dedup_versions
from bib2graph.service.errors import DataError

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


def _row(
    *,
    id: str,
    title: str,
    year: int,
    author: str,
    doi: str | None = None,
    abstract: str | None = None,
    source: str | None = None,
    curation_status: str = "candidate",
) -> dict[str, Any]:
    return {
        "id": id,
        "source_id": None,
        "doi": doi,
        "title": title,
        "year": year,
        "abstract": abstract,
        "source": source,
        "language": "en",
        "publisher": None,
        "research_areas": None,
        "provider": "openalex",
        "is_seed": False,
        "curation_status": curation_status,
        "provenance": None,
        "authors_raw": [author],
        "authors_id": None,
        "authors_affiliations": None,
        "keywords_raw": None,
        "keywords_id": None,
        "institutions_raw": None,
        "institutions_id": None,
        "references_id": None,
        "references_doi": None,
        "cited_by_id": None,
    }


def _rows() -> list[dict[str, Any]]:
    return [
        _row(
            id="doi:10.2139/ssrn.111",
            title="Minimum wages and informal employment in Colombia",
            year=2019,
            author="Arango, Carlos",
            doi="10.2139/ssrn.111",
            source="SSRN Electronic Journal",
        ),
        _row(
            id="doi:10.1016/j.labeco.2020.1",
            title="Minimum Wages and Informal Employment in Colombia",
            year=2020,
            author="Carlos Arango",
            doi="10.1016/j.labeco.2020.1",
            abstract="We study...",
            source="Labour Economics",
        ),
        _row(
            id="tt:card",
            title="Minimum wages and employment",
            year=1992,
            author="Card, David",
        ),
        _row(
            id="tt:neumark",
            title="Minimum wages and employment",
            year=1992,
            author="Neumark, David",
        ),
    ]


@pytest.fixture
def ws(tmp_path: Path) -> Any:
    from bib2graph.corpus import Corpus
    from bib2graph.stores.duckdb import DuckDBStore
    from bib2graph.workspace import Workspace

    w = Workspace.init(tmp_path / "ws", "ws")
    store = DuckDBStore(w.library_path)
    store.persist(
        Corpus.from_arrow(pa.Table.from_pylist(_rows(), schema=CORPUS_SCHEMA))
    )
    store.close()
    return w


def _rows_by_id(ws: Any) -> dict[str, dict[str, Any]]:
    from bib2graph.stores.duckdb import DuckDBStore

    store = DuckDBStore(ws.library_path)
    try:
        return {str(r["id"]): r for r in store.load().to_arrow().to_pylist()}
    finally:
        store.close()


def test_preview_no_escribe(ws: Any) -> None:
    data = dedup_versions(ws.library_path)
    assert data["mode"] == "preview"
    assert data["groups_count"] == 1
    assert data["duplicates_count"] == 1
    assert data["rejected_count"] == 0
    g = data["groups"][0]
    assert g["canonical"]["id"] == "doi:10.1016/j.labeco.2020.1"
    assert g["canonical"]["preprint"] is False
    assert [d["id"] for d in g["duplicates"]] == ["doi:10.2139/ssrn.111"]
    assert g["duplicates"][0]["preprint"] is True
    assert all(r["curation_status"] == "candidate" for r in _rows_by_id(ws).values())


def test_apply_rechaza_con_nota_duplicado_de(ws: Any) -> None:
    data = dedup_versions(ws.library_path, apply=True, by="maria", decided_at=_NOW)
    assert data["mode"] == "apply"
    assert data["rejected_count"] == 1
    rows = _rows_by_id(ws)
    assert rows["doi:10.2139/ssrn.111"]["curation_status"] == "rejected"
    assert rows["doi:10.1016/j.labeco.2020.1"]["curation_status"] == "candidate"
    assert rows["tt:card"]["curation_status"] == "candidate"
    assert rows["tt:neumark"]["curation_status"] == "candidate"
    events = json.loads(rows["doi:10.2139/ssrn.111"]["provenance"])
    last = events[-1]
    assert last["action"] == "rejected"
    assert last["source"] == "dedup:duplicado_de:doi:10.1016/j.labeco.2020.1"
    assert last["decided_by"] == "maria"


def test_apply_idempotente(ws: Any) -> None:
    dedup_versions(ws.library_path, apply=True, decided_at=_NOW)
    again = dedup_versions(ws.library_path, apply=True, decided_at=_NOW)
    assert again["groups_count"] == 0
    assert again["rejected_count"] == 0


def test_parametros_invalidos(ws: Any) -> None:
    with pytest.raises(DataError):
        dedup_versions(ws.library_path, threshold=2.0)
    with pytest.raises(DataError):
        dedup_versions(ws.library_path, year_window=-1)


def test_cli_preview_json(ws: Any) -> None:
    result = CliRunner().invoke(
        b2g, ["--workspace", str(ws.root), "curate", "dedup", "--json"]
    )
    assert result.exit_code == 0, result.output
    env = json.loads(result.output)
    assert env["command"] == "curate dedup"
    assert env["data"]["mode"] == "preview"
    assert env["data"]["groups_count"] == 1
    assert _rows_by_id(ws)["doi:10.2139/ssrn.111"]["curation_status"] == "candidate"


def test_cli_apply(ws: Any) -> None:
    result = CliRunner().invoke(
        b2g, ["--workspace", str(ws.root), "curate", "dedup", "--apply"]
    )
    assert result.exit_code == 0, result.output
    assert "rechazados 1" in result.output
    assert _rows_by_id(ws)["doi:10.2139/ssrn.111"]["curation_status"] == "rejected"


def test_cli_threshold_invalido_exit_2(ws: Any) -> None:
    result = CliRunner().invoke(
        b2g,
        ["--workspace", str(ws.root), "curate", "dedup", "--threshold", "3", "--json"],
    )
    assert result.exit_code == 2
