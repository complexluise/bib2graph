"""service.curate — Orquestación de curación (ADR 0028 Hito G3 + #155).

Capa de servicios neutral: sin ``print``, ``sys.exit``, Click ni FastAPI.

``decided_at`` es **inyectado por el llamador** (R2/ADR 0017): el servicio
nunca llama ``datetime.now()``.  La frontera (CLI o API) inyecta el reloj.

Operaciones de curación paper-a-paper (G3 original):
  - ``accept_papers`` — marca ids como ``accepted``.
  - ``reject_papers`` — marca ids como ``rejected``.
  - ``curate_paper`` — wrapper de un solo paper.

Selector declarativo (#308 — curación masiva sin enumerar ids):
  - ``select_ids_by_predicate`` — resuelve un subconjunto del corpus por
    ``query`` (mismo criterio que ``read list --query``, título substring
    insensible a mayúsculas y acentos) y/o metadata (``year_gte/lte``, ``language``,
    ``type_in``, ``min_citations`` — misma semántica que ``curate filter``,
    reusando ``filters.prisma.FilterCriterion``/``passes_all``).
    ``accept_papers``/``reject_papers`` aceptan estos mismos parámetros: el
    conjunto afectado es la UNIÓN de ``ids`` explícitos y los que matchean
    el selector (si no se da ningún criterio de selector, se usa solo
    ``ids``, comportamiento previo sin cambios).

Etiquetas/capas de curación (ADR 0069, #440):
  - ``tag_papers`` — agrega o quita etiquetas (tabla lateral ``paper_tags``)
    con el mismo direccionamiento que ``accept_papers`` (ids + selector).

Operaciones en lote (subidas desde cli/ en #155):
  - ``run_curate_dump`` — exporta corpus a CSV para revisión offline.
  - ``run_curate_from_csv`` — reimporta decisiones desde CSV.

Operación de filtrado PRISMA (subida desde cli/ en #155):
  - ``filter_corpus`` — aplica filtros PRISMA y transiciona a FILTERED.

El CLI (`cli/commands/curate.py` grupo noun-verb, `cli/commands/filter.py`)
son shims delgados que inyectan el reloj e invocan estas funciones.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from bib2graph._text import read_text_lenient, text_contains
from bib2graph.constants import DEFAULT_PROVIDER, Col, CurationStatus, Provider
from bib2graph.service._identity import resolve_idents
from bib2graph.service.errors import DataError, StoreError

# Constantes CSV — fuente canónica (exportadas desde cli/ para compat)

CURATE_CSV_FILENAME = "curacion.csv"

CSV_COLUMNS = [
    "id",
    "source_id",
    "title",
    "year",
    "authors",
    "venue",
    "work_type",
    "doi",
    "keywords",
    "topics",
    "cited_by_count",
    "cited_by_in_corpus",
    "references_count",
    "is_seed",
    "openalex_url",
    "scent_score",
    "cluster",
    "tags",
    "decision",
    "note",
    "abstract",
]

#: Columnas del dump que el usuario edita y que un re-dump sobre el mismo
#: archivo conserva por id (ADR 0069 D3).  ``decision`` y ``tags`` no: salen
#: del store (``curate apply`` ya las persistió).
_USER_COLUMNS: frozenset[str] = frozenset({"note"})

CSV_REQUIRED_COLUMNS: frozenset[str] = frozenset({"id", "decision"})

VALID_DECISIONS: frozenset[str] = frozenset(
    {CurationStatus.ACCEPTED, CurationStatus.REJECTED, "undecided"}
)

_STATUS_TO_DECISION: dict[str, str] = {
    CurationStatus.CANDIDATE: "undecided",
    CurationStatus.ACCEPTED: "accepted",
    CurationStatus.REJECTED: "rejected",
}

VALID_SCOPES: frozenset[str] = frozenset({"candidates", "seeds", "all"})


def _open_writable(
    path: Path,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
) -> Any:
    """Abre el store para escritura; falla accionable si está bloqueado.

    Args:
        path: Ruta al archivo ``.duckdb``.
        provider: Carril sobre el que se opera (ADR 0053 D2.1).
        legacy_provider: Carril con el que se etiqueta un store v1 si abrirlo
            lo migra (``workspace.json.source``; D2.4).  ``None`` = ``provider``.

    Returns:
        ``DuckDBStore`` abierto y listo para leer/escribir.

    Raises:
        StoreError: Si el store está bloqueado o no se puede abrir.
    """
    from bib2graph.backends.duckdb import StoreLockedError, StoreSchemaError
    from bib2graph.stores.duckdb import DuckDBStore

    try:
        return DuckDBStore(path, provider, legacy_provider or provider)
    except (StoreLockedError, StoreSchemaError) as exc:
        raise StoreError(str(exc)) from exc
    except OSError as exc:
        raise StoreError(
            f"No se puede abrir el store '{path}': {exc}. "
            "Verificá que el archivo no esté bloqueado por otro proceso."
        ) from exc


# Helpers internos — transformación de filas para el CSV


def _authors_display(row: dict[str, Any]) -> str:
    """Extrae los autores de una fila del corpus y los une con ' | '."""
    raw = row.get(Col.AUTHORS_RAW)
    if raw and isinstance(raw, list):
        return " | ".join(str(a) for a in raw if a)
    ids = row.get(Col.AUTHORS_ID)
    if ids and isinstance(ids, list):
        return " | ".join(str(a) for a in ids if a)
    return ""


def _keywords_display(row: dict[str, Any]) -> str:
    """Extrae las keywords de una fila del corpus y las une con ' | '."""
    ids = row.get(Col.KEYWORDS_ID)
    if ids and isinstance(ids, list):
        return " | ".join(str(k) for k in ids if k)
    raw = row.get(Col.KEYWORDS_RAW)
    if raw and isinstance(raw, list):
        return " | ".join(str(k) for k in raw if k)
    return ""


def _openalex_url(row: dict[str, Any]) -> str:
    """Deriva la URL de OpenAlex a partir del source_id (solo IDs W…)."""
    src_id = row.get(Col.SOURCE_ID)
    if src_id:
        src_str = str(src_id)
        if src_str.startswith("W") and src_str[1:].isdigit():
            return f"https://openalex.org/{src_str}"
    return ""


def _scent_score_display(row: dict[str, Any]) -> str:
    """Extrae el scent_score del provenance si está disponible (best-effort)."""
    import json as _json

    provenance_raw = row.get(Col.PROVENANCE)
    if not provenance_raw:
        return ""
    try:
        events = _json.loads(str(provenance_raw))
        if not isinstance(events, list):
            return ""
        for event in events:
            if isinstance(event, dict):
                val = event.get("scent")
                if val is not None:
                    return str(val)
    except (_json.JSONDecodeError, TypeError):
        pass
    return ""


def _list_len_display(value: Any) -> str:
    """Largo de una columna lista como texto; ``""`` si está vacía o es nula."""
    return str(len(value)) if isinstance(value, list) and value else ""


def _count_display(value: Any) -> str:
    """Conteo entero como texto (``"0"`` incluido); ``""`` si es nulo."""
    return "" if value is None else str(value)


def _row_to_csv_dict(
    row: dict[str, Any], tags: list[str] | None = None
) -> dict[str, str]:
    """Convierte una fila del corpus al dict para el CSV de curación.

    ``cited_by_count`` = citas globales que informa el proveedor (columna
    ``cited_by_count``, ADR 0072; vacío si no vino: ``b2g hydrate --missing
    cited_by_count``).  ``cited_by_in_corpus``/``references_count`` son los
    largos de ``cited_by_id``/``references_id`` (los citantes/referencias que
    el store conoce; misma medida que ``--min-citations``).  ``topics`` = ``research_areas`` (para
    OpenAlex: tópico primario, subfield, field y dominio; ADR 0069 D2).
    """
    from bib2graph.tags import format_tags_cell

    status = str(row.get(Col.CURATION_STATUS, CurationStatus.CANDIDATE))
    decision = _STATUS_TO_DECISION.get(status, "undecided")
    is_seed_val = row.get(Col.IS_SEED)
    is_seed_str = str(is_seed_val) if is_seed_val is not None else ""
    areas = row.get(Col.RESEARCH_AREAS)
    topics = " | ".join(str(a) for a in areas if a) if isinstance(areas, list) else ""

    return {
        "id": str(row.get(Col.ID) or ""),
        "source_id": str(row.get(Col.SOURCE_ID) or ""),
        "title": str(row.get(Col.TITLE) or ""),
        "year": str(row.get(Col.YEAR) or ""),
        "authors": _authors_display(row),
        "venue": str(row.get(Col.SOURCE) or ""),
        "work_type": str(row.get(Col.WORK_TYPE) or ""),
        "doi": str(row.get(Col.DOI) or ""),
        "keywords": _keywords_display(row),
        "topics": topics,
        "cited_by_count": _count_display(row.get(Col.CITED_BY_COUNT)),
        "cited_by_in_corpus": _list_len_display(row.get(Col.CITED_BY_ID)),
        "references_count": _list_len_display(row.get(Col.REFERENCES_ID)),
        "is_seed": is_seed_str,
        "openalex_url": _openalex_url(row),
        "scent_score": _scent_score_display(row),
        "cluster": "",  # reservado para integración con redes
        "tags": format_tags_cell(tags or []),
        "decision": decision,
        "note": "",
        "abstract": str(row.get(Col.ABSTRACT) or ""),
    }


#: Separadores que acepta ``curate apply`` (S-7): ``,`` (dump), ``;`` (Excel
#: con configuración regional es-ES/pt-BR) y tabulador.
_CSV_DELIMITERS: tuple[str, ...] = (",", ";", "\t")

#: Marca de orden de bytes (BOM) que Excel antepone al guardar en UTF-8.
_BOM = "﻿"


def _sniff_delimiter(text: str) -> str:
    """Separador del CSV según su encabezado: el más frecuente de coma, ``;`` o tab.

    Mira solo la primera línea (el encabezado del dump no lleva comillas ni
    separadores dentro de los nombres).  Sin ninguno, ``,``.
    """
    header = text.lstrip(_BOM).split("\n", 1)[0]
    counts = {d: header.count(d) for d in _CSV_DELIMITERS}
    best = max(_CSV_DELIMITERS, key=lambda d: counts[d])
    return best if counts[best] else ","


def _csv_dict_reader(f: Any, text: str) -> csv.DictReader[str]:
    """``DictReader`` con el separador detectado y sin BOM en los nombres."""
    reader = csv.DictReader(f, delimiter=_sniff_delimiter(text))
    if reader.fieldnames:
        reader.fieldnames = [
            (name or "").lstrip(_BOM).strip() for name in reader.fieldnames
        ]
    return reader


def _read_user_columns(
    csv_path: Path,
) -> tuple[list[str], dict[str, dict[str, str]]]:
    """Columnas del usuario de un CSV de curación previo (ADR 0069 D3).

    Devuelve ``(extras, valores_por_id)``: ``extras`` son las columnas que no
    son de ``CSV_COLUMNS`` (en el orden del archivo) y ``valores_por_id`` las
    celdas de ``extras`` + ``note`` de cada id.  Archivo ausente o ilegible →
    ``([], {})`` (un re-dump nunca falla por el archivo viejo).
    """
    if not csv_path.exists():
        return [], {}
    try:
        text, _warning = read_text_lenient(csv_path)
        with io.StringIO(text, newline="") as f:
            reader = _csv_dict_reader(f, text)
            fields = list(reader.fieldnames or [])
            if "id" not in fields:
                return [], {}
            extras = [c for c in fields if c and c not in CSV_COLUMNS]
            keep = [*extras, *(c for c in fields if c in _USER_COLUMNS)]
            values = {
                str(r.get("id") or ""): {c: r.get(c) or "" for c in keep}
                for r in reader
                if r.get("id")
            }
    except (OSError, csv.Error, UnicodeDecodeError):
        return [], {}
    return extras, values


def _filter_table_by_scope(table: Any, scope: str) -> Any:
    """Filtra una tabla Arrow según el scope de dump.

    Scope 'candidates': curation_status == 'candidate' AND is_seed == False.
    Scope 'seeds':      is_seed == True.
    Scope 'all':        sin filtro.

    Args:
        table: Tabla Arrow del corpus.
        scope: Uno de 'candidates', 'seeds', 'all'.

    Returns:
        Tabla Arrow filtrada.
    """
    import pyarrow as pa
    import pyarrow.compute as pc

    if scope == "all":
        return table
    elif scope == "seeds":
        mask = table.column(Col.IS_SEED)
        return table.filter(mask)
    else:
        status_col = table.column(Col.CURATION_STATUS)
        is_candidate = pc.equal(status_col, pa.scalar(CurationStatus.CANDIDATE.value))
        is_seed_col = table.column(Col.IS_SEED)
        not_seed = pc.invert(is_seed_col)
        mask = pc.and_(is_candidate, not_seed)
        return table.filter(mask)


def run_curate_dump(
    store_path: str | Path,
    *,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
    out_path: Path,
    scope: str = "candidates",
    include_all: bool = False,
) -> dict[str, Any]:
    """Exporta el corpus a un CSV para revisión offline.

    Por defecto exporta solo los candidatos forrajeados (``scope='candidates'``).
    Con ``scope='seeds'`` exporta las semillas; con ``scope='all'`` exporta todo.

    ``include_all`` es un alias de ``scope='all'`` mantenido por compatibilidad
    con tests existentes.  Si ``True``, fuerza ``scope='all'``.

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        out_path: Ruta completa del archivo CSV de salida.
        scope: 'candidates' (default), 'seeds' o 'all'.
        include_all: Alias de scope='all'. Si True, fuerza scope='all'.

    Returns:
        Dict con ``csv_path``, ``papers_exported``, ``columns``.

    Raises:
        DataError: Si el corpus está vacío o no hay papers en el scope dado.
        StoreError: Si el store está bloqueado.
    """
    effective_scope = "all" if include_all else scope

    path = Path(store_path)
    store = _open_writable(path, provider, legacy_provider)
    try:
        corpus = store.load()
        all_table = corpus.to_arrow()
        table = _filter_table_by_scope(all_table, effective_scope)
        rows = table.to_pylist()
        tags_by_id = store.backend.load_tags()
    finally:
        store.close()

    if not rows and effective_scope != "all":
        scope_label = (
            "candidatos forrajeados" if effective_scope == "candidates" else "semillas"
        )
        raise DataError(
            f"No hay {scope_label} para exportar. "
            "Usá --scope all para exportar todo el corpus, o ejecutá "
            "``b2g chain`` para agregar candidatos."
        )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # ADR 0069 D3: re-dumpear sobre el mismo archivo conserva, por id, la
    # ``note`` y las columnas libres que el usuario agregó (su matriz propia).
    extras, user_values = _read_user_columns(out_path)
    columns = [*CSV_COLUMNS, *extras]

    # S-7: con BOM UTF-8 para que Excel lo abra con los acentos bien (``apply``
    # y cualquier lector ``utf-8-sig`` lo ignoran).
    with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            record = _row_to_csv_dict(row, tags_by_id.get(str(row.get(Col.ID))))
            record.update(user_values.get(record["id"], {}))
            writer.writerow(record)

    return {
        "csv_path": str(out_path),
        "papers_exported": len(rows),
        "columns": columns,
        "user_columns_kept": extras,
    }


def run_curate_from_csv(
    store_path: str | Path,
    csv_path: str | Path,
    *,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
    by: str = "cli",
    decided_at: datetime | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Reimporta decisiones de curación desde un CSV al corpus.

    Lee el CSV producido por ``run_curate_dump`` y aplica las decisiones en
    lote.  Solo requiere columnas ``id`` y ``decision``; columnas extra se
    ignoran (garantiza round-trip).

    Mapeo:
      - ``accepted``  → ``Corpus.accept``
      - ``rejected``  → ``Corpus.reject``
      - ``undecided`` → no-op

    Columna ``tags`` (opcional, ADR 0069 D1): si el CSV la trae, las etiquetas
    de cada id encontrado quedan **exactamente** como dice su celda
    (``"nucleo | contraste"``; vacía = sin etiquetas).  Sin la columna, las
    etiquetas no se tocan.

    Lote (ADR 0069 D4): cada decisión es un único UPDATE set-based en una
    transacción; ``progress`` (opcional) recibe un mensaje por fase.

    Idempotente: reimportar el mismo CSV produce el mismo estado final.

    R2: ``decided_at`` se inyecta desde la frontera; el servicio no llama
    ``datetime.now()``.

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        csv_path: Ruta al archivo CSV con las decisiones.
        by: Identificador de quien decide (default: ``"cli"``).
        decided_at: Timestamp inyectado por el llamador (R2/ADR 0017).

    Returns:
        Dict con ``accepted_count``, ``rejected_count``, ``skipped_count``,
        ``not_found_count``, ``total_rows``.

    Raises:
        DataError: Si el CSV no existe, faltan columnas o hay decisiones inválidas.
        StoreError: Si el store está bloqueado.
    """
    csv_path = Path(csv_path)
    if not csv_path.exists():
        raise DataError(
            f"El archivo CSV '{csv_path}' no existe. "
            "Generalo primero con ``b2g curate dump``."
        )

    rows: list[dict[str, str]] = []
    # G3-18: un CSV guardado por Excel en Windows llega en cp1252.
    csv_text, encoding_warning = read_text_lenient(csv_path)
    with io.StringIO(csv_text, newline="") as f:
        # S-7: Excel con configuración regional es-ES guarda con ``;``.
        reader = _csv_dict_reader(f, csv_text)
        header = list(reader.fieldnames or [])
        fieldnames = set(header)

        missing = CSV_REQUIRED_COLUMNS - fieldnames
        if missing:
            shown = ", ".join(repr(c) for c in header[:8]) or "(ninguna)"
            if len(header) > 8:
                shown += f", … (+{len(header) - 8})"
            raise DataError(
                f"El CSV '{csv_path}' no tiene las columnas requeridas "
                f"{sorted(missing)}. Se leyó el encabezado con separador "
                f"{reader.reader.dialect.delimiter!r} y se encontraron las "
                f"columnas: {shown}. Separadores aceptados: coma, punto y coma "
                "o tabulador. Asegurate de exportar con ``b2g curate dump`` y "
                "no borrar ni renombrar las columnas obligatorias (id, decision)."
            )

        for i, row in enumerate(reader, start=2):  # línea 1 = header
            decision = row.get("decision", "").strip().lower()
            if decision not in VALID_DECISIONS:
                raise DataError(
                    f"Línea {i}: valor de 'decision' inválido: '{row.get('decision')}'. "
                    f"Valores válidos: {sorted(VALID_DECISIONS)}."
                )
            rows.append(row)

    # ADR 0069 D1: la columna ``tags`` es opcional; si está, se valida antes de
    # abrir el store (un error de formato no deja el apply a medias).
    has_tags = "tags" in fieldnames
    wanted_tags: dict[str, list[str]] = {}
    if has_tags:
        from bib2graph.tags import parse_tags_cell

        for i, row in enumerate(rows, start=2):
            try:
                wanted_tags[row["id"]] = parse_tags_cell(row.get("tags"))
            except ValueError as exc:
                raise DataError(f"Línea {i}: columna 'tags' inválida: {exc}") from exc

    csv_warnings = [encoding_warning] if encoding_warning else []
    if not rows:
        return {
            "accepted_count": 0,
            "rejected_count": 0,
            "skipped_count": 0,
            "not_found_count": 0,
            "total_rows": 0,
            "tags_updated_count": 0,
            "warnings": csv_warnings,
        }

    def _report(msg: str) -> None:
        if progress is not None:
            progress(msg)

    to_accept = [r["id"] for r in rows if r["decision"].strip().lower() == "accepted"]
    to_reject = [r["id"] for r in rows if r["decision"].strip().lower() == "rejected"]
    skipped = len(rows) - len(to_accept) - len(to_reject)
    _report(
        f"CSV leído: {len(rows)} filas ({len(to_accept)} accepted, "
        f"{len(to_reject)} rejected, {skipped} undecided)."
    )

    curated_backend_close = None
    tags_updated = 0
    path = Path(store_path)
    store = _open_writable(path, provider, legacy_provider)
    try:
        corpus = store.load()

        # G1-3: la columna ``id`` acepta id interno, DOI en cualquier forma
        # (``https://doi.org/…``, ``DOI: …``, mayúsculas) o source_id, igual
        # que ``curate accept/reject`` y ``read show``.
        table_rows = corpus.to_arrow().to_pylist()
        to_accept_found, missing_accept = resolve_idents(
            table_rows, [i.strip() for i in to_accept]
        )
        to_reject_found, missing_reject = resolve_idents(
            table_rows, [i.strip() for i in to_reject]
        )
        not_found = missing_accept + missing_reject

        if to_accept_found:
            _report(f"Aplicando {len(to_accept_found)} aceptados en lote…")
            corpus = corpus.accept(to_accept_found, by=by, decided_at=decided_at)
        if to_reject_found:
            _report(f"Aplicando {len(to_reject_found)} rechazados en lote…")
            corpus = corpus.reject(to_reject_found, by=by, decided_at=decided_at)

        _report("Persistiendo en la biblioteca…")
        curated_backend_close = getattr(corpus._backend, "close", None)
        store.persist(corpus)

        if has_tags:
            _report("Actualizando etiquetas…")
            from bib2graph.service._identity import resolve_ident_to_id

            # Mismas formas de id que las decisiones (G1-3); huérfanos se ignoran.
            resolved_tags: dict[str, list[str]] = {}
            for raw_id, wanted in wanted_tags.items():
                internal = resolve_ident_to_id(table_rows, raw_id.strip())
                if internal is not None:
                    resolved_tags[internal] = wanted
            tags_updated = store.backend.set_tags(
                resolved_tags,
                by=by,
                tagged_at=decided_at.isoformat() if decided_at is not None else None,
            )
    finally:
        if curated_backend_close is not None:
            curated_backend_close()
        store.close()

    return {
        "accepted_count": len(to_accept_found),
        "rejected_count": len(to_reject_found),
        "skipped_count": skipped,
        "not_found_count": len(not_found),
        "total_rows": len(rows),
        "tags_updated_count": tags_updated,
        "warnings": csv_warnings,
    }


