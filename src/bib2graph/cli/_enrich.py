"""cli._enrich — Helper de enriquecimiento en memoria (sin I/O de store).

Centraliza la lógica de enriquecimiento para que ``chain``, ``build`` y
``enrich`` compartan UNA sola implementación (fuente única, sin duplicar).

El helper opera sobre un ``Corpus`` ya en memoria, dentro de la transacción
existente de quien lo llama. NO abre ni cierra el store: eso es
responsabilidad del llamante.

Pasadas soportadas:
  - ``"refs_doi"``: resuelve ``references_id`` → ``references_doi`` (Hito 8a).
    Corre en ``chain`` (forrajeo puro), automática.
  - ``"cited_by"``: puebla ``cited_by_id`` de las semillas aceptadas (Hito 8b).
    Corre en ``build``, automática si hay seeds aceptadas; si no, no-op graceful.
  - ``"both"``: ambas pasadas (se usa en ``enrich`` standalone).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bib2graph.constants import DEFAULT_PROVIDER, Provider
from bib2graph.sources.registry import Capability, has

if TYPE_CHECKING:
    from bib2graph.corpus import Corpus
    from bib2graph.foraging.base import CallBudget


def enrich_corpus(
    corpus: Corpus,
    source: Any,
    *,
    max_citing: int | None = None,
    pass_name: str = "both",
    provider: Provider = DEFAULT_PROVIDER,
    warnings: list[str] | None = None,
    call_budget: CallBudget | None = None,
    ref_doi_cache: dict[str, str | None] | None = None,
) -> tuple[Corpus, dict[str, Any]]:
    """Enriquece el corpus en memoria con una o ambas pasadas del proveedor.

    Construye un ``OpenAlexEnricher`` con el ``source`` dado (duck-typed: usa
    ``fetch_dois_for`` y ``fetch_citing_batch``) y ejecuta la(s) pasada(s)
    indicadas.  Cada pasada verifica su capacidad en el registro
    (ADR 0053 D1.4): si el proveedor no la declara, la pasada se **omite con
    un warning** (nunca en silencio) en ``warnings``.  Extrae las métricas del Manifest del corpus resultado
    y las devuelve junto al corpus enriquecido.

    No abre store ni hace I/O de persistencia — eso es responsabilidad
    del llamante (chain/build/enrich).

    Args:
        corpus: Corpus en memoria sobre el que operar.
        source: ``Source`` ya instanciada y configurada (la del ``provider``).
            La misma que el comando ya creó para chaining o build.
        max_citing: Tope de citantes por semilla para la pasada ``cited_by``.
            ``None`` = sin tope.  Ignorado en ``refs_doi``.
        pass_name: Pasada(s) a ejecutar.
            ``"refs_doi"`` = solo Pasada 1 (resuelve DOIs de referencias).
            ``"cited_by"`` = solo Pasada 2 (puebla citantes de seeds aceptadas).
            ``"both"`` = ambas en orden (Pasada 1 → Pasada 2).  Default.
        provider: Proveedor del ``source``; decide qué pasadas están
            disponibles.  Default ``openalex`` (todas).
        warnings: Lista donde se agregan los avisos de pasadas omitidas por
            capacidad faltante.  ``None`` = no se recolectan (igual se omite).
        call_budget: Contador/tope de requests de la pasada ``refs_doi``
            (un request por lote de 100 ids).  ``None`` = sin tope ni conteo.
        ref_doi_cache: Caché del mapeo parcial ref→DOI (ADR 0057), de entrada
            y salida: la pasada ``refs_doi`` lo lee y lo deja, en el lugar,
            con lo de las filas aún incompletas.  El llamador lo persiste.
            ``None`` = sin caché.

    Returns:
        Tupla ``(corpus_enriquecido, metricas)`` donde ``metricas`` es un
        dict con un subconjunto de:
          - ``refs_resolved`` (int): referencias resueltas a DOI.
          - ``refs_total_unique`` (int): total de references_id únicos.
          - ``refs_requested`` / ``refs_reused`` / ``refs_requests`` /
            ``refs_pending`` (int): refs pedidas ahora, reutilizadas del
            mapeo persistido, requests HTTP hechos y refs sin intentar por
            budget (incremental, N2).
          - ``citing_new`` (int): nuevos citantes añadidos a cited_by_id.
          - ``citing_targets`` (int): seeds aceptadas procesadas en pasada 2.
        Solo aparecen las claves de las pasadas que se ejecutaron.

    Raises:
        httpx.HTTPError: Si falla la conexión a OpenAlex (propagado).
        ValueError: Si ``pass_name`` no es ``"refs_doi"``, ``"cited_by"``
            ni ``"both"``.
    """
    from bib2graph.enrichers.openalex import OpenAlexEnricher

    if pass_name not in ("refs_doi", "cited_by", "both"):
        raise ValueError(
            f"pass_name desconocido: {pass_name!r}. "
            "Usá 'refs_doi', 'cited_by' o 'both'."
        )

    enricher = OpenAlexEnricher(
        source,
        max_citing_per_paper=max_citing,
        provider_name=provider.value,
        call_budget=call_budget,
        ref_doi_cache=ref_doi_cache,
    )

    run_refs = pass_name in ("refs_doi", "both")
    run_cited_by = pass_name in ("cited_by", "both")
    for wanted, capability, label in (
        (run_refs, Capability.ENRICH_REFS_DOI, "refs_doi"),
        (run_cited_by, Capability.ENRICH_CITED_BY, "cited_by"),
    ):
        if wanted and not has(provider, capability) and warnings is not None:
            warnings.append(
                f"Pasada de enriquecimiento '{label}' omitida: el proveedor "
                f"'{provider.value}' no soporta la capacidad "
                f"'{capability.value}'."
            )
    run_refs = run_refs and has(provider, Capability.ENRICH_REFS_DOI)
    run_cited_by = run_cited_by and has(provider, Capability.ENRICH_CITED_BY)

    enriched = corpus
    if run_refs:
        enriched = enricher.enrich_references_doi(enriched)
    if run_cited_by:
        enriched = enricher.enrich_cited_by(enriched)

    metrics = _extract_metrics(enriched)
    return enriched, metrics


def _extract_metrics(corpus: Corpus) -> dict[str, Any]:
    """Extrae métricas de enriquecimiento del Manifest del corpus.

    Recorre ``corpus.manifest.enrichers`` buscando las entradas de las
    pasadas 1 (``openalex_references_doi``) y 2 (``<provider>_cited_by``).
    Devuelve un dict con solo las claves presentes.

    Args:
        corpus: Corpus enriquecido (con el Manifest actualizado por el Enricher).

    Returns:
        Dict con claves ``refs_resolved``, ``refs_total_unique``, ``citing_new``
        y/o ``citing_targets`` según las pasadas ejecutadas.
    """
    enricher_refs = corpus.manifest.enrichers
    metrics: dict[str, Any] = {}

    doi_entry = next(
        (e for e in enricher_refs if e.name == "openalex_references_doi"), None
    )
    if doi_entry is not None:
        metrics["refs_resolved"] = int(doi_entry.params.get("resolved", 0))
        metrics["refs_total_unique"] = int(doi_entry.params.get("total_unique_refs", 0))
        for key in ("requested", "reused", "requests", "pending"):
            metrics[f"refs_{key}"] = int(doi_entry.params.get(key, 0))

    # ``<provider>_cited_by`` (#344); los manifests viejos traen
    # ``openalex_cited_by`` y siguen coincidiendo con el sufijo.
    cb_entry = next((e for e in enricher_refs if e.name.endswith("_cited_by")), None)
    if cb_entry is not None:
        metrics["citing_new"] = int(cb_entry.params.get("resolved", 0))
        metrics["citing_targets"] = int(cb_entry.params.get("total", 0))

    return metrics
