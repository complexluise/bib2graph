"""backends.duckdb — ``DuckDBBackend``: biblioteca viva persistida en DuckDB.

Implementa el Protocol ``TabularBackend`` mediante SQL ``INSERT … ON CONFLICT
DO UPDATE`` (upsert por ``id``), cumpliendo las reglas D1/D2/D3 del ADR 0013
en SQL + UDFs Python registradas en la conexión DuckDB.

Detalles de diseño (ADR 0015):
- Mutación por SQL puro (no read-all → rebuild).
- Columnas ``list(string)`` nativas DuckDB ↔ ``pa.list_(pa.string())``.
- UDFs Python para ``provenance`` (append-only) y ``curation_status``
  (decisión humana más reciente), reusando helpers de ``backends.memory``
  para garantizar equivalencia byte a byte con ``InMemoryBackend``.
- ``corpus_hash`` se computa siempre sobre ``to_arrow()`` con la misma
  función que ``InMemoryBackend`` (D2).
- ``CycleState`` (ADR 0016 enmendado R3): importado de ``cycle.py`` (dominio
  puro); el backend solo persiste el ciclo en ``loop_state_log`` (estado + ronda).
  La columna ``round`` registra el número de ronda; ``reseed`` incrementa la ronda.
- Single-writer (ADR 0019): archivo bloqueado → ``StoreLockedError``.
- ``:memory:`` cuando no se pasa ``path``.
- ADR 0024: orden D3 garantizado por columna interna ``_seq BIGINT``
  (primera aparición = menor ``_seq``); ``to_arrow()`` excluye ``_seq`` y
  ordena por él. Elimina el DELETE+reinserción de ``merge``.

Este módulo importa ``duckdb`` a nivel de módulo (es correcto aquí; el
núcleo nunca importa este módulo directamente).
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

import duckdb
import pyarrow as pa
from duckdb.func import FunctionNullHandling

from bib2graph.backends.base import ProviderMismatchError
from bib2graph.backends.memory import (
    _aligned_refs_doi,
    _apply_curation_to_rows,
    _latest_human_decided_at,
    _merge_curation_status,
    _merge_provenance,
    _merge_rows,
    _parse_provenance,
    build_equation_metadata,
    compute_corpus_hash,
    table_providers,
)
from bib2graph.constants import (
    DEFAULT_PROVIDER,
    LIST_COLUMNS,
    Col,
    CurationStatus,
    Provider,
    normalize_doi,
)
from bib2graph.cycle import CycleState
from bib2graph.schemas import CORPUS_SCHEMA, validate_table


class StoreLockedError(OSError):
    """El archivo ``.duckdb`` está bloqueado por otro escritor (ADR 0019).

    El CLI (Hito 6) mapea esta excepción al exit code ``5``.
    """


# SQL DDL

# ADR 0024: ``_seq BIGINT`` es una columna interna (no parte de CORPUS_SCHEMA)
# que fija el orden de primera aparición para garantizar D3 sin DELETE+reinsert.
# La columna es nullable (sin DEFAULT) para que el UPSERT la controle
# explícitamente; filas existentes conservan su ``_seq`` original.
# ADR 0053 D2.1: ``provider`` + ``PRIMARY KEY (id, provider)`` — un mismo ``id``
# (DOI) puede tener un registro por proveedor (carril); ninguno pisa al otro.
_DDL_CORPUS_TEMPLATE = """
CREATE TABLE IF NOT EXISTS {name} (
    id                   VARCHAR NOT NULL,
    provider             VARCHAR NOT NULL,
    source_id            VARCHAR,
    doi                  VARCHAR,
    title                VARCHAR NOT NULL,
    year                 INTEGER,
    abstract             VARCHAR,
    source               VARCHAR,
    language             VARCHAR,
    publisher            VARCHAR,
    research_areas       VARCHAR[],
    is_seed              BOOLEAN NOT NULL,
    curation_status      VARCHAR NOT NULL,
    provenance           VARCHAR,
    authors_raw          VARCHAR[],
    authors_id           VARCHAR[],
    authors_affiliations VARCHAR[],
    keywords_raw         VARCHAR[],
    keywords_id          VARCHAR[],
    institutions_raw     VARCHAR[],
    institutions_id      VARCHAR[],
    references_id        VARCHAR[],
    references_doi       VARCHAR[],
    cited_by_id          VARCHAR[],
    _seq                 BIGINT,
    work_type            VARCHAR,
    cited_by_count       BIGINT,
    PRIMARY KEY (id, provider)
)
"""
_DDL_CORPUS = _DDL_CORPUS_TEMPLATE.format(name="corpus")

# ADR 0072: ``work_type``/``cited_by_count`` van DESPUÉS de ``_seq`` en la DDL
# porque la migración v4 -> v5 las agrega con ``ALTER TABLE ADD COLUMN`` (al
# final de la tabla, sin reescribirla): así un store migrado y uno nuevo tienen
# el mismo orden físico y ``SELECT * EXCLUDE (_seq)`` da ``CORPUS_SCHEMA``.
_V5_COLUMNS: tuple[tuple[str, str], ...] = (
    (Col.WORK_TYPE.value, "VARCHAR"),
    (Col.CITED_BY_COUNT.value, "BIGINT"),
)

# ADR 0053 D2.4: versión del esquema del store.  Ausente = "1" (pre-#253).
_STORE_SCHEMA_VERSION = "5"
# ADR 0055 D4: sello de la población inicial de ``paper_equivalences``.
_EQUIVALENCES_VERSION = "1"
_DDL_STORE_META = """
CREATE TABLE IF NOT EXISTS store_meta (
    key   VARCHAR PRIMARY KEY,
    value VARCHAR
)
"""

_DDL_LOOP_STATE = """
CREATE TABLE IF NOT EXISTS loop_state_log (
    state       VARCHAR NOT NULL,
    round       INTEGER DEFAULT 0,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""

# DuckDB no soporta ADD COLUMN con NOT NULL; se agrega nullable con DEFAULT 0.
_DDL_LOOP_STATE_MIGRATE = """
ALTER TABLE loop_state_log ADD COLUMN round INTEGER DEFAULT 0
"""

# #54 (opción B): tabla hermana de loop_state_log — acumula IDs observados en
# backward chaining pero no materializados en el corpus.  Append-only, sin
# constraint UNIQUE: la idempotencia de escritura la garantiza el comando chain
# (que solo escribe los IDs nuevos del lote en curso, no re-escribe anteriores).
# ``observed_at`` usa ``now()`` de DuckDB (mismo patrón que ``recorded_at`` en
# loop_state_log: reloj en la frontera del backend, no inyectado desde el núcleo).
_DDL_REFERENCED_BUT_NOT_FETCHED = """
CREATE TABLE IF NOT EXISTS referenced_but_not_fetched (
    ref_id      VARCHAR NOT NULL,
    cycle_round INTEGER NOT NULL DEFAULT 0,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    provider    VARCHAR NOT NULL
)
"""

# ADR 0036 (opción C): tabla lateral de IDs externos por motor (openalex, doi, etc.)
# PK lógica (paper_id, engine): un id por motor por paper.  Escritura idempotente
# vía INSERT OR REPLACE (upsert) — re-escribir el mismo (paper_id, engine) reemplaza
# el valor anterior sin duplicar.  Lateral al corpus: NO entra en CORPUS_SCHEMA
# ni en corpus_hash.
_DDL_EXTERNAL_IDS = """
CREATE TABLE IF NOT EXISTS external_ids (
    paper_id VARCHAR NOT NULL,
    engine   VARCHAR NOT NULL,
    id       VARCHAR NOT NULL,
    PRIMARY KEY (paper_id, engine)
)
"""

# ADR 0055 D1: tabla lateral DERIVADA (se recalcula entera desde ``corpus`` con
# ``equivalence.compute_equivalences``).  Solo ids en clases de >= 2 ids.  No viaja
# en el snapshot ni entra en el ``corpus_hash``; perderla no pierde información.
_DDL_PAPER_EQUIVALENCES = """
CREATE TABLE IF NOT EXISTS paper_equivalences (
    id       VARCHAR PRIMARY KEY,
    class_id VARCHAR NOT NULL,
    evidence VARCHAR NOT NULL
)
"""

# ADR 0058 (#396): caché por carril del mapeo ref→DOI de las filas que la pasada
# refs→DOI aún no completó (``doi`` NULL = intentada, sin DOI).  Lateral y
# derivable: no viaja en el snapshot ni entra en el ``corpus_hash``; perderla solo
# cuesta volver a pedir esas refs.  Sin bump de ``schema_version`` (como 0055).
_DDL_REF_DOI_CACHE = """
CREATE TABLE IF NOT EXISTS ref_doi_cache (
    provider VARCHAR NOT NULL,
    ref_id   VARCHAR NOT NULL,
    doi      VARCHAR,
    PRIMARY KEY (provider, ref_id)
)
"""

# ADR 0069 (#440): etiquetas (capas) de curación por paper.  Lateral y aditiva
# (``CREATE TABLE IF NOT EXISTS``): sin bump de ``schema_version``, un store con
# esta tabla sigue siendo legible por una bib2graph anterior y por DuckDB 1.x
# (ADR 0061).  NO es derivable (es juicio del investigador): viaja en el
# snapshot como ``tags.parquet``.  Fuera de ``CORPUS_SCHEMA`` y del ``corpus_hash``.
_DDL_PAPER_TAGS = """
CREATE TABLE IF NOT EXISTS paper_tags (
    id        VARCHAR NOT NULL,
    tag       VARCHAR NOT NULL,
    tagged_by VARCHAR,
    tagged_at VARCHAR,
    PRIMARY KEY (id, tag)
)
"""

# No tiene PK UNIQUE: la idempotencia la maneja la capa de servicio (persist_filter_steps).
_DDL_FILTER_LOG = """
CREATE TABLE IF NOT EXISTS filter_log (
    name         VARCHAR NOT NULL,
    criteria     VARCHAR NOT NULL,
    count_before INTEGER NOT NULL,
    count_after  INTEGER NOT NULL,
    recorded_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    provider     VARCHAR NOT NULL
)
"""

_DDL_ENRICHER_LOG = """
CREATE TABLE IF NOT EXISTS enricher_log (
    name        VARCHAR NOT NULL,
    params_json VARCHAR NOT NULL DEFAULT '{}',
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    provider    VARCHAR NOT NULL
)
"""

# ADR 0050 (D1): tabla lateral de ecuaciones de búsqueda de 1ª clase.
# PK equation_id: escritura idempotente vía INSERT OR REPLACE (upsert).
# Lateral al corpus: NO entra en CORPUS_SCHEMA ni en corpus_hash (R2, ADR 0017).
_DDL_EQUATIONS = """
CREATE TABLE IF NOT EXISTS equations (
    equation_id VARCHAR NOT NULL PRIMARY KEY,
    engine      VARCHAR NOT NULL,
    raw_query   VARCHAR NOT NULL,
    params_json VARCHAR NOT NULL DEFAULT '{}',
    label       VARCHAR,
    created_at  VARCHAR NOT NULL,
    _seq        BIGINT
)
"""

# ADR 0024: migración liviana para bases pre-existentes sin columna ``_seq``.
# Se suprime el error si la columna ya existe (CatalogException o BinderException).
# El backfill usa ``rowid`` como proxy de orden de inserción original; es inocuo
# cuando no hay NULLs (UPDATE … WHERE _seq IS NULL no toca nada).
_DDL_CORPUS_MIGRATE_SEQ = """
ALTER TABLE corpus ADD COLUMN _seq BIGINT
"""

_DDL_CORPUS_BACKFILL_SEQ = """
UPDATE corpus SET _seq = rowid WHERE _seq IS NULL
"""

# SQL de UPSERT
# ADR 0024: ``_seq`` se incluye en el INSERT pero NO en el DO UPDATE SET,
# de modo que filas existentes conservan su ``_seq`` original (primera aparición).


def _list_union_sql(col: str, old: str, new: str) -> str:
    """Expresión SQL de unión ordenada y sin nulos de una columna lista (D3)."""
    return (
        f"CASE\n"
        f"        WHEN {old}.{col} IS NULL AND {new}.{col} IS NULL THEN NULL\n"
        f"        ELSE list_sort(list_distinct(list_concat(\n"
        f"            COALESCE({old}.{col}, []),\n"
        f"            COALESCE({new}.{col}, [])\n"
        f"        )))\n"
        f"    END"
    )


def _list_set_sql(col: str, old: str, new: str) -> str:
    """``SET`` de una columna lista en el merge D3.

    ``references_doi`` no se une por separado (#431, ADR 0062): se reproyecta
    sobre la unión de ``references_id`` con la UDF ``_merge_refs_doi_udf``
    (la misma función que ``InMemoryBackend``) para conservar la alineación.
    """
    if col == Col.REFERENCES_DOI:
        ids = Col.REFERENCES_ID
        merged_ids = _list_union_sql(ids, old, new)
        return (
            f"    {col} = _merge_refs_doi_udf(\n"
            f"        {merged_ids},\n"
            f"        {old}.{ids}, {old}.{col}, {new}.{ids}, {new}.{col}\n"
            f"    )"
        )
    return f"    {col} = {_list_union_sql(col, old, new)}"


def _build_upsert_sql() -> str:
    """Construye el SQL de UPSERT con merge D3 para todos los campos.

    ADR 0024: incluye ``_seq`` como última columna del INSERT (placeholder extra)
    pero la excluye del ``ON CONFLICT DO UPDATE SET`` para preservar el orden
    de primera aparición de filas ya existentes.
    """
    scalar_cols = [
        "source_id",
        "doi",
        "title",
        "year",
        "abstract",
        "source",
        "language",
        "publisher",
        "work_type",
        "cited_by_count",
        "is_seed",
    ]
    list_cols = list(LIST_COLUMNS)

    scalar_updates = [
        # is_seed: OR en todo merge (ADR 0054 §Enmienda), no "gana el entrante".
        f"    {c} = (excluded.{c} OR corpus.{c})"
        if c == "is_seed"
        else f"    {c} = COALESCE(excluded.{c}, corpus.{c})"
        for c in scalar_cols
    ]

    list_updates = [_list_set_sql(c, "corpus", "excluded") for c in list_cols]

    special_updates = [
        "    curation_status = _merge_curation_status_udf(\n"
        "        corpus.curation_status, corpus.provenance,\n"
        "        excluded.curation_status, excluded.provenance\n"
        "    )",
        "    provenance = _merge_provenance_udf(corpus.provenance, excluded.provenance)",
    ]

    all_updates = scalar_updates + list_updates + special_updates
    updates_sql = ",\n".join(all_updates)

    # ADR 0024: columnas del INSERT = CORPUS_SCHEMA + _seq (columna interna de orden)
    schema_cols = ", ".join(f.name for f in CORPUS_SCHEMA)
    insert_cols = f"{schema_cols}, _seq"
    placeholders = ", ".join(f"${i + 1}" for i in range(len(CORPUS_SCHEMA) + 1))

    return (
        f"INSERT INTO corpus ({insert_cols})\n"
        f"VALUES ({placeholders})\n"
        f"ON CONFLICT (id, provider) DO UPDATE SET\n"
        f"{updates_sql}"
    )


_UPSERT_SQL = _build_upsert_sql()


def _build_bulk_update_existing_sql() -> str:
    """SQL para actualizar filas que ya existen en ``corpus`` (conflictos reales).

    Lee el lote desde la vista registrada ``_incoming_upsert`` y actualiza solo
    las filas cuyo ``(id, provider)`` ya existe en ``corpus`` (ADR 0053 D2.1: el
    merge D3 ocurre solo dentro de un carril).  Las UDFs Python
    ``_merge_curation_status_udf`` y ``_merge_provenance_udf`` se invocan
    únicamente para las filas que efectivamente están en conflicto (no para
    inserciones nuevas), eliminando el overhead de UDF para el caso de primer
    persist sin conflictos.

    La columna ``_seq`` NO se actualiza: las filas existentes conservan su
    orden de primera aparición (ADR 0024, D3).
    """
    scalar_cols = [
        "source_id",
        "doi",
        "title",
        "year",
        "abstract",
        "source",
        "language",
        "publisher",
        "work_type",
        "cited_by_count",
        "is_seed",
    ]
    list_cols = list(LIST_COLUMNS)

    scalar_sets = [
        f"    {c} = (src.{c} OR corpus.{c})"
        if c == "is_seed"
        else f"    {c} = COALESCE(src.{c}, corpus.{c})"
        for c in scalar_cols
    ]

    list_sets = [_list_set_sql(c, "corpus", "src") for c in list_cols]

    special_sets = [
        "    curation_status = _merge_curation_status_udf(\n"
        "        corpus.curation_status, corpus.provenance,\n"
        "        src.curation_status, src.provenance\n"
        "    )",
        "    provenance = _merge_provenance_udf(corpus.provenance, src.provenance)",
    ]

    all_sets = scalar_sets + list_sets + special_sets
    sets_sql = ",\n".join(all_sets)

    return (
        f"UPDATE corpus SET\n"
        f"{sets_sql}\n"
        f"FROM _incoming_upsert AS src\n"
        f"WHERE corpus.id = src.id AND corpus.provider = src.provider"
    )


def _build_bulk_insert_new_sql() -> str:
    """SQL para insertar filas nuevas (sin conflicto con ``corpus``).

    Lee el lote desde la vista registrada ``_incoming_upsert`` y hace INSERT
    solo de las filas cuyo ``id`` NO existe todavía en el carril (``corpus_lane``).  No invoca
    ninguna UDF Python (las filas son nuevas, no hay merge que hacer).

    ADR 0024: ``_seq = CAST($1 AS BIGINT) + ROW_NUMBER() OVER (ORDER BY _row_idx)``
    asigna valores únicos y crecientes en el orden de aparición del lote Arrow.
    ``_row_idx`` es una columna auxiliar (índice 0-based) agregada al registrar
    la vista, que garantiza que el ROW_NUMBER() respete el orden de la tabla
    Arrow entrante sin depender del scan de DuckDB (no garantizado por SQL estándar
    sin ORDER BY).  ``$1`` es el ``MAX(_seq)`` calculado antes de la llamada.
    """
    schema_cols = ", ".join(f.name for f in CORPUS_SCHEMA)
    insert_cols = f"{schema_cols}, _seq"
    return (
        f"INSERT INTO corpus ({insert_cols})\n"
        f"SELECT {schema_cols},\n"
        f"    CAST($1 AS BIGINT) + ROW_NUMBER() OVER (ORDER BY _row_idx) AS _seq\n"
        f"FROM _incoming_upsert\n"
        f"WHERE id NOT IN (SELECT id FROM corpus_lane)"
    )


def _build_simple_insert_sql() -> str:
    """SQL de INSERT directo sin filtro de conflicto (usado tras DELETE en overwrite).

    Después de un ``DELETE FROM corpus`` la tabla está vacía y cualquier
    fila de ``_incoming_upsert`` es nueva: el filtro ``NOT IN`` sería un
    no-op costoso.  Este SQL hace el INSERT sin ninguna condición.

    ADR 0024: ``_seq`` empieza en 1.  ``ROW_NUMBER() OVER (ORDER BY _row_idx)``
    garantiza que el orden de filas en la tabla Arrow se preserve fielmente en
    ``_seq`` (la columna ``_row_idx`` es el índice 0-based agregado al registrar
    la vista; sin ORDER BY el scan de DuckDB no tiene orden garantizado por SQL).
    """
    schema_cols = ", ".join(f.name for f in CORPUS_SCHEMA)
    insert_cols = f"{schema_cols}, _seq"
    return (
        f"INSERT INTO corpus ({insert_cols})\n"
        f"SELECT {schema_cols},\n"
        f"    ROW_NUMBER() OVER (ORDER BY _row_idx) AS _seq\n"
        f"FROM _incoming_upsert"
    )


_BULK_UPDATE_EXISTING_SQL = _build_bulk_update_existing_sql()
_BULK_INSERT_NEW_SQL = _build_bulk_insert_new_sql()
_SIMPLE_INSERT_SQL = _build_simple_insert_sql()

# Lectura de resultados compatible con DuckDB 1.x y 2.x (#397)
#
# DuckDB 2 deja abierto el resultado de ``execute()`` hasta que un fetch
# devuelve "sin filas" y, mientras tanto, rechaza cualquier otra operación
# sobre la conexión (``ResourceInUseException``: ``execute``, ``register``,
# ``create_function``…).  ``fetchone()`` NO lo cierra aunque la consulta tenga
# una sola fila.  Además quitó ``fetch_arrow_table()`` de los resultados de
# ``execute()`` (``to_arrow_table()`` sigue, pero copia y emite un
# ``UserWarning``).  Toda lectura del backend pasa por estos dos helpers, que
# consumen el resultado completo y se comportan igual en ambos mayores.


def _fetchone(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    params: list[object] | None = None,
) -> tuple[Any, ...] | None:
    """Primera fila de ``sql`` (o ``None``), consumiendo el resultado completo.

    Equivale a ``con.execute(sql, params).fetchone()`` pero no deja un
    resultado abierto en la conexión (DuckDB 2).  Pensado para consultas de
    una fila (agregados, existencia, ``store_meta``).
    """
    rows = con.execute(sql, params).fetchall()
    return rows[0] if rows else None


def _fetch_arrow(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    params: list[object] | None = None,
) -> pa.Table:
    """Resultado de ``sql`` como tabla Arrow, sin dejar un resultado abierto.

    Usa la API relacional (``con.sql(...).to_arrow_table()``), que materializa
    el resultado entero y existe igual en DuckDB 1.x y 2.x.
    """
    rel = con.sql(sql, params=params)
    if rel is None:  # DuckDB 1.x: sentencia sin resultado (no-SELECT)
        return pa.table({})
    table: pa.Table = rel.to_arrow_table()
    return table


# Formato de archivo portable entre DuckDB 1.x y 2.x (#397, ADR 0061).
#
# DuckDB 2 lee y escribe los archivos de 1.x sin reescribirlos (conservan su
# versión de storage), pero un archivo NUEVO creado por 2.x usa el formato 2.0,
# que ningún 1.x puede abrir.  Para que un workspace siga siendo portable entre
# entornos con distinto mayor de DuckDB, los stores nuevos se crean con el
# formato de storage de 1.0 (el mismo que escribe 1.x por defecto).  En 1.x es
# el default, así que solo hace falta en 2.x.
#
# El ajuste se aplica SOLO al crear el archivo (conexión efímera) y después se
# reabre con la configuración por defecto: el archivo conserva su versión de
# storage al escribirse, y así ninguna conexión del backend lleva config propia
# (DuckDB rechaza, en un mismo proceso, dos conexiones al mismo archivo con
# configuraciones distintas; p. ej. un ``duckdb.connect(path)`` del usuario).
_DUCKDB_MAJOR = int(duckdb.__version__.split(".", 1)[0])
_STORAGE_COMPATIBILITY_VERSION = "v1.0.0"

#: Cómo bajar un archivo de storage 2.x al formato 1.x (ADR 0061, #456 C-4).
_DOWNGRADE_RECIPE = (
    "en SQL (sesión en memoria de DuckDB 2) ATTACH 'library.duckdb' AS src; "
    "ATTACH 'library_v1.duckdb' AS v1 (STORAGE_VERSION 'v1.0.0'); "
    "COPY FROM DATABASE src TO v1; y después reemplaza library.duckdb por "
    "library_v1.duckdb."
)


def _connect(path: str) -> duckdb.DuckDBPyConnection:
    """Abre (o crea) el store ``path``; si lo crea, con formato portable a 1.x."""
    if _DUCKDB_MAJOR >= 2 and path != ":memory:" and not Path(path).exists():
        duckdb.connect(
            path,
            config={"storage_compatibility_version": _STORAGE_COMPATIBILITY_VERSION},
        ).close()
    return duckdb.connect(path)


def _is_newer_storage_error(exc: duckdb.IOException) -> bool:
    """``True`` si el archivo usa un formato de storage más nuevo que el DuckDB local."""
    msg = str(exc)
    return "version number" in msg and "newer version of DuckDB" in msg


# ADR 0078: respaldo del archivo antes de la migración automática del store.

#: Versiones de schema que ``_setup`` migra al abrir (todas a ``_STORE_SCHEMA_VERSION``).
_MIGRATABLE_VERSIONS: tuple[str, ...] = ("1", "2", "3", "4")


def _peek_store_version(path: Path) -> str | None:
    """Versión del schema de un store en disco, leída SIN modificarlo.

    Abre el archivo en modo solo lectura (no crea tablas ni toma el lock de
    escritura).  Ausencia de ``store_meta.schema_version`` con tabla ``corpus``
    = ``"1"`` (mismo criterio que ``_schema_version``).

    Returns:
        La versión, o ``None`` si el archivo no tiene corpus (store nuevo) o no
        se pudo leer (bloqueado, formato más nuevo, no es DuckDB): en esos casos
        la apertura normal reporta el error que corresponda.
    """
    try:
        con = duckdb.connect(str(path), read_only=True)
    except duckdb.Error:
        return None
    try:
        tables = {
            str(r[0])
            for r in con.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'main'"
            ).fetchall()
        }
        if "corpus" not in tables:
            return None
        if "store_meta" not in tables:
            return "1"
        row = con.execute(
            "SELECT value FROM store_meta WHERE key = 'schema_version'"
        ).fetchone()
        return str(row[0]) if row else "1"
    except duckdb.Error:
        return None
    finally:
        con.close()