def _build_criteria(
    *,
    year_gte: int | None = None,
    year_lte: int | None = None,
    language: list[str] | None = None,
    type_in: list[str] | None = None,
    exclude_type: list[str] | None = None,
    min_citations: int | None = None,
) -> list[Any]:
    """Criterios PRISMA de los flags de ``curate`` (fuente única filter/selector).

    ``type_in``/``exclude_type`` operan sobre ``research_areas`` (``in`` /
    ``not_in``); para OpenAlex es el tópico primario con su subfield, field y
    dominio (ADR 0069 D2).  ``exclude_type`` conserva los papers sin tópico.
    """
    from bib2graph.filters.prisma import FilterCriterion

    criteria: list[FilterCriterion] = []
    if year_gte is not None:
        criteria.append(FilterCriterion(field="year", op="gte", value=year_gte))
    if year_lte is not None:
        criteria.append(FilterCriterion(field="year", op="lte", value=year_lte))
    if language:
        criteria.append(FilterCriterion(field="language", op="in", value=language))
    if type_in:
        criteria.append(FilterCriterion(field="type", op="in", value=type_in))
    if exclude_type:
        criteria.append(FilterCriterion(field="type", op="not_in", value=exclude_type))
    if min_citations is not None:
        criteria.append(
            FilterCriterion(field="min_citations", op="gte", value=min_citations)
        )
    return criteria


