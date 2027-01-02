"""openalex — ``OpenAlexSource``: siembra desde la API de OpenAlex.

Implementa el backbone de datos de la V1 (ADR 0007).  No depende de
``pyalex`` (registro-ia 0.1); toda la I/O usa ``httpx`` (núcleo).

Decisiones de implementación:
- Traducción PASSTHROUGH: envuelve la ecuación en
  ``title_and_abstract.search:(...)``.  Detecta y reporta límites (NEAR,
  comodines, tags WoS) sin abortar.
- Paginación por cursor (``per_page=100``) con tope ``max_results``.
- ``cited_by_id`` queda ``[]`` en seed (no viene inline; lo puebla el
  Enricher en Hito 8).  ``references_id`` SÍ se trae (``referenced_works``).
- ``openalex_version`` del ``Manifest`` = fecha ISO del snapshot de OpenAlex
  en la respuesta (cabecera ``x-openalex-api-version``), o fecha de fetch
  como ancla mínima (ADR 0017).
- Credenciales inyectadas: ``email`` (pool cortés) + ``api_key`` opcional.
  Resolución: arg > entorno ``OPENALEX_API_KEY`` > ausencia → polite pool
  (ADR 0012).

Ver ``docs/API.md`` §2, ADR 0007/0012/0017/0018.
"""

from __future__ import annotations

import json
import os
import re
import time
import warnings
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, TypeVar

import httpx
import pyarrow as pa

from bib2graph.constants import Col, CurationStatus, Provider, normalize_doi
from bib2graph.corpus import Corpus, EquationRef, _rows_with_ids
from bib2graph.foraging.base import CallBudget
from bib2graph.schemas import CORPUS_SCHEMA, ProvenanceEvent
from bib2graph.service.errors import NetworkError
from bib2graph.sources._http import (
    HTTP_TIMEOUT,
    TRANSIENT_ERRORS,
    timeout_network_error,
)

from .base import SeedResult, new_equation_id

_T = TypeVar("_T")

# Constantes internas

_BASE_URL = "https://api.openalex.org"
_FIELDS = ",".join(
    [
        "id",
        "doi",
        "title",
        "display_name",
        "publication_year",
        "language",
        "abstract_inverted_index",
        "authorships",
        "keywords",
        "referenced_works",
        "primary_location",
        "type",
        "cited_by_count",
        "primary_topic",
    ]
)

# Preview (ADR 0067 D1): campos mínimos del top y tamaño del top.
_PREVIEW_TOP = 10
_PREVIEW_FIELDS = "id,doi,display_name,publication_year,cited_by_count,language,type"
# Candidatos de una cita libre y de un autor por nombre (ADR 0068).
_TITLE_CANDIDATE_FIELDS = (
    "id,doi,display_name,publication_year,authorships,cited_by_count"
)
_AUTHOR_FIELDS = (
    "id,display_name,orcid,works_count,cited_by_count,last_known_institutions"
)


def _preview_top_row(work: dict[str, Any]) -> dict[str, Any]:
    """Fila compacta del top del preview (id corto, DOI normalizado)."""
    return {
        "id": _oa_id_short(work.get("id")),
        "doi": normalize_doi(work.get("doi")),
        "title": work.get("display_name"),
        "year": work.get("publication_year"),
        "cited_by_count": work.get("cited_by_count"),
        "language": work.get("language"),
        "type": work.get("type"),
    }


# Patrones que disparan límites documentados (ADR 0007)
_RE_NEAR = re.compile(r"\bNEAR/\d+\b", re.IGNORECASE)
_RE_WILDCARD = re.compile(r"\*")
_RE_WOS_TAG = re.compile(r"\b(TS|AB|TI|AU|SO|LA|DT|WC|SU)=", re.IGNORECASE)

# R5 — retry/backoff: parámetros para reintentos ante 429/5xx en fetch_citing.
# El seed/load no usa retry (son llamadas únicas al usuario, con cursor paging;
# si fallan el usuario puede reintentar el comando completo).
_RETRY_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
_RETRY_MAX_ATTEMPTS: int = 3
_RETRY_BACKOFF_BASE: float = 1.0  # segundos; duplica por cada intento

# Mensaje accionable para 429 (pool anónimo → polite pool).
# ADR 0012: el email mueve al polite pool (límite más generoso);
# la api_key mejora aún más (opcional).
#
# #306: un 429 es rate-limit/cuota (account-wide, recuperación de horas) —
# el mensaje NO debe mencionar "conexión" (evita el misdiagnóstico del
# issue: un agente no debe leer esto como problema de red local) ni decir
# "reintenta" a secas — eso induce a un agente a reintentar en loop y
# quemar más cuota.  Se arma con ``_build_rate_limit_message`` para poder
# incluir el ``Retry-After`` de la respuesta cuando está disponible.
_MSG_RATE_LIMIT_429 = (
    "OpenAlex respondió 429 (Too Many Requests): rate-limit / cuota agotada."
    " Remedio principal: configura OPENALEX_API_KEY (variable de entorno) con"
    " una key válida, que da un cupo mucho mayor. El cupo diario gratuito se"
    " renueva solo (espera al reset; evita reintentos en loop) o reduce el"
    " alcance de la consulta (menos papers por pedido)."
)


def _build_rate_limit_message(retry_after: str | None, reset: str | None = None) -> str:
    """Arma el mensaje accionable de 429 agregando ``Retry-After``/reset si vinieron.

    #306: nombra el error como rate-limit/cuota (nunca "conexión") y NO
    aconseja reintentar sin más.  N4: el remedio principal es
    ``OPENALEX_API_KEY`` (el polite pool/email no ayuda con el límite diario)
    y no nombra ningún verbo del CLI (el 429 puede ocurrir en seed, chain...).

    Args:
        retry_after: Valor crudo del header ``Retry-After`` de la respuesta
            429, o ``None`` si no vino.
        reset: Valor crudo del header ``X-RateLimit-Reset``, o ``None``.

    Returns:
        El mensaje de ``_MSG_RATE_LIMIT_429``, con una frase adicional sobre
        ``Retry-After``/``X-RateLimit-Reset`` cuando están disponibles.
    """
    msg = _MSG_RATE_LIMIT_429
    if retry_after:
        msg += (
            f" OpenAlex indicó Retry-After: {retry_after}"
            " (espera ese tiempo antes de volver a consultar)."
        )
    if reset:
        msg += f" X-RateLimit-Reset: {reset}."
    return msg


def _raise_auth_error(exc: httpx.HTTPStatusError) -> None:
    """Traduce un 401/403 a ``NetworkError`` tipado (#356); otros status: no-op."""
    from bib2graph.service.errors import (
        auth_status_message,
        response_detail,
        subcode_for_status,
    )

    status = exc.response.status_code
    # H2: el body de OpenAlex dice POR QUÉ (p. ej. "API key required for
    # cursor paging" vs "API key not found"); se agrega al mensaje.
    msg = auth_status_message(status, detail=response_detail(exc.response))
    if msg is not None:
        raise NetworkError(msg, subcode=subcode_for_status(status)) from exc


# Paginación (H2, e2e 0.16): OpenAlex exige api key para paginar con ``cursor``
# (401 "API key required for cursor paging" desde la 2.ª página).  Sin key se
# pagina con ``page=N`` (paginación básica), limitada por OpenAlex a
# ``page * per_page <= 10000`` (verificado: page=101&per_page=100 → 400).
_BASIC_PAGING_MAX_RESULTS = 10_000
_PAGE_SIZE = 100

_MSG_BASIC_PAGING_LIMIT = (
    "OpenAlex limita la paginación sin API key a {limit} resultados (page *"
    " per_page <= 10000); se cortó con {got} resultados. Para traer más"
    " configura OPENALEX_API_KEY (paginación por cursor) o acota la consulta"
    " (--max-results más chico, filtros de año)."
)


def _raise_exhausted(last_exc: httpx.HTTPStatusError | httpx.TransportError) -> None:
    """Traduce el último fallo retryable agotado a ``NetworkError`` tipado.

    429 → ``RATE_LIMITED``; 504 o timeout (H7) → ``UPSTREAM_TIMEOUT``; otro
    5xx se re-lanza crudo.  Nunca retorna.
    """
    if isinstance(last_exc, httpx.TransportError):
        raise timeout_network_error("OpenAlex", last_exc) from last_exc
    if last_exc.response.status_code == 429:
        headers = last_exc.response.headers
        raise NetworkError(
            _build_rate_limit_message(
                headers.get("Retry-After"), headers.get("X-RateLimit-Reset")
            ),
            subcode="RATE_LIMITED",
        ) from last_exc
    if last_exc.response.status_code == 504:
        raise NetworkError(
            _MSG_UPSTREAM_TIMEOUT_504, subcode="UPSTREAM_TIMEOUT"
        ) from last_exc
    raise last_exc


# Mensaje accionable para 504 (ADR 0045 #258): no es reintentable sin cambiar
# la petición (a diferencia de 429), así que sugiere simplificar la query en
# vez de esperar/backoff.
_MSG_UPSTREAM_TIMEOUT_504 = (
    "OpenAlex respondió 504 (Gateway Timeout) tras agotar los reintentos:"
    " la petición tardó demasiado en resolverse upstream. A diferencia de un"
    " 429, reintentar la misma consulta probablemente vuelva a fallar."
    " Simplifica la query (menos términos, --max-results más chico) y"
    " reintenta."
)


