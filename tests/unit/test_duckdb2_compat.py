"""Compatibilidad con DuckDB 1.x y 2.x (#397, ADR 0061).

DuckDB 2 rechaza operar sobre una conexión con un resultado sin consumir
(``ResourceInUseException``) y crea archivos en un formato que 1.x no lee.
Estos tests fijan el contrato del backend con ambos mayores: el CI los corre
con el lock (2.x) y con 1.x (job ``test-duckdb1``).
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pyarrow as pa
import pytest

import bib2graph.backends.duckdb as backend_mod
from bib2graph.backends.duckdb import (
    DuckDBBackend,
    StoreLockedError,
    StoreSchemaError,
    _fetch_arrow,
    _fetchone,
)

pytestmark = pytest.mark.integration


def test_fetchone_no_deja_resultado_abierto() -> None:
    """Tras ``_fetchone`` sobre varias filas la conexión acepta otra operación."""
    con = duckdb.connect(":memory:")
    row = _fetchone(con, "SELECT * FROM range(3) ORDER BY 1")
    assert row == (0,)
    # DuckDB 2: con un resultado abierto, register() lanza ResourceInUseException.
    con.register("_t", pa.table({"x": [1, 2]}))
    assert _fetchone(con, "SELECT SUM(x) FROM _t") == (3,)
    assert _fetchone(con, "SELECT 1 WHERE false") is None
    con.close()


def test_fetch_arrow_con_parametros_y_vacio() -> None:
    con = duckdb.connect(":memory:")
    t = _fetch_arrow(con, "SELECT ? AS a, ? AS b", ["x", 2])
    assert t.to_pylist() == [{"a": "x", "b": 2}]
    vacio = _fetch_arrow(con, "SELECT 1 AS a WHERE false")
    assert vacio.num_rows == 0 and vacio.column_names == ["a"]
    con.execute("CREATE TABLE t (a INT)")  # la conexión sigue usable
    con.close()


def test_store_nuevo_usa_formato_portable_a_1x(tmp_path: Path) -> None:
    """Un store creado con cualquier DuckDB usa el storage de 1.0 (legible por 1.x)."""
    path = tmp_path / "library.duckdb"
    DuckDBBackend(path=path).close()
    con = duckdb.connect(str(path), read_only=True)
    try:
        dbs = _fetch_arrow(con, "SELECT * FROM duckdb_databases() WHERE NOT internal")
    finally:
        con.close()
    if "tags" not in dbs.column_names:  # DuckDB 1.x viejo: no expone la versión
        pytest.skip("duckdb_databases() sin columna tags en esta versión")
    tags = dbs.column("tags").to_pylist()
    assert [dict(t) for t in tags] == [{"storage_version": "v1.0.0+"}]


def test_conexion_cruda_al_store_abierto_en_el_mismo_proceso(tmp_path: Path) -> None:
    """El backend no fija config en la conexión: un ``duckdb.connect`` crudo convive."""
    path = tmp_path / "library.duckdb"
    backend = DuckDBBackend(path=path)
    try:
        con = duckdb.connect(str(path))
        assert _fetchone(con, "SELECT COUNT(*) FROM corpus") == (0,)
        con.close()
    finally:
        backend.close()


def test_archivo_de_duckdb_mas_nuevo_da_store_schema_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Formato de storage más nuevo que el local → mensaje claro, no «bloqueado»."""
    msg = (
        "IO Error: Trying to read a database file with version number 69, but we "
        "can only read versions between 64 and 68.\nThe database file was created "
        "with a newer version of DuckDB."
    )

    def _boom(path: str) -> duckdb.DuckDBPyConnection:
        raise duckdb.IOException(msg)

    monkeypatch.setattr(backend_mod, "_connect", _boom)
    with pytest.raises(StoreSchemaError, match="formato de DuckDB más nuevo"):
        DuckDBBackend(path=tmp_path / "library.duckdb")


def test_lock_sigue_siendo_store_locked_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(path: str) -> duckdb.DuckDBPyConnection:
        raise duckdb.IOException("IO Error: Could not set lock on file")

    monkeypatch.setattr(backend_mod, "_connect", _boom)
    with pytest.raises(StoreLockedError):
        DuckDBBackend(path=tmp_path / "library.duckdb")
