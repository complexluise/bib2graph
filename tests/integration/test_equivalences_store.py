"""ADR 0055 D3/D4/D5: equivalencias en el store (DuckDB) y ``read show``."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import duckdb
import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.backends.memory import compute_corpus_hash
from bib2graph.cli import b2g
from bib2graph.constants import Col, Provider
from bib2graph.corpus import Corpus
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.stores.duckdb import DuckDBStore

pytestmark = pytest.mark.integration

OA = Provider.OPENALEX
DJ = Provider.DOAJ
TITLE = "Café y complejidad"


def _row(
    id_: str,
    provider: str,
    *,
    title: str = TITLE,
    status: str = "candidate",
    provenance: str | None = None,
    year: int = 2019,
) -> dict[str, Any]:
    row: dict[str, Any] = {n: None for n in CORPUS_SCHEMA.names}
    row.update(
        {
            Col.ID: id_,
            Col.PROVIDER: provider,
            Col.TITLE: title,
            Col.YEAR: year,
            Col.IS_SEED: True,
            Col.CURATION_STATUS: status,
            Col.PROVENANCE: provenance,
            Col.AUTHORS_RAW: ["Edgar Morin"],
        }
    )
    return row


def _persist(path: Path, provider: Provider, rows: list[dict[str, Any]]) -> None:
    store = DuckDBStore(path, provider=provider)
    store.persist(Corpus.from_arrow(pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)))
    store.close()


def _sql(path: Path, sql: str) -> list[tuple[Any, ...]]:
    con = duckdb.connect(str(path))
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _status(path: Path) -> dict[tuple[str, str], str]:
    return {
        (i, p): s
        for i, p, s in _sql(path, "SELECT id, provider, curation_status FROM corpus")
    }


def _dt(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def _decision(action: str) -> str:
    return json.dumps(
        [
            {
                "action": action,
                "decided_by": "t",
                "decided_at": "2026-01-01T00:00:00+00:00",
                "source": None,
            }
        ]
    )


@pytest.fixture
def two_lanes(tmp_path: Path) -> Path:
    path = tmp_path / "lib.duckdb"
    _persist(path, OA, [_row("src:W1", "openalex")])
    _persist(path, DJ, [_row("src:D1", "doaj")])
    return path


def test_tabla_derivada_se_forma_al_escribir_el_segundo_carril(two_lanes: Path) -> None:
    rows = _sql(two_lanes, "SELECT id, class_id, evidence FROM paper_equivalences")
    assert sorted(rows) == [
        ("src:D1", "src:D1", "title_year_author"),
        ("src:W1", "src:D1", "title_year_author"),
    ]


def test_aceptar_en_doaj_propaga_a_openalex_y_evento_solo_en_doaj(
    two_lanes: Path,
) -> None:
    dj = DuckDBStore(two_lanes, provider=DJ)
    dj.load().accept(["src:D1"], decided_at=_dt("2026-01-01T00:00:00+00:00"))
    dj.close()
    assert _status(two_lanes) == {
        ("src:W1", "openalex"): "accepted",
        ("src:D1", "doaj"): "accepted",
    }
    prov = dict(_sql(two_lanes, "SELECT provider, provenance FROM corpus"))
    assert "accepted" in (prov["doaj"] or "")
    assert not prov["openalex"]

    # Rechazar después en openalex -> ambos rechazados (D2.2 por clase).
    oa = DuckDBStore(two_lanes, provider=OA)
    oa.load().reject(["src:W1"], decided_at=_dt("2026-02-01T00:00:00+00:00"))
    oa.close()
    assert set(_status(two_lanes).values()) == {"rejected"}


def test_conflicto_previo_a_la_equivalencia_no_cambia_estados(tmp_path: Path) -> None:
    path = tmp_path / "lib.duckdb"
    _persist(
        path,
        OA,
        [
            _row(
                "src:W1",
                "openalex",
                status="accepted",
                provenance=_decision("accepted"),
            )
        ],
    )
    _persist(
        path,
        DJ,
        [_row("src:D1", "doaj", status="rejected", provenance=_decision("rejected"))],
    )
    assert _sql(path, "SELECT count(*) FROM paper_equivalences") == [(0,)]
    assert _status(path) == {
        ("src:W1", "openalex"): "accepted",
        ("src:D1", "doaj"): "rejected",
    }


def test_decision_humana_previa_se_propaga_al_formarse_la_clase(tmp_path: Path) -> None:
    path = tmp_path / "lib.duckdb"
    _persist(
        path,
        OA,
        [
            _row(
                "src:W1",
                "openalex",
                status="accepted",
                provenance=_decision("accepted"),
            )
        ],
    )
    _persist(path, DJ, [_row("src:D1", "doaj")])
    assert _status(path)[("src:D1", "doaj")] == "accepted"


def test_recalculo_idempotente(two_lanes: Path) -> None:
    before = sorted(_sql(two_lanes, "SELECT * FROM paper_equivalences"))
    store = DuckDBStore(two_lanes, provider=DJ)
    backend = store.backend
    assert backend._rebuild_equivalences() == []  # sin clases nuevas ni cambiadas
    backend._rebuild_equivalences()
    store.close()
    assert sorted(_sql(two_lanes, "SELECT * FROM paper_equivalences")) == before


def test_equivalencia_desaparece_y_estados_sincronizados_se_quedan(
    two_lanes: Path,
) -> None:
    dj = DuckDBStore(two_lanes, provider=DJ)
    dj.load().accept(["src:D1"], decided_at=_dt("2026-01-01T00:00:00+00:00"))
    dj.close()
    # Un segundo id con la misma clave en DOAJ vuelve ambigua la clave.
    _persist(two_lanes, DJ, [_row("src:D1", "doaj"), _row("src:D2", "doaj")])
    assert _sql(two_lanes, "SELECT count(*) FROM paper_equivalences") == [(0,)]
    assert _status(two_lanes)[("src:W1", "openalex")] == "accepted"


def test_un_solo_carril_no_llama_a_la_funcion_pura(tmp_path: Path) -> None:
    path = tmp_path / "lib.duckdb"
    with patch("bib2graph.equivalence.compute_equivalences") as spy:
        _persist(path, OA, [_row("src:W1", "openalex")])
        spy.assert_not_called()
    assert _sql(path, "SELECT count(*) FROM paper_equivalences") == [(0,)]


def test_poblacion_inicial_y_segunda_apertura_no_recalcula(two_lanes: Path) -> None:
    con = duckdb.connect(str(two_lanes))
    con.execute("DELETE FROM paper_equivalences")
    con.execute("DELETE FROM store_meta WHERE key = 'equivalences_version'")
    con.close()

    DuckDBStore(two_lanes, provider=OA).close()
    assert _sql(two_lanes, "SELECT count(*) FROM paper_equivalences") == [(2,)]
    assert _sql(
        two_lanes, "SELECT value FROM store_meta WHERE key = 'equivalences_version'"
    ) == [("1",)]

    with patch("bib2graph.equivalence.compute_equivalences") as spy:
        DuckDBStore(two_lanes, provider=OA).close()
        spy.assert_not_called()


def test_corpus_hash_independiente_de_la_tabla(two_lanes: Path) -> None:
    def h() -> str:
        s = DuckDBStore(two_lanes, provider=OA)
        try:
            return compute_corpus_hash(s.load().to_arrow())
        finally:
            s.close()

    with_table = h()
    con = duckdb.connect(str(two_lanes))
    con.execute("DELETE FROM paper_equivalences")
    con.close()
    assert h() == with_table


def test_equivalents_of(two_lanes: Path) -> None:
    store = DuckDBStore(two_lanes, provider=OA)
    try:
        assert store.backend.equivalents_of("src:W1") == [
            {"id": "src:D1", "providers": ["doaj"], "evidence": "title_year_author"}
        ]
        assert store.backend.equivalents_of("nope") == []
    finally:
        store.close()


def test_paridad_mono_carril_con_in_memory() -> None:
    """Un Corpus en memoria es mono-carril: la curación coincide con DuckDB."""
    rows = [
        _row("src:W1", "openalex"),
        _row("src:W2", "openalex", title="Otro trabajo largo"),
    ]
    table = pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)
    when = _dt("2026-01-01T00:00:00+00:00")
    mem = Corpus.from_arrow(table).accept(["src:W1"], decided_at=when)
    from bib2graph.backends.duckdb import DuckDBBackend

    db = DuckDBBackend(table).apply_curation(
        ["src:W1"], action="accepted", by="t", decided_at=when.isoformat()
    )
    assert (
        mem.to_arrow().column(Col.CURATION_STATUS).to_pylist()
        == db.to_arrow().column(Col.CURATION_STATUS).to_pylist()
    )
    assert db.equivalents_of("src:W1") == []


# ---------------------------------------------------------------------------
# read show
# ---------------------------------------------------------------------------


def _ws_with_lanes(tmp_path: Path) -> Any:
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "ws")
    _persist(ws.library_path, OA, [_row("src:W1", "openalex")])
    _persist(ws.library_path, DJ, [_row("src:D1", "doaj")])
    return ws


def test_read_show_equivalents_json_y_humano(tmp_path: Path) -> None:
    ws = _ws_with_lanes(tmp_path)
    runner = CliRunner()
    args = ["--workspace", str(ws.root), "read", "show", "--id", "src:W1"]
    res = runner.invoke(b2g, [*args, "--source", "openalex", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout.strip().splitlines()[-1])["data"]
    assert data["equivalents"] == [
        {"id": "src:D1", "providers": ["doaj"], "evidence": "title_year_author"}
    ]
    human = runner.invoke(b2g, [*args, "--source", "openalex"])
    assert "Equivalentes:" in human.output
    assert "src:D1 (doaj)" in human.output


def test_read_show_equivalents_lista_vacia(tmp_path: Path) -> None:
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "ws")
    _persist(ws.library_path, OA, [_row("src:W1", "openalex")])
    res = CliRunner().invoke(
        b2g,
        ["--workspace", str(ws.root), "read", "show", "--id", "src:W1", "--json"],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout.strip().splitlines()[-1])["data"]
    assert data["equivalents"] == []