# Traducción de ecuación (función pura, sin I/O)


def _translate(
    query: str,
    *,
    native: bool = False,
    exclude: list[str] | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    types: list[str] | None = None,
    languages: list[str] | None = None,
) -> tuple[str, list[str]]:
    """Traduce una ecuación WoS-style a una query OpenAlex ejecutable.

    Si ``native=True`` la query pasa cruda, sin traducción. Los años, ``types``
    y ``languages`` se agregan igual (ADR 0067 D2): son predicados separados
    por coma que no tocan la ecuación. ``exclude`` con ``native`` es un
    ``ValueError`` (iría dentro del ``.search`` que escribe el usuario).

    Detecta y reporta límites de OpenAlex (ADR 0007) sin abortar:
    - ``NEAR/n``: proximidad no soportada.
    - Comodín ``*``: comportamiento distinto al de WoS.
    - Tags de campo WoS (``TS=``, ``AB=``, ``AU=``…): no mapean 1:1.

    Las exclusiones (``exclude``) añaden cláusulas ``AND NOT "<término>"``
    dentro de la expresión ``title_and_abstract.search:(...)`` y se reportan
    en el translation_report para transparencia (PRD §4).

    El filtro de año (``min_year``/``max_year``) agrega cláusulas
    ``from_publication_date:<min_year>-01-01`` y/o
    ``to_publication_date:<max_year>-12-31`` al filtro de OpenAlex (sintaxis
    idiomática de rango; combinables con AND junto a los demás predicados).

    Args:
        query: Ecuación de búsqueda.
        native: Si es ``True``, no traducir; usar query cruda.
        exclude: Lista de términos a excluir de título/abstract.  Cada uno
            genera una cláusula ``AND NOT "…"`` dentro del paréntesis de
            ``title_and_abstract.search``.  ``None`` o lista vacía = sin
            exclusiones.
        min_year: Año mínimo de publicación (inclusive).  Genera
            ``from_publication_date:<min_year>-01-01``.  ``None`` = sin límite.
        max_year: Año máximo de publicación (inclusive).  Genera
            ``to_publication_date:<max_year>-12-31``.  ``None`` = sin límite.
        types: Tipos de obra de OpenAlex (``article``, ``preprint``…).
            Genera ``type:a|b`` (OR entre tipos).  ``None``/vacío = sin filtro.
        languages: Idiomas ISO 639-1 (``es``, ``pt``…).  Genera
            ``language:es|pt``.  ``None``/vacío = sin filtro.

    Returns:
        Tupla ``(executed_query, translation_report)``.

    Raises:
        ValueError: Si un tipo o idioma no tiene forma válida, o si se piden
            exclusiones en modo nativo.
    """
    if native:
        # ADR 0067 D2: los predicados de año/tipo/idioma se agregan al filtro
        # nativo con coma. ``exclude`` vive DENTRO de un ``.search`` que en
        # modo nativo no controlamos: error claro en vez de ignorarlo.
        if any(t and t.strip() for t in exclude or []):
            raise ValueError(
                "--exclude no se combina con --native: las exclusiones van dentro "
                "del title_and_abstract.search, que en modo nativo escribes tú. "
                'Agrega AND NOT "<término>" dentro de tu .search:(…).'
            )
        executed, report = _append_years(
            query, ["query nativa OpenAlex, sin traducción"], min_year, max_year
        )
    else:
        executed, report = _translate_equation(
            query, exclude=exclude, min_year=min_year, max_year=max_year
        )
    return _append_type_language(executed, report, types, languages)


def _append_type_language(
    executed: str,
    report: list[str],
    types: list[str] | None,
    languages: list[str] | None,
) -> tuple[str, list[str]]:
    """Agrega ``type:``/``language:`` al filtro y lo declara en el reporte."""
    from bib2graph.sources.equation import normalize_languages, normalize_types

    clauses: list[str] = []
    norm_types = normalize_types(types or [])
    if norm_types:
        clauses.append("type:" + "|".join(norm_types))
    norm_langs = normalize_languages(languages or [])
    if norm_langs:
        clauses.append("language:" + "|".join(norm_langs))
    if not clauses:
        return executed, report
    return executed + "," + ",".join(clauses), [
        *report,
        "Filtro de tipo/idioma aplicado: " + ", ".join(clauses) + ".",
    ]


def _translate_equation(
    query: str,
    *,
    exclude: list[str] | None,
    min_year: int | None,
    max_year: int | None,
) -> tuple[str, list[str]]:
    """Traducción WoS → ``title_and_abstract.search`` + exclusiones + años."""
    report: list[str] = []

    if _RE_NEAR.search(query):
        report.append(
            "Límite ADR-0007: NEAR/n no soportado en OpenAlex; "
            "se aproxima con AND (puede aumentar el recall)."
        )
    if _RE_WILDCARD.search(query):
        report.append(
            "Límite ADR-0007: comodín '*' tiene comportamiento distinto "
            "en OpenAlex que en WoS (revisa el reporte de resultados)."
        )
    if _RE_WOS_TAG.search(query):
        report.append(
            "Límite ADR-0007: tags de campo WoS (TS=, AB=, AU=…) no "
            "mapean 1:1 en OpenAlex; se descartaron del filtro de campo."
        )

    # Negaciones: cada término excluido agrega una cláusula AND NOT dentro del
    # paréntesis de title_and_abstract.search (#30, fix bug).
    # OpenAlex interpreta el filtro como predicados separados por coma; repetir
    # el nombre del campo fuera del paréntesis produce 0 resultados.
    # Las comillas internas se eliminan para no romper la frase entrecomillada
    # en el filtro de OpenAlex (un `"` embebido cierra la frase antes de tiempo).
    terms = [t.strip().replace('"', "") for t in (exclude or []) if t and t.strip()]

    body = f"({query})"
    if terms:
        not_clauses = " ".join(f'AND NOT "{t}"' for t in terms)
        body = f"{body} {not_clauses}"
        report.append(
            f"Exclusiones aplicadas ({len(terms)}): "
            + ", ".join(f'"{t}"' for t in terms)
            + ". Cláusulas AND NOT añadidas al filtro de OpenAlex."
        )

    executed = f"title_and_abstract.search:{body}"
    return _append_years(executed, report, min_year, max_year)


def _append_years(
    executed: str, report: list[str], min_year: int | None, max_year: int | None
) -> tuple[str, list[str]]:
    """Agrega ``from_/to_publication_date`` como predicados separados por coma."""
    year_clauses: list[str] = []
    if min_year is not None:
        year_clauses.append(f"from_publication_date:{min_year}-01-01")
    if max_year is not None:
        year_clauses.append(f"to_publication_date:{max_year}-12-31")
    if year_clauses:
        executed = executed + "," + ",".join(year_clauses)
        parts = []
        if min_year is not None:
            parts.append(f"desde {min_year}")
        if max_year is not None:
            parts.append(f"hasta {max_year}")
        report.append(
            f"Filtro de año aplicado ({', '.join(parts)}): "
            + ", ".join(year_clauses)
            + "."
        )

    return executed, report


# Helpers de mapeo JSON → fila del Corpus


def _reconstruct_abstract(inv_index: dict[str, list[int]] | None) -> str | None:
    """Reconstruye el abstract desde el índice invertido de OpenAlex.

    Args:
        inv_index: Diccionario ``{palabra: [posiciones]}``, o ``None``.

    Returns:
        Texto del abstract, o ``None`` si no hay índice.
    """
    if not inv_index:
        return None
    max_pos = max((p for ps in inv_index.values() for p in ps), default=-1)
    if max_pos < 0:
        return None
    out: list[str] = [""] * (max_pos + 1)
    for word, positions in inv_index.items():
        for p in positions:
            out[p] = word
    return " ".join(out).strip() or None


def _oa_id_short(url: str | None) -> str | None:
    """Extrae el ID corto de OpenAlex de una URL (p. ej. ``W12345``).

    Args:
        url: URL completa de OpenAlex o ID corto directo.

    Returns:
        Segmento final de la URL, o ``None``.
    """
    if not url:
        return None
    return url.rsplit("/", 1)[-1] or None


def _primary_topic_areas(primary_topic: dict[str, Any] | None) -> list[str] | None:
    """``research_areas`` desde el ``primary_topic`` de OpenAlex (ADR 0069 D2).

    Devuelve los nombres del tópico primario y su jerarquía —``subfield``,
    ``field`` y ``domain``— sin repetidos y en ese orden, para que
    ``curate filter --type/--exclude-type`` pueda filtrar a cualquier nivel.
    ``None`` si el work no trae tópico.
    """
    if not isinstance(primary_topic, dict):
        return None
    names: list[str] = []
    levels: list[Any] = [
        primary_topic,
        primary_topic.get("subfield"),
        primary_topic.get("field"),
        primary_topic.get("domain"),
    ]
    for level in levels:
        name = level.get("display_name") if isinstance(level, dict) else None
        if name and name not in names:
            names.append(str(name))
    return names or None


