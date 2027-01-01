"""ADR 0054 D2 (#353): migración del store v3 -> v4 y compat de snapshot.

Vive en ``tests/unit`` (y no en ``tests/integration``) para reusar los fixtures
v1 de ``test_lanes_253a``; lleva igualmente el marker ``integration`` (DuckDB).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from click.testing import CliRunner
from test_lanes_253a import _make_v1_store

from bib2graph.backends.duckdb import DuckDBBackend
from bib2graph.cli import b2g
from bib2graph.constants import Col
from bib2graph.corpus import CorpusSnapshot, _compute_id, read_corpus_parquet
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.stores.duckdb import DuckDBStore
from bib2graph.workspace import Workspace

pytestmark = pytest.mark.integration


def _old_doi_id(doi: str) -> str:
    """Id ``doi:`` con la regla vieja de ``_compute_id`` (lower + https://doi.org/)."""
    valor = doi.lower().removeprefix("https://doi.org/").removeprefix("http://doi.org/")
    return f"doi:{hashlib.sha256(valor.encode()).hexdigest()[:16]}"


def _decision(action: str, at: str) -> str:
    return json.dumps(
        [{"action": action, "decided_by": "t", "decided_at": at, "source": None}]
    )


def _row(
    id_: str,
    provider: str,
    *,
    doi: str | None,
    seq: int,
    title: str = "T",
    source_id: str | None = None,
    is_seed: bool = True,
    status: str = "candidate",
    provenance: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {name: None for name in CORPUS_SCHEMA.names}
    row.update(
        {
            Col.ID: id_,
            Col.PROVIDER: provider,
            Col.DOI: doi,
            Col.SOURCE_ID: source_id,
            Col.TITLE: title,
            Col.YEAR: 2020,
            Col.IS_SEED: is_seed,
            Col.CURATION_STATUS: status,
            Col.PROVENANCE: provenance,
            "_seq": seq,
        }
    )
    return row


def _make_v3_store(
    path: Path,
    rows: list[dict[str, Any]],
    external: list[tuple[str, str, str]] = (),  # type: ignore[assignment]
) -> None:
    """Store v3: esquema vigente + filas crudas + ``schema_version = 3``."""
    DuckDBStore(path).close()
    con = duckdb.connect(str(path))
    try:
        schema = CORPUS_SCHEMA.append(pa.field("_seq", pa.int64()))
        table = pa.Table.from_pylist(rows, schema=schema)
        con.register("_rows", table)
        cols = ", ".join(schema.names)
        con.execute(f"INSERT INTO corpus ({cols}) SELECT {cols} FROM _rows")
        con.unregister("_rows")
        for paper_id, engine, id_ in external:
            con.execute(
                "INSERT INTO external_ids VALUES (?, ?, ?)", [paper_id, engine, id_]
            )
        con.execute("UPDATE store_meta SET value = '3' WHERE key = 'schema_version'")
    finally:
        con.close()


def _raw(path: Path, sql: str) -> list[tuple[Any, ...]]:
    con = duckdb.connect(str(path))
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _open(path: Path, provider: str = "openalex") -> DuckDBStore:
    return DuckDBStore(path, provider=provider)  # type: ignore[arg-type]


def _report(path: Path) -> dict[str, Any]:
    (value,) = _raw(path, "SELECT value FROM store_meta WHERE key='migration_v4'")[0]
    return json.loads(value)  # type: ignore[no-any-return]


NEW = _compute_id("10.1/x", None, "T", 2020)


def test_bib_y_doaj_convergen_y_la_curacion_viaja(tmp_path: Path) -> None:
    path = tmp_path / "lib.duckdb"
    _make_v3_store(
        path,
        [
            _row(_old_doi_id("doi:10.1/x"), "openalex", doi="doi:10.1/x", seq=1),
            _row(
                _old_doi_id("10.1/x"),
                "doaj",
                doi="10.1/x",
                seq=1,
                status="accepted",
                provenance=_decision("accepted", "2026-01-01T00:00:00+00:00"),
            ),
        ],
    )
    _open(path).close()
    rows = _raw(path, "SELECT id, provider, doi, curation_status FROM corpus")
    assert sorted(rows) == [
        (NEW, "doaj", "10.1/x", "accepted"),
        (NEW, "openalex", "10.1/x", "accepted"),  # D2.2: la curación se sincronizó
    ]
    assert _raw(path, "SELECT value FROM store_meta WHERE key='schema_version'") == [
        ("5",)
    ]


def test_colision_en_el_mismo_carril_fusiona(tmp_path: Path) -> None:
    path = tmp_path / "lib.duckdb"
    _make_v3_store(
        path,
        [
            _row(
                _old_doi_id("https://dx.doi.org/10.1/x"),
                "openalex",
                doi="https://dx.doi.org/10.1/x",
                seq=3,
                is_seed=True,
                provenance=_decision("accepted", "2026-01-01T00:00:00+00:00"),
                status="accepted",
            ),
            _row(
                _old_doi_id("10.1/x"),
                "openalex",
                doi="10.1/x",
                seq=7,
                is_seed=False,
                title="T",
            ),
            _row("src:otro", "openalex", doi=None, seq=5, title="Otro"),
        ],
    )
    _open(path).close()
    rows = _raw(path, "SELECT id, doi, _seq, is_seed, provenance FROM corpus")
    by_id = {r[0]: r for r in rows}
    assert set(by_id) == {NEW, "src:otro"}
    assert by_id[NEW][1:4] == ("10.1/x", 3, True)  # menor _seq, is_seed OR
    assert "accepted" in by_id[NEW][4]
    rep = _report(path)
    assert rep["rows_merged"] == 1
    assert rep["curation_conflicts"] == []


def test_is_seed_or_aunque_gane_la_fila_no_semilla(tmp_path: Path) -> None:
    path = tmp_path / "lib.duckdb"
    _make_v3_store(
        path,
        [
            _row(_old_doi_id("10.1/x"), "openalex", doi="10.1/x", seq=1, is_seed=True),
            _row(
                _old_doi_id("doi:10.1/x"),
                "openalex",
                doi="doi:10.1/x",
                seq=2,
                is_seed=False,
            ),
        ],
    )
    _open(path).close()
    assert _raw(path, "SELECT id, is_seed FROM corpus") == [(NEW, True)]


def _event(
    action: str, *, fetched_at: str | None = None, decided_at: str | None = None
) -> dict[str, Any]:
    return {
        "action": action,
        "decided_by": "t" if decided_at else None,
        "decided_at": decided_at,
        "fetched_at": fetched_at,
        "source": None,
    }


def test_fusion_toma_los_escalares_de_la_fila_cuya_curacion_gana(
    tmp_path: Path,
) -> None:
    """#383: título y estado salen de la MISMA fila (la que gana la curación)."""
    path = tmp_path / "lib.duckdb"
    _make_v3_store(
        path,
        [
            _row(
                _old_doi_id("doi:10.1/x"),
                "openalex",
                doi="doi:10.1/x",
                seq=1,
                title="Titulo de la aceptada",
                status="accepted",
                provenance=json.dumps(
                    [_event("accepted", decided_at="2026-02-01T00:00:00+00:00")]
                ),
            ),
            {
                **_row(
                    _old_doi_id("10.1/x"),
                    "openalex",
                    doi="10.1/x",
                    seq=2,
                    title="Titulo de la candidata",
                    provenance=json.dumps(
                        [_event("fetched", fetched_at="2026-01-15T00:00:00+00:00")]
                    ),
                ),
                Col.ABSTRACT: "solo la candidata trae abstract",
            },
        ],
    )
    _open(path).close()
    ((title, status, abstract),) = _raw(
        path, "SELECT title, curation_status, abstract FROM corpus"
    )
    assert (title, status) == ("Titulo de la aceptada", "accepted")
    assert abstract == "solo la candidata trae abstract"  # el nulo se completa


def test_fusion_sin_decisiones_humanas_ancla_en_la_primera_aparicion(
    tmp_path: Path,
) -> None:
    path = tmp_path / "lib.duckdb"
    _make_v3_store(
        path,
        [
            _row(_old_doi_id("10.1/x"), "openalex", doi="10.1/x", seq=9, title="B"),
            _row(
                _old_doi_id("doi:10.1/x"),
                "openalex",
                doi="doi:10.1/x",
                seq=4,
                title="A",
            ),
        ],
    )
    _open(path).close()
    assert _raw(path, "SELECT title, _seq FROM corpus") == [("A", 4)]


def test_fusion_ordena_la_provenance_cronologicamente(tmp_path: Path) -> None:
    path = tmp_path / "lib.duckdb"
    _make_v3_store(
        path,
        [
            _row(
                _old_doi_id("doi:10.1/x"),
                "openalex",
                doi="doi:10.1/x",
                seq=1,
                status="accepted",
                provenance=json.dumps(
                    [
                        _event("fetched", fetched_at="2026-01-10T00:00:00+00:00"),
                        _event("accepted", decided_at="2026-03-01T00:00:00+00:00"),
                    ]
                ),
            ),
            _row(
                _old_doi_id("10.1/x"),
                "openalex",
                doi="10.1/x",
                seq=2,
                provenance=json.dumps(
                    [_event("fetched", fetched_at="2026-02-01T00:00:00+00:00")]
                ),
            ),
        ],
    )
    _open(path).close()
    ((prov,),) = _raw(path, "SELECT provenance FROM corpus")
    stamps = [e["decided_at"] or e["fetched_at"] for e in json.loads(prov)]
    assert stamps == [
        "2026-01-10T00:00:00+00:00",
        "2026-02-01T00:00:00+00:00",
        "2026-03-01T00:00:00+00:00",
    ]


def _conflict_store(path: Path) -> None:
    _make_v3_store(
        path,
        [
            _row(
                _old_doi_id("doi:10.1/x"),
                "openalex",
                doi="doi:10.1/x",
                seq=1,
                status="accepted",
                provenance=_decision("accepted", "2026-01-01T00:00:00+00:00"),
            ),
            _row(
                _old_doi_id("10.1/x"),
                "openalex",
                doi="10.1/x",
                seq=2,
                status="rejected",
                provenance=_decision("rejected", "2026-02-01T00:00:00+00:00"),
            ),
        ],
    )


def test_conflicto_de_curacion_gana_la_mas_reciente_y_se_reporta(
    tmp_path: Path,
) -> None:
    path = tmp_path / "lib.duckdb"
    _conflict_store(path)
    store = _open(path)
    try:
        pending = store.backend.pending_v4_curation_conflicts()
    finally:
        store.close()
    assert _raw(path, "SELECT curation_status FROM corpus") == [("rejected",)]
    assert _report(path)["curation_conflicts"] == [NEW]
    assert pending == [NEW]
    prov = _raw(path, "SELECT provenance FROM corpus")[0][0]
    assert "accepted" in prov and "rejected" in prov  # el log no pierde eventos


def test_status_avisa_y_el_aviso_se_apaga_al_redecidir(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "w", "w")
    ws.library_path.unlink()
    _conflict_store(ws.library_path)

    def run(*args: str) -> dict[str, Any]:
        result = CliRunner().invoke(b2g, ["--workspace", str(ws.root), *args])
        return json.loads(result.stdout.strip().splitlines()[-1])  # type: ignore[no-any-return]

    env = run("status", "--json")
    assert any(NEW in w for w in env["warnings"])
    run("curate", "accept", "--ids", NEW, "--json")
    env = run("status", "--json")
    assert not any(NEW in w for w in env["warnings"])


def test_doi_basura_en_fila_doi_cae_a_src_o_tt(tmp_path: Path) -> None:
    path = tmp_path / "lib.duckdb"
    _make_v3_store(
        path,
        [
            _row(_old_doi_id("n/a"), "openalex", doi="n/a", seq=1, source_id="W9"),
            _row(_old_doi_id("-"), "openalex", doi="-", seq=2, title="Sin ancla"),
        ],
    )
    _open(path).close()
    assert sorted(_raw(path, "SELECT id, doi FROM corpus")) == sorted(
        [
            (_compute_id(None, "W9", "T", 2020), None),
            (_compute_id(None, None, "Sin ancla", 2020), None),
        ]
    )


def test_filas_src_tt_con_doi_sucio_normalizan_doi_y_conservan_id(
    tmp_path: Path,
) -> None:
    path = tmp_path / "lib.duckdb"
    src_id = _compute_id(None, "W1", "T", 2020)
    tt_id = _compute_id(None, None, "Otro", 2020)
    _make_v3_store(
        path,
        [
            _row(
                src_id, "openalex", doi="https://doi.org/10.9/A", seq=1, source_id="W1"
            ),
            _row(tt_id, "openalex", doi="basura", seq=2, title="Otro"),
        ],
    )
    _open(path).close()
    assert sorted(_raw(path, "SELECT id, doi FROM corpus")) == sorted(
        [(src_id, "10.9/a"), (tt_id, None)]
    )


def test_external_ids_se_remapea(tmp_path: Path) -> None:
    path = tmp_path / "lib.duckdb"
    old = _old_doi_id("doi:10.1/x")
    _make_v3_store(
        path,
        [_row(old, "openalex", doi="doi:10.1/x", seq=1)],
        external=[(old, "openalex", "W7")],
    )
    store = _open(path)
    try:
        assert store.backend.external_ids_for(NEW) == {"openalex": "W7"}
    finally:
        store.close()


def test_cadena_completa_desde_v1_llega_a_v4_y_segunda_apertura_es_noop(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v1.duckdb"
    _make_v1_store(path)
    _open(path).close()
    assert _raw(path, "SELECT value FROM store_meta WHERE key='schema_version'") == [
        ("5",)
    ]
    before = _raw(path, "SELECT * FROM corpus ORDER BY _seq")
    report = _report(path)
    _open(path).close()
    assert _raw(path, "SELECT * FROM corpus ORDER BY _seq") == before
    assert _report(path) == report  # no re-migró


def test_fallo_en_v3_a_v4_hace_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "lib.duckdb"
    old = _old_doi_id("doi:10.1/x")
    _make_v3_store(path, [_row(old, "openalex", doi="doi:10.1/x", seq=1)])

    def boom(self: DuckDBBackend, ids: Any) -> None:
        raise RuntimeError("falla al final de la migración")

    with monkeypatch.context() as m:
        m.setattr(DuckDBBackend, "_sync_curation_across_lanes", boom)
        with pytest.raises(RuntimeError, match="al final"):
            DuckDBBackend(path=path)
    assert _raw(path, "SELECT id, doi FROM corpus") == [(old, "doi:10.1/x")]
    assert _raw(path, "SELECT value FROM store_meta WHERE key='schema_version'") == [
        ("3",)
    ]
    assert _raw(path, "SELECT 1 FROM store_meta WHERE key='migration_v4'") == []
    # Reintentable.
    _open(path).close()
    assert _raw(path, "SELECT id FROM corpus") == [(NEW,)]


def test_store_mas_nuevo_falla_sin_tocar(tmp_path: Path) -> None:
    from bib2graph.backends.duckdb import StoreSchemaError

    path = tmp_path / "lib.duckdb"
    DuckDBStore(path).close()
    _raw(path, "UPDATE store_meta SET value='6' WHERE key='schema_version'")
    with pytest.raises(StoreSchemaError):
        DuckDBStore(path)


# ---------------------------------------------------------------------------
# Compat de snapshot < v4
# ---------------------------------------------------------------------------


def _write_snapshot(
    folder: Path, rows: list[dict[str, Any]], version: str | None
) -> None:
    folder.mkdir(parents=True)
    table = pa.Table.from_pylist(
        [{k: v for k, v in r.items() if k != "_seq"} for r in rows],
        schema=CORPUS_SCHEMA,
    )
    if version is not None:
        table = table.replace_schema_metadata(
            {b"bib2graph.schema_version": version.encode()}
        )
    pq.write_table(table, str(folder / "corpus.parquet"))  # type: ignore[no-untyped-call]
    if version is not None:
        (folder / "manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": version,
                    "corpus_hash": "x",
                    "lib_version": "0",
                    "created_at": "2026-01-01T00:00:00+00:00",
                }
            ),
            encoding="utf-8",
        )


@pytest.mark.parametrize("version", ["3", None])
def test_snapshot_v3_compat_doi(tmp_path: Path, version: str | None) -> None:
    rows = [
        _row(_old_doi_id("doi:10.1/x"), "openalex", doi="doi:10.1/x", seq=1),
        _row(
            _old_doi_id("10.1/x"),
            "openalex",
            doi="10.1/x",
            seq=2,
            is_seed=False,
        ),
        _row(_old_doi_id("n/a"), "openalex", doi="n/a", seq=3, source_id="W9"),
    ]
    _write_snapshot(tmp_path / "s", rows, version)
    table = read_corpus_parquet(tmp_path / "s" / "corpus.parquet")
    assert table.column(Col.ID).to_pylist() == [NEW, _compute_id(None, "W9", "T", 2020)]
    assert table.column(Col.DOI).to_pylist() == ["10.1/x", None]
    assert table.column(Col.IS_SEED).to_pylist() == [True, True]
    if version is not None:
        snap = CorpusSnapshot.load(tmp_path / "s")
        assert len(snap.corpus.to_arrow()) == 2


def test_snapshot_v4_normaliza_doi_y_reancla_id(tmp_path: Path) -> None:
    """H6 (e2e 0.16): la columna ``doi`` se normaliza también en un parquet v4."""
    old = _old_doi_id("doi:10.1/x")
    _write_snapshot(
        tmp_path / "s", [_row(old, "openalex", doi="doi:10.1/x", seq=1)], "4"
    )
    table = read_corpus_parquet(tmp_path / "s" / "corpus.parquet")
    assert table.column(Col.DOI).to_pylist() == ["10.1/x"]
    assert table.column(Col.ID).to_pylist() == [NEW]


def test_status_envelope_topa_conflictos_a_10_con_total(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D7: migration_v4_conflicts trae hasta 10 ids; el total va aparte."""
    from bib2graph.backends.duckdb import DuckDBBackend

    ids = [f"doi:10.1/{i:02d}" for i in range(13)]
    monkeypatch.setattr(
        DuckDBBackend, "pending_v4_curation_conflicts", lambda self: ids
    )
    ws = Workspace.init(tmp_path / "w", "w")
    result = CliRunner().invoke(b2g, ["--workspace", str(ws.root), "status", "--json"])
    env = json.loads(result.stdout.strip().splitlines()[-1])
    assert env["data"]["migration_v4_conflicts"] == ids[:10]
    assert env["data"]["migration_v4_conflicts_total"] == 13
    assert any("13 paper(s)" in w and "y 3 más" in w for w in env["warnings"])