def migration_backup_path(path: str | Path, from_version: str) -> Path:
    """Ruta del respaldo previo a migrar ``path`` desde ``from_version`` (ADR 0078).

    Queda junto al store, con la versión de origen y la de destino en el
    nombre: ``library.duckdb`` v1 → ``library.duckdb.schema-v1.pre-v5.bak``.
    Si ya existe (un intento anterior que falló), se agrega un sufijo
    numérico: nunca se pisa un respaldo.

    Args:
        path: Ruta al archivo ``.duckdb``.
        from_version: ``schema_version`` del store antes de migrar.

    Returns:
        Ruta libre para el respaldo.
    """
    p = Path(path)
    base = f"{p.name}.schema-v{from_version}.pre-v{_STORE_SCHEMA_VERSION}"
    candidate = p.with_name(f"{base}.bak")
    n = 1
    while candidate.exists():
        candidate = p.with_name(f"{base}.{n}.bak")
        n += 1
    return candidate


def _backup_before_migration(path: Path, from_version: str) -> Path:
    """Copia el store (y su ``.wal``, si hay) antes de migrarlo (ADR 0078).

    Raises:
        StoreSchemaError: Si no hay espacio o la copia falla.  En ese caso el
            store NO se migra (queda intacto en su versión original).
    """
    import shutil

    backup = migration_backup_path(path, from_version)
    wal = path.with_name(path.name + ".wal")
    needed = path.stat().st_size + (wal.stat().st_size if wal.exists() else 0)
    try:
        free = shutil.disk_usage(path.parent).free
    except OSError:
        free = None
    if free is not None and free < needed:
        raise StoreSchemaError(
            f"El store '{path}' tiene schema v{from_version} y hay que migrarlo a "
            f"v{_STORE_SCHEMA_VERSION}, pero no hay espacio para respaldarlo antes "
            f"(hacen falta {needed} bytes, hay {free} libres en '{path.parent}'). "
            "No se migró: el store queda intacto. Libera espacio y reintenta."
        )
    try:
        shutil.copy2(path, backup)
        if wal.exists():
            shutil.copy2(wal, backup.with_name(backup.name + ".wal"))
    except OSError as exc:
        for leftover in (backup, backup.with_name(backup.name + ".wal")):
            with contextlib.suppress(OSError):
                leftover.unlink()
        raise StoreSchemaError(
            f"El store '{path}' tiene schema v{from_version} y hay que migrarlo a "
            f"v{_STORE_SCHEMA_VERSION}, pero no se pudo respaldar en '{backup}' "
            f"({exc}). No se migró: el store queda intacto. Revisa permisos y "
            "espacio en disco y reintenta."
        ) from exc
    return backup


def _migration_notice(path: str, from_version: str, backup: Path) -> str:
    """Aviso (una vez) de la migración automática (ADR 0078)."""
    return (
        f"El store '{path}' se migró de schema v{from_version} a "
        f"v{_STORE_SCHEMA_VERSION}. Respaldo del original: '{backup}'. Versiones "
        "anteriores de bib2graph ya no abren el store migrado; para volver a una, "
        "usa el respaldo (renómbralo al nombre del store)."
    )


# Helpers de conversión Python ↔ DuckDB


def _row_to_params(row: dict[str, object]) -> list[object]:
    """Convierte un dict de fila a lista de parámetros posicionales para DuckDB.

    Respeta el orden de columnas de ``CORPUS_SCHEMA``.
    Solo incluye las columnas del schema canónico (no ``_seq``); el llamador
    es responsable de agregar el valor de ``_seq`` al final de la lista.
    """
    return [row.get(f.name) for f in CORPUS_SCHEMA]


def _arrow_table_from_con(con: duckdb.DuckDBPyConnection) -> pa.Table:
    """Lee el carril activo (``corpus_lane``), excluye ``_seq`` y ordena por él.

    ADR 0024: ``SELECT * EXCLUDE (_seq) … ORDER BY _seq`` garantiza que
    ``to_arrow()`` devuelva exactamente ``CORPUS_SCHEMA`` en orden de primera
    aparición (D3), sin necesidad de DELETE+reinsert.
    """
    result: pa.Table = _fetch_arrow(
        con, "SELECT * EXCLUDE (_seq) FROM corpus_lane ORDER BY _seq"
    )
    if len(result) == 0:
        return pa.table(
            {f.name: pa.array([], type=f.type) for f in CORPUS_SCHEMA},
            schema=CORPUS_SCHEMA,
        )
    return result.cast(CORPUS_SCHEMA)


#: Scopes de ``networks/.scope`` que la migración sabe re-sellar (ADR 0075 D4):
#: los únicos defaults que tuvo ``build`` (``all`` antes de 0.16, ``active`` después).
#: El filtro SQL replica ``Corpus.scoped`` (un ``curation_status`` nulo queda fuera).
_RESEAL_SCOPES: dict[str, str] = {
    "all": "",
    "active": f" AND curation_status <> '{CurationStatus.REJECTED.value}'",
}

#: Clave de ``store_meta`` con los pares ``[hash_antes, hash_después]`` por carril
#: y scope que dejó la última migración (ADR 0075 D4).
_RESEAL_META_KEY = "migration_networks_reseal"


def _migration_fingerprint(
    con: duckdb.DuckDBPyConnection, legacy_lane: str, *, canonical: bool
) -> dict[str, dict[str, str]]:
    """Huella por carril del corpus: hash de sus ids y ``corpus_hash`` por scope.

    Antes de migrar (``canonical=False``) se hashea la tabla cruda, que es lo
    que hasheaba la versión que selló ``networks/``; después (``canonical=True``)
    con el cast a ``CORPUS_SCHEMA`` de ``to_arrow()``, que es lo que hashea
    ``status``.  Un store sin columna ``provider`` (v1) es del carril legacy.
    """
    import hashlib

    has_provider = _fetchone(
        con,
        "SELECT 1 FROM information_schema.columns WHERE table_schema = 'main' "
        "AND table_name = 'corpus' AND column_name = 'provider'",
    )
    if has_provider:
        lanes = [
            str(r[0])
            for r in con.execute("SELECT DISTINCT provider FROM corpus").fetchall()
        ]
    else:
        lanes = [legacy_lane]
    out: dict[str, dict[str, str]] = {}
    for lane in lanes:
        where = "provider = ?" if has_provider else "TRUE"
        params: list[object] = [lane] if has_provider else []
        ids = _fetch_arrow(con, f"SELECT id FROM corpus WHERE {where}", params)
        joined = "\n".join(sorted(str(i) for i in ids.column("id").to_pylist()))
        fp = {"ids": hashlib.sha256(joined.encode()).hexdigest()}
        for scope, cond in _RESEAL_SCOPES.items():
            table = _fetch_arrow(
                con,
                f"SELECT * EXCLUDE (_seq) FROM corpus WHERE {where}{cond} ORDER BY _seq",
                params,
            )
            if canonical and len(table):
                table = table.cast(CORPUS_SCHEMA)
            fp[scope] = compute_corpus_hash(table)
        out[lane] = fp
    return out


#: Schema de las filas que maneja la ingesta incremental: canónico + ``_seq``.
_SEQ_SCHEMA = CORPUS_SCHEMA.append(pa.field("_seq", pa.int64(), nullable=True))