def filter_corpus(
    store_path: str | Path,
    *,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
    year_gte: int | None = None,
    year_lte: int | None = None,
    language: list[str] | None = None,
    type_in: list[str] | None = None,
    exclude_type: list[str] | None = None,
    min_citations: int | None = None,
    decided_at: datetime | None = None,
) -> dict[str, Any]:
    """Aplica filtros PRISMA al corpus marcando rejected los excluidos.

    Los filtros se aplican en orden; cada uno ve el resultado del anterior.
    El CycleState transiciona a FILTERED tras persistir con éxito.

    R3 — fuente única de verdad: el destino de la transición lo dicta
    ``cycle.py``, no un literal en este módulo (ADR 0016 enmendado §1).
    R2 (ADR 0017 enmendado): ``decided_at`` es **inyectado por el llamador**;
    este servicio nunca llama ``datetime.now()``.  El CLI inyecta el reloj
    en la frontera CLI→servicio (``curate filter`` y ``run_filter`` suelto).

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        year_gte: Filtrar años >= este valor.
        year_lte: Filtrar años <= este valor.
        language: Lista de códigos ISO 639-1 a incluir.
        type_in: Lista de áreas de investigación a incluir.
        min_citations: Mínimo de citantes (``len(cited_by_id) >= min_citations``).
        decided_at: Timestamp inyectado por el llamador (R2/ADR 0017).
            ``None`` → el núcleo (``apply_filters``) usará su propio timestamp,
            pero el llamador DEBE inyectarlo en la frontera para determinismo.

    Returns:
        Dict con ``steps`` (conteos PRISMA por paso) y ``total_papers``.

    Raises:
        DataError: Si ningún criterio es válido.
        StoreError: Si el store está bloqueado.
    """
    from bib2graph.cycle import apply_transition
    from bib2graph.filters.prisma import apply_filters

    criteria = _build_criteria(
        year_gte=year_gte,
        year_lte=year_lte,
        language=language,
        type_in=type_in,
        exclude_type=exclude_type,
        min_citations=min_citations,
    )

    if not criteria:
        raise DataError(
            "Debés especificar al menos un criterio de filtro: "
            "--year-gte, --year-lte, --language, --type, --exclude-type o "
            "--min-citations."
        )

    path = Path(store_path)
    filtered_backend_close = None
    store = _open_writable(path, provider, legacy_provider)
    try:
        corpus = store.load()

        current_state = store.backend.loop_state()
        current_round = store.backend.loop_round()
        new_state, new_round = apply_transition(current_state, "filter", current_round)

        filtered_corpus, steps = apply_filters(corpus, criteria, decided_at=decided_at)
        total_papers = len(filtered_corpus)
        filtered_backend_close = getattr(filtered_corpus._backend, "close", None)
        store.persist(filtered_corpus)
        store.backend.persist_filter_steps(steps)
        store.backend.set_loop_state(new_state, cycle_round=new_round)
    finally:
        if filtered_backend_close is not None:
            filtered_backend_close()
        store.close()

    steps_data = [
        {
            "name": s.name,
            "criteria": s.criteria,
            "count_before": s.count_before,
            "count_after": s.count_after,
            "excluded": s.count_before - s.count_after,
        }
        for s in steps
    ]

    return {
        "steps": steps_data,
        "total_papers": total_papers,
        "criteria_applied": len(criteria),
    }


