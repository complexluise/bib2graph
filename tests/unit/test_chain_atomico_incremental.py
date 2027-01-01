"""Tests de ``chain``: consistencia ante fallos (N1) y refs→DOI incremental (N2)."""

from __future__ import annotations

from itertools import pairwise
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
    no_doi: frozenset[str] = frozenset(),
) -> httpx.MockTransport:
    """cites: -> ``citing``; openalex_id: -> DOI sintético (o ConnectError).

    Los ids de ``no_doi`` vuelven sin DOI (ref que el proveedor no resuelve).
    """

    def handler(request: httpx.Request) -> httpx.Response:
        flt = dict(request.url.params).get("filter", "")
        calls.append(flt)
        if flt.startswith("openalex_id:"):
            if fail_dois:
                raise httpx.ConnectError("boom", request=request)
            ids = flt.removeprefix("openalex_id:").split(",")[0].split("|")
            results = [
                {
                    "id": f"https://openalex.org/{i}",
                    "doi": None if i in no_doi else f"https://doi.org/10.1/{i}",
                }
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


class TestMergeConservaMapeoRefsDoi:
    """#431: el merge trata ``references_id``/``references_doi`` como par alineado."""

    def test_forward_no_repide_refs_ya_resueltas_de_semillas(
        self, tmp_path: Path
    ) -> None:
        from bib2graph.cli.commands.chain import run_chain
        from bib2graph.stores.duckdb import DuckDBStore

        path = tmp_path / "lib.duckdb"
        # Orden no alfabético + una ref sin DOI: la unión ordenada y sin nulos
        # de cada lista por separado cambiaba el largo/orden de references_doi.
        _seed_store_with_rows(
            path,
            [
                _row(
                    "P1",
                    source_id="W1",
                    curation_status="accepted",
                    references_id=["R3", "R1", "R2"],
                )
            ],
        )
        no_doi = frozenset({"R1"})
        run_chain(
            path,
            direction="backward",
            transport=_transport(calls=[], no_doi=no_doi),
        )

        calls: list[str] = []
        run_chain(
            path,
            direction="forward",
            transport=_transport(
                calls=calls,
                citing=[_citing_work("W9001", cites_ids=["W1", "RNEW"])],
                no_doi=no_doi,
            ),
        )
        requested = {
            rid
            for c in _dois_calls(calls)
            for rid in c.removeprefix("openalex_id:").split(",")[0].split("|")
        }
        assert requested.isdisjoint({"R1", "R2", "R3"})

        store = DuckDBStore(path)
        try:
            rows = {r[Col.ID]: r for r in store.load().to_arrow().to_pylist()}
        finally:
            store.close()
        seed = rows["P1"]
        mapping = dict(
            zip(seed[Col.REFERENCES_ID], seed[Col.REFERENCES_DOI], strict=True)
        )
        assert mapping == {"R1": None, "R2": "10.1/r2", "R3": "10.1/r3"}

        calls.clear()
        again = run_chain(
            path,
            direction="backward",
            transport=_transport(calls=calls, no_doi=no_doi),
        )
        assert _dois_calls(calls) == []
        assert again["enrichment"]["refs_requested"] == 0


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
        # #396: la fila no quedó completa, pero el mapeo parcial se guardó en el
        # caché: solo se piden las 50 refs que faltaban.
        assert len(_dois_calls(calls)) == 1
        assert again["enrichment"]["refs_reused"] == 200
        assert again["enrichment"]["refs_pending"] == 0


class TestF1ReanudacionAvanza:
    """F1 (e2e 0.16): corridas sucesivas con budget chico siempre reducen refs_pending."""

    def test_budget_chico_sucesivo_llega_a_cero(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        # 6 papers x 60 refs disjuntas = 360 refs = 4 lotes de 100.
        rows = [
            _row(
                f"P{i}",
                source_id=f"W{i}",
                references_id=[f"R{i}_{j}" for j in range(60)],
            )
            for i in range(6)
        ]
        _seed_store_with_rows(path, rows)

        pendings: list[int] = []
        for _ in range(20):
            calls: list[str] = []
            result = run_chain(
                path, direction="backward", budget=1, transport=_transport(calls=calls)
            )
            pendings.append(result["enrichment"]["refs_pending"])
            if pendings[-1] == 0:
                break
        assert pendings[-1] == 0
        # Cada corrida con trabajo pendiente persiste al menos una fila completa.
        assert all(b < a for a, b in pairwise(pendings))

    def test_filas_completas_se_persisten_y_se_reusan(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        rows = [
            _row(
                f"P{i}",
                source_id=f"W{i}",
                references_id=[f"R{i}_{j}" for j in range(50)],
            )
            for i in range(4)
        ]
        _seed_store_with_rows(path, rows)
        run_chain(path, direction="backward", budget=1, transport=_transport(calls=[]))
        calls: list[str] = []
        again = run_chain(
            path, direction="backward", budget=1, transport=_transport(calls=calls)
        )
        # La 1ª corrida completó P0 y P1 (100 refs): la 2ª las reusa.
        assert again["enrichment"]["refs_reused"] >= 100


class TestCacheMapeoParcialRefsDoi:
    """#396: un paper con más refs que las cubribles por --budget avanza entre corridas."""

    def test_paper_grande_con_budget_1_avanza_y_no_repite_refs(
        self, tmp_path: Path
    ) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        refs = [f"R{i:03d}" for i in range(250)]
        _seed_store_with_rows(path, [_row("P1", source_id="W1", references_id=refs)])

        pendings: list[int] = []
        requested: list[str] = []
        for _ in range(3):
            calls: list[str] = []
            result = run_chain(
                path, direction="backward", budget=1, transport=_transport(calls=calls)
            )
            pendings.append(result["enrichment"]["refs_pending"])
            for c in _dois_calls(calls):
                requested += c.removeprefix("openalex_id:").split(",")[0].split("|")

        assert pendings == [150, 50, 0]
        # Ninguna ref se pidió dos veces entre corridas.
        assert sorted(requested) == refs

        from bib2graph.stores.duckdb import DuckDBStore

        store = DuckDBStore(path)
        try:
            row = store.load().to_arrow().to_pylist()[0]
            assert row[Col.REFERENCES_DOI] == [f"10.1/{r.lower()}" for r in refs]
            # Fila completa: su mapeo vive en references_doi y el caché se vacía.
            assert store.backend.load_ref_doi_cache() == {}
        finally:
            store.close()

    def test_fallo_de_red_no_toca_el_cache(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain
        from bib2graph.stores.duckdb import DuckDBStore

        path = tmp_path / "lib.duckdb"
        refs = [f"R{i:03d}" for i in range(150)]
        _seed_store_with_rows(path, [_row("P1", source_id="W1", references_id=refs)])
        run_chain(path, direction="backward", budget=1, transport=_transport(calls=[]))
        store = DuckDBStore(path)
        try:
            cached = store.backend.load_ref_doi_cache()
        finally:
            store.close()
        assert len(cached) == 100

        result = run_chain(
            path,
            direction="backward",
            transport=_transport(calls=[], fail_dois=True),
        )
        assert result["enrichment"] == {"refs_doi_failed": True}
        store = DuckDBStore(path)
        try:
            assert store.backend.load_ref_doi_cache() == cached
        finally:
            store.close()


class TestRefDoiCacheBackend:
    def test_replace_es_por_carril_y_guarda_null(self, tmp_path: Path) -> None:
        path = tmp_path / "lib.duckdb"
        oa = DuckDBBackend(path=path, provider="openalex")
        oa.replace_ref_doi_cache({"R1": "10.1/r1", "R2": None})
        oa.close()
        s2 = DuckDBBackend(path=path, provider="s2")
        s2.replace_ref_doi_cache({"X1": "10.1/x1"})
        s2.replace_ref_doi_cache({})
        assert s2.load_ref_doi_cache() == {}
        s2.close()
        oa = DuckDBBackend(path=path, provider="openalex")
        try:
            assert oa.load_ref_doi_cache() == {"R1": "10.1/r1", "R2": None}
        finally:
            oa.close()


class TestF5BudgetUsedSinBudget:
    def test_sin_budget_cuenta_forrajeo_mas_refs(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        _seed_store_with_rows(path, [_row("P1", source_id="W1", references_id=["R1"])])
        calls: list[str] = []
        result = run_chain(
            path,
            direction="both",
            transport=_transport(
                calls=calls, citing=[_citing_work("C1", cites_ids=["W1"])]
            ),
        )
        assert result["budget_used"] == len(calls)
        assert result["budget_used"] >= 2
        assert result["budget_stopped"] is False


class TestF2WarningNeutro:
    def test_warning_auth_no_dice_red(self) -> None:
        from bib2graph.cli.commands.chain import _refs_doi_failure_warning
        from bib2graph.service.errors import AUTH_OR_QUOTA, NetworkError

        w = _refs_doi_failure_warning(NetworkError("401 x", subcode=AUTH_OR_QUOTA))
        assert "por red" not in w
        assert "autenticación" in w

    def test_warning_red_sigue_diciendo_red(self) -> None:
        from bib2graph.cli.commands.chain import _refs_doi_failure_warning

        assert "por red" in _refs_doi_failure_warning(httpx.ConnectError("dns"))


def _eleven_citers() -> list[dict[str, Any]]:
    return [
        _citing_work(f"W90{n:02d}", cites_ids=["W1" if n % 2 else "W2"])
        for n in range(11)
    ]


class TestRankingForwardTrasCorridaAbortada:
    """#399: una corrida abortada tras el merge no deja el carril crecido.

    Causa raíz: ``corpus.merge`` sobre el corpus cargado del store clonaba el
    backend DuckDB apuntando al MISMO archivo y hacía el upsert en disco antes
    de dedup, refs→DOI y ``persist_replace``.  Si la corrida abortaba después
    del merge (Ctrl-C en una pasada refs→DOI larga, un error que no es de
    red), los citantes quedaban persistidos con el estado sin transicionar; al
    reintentar ya estaban en ``corpus_ids``, el forward los excluía y el
    ranking salía vacío aunque el carril había crecido.
    """

    def test_aborto_tras_merge_no_persiste_y_el_reintento_rankea(
        self, tmp_path: Path
    ) -> None:
        from bib2graph.cli.commands.chain import run_chain

        path = tmp_path / "lib.duckdb"
        _seed_store_with_rows(
            path,
            [
                _row("P1", source_id="W1", references_id=["R1", "R2"]),
                _row("P2", source_id="W2", references_id=["R3"]),
            ],
        )

        def aborting(request: httpx.Request) -> httpx.Response:
            flt = dict(request.url.params).get("filter", "")
            if flt.startswith("openalex_id:"):
                raise RuntimeError("corte a mitad de la pasada refs→DOI")
            results = _eleven_citers() if "cites:" in flt else []
            return httpx.Response(
                200,
                json={"results": results, "meta": {"count": len(results)}},
                headers=_HDR,
            )

        with pytest.raises(RuntimeError):
            run_chain(
                path,
                direction="forward",
                top=2,
                transport=httpx.MockTransport(aborting),
            )

        # Nada del intento abortado quedó en el archivo.
        state, n = _store_state(path)
        assert state is None
        assert n == 2

        result = run_chain(
            path,
            direction="forward",
            top=2,
            transport=_transport(calls=[], citing=_eleven_citers()),
        )
        assert result["new_candidates"] == 11
        assert result["candidates_found"] == 11
        assert len(result["ranking_preview"]) == 10
