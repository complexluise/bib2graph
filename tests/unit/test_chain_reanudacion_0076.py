"""Tests — ADR 0076: el forward de ``chain`` se reanuda tras un corte por ``--budget``.

Antes, una segunda corrida con el mismo ``--budget`` gastaba las llamadas en las
mismas primeras semillas (0 candidatos nuevos). Ahora el forward avanza lote a
lote, guarda qué semillas completó y la próxima corrida sigue por las que
faltan. También cubre el progreso por semilla (antes "0/1 lote").

Marcador: ``unit`` (DuckDB en tmp_path + ``httpx.MockTransport``, sin red).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pyarrow as pa
import pytest

from bib2graph.corpus import Corpus
from bib2graph.schemas import CORPUS_SCHEMA

pytestmark = pytest.mark.unit

_HEADERS = {"x-openalex-api-version": "2026-05-01"}


def _seed(id_: str, source_id: str) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(CORPUS_SCHEMA.names)
    row.update(
        id=id_,
        source_id=source_id,
        title=f"Paper {id_}",
        year=2020,
        provider="openalex",
        is_seed=True,
        curation_status="candidate",
    )
    return row


def _store(path: Path, seeds: list[str]) -> None:
    from bib2graph.stores.duckdb import DuckDBStore

    rows = [_seed(f"P{s}", s) for s in seeds]
    store = DuckDBStore(path)
    store.persist(Corpus.from_arrow(pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)))
    store.close()


def _work(citer: str, cites: list[str]) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{citer}",
        "doi": None,
        "title": f"Citing {citer}",
        "display_name": f"Citing {citer}",
        "publication_year": 2022,
        "language": "en",
        "abstract_inverted_index": None,
        "authorships": [],
        "keywords": [],
        "referenced_works": [f"https://openalex.org/{c}" for c in cites],
        "primary_location": None,
        "type": "article",
    }


def _transport(calls: list[str], *, pages: int = 1) -> httpx.MockTransport:
    """Cada semilla ``Wn`` tiene un citante ``Cn``; ``pages`` > 1 pagina el lote."""

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        flt = params.get("filter", "")
        if "cites:" not in flt:
            return httpx.Response(
                200,
                json={"results": [], "meta": {"count": 0, "next_cursor": None}},
                headers=_HEADERS,
            )
        calls.append(flt)
        seeds = flt.split("cites:")[1].split(",")[0].split("|")
        cursor = params.get("cursor", "*")
        page = 0 if cursor == "*" else int(cursor)
        results = [_work(f"C{s[1:]}p{page}", [s]) for s in seeds]
        nxt = str(page + 1) if page + 1 < pages else None
        return httpx.Response(
            200,
            json={"results": results, "meta": {"count": 0, "next_cursor": nxt}},
            headers=_HEADERS,
        )

    return httpx.MockTransport(handler)


def _seeds_in(calls: list[str]) -> list[str]:
    out: list[str] = []
    for flt in calls:
        out.extend(flt.split("cites:")[1].split(",")[0].split("|"))
    return out


@pytest.fixture()
def chunk_of_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bib2graph.foraging.forager.FORWARD_CHUNK", 1)


@pytest.mark.usefixtures("chunk_of_one")
class TestReanudacion:
    def test_segunda_corrida_sigue_por_las_semillas_pendientes(
        self, tmp_path: Path
    ) -> None:
        from bib2graph.cli.commands.chain import run_chain

        lib = tmp_path / "lib.duckdb"
        _store(lib, ["W1", "W2", "W3"])

        calls1: list[str] = []
        r1 = run_chain(lib, direction="forward", budget=1, transport=_transport(calls1))
        assert _seeds_in(calls1) == ["W1"]
        assert r1["forward_resume"] == {"skipped": 0, "done": 1, "pending": 2}
        assert any("Quedan 2 semilla(s)" in w for w in r1["warnings"])

        calls2: list[str] = []
        r2 = run_chain(lib, direction="forward", budget=1, transport=_transport(calls2))
        assert _seeds_in(calls2) == ["W2"], "no debe repetir W1"
        assert r2["forward_resume"] == {"skipped": 1, "done": 1, "pending": 1}
        assert r2["new_candidates"] >= 1
        assert any("Reanudando el forward" in w for w in r2["warnings"])

        calls3: list[str] = []
        r3 = run_chain(lib, direction="forward", budget=1, transport=_transport(calls3))
        assert _seeds_in(calls3) == ["W3"]
        assert r3["forward_resume"]["pending"] == 0

        # Pasada completa: el cursor se limpia y la siguiente empieza de cero.
        calls4: list[str] = []
        run_chain(lib, direction="forward", transport=_transport(calls4))
        assert _seeds_in(calls4) == ["W1", "W2", "W3"]

    def test_restart_descarta_el_cursor(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain

        lib = tmp_path / "lib.duckdb"
        _store(lib, ["W1", "W2"])
        run_chain(lib, direction="forward", budget=1, transport=_transport([]))

        calls: list[str] = []
        run_chain(
            lib,
            direction="forward",
            budget=1,
            restart=True,
            transport=_transport(calls),
        )
        assert _seeds_in(calls) == ["W1"]

    def test_otros_parametros_no_reusan_el_cursor(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain

        lib = tmp_path / "lib.duckdb"
        _store(lib, ["W1", "W2"])
        run_chain(lib, direction="forward", budget=1, transport=_transport([]))

        calls: list[str] = []
        run_chain(
            lib,
            direction="forward",
            budget=1,
            max_citing_per_paper=7,
            transport=_transport(calls),
        )
        assert _seeds_in(calls) == ["W1"]

    def test_sin_corte_no_deja_cursor(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.chain import run_chain

        lib = tmp_path / "lib.duckdb"
        _store(lib, ["W1", "W2"])
        run_chain(lib, direction="forward", budget=100, transport=_transport([]))

        calls: list[str] = []
        run_chain(lib, direction="forward", budget=100, transport=_transport(calls))
        assert _seeds_in(calls) == ["W1", "W2"]


def test_lote_cortado_a_mitad_no_cuenta_como_completo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un lote cuya paginación cortó el budget queda pendiente (se repite)."""
    from bib2graph.cli.commands.chain import run_chain

    # El mock pagina por cursor, que es la paginación con key.
    monkeypatch.setenv("OPENALEX_API_KEY", "test-key")
    lib = tmp_path / "lib.duckdb"
    _store(lib, ["W1", "W2"])
    r1 = run_chain(
        lib, direction="forward", budget=1, transport=_transport([], pages=3)
    )
    assert r1["forward_resume"]["pending"] == 2

    calls: list[str] = []
    run_chain(lib, direction="forward", budget=1, transport=_transport(calls, pages=3))
    assert _seeds_in(calls) == ["W1", "W2"]


