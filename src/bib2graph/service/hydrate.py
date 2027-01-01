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

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from bib2graph.constants import Col, Provider, normalize_doi

__all__ = [
    "HYDRATE_BATCH",
    "HYDRATE_FIELDS",
    "estimate_requests",
    "hydrate_on_store",
    "parse_fields",
]

#: Ids por request al traer works (``openalex_id:…`` / ``doi:…``).
HYDRATE_BATCH = 100

#: Prefijo de ``store_meta`` con los ids ya intentados por una corrida cortada
#: por ``--budget`` (ADR 0076): la siguiente los deja para el final.
HYDRATE_RESUME_META = "hydrate_attempted"

#: Campo de ``--missing`` → (columna que decide si falta, columnas que se escriben).
#: Un grupo se escribe entero desde OpenAlex cuando su columna testigo está vacía,
#: para no mezclar autores de dos fuentes en la misma fila.
HYDRATE_FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "abstract": (Col.ABSTRACT, (Col.ABSTRACT,)),
    "references": (Col.REFERENCES_ID, (Col.REFERENCES_ID,)),
    # Testigo ``authors_id`` (ADR 0076): un paper de un .bib trae nombres
    # (``authors_raw``) pero no ids, y sin ids no hay red de coautoría. El grupo
    # se reemplaza entero por el de OpenAlex (nombres alineados con los ids).
    "authors": (
        Col.AUTHORS_ID,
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


def estimate_requests(n_by_source_id: int, n_by_doi: int) -> int:
    """Requests a OpenAlex para traer esos papers (lotes de ``HYDRATE_BATCH``)."""
    return -(-n_by_source_id // HYDRATE_BATCH) + -(-n_by_doi // HYDRATE_BATCH)


def _resume_key(store: Any) -> str:
    provider = getattr(store, "provider", None)
    lane = getattr(provider, "value", provider) or "openalex"
    return f"{HYDRATE_RESUME_META}:{lane}"


def _load_attempted(store: Any, fields: list[str]) -> set[str]:
    meta_get = getattr(getattr(store, "backend", None), "meta_get", None)
    raw = meta_get(_resume_key(store)) if meta_get is not None else None
    if not raw:
        return set()
    try:
        state = json.loads(raw)
    except ValueError:
        return set()
    if not isinstance(state, dict) or state.get("fields") != sorted(fields):
        return set()
    return {str(x) for x in state.get("ids") or []}


def _save_attempted(store: Any, fields: list[str], ids: set[str] | None) -> None:
    meta_set = getattr(getattr(store, "backend", None), "meta_set", None)
    if meta_set is None:
        return
    value = json.dumps({"fields": sorted(fields), "ids": sorted(ids)}) if ids else ""
    meta_set(_resume_key(store), value)


def hydrate_on_store(
    store: Any,
    *,
    fields: list[str],
    scope: str = "active",
    only_ids: set[str] | None = None,
    email: str | None = None,
    transport: Any = None,
    dry_run: bool = False,
    budget: int | None = None,
    on_estimate: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Completa los ``fields`` vacíos de las filas del ``scope`` y persiste.

    Args:
        store: ``DuckDBStore`` abierto (no se cierra aquí).
        fields: Campos de ``HYDRATE_FIELDS`` a completar.
        scope: Vocab interno de ``Corpus.scoped`` (``active``/``all``/…).
        only_ids: Restringe a estos ids (lo usa ``seed --from-bib --resolve``).
        email: Polite pool de OpenAlex.
        transport: ``httpx.MockTransport`` en tests.
        dry_run: Solo cuenta lo que falta; sin red ni escritura.
        budget: Tope de requests a OpenAlex (``--budget``, ADR 0076). Se piden
            solo los papers que entran en ese tope; el resto queda para la
            próxima corrida, que deja al final los ya intentados. ``None`` =
            sin tope.
        on_estimate: Callback con la estimación (``requests_estimated``,
            ``requests_planned``, ``requested``) ANTES de tocar la red.

    Returns:
        Dict con ``fields``, ``scope``, ``papers_in_scope``, ``candidates``
        (filas con algún campo vacío), ``without_identifier`` (sin
        ``source_id`` ni DOI: no se pueden buscar), ``requested``,
        ``not_found``, ``unavailable_upstream`` (encontradas, pero OpenAlex
        tampoco tiene algún campo pedido), ``hydrated`` (filas que ganaron algo),
        ``source_id_filled``, ``filled`` (``{campo: n}``), ``missing_before``,
        ``missing_after``, ``dry_run``, ``requests_estimated`` (requests para
        traer todo lo buscable), ``budget``, ``requests_planned`` (las que se
        hacen con el tope), ``deferred`` (papers que quedan para otra
        corrida por el tope) y ``budget_stopped``.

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
    requests_estimated = estimate_requests(len(by_sid), len(by_doi))
    searchable = len(by_sid) + len(by_doi)
    deferred = 0
    if budget is not None and requests_estimated > budget:
        # ADR 0076: lo ya intentado por una corrida cortada va al final, para
        # que el tope avance sobre papers nuevos (sort estable).
        attempted = _load_attempted(store, fields)
        by_sid.sort(key=lambda r: r[Col.ID] in attempted)
        by_doi.sort(key=lambda r: r[Col.ID] in attempted)
        room = budget * HYDRATE_BATCH
        by_sid = by_sid[:room]
        room_doi = max(0, budget - estimate_requests(len(by_sid), 0)) * HYDRATE_BATCH
        by_doi = by_doi[:room_doi]
        deferred = searchable - len(by_sid) - len(by_doi)
    requests_planned = estimate_requests(len(by_sid), len(by_doi))
    if on_estimate is not None:
        on_estimate(
            {
                "requests_estimated": requests_estimated,
                "requests_planned": requests_planned,
                "requested": len(by_sid) + len(by_doi),
                "deferred": deferred,
                "budget": budget,
            }
        )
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
        "requests_estimated": requests_estimated,
        "budget": budget,
        "requests_planned": requests_planned,
        "deferred": deferred,
        "budget_stopped": bool(deferred),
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
    for row in [*by_sid, *by_doi]:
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
                # Solo las filas a las que se les pobló source_id aquí.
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

    if budget is not None:
        # ADR 0076: recordar lo intentado mientras quede algo diferido; una
        # corrida que no difiere nada limpia la marca.
        tried = {r[Col.ID] for r in by_sid} | {r[Col.ID] for r in by_doi}
        _save_attempted(
            store,
            fields,
            (_load_attempted(store, fields) | tried) if deferred else None,
        )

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
