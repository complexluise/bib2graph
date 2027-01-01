"""Tests de #435 (ADR 0064): leer e incorporar la base intelectual.

Cubre:
1. ``get_refs`` / ``b2g read refs``: referencias NO incorporadas ordenadas por
   nº de papers del scope que las citan; exclusión por id/source_id/DOI;
   consolidación por DOI; metadatos por lote con red, lo local con
   ``--no-network``; ``--budget``; degradación ante fallo de red; read-only.
2. ``b2g chain --direction backward --materialize``: incorpora las referencias
   elegidas como candidatas ``chaining_backward`` (no semillas), las saca de
   ``referenced_but_not_fetched`` y respeta ``--min-scent``/``--max-candidates``/
   ``--budget``; validaciones de uso y estimación en ``--preview``.
3. La salida del backward dice cuántas quedaron registradas y cómo incorporarlas.

Sin red real: ``httpx.MockTransport`` que simula ``/works?filter=openalex_id:…``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.constants import Col, CurationStatus
from bib2graph.schemas import CORPUS_SCHEMA, ProvenanceEvent
from bib2graph.sources.openalex import OpenAlexSource

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _row(
    id: str,
    *,
    source_id: str | None = None,
    doi: str | None = None,
    is_seed: bool = True,
    curation_status: str = "candidate",
    references_id: list[str] | None = None,
    references_doi: list[str | None] | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "source_id": source_id or id,
        "doi": doi,
        "title": f"Paper {id}",
        "year": 2020,
        "abstract": None,
        "source": None,
        "language": "en",
        "publisher": None,
        "research_areas": None,
        "provider": "openalex",
        "is_seed": is_seed,
        "curation_status": curation_status,
        "provenance": None,
        "authors_raw": None,
        "authors_id": None,
        "authors_affiliations": None,
        "keywords_raw": None,
        "keywords_id": None,
        "institutions_raw": None,
        "institutions_id": None,
        "references_id": references_id,
        "references_doi": references_doi,
        "cited_by_id": None,
    }


def _workspace(tmp_path: Path, rows: list[dict[str, Any]]) -> Any:
    from bib2graph.corpus import Corpus
    from bib2graph.cycle import CycleState
    from bib2graph.stores.duckdb import DuckDBStore
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "ws")
    store = DuckDBStore(ws.library_path)
    store.persist(Corpus.from_arrow(pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)))
    store.backend.set_loop_state(CycleState.SEEDED, cycle_round=1)
    store.close()
    return ws


# Corpus: 3 semillas + 1 rechazado.
#   R1 citada por S1, S2, S3 (3) · R2 por S1, S2 (2) · R3 por S3 (1)
#   R4 solo por el rechazado X · S2 aparece como referencia de S1 (ya está)
#   R5/R6 comparten DOI (duplicado del motor) → citadas por S1 y S3 → 2
#   R7 tiene el DOI de S3 → ya incorporada por DOI
def _rows() -> list[dict[str, Any]]:
    return [
        _row(
            "S1",
            doi="10.1/s1",
            references_id=["R1", "R2", "S2", "R5"],
            references_doi=[None, None, "10.1/s2", "10.9/dup"],
        ),
        _row("S2", doi="10.1/s2", references_id=["R1", "R2"]),
        _row(
            "S3",
            doi="10.1/s3",
            references_id=["R1", "R3", "R6", "R7"],
            references_doi=[None, None, "10.9/dup", "10.1/s3"],
        ),
        _row(
            "X",
            is_seed=False,
            curation_status="rejected",
            references_id=["R4"],
        ),
    ]


_WORKS: dict[str, dict[str, Any]] = {
    f"R{i}": {
        "id": f"https://openalex.org/R{i}",
        "doi": f"https://doi.org/10.5/r{i}" if i != 5 else "https://doi.org/10.9/dup",
        "title": f"Referencia {i}",
        "publication_year": 1990 + i,
        "referenced_works": [],
    }
    for i in range(1, 8)
}


class _FakeOpenAlex:
    """Simula ``GET /works?filter=openalex_id:A|B`` y registra los lotes pedidos."""

    def __init__(self, works: dict[str, dict[str, Any]], *, fail: bool = False):
        self.works = works
        self.fail = fail
        self.batches: list[list[str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.fail:
            raise httpx.ConnectError("sin red", request=request)
        params = parse_qs(urlparse(str(request.url)).query)
        flt = params.get("filter", [""])[0]
        ids = flt.split(":", 1)[1].split("|") if flt.startswith("openalex_id:") else []
        self.batches.append(ids)
        results = [self.works[i] for i in ids if i in self.works]
        return httpx.Response(
            200,
            json={"results": results, "meta": {"count": len(results)}},
            headers={"x-openalex-api-version": "2026-05-01"},
        )

    def source(self) -> OpenAlexSource:
        return OpenAlexSource(transport=httpx.MockTransport(self.handler))


def _json_line(stdout: str) -> dict[str, Any]:
    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    assert len(lines) == 1, stdout
    return json.loads(lines[0])


# ---------------------------------------------------------------------------
# 1. get_refs — servicio
# ---------------------------------------------------------------------------


def test_get_refs_sin_red_ordena_y_excluye_lo_incorporado(tmp_path: Path) -> None:
    from bib2graph.service.reads import get_refs

    ws = _workspace(tmp_path, _rows())
    data = get_refs(ws, n=10)

    ids = [r["ref_id"] for r in data["refs"]]
    # R1 (3), R5+R6 consolidadas (2), R2 (2), R3 (1). S2 está en el corpus,
    # R7 entra por DOI, R4 solo la cita un rechazado (scope active).
    assert ids == ["R1", "R2", "R5", "R3"]
    assert [r["count"] for r in data["refs"]] == [3, 2, 2, 1]
    dup = next(r for r in data["refs"] if r["ref_id"] == "R5")
    assert dup["aliases"] == ["R6"]
    assert dup["doi"] == "10.9/dup"
    assert data["total"] == 4
    assert data["network"] is False
    assert data["resolved"] == 0
    assert all(r["title"] is None for r in data["refs"])
    assert data["fix_command"] == (
        "b2g chain --direction backward --materialize --scope active --min-scent 1"
    )


def test_get_refs_scope_all_cuenta_rechazados_y_min_count(tmp_path: Path) -> None:
    from bib2graph.service.reads import get_refs

    ws = _workspace(tmp_path, _rows())
    assert "R4" in [r["ref_id"] for r in get_refs(ws, n=10, scope="all")["refs"]]
    filtered = get_refs(ws, n=10, min_count=2)
    assert [r["ref_id"] for r in filtered["refs"]] == ["R1", "R2", "R5"]
    assert filtered["fix_command"].endswith("--min-scent 2")


def test_get_refs_resuelve_solo_el_top_por_lotes(tmp_path: Path) -> None:
    from bib2graph.service.reads import get_refs

    ws = _workspace(tmp_path, _rows())
    fake = _FakeOpenAlex(_WORKS)
    data = get_refs(ws, n=2, source=fake.source())

    assert len(fake.batches) == 1
    assert sorted(fake.batches[0]) == ["R1", "R2"]
    assert data["refs"][0] == {
        "ref_id": "R1",
        "count": 3,
        "title": "Referencia 1",
        "year": 1991,
        "doi": "10.5/r1",
        "aliases": [],
        "registered": False,
    }
    assert data["resolved"] == 2
    assert data["budget_used"] == 1
    assert data["network"] is True


def test_get_refs_budget_cero_no_llama(tmp_path: Path) -> None:
    from bib2graph.service.reads import get_refs

    ws = _workspace(tmp_path, _rows())
    fake = _FakeOpenAlex(_WORKS)
    data = get_refs(ws, n=3, source=fake.source(), budget=0)

    assert fake.batches == []
    assert data["budget_stopped"] is True
    assert any("--budget agotado" in w for w in data["warnings"])


def test_get_refs_fallo_de_red_degrada(tmp_path: Path) -> None:
    from bib2graph.service.reads import get_refs

    ws = _workspace(tmp_path, _rows())
    fake = _FakeOpenAlex(_WORKS, fail=True)
    data = get_refs(ws, n=3, source=fake.source())

    assert [r["ref_id"] for r in data["refs"]] == ["R1", "R2", "R5"]
    assert any("No se pudieron resolver" in w for w in data["warnings"])


def test_get_refs_es_read_only(tmp_path: Path) -> None:
    from bib2graph.service.reads import get_refs
    from bib2graph.stores.duckdb import DuckDBStore

    ws = _workspace(tmp_path, _rows())
    store = DuckDBStore(ws.library_path)
    before = store.backend.corpus_hash()
    store.close()

    get_refs(ws, n=5, source=_FakeOpenAlex(_WORKS).source())

    store = DuckDBStore(ws.library_path)
    assert store.backend.corpus_hash() == before
    assert store.backend.referenced_refs_count() == 0
    store.close()


def test_get_refs_vacio_es_honesto(tmp_path: Path) -> None:
    from bib2graph.service.reads import get_refs

    ws = _workspace(tmp_path, [_row("S1")])
    data = get_refs(ws)
    assert data["refs"] == []
    assert data["fix_command"] is None
    assert "reason" in data


def test_consolidate_refs_une_citantes_sin_sumar_dobles() -> None:
    from bib2graph.service.reads import consolidate_refs

    out = consolidate_refs(
        [
            {
                "ref_id": "A",
                "citers": {"p1", "p2"},
                "doi": "10/x",
                "title": None,
                "year": None,
                "aliases": [],
            },
            {
                "ref_id": "B",
                "citers": {"p2", "p3", "p4"},
                "doi": "10/x",
                "title": "T",
                "year": 2000,
                "aliases": [],
            },
            {
                "ref_id": "C",
                "citers": {"p1"},
                "doi": None,
                "title": None,
                "year": None,
                "aliases": [],
            },
        ]
    )
    merged = next(e for e in out if e["doi"] == "10/x")
    assert merged["ref_id"] == "B"
    assert merged["aliases"] == ["A"]
    assert merged["citers"] == {"p1", "p2", "p3", "p4"}
    assert merged["title"] == "T"
    assert any(e["ref_id"] == "C" for e in out)


def _version_work(wid: str, title: str, year: int, doi: str | None) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{wid}",
        "doi": f"https://doi.org/{doi}" if doi else None,
        "title": title,
        "publication_year": year,
        "authorships": [{"author": {"display_name": "Ana Pérez"}}],
        "referenced_works": [],
    }


def test_get_refs_consolida_versiones_de_la_misma_obra(tmp_path: Path) -> None:
    """Preprint y publicada (dos works de OpenAlex, sin DOI común) citadas por
    papers distintos cuentan como una sola referencia (#441, ADR 0070)."""
    from bib2graph.service.reads import get_refs

    ws = _workspace(
        tmp_path,
        [
            _row("S1", references_id=["V1", "R3"]),
            _row("S2", references_id=["V2"]),
            _row("S3", references_id=["R3"]),
        ],
    )
    works = {
        "V1": _version_work(
            "V1", "Deep learning for citation network analysis", 2020, "10.5/v1"
        ),
        "V2": _version_work(
            "V2", "Deep Learning for Citation Network Analysis", 2019, None
        ),
        "R3": _version_work("R3", "An unrelated classic on sociology", 1980, None),
    }
    data = get_refs(ws, n=5, source=_FakeOpenAlex(works).source())

    by_id = {r["ref_id"]: r for r in data["refs"]}
    assert set(by_id) == {"V1", "R3"}  # V2 fundida en la publicada (con DOI)
    assert by_id["V1"]["count"] == 2
    assert by_id["V1"]["aliases"] == ["V2"]
    assert by_id["R3"]["count"] == 2
    assert data["total"] == 2


def test_consolidate_refs_sin_titulos_no_agrupa_versiones() -> None:
    from bib2graph.service.reads import consolidate_refs

    entries = [
        {
            "ref_id": r,
            "citers": {r},
            "doi": None,
            "title": None,
            "year": None,
            "aliases": [],
        }
        for r in ("A", "B")
    ]
    assert len(consolidate_refs(entries)) == 2


# ---------------------------------------------------------------------------
# 1b. CLI read refs
# ---------------------------------------------------------------------------


def test_cli_read_refs_no_network_json(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, _rows())
    result = CliRunner().invoke(
        b2g,
        [
            "--workspace",
            str(ws.root),
            "read",
            "refs",
            "--top",
            "2",
            "--no-network",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    env = _json_line(result.stdout)
    assert env["command"] == "read refs"
    assert [r["ref_id"] for r in env["data"]["refs"]] == ["R1", "R2"]
    assert "warnings" not in env["data"]
    assert any("Sin red" in w for w in env["warnings"])


def test_cli_read_refs_resuelve_con_source_inyectada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bib2graph.cli.commands import read as read_mod

    ws = _workspace(tmp_path, _rows())
    fake = _FakeOpenAlex(_WORKS)
    monkeypatch.setattr(read_mod, "_refs_source", lambda _p, _e: fake.source())
    result = CliRunner().invoke(
        b2g, ["--workspace", str(ws.root), "read", "refs", "--top", "1"]
    )
    assert result.exit_code == 0, result.output
    assert "Referencia 1" in result.output
    assert "--materialize" in result.output


def test_cli_read_refs_no_network_con_budget_es_uso(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, _rows())
    result = CliRunner().invoke(
        b2g,
        [
            "--workspace",
            str(ws.root),
            "read",
            "refs",
            "--no-network",
            "--budget",
            "1",
            "--json",
        ],
    )
    assert result.exit_code == 1


# ---------------------------------------------------------------------------
# 2. chain --materialize
# ---------------------------------------------------------------------------


def test_discard_referenced_refs_en_ambos_backends(tmp_path: Path) -> None:
    from bib2graph.backends.duckdb import DuckDBBackend
    from bib2graph.backends.memory import InMemoryBackend

    empty = pa.Table.from_pylist([], schema=CORPUS_SCHEMA)
    for backend in (InMemoryBackend(empty), DuckDBBackend(path=tmp_path / "x.duckdb")):
        backend.add_referenced_refs(["A", "B", "C"], cycle_round=1)
        assert backend.discard_referenced_refs(["B", "Z"]) == 1
        assert backend.referenced_refs() == ["A", "C"]
        assert backend.discard_referenced_refs([]) == 0


def _chain(ws: Any, fake: _FakeOpenAlex, **kwargs: Any) -> dict[str, Any]:
    from bib2graph.cli.commands.chain import run_chain

    return run_chain(
        ws.library_path,
        direction=kwargs.pop("direction", "backward"),
        transport=httpx.MockTransport(fake.handler),
        **kwargs,
    )


def _lane_rows(ws: Any) -> list[dict[str, Any]]:
    from bib2graph.stores.duckdb import DuckDBStore

    store = DuckDBStore(ws.library_path)
    try:
        return store.load().to_arrow().to_pylist()
    finally:
        store.close()


def test_backward_sin_materialize_registra_y_dice_como_incorporar(
    tmp_path: Path,
) -> None:
    ws = _workspace(tmp_path, _rows())
    data = _chain(ws, _FakeOpenAlex(_WORKS))

    assert data["materialized"] == 0
    assert data["registered_refs"] == data["registered_refs_total"] > 0
    assert data["next_commands"] == [
        "b2g read refs --top 20",
        "b2g chain --direction backward --materialize --min-scent 2",
    ]
    assert len(_lane_rows(ws)) == 4


def test_materialize_min_scent_incorpora_como_chaining_backward(
    tmp_path: Path,
) -> None:
    from bib2graph.stores.duckdb import DuckDBStore

    ws = _workspace(tmp_path, _rows())
    fake = _FakeOpenAlex(_WORKS)
    data = _chain(ws, fake, materialize=True, min_scent=2)

    # Origen = todo el corpus (sin --scope): R1 (3) y R2 (2) pasan el umbral.
    assert data["materialize"]["selected"] == 2
    assert data["materialized"] == 2
    assert data["new_candidates"] == 2
    assert sorted(fake.batches[0]) == ["R1", "R2"]

    rows = {r[Col.SOURCE_ID]: r for r in _lane_rows(ws)}
    for ref in ("R1", "R2"):
        row = rows[ref]
        assert row[Col.IS_SEED] is False
        assert row[Col.CURATION_STATUS] == CurationStatus.CANDIDATE
        events = ProvenanceEvent.parse_list(row[Col.PROVENANCE])
        assert events[0].source_kind == "chaining_backward"
        assert events[0].source == "chaining:backward"
        assert events[0].chaining_hop == 1

    store = DuckDBStore(ws.library_path)
    registered = set(store.backend.referenced_refs())
    store.close()
    assert "R1" not in registered and "R2" not in registered
    assert "R3" in registered
    assert data["registered_refs_total"] == len(registered)


def test_materialize_max_candidates_es_el_top_n(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, _rows())
    fake = _FakeOpenAlex(_WORKS)
    data = _chain(ws, fake, materialize=True, max_candidates=1)
    assert fake.batches[0] == ["R1"]
    assert data["materialized"] == 1


def test_materialize_budget_corta_y_deja_registradas(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, _rows())
    fake = _FakeOpenAlex(_WORKS)
    data = _chain(ws, fake, materialize=True, min_scent=1, budget=0)

    assert fake.batches == []
    assert data["materialized"] == 0
    assert data["materialize"]["pending"] == data["materialize"]["selected"] > 0
    assert data["budget_stopped"] is True
    assert any("--materialize" in w for w in data["warnings"])
    assert len(_lane_rows(ws)) == 4


def test_materialize_fallo_de_red_no_tira_la_corrida(tmp_path: Path) -> None:
    ws = _workspace(tmp_path, _rows())
    data = _chain(ws, _FakeOpenAlex(_WORKS, fail=True), materialize=True, min_scent=1)
    assert data["materialized"] == 0
    assert any("--materialize falló" in w for w in data["warnings"])
    assert data["registered_refs_total"] > 0


@pytest.mark.parametrize(
    ("kwargs", "msg"),
    [
        ({"materialize": True}, "necesita un tope"),
        ({"materialize": True, "min_scent": 1, "direction": "forward"}, "backward"),
        ({"min_scent": 2}, "solo aplica con --materialize"),
        ({"materialize": True, "min_scent": 0}, "positivo"),
    ],
)
def test_materialize_validaciones(
    tmp_path: Path, kwargs: dict[str, Any], msg: str
) -> None:
    from bib2graph.service.errors import UsageError

    ws = _workspace(tmp_path, _rows())
    with pytest.raises(UsageError, match=msg):
        _chain(ws, _FakeOpenAlex(_WORKS), **kwargs)


def test_preview_estima_materialize(tmp_path: Path) -> None:
    from bib2graph.cli.commands.chain import run_chain

    ws = _workspace(tmp_path, _rows())
    data = run_chain(
        ws.library_path,
        direction="backward",
        preview=True,
        materialize=True,
        min_scent=2,
    )
    assert data["materialize_estimate"] == 2
    assert data["materialize_calls"] == 1


def test_cli_chain_materialize_salida_humana(tmp_path: Path, monkeypatch: Any) -> None:
    from bib2graph.sources import registry

    ws = _workspace(tmp_path, _rows())
    fake = _FakeOpenAlex(_WORKS)
    real = registry.make_source

    def _fake_make_source(provider: Any, **kwargs: Any) -> Any:
        kwargs["transport"] = httpx.MockTransport(fake.handler)
        return real(provider, **kwargs)

    monkeypatch.setattr("bib2graph.cli.commands.chain.make_source", _fake_make_source)
    result = CliRunner().invoke(
        b2g,
        [
            "--workspace",
            str(ws.root),
            "chain",
            "--direction",
            "backward",
            "--materialize",
            "--min-scent",
            "2",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Referencias incorporadas (chaining:backward): 2" in result.output
    assert "b2g read refs --top 20" in result.output
