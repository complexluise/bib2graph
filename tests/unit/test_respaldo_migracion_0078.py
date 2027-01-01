"""ADR 0078 — respaldo del store antes de la migración automática.

Abrir un store de schema viejo (``"1"`` a ``"4"``) lo migra a la versión vigente,
también desde un comando de lectura como ``status``.  Antes de migrar se copia
el archivo junto al store (nombre con versión de origen y destino) y se avisa
una sola vez en stderr.  Si la copia no se puede hacer, no se migra.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.backends.duckdb import StoreSchemaError, migration_backup_path
from bib2graph.cli import b2g
from bib2graph.constants import Col
from bib2graph.corpus import Corpus
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.stores.duckdb import DuckDBStore


def _row(pid: str) -> dict[str, Any]:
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
            Col.AUTHORS_RAW: ["Ana Ejemplo"],
            Col.AUTHORS_ID: ["A0000000001"],
            Col.CITED_BY_ID: [],
        }
    )
    return base


def _schema_version(path: Path) -> str:
    con = duckdb.connect(str(path), read_only=True)
    try:
        row = con.execute(
            "SELECT value FROM store_meta WHERE key = 'schema_version'"
        ).fetchone()
        assert row is not None
        return str(row[0])
    finally:
        con.close()


def _v4_store(path: Path) -> None:
    """Crea un store v5 y lo deja como un v4 real (sin columnas v5, ``"4"``)."""
    store = DuckDBStore(path)
    try:
        store.ingest(
            Corpus.from_arrow(
                pa.Table.from_pylist(
                    [_row("doi:10.1/a"), _row("doi:10.1/b")], schema=CORPUS_SCHEMA
                )
            )
        )
    finally:
        store.close()
    con = duckdb.connect(str(path))
    try:
        con.execute("ALTER TABLE corpus DROP COLUMN work_type")
        con.execute("ALTER TABLE corpus DROP COLUMN cited_by_count")
        con.execute("UPDATE store_meta SET value = '4' WHERE key = 'schema_version'")
    finally:
        con.close()


def test_nombre_del_respaldo_lleva_version_origen_y_destino(tmp_path: Path) -> None:
    path = tmp_path / "library.duckdb"
    assert (
        migration_backup_path(path, "1").name == "library.duckdb.schema-v1.pre-v5.bak"
    )


def test_migrar_respalda_antes_y_avisa_una_vez(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "library.duckdb"
    _v4_store(path)
    capsys.readouterr()

    store = DuckDBStore(path)
    try:
        backup = store.backend.migration_backup
        assert store.backend.store_schema_version() == "5"
    finally:
        store.close()

    assert backup == tmp_path / "library.duckdb.schema-v4.pre-v5.bak"
    assert backup.is_file()
    # El respaldo es el store ANTES de migrar.
    assert _schema_version(backup) == "4"
    err = capsys.readouterr().err
    assert "v4 a v5" in err
    assert str(backup) in err
    assert "anteriores de bib2graph ya no abren" in err

    # Segunda apertura: ya es v5 → ni respaldo nuevo ni aviso.
    DuckDBStore(path).close()
    assert capsys.readouterr().err == ""
    assert sorted(p.name for p in tmp_path.iterdir() if ".bak" in p.name) == [
        backup.name
    ]


def test_store_vigente_no_se_respalda(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "library.duckdb"
    DuckDBStore(path).close()
    store = DuckDBStore(path)
    try:
        assert store.backend.migration_backup is None
    finally:
        store.close()
    assert not any(".bak" in p.name for p in tmp_path.iterdir())
    assert capsys.readouterr().err == ""


def test_respaldo_previo_no_se_pisa(tmp_path: Path) -> None:
    path = tmp_path / "library.duckdb"
    _v4_store(path)
    previo = migration_backup_path(path, "4")
    previo.write_text("respaldo de un intento anterior", encoding="utf-8")

    store = DuckDBStore(path)
    try:
        backup = store.backend.migration_backup
    finally:
        store.close()
    assert backup is not None
    assert backup.name == "library.duckdb.schema-v4.pre-v5.1.bak"
    assert previo.read_text(encoding="utf-8") == "respaldo de un intento anterior"


def test_si_falla_la_copia_no_migra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "library.duckdb"
    _v4_store(path)

    def _falla(*_a: object, **_k: object) -> None:
        raise OSError("disco de solo lectura")

    monkeypatch.setattr(shutil, "copy2", _falla)
    with pytest.raises(StoreSchemaError, match="No se migró"):
        DuckDBStore(path)
    assert _schema_version(path) == "4"
    assert not any(".bak" in p.name for p in tmp_path.iterdir())


def test_sin_espacio_no_migra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "library.duckdb"
    _v4_store(path)
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _p: shutil._ntuple_diskusage(10, 10, 0),  # type: ignore[attr-defined]
    )
    with pytest.raises(StoreSchemaError, match="no hay espacio"):
        DuckDBStore(path)
    assert _schema_version(path) == "4"


def test_status_migra_con_respaldo_y_aviso_en_stderr(tmp_path: Path) -> None:
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "ws")
    _v4_store(ws.library_path)

    res = CliRunner().invoke(b2g, ["--workspace", str(ws.root), "status", "--json"])
    assert res.exit_code == 0, res.output
    env = json.loads(res.stdout.strip().splitlines()[-1])
    assert env["data"]["store_schema_version"] == "5"
    # Verificación pre-release 0.18 (V-4): con --json el aviso va al envelope,
    # una sola vez, y no se repite en stderr.
    avisos = [w for w in env["warnings"] if "se migró de schema v4 a v5" in w]
    assert len(avisos) == 1
    assert ".schema-v4.pre-v5.bak" in avisos[0]
    assert "se migró de schema" not in res.stderr
    assert ws.library_path.with_name(
        ws.library_path.name + ".schema-v4.pre-v5.bak"
    ).is_file()


def test_archivo_invalido_falla_sin_respaldo(tmp_path: Path) -> None:
    """La lectura previa en solo lectura no enmascara el error de apertura."""
    path = tmp_path / "library.duckdb"
    path.write_bytes(b"no es un archivo duckdb")
    with pytest.raises(OSError):
        DuckDBStore(path)
    assert not any(".bak" in p.name for p in tmp_path.iterdir())


def test_status_humano_avisa_la_migracion_en_stderr(tmp_path: Path) -> None:
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "ws")
    _v4_store(ws.library_path)

    res = CliRunner().invoke(b2g, ["--workspace", str(ws.root), "status"])
    assert res.exit_code == 0, res.output
    assert res.stderr.count("se migró de schema v4 a v5") == 1
    assert "se migró de schema" not in res.stdout


def test_como_biblioteca_el_aviso_va_a_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "library.duckdb"
    _v4_store(path)
    capsys.readouterr()
    DuckDBStore(path).close()
    captured = capsys.readouterr()
    assert captured.err.count("se migró de schema v4 a v5") == 1