#: Columnas que la ingesta (``normalize_and_dedup`` + normalización de DOI) puede
#: reescribir; la huella de ``ingest_fingerprint`` las cubre junto al ``id``.
_INGEST_FINGERPRINT_COLS: tuple[str, ...] = (
    Col.ID,
    Col.DOI,
    Col.TITLE,
    Col.ABSTRACT,
    Col.SOURCE,
    Col.LANGUAGE,
    Col.PUBLISHER,
    Col.AUTHORS_RAW,
    Col.AUTHORS_ID,
    Col.AUTHORS_AFFILIATIONS,
    Col.KEYWORDS_RAW,
    Col.KEYWORDS_ID,
    Col.INSTITUTIONS_RAW,
)


def _dedup_col(col: str) -> str:
    """Valida que ``col`` sea una columna del dedup de ingesta (se interpola en SQL)."""
    if col not in (Col.AUTHORS_ID, Col.KEYWORDS_ID):
        raise ValueError(f"columna de dedup inválida: {col!r}")
    return str(col)


def _with_seq_schema(table: pa.Table) -> pa.Table:
    """Castea un resultado ``SELECT *`` del carril a ``CORPUS_SCHEMA`` + ``_seq``."""
    if len(table) == 0:
        return _SEQ_SCHEMA.empty_table()
    return table.select([f.name for f in _SEQ_SCHEMA]).cast(_SEQ_SCHEMA)


def _dedup_merge_table(table: pa.Table) -> pa.Table:
    """Deduplica las filas de ``table`` por ``id``, mergeando duplicados con semántica D3.

    Si el lote entrante contiene múltiples filas con el mismo ``id``, las fusiona
    progresivamente usando la misma lógica que ``_merge_rows`` de ``backends.memory``
    (la misma semántica que las UDFs ``_merge_curation_status_udf`` y
    ``_merge_provenance_udf``).  El orden de primera aparición se preserva.

    Garantiza que el lote no viole el PRIMARY KEY de ``corpus`` (``(id, provider)``;
    el lote es de un solo carril, así que basta deduplicar por ``id``),
    que antes causaba ``ConstraintException`` en el upsert bulk cuando el batch
    entrante ya contenía ids repetidos.

    Args:
        table: Tabla Arrow de entrada (puede tener ``id`` duplicados).

    Returns:
        Tabla Arrow sin ids duplicados, con el mismo schema canónico.
        Si la tabla no tiene duplicados, la devuelve intacta.
    """
    if len(table) == 0:
        return table
    rows = table.to_pylist()
    seen: dict[str, dict[str, object]] = {}
    order: list[str] = []
    for row in rows:
        id_ = str(row["id"])
        if id_ not in seen:
            seen[id_] = row
            order.append(id_)
        else:
            # Merge progresivo: preserva provenance acumulada y curación más reciente
            seen[id_] = _merge_rows(seen[id_], row)
    if len(seen) == len(rows):
        # Sin duplicados: devolver la tabla original sin coste de reconstrucción
        return table
    deduped = [seen[id_] for id_ in order]
    return pa.Table.from_pylist(deduped, schema=CORPUS_SCHEMA)


# SQL de sincronización de curación entre carriles (ADR 0053 D2.2).
# ADR 0055 D3: la partición es por CLASE de equivalencia
# (``COALESCE(class_id, id)``); un id sin clase es su propia clase.
# Fold de ``_merge_curation_status`` sobre las N filas de un mismo grupo:
# gana la decisión humana más reciente por ``decided_at`` (las filas sin decisión
# humana pierden contra las que la tienen); desempate por prioridad
# accepted > rejected > candidate.  Es el orden lexicográfico
# ``(ts DESC NULLS LAST, prio DESC)``, equivalente a plegar la regla de dos filas.
# Set-based: una sola sentencia UPDATE, solo para ids tocados que existen en más
# de un carril, y solo escribe las filas cuyo estado difiere del efectivo.
_SYNC_CURATION_SQL = """
UPDATE corpus SET curation_status = members.status
FROM (
    SELECT DISTINCT g.id, winner.status
    FROM (
        SELECT c.id, COALESCE(e.class_id, c.id) AS grp
        FROM corpus c LEFT JOIN paper_equivalences e ON e.id = c.id
    ) AS g
    JOIN (
        SELECT grp, curation_status AS status
        FROM (
            SELECT grp, curation_status,
                   ROW_NUMBER() OVER (
                       PARTITION BY grp
                       ORDER BY ts DESC NULLS LAST, prio DESC
                   ) AS rn
            FROM (
                SELECT t.grp, c.curation_status,
                       _latest_human_decided_at_udf(c.provenance) AS ts,
                       CASE c.curation_status
                           WHEN 'accepted' THEN 2
                           WHEN 'rejected' THEN 1
                           ELSE 0
                       END AS prio
                FROM (
                    SELECT c2.id, COALESCE(e2.class_id, c2.id) AS grp
                    FROM corpus c2 LEFT JOIN paper_equivalences e2 ON e2.id = c2.id
                ) AS t
                JOIN corpus c ON c.id = t.id
                WHERE t.grp IN (
                    SELECT COALESCE(e3.class_id, s.id)
                    FROM _sync_ids s
                    LEFT JOIN paper_equivalences e3 ON e3.id = s.id
                )
            ) AS touched
        ) AS ranked
        WHERE rn = 1
    ) AS winner ON winner.grp = g.grp
) AS members
WHERE corpus.id = members.id AND corpus.curation_status <> members.status
"""

# Columnas v1 (sin ``provider``) de las hermanas que la migración reconstruye.
_SIBLING_V1_COLUMNS: dict[str, tuple[str, ...]] = {
    "referenced_but_not_fetched": ("ref_id", "cycle_round", "observed_at"),
    "filter_log": ("name", "criteria", "count_before", "count_after", "recorded_at"),
    "enricher_log": ("name", "params_json", "recorded_at"),
}

# Tablas de datos que ``_clone`` copia al clonar un backend ``:memory:``.
_DATA_TABLES = (
    "corpus",
    "loop_state_log",
    "referenced_but_not_fetched",
    "external_ids",
    "filter_log",
    "enricher_log",
    "equations",
    "paper_equivalences",
    "ref_doi_cache",
    "paper_tags",
)


def _event_timestamp(event: dict[str, object]) -> str:
    """Instante de un evento de provenance: ``decided_at`` o ``fetched_at`` (``""`` si no tiene)."""
    return str(event.get("decided_at") or event.get("fetched_at") or "")


def _merge_collision_group(rows: list[dict[str, object]]) -> dict[str, object]:
    """Fusiona las filas de un carril que la migración v4 junta en un mismo id.

    Regla determinista (ADR 0059 D3, #383): una fila **ancla** aporta los
    escalares, así título, año y estado salen de la misma fila.

    - Ancla = la fila cuya curación gana: la decisión humana más reciente por
      ``decided_at`` (una fila con decisión humana le gana a una sin ella);
      empate → prioridad ``accepted > rejected > candidate``; empate → menor
      ``_seq`` (primera aparición).
    - Escalares: los del ancla; un nulo del ancla se completa con el primer
      valor no nulo de las demás filas en orden de ``_seq``.
    - Listas: unión ordenada. ``is_seed``: OR. ``_seq``: el menor.
    - ``provenance``: unión de eventos únicos, ordenada de forma estable por
      instante (``decided_at`` o ``fetched_at``); los eventos sin instante van
      primero, en su orden de aparición.

    Args:
        rows: Filas del grupo (mismo ``id`` nuevo y carril) con su ``_seq``.

    Returns:
        La fila fusionada.
    """
    ordered = sorted(rows, key=lambda r: int(str(r["_seq"])))

    def rank(row: dict[str, object]) -> tuple[bool, str, int]:
        prov = str(row[Col.PROVENANCE]) if row.get(Col.PROVENANCE) else None
        ts = _latest_human_decided_at(_parse_provenance(prov))
        status = str(row.get(Col.CURATION_STATUS) or CurationStatus.CANDIDATE)
        return (ts is not None, ts or "", _CURATION_RANK.get(status, 0))

    # max() devuelve el primero entre empatados: con ``ordered`` = menor _seq.
    anchor = max(ordered, key=rank)
    merged = dict(anchor)
    for key in anchor:
        if key in (Col.PROVENANCE, "_seq"):
            continue
        values = [r.get(key) for r in ordered]
        if key in LIST_COLUMNS:
            items = {str(x) for v in values if isinstance(v, list) for x in v}
            merged[key] = (
                sorted(items) if any(isinstance(v, list) for v in values) else None
            )
        elif key == Col.IS_SEED:
            merged[key] = any(bool(v) for v in values)
        elif merged[key] is None:
            merged[key] = next((v for v in values if v is not None), None)
    events: list[dict[str, object]] = []
    any_prov = False
    for row in ordered:
        prov = row.get(Col.PROVENANCE)
        any_prov = any_prov or bool(prov)
        for event in _parse_provenance(str(prov) if prov else None):
            if event not in events:
                events.append(event)
    events.sort(key=_event_timestamp)
    merged[Col.PROVENANCE] = (
        json.dumps(events, ensure_ascii=False) if events or any_prov else None
    )
    if Col.REFERENCES_DOI in merged:
        # #431: references_doi alineado a la unión de references_id.
        merged[Col.REFERENCES_DOI] = _aligned_refs_doi(
            merged.get(Col.REFERENCES_ID),
            [(r.get(Col.REFERENCES_ID), r.get(Col.REFERENCES_DOI)) for r in ordered],
        )
    merged["_seq"] = ordered[0]["_seq"]
    return merged


_CURATION_RANK: dict[str, int] = {
    CurationStatus.ACCEPTED: 2,
    CurationStatus.REJECTED: 1,
    CurationStatus.CANDIDATE: 0,
}


class StoreSchemaError(OSError):
    """El esquema del store es de una versión que esta bib2graph no entiende.

    Subclase de ``OSError`` (como ``StoreLockedError``) para que el CLI lo mapee
    al exit code ``5`` (store).
    """


def _coerce_provider(provider: Provider | str) -> Provider:
    """Valida un token de proveedor (también evita inyección en la vista del carril)."""
    try:
        return Provider(provider)
    except ValueError as exc:
        valid = ", ".join(p.value for p in Provider)
        raise ValueError(
            f"Proveedor desconocido: {provider!r}. Valores válidos: {valid}."
        ) from exc


