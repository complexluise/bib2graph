"""#359 (seed distingue nuevos de ya existentes) y #337 (validate tolera rejected)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import httpx
import pyarrow as pa
import pytest

from bib2graph.schemas import CORPUS_SCHEMA

pytestmark = pytest.mark.unit

SAMPLE_WORKS: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "sample_works.json").read_text(
        encoding="utf-8"
    )
)


def _transport(works: list[dict[str, Any]]) -> httpx.MockTransport:
    calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        results = works if calls[0] == 1 else []
        return httpx.Response(
            200,
            json={
                "results": results,
                "meta": {"count": len(results), "next_cursor": None},
            },
            headers={"x-openalex-api-version": "2026-06-17"},
        )

    return httpx.MockTransport(handler)


def test_seed_distingue_nuevos_de_existentes(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import run_seed

    store = tmp_path / "t.duckdb"
    first = run_seed(store, "ecology", transport=_transport(SAMPLE_WORKS[:2]))
    assert first["papers_added"] == 2
    assert first["papers_existing"] == 0
    assert first["papers_fetched"] == 2

    # Re-seed con solapamiento: 2 ya estaban, el resto es nuevo.
    second = run_seed(store, "ecology", transport=_transport(SAMPLE_WORKS))
    n = len(SAMPLE_WORKS)
    assert second["papers_fetched"] == n
    assert second["papers_added"] == n - 2
    assert second["papers_existing"] == 2
    assert second["total_papers"] == n

    # Idempotente: nada nuevo.
    third = run_seed(store, "ecology", transport=_transport(SAMPLE_WORKS))
    assert third["papers_added"] == 0
    assert third["papers_existing"] == n


def test_seed_advierte_registros_sin_titulo(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import _seed_warnings, run_seed

    works = copy.deepcopy(SAMPLE_WORKS)
    works[0]["title"] = None
    works[0]["display_name"] = None
    data = run_seed(tmp_path / "t.duckdb", "ecology", transport=_transport(works))
    assert data["untitled"] >= 1
    assert any("sin título" in w for w in _seed_warnings(data))


def _row(id: str, title: str | None, status: str) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(CORPUS_SCHEMA.names)
    row.update(
        id=id,
        title=title,
        year=2020,
        provider="openalex",
        is_seed=True,
        curation_status=status,
    )
    return row


def _store(path: Path, rows: list[dict[str, Any]]) -> None:
    from bib2graph.corpus import Corpus
    from bib2graph.stores.duckdb import DuckDBStore

    table = pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)
    DuckDBStore(path).persist(Corpus.from_arrow(table))


def test_validate_sin_titulo_rejected_es_warning(tmp_path: Path) -> None:
    from bib2graph.cli.commands.validate import run_validate

    p = tmp_path / "t.duckdb"
    _store(p, [_row("A", "ok", "candidate"), _row("B", "", "rejected")])
    data = run_validate(p)
    assert data["valid"] is True
    assert data["issues"] == []
    assert len(data["warnings"]) == 1
    assert "rechazados" in data["warnings"][0]


def test_validate_sin_titulo_no_rejected_sigue_siendo_error(tmp_path: Path) -> None:
    from bib2graph.cli._errors import DataError
    from bib2graph.cli.commands.validate import run_validate

    p = tmp_path / "t.duckdb"
    _store(p, [_row("A", "", "candidate"), _row("B", "", "rejected")])
    with pytest.raises(DataError, match="1 papers sin título"):
        run_validate(p)
