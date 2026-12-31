"""ADR 0054 §Enmienda: ``is_seed`` es OR en TODO merge (una vez semilla, siempre).

Cubre el upsert DuckDB (UPDATE de conflictos), el merge en memoria
(``Corpus.merge``) y la fusión intra-lote.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

from bib2graph.backends.memory import _merge_rows
from bib2graph.constants import Col
from bib2graph.corpus import Corpus
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.stores.duckdb import DuckDBStore

pytestmark = pytest.mark.unit


def _row(is_seed: bool, id_: str = "doi:aaaa") -> dict[str, Any]:
    row: dict[str, Any] = {name: None for name in CORPUS_SCHEMA.names}
    row.update(
        {
            Col.ID: id_,
            Col.PROVIDER: "openalex",
            Col.TITLE: "T",
            Col.IS_SEED: is_seed,
            Col.CURATION_STATUS: "candidate",
        }
    )
    return row


def _corpus(*rows: dict[str, Any]) -> Corpus:
    return Corpus.from_arrow(pa.Table.from_pylist(list(rows), schema=CORPUS_SCHEMA))


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [(True, False, True), (False, True, True), (False, False, False)],
)
def test_upsert_duckdb_is_seed_or(
    tmp_path: Path, first: bool, second: bool, expected: bool
) -> None:
    store = DuckDBStore(tmp_path / "lib.duckdb")
    try:
        store.persist(_corpus(_row(first)))
        store.persist(_corpus(_row(second)))
        seeds = store.load().to_arrow().column(Col.IS_SEED).to_pylist()
    finally:
        store.close()
    assert seeds == [expected]


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [(True, False, True), (False, True, True), (False, False, False)],
)
def test_merge_en_memoria_is_seed_or(a: bool, b: bool, expected: bool) -> None:
    merged = _corpus(_row(a)).merge(_corpus(_row(b)))
    assert merged.to_arrow().column(Col.IS_SEED).to_pylist() == [expected]


def test_merge_rows_is_seed_or() -> None:
    assert _merge_rows(_row(True), _row(False))[Col.IS_SEED] is True


def test_lote_con_ids_repetidos_conserva_semilla(tmp_path: Path) -> None:
    store = DuckDBStore(tmp_path / "lib.duckdb")
    try:
        store.persist(_corpus(_row(True), _row(False)))
        seeds = store.load().to_arrow().column(Col.IS_SEED).to_pylist()
    finally:
        store.close()
    assert seeds == [True]