class DuckDBBackend:
    """Backend de biblioteca viva persistida en DuckDB (ADR 0009, 0015).

    Implementa el Protocol ``TabularBackend`` con mutaciones por SQL puro
    (``INSERT … ON CONFLICT DO UPDATE`` por ``(id, provider)``), cumpliendo
    D1/D2/D3 (ADR 0013).

    Semántica de valor: todas las operaciones mutantes (``add_paper``,
    ``merge``, ``apply_curation``) devuelven una nueva instancia que
    comparte la misma ruta de archivo pero refleja el estado actualizado.
    Internamente cada instancia tiene su propia conexión; la semántica de
    valor se mantiene porque cada operación crea una nueva instancia.

    ``CycleState`` (ADR 0016): extensión propia con ``loop_state()`` y
    ``set_loop_state()``.

    ADR 0024: el orden D3 se garantiza mediante la columna interna ``_seq``
    (número de secuencia de primera aparición). ``to_arrow()`` devuelve
    exactamente ``CORPUS_SCHEMA`` (sin ``_seq``) ordenado por ``_seq``.

    ADR 0053 D2 — **atado a un carril**: el backend guarda varios proveedores
    en la misma tabla ``corpus`` (PK ``(id, provider)``), pero cada instancia
    opera sobre uno: todas las lecturas pasan por la vista temporal
    ``corpus_lane`` y toda escritura valida ``provider = <carril>``
    (``ProviderMismatchError`` si una fila trae otro).  ``query(sql)`` debe
    leer ``FROM corpus_lane``, nunca ``FROM corpus``.

    Args:
        table: Tabla Arrow inicial.  Si se pasa, se hace upsert de sus filas
            en la base de datos.  Permite inicializar desde ``pa.Table``
            (patrón que usa la suite de contrato).
        path: Ruta al archivo ``.duckdb``.  Si es ``None`` (default), se usa
            ``:memory:``.
        provider: Carril (proveedor) sobre el que opera esta instancia.
        legacy_provider: Carril con el que se etiquetan las filas de un store
            v1 al migrarlo a v2 (``workspace.json.source`` vigente al migrar;
            ADR 0053 D2.4).  Solo se usa en la migración.
    """

    def __init__(
        self,
        table: pa.Table | None = None,
        *,
        path: str | Path | None = None,
        provider: Provider | str = DEFAULT_PROVIDER,
        legacy_provider: Provider | str = DEFAULT_PROVIDER,
    ) -> None:
        self._path: str = ":memory:" if path is None else str(path)
        self._provider: Provider = _coerce_provider(provider)
        self._legacy_provider: Provider = _coerce_provider(legacy_provider)
        self._pre_migration_fp: dict[str, dict[str, str]] | None = None
        #: ADR 0078: respaldo hecho antes de migrar en esta apertura (o ``None``).
        self.migration_backup: Path | None = None
        from_version: str | None = None
        if self._path != ":memory:" and Path(self._path).is_file():
            from_version = _peek_store_version(Path(self._path))
            if from_version in _MIGRATABLE_VERSIONS:
                self.migration_backup = _backup_before_migration(
                    Path(self._path), from_version
                )
        try:
            self._con: duckdb.DuckDBPyConnection = _connect(self._path)
        except duckdb.IOException as exc:
            if _is_newer_storage_error(exc):
                raise StoreSchemaError(
                    f"No se puede abrir '{self._path}': el archivo fue escrito con "
                    f"un formato de DuckDB más nuevo que el instalado "
                    f"({duckdb.__version__}). No está bloqueado. Actualiza DuckDB "
                    f"en este entorno (p. ej. a 2.x) o, desde un entorno con "
                    f"DuckDB 2, reescríbelo en formato 1.x: {_DOWNGRADE_RECIPE} "
                    f"Detalle: {exc}"
                ) from exc
            raise StoreLockedError(
                f"No se puede abrir '{self._path}': {exc}. "
                "El archivo puede estar bloqueado por otro escritor (ADR 0019). "
                "Cierra el otro proceso y reintenta."
            ) from exc
        self._setup_or_close()
        if self.migration_backup is not None and from_version is not None:
            # ADR 0078: un solo aviso, en la apertura que migra (la próxima ve v5).
            # Desde el CLI va a ``warnings`` del envelope (--json) o a stderr;
            # usado como biblioteca, directo a stderr.
            from bib2graph.service.notices import publish

            notice = _migration_notice(self._path, from_version, self.migration_backup)
            if not publish(notice):
                import sys

                print(f"bib2graph: {notice}", file=sys.stderr)
        if table is not None:
            self._upsert_table(table)

    @property
    def provider(self) -> Provider:
        """Carril (proveedor) sobre el que opera esta instancia (ADR 0053 D2.1)."""
        return self._provider

    # Inicialización interna

    def _setup_or_close(self) -> None:
        """``_setup()``; si falla (migración, versión futura) cierra la conexión.

        Evita dejar el lock del archivo tomado tras un error de apertura.
        """
        try:
            self._setup()
        except BaseException:
            self._con.close()
            raise

    def _table_exists(self, name: str) -> bool:
        row = _fetchone(
            self._con,
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'main' AND table_name = ?",
            [name],
        )
        return row is not None

    def _column_exists(self, table: str, column: str) -> bool:
        row = _fetchone(
            self._con,
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'main' AND table_name = ? AND column_name = ?",
            [table, column],
        )
        return row is not None

    def _schema_version(self) -> str:
        """Versión del esquema del store (``store_meta``); ausente = ``"1"``."""
        row = _fetchone(
            self._con, "SELECT value FROM store_meta WHERE key = 'schema_version'"
        )
        return str(row[0]) if row else "1"

    def _setup(self) -> None:
        """Crea las tablas DDL, aplica migraciones y registra las UDFs Python."""
        self._con.execute(_DDL_STORE_META)
        self._con.execute(_DDL_LOOP_STATE)
        with contextlib.suppress(duckdb.CatalogException):
            self._con.execute(_DDL_LOOP_STATE_MIGRATE)
        had_corpus = self._table_exists("corpus")
        if had_corpus and self._schema_version() == "1":
            # Store legacy (v1): primero las migraciones aditivas históricas
            # sobre la tabla vieja, y solo después la reconstrucción a v2.
            # CatalogException: columna ya existe. BinderException: variante alternativa DuckDB.
            with contextlib.suppress(duckdb.CatalogException, duckdb.BinderException):
                self._con.execute(_DDL_CORPUS_MIGRATE_SEQ)
            # Es inocuo cuando no hay NULLs (WHERE _seq IS NULL no toca nada).
            self._con.execute(_DDL_CORPUS_BACKFILL_SEQ)
            # ADR 0075 D4: huella ANTES de tocar columnas (el rename cambia el hash).
            self._pre_migration_fp = _migration_fingerprint(
                self._con, self._legacy_provider.value, canonical=False
            )
            with contextlib.suppress(duckdb.CatalogException, duckdb.BinderException):
                self._con.execute(
                    "ALTER TABLE corpus RENAME COLUMN openalex_id TO source_id"
                )
        elif not had_corpus:
            self._con.execute(_DDL_CORPUS)
        self._con.execute(_DDL_REFERENCED_BUT_NOT_FETCHED)
        self._con.execute(_DDL_EXTERNAL_IDS)
        self._con.execute(_DDL_FILTER_LOG)
        self._con.execute(_DDL_ENRICHER_LOG)
        self._con.execute(_DDL_EQUATIONS)
        self._con.execute(_DDL_PAPER_EQUIVALENCES)
        self._con.execute(_DDL_REF_DOI_CACHE)
        self._con.execute(_DDL_PAPER_TAGS)
        self._register_udfs()
        if not had_corpus:
            self._con.execute(
                "INSERT OR REPLACE INTO store_meta (key, value) "
                "VALUES ('schema_version', ?)",
                [_STORE_SCHEMA_VERSION],
            )
        else:
            version = self._schema_version()
            if version in ("1", "2", "3", "4"):
                self._migrate(version)
            elif version != _STORE_SCHEMA_VERSION:
                raise StoreSchemaError(
                    f"El store '{self._path}' tiene schema_version={version!r}, "
                    f"más nuevo que el que entiende esta bib2graph "
                    f"({_STORE_SCHEMA_VERSION!r}). Actualiza bib2graph."
                )
        # ADR 0053 D2.1: vista temporal del carril.  El valor es un ``Provider``
        # validado (no input libre), por eso se interpola.
        self._con.execute(
            "CREATE OR REPLACE TEMP VIEW corpus_lane AS "
            f"SELECT * FROM main.corpus WHERE provider = '{self._provider.value}'"
        )
        self._ensure_equivalences()

    def _migrate(self, version: str) -> None:
        """Migra el store a la versión vigente en UNA transacción (ADR 0053 D2.4/D3).

        Encadena ``v1 -> v2``, ``v2 -> v3``, ``v3 -> v4`` (ADR 0054) y
        ``v4 -> v5`` (ADR 0072) según ``version``, así un store v1 llega a v5 en
        una sola apertura.  Las columnas de v5 se agregan PRIMERO: las
        migraciones anteriores leen y escriben ``corpus`` por los nombres de
        ``CORPUS_SCHEMA`` (que ya las incluye).  Si algo falla, ``ROLLBACK`` y el
        store queda en su versión original (reintentable).  One-shot: la
        reapertura ve ``schema_version = "5"`` y no hace nada.
        """
        self._con.execute("BEGIN TRANSACTION")
        try:
            # ADR 0075 D4: huella antes de cualquier paso (v5 agrega columnas).
            pre = self._pre_migration_fp or _migration_fingerprint(
                self._con, self._legacy_provider.value, canonical=False
            )
            self._migrate_v4_to_v5()
            if version == "1":
                self._migrate_v1_to_v2()
            if version in ("1", "2"):
                self._migrate_v2_to_v3()
            if version in ("1", "2", "3"):
                self._migrate_v3_to_v4()
            self._record_reseal(pre)
            self._con.execute(
                "INSERT OR REPLACE INTO store_meta (key, value) "
                "VALUES ('schema_version', ?)",
                [_STORE_SCHEMA_VERSION],
            )
            self._con.execute("COMMIT")
        except Exception:
            self._con.execute("ROLLBACK")
            raise

    def _migrate_v4_to_v5(self) -> None:
        """Cuerpo de la migración v4 -> v5 (ADR 0072, #453); corre dentro de ``_migrate``.

        Agrega ``work_type``/``cited_by_count`` (nullable, sin default) con
        ``ALTER TABLE ADD COLUMN``: no reescribe la tabla ni toca ``_seq``, ids,
        curación o las tablas hermanas, así que cuesta lo mismo con 100 papers
        que con 16 000.  Idempotente (``IF NOT EXISTS``).  Los valores quedan
        ``NULL`` hasta que una ingesta o ``b2g hydrate --missing type,cited_by_count``
        los traiga.  No invalida la huella ``ingest_fixpoint`` (ADR 0071): la
        huella no cubre estas columnas y la pipeline de ingesta no las reescribe.
        """
        for name, sql_type in _V5_COLUMNS:
            self._con.execute(
                f"ALTER TABLE corpus ADD COLUMN IF NOT EXISTS {name} {sql_type}"
            )

    def _migrate_v1_to_v2(self) -> None:
        """Cuerpo de la migración v1 -> v2 (ADR 0053 D2.4, R7); corre dentro de ``_migrate``.

        DuckDB no permite cambiar la PK en el lugar: se reconstruye ``corpus``
        (``CREATE corpus_v2`` -> ``INSERT ... SELECT`` con ``provider = <legacy>`` y
        ``_seq`` intacto -> ``DROP corpus`` -> ``RENAME``).  Después agrega
        ``provider`` a las tablas hermanas.
        """
        legacy = self._legacy_provider.value
        cols = [f.name for f in CORPUS_SCHEMA if f.name != Col.PROVIDER]
        insert_cols = ", ".join([cols[0], "provider", *cols[1:], "_seq"])
        select_exprs = ", ".join([cols[0], "?", *cols[1:], "_seq"])
        self._con.execute(_DDL_CORPUS_TEMPLATE.format(name="corpus_v2"))
        self._con.execute(
            f"INSERT INTO corpus_v2 ({insert_cols}) "
            f"SELECT {select_exprs} FROM corpus ORDER BY _seq",
            [legacy],
        )
        self._con.execute("DROP TABLE corpus")
        self._con.execute("ALTER TABLE corpus_v2 RENAME TO corpus")
        # DuckDB no admite ADD COLUMN ... NOT NULL: se reconstruyen las
        # hermanas con la DDL nueva (provider NOT NULL), igual que un store
        # nuevo, para que el esquema migrado y el fresco sean idénticos.
        for sibling, old_cols in _SIBLING_V1_COLUMNS.items():
            if self._column_exists(sibling, "provider"):
                continue
            ddl = {
                "referenced_but_not_fetched": _DDL_REFERENCED_BUT_NOT_FETCHED,
                "filter_log": _DDL_FILTER_LOG,
                "enricher_log": _DDL_ENRICHER_LOG,
            }[sibling]
            tmp = f"{sibling}_v2"
            self._con.execute(ddl.replace(sibling, tmp, 1))
            sib_cols = ", ".join(old_cols)
            self._con.execute(
                f"INSERT INTO {tmp} ({sib_cols}, provider) "
                f"SELECT {sib_cols}, ? FROM {sibling}",
                [legacy],
            )
            self._con.execute(f"DROP TABLE {sibling}")
            self._con.execute(f"ALTER TABLE {tmp} RENAME TO {sibling}")

    def _migrate_v2_to_v3(self) -> None:
        """Cuerpo de la migración v2 -> v3 (ADR 0053 D3, #254); corre dentro de ``_migrate``.

        Recalcula SOLO los ids ``tt:`` con la clave ``_title_key`` vigente; los
        ``doi:``/``src:`` no se tocan.  Mantiene el prefijo (no re-ancla a
        ``doi:``/``src:`` aunque la fila haya ganado DOI o ``source_id``).

        Rendimiento (#336): un único paso Arrow sobre las filas ``tt:``
        (``id, provider, title, year``) calcula el mapa ``(old_id, provider) ->
        new_id``; el resto es SQL set-based (reconstrucción de ``corpus`` como en
        v1 -> v2, porque DuckDB no actualiza la PK en el lugar).  Python fila a
        fila corre solo sobre los grupos que colisionan (``_merge_rows``).

        - Las filas que colapsan al mismo ``(id, provider)`` se fusionan con
          ``_merge_rows`` (D3 de ADR 0013); la fusionada conserva el menor ``_seq``.
        - ``external_ids.paper_id`` se remapea (PK ``(paper_id, engine)``: ante
          colisión del mismo engine gana el menor id externo (``external_ids.id``), determinista).  Es la
          única hermana que referencia un ``paper_id`` (el resto usa ``ref_id``
          de proveedor o no referencia papers).
        - La curación se re-sincroniza entre carriles (D2.2) para los ids tocados.
        """
        from bib2graph.corpus import _compute_id

        tt_rows = _fetch_arrow(
            self._con,
            "SELECT id, provider, title, year FROM corpus WHERE id LIKE 'tt:%'",
        )
        if len(tt_rows) == 0:
            return
        old_ids = cast("list[str]", tt_rows.column("id").to_pylist())
        providers = cast("list[str]", tt_rows.column("provider").to_pylist())
        titles = tt_rows.column("title").to_pylist()
        years = tt_rows.column("year").to_pylist()
        new_ids = [
            _compute_id(None, None, t or "", y)
            for t, y in zip(titles, years, strict=True)
        ]
        group_size: dict[tuple[str, str], int] = {}
        for new_id, provider in zip(new_ids, providers, strict=True):
            group_size[(new_id, provider)] = group_size.get((new_id, provider), 0) + 1
        remap = [
            (old, prov, new, group_size[(new, prov)] > 1)
            for old, prov, new in zip(old_ids, providers, new_ids, strict=True)
            if old != new or group_size[(new, prov)] > 1
        ]
        if not remap:
            return
        remap_table = pa.table(
            {
                "old_id": pa.array([r[0] for r in remap], type=pa.string()),
                "provider": pa.array([r[1] for r in remap], type=pa.string()),
                "new_id": pa.array([r[2] for r in remap], type=pa.string()),
                "collide": pa.array([r[3] for r in remap], type=pa.bool_()),
            }
        )
        names = [f.name for f in CORPUS_SCHEMA]
        plain = ", ".join(f"c.{n}" for n in names if n != Col.ID)
        all_cols = ", ".join([*names, "_seq"])
        self._con.register("_tt_remap", remap_table)
        try:
            # Grupos que colisionan: fusión D3 (solo estas filas pasan por Python).
            colliding = _fetch_arrow(
                self._con,
                "SELECT m.new_id AS _new_id, c.* FROM corpus c "
                "JOIN _tt_remap m ON c.id = m.old_id AND c.provider = m.provider "
                "WHERE m.collide ORDER BY c._seq",
            )
            merged: dict[tuple[str, str], dict[str, object]] = {}
            for row in colliding.to_pylist():
                new_id = str(row.pop("_new_id"))
                key = (new_id, str(row[Col.PROVIDER]))
                if key in merged:
                    first_seq = merged[key]["_seq"]
                    merged[key] = _merge_rows(merged[key], row)
                    merged[key]["_seq"] = first_seq
                else:
                    merged[key] = row
                merged[key][Col.ID] = new_id
            merged_schema = CORPUS_SCHEMA.append(pa.field("_seq", pa.int64()))
            merged_table = pa.Table.from_pylist(
                list(merged.values()), schema=merged_schema
            )

            self._con.execute(_DDL_CORPUS_TEMPLATE.format(name="corpus_v3"))
            # Filas intactas (no remapeadas ni en colisión).
            self._con.execute(
                f"INSERT INTO corpus_v3 ({all_cols}) SELECT {all_cols} FROM corpus c "
                "WHERE NOT EXISTS (SELECT 1 FROM _tt_remap m "
                "WHERE c.id = m.old_id AND c.provider = m.provider)"
            )
            # Remapeadas sin colisión: solo cambia el id.
            self._con.execute(
                f"INSERT INTO corpus_v3 ({all_cols}) "
                f"SELECT m.new_id, {plain}, c._seq FROM corpus c "
                "JOIN _tt_remap m ON c.id = m.old_id AND c.provider = m.provider "
                "WHERE NOT m.collide"
            )
            if len(merged_table):
                self._con.register("_tt_merged", merged_table)
                try:
                    self._con.execute(
                        f"INSERT INTO corpus_v3 ({all_cols}) "
                        f"SELECT {all_cols} FROM _tt_merged"
                    )
                finally:
                    self._con.unregister("_tt_merged")
            # external_ids: remapeo del paper_id (MIN(id) resuelve colisiones).
            self._con.execute(
                _DDL_EXTERNAL_IDS.replace("external_ids", "external_ids_v3", 1)
            )
            self._con.execute(
                "INSERT INTO external_ids_v3 (paper_id, engine, id) "
                "SELECT COALESCE(m.new_id, e.paper_id), e.engine, MIN(e.id) "
                "FROM external_ids e LEFT JOIN "
                "(SELECT old_id, MIN(new_id) AS new_id FROM _tt_remap "
                "GROUP BY old_id) m ON e.paper_id = m.old_id "
                "GROUP BY COALESCE(m.new_id, e.paper_id), e.engine"
            )
        finally:
            self._con.unregister("_tt_remap")
        self._con.execute("DROP TABLE corpus")
        self._con.execute("ALTER TABLE corpus_v3 RENAME TO corpus")
        self._con.execute("DROP TABLE external_ids")
        self._con.execute("ALTER TABLE external_ids_v3 RENAME TO external_ids")
        # Curación por id (D2.2): ids tocados que ahora coinciden entre carriles.
        self._sync_curation_across_lanes(sorted({r[2] for r in remap}))

    def _migrate_v3_to_v4(self) -> None:
        """Cuerpo de la migración v3 -> v4 (ADR 0054 D2, #353); corre dentro de ``_migrate``.

        - ``doi`` de TODAS las filas pasa por ``normalize_doi`` (las ``src:``/``tt:``
          con DOI no se re-anclan).
        - Los ids ``doi:`` se recalculan con ``_compute_id`` (un DOI basura cae a
          ``src:``/``tt:``).
        - Filas del mismo carril que caen en el mismo ``(id, provider)`` se
          fusionan con ``_merge_collision_group`` (fila ancla, ADR 0059 D3).
        - ``external_ids.paper_id`` se remapea; la curación se sincroniza entre
          carriles; el reporte queda en ``store_meta.migration_v4``.

        Mismo patrón que v2 -> v3 (#336): mapa en un paso Arrow, reconstrucción
        set-based, Python solo sobre los grupos que colisionan.
        """
        from bib2graph.corpus import _compute_id

        rows = _fetch_arrow(
            self._con, "SELECT id, provider, doi, source_id, title, year FROM corpus"
        )
        old_ids = cast("list[str]", rows.column("id").to_pylist())
        providers = cast("list[str]", rows.column("provider").to_pylist())
        old_dois = rows.column("doi").to_pylist()
        source_ids = rows.column("source_id").to_pylist()
        titles = rows.column("title").to_pylist()
        years = rows.column("year").to_pylist()
        new_dois = [normalize_doi(d) for d in old_dois]
        new_ids = [
            # Solo se re-ancla si la columna ``doi`` tenía valor: un ``doi:`` con
            # columna NULL no da base para recalcular (se conserva el id).
            _compute_id(nd, sid, t or "", y)
            if oid.startswith("doi:") and od is not None
            else oid
            for oid, od, nd, sid, t, y in zip(
                old_ids, old_dois, new_dois, source_ids, titles, years, strict=True
            )
        ]
        group_size: dict[tuple[str, str], int] = {}
        for new_id, provider in zip(new_ids, providers, strict=True):
            group_size[(new_id, provider)] = group_size.get((new_id, provider), 0) + 1
        remap = [
            (old, prov, new, ndoi, group_size[(new, prov)] > 1)
            for old, prov, new, odoi, ndoi in zip(
                old_ids, providers, new_ids, old_dois, new_dois, strict=True
            )
            if old != new or odoi != ndoi or group_size[(new, prov)] > 1
        ]
        ids_changed = sum(1 for r in remap if r[0] != r[2])
        rows_merged = sum(n - 1 for n in group_size.values() if n > 1)
        conflicts: list[str] = []
        if remap:
            conflicts = self._apply_v4_remap(remap)
        report = {
            "migrated_at": datetime.now(UTC).isoformat(),
            "ids_changed": ids_changed,
            "rows_merged": rows_merged,
            "curation_conflicts": conflicts,
        }
        self._con.execute(
            "INSERT OR REPLACE INTO store_meta (key, value) VALUES ('migration_v4', ?)",
            [json.dumps(report)],
        )

    def _apply_v4_remap(
        self, remap: list[tuple[str, str, str, str | None, bool]]
    ) -> list[str]:
        """Reconstruye ``corpus``/``external_ids`` según ``remap`` (v3 -> v4).

        Args:
            remap: ``(old_id, provider, new_id, new_doi, collide)`` de las filas
                que cambian (id, doi o fusión).

        Returns:
            ``new_id`` con conflicto de curación (>= 2 decisiones humanas con
            estados distintos), ordenados.
        """
        remap_table = pa.table(
            {
                "old_id": pa.array([r[0] for r in remap], type=pa.string()),
                "provider": pa.array([r[1] for r in remap], type=pa.string()),
                "new_id": pa.array([r[2] for r in remap], type=pa.string()),
                "new_doi": pa.array([r[3] for r in remap], type=pa.string()),
                "collide": pa.array([r[4] for r in remap], type=pa.bool_()),
            }
        )
        names = [f.name for f in CORPUS_SCHEMA]
        rest = [n for n in names if n not in (Col.ID, Col.DOI)]
        plain = ", ".join(f"c.{n}" for n in rest)
        plain_cols = ", ".join(rest)
        all_cols = ", ".join([*names, "_seq"])
        self._con.register("_v4_remap", remap_table)
        try:
            # Conflictos de curación: decisiones humanas con estados distintos
            # entre las filas que se juntan en un mismo new_id (antes de fusionar).
            candidates = _fetch_arrow(
                self._con,
                "SELECT COALESCE(m.new_id, c.id) AS nid, c.curation_status, "
                "c.provenance FROM corpus c LEFT JOIN _v4_remap m "
                "ON c.id = m.old_id AND c.provider = m.provider "
                "WHERE m.old_id IS NOT NULL OR c.id IN "
                "(SELECT new_id FROM _v4_remap)",
            )
            human: dict[str, list[str]] = {}
            count: dict[str, int] = {}
            for nid, status, prov in zip(
                cast("list[str]", candidates.column("nid").to_pylist()),
                candidates.column("curation_status").to_pylist(),
                candidates.column("provenance").to_pylist(),
                strict=True,
            ):
                count[nid] = count.get(nid, 0) + 1
                if _latest_human_decided_at(_parse_provenance(prov)) is not None:
                    human.setdefault(nid, []).append(str(status))
            conflicts = sorted(
                nid
                for nid, sts in human.items()
                if count[nid] > 1 and len(set(sts)) > 1
            )

            colliding = _fetch_arrow(
                self._con,
                "SELECT m.new_id AS _new_id, m.new_doi AS _new_doi, c.* FROM corpus c "
                "JOIN _v4_remap m ON c.id = m.old_id AND c.provider = m.provider "
                "WHERE m.collide ORDER BY c._seq",
            )
            groups: dict[tuple[str, str], list[dict[str, object]]] = {}
            for row in colliding.to_pylist():
                new_id = str(row.pop("_new_id"))
                row[Col.DOI] = row.pop("_new_doi")
                row[Col.ID] = new_id
                groups.setdefault((new_id, str(row[Col.PROVIDER])), []).append(row)
            merged_schema = CORPUS_SCHEMA.append(pa.field("_seq", pa.int64()))
            merged_table = pa.Table.from_pylist(
                [_merge_collision_group(g) for g in groups.values()],
                schema=merged_schema,
            )

            self._con.execute(_DDL_CORPUS_TEMPLATE.format(name="corpus_v4"))
            self._con.execute(
                f"INSERT INTO corpus_v4 ({all_cols}) SELECT {all_cols} FROM corpus c "
                "WHERE NOT EXISTS (SELECT 1 FROM _v4_remap m "
                "WHERE c.id = m.old_id AND c.provider = m.provider)"
            )
            self._con.execute(
                f"INSERT INTO corpus_v4 (id, doi, {plain_cols}, _seq) "
                f"SELECT m.new_id, m.new_doi, {plain}, c._seq FROM corpus c "
                "JOIN _v4_remap m ON c.id = m.old_id AND c.provider = m.provider "
                "WHERE NOT m.collide"
            )
            if len(merged_table):
                self._con.register("_v4_merged", merged_table)
                try:
                    self._con.execute(
                        f"INSERT INTO corpus_v4 ({all_cols}) "
                        f"SELECT {all_cols} FROM _v4_merged"
                    )
                finally:
                    self._con.unregister("_v4_merged")
            self._con.execute(
                _DDL_EXTERNAL_IDS.replace("external_ids", "external_ids_v4", 1)
            )
            self._con.execute(
                "INSERT INTO external_ids_v4 (paper_id, engine, id) "
                "SELECT COALESCE(m.new_id, e.paper_id), e.engine, MIN(e.id) "
                "FROM external_ids e LEFT JOIN "
                "(SELECT old_id, MIN(new_id) AS new_id FROM _v4_remap "
                "GROUP BY old_id) m ON e.paper_id = m.old_id "
                "GROUP BY COALESCE(m.new_id, e.paper_id), e.engine"
            )
        finally:
            self._con.unregister("_v4_remap")
        self._con.execute("DROP TABLE corpus")
        self._con.execute("ALTER TABLE corpus_v4 RENAME TO corpus")
        self._con.execute("DROP TABLE external_ids")
        self._con.execute("ALTER TABLE external_ids_v4 RENAME TO external_ids")
        self._sync_curation_across_lanes(sorted({r[2] for r in remap}))
        return conflicts

    def _record_reseal(self, pre: dict[str, dict[str, str]]) -> None:
        """Guarda los pares ``[antes, después]`` re-sellables (ADR 0075 D4).

        Solo para los carriles cuya migración no cambió el conjunto de ids: ahí
        la red sellada antes de migrar sigue describiendo el mismo corpus.  Si
        la migración renombró o fusionó ids, el carril no se registra y la cache
        queda *stale* (hay que reconstruirla de verdad).
        """
        post = _migration_fingerprint(
            self._con, self._legacy_provider.value, canonical=True
        )
        pairs = {
            lane: {
                scope: [before[scope], post[lane][scope]] for scope in _RESEAL_SCOPES
            }
            for lane, before in pre.items()
            if lane in post and post[lane]["ids"] == before["ids"]
        }
        self._con.execute(
            "INSERT OR REPLACE INTO store_meta (key, value) VALUES (?, ?)",
            [_RESEAL_META_KEY, json.dumps(pairs, sort_keys=True)],
        )

    def migration_reseal_pair(self, lane: str, scope: str) -> tuple[str, str] | None:
        """Par ``(hash_antes, hash_después)`` de la última migración (ADR 0075 D4).

        Si ``networks/.corpus_hash`` es ``hash_antes`` y el corpus vivo hashea
        ``hash_después``, la cache se selló sobre este mismo contenido antes de
        migrar y se puede re-sellar sin reconstruir.

        Args:
            lane: Carril sellado en ``networks/.provider``.
            scope: Scope sellado en ``networks/.scope``.

        Returns:
            El par, o ``None`` si no hubo migración registrada para ese carril y
            scope.
        """
        row = _fetchone(
            self._con, "SELECT value FROM store_meta WHERE key = ?", [_RESEAL_META_KEY]
        )
        if row is None:
            return None
        pair = json.loads(str(row[0])).get(lane, {}).get(scope)
        if not pair:
            return None
        return str(pair[0]), str(pair[1])

    def store_schema_version(self) -> str:
        """Versión del esquema del store (``store_meta.schema_version``).

        Es la del archivo ``.duckdb`` (ADR 0054), distinta de
        ``workspace.json.schema_version`` (formato del manifest del workspace).
        """
        return self._schema_version()

    def pending_v4_curation_conflicts(self) -> list[str]:
        """Ids con conflicto de curación de la migración v4 aún sin re-decidir.

        Lee ``store_meta.migration_v4``; un id deja de ser pendiente cuando alguna
        de sus filas tiene una decisión humana con ``decided_at`` posterior a
        ``migrated_at`` (ADR 0054 D2 paso 7).

        Returns:
            Lista de ids (vacía si no hubo migración o no hay conflictos).
        """
        row = _fetchone(
            self._con, "SELECT value FROM store_meta WHERE key = 'migration_v4'"
        )
        if row is None:
            return []
        report = json.loads(str(row[0]))
        ids: list[str] = list(report.get("curation_conflicts") or [])
        if not ids:
            return []
        migrated_at = str(report["migrated_at"])
        pending: list[str] = []
        for id_ in ids:
            provs = [
                r[0]
                for r in self._con.execute(
                    "SELECT provenance FROM corpus WHERE id = ?", [id_]
                ).fetchall()
            ]
            latest = [
                ts
                for p in provs
                if (ts := _latest_human_decided_at(_parse_provenance(p))) is not None
            ]
            if not latest or max(latest) <= migrated_at:
                pending.append(id_)
        return pending

    def _register_udfs(self) -> None:
        """Registra UDFs Python en la conexión DuckDB (D3 para provenance/curation)."""

        def merge_curation_udf(
            status_a: str | None,
            prov_a: str | None,
            status_b: str | None,
            prov_b: str | None,
        ) -> str:
            return _merge_curation_status(
                str(status_a or CurationStatus.CANDIDATE),
                prov_a,
                str(status_b or CurationStatus.CANDIDATE),
                prov_b,
            )

        def merge_provenance_udf(
            prov_a: str | None,
            prov_b: str | None,
        ) -> str | None:
            return _merge_provenance(prov_a, prov_b)

        def latest_decided_at_udf(prov: str | None) -> str | None:
            return _latest_human_decided_at(_parse_provenance(prov))

        def merge_refs_doi_udf(
            merged_ids: list[str] | None,
            ids_a: list[str] | None,
            dois_a: list[str | None] | None,
            ids_b: list[str] | None,
            dois_b: list[str | None] | None,
        ) -> list[str | None] | None:
            return _aligned_refs_doi(merged_ids, [(ids_a, dois_a), (ids_b, dois_b)])

        varchar = duckdb.type("VARCHAR")
        varchar_list = duckdb.list_type(varchar)
        # Cuando dos conexiones comparten el mismo archivo DuckDB (con1 todavía
        # abierta, se abre con2), el catálogo de UDFs es compartido y el intento
        # de re-registrar falla con CatalogException.  Como la función ya está
        # registrada con la misma lógica, simplemente la omitimos.
        with contextlib.suppress(duckdb.CatalogException):
            self._con.create_function(
                "_merge_curation_status_udf",
                merge_curation_udf,
                [varchar, varchar, varchar, varchar],
                varchar,
                null_handling=FunctionNullHandling.SPECIAL,
            )

        with contextlib.suppress(duckdb.CatalogException):
            self._con.create_function(
                "_merge_provenance_udf",
                merge_provenance_udf,
                [varchar, varchar],
                varchar,
                null_handling=FunctionNullHandling.SPECIAL,
            )

        with contextlib.suppress(duckdb.CatalogException):
            self._con.create_function(
                "_merge_refs_doi_udf",
                merge_refs_doi_udf,
                [varchar_list] * 5,
                varchar_list,
                null_handling=FunctionNullHandling.SPECIAL,
            )

        with contextlib.suppress(duckdb.CatalogException):
            self._con.create_function(
                "_latest_human_decided_at_udf",
                latest_decided_at_udf,
                [varchar],
                varchar,
                null_handling=FunctionNullHandling.SPECIAL,
            )

    def _assert_lane(self, table: pa.Table) -> None:
        """Falla si ``table`` trae filas de otro carril o sin ``provider`` (D2.1).

        Atrapa una ``Source`` que olvidó sellar su token antes de escribir.
        """
        if len(table) == 0:
            return
        lanes = table_providers(table)
        nulls = table.column(Col.PROVIDER).null_count
        foreign = [lane for lane in lanes if lane != self._provider.value]
        if foreign or nulls:
            raise ProviderMismatchError(
                f"El backend está atado al carril {self._provider.value!r} pero la "
                f"escritura trae provider={foreign!r} y {nulls} fila(s) sin "
                "provider (ADR 0053 D2.1). Cada Source debe sellar su token en las "
                "filas que produce; un carril no escribe en otro."
            )

    def _sync_curation_across_lanes(self, ids: pa.Array | list[str]) -> None:
        """Propaga la curación efectiva entre carriles para los ``ids`` tocados.

        ADR 0053 D2.2: el estado de curación es del paper (``id``), no del
        registro.  Para cada ``id`` presente en más de un carril, calcula el
        estado efectivo (fold de ``_merge_curation_status`` sobre las N filas:
        decisión humana más reciente por ``decided_at``, desempate por
        prioridad) y lo escribe en todas.  Los eventos de provenance NO se
        copian: la auditoría queda en el carril donde se decidió.

        Set-based (una sola sentencia UPDATE).  Atajo: si el store tiene un solo
        carril, es un único ``SELECT … LIMIT 1`` y no hace nada.
        """
        if len(ids) == 0:
            return
        other = _fetchone(
            self._con,
            "SELECT 1 FROM corpus WHERE provider <> ? LIMIT 1",
            [self._provider.value],
        )
        if other is None:
            return
        ids_table = pa.table({"id": pa.array(ids, type=pa.string())})
        self._con.register("_sync_ids", ids_table)
        try:
            self._con.execute(_SYNC_CURATION_SQL)
        finally:
            self._con.unregister("_sync_ids")

    def _multi_lane(self) -> bool:
        """``True`` si el store tiene filas de más de un carril (``LIMIT 1``)."""
        row = _fetchone(
            self._con,
            "SELECT 1 FROM corpus "
            "WHERE provider <> (SELECT provider FROM corpus LIMIT 1) LIMIT 1",
        )
        return row is not None

    def _rebuild_equivalences(self) -> list[str]:
        """Recalcula ``paper_equivalences`` entera desde ``corpus`` (ADR 0055 D4).

        Lee TODOS los carriles (segundo método del backend que cruza carriles,
        junto a ``lane_counts``).  Con un solo carril no llama a la función pura:
        solo vacía la tabla si quedaba algo.  Idempotente.

        Returns:
            Ids cuya clase es nueva o cambió (para expandir la sincronización).
        """
        old = dict(
            self._con.execute("SELECT id, class_id FROM paper_equivalences").fetchall()
        )
        if not self._multi_lane():
            if old:
                self._con.execute("DELETE FROM paper_equivalences")
            return []
        from bib2graph.equivalence import compute_equivalences

        source = _fetch_arrow(
            self._con,
            "SELECT id, provider, title, year, authors_raw, curation_status, "
            "provenance FROM corpus",
        )
        result = compute_equivalences(source)
        if not old and len(result) == 0:
            return []
        self._con.execute("DELETE FROM paper_equivalences")
        if len(result) > 0:
            self._con.register("_equiv_new", result)
            try:
                self._con.execute(
                    "INSERT INTO paper_equivalences "
                    "SELECT id, class_id, evidence FROM _equiv_new"
                )
            finally:
                self._con.unregister("_equiv_new")
        pairs = zip(
            cast("list[str]", result.column("id").to_pylist()),
            result.column("class_id").to_pylist(),
            strict=True,
        )
        return [i for i, c in pairs if old.get(i) != c]

    def _ensure_equivalences(self) -> None:
        """Población inicial (ADR 0055 D4): una vez por store, sella la versión."""
        row = _fetchone(
            self._con, "SELECT value FROM store_meta WHERE key = 'equivalences_version'"
        )
        if row is not None and row[0] == _EQUIVALENCES_VERSION:
            return
        changed = self._rebuild_equivalences()
        if changed:
            self._sync_curation_across_lanes(changed)
        self._con.execute(
            "INSERT OR REPLACE INTO store_meta (key, value) "
            "VALUES ('equivalences_version', ?)",
            [_EQUIVALENCES_VERSION],
        )

    @contextlib.contextmanager
    def _transaction(self) -> Iterator[None]:
        """Transacción DuckDB (BEGIN/COMMIT, ROLLBACK ante cualquier excepción).

        Reentrante (ADR 0071): dentro de otra ``_transaction`` no abre una nueva
        (DuckDB no anida); la externa hace el COMMIT o el ROLLBACK de todo.
        """
        depth = getattr(self, "_tx_depth", 0)
        if depth:
            self._tx_depth = depth + 1
            try:
                yield
            finally:
                self._tx_depth = depth
            return
        self._con.execute("BEGIN TRANSACTION")
        self._tx_depth = 1
        try:
            yield
        except BaseException:
            self._tx_depth = 0
            self._con.execute("ROLLBACK")
            raise
        else:
            self._tx_depth = 0
            self._con.execute("COMMIT")

    def _after_write(self, ids: pa.Array | list[str]) -> None:
        """Recalcula equivalencias y sincroniza la curación (ADR 0055 D4)."""
        written = ids.to_pylist() if isinstance(ids, pa.Array) else list(ids)
        self._sync_curation_across_lanes([*written, *self._rebuild_equivalences()])

    def equivalents_of(self, paper_id: str) -> list[dict[str, Any]]:
        """Ids equivalentes a ``paper_id`` según ``paper_equivalences`` (ADR 0055 D5).

        Returns:
            ``[{"id", "providers": [carriles], "evidence"}]`` ordenado por id;
            ``[]`` si el id no está en ninguna clase.
        """
        rows = self._con.execute(
            "SELECT e2.id, e2.evidence FROM paper_equivalences e1 "
            "JOIN paper_equivalences e2 ON e1.class_id = e2.class_id "
            "WHERE e1.id = ? AND e2.id <> ? ORDER BY e2.id",
            [paper_id, paper_id],
        ).fetchall()
        if not rows:
            return []
        lanes: dict[str, list[str]] = {}
        for id_, provider in self._con.execute(
            "SELECT DISTINCT id, provider FROM corpus "
            "WHERE id IN (SELECT e2.id FROM paper_equivalences e1 "
            "JOIN paper_equivalences e2 ON e1.class_id = e2.class_id "
            "WHERE e1.id = ?) ORDER BY id, provider",
            [paper_id],
        ).fetchall():
            lanes.setdefault(str(id_), []).append(str(provider))
        return [
            {"id": str(i), "providers": lanes.get(str(i), []), "evidence": str(ev)}
            for i, ev in rows
        ]

    def _upsert_table(self, table: pa.Table) -> None:
        """Hace upsert de todas las filas de ``table`` en la base de datos.

        Ingesta vectorizada de dos pasos — registra la tabla Arrow en DuckDB
        (zero-copy) y ejecuta exactamente 2 + 1 sentencias SQL por lote:

        1. **UPDATE** filas ya existentes en el carril (las UDFs Python se
           invocan solo para los conflictos reales; para un primer persist sin
           conflictos = 0 UDFs).
        2. **INSERT** filas nuevas con ``WHERE id NOT IN (SELECT id FROM corpus_lane)``
           (vectorizado, cero UDFs).

        Elimina el round-trip por fila previo (O(n) → O(1) viajes al motor SQL)
        y evita además llamar a las UDFs Python para filas sin conflicto,
        logrando la mayor ganancia de velocidad en el caso de primer persist
        (corpus vacío → todas las filas son nuevas → 0 UDFs).

        Pre-procesamiento del lote:
        - **Carril** (``_assert_lane``): el lote debe ser todo del carril del
          backend (``ProviderMismatchError`` si no; ADR 0053 D2.1).
        - **Dedup-MERGE** (``_dedup_merge_table``): si el lote contiene ids
          duplicados, los fusiona con la misma semántica D3 que las UDFs
          (provenance append-only, curación más reciente gana) antes de registrar
          la vista, evitando violaciones de PRIMARY KEY.
        - **Columna ``_row_idx``**: se agrega al registrar la vista para que
          ``ROW_NUMBER() OVER (ORDER BY _row_idx)`` en ``_BULK_INSERT_NEW_SQL``
          produzca un ``_seq`` determinista y estable que respeta el orden de
          aparición de la tabla Arrow entrante (ADR 0024, D3).

        Las filas existentes conservan su ``_seq`` original (D3).  Al final
        propaga la curación a los otros carriles (``_sync_curation_across_lanes``).
        """
        if len(table) == 0:
            return
        # N1: UPDATE + INSERT + sync en UNA transacción: un fallo a mitad no
        # deja filas actualizadas/sueltas en el archivo.
        with self._transaction():
            ids = self._merge_batch(table)
            self._after_write(ids)

    def _merge_batch(self, table: pa.Table) -> pa.Array:
        """UPDATE de las filas existentes + INSERT de las nuevas (merge D3), sin sync.

        Núcleo de ``_upsert_table`` (ADR 0071): no abre transacción ni llama a
        ``_after_write``; el llamador decide ambas cosas.  Valida el carril y
        deduplica el lote (``_dedup_merge_table``) antes de escribir.

        Returns:
            Los ids del lote ya deduplicado, en orden de primera aparición.
        """
        self._assert_lane(table)
        table = _dedup_merge_table(table)
        # ADR 0024: base para el _seq monótono de las filas nuevas en este lote
        # (por carril: el orden de primera aparición se mide dentro del carril).
        result = _fetchone(self._con, "SELECT COALESCE(MAX(_seq), 0) FROM corpus_lane")
        start: int = int(result[0]) if result else 0
        table_with_idx = table.append_column(
            "_row_idx",
            pa.array(range(len(table)), type=pa.int64()),
        )
        self._con.register("_incoming_upsert", table_with_idx)
        try:
            self._con.execute(_BULK_UPDATE_EXISTING_SQL)
            self._con.execute(_BULK_INSERT_NEW_SQL, [start])
        finally:
            self._con.unregister("_incoming_upsert")
        return table.column(Col.ID).combine_chunks()

    # Ingesta incremental (ADR 0071): lecturas y escrituras acotadas del carril

    def lane_ids(self, ids: list[str] | None = None) -> list[str]:
        """Ids del carril (todos, o los de ``ids`` que están), en orden ``_seq``."""
        if ids is None:
            rows = self._con.execute(
                "SELECT id FROM corpus_lane ORDER BY _seq"
            ).fetchall()
            return [str(r[0]) for r in rows]
        with self._registered_ids(ids):
            rows = self._con.execute(
                "SELECT id FROM corpus_lane "
                "WHERE id IN (SELECT id FROM _ingest_ids) ORDER BY _seq"
            ).fetchall()
        return [str(r[0]) for r in rows]

    @contextlib.contextmanager
    def _registered_ids(self, ids: list[str]) -> Iterator[None]:
        """Registra ``ids`` como la vista ``_ingest_ids`` (columna ``id``)."""
        self._con.register("_ingest_ids", pa.table({"id": pa.array(ids, pa.string())}))
        try:
            yield
        finally:
            self._con.unregister("_ingest_ids")

    def lane_rows(self, ids: list[str]) -> pa.Table:
        """Filas del carril con id en ``ids`` (``CORPUS_SCHEMA`` + ``_seq``), por ``_seq``."""
        with self._registered_ids(ids):
            table = _fetch_arrow(
                self._con,
                "SELECT * FROM corpus_lane "
                "WHERE id IN (SELECT id FROM _ingest_ids) ORDER BY _seq",
            )
        return _with_seq_schema(table)

    def lane_variant_freq(self, col: str, exclude: list[str]) -> dict[str, int]:
        """Nº de filas del carril (fuera de ``exclude``) en que aparece cada variante.

        Misma cuenta que ``preprocessors.dedup._compute_freq`` (cada variante
        cuenta una vez por fila; los nulos no cuentan), hecha en SQL.
        """
        col = _dedup_col(col)
        with self._registered_ids(exclude):
            rows = self._con.execute(
                "SELECT v, COUNT(*) FROM ("
                "  SELECT DISTINCT id, v FROM ("
                f"    SELECT id, UNNEST({col}) AS v FROM corpus_lane"
                "    WHERE id NOT IN (SELECT id FROM _ingest_ids)"
                "  )"
                ") WHERE v IS NOT NULL GROUP BY v"
            ).fetchall()
        return {str(v): int(n) for v, n in rows}

    def lane_rows_to_remap(
        self, col: str, variants: list[str], exclude: list[str], *, unclean: bool
    ) -> pa.Table:
        """Filas del carril (fuera de ``exclude``) que el remapeo de ``col`` cambiaría.

        Son las que contienen alguna de ``variants`` y, si ``unclean``, también
        las que ``_remap_rows`` normalizaría sin remapear nada: lista vacía,
        con nulos o con repetidos.  Devuelve ``CORPUS_SCHEMA`` + ``_seq``.
        """
        col = _dedup_col(col)
        conds = []
        if variants:
            conds.append(f"list_has_any({col}, $1::VARCHAR[])")
        if unclean:
            conds.append(
                f"({col} IS NOT NULL AND (len({col}) = 0 "
                f"OR len(list_distinct({col})) <> len({col})))"
            )
        if not conds:
            return _with_seq_schema(pa.table({}))
        params: list[object] | None = [variants] if variants else None
        with self._registered_ids(exclude):
            table = _fetch_arrow(
                self._con,
                "SELECT * FROM corpus_lane "
                "WHERE id NOT IN (SELECT id FROM _ingest_ids) "
                f"AND ({' OR '.join(conds)}) ORDER BY _seq",
                params,
            )
        return _with_seq_schema(table)

    def rewrite_lane_rows(self, table: pa.Table) -> None:
        """Reescribe filas YA presentes en el carril conservando su ``_seq``.

        ``table`` trae ``CORPUS_SCHEMA`` + ``_seq``.  DELETE + INSERT de esas
        filas (mismo patrón que ``overwrite_corpus``), sin tocar el resto del
        carril ni llamar a ``_after_write``.
        """
        if len(table) == 0:
            return
        self._assert_lane(table)
        schema_cols = ", ".join(f.name for f in CORPUS_SCHEMA)
        self._con.register("_rewrite_rows", table)
        try:
            with self._transaction():
                self._con.execute(
                    "DELETE FROM corpus WHERE provider = ? "
                    "AND id IN (SELECT id FROM _rewrite_rows)",
                    [self._provider.value],
                )
                self._con.execute(
                    f"INSERT INTO corpus ({schema_cols}, _seq) "
                    f"SELECT {schema_cols}, _seq FROM _rewrite_rows"
                )
        finally:
            self._con.unregister("_rewrite_rows")

    def ingest_fingerprint(self, ids: list[str] | None = None) -> tuple[int, int, int]:
        """Huella aditiva de las columnas que reescribe la ingesta (ADR 0071).

        Por fila, el MD5 (128 bits, en dos mitades) del JSON de ``id`` + las
        columnas que tocan ``normalize_and_dedup`` y la normalización de DOI;
        la huella es ``(nº de filas, Σ mitad baja, Σ mitad alta)`` sobre el
        carril (o sobre sus filas con id en ``ids``).  Aditiva: la de un carril
        tras reescribir unas filas es la anterior menos la de esas filas antes
        más la de esas filas después, sin volver a recorrerlo.  Sirve para saber
        si el carril sigue siendo lo que escribió la última ingesta.

        Las listas entran ordenadas (``list_sort``): la pipeline trabaja
        elemento a elemento y cuenta por fila, así que permutar una lista no
        cambia si la fila es un punto fijo, y el merge D3 de la curación
        (``apply_curation``) reordena las listas sin cambiar su contenido.
        """
        cols = ", ".join(
            f"{c} := list_sort({c})" if c in LIST_COLUMNS else f"{c} := {c}"
            for c in _INGEST_FINGERPRINT_COLS
        )
        sql = (
            "SELECT COUNT(*), "
            "COALESCE(SUM(CAST(md5_number_lower(j) AS HUGEINT)), 0), "
            "COALESCE(SUM(CAST(md5_number_upper(j) AS HUGEINT)), 0) FROM ("
            f"SELECT CAST(to_json(struct_pack({cols})) AS VARCHAR) AS j "
            "FROM corpus_lane{where})"
        )
        if ids is None:
            row = _fetchone(self._con, sql.format(where=""))
        else:
            with self._registered_ids(ids):
                row = _fetchone(
                    self._con,
                    sql.format(where=" WHERE id IN (SELECT id FROM _ingest_ids)"),
                )
        n, lo, hi = row if row else (0, 0, 0)
        return int(n), int(lo), int(hi)

    def meta_get(self, key: str) -> str | None:
        """Valor de ``store_meta[key]`` o ``None``."""
        row = _fetchone(self._con, "SELECT value FROM store_meta WHERE key = ?", [key])
        return None if row is None or row[0] is None else str(row[0])

    def meta_set(self, key: str, value: str) -> None:
        """Escribe ``store_meta[key] = value`` (idempotente)."""
        self._con.execute(
            "INSERT OR REPLACE INTO store_meta (key, value) VALUES (?, ?)", [key, value]
        )

    def sync_lane_external_ids(self) -> None:
        """``external_ids`` del carril = ``(id, carril, source_id)`` de cada fila (SQL).

        Mismo estado final que ``DuckDBStore.register_external_ids`` sobre el
        carril completo, pero escribe solo las entradas que faltan o cambiaron
        y borra las huérfanas del carril (ADR 0071).
        """
        lane = self._provider.value
        self._con.execute(
            "INSERT OR REPLACE INTO external_ids (paper_id, engine, id) "
            "SELECT c.id, ?, c.source_id FROM corpus_lane c "
            "LEFT JOIN external_ids e ON e.paper_id = c.id AND e.engine = ? "
            "WHERE c.source_id IS NOT NULL "
            "AND (e.id IS NULL OR e.id <> c.source_id)",
            [lane, lane],
        )
        self._con.execute(
            "DELETE FROM external_ids WHERE engine = ? "
            "AND paper_id NOT IN (SELECT id FROM corpus_lane)",
            [lane],
        )

    def _clone(self) -> DuckDBBackend:
        """Crea una nueva instancia apuntando al mismo archivo (path compartido).

        Conserva el carril (``provider``/``legacy_provider``).  Para ``:memory:``
        copia TODAS las tablas de datos (todos los carriles, ``_seq`` intacto) a
        una nueva conexión in-memory (no se puede compartir una conexión :memory:).
        """
        new_backend = DuckDBBackend.__new__(DuckDBBackend)
        new_backend._path = self._path
        new_backend._provider = self._provider
        new_backend._legacy_provider = self._legacy_provider
        if self._path == ":memory:":
            new_backend._con = _connect(":memory:")
            new_backend._setup_or_close()
            for name in _DATA_TABLES:
                src = _fetch_arrow(self._con, f"SELECT * FROM {name}")
                if len(src) == 0:
                    continue
                new_backend._con.register("_clone_src", src)
                try:
                    new_backend._con.execute(
                        f"INSERT INTO {name} SELECT * FROM _clone_src"
                    )
                finally:
                    new_backend._con.unregister("_clone_src")
            return new_backend
        new_backend._con = _connect(self._path)
        new_backend._setup_or_close()
        return new_backend

    # TabularBackend protocol

    def to_arrow(self) -> pa.Table:
        """Exporta el contenido completo como tabla Arrow canónica.

        Impone el schema exacto de ``CORPUS_SCHEMA`` (orden y tipos).
        Valida con ``validate_table`` antes de devolver.

        ADR 0050 (D3): puebla la metadata del schema Arrow con
        ``equation_hash`` cuando hay exactamente una ecuación registrada en
        la tabla lateral ``equations``. Con 0 o >1 ecuaciones, la metadata se
        omite silenciosamente aquí (no se inventa un hash no verificable);
        ``build_equation_metadata`` sigue disponible para que el punto de
        consumo real (p. ej. el comando de export) emita el ``warning``
        accionable al usuario en el momento en que corresponde — no en cada
        llamada interna de ``to_arrow()`` del pipeline (que ocurre docenas de
        veces por invocación y no es un evento visible al usuario).

        Returns:
            Tabla Arrow con el schema canónico del Corpus (sin ``_seq``), con
            la metadata de schema poblada (o no) según la regla de D3.
        """
        table = _arrow_table_from_con(self._con)
        validate_table(table)
        metadata, _warning = build_equation_metadata(self.load_equations())
        if metadata:
            table = table.replace_schema_metadata(metadata)
        return table

    def add_paper(self, row: dict[str, object]) -> DuckDBBackend:
        """Agrega (upsert) una fila al backend y devuelve una nueva instancia.

        ADR 0024: asigna ``_seq = COALESCE(MAX(_seq), 0) + 1`` para que la
        fila nueva quede al final del orden de primera aparición (D3).

        Args:
            row: Fila ya validada con todos los campos del schema.

        Returns:
            Nueva instancia con el paper agregado.
        """
        row_lane = row.get(Col.PROVIDER)
        if row_lane != self._provider.value:
            raise ProviderMismatchError(
                f"El backend está atado al carril {self._provider.value!r} pero la "
                f"fila trae provider={row_lane!r} (ADR 0053 D2.1)."
            )
        new_backend = self._clone()
        # ADR 0024: _seq para la fila nueva = MAX actual + 1 (por carril)
        result = _fetchone(
            new_backend._con, "SELECT COALESCE(MAX(_seq), 0) FROM corpus_lane"
        )
        seq: int = int(result[0]) + 1 if result else 1
        params = [*_row_to_params(row), seq]
        new_backend._con.execute(_UPSERT_SQL, params)
        new_backend._after_write([str(row[Col.ID])])
        return new_backend

    def merge(self, other_table: pa.Table) -> DuckDBBackend:
        """Fusiona ``other_table`` respetando D3 y devuelve una nueva instancia.

        ADR 0024: el orden D3 (filas de ``self`` primero en su orden original,
        luego las nuevas filas de ``other_table`` en su orden de aparición) se
        garantiza por la columna interna ``_seq``:
        - Filas de ``self`` ya tienen ``_seq`` asignado (se preservan en el
          UPDATE, que no actualiza ``_seq``).
        - Filas nuevas de ``other_table`` reciben ``_seq`` mayor, calculado
          con ``ROW_NUMBER() OVER (ORDER BY _row_idx)`` desde ``MAX(_seq)``
          en ``_upsert_table``; la columna auxiliar ``_row_idx`` (índice
          0-based del lote Arrow) garantiza que el orden de primera aparición
          se preserve de forma determinista, sin depender del scan de DuckDB.
        - ``_arrow_table_from_con`` lee con ``ORDER BY _seq``.
        No se requiere DELETE+reinsert.

        Args:
            other_table: Tabla Arrow a fusionar.

        Returns:
            Nueva instancia con las filas fusionadas, en orden D3.
        """
        new_backend = self._clone()
        new_backend._upsert_table(other_table)
        return new_backend

    def apply_curation(
        self,
        ids: list[str],
        *,
        action: str,
        by: str,
        decided_at: str | None = None,
        source: str | None = None,
    ) -> DuckDBBackend:
        """Aplica accept/reject a los papers indicados y devuelve backend nuevo.

        Reutiliza ``_apply_curation_to_rows`` de ``backends.memory`` para
        garantizar equivalencia exacta con ``InMemoryBackend``.

        R2: ``decided_at`` se inyecta desde la frontera (CLI).  Si es ``None``,
        ``_apply_curation_to_rows`` usa ``datetime.now(UTC)`` como fallback.

        Args:
            ids: Lista de ``id`` a actualizar.
            action: ``'accepted'`` o ``'rejected'``.
            by: Identificador de quien decide.
            decided_at: Timestamp ISO8601 UTC de la decisión (inyectado desde
                la frontera CLI; ``None`` = fallback a ``datetime.now(UTC)``).
            source: Origen del evento (p. ej. criterio de filtro PRISMA).
                Si es ``None``, el campo ``source`` del evento queda vacío.

        Returns:
            Nueva instancia con la curación aplicada.
        """
        current_table = _arrow_table_from_con(self._con)
        current_rows = current_table.to_pylist()
        updated_rows = _apply_curation_to_rows(
            current_rows, ids, action, by, decided_at, source
        )

        new_backend = self._clone()
        id_set = set(ids)
        touched = [row for row in updated_rows if str(row.get("id")) in id_set]
        if not touched:
            return new_backend
        # ADR 0069 D4 (#440): UN solo UPDATE set-based en UNA transacción, con la
        # misma semántica de merge D3 que el upsert por fila (las filas ya existen,
        # así que el ON CONFLICT siempre caía en el DO UPDATE; ``_seq`` no se
        # toca).  El UPSERT fila a fila tardaba ~60 ms por fila en disco: 612
        # decisiones de ``curate apply`` eran minutos.
        batch = pa.Table.from_pylist(touched, schema=CORPUS_SCHEMA)
        new_backend._con.register("_incoming_upsert", batch)
        try:
            with new_backend._transaction():
                new_backend._con.execute(_BULK_UPDATE_EXISTING_SQL)
                # ADR 0053 D2.2: el estado de curación es del paper; se propaga a
                # los demás carriles (el evento de provenance queda en este carril).
                new_backend._sync_curation_across_lanes(list(id_set))
        finally:
            new_backend._con.unregister("_incoming_upsert")
        return new_backend

    def filter_view(self, view: Literal["seeds", "candidates", "accepted"]) -> pa.Table:
        """Devuelve la tabla filtrada según la vista pedida.

        ADR 0024: usa ``SELECT * EXCLUDE (_seq) … ORDER BY _seq`` para
        mantener el orden D3 y excluir la columna interna del resultado.

        Args:
            view: ``'seeds'``, ``'candidates'`` o ``'accepted'``.

        Returns:
            Tabla Arrow filtrada.

        Raises:
            ValueError: Si la vista no es reconocida.
        """
        if view == "seeds":
            result = _fetch_arrow(
                self._con,
                "SELECT * EXCLUDE (_seq) FROM corpus_lane WHERE is_seed = TRUE "
                "ORDER BY _seq",
            )
        elif view == "candidates":
            result = _fetch_arrow(
                self._con,
                "SELECT * EXCLUDE (_seq) FROM corpus_lane WHERE curation_status = "
                f"'{CurationStatus.CANDIDATE.value}' ORDER BY _seq",
            )
        elif view == "accepted":
            result = _fetch_arrow(
                self._con,
                "SELECT * EXCLUDE (_seq) FROM corpus_lane WHERE curation_status = "
                f"'{CurationStatus.ACCEPTED.value}' ORDER BY _seq",
            )
        else:
            raise ValueError(
                f"Vista '{view}' no reconocida. Use: seeds, candidates, accepted."
            )
        if len(result) == 0:
            return pa.table(
                {f.name: pa.array([], type=f.type) for f in CORPUS_SCHEMA},
                schema=CORPUS_SCHEMA,
            )
        return result.cast(CORPUS_SCHEMA)

    def corpus_hash(self) -> str:
        """Computa el hash order-independent del contenido (D2).

        Se computa siempre sobre ``to_arrow()`` usando la misma función
        que ``InMemoryBackend`` (ADR 0015, ADR 0013 D2).

        Returns:
            Hexdigest SHA-256 del contenido de la tabla.
        """
        return compute_corpus_hash(self.to_arrow())

    def __len__(self) -> int:
        """Número de papers en el backend."""
        result = _fetchone(self._con, "SELECT COUNT(*) FROM corpus_lane")
        return int(result[0]) if result else 0

    def __eq__(self, other: object) -> bool:
        """Igualdad canónica: mismo hash de contenido (D2)."""
        if not isinstance(other, DuckDBBackend):
            return False
        return self.corpus_hash() == other.corpus_hash()

    # Extensiones propias: CycleState (ADR 0016, R3)

    def loop_state(self) -> CycleState | None:
        """Estado actual del lazo de investigación.

        Lee la última fila de ``loop_state_log`` (log append-only).

        Returns:
            El ``CycleState`` actual, o ``None`` si no hay transiciones aún.
        """
        row = _fetchone(
            self._con,
            "SELECT state FROM loop_state_log ORDER BY recorded_at DESC LIMIT 1",
        )
        if row is None:
            return None
        return CycleState(row[0])

    def loop_round(self) -> int:
        """Número de ronda actual del lazo.

        Lee la columna ``round`` de la última fila de ``loop_state_log``.
        Devuelve ``0`` cuando no hay transiciones (sin estado previo) o cuando
        la columna es NULL (bases migradas desde antes de R3).

        Returns:
            Entero >= 0.  0 = sin estado; 1 = primera ronda; 2+ = re-sembrados.
        """
        row = _fetchone(
            self._con,
            "SELECT round FROM loop_state_log ORDER BY recorded_at DESC LIMIT 1",
        )
        if row is None or row[0] is None:
            return 0
        return int(row[0])

    def set_loop_state(
        self, state: CycleState, *, cycle_round: int | None = None
    ) -> None:
        """Registra una transición de ``CycleState`` (transición permisiva).

        Agrega una fila al log append-only ``loop_state_log``.  No bloquea
        ningún salto (ADR 0016: transiciones permisivas).

        R3: persiste también el número de ronda.  Si ``cycle_round`` es ``None``,
        conserva la ronda actual (útil para transiciones dentro de la misma
        ronda, p. ej. ``chain``/``filter``/``build``).

        La curación (``accept``/``reject``) es TRANSVERSAL y NO llama
        ``set_loop_state``: no transiciona el lazo.

        Args:
            state: El nuevo estado del lazo.
            cycle_round: Número de ronda a persistir.  Si es ``None``, usa la
                ronda actual del log.
        """
        current_round = self.loop_round() if cycle_round is None else cycle_round
        self._con.execute(
            "INSERT INTO loop_state_log (state, round) VALUES (?, ?)",
            [state.value, current_round],
        )

    # Extensiones propias: referenced_but_not_fetched (#54)

    def add_referenced_refs(self, ref_ids: list[str], *, cycle_round: int) -> int:
        """Appendea IDs backward observados a ``referenced_but_not_fetched``.

        No duplica IDs ya presentes (idempotencia basada en existencia): solo
        inserta los que aún no están en la tabla, independientemente del
        ``cycle_round``.  El ``observed_at`` lo provee ``now()`` de DuckDB.

        Args:
            ref_ids: IDs de OpenAlex observados en backward chaining.
            cycle_round: Número de ronda del ciclo en curso.

        Returns:
            Número de IDs nuevos insertados (0 si todos ya existían).
        """
        if not ref_ids:
            return 0
        # IDs ya presentes (cualquier ronda — el contrato es append sin duplicar).
        existing_rows = self._con.execute(
            "SELECT ref_id FROM referenced_but_not_fetched WHERE provider = ?",
            [self._provider.value],
        ).fetchall()
        existing: set[str] = {r[0] for r in existing_rows}
        new_ids = [rid for rid in ref_ids if rid not in existing]
        for rid in new_ids:
            self._con.execute(
                "INSERT INTO referenced_but_not_fetched "
                "(ref_id, cycle_round, provider) VALUES (?, ?, ?)",
                [rid, cycle_round, self._provider.value],
            )
        return len(new_ids)

    def load_ref_doi_cache(self) -> dict[str, str | None]:
        """Mapeo parcial ref→DOI del carril (ADR 0058, #396).

        Returns:
            ``{ref_id: doi}``; ``None`` = intentada, sin DOI en el proveedor.
            ``{}`` si el caché está vacío.
        """
        rows = self._con.execute(
            "SELECT ref_id, doi FROM ref_doi_cache WHERE provider = ?",
            [self._provider.value],
        ).fetchall()
        return {
            str(ref_id): (str(doi) if doi is not None else None) for ref_id, doi in rows
        }

    def replace_ref_doi_cache(self, mapping: dict[str, str | None]) -> None:
        """Reemplaza el caché ref→DOI del carril por ``mapping`` (ADR 0058, #396).

        Borra solo el carril y reinserta en una transacción: el caché queda
        exactamente igual a ``mapping`` (vacío si ``mapping`` lo está).

        Args:
            mapping: ``{ref_id: doi}``; ``None`` = intentada, sin DOI.
        """
        lane = self._provider.value
        with self._transaction():
            self._con.execute("DELETE FROM ref_doi_cache WHERE provider = ?", [lane])
            if mapping:
                self._con.executemany(
                    "INSERT INTO ref_doi_cache (provider, ref_id, doi) VALUES (?, ?, ?)",
                    [[lane, ref_id, doi] for ref_id, doi in sorted(mapping.items())],
                )

    # Etiquetas de curación (ADR 0069, #440) — tabla lateral ``paper_tags``.

    def load_tags(self) -> dict[str, list[str]]:
        """Etiquetas de todos los papers: ``{id: [tag, …]}`` (tags ordenados).

        Son del paper (``id``), no del carril: la tabla no tiene ``provider``.
        """
        rows = self._con.execute(
            "SELECT id, tag FROM paper_tags ORDER BY id, tag"
        ).fetchall()
        out: dict[str, list[str]] = {}
        for paper_id, tag in rows:
            out.setdefault(str(paper_id), []).append(str(tag))
        return out

    def ids_with_tags(self, tags: list[str]) -> set[str]:
        """Ids de los papers que tienen AL MENOS UNA de ``tags`` (OR)."""
        if not tags:
            return set()
        placeholders = ", ".join("?" for _ in tags)
        rows = self._con.execute(
            f"SELECT DISTINCT id FROM paper_tags WHERE tag IN ({placeholders})",
            list(tags),
        ).fetchall()
        return {str(r[0]) for r in rows}

    def add_tags(
        self,
        ids: list[str],
        tags: list[str],
        *,
        by: str | None = None,
        tagged_at: str | None = None,
    ) -> int:
        """Agrega cada ``tag`` a cada ``id`` (idempotente).

        Un par ``(id, tag)`` ya presente conserva su ``tagged_by``/``tagged_at``
        originales.  Las etiquetas llegan ya normalizadas (``tags.normalize_tag``).

        Returns:
            Cantidad de pares ``(id, tag)`` nuevos.
        """
        if not ids or not tags:
            return 0
        pairs = [[i, t, by, tagged_at] for i in sorted(set(ids)) for t in tags]
        before = self._count_tags()
        with self._transaction():
            self._con.executemany(
                "INSERT OR IGNORE INTO paper_tags (id, tag, tagged_by, tagged_at) "
                "VALUES (?, ?, ?, ?)",
                pairs,
            )
        return self._count_tags() - before

    def remove_tags(self, ids: list[str], tags: list[str]) -> int:
        """Quita cada ``tag`` de cada ``id``.

        Returns:
            Cantidad de pares ``(id, tag)`` borrados.
        """
        if not ids or not tags:
            return 0
        before = self._count_tags()
        with self._transaction():
            self._con.executemany(
                "DELETE FROM paper_tags WHERE id = ? AND tag = ?",
                [[i, t] for i in sorted(set(ids)) for t in tags],
            )
        return before - self._count_tags()

    def set_tags(
        self,
        mapping: dict[str, list[str]],
        *,
        by: str | None = None,
        tagged_at: str | None = None,
    ) -> int:
        """Deja las etiquetas de cada ``id`` de ``mapping`` exactamente como se dan.

        Semántica de reemplazo por paper (la de ``curate apply`` con columna
        ``tags``): agrega las que faltan y quita las que sobran; los pares que no
        cambian conservan su ``tagged_by``/``tagged_at``.  Ids fuera de
        ``mapping`` no se tocan.

        Returns:
            Cantidad de papers cuyas etiquetas cambiaron.
        """
        current = self.load_tags()
        to_add: list[list[Any]] = []
        to_del: list[list[Any]] = []
        changed = 0
        for paper_id, wanted in sorted(mapping.items()):
            have = set(current.get(paper_id, []))
            want = set(wanted)
            if have == want:
                continue
            changed += 1
            to_add.extend([paper_id, t, by, tagged_at] for t in sorted(want - have))
            to_del.extend([paper_id, t] for t in sorted(have - want))
        if changed:
            with self._transaction():
                if to_del:
                    self._con.executemany(
                        "DELETE FROM paper_tags WHERE id = ? AND tag = ?", to_del
                    )
                if to_add:
                    self._con.executemany(
                        "INSERT INTO paper_tags (id, tag, tagged_by, tagged_at) "
                        "VALUES (?, ?, ?, ?)",
                        to_add,
                    )
        return changed

    def import_tags(self, rows: list[dict[str, Any]]) -> int:
        """Inserta filas ``{id, tag, tagged_by, tagged_at}`` (restore; idempotente).

        Un par ``(id, tag)`` ya presente se conserva tal cual.

        Returns:
            Cantidad de pares nuevos.
        """
        if not rows:
            return 0
        before = self._count_tags()
        with self._transaction():
            self._con.executemany(
                "INSERT OR IGNORE INTO paper_tags (id, tag, tagged_by, tagged_at) "
                "VALUES (?, ?, ?, ?)",
                [
                    [
                        str(r["id"]),
                        str(r["tag"]),
                        r.get("tagged_by"),
                        r.get("tagged_at"),
                    ]
                    for r in rows
                ],
            )
        return self._count_tags() - before

    def tags_table(self) -> pa.Table:
        """La tabla ``paper_tags`` completa como Arrow (para el snapshot)."""
        return _fetch_arrow(
            self._con,
            "SELECT id, tag, tagged_by, tagged_at FROM paper_tags ORDER BY id, tag",
        )

    def _count_tags(self) -> int:
        row = _fetchone(self._con, "SELECT COUNT(*) FROM paper_tags")
        return int(row[0]) if row else 0

    def lane_counts(self) -> dict[str, int]:
        """Papers por carril de TODO el store (``GROUP BY provider``, barato).

        Único método que mira todos los carriles (no ``corpus_lane``): sirve a
        ``b2g status`` (``data.providers``, ADR 0053 D2.3).  Es un conteo; no
        carga ni une carriles.

        Returns:
            ``{<carril>: <n_papers>}`` ordenado por carril; ``{}`` si no hay filas.
        """
        rows = self._con.execute(
            "SELECT provider, COUNT(*) FROM corpus GROUP BY provider ORDER BY provider"
        ).fetchall()
        return {str(p): int(n) for p, n in rows}

    def discard_referenced_refs(self, ref_ids: list[str]) -> int:
        """Quita del carril los IDs ya incorporados al corpus (ADR 0064).

        Args:
            ref_ids: IDs a quitar de ``referenced_but_not_fetched``.

        Returns:
            Número de filas quitadas (IDs ausentes no cuentan).
        """
        if not ref_ids:
            return 0
        lane = self._provider.value
        before = self.referenced_refs_count()
        with self._transaction():
            self._con.executemany(
                "DELETE FROM referenced_but_not_fetched "
                "WHERE provider = ? AND ref_id = ?",
                [[lane, rid] for rid in sorted(set(ref_ids))],
            )
        return before - self.referenced_refs_count()

    def referenced_refs_count(self) -> int:
        """Número de IDs en ``referenced_but_not_fetched``.

        Returns:
            Conteo total de filas en la tabla auxiliar.
        """
        row = _fetchone(
            self._con,
            "SELECT COUNT(*) FROM referenced_but_not_fetched WHERE provider = ?",
            [self._provider.value],
        )
        return int(row[0]) if row else 0

    def referenced_refs(self) -> list[str]:
        """Lista de IDs en ``referenced_but_not_fetched``, ordenados por ``observed_at``.

        Returns:
            Lista de ``ref_id`` en orden de inserción.
        """
        rows = self._con.execute(
            "SELECT ref_id FROM referenced_but_not_fetched WHERE provider = ? "
            "ORDER BY observed_at",
            [self._provider.value],
        ).fetchall()
        return [r[0] for r in rows]

    # Extensiones propias: external_ids (ADR 0036 opción C)

    def add_external_id(self, paper_id: str, engine: str, id: str) -> None:
        """Registra un ID externo para un paper dado un motor.

        Idempotente: si ya existe una entrada ``(paper_id, engine)``, el valor
        se reemplaza (un ID por motor por paper).  La PK lógica
        ``(paper_id, engine)`` garantiza que no haya duplicados.

        Args:
            paper_id: ID interno del paper en el corpus.
            engine: Nombre del motor / fuente del ID (p. ej. ``'openalex'``,
                ``'s2'``, ``'doi'``).
            id: El ID externo correspondiente a ese motor.
        """
        self._con.execute(
            "INSERT OR REPLACE INTO external_ids (paper_id, engine, id) "
            "VALUES (?, ?, ?)",
            [paper_id, engine, id],
        )

    def add_external_ids_bulk(self, table: pa.Table) -> None:
        """Registra muchos IDs externos en UNA sentencia y limpia huérfanos.

        Idempotente (``INSERT OR REPLACE`` por PK ``(paper_id, engine)``).  En la
        misma operación borra las entradas **del carril** (``engine`` = carril
        del backend) cuyo ``paper_id`` ya no existe en el carril (p. ej. ids
        canónicos reemplazados por un dedup).  Las entradas de otros ``engine``
        no se tocan: pertenecen a los registros de otros carriles (ADR 0053 D2).

        Args:
            table: Tabla Arrow con columnas ``paper_id``, ``engine`` e ``id``
                (strings, sin nulos).
        """
        if len(table) > 0:
            self._con.register("_incoming_external_ids", table)
            try:
                self._con.execute(
                    "INSERT OR REPLACE INTO external_ids (paper_id, engine, id) "
                    "SELECT paper_id, engine, id FROM _incoming_external_ids"
                )
            finally:
                self._con.unregister("_incoming_external_ids")
        self._con.execute(
            "DELETE FROM external_ids WHERE engine = ? "
            "AND paper_id NOT IN (SELECT id FROM corpus_lane)",
            [self._provider.value],
        )

    def external_ids_for(self, paper_id: str) -> dict[str, str]:
        """Devuelve todos los IDs externos registrados para un paper.

        Args:
            paper_id: ID interno del paper en el corpus.

        Returns:
            Diccionario ``{engine: id}`` con todos los IDs registrados para
            ese paper.  Vacío si el paper no tiene IDs externos registrados.
        """
        rows = self._con.execute(
            "SELECT engine, id FROM external_ids WHERE paper_id = ?",
            [paper_id],
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def all_external_ids(self) -> list[tuple[str, str, str]]:
        """Devuelve todas las entradas de la tabla ``external_ids``.

        Usado internamente para ``_clone()`` y tests de paridad.

        Returns:
            Lista de tuplas ``(paper_id, engine, id)`` en orden no definido.
        """
        rows = self._con.execute(
            "SELECT paper_id, engine, id FROM external_ids"
        ).fetchall()
        return [(r[0], r[1], r[2]) for r in rows]

    # Extensiones propias: filter_log (#126)

    def persist_filter_steps(
        self,
        steps: list[object],
        *,
        replace: bool = True,
    ) -> None:
        """Persiste los pasos de filtro PRISMA en ``filter_log``.

        Ref #126 — trazabilidad PRISMA: los pasos aplicados en ``b2g filter``
        se guardan para que ``manifest.filters`` sobreviva entre cargas del
        store.

        Por defecto (``replace=True``) limpia los pasos anteriores antes de
        insertar los nuevos: cada invocación de ``b2g filter`` reemplaza el
        registro previo completo (idempotencia de ``run_filter``).

        Args:
            steps: Lista de ``FilterStep`` (se accede a sus atributos
                ``name``, ``criteria``, ``count_before``, ``count_after``).
            replace: Si es ``True`` (default), trunca ``filter_log`` antes
                de insertar.  Si es ``False``, appendea (útil para tests
                que verifican acumulación).
        """
        if replace:
            self._con.execute(
                "DELETE FROM filter_log WHERE provider = ?", [self._provider.value]
            )
        for step in steps:
            self._con.execute(
                "INSERT INTO filter_log "
                "(name, criteria, count_before, count_after, provider) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    getattr(step, "name", None),
                    getattr(step, "criteria", None),
                    getattr(step, "count_before", None),
                    getattr(step, "count_after", None),
                    self._provider.value,
                ],
            )

    def load_filter_steps(self) -> list[dict[str, object]]:
        """Carga los pasos de filtro PRISMA desde ``filter_log``.

        Ref #126 — trazabilidad PRISMA: permite que ``DuckDBStore.load()``
        reconstruya ``manifest.filters`` con los pasos persistidos.

        Returns:
            Lista de dicts con las claves ``name``, ``criteria``,
            ``count_before`` y ``count_after`` en el orden de inserción.
        """
        rows = self._con.execute(
            "SELECT name, criteria, count_before, count_after "
            "FROM filter_log WHERE provider = ? ORDER BY recorded_at",
            [self._provider.value],
        ).fetchall()
        return [
            {
                "name": r[0],
                "criteria": r[1],
                "count_before": r[2],
                "count_after": r[3],
            }
            for r in rows
        ]

    # Extensiones propias: enricher_log (#141)

    def persist_enricher_refs(
        self,
        refs: list[object],
        *,
        replace: bool = True,
    ) -> None:
        """Persiste las referencias de enriquecedor en ``enricher_log``.

        Ref #141 — trazabilidad de enriquecimiento: los ``EnricherRef`` aplicados
        en ``b2g enrich`` / ``b2g chain`` / ``b2g build`` se guardan para que
        ``manifest.enrichers`` sobreviva entre cargas del store.

        Por defecto (``replace=True``) limpia las entradas anteriores antes de
        insertar las nuevas: cada invocación reemplaza el registro completo
        (idempotencia; el ``EnricherRef`` se identifica por nombre, ADR 0025).

        Args:
            refs: Lista de ``EnricherRef`` (se accede a sus atributos
                ``name`` y ``params``).
            replace: Si es ``True`` (default), trunca ``enricher_log`` antes
                de insertar.  Si es ``False``, appendea.
        """
        if replace:
            self._con.execute(
                "DELETE FROM enricher_log WHERE provider = ?", [self._provider.value]
            )
        for ref in refs:
            name = getattr(ref, "name", None)
            params = getattr(ref, "params", {})
            self._con.execute(
                "INSERT INTO enricher_log (name, params_json, provider) "
                "VALUES (?, ?, ?)",
                [name, json.dumps(params), self._provider.value],
            )

    def load_enricher_refs(self) -> list[dict[str, Any]]:
        """Carga las referencias de enriquecedor desde ``enricher_log``.

        Ref #141 — trazabilidad de enriquecimiento: permite que
        ``DuckDBStore.load()`` reconstruya ``manifest.enrichers`` con los
        EnricherRef persistidos.

        Returns:
            Lista de dicts con las claves ``name`` y ``params`` (dict
            ``str→str``) en el orden de inserción.
        """
        rows = self._con.execute(
            "SELECT name, params_json FROM enricher_log WHERE provider = ? "
            "ORDER BY recorded_at",
            [self._provider.value],
        ).fetchall()
        return [
            {
                "name": r[0],
                "params": json.loads(r[1]),
            }
            for r in rows
        ]

    # Extensiones propias: equations (ADR 0050 D1)

    def persist_equation(
        self,
        equation_id: str,
        *,
        engine: str,
        raw_query: str,
        params_json: str,
        label: str | None = None,
        created_at: str | None = None,
    ) -> None:
        """Persiste (upsert) una ecuación en la tabla lateral ``equations``.

        Idempotente vía ``INSERT OR REPLACE`` por ``equation_id`` (PK):
        re-escribir la misma ecuación reemplaza la fila sin duplicar.  El
        ``_seq`` se asigna solo la primera vez (orden de primera aparición);
        un re-persist del mismo ``equation_id`` conserva su ``_seq`` original.

        Args:
            equation_id: PK de la ecuación.
            engine: Motor que ejecutó la búsqueda.
            raw_query: Ecuación cruda tal como la escribió el usuario.
            params_json: JSON string con los parámetros de la ecuación.
            label: Etiqueta humana opcional.
            created_at: Timestamp ISO8601 UTC.  Si es ``None``, se usa
                ``datetime.now(UTC)`` como fallback.
        """
        resolved_at = (
            created_at if created_at is not None else datetime.now(UTC).isoformat()
        )
        existing = _fetchone(
            self._con, "SELECT _seq FROM equations WHERE equation_id = ?", [equation_id]
        )
        if existing is not None:
            seq = existing[0]
        else:
            result = _fetchone(
                self._con, "SELECT COALESCE(MAX(_seq), 0) FROM equations"
            )
            seq = int(result[0]) + 1 if result else 1
        self._con.execute(
            "INSERT OR REPLACE INTO equations "
            "(equation_id, engine, raw_query, params_json, label, created_at, _seq) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [equation_id, engine, raw_query, params_json, label, resolved_at, seq],
        )

    def load_equations(self) -> list[dict[str, object]]:
        """Devuelve las ecuaciones **del carril**, en orden de inserción.

        ADR 0053 D2.1: ``equations`` ya tiene ``engine`` (= token del proveedor);
        se filtra por ``engine = carril`` para que ``manifest.equations`` y la
        regla "1 ecuación → ``equation_hash``" (ADR 0050 D3) sean por carril.

        Returns:
            Lista de dicts con las claves ``equation_id``, ``engine``,
            ``raw_query``, ``params_json``, ``label``, ``created_at``.
        """
        rows = self._con.execute(
            "SELECT equation_id, engine, raw_query, params_json, label, created_at "
            "FROM equations WHERE engine = ? ORDER BY _seq",
            [self._provider.value],
        ).fetchall()
        return [
            {
                "equation_id": r[0],
                "engine": r[1],
                "raw_query": r[2],
                "params_json": r[3],
                "label": r[4],
                "created_at": r[5],
            }
            for r in rows
        ]

    def close(self) -> None:
        """Cierra la conexión DuckDB subyacente y libera el lock de archivo.

        Idempotente: llamarlo varias veces o sobre una conexión ya cerrada
        no lanza error.  Necesario en contextos donde se abren múltiples
        instancias sobre el mismo archivo en el mismo proceso (p. ej. dos
        llamadas consecutivas a ``run_seed_from_bib`` sobre el mismo path):
        Linux/DuckDB mantiene el lock de archivo hasta que la conexión se
        cierra explícitamente; depender del GC causa segfault.
        """
        with contextlib.suppress(Exception):
            self._con.close()

    def overwrite_corpus(self, table: pa.Table) -> None:
        """Reemplaza el **carril** del backend con el contenido de ``table``.

        Hace ``DELETE … WHERE provider = <carril>`` + INSERT masivo (no upsert
        fila-a-fila) para que el estado del carril en disco sea exactamente
        ``table``, sin residuos de filas previas.  Los otros carriles no se
        tocan (ADR 0053 R2).  Si ``table`` trae filas de otro carril falla
        **antes** de borrar (``ProviderMismatchError``).
        Preserva las tablas hermanas (``loop_state_log``,
        ``referenced_but_not_fetched``).

        Úsalo solo en la ruta de ingesta (``seed``, ``restore``, ``chain``,
        ``thesaurus``) donde ya tienes el corpus completo y correcto en
        memoria.  El upsert normal (``_upsert_table``) sigue siendo correcto
        para el caso «mismo paper desde dos fuentes» (D3); este método NO lo
        reemplaza en ese contexto.

        ADR 0024: reasigna ``_seq`` desde 0 sobre el carril limpio, manteniendo
        el orden de filas que viene en ``table`` (que ya salió de
        ``to_arrow()`` con ``ORDER BY _seq`` original).  Al final propaga la
        curación a los otros carriles (ADR 0053 D2.2).

        Args:
            table: Tabla Arrow con exactamente el contenido final a persistir.
                Debe cumplir ``CORPUS_SCHEMA``.
        """
        self._assert_lane(table)
        with self._transaction():
            self._con.execute(
                "DELETE FROM corpus WHERE provider = ?", [self._provider.value]
            )
            if len(table) == 0:
                self._rebuild_equivalences()
                return
            table = _dedup_merge_table(table)
            # Tras DELETE la tabla está vacía: INSERT directo sin filtro NOT IN
            # (más eficiente que _BULK_INSERT_NEW_SQL para el caso de tabla limpia)
            table_with_idx = table.append_column(
                "_row_idx",
                pa.array(range(len(table)), type=pa.int64()),
            )
            self._con.register("_incoming_upsert", table_with_idx)
            try:
                self._con.execute(_SIMPLE_INSERT_SQL)
            finally:
                self._con.unregister("_incoming_upsert")
            self._after_write(table.column(Col.ID).combine_chunks())

    def query(self, sql: str) -> pa.Table:
        """Ejecuta una consulta SQL sobre el backend y devuelve tabla Arrow.

        Solo para lectura (no muta el estado).  Para leer el corpus usa
        ``FROM corpus_lane`` (el carril del backend), nunca ``FROM corpus``
        (todos los carriles; ADR 0053 R2).

        Args:
            sql: Sentencia SQL SELECT a ejecutar.

        Returns:
            Resultado como tabla Arrow.
        """
        return _fetch_arrow(self._con, sql)