def select_ids_by_predicate(
    rows: list[dict[str, Any]],
    *,
    query: str | None = None,
    year_gte: int | None = None,
    year_lte: int | None = None,
    language: list[str] | None = None,
    type_in: list[str] | None = None,
    exclude_type: list[str] | None = None,
    min_citations: int | None = None,
) -> list[str]:
    """Resuelve los ids del corpus que matchean un selector declarativo (#308).

    Selector = ``query`` (substring en título, insensible a mayúsculas y acentos, mismo
    criterio que ``service.reads.list_papers``/``read list --query``) Y/O
    criterios de metadata (misma semántica que ``curate filter``, reusando
    ``filters.prisma.FilterCriterion``/``passes_all``). Todos los criterios
    presentes se combinan con AND lógico.

    Args:
        rows: Filas del corpus (``corpus.to_arrow().to_pylist()``).
        query: Substring a buscar en el título (insensible a mayúsculas y acentos).
        year_gte: Año >= este valor.
        year_lte: Año <= este valor.
        language: Códigos de idioma a incluir.
        type_in: Áreas de investigación a incluir.
        min_citations: Mínimo de citantes (``len(cited_by_id) >= valor``).

    Returns:
        Lista de ``Col.ID`` (como str) de las filas que matchean TODOS los
        criterios dados. Si no se da ningún criterio, devuelve ``[]`` (un
        selector vacío no selecciona todo el corpus implícitamente).
    """
    from bib2graph.filters.prisma import passes_all

    criteria = _build_criteria(
        year_gte=year_gte,
        year_lte=year_lte,
        language=language,
        type_in=type_in,
        exclude_type=exclude_type,
        min_citations=min_citations,
    )

    if query is None and not criteria:
        return []

    matched: list[str] = []
    for row in rows:
        if query is not None:
            title_val = str(row.get(Col.TITLE) or "")
            if not text_contains(title_val, query):
                continue
        if not passes_all(row, criteria):
            continue
        matched.append(str(row.get(Col.ID)))

    return matched