def _work_to_row(
    work: dict[str, Any],
    *,
    equation_id: str | None,
    fetched_at: str,
    is_seed: bool = True,
    action: str = "fetched",
    chaining_hop: int | None = None,
    source_tag: str = "openalex",
    source_kind: str | None = None,
) -> dict[str, Any]:
    """Mapea un objeto JSON de OpenAlex a la fila del schema canónico.

    Acceso defensivo con ``.get()`` en cadena (AGENTS.md).  Los campos de
    enriquecimiento (``authors_affiliations``, ``references_id``) se extraen
    con la misma estrategia; ``cited_by_id`` queda ``[]`` (no viene inline).

    Args:
        work: Objeto JSON de un Work de OpenAlex.
        equation_id: ID de la ecuación que originó la búsqueda (para provenance).
            ``None`` para citantes forrajeados (el chaining no crea ecuaciones,
            ADR 0050 D1); un string ``"eq-…"`` para semillas; ``"load"`` para
            cargas de archivo. Default interno de las llamadas históricas:
            ``"eq-…"``, pero tras D2 las llamadas explícitas suelen pasar
            ``None`` cuando no son semilla.
        fetched_at: Timestamp ISO de la consulta.
        is_seed: Si el paper es semilla (``True``) o candidato (``False``).
            Default ``True`` (comportamiento histórico para ``seed``/``load``).
        action: Tipo de evento de provenance (``'fetched'``, ``'fetched_by_id'``,
            etc.).  Default ``'fetched'`` (comportamiento histórico).
        chaining_hop: Profundidad del chaining (1 = primera expansión), o
            ``None`` si no aplica (seed/load).  Default ``None``.
        source_tag: Etiqueta de fuente para el evento de provenance.
            Default ``'openalex'``; usar ``'chaining:forward'`` para el forward
            chaining.
        source_kind: Origen semántico del evento (ADR 0050 D2 #320). Default
            ``None``. Valores: ``"seed_equation"`` (semilla de ecuación),
            ``"chaining_forward"`` (citante forrajeado), ``"chaining_backward"``
            (referencia forrajeada). ``None`` para ``load``, ``fetched_by_id``
            y el resto de los casos no-semilla/no-chain.

    Returns:
        Dict con todas las columnas del schema canónico.
    """
    openalex_id = _oa_id_short(work.get("id"))
    doi = normalize_doi(work.get("doi"))

    authorships: list[dict[str, Any]] = work.get("authorships") or []
    authors_raw: list[str] = []
    authors_id: list[str] = []
    authors_affiliations: list[str] = []

    for authorship in authorships:
        author: dict[str, Any] = authorship.get("author") or {}
        name = author.get("display_name") or ""
        if name:
            authors_raw.append(name)
        # ORCID o URL de OpenAlex → segmento final
        au_id = (
            _oa_id_short(author.get("orcid") or author.get("id")) or name or "unknown"
        )
        authors_id.append(au_id)
        for inst in authorship.get("institutions") or []:
            country = (inst.get("country_code") or "").upper() or "??"
            inst_name = inst.get("display_name") or "?"
            authors_affiliations.append(f"{inst_name} ({country})")

    institutions_raw: list[str] = []
    institutions_id: list[str] = []
    seen_inst: set[str] = set()
    for authorship in authorships:
        for inst in authorship.get("institutions") or []:
            inst_name = inst.get("display_name") or ""
            inst_id = _oa_id_short(inst.get("id") or inst.get("ror")) or inst_name
            if inst_id and inst_id not in seen_inst:
                seen_inst.add(inst_id)
                if inst_name:
                    institutions_raw.append(inst_name)
                institutions_id.append(inst_id)

    kws: list[dict[str, Any]] = work.get("keywords") or []
    keywords_raw = [k.get("display_name", "") for k in kws if k.get("display_name")]
    keywords_id = [
        _oa_id_short(k.get("id")) or k.get("display_name", "")
        for k in kws
        if k.get("id") or k.get("display_name")
    ]

    ref_urls: list[str] = work.get("referenced_works") or []
    references_id = [_oa_id_short(r) for r in ref_urls if r]
    # Filtra posibles None (aunque _oa_id_short solo devuelve None si la URL
    # es vacía, lo cual no ocurre en la lista anterior)
    references_id_clean: list[str] = [r for r in references_id if r]

    primary_loc: dict[str, Any] = work.get("primary_location") or {}
    loc_source: dict[str, Any] = primary_loc.get("source") or {}
    venue = loc_source.get("display_name")

    provenance_event = ProvenanceEvent(
        action=action,
        equation_id=equation_id,
        chaining_hop=chaining_hop,
        source=source_tag,
        fetched_at=fetched_at,
        decided_by=None,
        decided_at=None,
        source_kind=source_kind,  # ADR 0050 D2 — aditivo; None para load/seed_default
    )

    return {
        # id se calcula en Corpus.add_paper (D1', ADR 0036)
        # ADR 0053 D2.1: la Source sella su carril en cada fila que produce.
        Col.PROVIDER: Provider.OPENALEX.value,
        Col.SOURCE_ID: openalex_id,
        Col.DOI: doi,
        Col.TITLE: work.get("title") or work.get("display_name") or "",
        Col.YEAR: work.get("publication_year"),
        Col.ABSTRACT: _reconstruct_abstract(work.get("abstract_inverted_index")),
        Col.SOURCE: venue,
        Col.LANGUAGE: work.get("language"),
        Col.PUBLISHER: None,
        Col.RESEARCH_AREAS: _primary_topic_areas(work.get("primary_topic")),
        Col.IS_SEED: is_seed,
        Col.CURATION_STATUS: CurationStatus.CANDIDATE,
        Col.PROVENANCE: ProvenanceEvent.dump_list([provenance_event]),
        Col.AUTHORS_RAW: authors_raw or None,
        Col.AUTHORS_ID: authors_id or None,
        Col.AUTHORS_AFFILIATIONS: authors_affiliations or None,
        Col.KEYWORDS_RAW: keywords_raw or None,
        Col.KEYWORDS_ID: keywords_id or None,
        Col.INSTITUTIONS_RAW: institutions_raw or None,
        Col.INSTITUTIONS_ID: institutions_id or None,
        Col.REFERENCES_ID: references_id_clean or None,
        Col.REFERENCES_DOI: None,
        Col.CITED_BY_ID: [],
        # ADR 0072: tipo de obra (vocabulario de OpenAlex) y citas globales.
        Col.WORK_TYPE: _work_type(work.get("type")),
        Col.CITED_BY_COUNT: _count_or_none(work.get("cited_by_count")),
    }


def _work_type(raw: Any) -> str | None:
    """``type`` de OpenAlex en minúscula (``article``, ``preprint``…) o ``None``."""
    text = str(raw).strip().lower() if raw is not None else ""
    return text or None


def _count_or_none(raw: Any) -> int | None:
    """Conteo entero no negativo del proveedor, o ``None`` si no vino o no es entero."""
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return None
    return raw


