"""cli.commands._seed_lists — Sembrar desde listas y rosters (ADR 0068).

- ``resolve_reference_list``: resuelve las entradas de ``seed --from-list`` a
  ids de OpenAlex. DOI y arXiv (DOI ``10.48550/arxiv.<id>``) en lote; id de
  OpenAlex tal cual; cita libre por título (``title.search``) con el puntaje
  determinista de ``sources.reflist.score_candidate``. Lo que no llega al
  umbral queda **no resuelto** con su mejor candidato: nunca se inventa.
- ``compile_author_roster``: ids ``A…`` del roster, ORCID → ``A…`` en lote, y
  para los nombres sin id, candidatos (ORCID, afiliación, obras) para que el
  usuario confirme. Un nombre nunca se convierte en id solo.
- ``anchored_query``: filtro nativo de ``--authors``/``--institution``.

El comando Click vive en ``seed.py``; aquí solo hay lógica testeable.
"""

from __future__ import annotations

from typing import Any

from bib2graph.cli._envelope import emit_human
from bib2graph.cli._errors import DataError, UsageError
from bib2graph.sources.reflist import (
    RefEntry,
    arxiv_doi,
    load_reference_list,
    score_candidate,
)
from bib2graph.sources.roster import (
    RosterEntry,
    authors_filter,
    institution_filter,
    load_author_roster,
    parse_institutions,
)

__all__ = [
    "anchored_query",
    "compile_author_roster",
    "load_list_or_fail",
    "render_authors_human",
    "render_list_human",
    "resolve_reference_list",
]

_SHOWN_CANDIDATES = 5


def load_list_or_fail(path: str) -> list[RefEntry]:
    """``load_reference_list`` con errores de archivo/formato → ``DataError``."""
    try:
        return load_reference_list(path)
    except (ValueError, FileNotFoundError) as exc:
        raise DataError(str(exc)) from exc


def _short(url: str | None) -> str | None:
    return url.rsplit("/", 1)[-1] if url else None


def _entry_echo(entry: RefEntry) -> dict[str, Any]:
    return {"line": entry.line, "input": entry.raw, "kind": entry.kind}


def _candidate_echo(work: dict[str, Any], confidence: float) -> dict[str, Any]:
    return {
        "openalex_id": _short(work.get("id")),
        "title": work.get("display_name") or work.get("title"),
        "year": work.get("publication_year"),
        "confidence": confidence,
    }