def _has_selector(
    *,
    query: str | None,
    year_gte: int | None,
    year_lte: int | None,
    language: list[str] | None,
    type_in: list[str] | None,
    min_citations: int | None,
    exclude_type: list[str] | None = None,
) -> bool:
    """``True`` si al menos un criterio de selector fue provisto."""
    return not (
        query is None
        and year_gte is None
        and year_lte is None
        and not language
        and not type_in
        and not exclude_type
        and min_citations is None
    )


def accept_papers(
    store_path: str | Path,
    ids: list[str],
    *,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
    by: str = "api",
    decided_at: datetime | None = None,
    query: str | None = None,
    year_gte: int | None = None,
    year_lte: int | None = None,
    language: list[str] | None = None,
    type_in: list[str] | None = None,
    exclude_type: list[str] | None = None,
    min_citations: int | None = None,
) -> dict[str, Any]:
    """Marca los papers dados como ``accepted`` y persiste.

    El conjunto afectado es la UNIÓN de ``ids`` explícitos (resueltos por id
    interno, DOI o source_id) y los ids que matchean el selector declarativo
    (``query``/``year_gte``/``year_lte``/``language``/``type_in``/
    ``min_citations`` — #308). Si no se especifica ningún criterio de
    selector, el comportamiento es idéntico al previo (solo ``ids``).

    Verifica que todos los ``ids`` explícitos existan en el corpus antes de
    operar; los ids resueltos por selector nunca fallan por "no encontrado"
    (se derivan del corpus mismo).

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        ids: Lista de ids a aceptar (puede ser vacía si se usa selector).
        by: Identificador de quien decide (default: ``"api"``).
        decided_at: Timestamp inyectado por el llamador (R2/ADR 0017).
        query: Substring de título (selector, ver ``select_ids_by_predicate``).
        year_gte: Selector — año >= valor.
        year_lte: Selector — año <= valor.
        language: Selector — códigos de idioma a incluir.
        type_in: Selector — áreas de investigación a incluir.
        min_citations: Selector — mínimo de citantes.

    Returns:
        Dict con ``accepted_count``, ``ids`` (todos los ids afectados,
        ordenados) y ``selector_matched_count`` (cuántos vinieron del
        selector, 0 si no se usó).

    Raises:
        DataError: Si no hay ``ids`` ni selector, o algún id explícito no existe.
        StoreError: Si el store está bloqueado.
    """
    selector_active = _has_selector(
        query=query,
        year_gte=year_gte,
        year_lte=year_lte,
        language=language,
        type_in=type_in,
        exclude_type=exclude_type,
        min_citations=min_citations,
    )
    if not ids and not selector_active:
        raise DataError(
            "Debés especificar al menos un ID (--ids) o un criterio de "
            "selector (--query, --year-gte, --year-lte, --language, --type, "
            "--exclude-type, --min-citations)."
        )

    path = Path(store_path)
    updated_backend_close = None
    store = _open_writable(path, provider, legacy_provider)
    try:
        corpus = store.load()

        rows = corpus.to_arrow().to_pylist()

        resolved_ids: list[str] = []
        if ids:
            resolved_ids, missing = resolve_idents(rows, ids)
            if missing:
                raise DataError(
                    f"IDs no encontrados en el corpus: {missing}. "
                    "Verificá los ids con 'b2g read list' o 'b2g status'. "
                    "curate acepta id interno, DOI o source_id (igual que 'read show')."
                )

        selector_ids: list[str] = []
        if selector_active:
            selector_ids = select_ids_by_predicate(
                rows,
                query=query,
                year_gte=year_gte,
                year_lte=year_lte,
                language=language,
                type_in=type_in,
                exclude_type=exclude_type,
                min_citations=min_citations,
            )

        all_ids = sorted(set(resolved_ids) | set(selector_ids))

        updated = corpus.accept(all_ids, by=by, decided_at=decided_at)
        updated_backend_close = getattr(updated._backend, "close", None)
        store.persist(updated)
    finally:
        if updated_backend_close is not None:
            updated_backend_close()
        store.close()

    return {
        "accepted_count": len(all_ids),
        "ids": all_ids,
        "selector_matched_count": len(selector_ids),
    }