class OpenAlexSource:
    """Siembra un ``Corpus`` desde la API de OpenAlex.

    Ejemplo::

        source = OpenAlexSource(email="yo@example.com")
        result = source.seed('"unequal exchange" AND trade')
        print(result.executed_query)
        print(result.translation_report)

    Credenciales (ADR 0012): ``email`` y ``api_key`` se inyectan; nunca
    embebidos en el código. Resolución: argumento > ``OPENALEX_API_KEY`` >
    ausencia → polite pool.

    El ``transport`` permite pasar un ``httpx.MockTransport`` en tests (sin
    red en CI).
    """

    def __init__(
        self,
        *,
        email: str | None = None,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
        base_url: str = _BASE_URL,
        max_results: int = 200,
    ) -> None:
        """Inicializa el source.

        Args:
            email: Email del pool cortés (recomendado; sin él → pool anónimo).
            api_key: API key opcional (mejora el rate limit; ADR 0012).
            transport: Transport de httpx (inyectar ``MockTransport`` en tests).
            base_url: URL base de la API (default producción).
            max_results: Tope de resultados por llamada a ``seed()``.
        """
        self._email = email
        # Resolución de api_key: argumento > entorno > ausencia
        self._api_key = api_key or os.environ.get("OPENALEX_API_KEY")
        self._base_url = base_url.rstrip("/")
        self._max_results = max_results
        self._transport = transport

    @property
    def max_results(self) -> int:
        """Tope efectivo de resultados de ``seed()`` (ADR 0067 D4)."""
        return self._max_results

    # Construcción del cliente httpx

    def _client(self) -> httpx.Client:
        """Construye el cliente httpx con las credenciales inyectadas.

        Returns:
            ``httpx.Client`` configurado.
        """
        headers: dict[str, str] = {}
        params: dict[str, str] = {}
        if self._email:
            params["mailto"] = self._email
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        else:
            # ADR 0076: avisar una vez por corrida que se va sin key.
            from bib2graph.service.notices import ANONYMOUS_OPENALEX, note

            note(ANONYMOUS_OPENALEX)
        if self._transport is not None:
            return httpx.Client(
                transport=self._transport,
                base_url=self._base_url,
                headers=headers,
                params=params,
                timeout=HTTP_TIMEOUT,
            )
        return httpx.Client(
            base_url=self._base_url,
            headers=headers,
            params=params,
            timeout=HTTP_TIMEOUT,
        )

    # Paginación: cursor con key, page=N sin key (H2)

    def _first_token(self) -> str:
        """Token de la 1.ª página: ``"*"`` (cursor, con key) o ``"1"`` (page)."""
        return "*" if self._api_key else "1"

    def _paging_params(self, token: str) -> dict[str, str | int]:
        """Parámetro de paginación para ``token`` según haya key o no."""
        if self._api_key:
            return {"cursor": token}
        return {"page": int(token)}

    def _page_size(self, remaining: int) -> int:
        """Tamaño de página.  Sin key es FIJO (offset = (page-1)*per_page)."""
        if self._api_key:
            return min(_PAGE_SIZE, remaining)
        return _PAGE_SIZE

    def _next_token(
        self,
        token: str,
        works: list[dict[str, Any]],
        meta: dict[str, Any],
        per_page: int,
    ) -> str | None:
        """Token de la página siguiente, o ``None`` si no hay más.

        Con key: ``meta.next_cursor``.  Sin key: ``page + 1`` mientras la
        página vino llena, no se haya alcanzado ``meta.count`` y no se exceda
        el límite de paginación básica (en cuyo caso avisa y corta).
        """
        if self._api_key:
            nxt: str | None = meta.get("next_cursor")
            return nxt
        page = int(token)
        count = meta.get("count")
        if not works or len(works) < per_page:
            return None
        if isinstance(count, int) and page * per_page >= count:
            return None
        if (page + 1) * per_page > _BASIC_PAGING_MAX_RESULTS:
            warnings.warn(
                _MSG_BASIC_PAGING_LIMIT.format(
                    limit=_BASIC_PAGING_MAX_RESULTS, got=page * per_page
                ),
                UserWarning,
                stacklevel=2,
            )
            return None
        return str(page + 1)

    # Paginación con cursor

    def _fetch_all(
        self, filter_str: str
    ) -> tuple[list[dict[str, Any]], str | None, int | None]:
        """Recupera works de OpenAlex paginando con cursor.

        ``cited_by_id`` no viene inline: se deja para el Enricher (Hito 8).
        ``references_id`` sí se trae vía ``referenced_works``.

        Args:
            filter_str: Valor del parámetro ``filter`` de la API.

        Returns:
            Tupla ``(works, openalex_version, universe)`` donde
            ``openalex_version`` es el valor de la cabecera
            ``x-openalex-api-version`` (o la fecha ISO de fetch si no viene) y
            ``universe`` el ``meta.count`` de la 1.ª página (ADR 0067 D4).
        """
        works: list[dict[str, Any]] = []
        cursor = self._first_token()
        openalex_version: str | None = None
        universe: int | None = None
        fetched_at = datetime.now(UTC).isoformat()

        with self._client() as client:
            while len(works) < self._max_results:
                remaining = self._max_results - len(works)
                per_page = self._page_size(remaining)
                resp = client.get(
                    "/works",
                    params={
                        "filter": filter_str,
                        "select": _FIELDS,
                        "per_page": per_page,
                        **self._paging_params(cursor),
                    },
                )
                resp.raise_for_status()

                # Ancla de versión OpenAlex (ADR 0017)
                if openalex_version is None:
                    openalex_version = resp.headers.get(
                        "x-openalex-api-version", fetched_at
                    )

                data: dict[str, Any] = resp.json()
                page_works: list[dict[str, Any]] = data.get("results") or []
                works.extend(page_works)

                meta: dict[str, Any] = data.get("meta") or {}
                if universe is None and isinstance(meta.get("count"), int):
                    universe = meta["count"]
                next_cursor = self._next_token(cursor, page_works, meta, per_page)
                if not next_cursor or not page_works:
                    break
                cursor = next_cursor

        return works[: self._max_results], openalex_version or fetched_at, universe

    # API pública

    def seed(
        self,
        query: str,
        *,
        native: bool = False,
        exclude: list[str] | None = None,
        min_year: int | None = None,
        max_year: int | None = None,
        types: list[str] | None = None,
        languages: list[str] | None = None,
    ) -> SeedResult:
        """Siembra un ``Corpus`` desde una ecuación de búsqueda.

        ``cited_by_id`` queda ``[]`` en el corpus sembrado: OpenAlex no lo
        entrega inline; lo pueblan el Forager/Enricher en Hito 5/8.
        ``references_id`` SÍ se trae inline (``referenced_works``).

        Args:
            query: Ecuación de búsqueda (WoS-style o nativa OpenAlex).
            native: Si es ``True``, pasa la query cruda sin traducción.
            exclude: Lista de términos a excluir de título/abstract (#30).
                Cada término genera ``AND NOT "…"`` dentro del paréntesis de
                ``title_and_abstract.search``.
            min_year: Año mínimo de publicación (filtro de rango OpenAlex).
                Genera ``from_publication_date:<min_year>-01-01``.
                ``None`` = sin límite inferior.
            max_year: Año máximo de publicación (filtro de rango OpenAlex).
                Genera ``to_publication_date:<max_year>-12-31``.
                ``None`` = sin límite superior.
            types: Tipos de obra (``type:a|b``, ADR 0067 D2).
            languages: Idiomas ISO 639-1 (``language:es|pt``, ADR 0067 D2).

        Returns:
            ``SeedResult`` con el corpus, la query ejecutada, el reporte y el
            ``universe`` (``meta.count``).
        """
        executed_query, translation_report = _translate(
            query,
            native=native,
            exclude=exclude,
            min_year=min_year,
            max_year=max_year,
            types=types,
            languages=languages,
        )
        equation_id = new_equation_id()
        created_at = datetime.now(UTC).isoformat()
        fetched_at = created_at

        # #287 fricción #3: seed reintenta ante 429/5xx con backoff (mismo camino
        # que el forward chaining).  Sin esto, cada 429 obligaba al agente a un
        # ciclo manual de detección + sleep + reintento.  _fetch_all_with_retry
        # traduce 429/504 a NetworkError con subcode; otros HTTPStatusError se
        # propagan crudos y los envuelve el handler de la CLI.
        works, openalex_version, universe = self._fetch_all_with_retry(executed_query)

        # R5: bulk-load — construir tabla Arrow de una vez en vez de N add_paper/clone.
        rows = [
            _work_to_row(
                work,
                equation_id=equation_id,
                fetched_at=fetched_at,
                source_kind="seed_equation",  # ADR 0050 D2 #320
            )
            for work in works
        ]
        rows_with_ids = _rows_with_ids(rows)
        if rows_with_ids:
            table = pa.Table.from_pylist(rows_with_ids, schema=CORPUS_SCHEMA)
        else:
            table = pa.table(
                {col: [] for col in CORPUS_SCHEMA.names},
                schema=CORPUS_SCHEMA,
            )
        corpus = Corpus.from_arrow(table)

        # Actualizar Manifest con openalex_version y ecuación (ADR 0017; D1 ADR 0050)
        # ``params`` es el superconjunto de parámetros de la ecuación (ADR 0050 D1):
        # ``raw_query`` es la ecuación CRUDA (``query``, el argumento del usuario,
        # ANTES de traducir) — es lo que el consumidor programático confirma y hashea (D3). La
        # ``executed_query`` (traducida a filtros OpenAlex) queda en params para
        # auditoría, no para el hash (ver ADR 0050 §Alternativas descartadas).
        equation_params: dict[str, object] = {
            "raw_query": query,
            "exclude": exclude or [],
            "max_results": self._max_results,
            "native": native,
            "min_year": min_year,
            "max_year": max_year,
            "types": list(types or []),
            "languages": list(languages or []),
            "executed_query": executed_query,
            "translation_report": translation_report,
        }
        updated_manifest = corpus.manifest.model_copy(
            update={
                "openalex_version": openalex_version,
                "equations": [
                    EquationRef(
                        equation_id=equation_id,
                        query=executed_query,
                        translation_report=translation_report,
                        engine="openalex",
                        params=equation_params,
                        created_at=created_at,
                    )
                ],
            }
        )
        result_corpus = corpus.with_manifest(updated_manifest)

        return SeedResult(
            corpus=result_corpus,
            executed_query=executed_query,
            translation_report=translation_report,
            universe=universe,
        )

    def preview(
        self,
        query: str,
        *,
        native: bool = False,
        exclude: list[str] | None = None,
        min_year: int | None = None,
        max_year: int | None = None,
        types: list[str] | None = None,
        languages: list[str] | None = None,
        top: int = _PREVIEW_TOP,
    ) -> dict[str, Any]:
        """Mide el universo de una ecuación SIN sembrar (ADR 0067 D1).

        Dos requests baratas sobre el mismo filtro que usaría ``seed``:
        ``per_page=top`` ordenado por ``cited_by_count:desc`` (de ahí salen
        ``meta.count`` y el top) y ``group_by=publication_year`` (histograma
        por año, del que se derivan las ventanas).  No construye corpus.

        Returns:
            Dict con ``executed_query``, ``translation_report``, ``universe``
            (``meta.count``), ``by_year`` (``[{year, count}]`` ascendente) y
            ``top`` (``[{id, doi, title, year, cited_by_count, language,
            type}]``).

        Raises:
            NetworkError: 429/504 agotados, 401/403 (mismo trato que ``seed``).
        """
        executed_query, translation_report = _translate(
            query,
            native=native,
            exclude=exclude,
            min_year=min_year,
            max_year=max_year,
            types=types,
            languages=languages,
        )

        def _fetch() -> tuple[dict[str, Any], dict[str, Any]]:
            with self._client() as client:
                head = client.get(
                    "/works",
                    params={
                        "filter": executed_query,
                        "per_page": top,
                        "sort": "cited_by_count:desc",
                        "select": _PREVIEW_FIELDS,
                    },
                )
                head.raise_for_status()
                years = client.get(
                    "/works",
                    params={"filter": executed_query, "group_by": "publication_year"},
                )
                years.raise_for_status()
                return head.json(), years.json()

        head, years = self._with_retry(_fetch)
        count = (head.get("meta") or {}).get("count")
        by_year: list[dict[str, int]] = []
        for group in years.get("group_by") or []:
            try:
                by_year.append(
                    {"year": int(group["key"]), "count": int(group["count"])}
                )
            except (KeyError, TypeError, ValueError):
                continue  # claves no numéricas ("unknown"): fuera del histograma
        by_year.sort(key=lambda g: g["year"])
        return {
            "executed_query": executed_query,
            "translation_report": translation_report,
            "universe": count if isinstance(count, int) else None,
            "by_year": by_year,
            "top": [_preview_top_row(w) for w in head.get("results") or []],
        }

    def _with_retry(self, fn: Callable[[], _T]) -> _T:
        """Ejecuta ``fn`` con retry/backoff ante 429/5xx/timeouts.

        Misma política que el seed (#287): 429/504 agotados → ``NetworkError``
        con ``subcode``; 401/403 → ``NetworkError`` tipado; otro 4xx se
        propaga crudo.
        """
        last_exc: httpx.HTTPStatusError | httpx.TransportError | None = None
        for attempt in range(_RETRY_MAX_ATTEMPTS):
            try:
                return fn()
            except TRANSIENT_ERRORS as exc:
                # H7: ReadTimeout/ConnectTimeout se reintenta como un 5xx.
                last_exc = exc
                time.sleep(_RETRY_BACKOFF_BASE * (2**attempt))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in _RETRY_STATUS_CODES:
                    last_exc = exc
                    time.sleep(_RETRY_BACKOFF_BASE * (2**attempt))
                else:
                    _raise_auth_error(exc)
                    raise  # error no retryable: propagar inmediatamente
        # Se agotaron los reintentos
        assert last_exc is not None
        _raise_exhausted(last_exc)
        raise last_exc  # pragma: no cover  (_raise_exhausted nunca retorna)

    def _fetch_all_with_retry(
        self, filter_str: str
    ) -> tuple[list[dict[str, Any]], str | None, int | None]:
        """Como ``_fetch_all`` pero con retry/backoff ante 429/5xx.

        R5: el forward chaining hace N+1 requests (una por paper); sin retry
        ante rate-limit (429) o errores transitorios de servidor (5xx), un
        corpus mediano falla silenciosamente.  Este método implementa
        exponential backoff con ``_RETRY_MAX_ATTEMPTS`` intentos.

        No duerme en tests: el ``time.sleep`` está en el código de producción;
        los tests usan ``MockTransport`` que puede simular 429 → 200 sin delays
        reales (el test puede patchear ``time.sleep`` si necesita velocidad).

        Args:
            filter_str: Valor del parámetro ``filter`` de la API.

        Returns:
            Tupla ``(works, openalex_version, universe)`` con retry/backoff.

        Raises:
            NetworkError: Si se agotan los reintentos con 429 o 504 (con
                mensaje accionable y ``subcode`` tipado, ADR 0045 #258).
            httpx.HTTPStatusError: Si se agotan los reintentos con otro código retryable.
        """
        return self._with_retry(lambda: self._fetch_all(filter_str))

    def fetch_citing(self, openalex_id: str) -> list[dict[str, Any]]:
        """Trae los works que citan al paper con ``openalex_id`` dado.

        Usa ``GET /works?filter=cites:{openalex_id}`` con paginación por
        cursor, reutilizando el cliente httpx y ``_work_to_row``.  Es el
        mecanismo del forward chaining (Hito 5, ADR 0008).

        R5: agrega retry/backoff ante 429/5xx (``_fetch_all_with_retry``).
        Sin esto, un corpus mediano falla en el forward chaining con un rate
        limit de OpenAlex (Nota 06, RAÍZ 3).

        Calcula el ``id`` canónico (D1) de cada citante antes de devolverlo,
        de modo que los consumidores de estas filas (``Forager``,
        ``compute_forward_scent``) pueden identificar los candidatos.

        Args:
            openalex_id: ID corto de OpenAlex (p. ej. ``W12345``).

        Returns:
            Lista de dicts con el schema canónico de filas del Corpus
            (misma estructura que produce ``_work_to_row`` + ``id`` calculado),
            con ``is_seed=False`` y provenance ``chaining_hop=1``.
        """
        from bib2graph.corpus import _compute_id

        filter_str = f"cites:{openalex_id}"
        fetched_at = datetime.now(UTC).isoformat()

        works, _, _ = self._fetch_all_with_retry(filter_str)
        rows: list[dict[str, Any]] = []
        for work in works:
            # La provenance se construye con chaining_hop=1 y source_kind
            # "chaining_forward" (ADR 0050 D2 #320).  Antes se sobreescribía
            # aquí con un ProvenanceEvent separado, pero `_work_to_row` ya
            # emite el evento correcto — la sobreescritura quedó obsoleta y
            # se eliminó.
            # ADR 0050 D2 (#320): chaining_forward → equation_id=None; el
            # origen semántico se declara con source_kind (no con un
            # pseudo-equation_id `chaining:forward:*`).
            row = _work_to_row(
                work,
                equation_id=None,
                fetched_at=fetched_at,
                is_seed=False,
                action="fetched",
                chaining_hop=1,
                source_tag="openalex",
                source_kind="chaining_forward",
            )
            # Calcular id canónico (D1', ADR 0036) para que Forager y compute_forward_scent
            # puedan identificar el candidato
            row["id"] = _compute_id(
                doi=row.get("doi"),
                source_id=row.get("source_id"),
                title=str(row.get("title") or ""),
                year=row.get("year"),
            )
            rows.append(row)
        return rows

    def fetch_dois_for(self, ids: list[str]) -> dict[str, str]:
        """Resuelve una lista de IDs de OpenAlex a sus DOIs.

        Batchea la consulta en lotes de hasta 100 IDs por request, usando el
        filtro ``openalex_id:W1|W2|...`` con ``select=id,doi``.  Reutiliza el
        retry/backoff de ``_fetch_all_with_retry`` para resiliencia ante 429/5xx.

        Diseñado para el ``OpenAlexEnricher`` (Hito 8a): mantiene la frontera
        núcleo/costura — el Source hace la I/O; el Enricher orquesta.

        Hito 8b (futuro): el mismo patrón sirve para resolver
        ``cited_by_id``; el Enricher solo necesita un método distinto o un
        argumento adicional.

        Args:
            ids: Lista de IDs cortos de OpenAlex (p. ej. ``["W12345", "W67890"]``).
                Se acepta con o sin prefijo URL; se normalizan a ID corto.

        Returns:
            Dict ``{openalex_id: doi}`` con los DOIs encontrados.  Los IDs
            sin DOI en OpenAlex simplemente no aparecen en el resultado.
        """
        if not ids:
            return {}

        normalized = [_oa_id_short(i) or i for i in ids]

        resultado: dict[str, str] = {}
        batch_size = 100

        for start in range(0, len(normalized), batch_size):
            lote = normalized[start : start + batch_size]
            filter_str = "openalex_id:" + "|".join(lote)

            # Usamos el cliente directamente con select acotado (id + doi)
            # en lugar de _fetch_all para no traer todos los campos.
            works = self._fetch_batch_select(filter_str, select="id,doi")

            for work in works:
                raw_id = work.get("id")
                raw_doi = work.get("doi")
                if raw_id and raw_doi:
                    short_id = _oa_id_short(raw_id)
                    doi = normalize_doi(raw_doi)
                    if short_id and doi:
                        resultado[short_id] = doi

        return resultado

    def fetch_dois_to_openalex_ids(self, dois: list[str]) -> dict[str, str]:
        """Resuelve una lista de DOIs a sus IDs cortos de OpenAlex (``W…``).

        Batchea la consulta en lotes de hasta 100 DOIs por request, usando el
        filtro ``doi:d1|d2|...`` con ``select=id,doi``.  Reutiliza el
        retry/backoff de ``_fetch_batch_select`` para resiliencia ante 429/5xx.

        Diseñado para ``service.resolve`` (ADR 0035): espeja la dirección
        INVERSA de ``fetch_dois_for`` (ids→dois) pero va en la dirección
        dois→source_id.  Mismo patrón de batching/select/retry/polite-pool.

        Normaliza los DOIs de entrada (minúsculas, sin prefijo URL) con
        ``normalize_doi`` antes de armar el filtro.  El dict resultado usa
        también el DOI normalizado como clave.

        DOIs no encontrados en OpenAlex simplemente no aparecen en el
        resultado (no son error).

        Args:
            dois: Lista de DOIs (con o sin prefijo URL, mayúsculas/minúsculas).

        Returns:
            Dict ``{doi_normalizado: source_id_corto}`` con los IDs encontrados.
            Los DOIs sin match en OpenAlex no aparecen en el resultado.
        """
        if not dois:
            return {}

        normalized_dois = [normalize_doi(d) for d in dois]
        valid_dois = [d for d in normalized_dois if d]

        if not valid_dois:
            return {}

        resultado: dict[str, str] = {}
        batch_size = 100

        for start in range(0, len(valid_dois), batch_size):
            lote = valid_dois[start : start + batch_size]
            filter_str = "doi:" + "|".join(lote)

            # Usamos el cliente directamente con select acotado (id + doi)
            # en lugar de _fetch_all para no traer todos los campos.
            works = self._fetch_batch_select(filter_str, select="id,doi")

            for work in works:
                raw_id = work.get("id")
                raw_doi = work.get("doi")
                if raw_id and raw_doi:
                    short_id = _oa_id_short(raw_id)
                    doi_norm = normalize_doi(raw_doi)
                    if short_id and doi_norm:
                        resultado[doi_norm] = short_id

        return resultado

    def fetch_works_by_ids(
        self,
        ids: list[str],
        *,
        source_kind: str | None = None,
        equation_id: str | None = None,
    ) -> Corpus:
        """Trae works completos de OpenAlex a partir de una lista de IDs.

        Batchea la consulta en lotes de hasta 100 IDs por request, usando el
        filtro ``openalex_id:W1|W2|...`` con ``select=_FIELDS`` (todos los
        campos del schema canónico).  Reutiliza ``_fetch_batch_select`` y
        el retry/backoff de la infraestructura existente.

        Los works resultantes se marcan como ``is_seed=False`` (son candidatos,
        no semillas de una ecuación) con ``curation_status=CANDIDATE`` y
        ``provenance[action="fetched_by_id"]``.

        IDs inexistentes en OpenAlex son simplemente omitidos sin error: el
        filtro OR devuelve solo los works encontrados.

        Las filas del ``Corpus`` retornado se ordenan por ``id`` canónico (D1)
        para garantizar determinismo entre corridas (ADR 0017).

        Args:
            ids: Lista de IDs de OpenAlex (p. ej. ``["W12345", "W67890"]``).
                Se acepta con o sin prefijo URL; se normalizan a ID corto.
            source_kind: ``"chaining_backward"`` marca los works como
                referencias forrajeadas (``chain --materialize``, ADR 0064):
                provenance ``action="fetched"``, ``chaining_hop=1``,
                ``source="chaining:backward"``.  ``"seed_equation"`` los marca
                como semillas de la ecuación ``equation_id`` (``seed
                --from-list``, ADR 0068): ``is_seed=True``, ``action="fetched"``.
                ``None`` (default) = evento ``fetched_by_id`` sin ``source_kind``.
            equation_id: Ecuación de procedencia; solo con
                ``source_kind="seed_equation"``.

        Returns:
            ``Corpus`` con los works encontrados.  Por defecto ``is_seed=False``,
            ``curation_status=CANDIDATE``, ``provenance[action="fetched_by_id"]``.
            Vacío si ningún ID es encontrado.
        """
        if not ids:
            table = pa.table(
                {col: [] for col in CORPUS_SCHEMA.names},
                schema=CORPUS_SCHEMA,
            )
            return Corpus.from_arrow(table)

        normalized = [_oa_id_short(i) or i for i in ids]

        fetched_at = datetime.now(UTC).isoformat()
        all_rows: list[dict[str, Any]] = []
        batch_size = 100

        for start in range(0, len(normalized), batch_size):
            lote = normalized[start : start + batch_size]
            filter_str = "openalex_id:" + "|".join(lote)
            works = self._fetch_batch_select(filter_str, select=_FIELDS)
            for work in works:
                if source_kind == "chaining_backward":
                    row = _work_to_row(
                        work,
                        equation_id=None,
                        fetched_at=fetched_at,
                        is_seed=False,
                        action="fetched",
                        chaining_hop=1,
                        source_tag="chaining:backward",
                        source_kind=source_kind,
                    )
                elif source_kind == "seed_equation":
                    row = _work_to_row(
                        work,
                        equation_id=equation_id,
                        fetched_at=fetched_at,
                        is_seed=True,
                        action="fetched",
                        source_kind=source_kind,
                    )
                else:
                    row = _work_to_row(
                        work,
                        equation_id="fetched_by_id",
                        fetched_at=fetched_at,
                        is_seed=False,
                        action="fetched_by_id",
                        # ADR 0050 D2 (#320): fetch_works_by_ids no es ni seed
                        # ni chain — source_kind queda None (default).
                    )
                all_rows.append(row)

        rows_with_ids = _rows_with_ids(all_rows)

        # Orden determinista por id canónico (ADR 0017)
        rows_with_ids.sort(key=lambda r: str(r.get(Col.ID, "")))

        if rows_with_ids:
            table = pa.Table.from_pylist(rows_with_ids, schema=CORPUS_SCHEMA)
        else:
            table = pa.table(
                {col: [] for col in CORPUS_SCHEMA.names},
                schema=CORPUS_SCHEMA,
            )
        return Corpus.from_arrow(table)

    def fetch_works_json(
        self,
        *,
        openalex_ids: list[str] | None = None,
        dois: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Works crudos (JSON, campos ``_FIELDS``) por id de OpenAlex y/o por DOI.

        Lotes de 100 por request (``openalex_id:…`` y ``doi:…``).  Los que no
        existen simplemente no vuelven.  Lo usa ``hydrate`` (ADR 0068) para
        completar campos faltantes sin reemplazar filas.
        """
        works: list[dict[str, Any]] = []
        for key, values in (
            ("openalex_id", [_oa_id_short(i) or i for i in openalex_ids or []]),
            ("doi", [d for d in (normalize_doi(x) for x in dois or []) if d]),
        ):
            unique = list(dict.fromkeys(values))
            for start in range(0, len(unique), 100):
                lote = unique[start : start + 100]
                works.extend(
                    self._fetch_batch_select(f"{key}:" + "|".join(lote), select=_FIELDS)
                )
        return works

    def _get_json(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        """GET con retry/backoff (misma política que ``seed``)."""

        def _fetch() -> dict[str, Any]:
            with self._client() as client:
                resp = client.get(path, params=params)
                resp.raise_for_status()
                data: dict[str, Any] = resp.json()
                return data

        return self._with_retry(_fetch)

    def search_titles(self, title: str, *, per_page: int = 5) -> list[dict[str, Any]]:
        """Candidatos para una cita libre: ``title.search`` sobre el título dado.

        Devuelve works con ``id``, ``doi``, ``display_name``,
        ``publication_year``, ``authorships`` y ``cited_by_count`` (lo que
        necesita el puntaje de ``sources.reflist.score_candidate``).  La
        puntuación de filtro de OpenAlex (``, : | ( ) " !``) se quita del
        título para no romper el parámetro ``filter``.
        """
        clean = re.sub(r'[,:|()"!*\\]+', " ", title)
        clean = re.sub(r"\s+", " ", clean).strip()
        if not clean:
            return []
        data = self._get_json(
            "/works",
            {
                "filter": f"title.search:{clean}",
                "per_page": per_page,
                "select": _TITLE_CANDIDATE_FIELDS,
            },
        )
        return list(data.get("results") or [])

    def search_authors(self, name: str, *, per_page: int = 5) -> list[dict[str, Any]]:
        """Candidatos de autor por nombre (``/authors?search=``), para desambiguar.

        Cada candidato trae ``id``, ``display_name``, ``orcid``, ``works_count``,
        ``cited_by_count`` y ``last_known_institutions``.  No elige: el usuario
        confirma (ADR 0068).
        """
        data = self._get_json(
            "/authors",
            {"search": name, "per_page": per_page, "select": _AUTHOR_FIELDS},
        )
        return list(data.get("results") or [])

    def institutions_found(self, kind: str, values: list[str]) -> set[str]:
        """Cuáles de estos ROR (``kind="ror"``, URL completa) o ids ``I…``
        (``kind="id"``) existen en OpenAlex. Una request por lote de 100."""
        found: set[str] = set()
        key = "ror" if kind == "ror" else "openalex_id"
        for start in range(0, len(values), 100):
            lote = values[start : start + 100]
            data = self._get_json(
                "/institutions",
                {
                    "filter": f"{key}:" + "|".join(lote),
                    "per_page": 100,
                    "select": "id,ror",
                },
            )
            for inst in data.get("results") or []:
                if kind == "ror":
                    ror = str(inst.get("ror") or "").lower()
                    if ror:
                        found.add(ror)
                else:
                    short = _oa_id_short(inst.get("id"))
                    if short:
                        found.add(short.upper())
        return found

    def authors_by_orcid(self, orcids: list[str]) -> dict[str, list[str]]:
        """``{orcid: [A…, …]}`` para los ORCID que OpenAlex conoce (lotes de 100).

        OpenAlex a veces parte a una persona en varios perfiles con el mismo
        ORCID: se devuelven **todos**, del de más obras al de menos (ADR 0076).
        """
        found: dict[str, list[tuple[int, str]]] = {}
        unique = list(dict.fromkeys(orcids))
        for start in range(0, len(unique), 100):
            lote = unique[start : start + 100]
            data = self._get_json(
                "/authors",
                {
                    "filter": "orcid:" + "|".join(lote),
                    "per_page": 200,
                    "select": "id,orcid,works_count",
                },
            )
            for author in data.get("results") or []:
                orcid = _oa_id_short(author.get("orcid"))
                short = _oa_id_short(author.get("id"))
                if orcid and short:
                    works = int(author.get("works_count") or 0)
                    found.setdefault(orcid.upper(), []).append((works, short))
        return {
            orcid: list(
                dict.fromkeys(a for _, a in sorted(hits, key=lambda h: (-h[0], h[1])))
            )
            for orcid, hits in found.items()
        }

    def _fetch_batch_select(
        self, filter_str: str, *, select: str
    ) -> list[dict[str, Any]]:
        """Recupera works de OpenAlex con un ``select`` acotado y retry/backoff.

        A diferencia de ``_fetch_all``, no pagina por cursor: está pensado
        para lotes de IDs (≤100) donde la respuesta cabe en una sola página.
        Reutiliza el retry/backoff via la lógica interna de ``_fetch_all_with_retry``
        adaptada para el parámetro ``select`` personalizado.

        Args:
            filter_str: Valor del parámetro ``filter`` de la API.
            select: Campos a traer (p. ej. ``"id,doi"``).

        Returns:
            Lista de objetos JSON retornados por la API.

        Raises:
            NetworkError: Si se agotan los reintentos con 429 o 504 (#306:
                mensaje accionable y ``subcode`` tipado, mismo tratamiento
                que ``_fetch_all_with_retry``).
            httpx.HTTPStatusError: Si se agotan los reintentos con otro
                código retryable.
        """
        last_exc: httpx.HTTPStatusError | httpx.TransportError | None = None
        for attempt in range(_RETRY_MAX_ATTEMPTS):
            try:
                with self._client() as client:
                    resp = client.get(
                        "/works",
                        params={
                            "filter": filter_str,
                            "select": select,
                            "per_page": 100,
                        },
                    )
                    resp.raise_for_status()
                    data: dict[str, Any] = resp.json()
                    return data.get("results") or []
            except TRANSIENT_ERRORS as exc:
                last_exc = exc  # H7: reintento con backoff
                time.sleep(_RETRY_BACKOFF_BASE * (2**attempt))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in _RETRY_STATUS_CODES:
                    last_exc = exc
                    wait = _RETRY_BACKOFF_BASE * (2**attempt)
                    time.sleep(wait)
                else:
                    _raise_auth_error(exc)
                    raise
        assert last_exc is not None
        # #306: mismo tratamiento que _fetch_all_with_retry/_fetch_page_with_retry.
        _raise_exhausted(last_exc)
        raise last_exc  # pragma: no cover  (_raise_exhausted nunca retorna)

    def _fetch_citing_pages(
        self,
        ids: list[str],
        *,
        max_per_paper: int | None = None,
        since: date | None = None,
        call_budget: CallBudget | None = None,
    ) -> tuple[dict[str, list[str]], dict[str, dict[str, Any]]]:
        """Núcleo compartido de paginación y atribución para los citantes en lote.

        Realiza el batcheo OR (≤50 IDs por request), la paginación con cursor,
        la atribución semilla-a-semilla y el presupuesto por semilla.  Conserva
        el objeto ``work`` completo de cada citante único, de modo que los
        llamadores pueden elegir descartarlo (``fetch_citing_batch``) o
        aprovecharlo (``fetch_citing_batch_with_works``).

        Args:
            ids: IDs cortos de OpenAlex ya normalizados (p. ej. ``["W111"]``).
            max_per_paper: Presupuesto máximo de citantes por semilla.
                ``None`` = sin tope.
            since: Filtrar citantes publicados desde esta fecha
                (``from_publication_date:YYYY-MM-DD`` en OpenAlex).  ``None``
                = sin filtro de fecha.
            call_budget: Tope de llamadas HTTP (#309, ``chain --budget N``).
                Antes de cada página se chequea ``call_budget.exhausted``: si
                ya está agotado, se **para limpio, sin reintentar** (ni
                siquiera se intenta la llamada) y se devuelve lo acumulado
                hasta ese punto.  ``None`` = sin tope (comportamiento actual).

        Returns:
            Tupla ``(attribution, works_map)`` donde:
            - ``attribution``: ``{seed_id: [citer_id, ...]}``, orden alfabético,
              acotado a ``max_per_paper``.
            - ``works_map``: ``{citer_id: work_json}`` con el objeto JSON completo
              (campos ``_FIELDS``) de cada citante distinto.  El último objeto
              visto gana si el mismo citante aparece en varias páginas (idempotente
              porque el JSON es el mismo).
        """
        batch_size = 50  # límite empírico de OpenAlex para OR en cites:

        result: dict[str, list[str]] = {}
        works_map: dict[str, dict[str, Any]] = {}

        for start in range(0, len(ids), batch_size):
            lote = ids[start : start + batch_size]
            lote_set = set(lote)
            batch_acc: dict[str, set[str]] = {tid: set() for tid in lote}

            filter_str = "cites:" + "|".join(lote)
            if since is not None:
                filter_str += f",from_publication_date:{since.isoformat()}"

            cursor: str = self._first_token()
            # #309: bandera de corte por budget agotado — el volcado del lote
            # (parcial hasta este punto) sigue ocurriendo abajo del ``with``;
            # solo se detiene la iteración de MÁS lotes tras este.
            budget_hit = False
            with self._client() as client:
                while True:
                    if max_per_paper is not None and all(
                        len(batch_acc[tid]) >= max_per_paper for tid in lote
                    ):
                        break

                    # Guardarraíl anti-footgun: si el budget ya está agotado,
                    # parar limpio ANTES de la llamada (ni siquiera se
                    # intenta, y por ende nunca se reintenta ante 429).
                    if call_budget is not None and call_budget.exhausted:
                        budget_hit = True
                        break

                    try:
                        page_works = self._fetch_page_with_retry(
                            client,
                            filter_str,
                            cursor=cursor,
                            call_budget=call_budget,
                        )
                    except (httpx.HTTPStatusError, httpx.TransportError):
                        # #309: si el budget se agotó a mitad de un fallo
                        # retryable (429/5xx), _fetch_page_with_retry deja de
                        # reintentar y propaga — aquí se traduce en "parar
                        # limpio, reportar parcial" en vez de tumbar el
                        # comando entero (el 429 "normal", con budget
                        # disponible, sigue reintentando como siempre).
                        if call_budget is not None and call_budget.exhausted:
                            budget_hit = True
                            break
                        raise
                    if page_works is None:
                        break  # pragma: no cover

                    works_list, next_cursor = page_works

                    for work in works_list:
                        citer_oa_id = _oa_id_short(work.get("id"))
                        if not citer_oa_id:
                            continue
                        ref_urls: list[str] = work.get("referenced_works") or []
                        citer_refs: set[str] = {
                            short
                            for r in ref_urls
                            if r and (short := _oa_id_short(r)) is not None
                        }
                        for tid in lote_set & citer_refs:
                            if (
                                max_per_paper is None
                                or len(batch_acc[tid]) < max_per_paper
                            ):
                                batch_acc[tid].add(citer_oa_id)
                        # Conservar el work JSON (último visto gana, es idempotente)
                        works_map[citer_oa_id] = work

                    if not next_cursor or not works_list:
                        break
                    if call_budget is not None and call_budget.exhausted:
                        budget_hit = True
                        break
                    cursor = next_cursor

            for tid in lote:
                existing = set(result.get(tid) or [])
                merged = existing | batch_acc[tid]
                if max_per_paper is not None:
                    result[tid] = sorted(merged)[:max_per_paper]
                else:
                    result[tid] = sorted(merged)

            if budget_hit:
                if call_budget is not None:
                    call_budget.mark_stopped()
                break

        return result, works_map

    def fetch_citing_batch(
        self,
        ids: list[str],
        *,
        max_per_paper: int | None = None,
        since: date | None = None,
        call_budget: CallBudget | None = None,
    ) -> dict[str, list[str]]:
        """Trae en lote los citantes de varios papers usando ``cites:W1|W2|...``.

        Reemplaza N llamadas individuales a ``fetch_citing`` (patrón N+1) por una
        sola request por lote (≤50 IDs, límite empírico de OpenAlex para OR en
        ``cites:``).  Preserva el retry/backoff de ``_fetch_all_with_retry``.

        **Presupuesto por semilla (anti-starvation):** pagina con cursor sobre el
        filtro OR del lote y, página a página, atribuye cada citante a las semillas
        objetivo cruzando ``references_id`` del citante con el set de IDs.  Lleva
        un contador por semilla y deja de paginar cuando TODAS las semillas del
        lote alcanzaron ``max_per_paper`` citantes (o se agota la paginación).
        Así la semilla más citada no consume el presupuesto de las demás.

        El filtro ``cites:W1|W2`` es un OR válido en la API de OpenAlex: devuelve
        todos los works que citan al menos uno de los IDs listados.

        Thin wrapper sobre ``_fetch_citing_pages`` que descarta el mapa de works
        para mantener la firma/contrato actual (usado por el ``OpenAlexEnricher``,
        Hito 8b).

        Args:
            ids: Lista de IDs cortos de OpenAlex (p. ej. ``["W111", "W222"]``).
                Se normalizan a ID corto internamente.
            max_per_paper: Presupuesto máximo de citantes a recolectar por semilla.
                ``None`` = sin tope (pagina todo).  Acota el fetch: cuando todas
                las semillas del lote alcanzan el tope, se detiene la paginación.
            call_budget: Tope de llamadas HTTP (#309, ``chain --budget N``).
                ``None`` = sin tope.

        Returns:
            Dict ``{seed_id: [citer_id, ...]}``.  Los citantes de cada semilla
            ya están atribuidos (cruzando ``references_id`` del citante) y
            acotados a ``max_per_paper``.  Los IDs de citantes son los IDs cortos
            de OpenAlex.  Orden determinista (alfabético).
        """
        if not ids:
            return {}
        normalized = [_oa_id_short(i) or i for i in ids]
        attribution, _ = self._fetch_citing_pages(
            normalized,
            max_per_paper=max_per_paper,
            since=since,
            call_budget=call_budget,
        )
        return attribution

    def work_to_row(
        self,
        work: dict[str, Any],
        *,
        equation_id: str | None,
        fetched_at: str,
        is_seed: bool = True,
        action: str = "fetched",
        chaining_hop: int | None = None,
        source_tag: str = "openalex",
        source_kind: str | None = None,
    ) -> dict[str, Any]:
        """Mapea un work de OpenAlex a la fila canónica (ADR 0053 D1.5).

        Contrato duck-typed que consume el ``Forager`` (en vez de importar
        ``_work_to_row``).  Envuelve ``_work_to_row``.
        """
        return _work_to_row(
            work,
            equation_id=equation_id,
            fetched_at=fetched_at,
            is_seed=is_seed,
            action=action,
            chaining_hop=chaining_hop,
            source_tag=source_tag,
            source_kind=source_kind,
        )

    def fetch_citing_batch_with_works(
        self,
        ids: list[str],
        *,
        max_per_paper: int | None = None,
        since: date | None = None,
        call_budget: CallBudget | None = None,
    ) -> tuple[dict[str, list[str]], dict[str, dict[str, Any]]]:
        """Como ``fetch_citing_batch`` pero conserva los objetos JSON completos.

        Misma lógica de paginación, atribución y presupuesto que
        ``fetch_citing_batch``, sin red extra: los works ya vienen en las
        páginas que se traen para la atribución.  Reutiliza ``_fetch_citing_pages``
        (no duplica la lógica).

        Diseñado para el forward chaining del ``Forager`` (#78, opción A1):
        permite materializar filas con metadata real (título/año/autores) en vez
        de placeholders ``[candidate:W...]``.

        Args:
            ids: Lista de IDs cortos de OpenAlex (p. ej. ``["W111", "W222"]``).
                Se normalizan a ID corto internamente.
            max_per_paper: Presupuesto máximo de citantes por semilla.
                ``None`` = sin tope.
            call_budget: Tope de llamadas HTTP (#309, ``chain --budget N``).
                Al agotarse, la paginación **para limpio sin reintentar** y
                devuelve la atribución/works acumulados hasta ese punto.
                ``None`` = sin tope (comportamiento actual).

        Returns:
            Tupla ``(attribution, works_map)``. ``attribution`` es
            ``{seed_id: [citer_id, ...]}`` en orden alfabético, idéntico al
            retorno de ``fetch_citing_batch`` con los mismos argumentos.
            ``works_map`` es ``{citer_id: work_json}`` con el objeto JSON
            completo (campos ``_FIELDS``: título, año, autores, referencias,
            etc.) de cada citante distinto traído en las páginas de la
            atribución.
        """
        if not ids:
            return {}, {}
        normalized = [_oa_id_short(i) or i for i in ids]
        return self._fetch_citing_pages(
            normalized,
            max_per_paper=max_per_paper,
            since=since,
            call_budget=call_budget,
        )

    def _fetch_page_with_retry(
        self,
        client: httpx.Client,
        filter_str: str,
        *,
        cursor: str,
        per_page: int = 100,
        call_budget: CallBudget | None = None,
    ) -> tuple[list[dict[str, Any]], str | None] | None:
        """Recupera una página de works con retry/backoff ante 429/5xx.

        Comparte la lógica de retry de ``_RETRY_MAX_ATTEMPTS`` y
        ``_RETRY_BACKOFF_BASE`` sin reimplementar el bucle de backoff.

        **Guardarraíl de budget (#309):** cada llamada HTTP (incluidos los
        reintentos) se registra en ``call_budget.record_call()`` si se pasa
        uno.  Si tras un fallo retryable (429/5xx) el budget queda agotado,
        **NO se reintenta** (ni se duerme el backoff): se propaga la
        excepción inmediatamente para que el llamador la vea como "se acabó
        el presupuesto a mitad de una página" en vez de seguir insistiendo.
        La guardia principal (no llamar más allá del budget) vive en
        ``_fetch_citing_pages``, que chequea ``call_budget.exhausted`` ANTES
        de cada llamada a este método; esta guardia interna cubre el caso
        borde de agotarse el budget en un reintento a mitad de una llamada
        ya iniciada.

        Args:
            client: Cliente httpx ya abierto (reutilizado para conexión persistente).
            filter_str: Valor del parámetro ``filter`` de la API.
            cursor: Cursor de paginación (``"*"`` para la primera página).
            per_page: Tamaño de página (máx. 100 en OpenAlex).
            call_budget: Tope de llamadas HTTP (#309).  ``None`` = sin tope.

        Returns:
            Tupla ``(works, next_cursor)`` si la página se obtuvo correctamente,
            o ``None`` si se agotaron los reintentos (este caso no debería ocurrir
            porque re-raise al agotar reintentos).

        Raises:
            NetworkError: Si se agotan los reintentos con 429 o 504, con mensaje
                accionable y ``subcode`` tipado (#306: mismo tratamiento que
                ``_fetch_all_with_retry``; este método es el camino que usa el
                batch citing de ``chain --direction forward``, que antes dejaba
                escapar el ``httpx.HTTPStatusError`` crudo y terminaba reportado
                como "error de conexión" genérico por el CLI).
            httpx.HTTPStatusError: Si se agotan los reintentos con otro código
                retryable (5xx distinto de 504), si el status no es retryable, o
                si el budget (#309) se agota tras un fallo retryable —caso que
                ``_fetch_citing_pages`` captura para parar limpio (parcial), sin
                reintentar ni llegar al CLI—.
        """
        last_exc: httpx.HTTPStatusError | httpx.TransportError | None = None
        for attempt in range(_RETRY_MAX_ATTEMPTS):
            try:
                if call_budget is not None:
                    call_budget.record_call()
                resp = client.get(
                    "/works",
                    params={
                        "filter": filter_str,
                        "select": _FIELDS,
                        "per_page": self._page_size(per_page),
                        **self._paging_params(cursor),
                    },
                )
                resp.raise_for_status()
                data: dict[str, Any] = resp.json()
                works: list[dict[str, Any]] = data.get("results") or []
                meta: dict[str, Any] = data.get("meta") or {}
                next_cursor = self._next_token(
                    cursor, works, meta, self._page_size(per_page)
                )
                return works, next_cursor
            except TRANSIENT_ERRORS as exc:
                # H7: ReadTimeout se reintenta con backoff como un 5xx.
                last_exc = exc
                if call_budget is not None and call_budget.exhausted:
                    raise
                time.sleep(_RETRY_BACKOFF_BASE * (2**attempt))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in _RETRY_STATUS_CODES:
                    last_exc = exc
                    # #309: budget agotado a mitad de un fallo retryable →
                    # parar limpio, SIN dormir el backoff ni reintentar.  Se
                    # re-raisea el httpx.HTTPStatusError crudo a propósito:
                    # ``_fetch_citing_pages`` lo captura para convertirlo en una
                    # parada limpia con resultado parcial (budget_stopped=True),
                    # sin llegar al CLI (por eso NO se traduce a NetworkError aquí).
                    if call_budget is not None and call_budget.exhausted:
                        raise
                    wait = _RETRY_BACKOFF_BASE * (2**attempt)
                    time.sleep(wait)
                else:
                    _raise_auth_error(exc)
                    raise
        assert last_exc is not None
        # #306: traducir 429/504 agotados a NetworkError accionable con
        # subcode tipado, igual que ``_fetch_all_with_retry``.  Antes de este
        # fix, este método (usado por el batch citing de forward chaining)
        # dejaba escapar el httpx.HTTPStatusError crudo; el CLI lo capturaba
        # con el except genérico de red y lo reportaba como "error de
        # conexión... reintenta", un misdiagnóstico peligroso para un agente
        # ante un rate-limit account-wide (induce a reintentar en loop).
        _raise_exhausted(last_exc)
        raise last_exc  # pragma: no cover  (_raise_exhausted nunca retorna)

    def load(self, path: str) -> Corpus:
        """Carga un export JSON de OpenAlex como ``Corpus``.

        Cada objeto del array JSON se trata como un Work de OpenAlex y se
        mapea al schema canónico con ``is_seed=True``.

        Args:
            path: Ruta al archivo JSON (array de Works).

        Returns:
            ``Corpus`` con los papers cargados.
        """
        from pathlib import Path

        data: list[dict[str, Any]] = json.loads(Path(path).read_text(encoding="utf-8"))
        fetched_at = datetime.now(UTC).isoformat()
        equation_id = "load"

        # R5: bulk-load — construir tabla Arrow de una vez en vez de N add_paper/clone.
        # ADR 0050 D2 (#320): `load` deja source_kind=None (default) — cargar
        # un archivo no es ni seed de ecuación ni citante forrajeado.
        rows = [
            _work_to_row(work, equation_id=equation_id, fetched_at=fetched_at)
            for work in data
        ]
        rows_with_ids = _rows_with_ids(rows)
        if rows_with_ids:
            table = pa.Table.from_pylist(rows_with_ids, schema=CORPUS_SCHEMA)
        else:
            table = pa.table(
                {col: [] for col in CORPUS_SCHEMA.names},
                schema=CORPUS_SCHEMA,
            )
        return Corpus.from_arrow(table)
