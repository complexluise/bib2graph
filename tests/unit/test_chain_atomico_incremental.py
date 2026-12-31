"""Tests de ``chain``: consistencia ante fallos (N1) y refs→DOI incremental (N2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pyarrow as pa
import pytest

from bib2graph.backends.duckdb import DuckDBBackend
from bib2graph.constants import Col
from bib2graph.corpus import Corpus
from bib2graph.cycle import CycleState
from bib2graph.schemas import CORPUS_SCHEMA

pytestmark = pytest.mark.unit

_HDR = {"x-openalex-api-version": "2026-05-01"}


def _row(
    id: str,
    *,
    source_id: str | None = None,
    curation_status: str = "candidate",
    references_id: list[str] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(CORPUS_SCHEMA.names)
    row.update(
        id=id,
        source_id=source_id,
        title=f"Paper {id}",
        year=2020,
        language="en",
        provider="openalex",
        is_seed=True,
        curation_status=curation_status,
        references_id=references_id,
    )
    return row


def _seed_store_with_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    from bib2graph.stores.duckdb import DuckDBStore

    store = DuckDBStore(path)
    store.persist(Corpus.from_arrow(pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)))
    store.close()


def _citing_work(citer_id: str, *, cites_ids: list[str]) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{citer_id}",
        "doi": None,
        "title": "Citing Paper",
        "display_name": "Citing Paper",
        "publication_year": 2022,
        "language": "en",
        "abstract_inverted_index": None,
        "authorships": [],
        "keywords": [],
        "referenced_works": [f"https://openalex.org/{c}" for c in cites_ids],
        "primary_location": None,
        "type": "article",
    }


def _transport(
    *,
    calls: list[str],
    citing: list[dict[str, Any]] | None = None,
    fail_dois: bool = False,
) -> httpx.MockTransport:
    """cites: -> ``citing``; openalex_id: -> DOI sintético (o ConnectError)."""

    def handler(request: httpx.Request) -> httpx.Response:
        flt = dict(request.url.params).get("filter", "")
        calls.append(flt)
        if flt.startswith("openalex_id:"):
            if fail_dois:
                raise httpx.ConnectError("boom", request=request)
            ids = flt.removeprefix("openalex_id:").split(",")[0].split("|")
            results = [
                {"id": f"https://openalex.org/{i}", "doi": f"https://doi.org/10.1/{i}"}
                for i in ids
            ]
            return httpx.Response(
                200,
                json={"results": results, "meta": {"count": len(results)}},
                headers=_HDR,
            )
        results = (citing or []) if "cites:" in flt else []
        return httpx.Response(
            200,
            json={
                "results": results,
                "meta": {"count": len(results), "next_cursor": None},
            },
            headers=_HDR,
        )

    return httpx.MockTransport(handler)


def _store_state(path: Path) -> tuple[CycleState | None, int]:
    from bib2graph.stores.duckdb import DuckDBStore

    store = DuckDBStore(path)
    try:
        return store.backend.loop_state(), len(store.load())
    finally:
        store.close()


def _dois_calls(calls: list[str]) -> list[str]:
    return [c for c in calls if c.startswith("openalex_id:")]


class TestChainConsistenteAnteFalloRefsDoi:
    def test_fallo_refs_doi_degrada_y_deja_store_consistente(
        self, tmp_path: Path
    ) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        _seed_store_with_rows(
            path,
            [
                _row(
                    "P1",
                    source_id="W1",
                    curation_status="accepted",
                    references_id=["R1"],
                )
            ],
        )
        calls: list[str] = []
        transport = _transport(
            calls=calls,
            citing=[_citing_work("W9001", cites_ids=["W1"])],
            fail_dois=True,
        )

        result = run_chain(path, direction="forward", transport=transport)

        assert result["enrichment"] == {"refs_doi_failed": True}
        assert result["loop_state"] == "FORAGED"
        assert result["new_candidates"] == 1
        assert result["total_papers"] == 2
        assert any("refs→DOI" in w for w in result["warnings"])
        state, n = _store_state(path)
        assert state is CycleState.FORAGED
        assert n == 2

    def test_reintento_tras_fallo_completa_la_pasada(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        _seed_store_with_rows(path, [_row("P1", source_id="W1", references_id=["R1"])])
        calls: list[str] = []
        run_chain(
            path,
            direction="backward",
            transport=_transport(calls=calls, fail_dois=True),
        )
        calls.clear()
        result = run_chain(
            path, direction="backward", transport=_transport(calls=calls)
        )
        assert result["enrichment"]["refs_resolved"] == 1
        assert len(_dois_calls(calls)) == 1


class TestMergeTransaccional:
    def test_fallo_a_mitad_del_upsert_no_deja_filas_sueltas(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "lib.duckdb"
        _seed_store_with_rows(path, [_row("P1", source_id="W1")])
        backend = DuckDBBackend(path=path)
        before = backend.to_arrow().column(Col.ID).to_pylist()
        schema = backend.to_arrow().schema

        def boom(self: DuckDBBackend, ids: Any) -> None:
            raise RuntimeError("falla tras el INSERT")

        incoming = pa.Table.from_pylist(
            [_row("P1", source_id="W1"), _row("P2", source_id="W2")], schema=schema
        )
        with monkeypatch.context() as mp:
            mp.setattr(DuckDBBackend, "_after_write", boom)
            with pytest.raises(RuntimeError):
                backend.merge(incoming)

        fresh = DuckDBBackend(path=path)
        assert fresh.to_arrow().column(Col.ID).to_pylist() == before


class TestRefsDoiIncremental:
    def test_segunda_corrida_no_hace_requests_de_refs_doi(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        rows = [
            _row(f"P{i}", source_id=f"W{i}", references_id=[f"R{i}a", f"R{i}b"])
            for i in range(1, 6)
        ]
        _seed_store_with_rows(path, rows)
        calls: list[str] = []
        first = run_chain(path, direction="backward", transport=_transport(calls=calls))
        assert len(_dois_calls(calls)) == 1
        assert first["enrichment"]["refs_requested"] == 10
        assert first["enrichment"]["refs_reused"] == 0

        calls.clear()
        second = run_chain(
            path, direction="backward", transport=_transport(calls=calls)
        )
        assert _dois_calls(calls) == []
        assert second["enrichment"]["refs_requested"] == 0
        assert second["enrichment"]["refs_reused"] == 10
        assert second["enrichment"]["refs_requests"] == 0
        assert second["enrichment"]["refs_resolved"] == 10

    def test_solo_resuelve_las_refs_de_filas_nuevas(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        _seed_store_with_rows(
            path,
            [
                _row(
                    "P1",
                    source_id="W1",
                    curation_status="accepted",
                    references_id=["R1"],
                )
            ],
        )
        calls: list[str] = []
        run_chain(path, direction="backward", transport=_transport(calls=calls))
        calls.clear()
        citing = _citing_work("W9001", cites_ids=["W1", "RNEW"])
        result = run_chain(
            path,
            direction="forward",
            transport=_transport(calls=calls, citing=[citing]),
        )
        refs_calls = _dois_calls(calls)
        assert len(refs_calls) == 1
        ids = refs_calls[0].removeprefix("openalex_id:").split(",")[0].split("|")
        assert "R1" not in ids
        assert set(ids) == {"W1", "RNEW"}
        assert result["enrichment"]["refs_reused"] == 1


class TestBudgetCuentaRefsDoi:
    def test_budget_used_incluye_requests_de_refs_doi(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        _seed_store_with_rows(path, [_row("P1", source_id="W1", references_id=["R1"])])
        result = run_chain(
            path, direction="backward", budget=10, transport=_transport(calls=[])
        )
        assert result["budget_used"] == 1
        assert result["budget_stopped"] is False

    def test_budget_agotado_deja_refs_pendientes_y_reanudables(
        self, tmp_path: Path
    ) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        refs = [f"R{i}" for i in range(250)]
        _seed_store_with_rows(path, [_row("P1", source_id="W1", references_id=refs)])
        calls: list[str] = []
        result = run_chain(
            path, direction="backward", budget=2, transport=_transport(calls=calls)
        )
        assert len(_dois_calls(calls)) == 2
        assert result["budget_used"] == 2
        assert result["budget_stopped"] is True
        assert result["enrichment"]["refs_pending"] == 50
        assert any("budget" in w for w in result["warnings"])

        calls.clear()
        again = run_chain(path, direction="backward", transport=_transport(calls=calls))
        # La fila no quedó procesada (tenía refs sin intentar): se reintenta entera.
        assert len(_dois_calls(calls)) == 3
        assert again["enrichment"]["refs_pending"] == 0