def reject_papers(
    store_path: str | Path,
    ids: list[str],
    *,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
    by: str = "api",
    decided_at: datetime | None = None,
    query: str | None = None,
    year_gte: int | None = None,
    year_lte: int | None = None,
    language: list[str] | None = None,
    type_in: list[str] | None = None,
    exclude_type: list[str] | None = None,
    min_citations: int | None = None,
) -> dict[str, Any]:
    """Marca los papers dados como ``rejected`` y persiste.

    El conjunto afectado es la UNIÓN de ``ids`` explícitos (resueltos por id
    interno, DOI o source_id) y los ids que matchean el selector declarativo
    (``query``/``year_gte``/``year_lte``/``language``/``type_in``/
    ``min_citations`` — #308). Si no se especifica ningún criterio de
    selector, el comportamiento es idéntico al previo (solo ``ids``).

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        ids: Lista de ids a rechazar (puede ser vacía si se usa selector).
        by: Identificador de quien decide (default: ``"api"``).
        decided_at: Timestamp inyectado por el llamador (R2/ADR 0017).
        query: Substring de título (selector, ver ``select_ids_by_predicate``).
        year_gte: Selector — año >= valor.
        year_lte: Selector — año <= valor.
        language: Selector — códigos de idioma a incluir.
        type_in: Selector — áreas de investigación a incluir.
        min_citations: Selector — mínimo de citantes.

    Returns:
        Dict con ``rejected_count``, ``ids`` (todos los ids afectados,
        ordenados) y ``selector_matched_count`` (cuántos vinieron del
        selector, 0 si no se usó).

    Raises:
        DataError: Si no hay ``ids`` ni selector, o algún id explícito no existe.
        StoreError: Si el store está bloqueado.
    """
    selector_active = _has_selector(
        query=query,
        year_gte=year_gte,
        year_lte=year_lte,
        language=language,
        type_in=type_in,
        exclude_type=exclude_type,
        min_citations=min_citations,
    )
    if not ids and not selector_active:
        raise DataError(
            "Debés especificar al menos un ID (--ids) o un criterio de "
            "selector (--query, --year-gte, --year-lte, --language, --type, "
            "--exclude-type, --min-citations)."
        )

    path = Path(store_path)
    updated_backend_close = None
    store = _open_writable(path, provider, legacy_provider)
    try:
        corpus = store.load()

        rows = corpus.to_arrow().to_pylist()

        resolved_ids: list[str] = []
        if ids:
            resolved_ids, missing = resolve_idents(rows, ids)
            if missing:
                raise DataError(
                    f"IDs no encontrados en el corpus: {missing}. "
                    "Verificá los ids con 'b2g read list' o 'b2g status'. "
                    "curate acepta id interno, DOI o source_id (igual que 'read show')."
                )

        selector_ids: list[str] = []
        if selector_active:
            selector_ids = select_ids_by_predicate(
                rows,
                query=query,
                year_gte=year_gte,
                year_lte=year_lte,
                language=language,
                type_in=type_in,
                exclude_type=exclude_type,
                min_citations=min_citations,
            )

        all_ids = sorted(set(resolved_ids) | set(selector_ids))

        updated = corpus.reject(all_ids, by=by, decided_at=decided_at)
        updated_backend_close = getattr(updated._backend, "close", None)
        store.persist(updated)
    finally:
        if updated_backend_close is not None:
            updated_backend_close()
        store.close()

    return {
        "rejected_count": len(all_ids),
        "ids": all_ids,
        "selector_matched_count": len(selector_ids),
    }


