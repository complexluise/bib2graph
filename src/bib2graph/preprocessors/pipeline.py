"""preprocessors.pipeline — Punto de entrada único de la pipeline de preprocesamiento automático.

Orquesta normalize + dedup_authors + dedup_keywords sobre el corpus completo
ya mergeado.  Módulo neutral: sin I/O, sin Click, sin red.

Callers:
  - ``cli._ingest`` (ingesta: seed / chain / seed_from_bib)
  - ``service.snapshot`` (restore)

Ambas rutas importan ``normalize_and_dedup`` y los umbrales **desde aquí**,
garantizando que no pueden diverger (issue #175, ADR 0031).

Fuente única:
  ``THRESHOLD_AUTHORS`` y ``THRESHOLD_KEYWORDS`` son la fuente canónica.  No
  dupliques estos valores en ningún otro módulo; impórtalos desde aquí.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bib2graph.corpus import Corpus

#: Umbral de similitud para deduplicar variantes de autores.
#: ``rapidfuzz.fuzz.token_sort_ratio`` >= ``THRESHOLD_AUTHORS * 100`` → colapso.
THRESHOLD_AUTHORS: float = 0.92

#: Umbral de similitud para deduplicar variantes de keywords.
#: ``rapidfuzz.fuzz.token_sort_ratio`` >= ``THRESHOLD_KEYWORDS * 100`` → colapso.
THRESHOLD_KEYWORDS: float = 0.90


#: Versión de la semántica de ``normalize_and_dedup``.  Súbela si cambia lo que
#: la pipeline hace con una fila (normalize, dedup, DOI): invalida la marca de
#: punto fijo de los stores (ADR 0071) y fuerza una ingesta completa.
INGEST_PIPELINE_VERSION = "1"

#: Clave de ``store_meta`` con la marca de punto fijo de la ingesta (ADR 0071).
INGEST_STAMP_KEY = "ingest_fixpoint"


def ingest_stamp(fingerprint: tuple[int, ...]) -> str:
    """Marca de punto fijo: huella del carril + todo lo que define la pipeline.

    Si cambia la versión de bib2graph, de rapidfuzz, un umbral o
    ``INGEST_PIPELINE_VERSION``, la marca deja de coincidir y la próxima
    ingesta es completa (ADR 0071).
    """
    import importlib.metadata
    import json

    def _version(dist: str) -> str:
        try:
            return importlib.metadata.version(dist)
        except Exception:
            return "unknown"

    return json.dumps(
        {
            "fingerprint": ":".join(str(x) for x in fingerprint),
            "pipeline": INGEST_PIPELINE_VERSION,
            "bib2graph": _version("bib2graph"),
            "rapidfuzz": _version("rapidfuzz"),
            "thresholds": [THRESHOLD_AUTHORS, THRESHOLD_KEYWORDS],
        },
        sort_keys=True,
    )


def normalize_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """``Preprocessor.normalize`` fila a fila + la normalización de DOI de ``from_arrow``.

    Es lo que ``normalize_and_dedup`` le hace a cada fila antes del dedup
    (ADR 0071): ``normalize_row`` y ``normalize_doi`` sobre ``doi`` (los ids no
    se re-anclan, como ``Corpus.from_arrow``).
    """
    from bib2graph.constants import Col, normalize_doi
    from bib2graph.preprocessors.normalize import normalize_row

    out = []
    for row in rows:
        new = normalize_row(row)
        doi = new.get(Col.DOI)
        new[Col.DOI] = normalize_doi(doi if isinstance(doi, str) else None)
        out.append(new)
    return out


def normalize_and_dedup(
    corpus: Corpus,
    *,
    applied_at: datetime | None = None,
) -> Corpus:
    """Aplica normalize + dedup_authors + dedup_keywords al corpus.

    Punto de entrada único para la ingesta automática.  Se llama DESPUÉS de
    ``Corpus.merge`` (corpus ya completo = existing + incoming), garantizando
    deduplicación cross-biblioteca: el dedup ve toda la biblioteca acumulada,
    no solo el lote entrante.

    Idempotente en contenido: re-correr sobre el mismo corpus produce el
    mismo resultado (las tres operaciones son idempotentes).

    El thesaurus NO se aplica aquí; es un paso explícito del usuario
    (``b2g build --thesaurus``).

    Args:
        corpus: Corpus de entrada (no muta; semántica de valor).
            Debe ser el corpus COMPLETO ya mergeado (existing + incoming).
        applied_at: Timestamp de la operación para el ``PreprocRef``.  La
            frontera CLI inyecta un único ``datetime.now(UTC)`` por
            invocación (R2).  Si ``None``, se usa ``datetime.now(UTC)``
            (para uso como librería independiente).

    Returns:
        Nuevo Corpus normalizado y deduplicado.
    """
    from bib2graph.preprocessors.dedup import deduplicate_authors, deduplicate_keywords
    from bib2graph.preprocessors.preprocessor import Preprocessor

    ts = applied_at if applied_at is not None else datetime.now(UTC)
    preprocessor = Preprocessor()

    result = preprocessor.normalize(corpus, applied_at=ts)
    result = deduplicate_authors(result, threshold=THRESHOLD_AUTHORS)
    result = deduplicate_keywords(result, threshold=THRESHOLD_KEYWORDS)

    return result
