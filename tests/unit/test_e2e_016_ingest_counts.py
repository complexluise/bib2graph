"""Hallazgos H4/H5/H6 de la prueba e2e 0.16: conteos de seed e ingesta canónica de DOI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from bib2graph.constants import Col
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


def _invariant(d: dict[str, Any]) -> None:
    assert (
        d["papers_fetched"]
        == d["papers_added"] + d["papers_existing"] + d["papers_duplicated_in_batch"]
    )


# H4


def test_seed_invariante_de_conteos_con_solapamiento(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import run_seed

    store = tmp_path / "t.duckdb"
    first = run_seed(store, "ecology", transport=_transport(SAMPLE_WORKS[:2]))
    _invariant(first)
    assert first["papers_duplicated_in_batch"] == 0
    second = run_seed(store, "ecology", transport=_transport(SAMPLE_WORKS))
    _invariant(second)
    assert second["papers_existing"] == 2
    assert second["papers_duplicated_in_batch"] == 0


def test_seed_duplicado_en_lote_no_cuenta_como_existente(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import run_seed

    works = [SAMPLE_WORKS[0], SAMPLE_WORKS[0]]
    data = run_seed(tmp_path / "t.duckdb", "ecology", transport=_transport(works))
    _invariant(data)
    assert data["papers_existing"] == 0
    assert data["papers_duplicated_in_batch"] == 1
    assert data["papers_added"] == 1


# H5

BIB = """\
@article{a, title = {Con titulo}, author = {X, Y}, year = {2020}, doi = {10.1/a}}
@article{b, author = {Z, W}, year = {2021}}
@article{c, author = {Q, R}, year = {2022}}
"""


def test_seed_from_bib_reporta_entradas_descartadas(
    tmp_path: Path, recwarn: pytest.WarningsRecorder
) -> None:
    from bib2graph.cli.commands.seed import _seed_warnings, run_seed_from_bib

    bib = tmp_path / "x.bib"
    bib.write_text(BIB, encoding="utf-8")
    data = run_seed_from_bib(tmp_path / "t.duckdb", bib)
    assert data["skipped_entries"] == 2
    assert data["papers_fetched"] == 1
    assert any("2 entrada(s)" in w for w in _seed_warnings(data))
    # Sin UserWarning crudo de Python escapando de la frontera.
    assert not [w for w in recwarn.list if issubclass(w.category, UserWarning)]


# H6


def _row(**kw: Any) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(CORPUS_SCHEMA.names)
    row.update(
        title="T",
        year=2020,
        provider="openalex",
        is_seed=True,
        curation_status="candidate",
    )
    row.update(kw)
    return row


def test_restore_v4_normaliza_doi(tmp_path: Path) -> None:
    from bib2graph.corpus import _compute_id
    from bib2graph.service.snapshot import run_restore
    from bib2graph.stores.duckdb import DuckDBStore

    raw = "HTTPS://DOI.ORG/10.1234/ABC"
    old_id = "doi:" + "0" * 16
    table = pa.Table.from_pylist([_row(id=old_id, doi=raw)], schema=CORPUS_SCHEMA)
    table = table.replace_schema_metadata({b"bib2graph.schema_version": b"4"})
    pq.write_table(table, str(tmp_path / "c.parquet"))

    run_restore(tmp_path / "t.duckdb", tmp_path / "c.parquet")

    rows = DuckDBStore(tmp_path / "t.duckdb").load().to_arrow().to_pylist()
    assert rows[0][Col.DOI] == "10.1234/abc"
    assert rows[0][Col.ID] == _compute_id("10.1234/abc", None, "T", 2020)


def test_from_arrow_y_add_paper_normalizan_doi() -> None:
    from bib2graph.corpus import Corpus

    table = pa.Table.from_pylist(
        [_row(id="doi:" + "1" * 16, doi="https://doi.org/10.1/X")],
        schema=CORPUS_SCHEMA,
    )
    c = Corpus.from_arrow(table)
    assert c.to_arrow().column(Col.DOI).to_pylist() == ["10.1/x"]

    c2 = c.add_paper(_row(doi="DOI:10.9/Y", title="Otro"))
    assert sorted(c2.to_arrow().column(Col.DOI).to_pylist()) == ["10.1/x", "10.9/y"]
