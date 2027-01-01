"""#453 / ADR 0072 — ``work_type`` y ``cited_by_count`` en el corpus canónico.

- Schema: dos columnas nullable al final de ``CORPUS_SCHEMA`` (v5).
- Fuentes: OpenAlex (``type``/``cited_by_count``), S2 (``publicationTypes``/
  ``citationCount``), DOAJ (``article``) y BibTeX (``@tipo``).
- Store: migración v4 -> v5 por ``ALTER TABLE ADD COLUMN`` (barata, transaccional,
  respeta la huella ``ingest_fixpoint`` de ADR 0071 y el ``corpus_hash``).
- Merge D3: el entrante no nulo gana; un nulo no borra lo que había.
- Lecturas y exports: ``read stats --group-by type``, ``read list --sort
  cited_by_count``/``--type``, ``curate dump``, nodos de red, BibTeX.
- ``hydrate --missing type,cited_by_count`` completa un store migrado.

Marcador: ``unit`` (MockTransport, sin red real).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb
import httpx
import networkx as nx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from click.testing import CliRunner

from bib2graph.backends.duckdb import DuckDBBackend
from bib2graph.backends.memory import InMemoryBackend, compute_corpus_hash
from bib2graph.cli import b2g
from bib2graph.constants import Col
from bib2graph.corpus import Corpus, read_corpus_parquet
from bib2graph.schemas import CORPUS_SCHEMA, SCHEMA_VERSION
from bib2graph.stores.duckdb import DuckDBStore

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _sin_red(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.setattr("time.sleep", lambda *_: None)


def _row(pid: str, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict.fromkeys(CORPUS_SCHEMA.names)
    base.update(
        {
            Col.ID: pid,
            Col.PROVIDER: "openalex",
            Col.TITLE: f"Título {pid}",
            Col.YEAR: 2020,
            Col.IS_SEED: True,
            Col.CURATION_STATUS: "candidate",
            Col.PROVENANCE: "[]",
            Col.AUTHORS_RAW: ["Ana Pérez"],
            Col.AUTHORS_ID: ["A1"],
            Col.CITED_BY_ID: [],
        }
    )
    base.update(kw)
    return base


def _table(rows: list[dict[str, Any]]) -> pa.Table:
    return pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)


def _raw(path: Path, sql: str) -> list[tuple[Any, ...]]:
    con = duckdb.connect(str(path))
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def _columns(path: Path) -> list[str]:
    return [
        r[0]
        for r in _raw(
            path,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'corpus' ORDER BY ordinal_position",
        )
    ]


def _downgrade_to_v4(path: Path) -> None:
    """Deja un store v5 como uno v4 real: sin las columnas nuevas y ``"4"``."""
    con = duckdb.connect(str(path))
    try:
        con.execute("ALTER TABLE corpus DROP COLUMN work_type")
        con.execute("ALTER TABLE corpus DROP COLUMN cited_by_count")
        con.execute("UPDATE store_meta SET value = '4' WHERE key = 'schema_version'")
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def test_schema_v5_agrega_dos_columnas_nullable_al_final() -> None:
    assert SCHEMA_VERSION == "5"
    assert CORPUS_SCHEMA.names[-2:] == [Col.WORK_TYPE, Col.CITED_BY_COUNT]
    assert CORPUS_SCHEMA.field(Col.WORK_TYPE).type == pa.string()
    assert CORPUS_SCHEMA.field(Col.CITED_BY_COUNT).type == pa.int64()
    assert CORPUS_SCHEMA.field(Col.WORK_TYPE).nullable
    assert CORPUS_SCHEMA.field(Col.CITED_BY_COUNT).nullable


def test_store_nuevo_y_migrado_tienen_el_mismo_orden_de_columnas(
    tmp_path: Path,
) -> None:
    fresh = tmp_path / "fresh.duckdb"
    DuckDBStore(fresh).close()
    migrated = tmp_path / "old.duckdb"
    DuckDBStore(migrated).close()
    _downgrade_to_v4(migrated)
    DuckDBStore(migrated).close()
    assert _columns(fresh) == _columns(migrated)
    assert _columns(fresh)[-3:] == ["_seq", "work_type", "cited_by_count"]


# ---------------------------------------------------------------------------
# Fuentes
# ---------------------------------------------------------------------------


def test_openalex_mapea_type_y_cited_by_count() -> None:
    from bib2graph.sources.openalex import _FIELDS, _work_to_row

    assert "cited_by_count" in _FIELDS.split(",")
    assert "type" in _FIELDS.split(",")
    row = _work_to_row(
        {
            "id": "https://openalex.org/W1",
            "title": "T",
            "type": "Preprint",
            "cited_by_count": 42,
        },
        equation_id=None,
        fetched_at="2027-01-01T00:00:00+00:00",
    )
    assert row[Col.WORK_TYPE] == "preprint"
    assert row[Col.CITED_BY_COUNT] == 42
    empty = _work_to_row({"id": "W2"}, equation_id=None, fetched_at="x")
    assert empty[Col.WORK_TYPE] is None
    assert empty[Col.CITED_BY_COUNT] is None


@pytest.mark.parametrize(
    ("types", "expected"),
    [
        (["JournalArticle"], "article"),
        (["JournalArticle", "Review"], "review"),
        (["Conference"], "article"),
        (["BookSection"], "book-chapter"),
        (["Rareza"], "other"),
        ([], None),
        (None, None),
    ],
)
def test_s2_mapea_publication_types(types: Any, expected: str | None) -> None:
    from bib2graph.sources.semanticscholar import _SEARCH_FIELDS, _paper_to_row

    assert "publicationTypes" in _SEARCH_FIELDS.split(",")
    row = _paper_to_row(
        {"paperId": "p1", "title": "T", "publicationTypes": types, "citationCount": 7},
        equation_id=None,
        fetched_at="x",
    )
    assert row[Col.WORK_TYPE] == expected
    assert row[Col.CITED_BY_COUNT] == 7


def test_doaj_es_article_sin_conteo() -> None:
    from bib2graph.sources.doaj import _article_to_row

    row = _article_to_row(
        {"id": "d1", "bibjson": {"title": "T"}}, equation_id=None, fetched_at="x"
    )
    assert row[Col.WORK_TYPE] == "article"
    assert row[Col.CITED_BY_COUNT] is None


def test_bibtex_entrada_a_work_type_y_vuelta() -> None:
    from bib2graph.exporters.bibtex import _infer_entry_type
    from bib2graph.sources.bibtex import bibtex_entry_work_type

    assert bibtex_entry_work_type("Article") == "article"
    assert bibtex_entry_work_type("phdthesis") == "dissertation"
    assert bibtex_entry_work_type("misc") == "other"
    assert bibtex_entry_work_type(None) is None
    assert _infer_entry_type({Col.WORK_TYPE: "book-chapter"}) == "incollection"
    assert _infer_entry_type({Col.WORK_TYPE: "book"}) == "book"
    assert _infer_entry_type({Col.WORK_TYPE: None}) == "article"  # ADR 0050 D4


def test_seed_from_bib_guarda_el_tipo(tmp_path: Path) -> None:
    pytest.importorskip("bibtexparser")
    from bib2graph.sources.bibtex import BibtexSource

    bib = tmp_path / "r.bib"
    bib.write_text(
        "@book{k1, title={Un libro}, year={2001}}\n"
        "@article{k2, title={Un artículo}, year={2002}}\n",
        encoding="utf-8",
    )
    rows = BibtexSource().load(str(bib)).to_arrow().to_pylist()
    assert sorted(r[Col.WORK_TYPE] for r in rows) == ["article", "book"]


# ---------------------------------------------------------------------------
# Merge D3
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("backend", ["memory", "duckdb"])
def test_merge_entrante_no_nulo_gana_y_nulo_no_borra(backend: str) -> None:
    first = _table([_row("doi:10.1/a", work_type="article", cited_by_count=3)])
    corpus = Corpus.from_arrow(
        first,
        backend=InMemoryBackend(first) if backend == "memory" else DuckDBBackend(first),
    )
    newer = corpus.merge(
        Corpus.from_arrow(_table([_row("doi:10.1/a", cited_by_count=5)]))
    )
    row = newer.to_arrow().to_pylist()[0]
    assert row[Col.WORK_TYPE] == "article"  # nulo entrante no borra
    assert row[Col.CITED_BY_COUNT] == 5  # el conteo más reciente gana


def test_corpus_hash_ignora_cited_by_count_y_work_type_nulo() -> None:
    plain = _table([_row("doi:10.1/a")])
    old_schema = plain.drop_columns([Col.WORK_TYPE, Col.CITED_BY_COUNT])
    assert compute_corpus_hash(plain) == compute_corpus_hash(old_schema)
    counted = _table([_row("doi:10.1/a", cited_by_count=99)])
    assert compute_corpus_hash(counted) == compute_corpus_hash(plain)
    typed = _table([_row("doi:10.1/a", work_type="book")])
    assert compute_corpus_hash(typed) != compute_corpus_hash(plain)


# ---------------------------------------------------------------------------
# Migración v4 -> v5
# ---------------------------------------------------------------------------


def _seeded_store(path: Path) -> None:
    store = DuckDBStore(path)
    try:
        store.ingest(
            Corpus.from_arrow(
                _table(
                    [
                        _row("doi:10.1/a", curation_status="accepted"),
                        _row("doi:10.1/b", is_seed=False),
                    ]
                )
            )
        )
    finally:
        store.close()


def test_migracion_v4_a_v5_agrega_columnas_sin_tocar_el_resto(tmp_path: Path) -> None:
    path = tmp_path / "lib.duckdb"
    _seeded_store(path)
    _downgrade_to_v4(path)
    before = _raw(
        path, "SELECT id, provider, curation_status, _seq FROM corpus ORDER BY id"
    )
    store = DuckDBStore(path)
    try:
        hash_v4 = compute_corpus_hash(
            store.load().to_arrow().drop_columns([Col.WORK_TYPE, Col.CITED_BY_COUNT])
        )
        assert store.backend.store_schema_version() == "5"
        table = store.load().to_arrow()
        assert table.column(Col.WORK_TYPE).null_count == 2
        assert table.column(Col.CITED_BY_COUNT).null_count == 2
        assert store.backend.corpus_hash() == hash_v4
    finally:
        store.close()
    after = _raw(
        path, "SELECT id, provider, curation_status, _seq FROM corpus ORDER BY id"
    )
    assert after == before
    # One-shot: reabrir no vuelve a migrar ni falla.
    DuckDBStore(path).close()
    assert _raw(path, "SELECT value FROM store_meta WHERE key='schema_version'") == [
        ("5",)
    ]


def test_migracion_v4_a_v5_respeta_la_huella_de_ingesta(tmp_path: Path) -> None:
    """ADR 0071: la migración no toca las columnas de la huella -> sigue incremental."""
    path = tmp_path / "lib.duckdb"
    _seeded_store(path)
    _downgrade_to_v4(path)
    store = DuckDBStore(path)
    try:
        incremental = store.ingest(
            Corpus.from_arrow(_table([_row("doi:10.1/c", work_type="article")]))
        )
        assert incremental is True
        rows = {r[Col.ID]: r for r in store.load().to_arrow().to_pylist()}
        assert rows["doi:10.1/c"][Col.WORK_TYPE] == "article"
    finally:
        store.close()


def test_migracion_v4_a_v5_es_transaccional(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "lib.duckdb"
    _seeded_store(path)
    _downgrade_to_v4(path)
    original = DuckDBBackend._migrate_v4_to_v5

    def boom(self: DuckDBBackend) -> None:
        original(self)
        raise RuntimeError("falla tras agregar columnas")

    monkeypatch.setattr(DuckDBBackend, "_migrate_v4_to_v5", boom)
    with pytest.raises(RuntimeError, match="tras agregar"):
        DuckDBStore(path)
    assert "work_type" not in _columns(path)
    assert _raw(path, "SELECT value FROM store_meta WHERE key='schema_version'") == [
        ("4",)
    ]
    monkeypatch.setattr(DuckDBBackend, "_migrate_v4_to_v5", original)
    DuckDBStore(path).close()
    assert _columns(path)[-2:] == ["work_type", "cited_by_count"]


def test_snapshot_v4_se_lee_con_columnas_nulas(tmp_path: Path) -> None:
    table = _table([_row("doi:10.1/a")]).drop_columns(
        [Col.WORK_TYPE, Col.CITED_BY_COUNT]
    )
    table = table.replace_schema_metadata({b"bib2graph.schema_version": b"4"})
    pq.write_table(table, str(tmp_path / "corpus.parquet"))
    read = read_corpus_parquet(tmp_path / "corpus.parquet")
    assert read.schema.names == CORPUS_SCHEMA.names
    assert read.column(Col.WORK_TYPE).to_pylist() == [None]


def test_snapshot_v5_conserva_los_campos(tmp_path: Path) -> None:
    corpus = Corpus.from_arrow(
        _table([_row("doi:10.1/a", work_type="book", cited_by_count=8)])
    )
    corpus.snapshot(tmp_path / "snap")
    read = read_corpus_parquet(tmp_path / "snap" / "corpus.parquet")
    assert read.column(Col.WORK_TYPE).to_pylist() == ["book"]
    assert read.column(Col.CITED_BY_COUNT).to_pylist() == [8]


# ---------------------------------------------------------------------------
# CLI: read, curate dump, export, hydrate
# ---------------------------------------------------------------------------


def _envelope(stdout: str) -> dict[str, Any]:
    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1])


def _workspace(tmp_path: Path, rows: list[dict[str, Any]]) -> Path:
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "ws")
    store = DuckDBStore(ws.library_path)
    try:
        store.persist_replace(Corpus.from_arrow(_table(rows)))
    finally:
        store.close()
    return ws.root


_ROWS = [
    _row("doi:10.1/a", work_type="article", cited_by_count=10),
    _row("doi:10.1/b", work_type="preprint", cited_by_count=50, is_seed=False),
    _row("doi:10.1/c", work_type="article", cited_by_count=None, is_seed=False),
    _row("doi:10.1/d", work_type=None, cited_by_count=0, is_seed=False),
]


def _run(root: Path, *args: str) -> dict[str, Any]:
    res = CliRunner().invoke(b2g, ["--workspace", str(root), *args, "--json"])
    assert res.exit_code == 0, res.output
    return _envelope(res.stdout)


def test_read_stats_group_by_type(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _ROWS)
    data = _run(root, "read", "stats", "--group-by", "type")["data"]
    assert data["groups"] == [
        {"key": "article", "count": 2},
        {"key": "preprint", "count": 1},
        {"key": None, "count": 1},
    ]


def test_read_list_sort_cited_by_count_limit_y_type(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _ROWS)
    data = _run(root, "read", "list", "--sort", "cited_by_count", "--limit", "3")[
        "data"
    ]
    assert [p["id"] for p in data["papers"]] == [
        "doi:10.1/b",
        "doi:10.1/a",
        "doi:10.1/d",
    ]
    assert data["count"] == 4
    assert data["papers"][0]["cited_by_count"] == 50
    assert data["papers"][0]["work_type"] == "preprint"
    data = _run(root, "read", "list", "--type", "article")["data"]
    assert [p["id"] for p in data["papers"]] == ["doi:10.1/a", "doi:10.1/c"]


def test_curate_dump_trae_tipo_citas_globales_y_en_corpus(tmp_path: Path) -> None:
    import csv

    rows = [
        _row(
            "doi:10.1/a",
            is_seed=False,
            work_type="article",
            cited_by_count=0,
            cited_by_id=["X1", "X2"],
        ),
    ]
    root = _workspace(tmp_path, rows)
    out = tmp_path / "c.csv"
    _run(root, "curate", "dump", "--out", str(out))
    with out.open(encoding="utf-8-sig") as f:
        row = next(csv.DictReader(f))
    assert row["work_type"] == "article"
    assert row["cited_by_count"] == "0"  # el 0 del proveedor no es "vacío"
    assert row["cited_by_in_corpus"] == "2"


def test_nodos_de_red_usan_la_columna_y_el_conteo_en_corpus() -> None:
    from bib2graph.exporters.node_fields import NODE_FIELDS, enrich_paper_nodes
    from bib2graph.networks.decorate import decorate_graph

    table = _table(
        [
            _row(
                "doi:10.1/a", work_type="article", cited_by_count=120, cited_by_id=["X"]
            ),
            _row("doi:10.1/b"),
        ]
    )
    g: Any = nx.Graph()
    g.add_edge("doi:10.1/a", "doi:10.1/b", weight=1)
    decorate_graph(g, table, "bibliographic_coupling")
    assert g.nodes["doi:10.1/a"]["cited_by_count"] == 120
    assert g.nodes["doi:10.1/a"]["cited_by_in_corpus"] == 1
    assert g.nodes["doi:10.1/a"]["work_type"] == "article"
    assert "cited_by_count" not in g.nodes["doi:10.1/b"]
    # Un GraphML de antes traía cited_by_count = len(cited_by_id): el export lo corrige.
    g.nodes["doi:10.1/b"]["cited_by_count"] = 7
    enrich_paper_nodes(g, table)
    assert "cited_by_count" not in g.nodes["doi:10.1/b"]
    assert g.nodes["doi:10.1/a"]["cited_by_count"] == 120
    assert {"work_type", "cited_by_count", "cited_by_in_corpus"} <= set(NODE_FIELDS)


def test_export_arrow_trae_las_columnas(tmp_path: Path) -> None:
    from pyarrow import feather

    root = _workspace(tmp_path, _ROWS)
    env = _run(root, "export", "--format", "arrow", "--no-network")
    path = next(p for p in env["data"]["files_written"] if p.endswith(".arrow"))
    table = feather.read_table(path)
    assert table.column(Col.CITED_BY_COUNT).to_pylist() == [10, 50, None, 0]
    assert table.column(Col.WORK_TYPE).to_pylist() == [
        "article",
        "preprint",
        "article",
        None,
    ]


def _oa_handler(request: httpx.Request) -> httpx.Response:
    works = [
        {
            "id": "https://openalex.org/W1",
            "doi": "https://doi.org/10.1/a",
            "title": "Título doi:10.1/a",
            "publication_year": 2020,
            "type": "book-chapter",
            "cited_by_count": 33,
        }
    ]
    return httpx.Response(200, json={"results": works, "meta": {"count": 1}})


def test_hydrate_completa_tipo_y_citas_en_un_store_migrado(tmp_path: Path) -> None:
    from bib2graph.cli.commands.hydrate import run_hydrate
    from bib2graph.service.hydrate import parse_fields

    assert {"type", "cited_by_count"} <= set(parse_fields(None))
    root = _workspace(tmp_path, [_row("doi:10.1/a", source_id="W1", doi="10.1/a")])
    from bib2graph.workspace import Workspace

    db = Workspace.open(root).library_path
    _downgrade_to_v4(db)
    data = run_hydrate(
        db, missing="type,cited_by_count", transport=httpx.MockTransport(_oa_handler)
    )
    assert data["filled"] == {"type": 1, "cited_by_count": 1}
    store = DuckDBStore(db)
    try:
        row = store.load().to_arrow().to_pylist()[0]
    finally:
        store.close()
    assert row[Col.WORK_TYPE] == "book-chapter"
    assert row[Col.CITED_BY_COUNT] == 33
    assert row[Col.TITLE] == "Título doi:10.1/a"