def _match_citation(
    entry: RefEntry, source: Any, min_confidence: float
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """``(resuelto, None)`` o ``(None, no_resuelto)`` para una cita libre."""
    assert entry.title is not None
    works = source.search_titles(entry.title)
    scored = sorted(
        (
            (score_candidate(entry, w), int(w.get("cited_by_count") or 0), w)
            for w in works
            if w.get("id")
        ),
        key=lambda t: (-t[0], -t[1], str(t[2].get("id"))),
    )
    if not scored:
        return None, {
            **_entry_echo(entry),
            "reason": "sin candidatos en OpenAlex para el título",
            "parsed": {
                "title": entry.title,
                "year": entry.year,
                "author": entry.author,
            },
            "best_candidate": None,
        }
    best_score, _, best = scored[0]
    if best_score < min_confidence:
        return None, {
            **_entry_echo(entry),
            "reason": (
                f"confianza {best_score:.2f} por debajo del umbral {min_confidence:.2f}"
            ),
            "parsed": {
                "title": entry.title,
                "year": entry.year,
                "author": entry.author,
            },
            "best_candidate": _candidate_echo(best, best_score),
        }
    alternatives = [
        _short(w.get("id")) for s, _, w in scored[1:] if s >= min_confidence
    ]
    return {
        **_entry_echo(entry),
        "method": "title",
        "openalex_id": _short(best.get("id")),
        "confidence": best_score,
        "matched_title": best.get("display_name"),
        "matched_year": best.get("publication_year"),
        "alternatives": alternatives,
    }, None


def resolve_reference_list(
    entries: list[RefEntry], source: Any, *, min_confidence: float
) -> dict[str, list[dict[str, Any]]]:
    """Resuelve cada entrada a un id de OpenAlex (o la reporta como no resuelta).

    Orden por entrada: DOI → id de OpenAlex → arXiv → título. Si un
    identificador no aparece en OpenAlex y la entrada trae título, se intenta
    por título antes de darla por no resuelta.

    Returns:
        ``{"resolved": [...], "unresolved": [...]}``, cada ítem con ``line``,
        ``input`` y ``kind``; los resueltos suman ``method``, ``openalex_id`` y
        ``confidence`` (1.0 para identificadores exactos); los no resueltos,
        ``reason`` y ``best_candidate`` (o ``None``).
    """
    wanted: dict[int, str] = {}
    for i, e in enumerate(entries):
        if e.doi:
            wanted[i] = e.doi
        elif e.arxiv and not e.openalex_id:
            wanted[i] = arxiv_doi(e.arxiv)
    doi_map: dict[str, str] = (
        source.fetch_dois_to_openalex_ids(list(dict.fromkeys(wanted.values())))
        if wanted
        else {}
    )

    resolved: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for i, e in enumerate(entries):
        if e.openalex_id and i not in wanted:
            resolved.append(
                {
                    **_entry_echo(e),
                    "method": "openalex_id",
                    "openalex_id": e.openalex_id,
                    "confidence": 1.0,
                }
            )
            continue
        if i in wanted:
            hit = doi_map.get(wanted[i])
            if hit:
                resolved.append(
                    {
                        **_entry_echo(e),
                        "method": "doi" if e.doi else "arxiv",
                        "openalex_id": hit,
                        "confidence": 1.0,
                    }
                )
                continue
            if e.openalex_id:
                resolved.append(
                    {
                        **_entry_echo(e),
                        "method": "openalex_id",
                        "openalex_id": e.openalex_id,
                        "confidence": 1.0,
                    }
                )
                continue
        if e.title:
            ok, miss = _match_citation(e, source, min_confidence)
            if ok is not None:
                if i in wanted:
                    ok["note"] = f"{wanted[i]} no está en OpenAlex; resuelto por título"
                resolved.append(ok)
            else:
                assert miss is not None
                if i in wanted:
                    miss["reason"] = (
                        f"{wanted[i]} no está en OpenAlex y " + miss["reason"]
                    )
                unresolved.append(miss)
            continue
        reason = (
            f"{wanted[i]} no está en OpenAlex"
            if i in wanted
            else "no se reconoció DOI, arXiv, id de OpenAlex ni título"
        )
        unresolved.append({**_entry_echo(e), "reason": reason, "best_candidate": None})
    mark_duplicates(resolved)
    return {"resolved": resolved, "unresolved": unresolved}


def mark_duplicates(resolved: list[dict[str, Any]]) -> int:
    """Marca ``duplicate_of_line`` en las entradas que resuelven a un id ya visto.

    Dos líneas de la lista pueden ser el mismo trabajo (la misma cita repetida,
    DOI y título del mismo paper): se siembra una sola vez, y se dice.

    Returns:
        Cuántas entradas repiten un id anterior.
    """
    first: dict[str, int] = {}
    dup = 0
    for r in sorted(resolved, key=lambda x: int(x["line"])):
        oa = r["openalex_id"]
        if oa in first:
            r["duplicate_of_line"] = first[oa]
            dup += 1
        else:
            first[oa] = int(r["line"])
    return dup


def parsed_only(entries: list[RefEntry]) -> list[dict[str, Any]]:
    """Lo que se extrajo de cada entrada sin red (``--preview --offline``)."""
    return [
        {
            **_entry_echo(e),
            "doi": e.doi,
            "arxiv": e.arxiv,
            "openalex_id": e.openalex_id,
            "title": e.title,
            "year": e.year,
            "author": e.author,
        }
        for e in entries
    ]


def _author_candidate(author: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": _short(author.get("id")),
        "display_name": author.get("display_name"),
        "orcid": _short(author.get("orcid")),
        "works_count": author.get("works_count"),
        "cited_by_count": author.get("cited_by_count"),
        "institutions": [
            i.get("display_name")
            for i in author.get("last_known_institutions") or []
            if i.get("display_name")
        ],
    }


def compile_author_roster(
    entries: list[RosterEntry], source: Any | None
) -> dict[str, Any]:
    """Ids de autor del roster + pendientes con candidatos para confirmar.

    ``source=None`` (``--offline``) usa solo los ids ``A…`` explícitos; ORCID
    y nombres quedan pendientes sin candidatos.

    Returns:
        ``{"ids": [...], "from_roster": n, "by_orcid": n, "ids_by_orcid": n,
        "split_profiles": [...], "pending": [...]}``; ``from_roster`` y
        ``by_orcid`` cuentan **autores** (filas); ``ids_by_orcid`` cuenta los
        ids que aportan los ORCID (uno partido suma varios), así que
        ``len(ids) == len(set(ids del roster)) + ids_by_orcid``; ``split_profiles`` lista los ORCID que
        OpenAlex tiene partidos en varios perfiles (se siembran todos, del de
        más obras al de menos);
        cada pendiente trae ``line``, ``name``, ``orcid``, ``reason`` y
        ``candidates`` (``id``, ``display_name``, ``orcid``, ``works_count``,
        ``cited_by_count``, ``institutions``).
    """
    ids: list[str] = [e.openalex_id for e in entries if e.openalex_id]
    orcids = [e.orcid for e in entries if e.orcid and not e.openalex_id]
    orcid_map: dict[str, list[str]] = (
        source.authors_by_orcid(orcids) if (source is not None and orcids) else {}
    )
    by_orcid = 0
    split: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for e in entries:
        if e.openalex_id:
            continue
        if e.orcid and orcid_map.get(e.orcid):
            profiles = orcid_map[e.orcid]
            # ADR 0076: un ORCID partido en varios perfiles siembra TODOS.
            ids.extend(profiles)
            by_orcid += 1
            if len(profiles) > 1:
                split.append(
                    {"line": e.line, "name": e.name, "orcid": e.orcid, "ids": profiles}
                )
            continue
        reason = (
            f"ORCID {e.orcid} sin perfil en OpenAlex"
            if e.orcid and source is not None
            else "sin id de OpenAlex: confirma uno de los candidatos y escríbelo en el roster"
        )
        candidates: list[dict[str, Any]] = []
        if source is not None and e.name:
            candidates = [
                _author_candidate(a)
                for a in source.search_authors(e.name, per_page=_SHOWN_CANDIDATES)
            ]
        pending.append(
            {
                "line": e.line,
                "name": e.name,
                "orcid": e.orcid,
                "reason": reason,
                "candidates": candidates,
            }
        )
    unique_ids = list(dict.fromkeys(ids))
    roster_ids = {e.openalex_id for e in entries if e.openalex_id}
    return {
        "ids": unique_ids,
        "from_roster": sum(1 for e in entries if e.openalex_id),
        "by_orcid": by_orcid,
        # Ids (no autores) que aportan los ORCID: un ORCID partido suma varios.
        "ids_by_orcid": sum(1 for i in unique_ids if i not in roster_ids),
        "split_profiles": split,
        "pending": pending,
    }


def anchored_query(
    authors_path: str | None,
    institutions: tuple[str, ...],
    source: Any | None,
) -> tuple[str | None, dict[str, Any] | None]:
    """Filtro nativo de ``--authors``/``--institution`` y el bloque ``authors``.

    Devuelve ``(None, bloque)`` si el roster no dejó ningún id (todo pendiente)
    y no hay institución: no hay nada que sembrar todavía.

    Raises:
        DataError: Roster inexistente o sin columnas reconocidas.
        UsageError: ``--institution`` inválido o más de 100 valores.
    """
    clauses: list[str] = []
    block: dict[str, Any] | None = None
    if authors_path is not None:
        try:
            roster = load_author_roster(authors_path)
        except (ValueError, FileNotFoundError) as exc:
            raise DataError(str(exc)) from exc
        block = compile_author_roster(roster, source)
        if block["ids"]:
            try:
                clauses.append(authors_filter(block["ids"]))
            except ValueError as exc:
                raise UsageError(str(exc)) from exc
    if institutions:
        try:
            clauses.append(institution_filter(list(institutions)))
            kind, parsed = parse_institutions(list(institutions))
        except ValueError as exc:
            raise UsageError(str(exc)) from exc
        _check_institutions_exist(source, kind, parsed)
    if authors_path is not None and block is not None and not block["ids"]:
        return None, block
    return ",".join(clauses), block


def _check_institutions_exist(source: Any | None, kind: str, values: list[str]) -> None:
    """Falla si alguna institución no existe en OpenAlex (ADR 0076).

    Sin esto, un ROR mal escrito daba un universo de 0 sin explicación.
    ``source=None`` (``--offline``) no verifica.

    Raises:
        DataError: Con la lista de valores que OpenAlex no conoce.
    """
    if source is None or not hasattr(source, "institutions_found"):
        return
    found = source.institutions_found(kind, values)
    norm = [v.lower() if kind == "ror" else v.upper() for v in values]
    missing = [v for v, n in zip(values, norm, strict=True) if n not in found]
    if missing:
        shown = ", ".join(m.removeprefix("https://ror.org/") for m in missing)
        raise DataError(
            f"--institution: OpenAlex no conoce {shown}. Verifica el ROR en "
            "https://ror.org (o usa el id I… de OpenAlex); sin esto la siembra "
            "daría 0 papers."
        )


def authors_warnings(block: dict[str, Any] | None) -> list[str]:
    """Avisos del roster: ORCID con perfiles partidos y autores pendientes."""
    if not block:
        return []
    out: list[str] = []
    for sp in block.get("split_profiles") or []:
        out.append(
            f"ORCID {sp['orcid']} (L{sp['line']}) tiene {len(sp['ids'])} perfiles en "
            f"OpenAlex ({', '.join(sp['ids'])}): se siembran todos. Si alguno no es "
            "de esa persona, escribe en el roster solo el id correcto."
        )
    if not block["pending"]:
        return out
    names = ", ".join(str(p["name"] or p["orcid"]) for p in block["pending"][:5])
    more = len(block["pending"]) - 5
    out.append(
        f"{len(block['pending'])} autor(es) del roster sin id de OpenAlex no se "
        f"sembraron ({names}{f' y {more} más' if more > 0 else ''}). Revisa "
        "`data.authors.pending[].candidates` (ORCID, afiliación, obras), escribe el "
        "id correcto en la columna openalex_id del roster y vuelve a sembrar."
    )
    return out


def list_warnings(data: dict[str, Any]) -> list[str]:
    """Aviso de referencias no resueltas y de coincidencias ambiguas."""
    out: list[str] = []
    unresolved = data.get("unresolved") or []
    if unresolved:
        lines = ", ".join(str(u["line"]) for u in unresolved[:10])
        out.append(
            f"{len(unresolved)} referencia(s) de la lista no se resolvieron "
            f"(líneas {lines}{'…' if len(unresolved) > 10 else ''}); no se sembraron. "
            "Cada una trae su motivo y, si lo hay, el mejor candidato en "
            "`data.unresolved`. Agrégales DOI o id de OpenAlex, o baja "
            "--min-confidence si el candidato es el correcto."
        )
    dups = [r for r in data.get("resolved") or [] if r.get("duplicate_of_line")]
    if dups:
        pairs = ", ".join(f"L{r['line']}=L{r['duplicate_of_line']}" for r in dups[:10])
        out.append(
            f"{len(dups)} línea(s) de la lista son el mismo trabajo que otra "
            f"({pairs}{'…' if len(dups) > 10 else ''}): se siembra una sola vez."
        )
    ambiguous = [r for r in data.get("resolved") or [] if r.get("alternatives")]
    if ambiguous:
        out.append(
            f"{len(ambiguous)} cita(s) tenían más de un candidato sobre el umbral "
            "(p. ej. preprint y versión publicada); se eligió el de mayor confianza "
            "y citas. Revisa `alternatives` en `data.resolved`."
        )
    return out


def render_list_human(data: dict[str, Any]) -> None:
    """Resumen humano de la resolución de la lista (con o sin siembra)."""
    summary = data["list"]
    dups = sum(1 for r in data.get("resolved") or [] if r.get("duplicate_of_line"))
    distinct = f" ({summary['resolved'] - dups} distintas)" if dups else ""
    emit_human(
        f"Lista: {summary['entries']} referencias → {summary['resolved']} resueltas"
        f"{distinct}, {summary['unresolved']} sin resolver (umbral "
        f"{summary['min_confidence']:.2f})."
    )
    if summary.get("by_method"):
        emit_human(
            "  por vía: "
            + ", ".join(f"{k} {v}" for k, v in sorted(summary["by_method"].items()))
        )
    for r in data.get("resolved") or []:
        if r["method"] == "title":
            emit_human(
                f"  L{r['line']:<4} {r['openalex_id']:<12} confianza "
                f"{r['confidence']:.2f}  {str(r.get('matched_title'))[:70]}"
            )
    for r in data.get("resolved") or []:
        if r.get("duplicate_of_line"):
            emit_human(
                f"  L{r['line']:<4} {r['openalex_id']:<12} repetida: es la misma que "
                f"L{r['duplicate_of_line']} (se siembra una vez)"
            )
    for u in data.get("unresolved") or []:
        emit_human(f"  L{u['line']:<4} NO RESUELTA: {u['reason']}")
        emit_human(f"        {u['input'][:90]}")
        best = u.get("best_candidate")
        if best:
            emit_human(
                f"        mejor candidato {best['openalex_id']} ({best['year']}, "
                f"confianza {best['confidence']:.2f}): {str(best['title'])[:70]}"
            )


def render_authors_human(block: dict[str, Any] | None) -> None:
    """Ids compilados y candidatos de los autores pendientes."""
    if not block:
        return
    n_ids = len(block["ids"])
    ids_orcid = block.get("ids_by_orcid", 0)
    emit_human(
        f"Autores: {n_ids} id(s) para sembrar ({n_ids - ids_orcid} id(s) escrito(s) "
        f"en el roster + {ids_orcid} id(s) de {block['by_orcid']} ORCID); "
        f"{len(block['pending'])} autor(es) pendiente(s)."
    )
    for sp in block.get("split_profiles") or []:
        emit_human(
            f"  L{sp['line']:<4} ORCID {sp['orcid']} partido en OpenAlex: "
            + ", ".join(sp["ids"])
        )
    for p in block["pending"]:
        emit_human(f"  L{p['line']:<4} {p['name'] or p['orcid']}: {p['reason']}")
        for c in p["candidates"]:
            inst = "; ".join(c["institutions"][:2]) or "-"
            emit_human(
                f"        {c['id']:<13} {str(c['display_name'])[:32]:<32} "
                f"ORCID {c['orcid'] or '-':<19} obras {c['works_count'] or 0:<5} {inst}"
            )