def test_lote_cortado_marca_las_semillas_que_llegaron_al_tope(tmp_path: Path) -> None:
    """En un lote cortado, la semilla que ya juntó --max-citing queda hecha."""
    from bib2graph.cli.commands.chain import run_chain

    lib = tmp_path / "lib.duckdb"
    _store(lib, ["W1", "W2"])
    # 1 citante por semilla por página; tope 1 → ambas llegan al tope en la
    # primera página aunque la paginación quede cortada.
    r1 = run_chain(
        lib,
        direction="forward",
        budget=1,
        max_citing_per_paper=1,
        transport=_transport([], pages=3),
    )
    assert r1["forward_resume"]["pending"] == 0


def test_forward_avanza_por_lotes_con_progreso_por_semilla(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S-20: 120 semillas → 3 pedidos (50/50/20) y barra con total = semillas."""
    from bib2graph.foraging import Forager

    totals: list[int] = []
    updates: list[int] = []

    class _Bar:
        def __init__(self, *, total: int, **_: Any) -> None:
            totals.append(total)

        def __enter__(self) -> _Bar:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def update(self, n: int) -> None:
            updates.append(n)

    monkeypatch.setattr("tqdm.tqdm", _Bar)

    class _Source:
        def __init__(self) -> None:
            self.chunks: list[list[str]] = []

        def fetch_citing_batch(
            self, ids: list[str], *, max_per_paper: int | None = None
        ) -> dict[str, list[str]]:
            self.chunks.append(list(ids))
            return {i: [] for i in ids}

    seeds = [f"W{n}" for n in range(120)]
    rows = [_seed(f"P{s}", s) for s in seeds]
    corpus = Corpus.from_arrow(pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA))
    src = _Source()
    ranked = Forager(src).chain(corpus, direction="forward")
    assert [len(c) for c in src.chunks] == [50, 50, 20]
    assert totals == [120]
    assert updates == [50, 50, 20]
    assert len(ranked.forward_done_ids) == 120
    assert ranked.forward_pending_ids == []
