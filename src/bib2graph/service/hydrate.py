"""service.hydrate — Completar campos faltantes con el registro completo (ADR 0068).

Papers que entraron sin abstract, referencias o autores (sembrados desde un
``.bib``, placeholders, registros pobres) se completan trayendo su registro de
OpenAlex: por ``source_id`` si lo tienen, por DOI si no (y entonces también se
puebla ``source_id``). Solo se **rellena lo vacío**: nunca se pisa un valor
presente, ni el ``id``, la curación, ``is_seed`` o el DOI.

Capa neutral (ADR 0028): sin ``print``, ``sys.exit`` ni Click. El ciclo de vida
del store es del llamador (``hydrate_on_store`` recibe el store abierto).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from bib2graph.constants import Col, Provider, normalize_doi

__all__ = ["HYDRATE_FIELDS", "hydrate_on_store", "parse_fields"]

#: Campo de ``--missing`` → (columna que decide si falta, columnas que se escriben).
#: Un grupo se escribe entero desde OpenAlex cuando su columna testigo está vacía,
#: para no mezclar autores de dos fuentes en la misma fila.
HYDRATE_FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "abstract": (Col.ABSTRACT, (Col.ABSTRACT,)),
    "references": (Col.REFERENCES_ID, (Col.REFERENCES_ID,)),
    "authors": (
        Col.AUTHORS_RAW,
        (Col.AUTHORS_RAW, Col.AUTHORS_ID, Col.AUTHORS_AFFILIATIONS),
    ),
    "institutions": (
        Col.INSTITUTIONS_ID,
        (Col.INSTITUTIONS_RAW, Col.INSTITUTIONS_ID),
    ),
    "keywords": (Col.KEYWORDS_RAW, (Col.KEYWORDS_RAW, Col.KEYWORDS_ID)),
    "language": (Col.LANGUAGE, (Col.LANGUAGE,)),
    "venue": (Col.SOURCE, (Col.SOURCE,)),
    "year": (Col.YEAR, (Col.YEAR,)),
    # ADR 0072: completa los stores migrados a v5 (columnas nuevas en NULL).
    "type": (Col.WORK_TYPE, (Col.WORK_TYPE,)),
    "cited_by_count": (Col.CITED_BY_COUNT, (Col.CITED_BY_COUNT,)),
}


def parse_fields(raw: str | None) -> list[str]:
    """``"abstract,references"`` → ``["abstract", "references"]``; ``None`` = todos.

    Raises:
        ValueError: Si algún campo no es de ``HYDRATE_FIELDS``.
    """
    if raw is None or not raw.strip():
        return list(HYDRATE_FIELDS)
    fields = list(dict.fromkeys(p.strip().lower() for p in raw.split(",") if p.strip()))
    unknown = [f for f in fields if f not in HYDRATE_FIELDS]
    if unknown:
        raise ValueError(
            f"--missing: campo(s) desconocido(s) {', '.join(unknown)}. "
            f"Válidos: {', '.join(HYDRATE_FIELDS)}."
        )
    return fields


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == []


def _missing(row: dict[str, Any], fields: list[str]) -> list[str]:
    return [f for f in fields if _empty(row.get(HYDRATE_FIELDS[f][0]))]


def _counts(rows: list[dict[str, Any]], fields: list[str]) -> dict[str, int]:
    return {f: sum(1 for r in rows if f in _missing(r, [f])) for f in fields}


def hydrate_on_store(
    store: Any,
    *,
    fields: list[str],
    scope: str = "active",
    only_ids: set[str] | None = None,
    email: str | None = None,
    transport: Any = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Completa los ``fields`` vacíos de las filas del ``scope`` y persiste.

    Args:
        store: ``DuckDBStore`` abierto (no se cierra acá).
        fields: Campos de ``HYDRATE_FIELDS`` a completar.
        scope: Vocab interno de ``Corpus.scoped`` (``active``/``all``/…).
        only_ids: Restringe a estos ids (lo usa ``seed --from-bib --resolve``).
        email: Polite pool de OpenAlex.
        transport: ``httpx.MockTransport`` en tests.
        dry_run: Solo cuenta lo que falta; sin red ni escritura.

    Returns:
        Dict con ``fields``, ``scope``, ``papers_in_scope``, ``candidates``
        (filas con algún campo vacío), ``without_identifier`` (sin
        ``source_id`` ni DOI: no se pueden buscar), ``requested``,
        ``not_found``, ``unavailable_upstream`` (encontradas, pero OpenAlex
        tampoco tiene algún campo pedido), ``hydrated`` (filas que ganaron algo),
        ``source_id_filled``, ``filled`` (``{campo: n}``), ``missing_before``,
        ``missing_after`` y ``dry_run``.

    Raises:
        NetworkError: Si falla la red contra OpenAlex (desde la ``Source``).
    """
    import pyarrow as pa
    import pyarrow.compute as pc

    from bib2graph.corpus import Corpus
    from bib2graph.schemas import CORPUS_SCHEMA, ProvenanceEvent
    from bib2graph.sources.openalex import OpenAlexSource, _oa_id_short

    corpus = store.load()
    in_scope = set(corpus.scoped(scope).to_arrow().column(Col.ID).to_pylist())
    if only_ids is not None:
        in_scope &= only_ids
    rows: list[dict[str, Any]] = corpus.to_arrow().to_pylist()
    scoped_rows = [r for r in rows if r[Col.ID] in in_scope]
    targets = [r for r in scoped_rows if _missing(r, fields)]
    by_sid = [r for r in targets if r.get(Col.SOURCE_ID)]
    by_doi = [
        r for r in targets if not r.get(Col.SOURCE_ID) and normalize_doi(r.get(Col.DOI))
    ]
    without_id = len(targets) - len(by_sid) - len(by_doi)
    missing_before = _counts(scoped_rows, fields)
    result: dict[str, Any] = {
        "fields": fields,
        "scope": scope,
        "papers_in_scope": len(scoped_rows),
        "candidates": len(targets),
        "without_identifier": without_id,
        "requested": len(by_sid) + len(by_doi),
        "not_found": 0,
        "unavailable_upstream": 0,
        "hydrated": 0,
        "source_id_filled": 0,
        "filled": dict.fromkeys(fields, 0),
        "missing_before": missing_before,
        "missing_after": missing_before,
        "dry_run": dry_run,
    }
    if dry_run or not (by_sid or by_doi):
        return result

    source = OpenAlexSource(email=email, transport=transport)
    works = source.fetch_works_json(
        openalex_ids=[r[Col.SOURCE_ID] for r in by_sid],
        dois=[r[Col.DOI] for r in by_doi],
    )
    work_by_id: dict[str, dict[str, Any]] = {}
    work_by_doi: dict[str, dict[str, Any]] = {}
    for w in works:
        short = _oa_id_short(w.get("id"))
        if short:
            work_by_id[short] = w
        doi = normalize_doi(w.get("doi"))
        if doi:
            work_by_doi[doi] = w

    now = datetime.now(UTC).isoformat()
    filled = dict.fromkeys(fields, 0)
    hydrated = 0
    not_found = 0
    no_data = 0
    new_sids: list[str] = []
    for row in targets:
        sid = row.get(Col.SOURCE_ID)
        work = (
            work_by_id.get(sid)
            if sid
            else work_by_doi.get(normalize_doi(row.get(Col.DOI)) or "")
        )
        if work is None:
            if sid or normalize_doi(row.get(Col.DOI)):
                not_found += 1
            continue
        fresh = source.work_to_row(work, equation_id=None, fetched_at=now)
        gained: list[str] = []
        for field in _missing(row, fields):
            probe, cols = HYDRATE_FIELDS[field]
            if _empty(fresh.get(probe)):
                continue
            for col in cols:
                row[col] = fresh.get(col)
            filled[field] += 1
            gained.append(field)
        if not sid and fresh.get(Col.SOURCE_ID):
            row[Col.SOURCE_ID] = fresh[Col.SOURCE_ID]
            new_sids.append(row[Col.ID])
        if _missing(row, fields):
            no_data += 1  # OpenAlex tampoco tiene alguno de los campos pedidos
        if gained or row[Col.ID] in new_sids:
            hydrated += 1
            events = ProvenanceEvent.parse_list(row.get(Col.PROVENANCE))
            events.append(
                ProvenanceEvent(action="hydrated", source="openalex", fetched_at=now)
            )
            row[Col.PROVENANCE] = ProvenanceEvent.dump_list(events)

    if hydrated:
        table = pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)
        updated = Corpus.from_arrow(table)
        close = getattr(updated._backend, "close", None)
        try:
            store.persist_replace(updated)
            if new_sids:
                # Solo las filas a las que se les pobló source_id acá.
                store.register_external_ids(
                    Corpus.from_arrow(
                        table.filter(
                            pc.is_in(
                                table[Col.ID], value_set=pa.array(new_sids, pa.string())
                            )
                        )
                    ),
                    Provider.OPENALEX,
                )
        finally:
            if close is not None:
                close()

    after_rows = [r for r in rows if r[Col.ID] in in_scope]
    result.update(
        {
            "not_found": not_found,
            "unavailable_upstream": no_data,
            "hydrated": hydrated,
            "source_id_filled": len(new_sids),
            "filled": filled,
            "missing_after": _counts(after_rows, fields),
        }
    )
    return result