def tag_papers(
    store_path: str | Path,
    ids: list[str],
    *,
    tags: list[str],
    remove: bool = False,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
    by: str = "api",
    tagged_at: datetime | None = None,
    query: str | None = None,
    year_gte: int | None = None,
    year_lte: int | None = None,
    language: list[str] | None = None,
    type_in: list[str] | None = None,
    exclude_type: list[str] | None = None,
    min_citations: int | None = None,
) -> dict[str, Any]:
    """Agrega (o quita, con ``remove``) etiquetas a papers (ADR 0069 D1).

    Mismo direccionamiento que ``accept_papers``: la UNIÓN de ``ids``
    explícitos (id interno, DOI o source_id) y lo que matchea el selector.
    Las etiquetas son ortogonales a la decisión: no cambian el
    ``curation_status`` ni transicionan el CycleState.  Idempotente.

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        ids: Ids a etiquetar (puede ser vacía si se usa selector).
        tags: Etiquetas (se normalizan: minúsculas, sin espacios extremos).
        remove: ``True`` = quitar las etiquetas en vez de agregarlas.
        by: Quién etiqueta.
        tagged_at: Timestamp inyectado por el llamador (R2/ADR 0017).
        query, year_gte, year_lte, language, type_in, exclude_type,
            min_citations: Selector (ver ``select_ids_by_predicate``).

    Returns:
        Dict con ``tags``, ``ids`` (afectados, ordenados), ``papers_count``,
        ``changed_count`` (pares id-etiqueta agregados o quitados),
        ``selector_matched_count`` y ``action`` (``"add"``/``"remove"``).

    Raises:
        DataError: Sin etiquetas válidas, sin ``ids`` ni selector, o algún id
            explícito inexistente.
        StoreError: Si el store está bloqueado.
    """
    from bib2graph.tags import normalize_tags

    try:
        norm_tags = normalize_tags(tags)
    except ValueError as exc:
        raise DataError(f"Etiqueta inválida: {exc}") from exc
    if not norm_tags:
        raise DataError("Debés especificar al menos una etiqueta (--tag).")

    selector_active = _has_selector(
        query=query,
        year_gte=year_gte,
        year_lte=year_lte,
        language=language,
        type_in=type_in,
        exclude_type=exclude_type,
        min_citations=min_citations,
    )
    if not ids and not selector_active:
        raise DataError(
            "Debés especificar al menos un ID (--ids) o un criterio de "
            "selector (--query, --year-gte, --year-lte, --language, --type, "
            "--exclude-type, --min-citations)."
        )

    store = _open_writable(Path(store_path), provider, legacy_provider)
    try:
        rows = store.load().to_arrow().to_pylist()
        resolved_ids: list[str] = []
        if ids:
            resolved_ids, missing = resolve_idents(rows, ids)
            if missing:
                raise DataError(
                    f"IDs no encontrados en el corpus: {missing}. "
                    "Verificá los ids con 'b2g read list' o 'b2g status'. "
                    "curate acepta id interno, DOI o source_id (igual que 'read show')."
                )
        selector_ids: list[str] = []
        if selector_active:
            selector_ids = select_ids_by_predicate(
                rows,
                query=query,
                year_gte=year_gte,
                year_lte=year_lte,
                language=language,
                type_in=type_in,
                exclude_type=exclude_type,
                min_citations=min_citations,
            )
        all_ids = sorted(set(resolved_ids) | set(selector_ids))
        if remove:
            changed = store.backend.remove_tags(all_ids, norm_tags)
        else:
            changed = store.backend.add_tags(
                all_ids,
                norm_tags,
                by=by,
                tagged_at=tagged_at.isoformat() if tagged_at is not None else None,
            )
    finally:
        store.close()

    return {
        "action": "remove" if remove else "add",
        "tags": norm_tags,
        "ids": all_ids,
        "papers_count": len(all_ids),
        "changed_count": changed,
        "selector_matched_count": len(selector_ids),
    }


