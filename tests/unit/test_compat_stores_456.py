"""#456 (ADR 0075): hallazgos C-2…C-6 de la prueba con 43 stores reales.

- C-2: ``export --format arrow`` avisa si la red embebida está desactualizada.
- C-3: el ``.bib`` exportado sigue siendo válido con llaves sin pareja.
- C-4: archivo de un DuckDB más nuevo → un solo mensaje, sin «bloqueado», con
  la receta para volver al formato 1.x.
- C-5: la migración del store no deja la cache ``networks/`` falsamente stale.
- C-6: ``validate`` informa ids y el comando ``curate reject`` de arreglo.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest
from click.testing import CliRunner
from test_lanes_253a import _make_v1_store

import bib2graph.backends.duckdb as backend_mod
from bib2graph.backends.memory import compute_corpus_hash
from bib2graph.schemas import CORPUS_SCHEMA

pytestmark = pytest.mark.integration


def _row(
    id: str,
    *,
    title: str | None = "Paper",
    status: str = "accepted",
    references_id: list[str] | None = None,
    authors_raw: list[str] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(CORPUS_SCHEMA.names)
    row.update(
        id=id,
        title=title,
        year=2020,
        provider="openalex",
        is_seed=True,
        curation_status=status,
        references_id=references_id,
        authors_raw=authors_raw,
    )
    return row


def _persist(path: Path, rows: list[dict[str, Any]]) -> None:
    from bib2graph.corpus import Corpus
    from bib2graph.stores.duckdb import DuckDBStore

    table = pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)
    store = DuckDBStore(path)
    try:
        store.persist(Corpus.from_arrow(table))
    finally:
        store.close()


def _workspace(tmp_path: Path) -> Any:
    from bib2graph.workspace import Workspace

    return Workspace.init(tmp_path / "ws", "ws")


def _coupled_rows() -> list[dict[str, Any]]:
    return [
        _row("doi:p1", references_id=["R1", "R2"]),
        _row("doi:p2", references_id=["R1", "R3"]),
        _row("doi:p3", references_id=["R2", "R4"]),
    ]


# ---------------------------------------------------------------------------
# C-2 — export con red desactualizada
# ---------------------------------------------------------------------------


def _export_arrow(ws: Any) -> dict[str, Any]:
    from bib2graph.cli import b2g

    result = CliRunner().invoke(
        b2g,
        ["--workspace", str(ws.root), "export", "--format", "arrow", "--json"],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    envelope: dict[str, Any] = json.loads(result.output)
    return envelope


def test_export_avisa_red_desactualizada(tmp_path: Path) -> None:
    from bib2graph.cli.commands.build import run_build

    ws = _workspace(tmp_path)
    _persist(ws.library_path, _coupled_rows())
    run_build(ws.library_path, out_dir=ws.networks_dir)

    fresh = _export_arrow(ws)
    assert not any("desactualizada" in w for w in fresh["warnings"])

    _persist(ws.library_path, [_row("doi:p4", references_id=["R1"])])
    stale = _export_arrow(ws)
    assert stale["data"]["network_type"] == "bibliographic_coupling"
    msg = [w for w in stale["warnings"] if "desactualizada" in w]
    assert len(msg) == 1
    assert "b2g build --source openalex" in msg[0]


# ---------------------------------------------------------------------------
# C-3 — llaves desbalanceadas en el .bib
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Ailton Ferreira [UNIFESP} Santos", "Ailton Ferreira [UNIFESP Santos"),
        ("{Sin cerrar", "Sin cerrar"),
        ("a } b { c", "a  b  c"),
        ("The {DNA} of {X {Y}}", "The {DNA} of {X {Y}}"),
        ("sin llaves", "sin llaves"),
    ],
)
def test_balance_braces(raw: str, expected: str) -> None:
    from bib2graph.exporters.bibtex import _balance_braces

    assert _balance_braces(raw) == expected


def test_bib_con_llave_huerfana_sigue_siendo_valido(tmp_path: Path) -> None:
    pytest.importorskip("bibtexparser")
    import bibtexparser

    from bib2graph.exporters.bibtex import BibtexExporter

    title = "Institutional changes in Technical Assistance"
    rows = [
        _row(
            "src:8dda1dac284fa59e",
            title=title,
            authors_raw=["Ailton Ferreira [UNIFESP} Santos", "B. Autor"],
        ),
        _row("doi:ok", title="Otro", authors_raw=["C. Autor"]),
    ]
    out = BibtexExporter().export(
        pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA), tmp_path / "c.bib"
    )
    lib = bibtexparser.parse_string(out.read_text(encoding="utf-8"))
    assert lib.failed_blocks == []
    entries = {e.key: e for e in lib.entries}
    assert set(entries) == {"src:8dda1dac284fa59e", "doi:ok"}
    bad = entries["src:8dda1dac284fa59e"]
    assert bad["title"] == title
    assert bad["author"] == "Ailton Ferreira [UNIFESP Santos and B. Autor"


# ---------------------------------------------------------------------------
# C-4 — archivo de un DuckDB más nuevo
# ---------------------------------------------------------------------------

_NEWER_MSG = (
    "IO Error: Trying to read a database file with version number 69, but we "
    "can only read versions between 64 and 68.\nThe database file was created "
    "with a newer version of DuckDB."
)


def test_duckdb_mas_nuevo_mensaje_unico_sin_bloqueo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bib2graph.cli._errors import StoreError
    from bib2graph.cli._store import open_store_readonly

    path = tmp_path / "library.duckdb"
    path.write_bytes(b"")

    def _boom(p: str) -> duckdb.DuckDBPyConnection:
        raise duckdb.IOException(_NEWER_MSG)

    monkeypatch.setattr(backend_mod, "_connect", _boom)
    with pytest.raises(StoreError) as info:
        open_store_readonly(path)
    msg = str(info.value)
    assert msg.count("No se puede abrir") == 1
    assert "bloqueado por otro" not in msg
    assert "No está bloqueado" in msg
    assert "STORAGE_VERSION 'v1.0.0'" in msg
    assert "COPY FROM DATABASE" in msg


def test_receta_de_bajada_produce_archivo_legible(tmp_path: Path) -> None:
    """La receta del mensaje (ADR 0061) produce un store que el backend abre."""
    from bib2graph.stores.duckdb import DuckDBStore

    src = tmp_path / "library.duckdb"
    _persist(src, _coupled_rows())
    if backend_mod._DUCKDB_MAJOR < 2:
        pytest.skip("STORAGE_VERSION en ATTACH requiere DuckDB 2")
    con = duckdb.connect()
    con.execute(f"ATTACH '{src.as_posix()}' AS src")
    dst = tmp_path / "library_v1.duckdb"
    con.execute(f"ATTACH '{dst.as_posix()}' AS v1 (STORAGE_VERSION 'v1.0.0')")
    con.execute("COPY FROM DATABASE src TO v1")
    con.close()
    store = DuckDBStore(dst)
    try:
        assert len(store.load().to_arrow()) == 3
    finally:
        store.close()


# ---------------------------------------------------------------------------
# C-5 — la migración no invalida la cache de redes
# ---------------------------------------------------------------------------


def _v1_workspace(tmp_path: Path, *, seal: str | None = None) -> Any:
    """Workspace con un store v1 y ``networks/`` sellado como lo hacía 0.15."""
    ws = _workspace(tmp_path)
    ws.library_path.unlink()
    _make_v1_store(ws.library_path)
    if seal is None:
        con = duckdb.connect(str(ws.library_path))
        raw = con.sql("SELECT * EXCLUDE (_seq) FROM corpus ORDER BY _seq")
        seal = compute_corpus_hash(raw.to_arrow_table())
        con.close()
    ws.networks_dir.mkdir(parents=True, exist_ok=True)
    (ws.networks_dir / ".corpus_hash").write_text(seal, encoding="utf-8")
    return ws


def test_migracion_v1_no_deja_cache_stale_y_resella(tmp_path: Path) -> None:
    from bib2graph.service.reads import networks_cache_staleness

    ws = _v1_workspace(tmp_path)
    before = ws.read_networks_corpus_hash()
    assert networks_cache_staleness(ws) == (False, ws.provider)
    resealed = ws.read_networks_corpus_hash()
    assert resealed != before
    # Re-sellado: la siguiente lectura compara contra el hash nuevo.
    assert networks_cache_staleness(ws)[0] is False
    assert ws.read_networks_corpus_hash() == resealed


def test_migracion_no_oculta_un_stale_previo(tmp_path: Path) -> None:
    from bib2graph.service.reads import networks_cache_staleness

    ws = _v1_workspace(tmp_path, seal="hash-de-un-corpus-anterior")
    assert networks_cache_staleness(ws)[0] is True
    assert ws.read_networks_corpus_hash() == "hash-de-un-corpus-anterior"


def test_migracion_no_oculta_cambios_posteriores(tmp_path: Path) -> None:
    from bib2graph.service.reads import networks_cache_staleness
    from bib2graph.stores.duckdb import DuckDBStore

    ws = _v1_workspace(tmp_path)
    DuckDBStore(ws.library_path).close()  # migra
    _persist(ws.library_path, [_row("doi:nuevo")])
    assert networks_cache_staleness(ws)[0] is True


# ---------------------------------------------------------------------------
# C-6 — validate con papers sin título
# ---------------------------------------------------------------------------


def test_validate_informa_ids_y_fix_command(tmp_path: Path) -> None:
    from bib2graph.cli._errors import DataError
    from bib2graph.cli.commands.validate import run_validate

    p = tmp_path / "t.duckdb"
    _persist(
        p,
        [
            _row("doi:ok"),
            _row("doi:sin1", title=""),
            _row("doi:sin2", title="", status="candidate"),
            _row("doi:rech", title="", status="rejected"),
        ],
    )
    with pytest.raises(DataError) as info:
        run_validate(p)
    msg = str(info.value)
    assert "2 papers sin título (ids: doi:sin1, doi:sin2)" in msg
    assert "filas:" not in msg
    assert "b2g curate reject --source openalex --ids doi:sin1 --ids doi:sin2" in msg


def test_validate_tras_rechazar_queda_advertencia_con_ids(tmp_path: Path) -> None:
    from bib2graph.cli.commands.validate import run_validate

    p = tmp_path / "t.duckdb"
    _persist(p, [_row("doi:ok"), _row("doi:sin", title="", status="rejected")])
    data = run_validate(p)
    assert data["valid"] is True
    assert data["warnings"] == [
        "1 papers rechazados sin título (ids: doi:sin); no se tratan como error"
    ]