_VALID_DECISIONS_STRICT = frozenset({"accepted", "rejected"})


def curate_paper(
    store_path: str | Path,
    paper_id: str,
    *,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
    decision: str,
    by: str = "api",
    decided_at: datetime | None = None,
) -> dict[str, Any]:
    """Aplica una decisión de curación a un paper individual.

    Wrapper de ``accept_papers``/``reject_papers`` para el endpoint de la API
    que opera paper-a-paper.

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        paper_id: Id del paper a curar.
        decision: ``"accepted"`` o ``"rejected"`` (otra cosa → ``DataError``).
        by: Identificador de quien decide (default: ``"api"``).
        decided_at: Timestamp inyectado por el llamador (R2/ADR 0017).

    Returns:
        Dict con los campos del resultado (``accepted_count``/``rejected_count`` + ``ids``).

    Raises:
        DataError: Si ``decision`` es inválida o el id no existe.
        StoreError: Si el store está bloqueado.
    """
    if decision not in _VALID_DECISIONS_STRICT:
        valid = ", ".join(sorted(_VALID_DECISIONS_STRICT))
        raise DataError(f"Decisión '{decision}' inválida. Valores válidos: {valid}.")

    if decision == "accepted":
        return accept_papers(
            store_path,
            [paper_id],
            by=by,
            decided_at=decided_at,
            provider=provider,
            legacy_provider=legacy_provider,
        )
    return reject_papers(
        store_path,
        [paper_id],
        by=by,
        decided_at=decided_at,
        provider=provider,
        legacy_provider=legacy_provider,
    )
