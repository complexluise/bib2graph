"""foraging.forager — ``Forager``: orquesta el chaining sobre un Source.

El Forager rankea candidatos por *information scent* bibliométrico usando
funciones puras de ``scent.py`` (R4, ADR 0020/0022):

- **Backward**: score = nº de corpus-papers que listan al candidato en
  ``references_id`` (acoplamiento hacia atrás).  Los IDs backward NO se
  materializan como filas del corpus; salen en ``RankedCandidates.observed_refs``
  para que el comando CLI los persista en ``referenced_but_not_fetched`` (#54,
  opción B).  El ranking backward SIGUE en ``RankedCandidates.ranking``.
- **Forward** (fix forward-scent, Wohlin): score = citación directa al corpus.
    corpus_ids = {Pi.id | Pi.source_id : Pi ∈ corpus}
    forward_score(Y) = |{ref ∈ Y.references_id : ref ∈ corpus_ids}|
  Robusto ante corpus con ``references_id`` ralas (estado común tras un seed
  sin enriquecimiento); el acoplamiento bibliográfico puro degeneraba a 0.
  Los candidatos forward SÍ se materializan como filas del corpus.
- **Co-citación (ADR 0048, #270)**: la pasada forward, de paso, puebla
  ``cited_by_id`` de las semillas alcanzadas (la atribución citante→semilla
  ya se trae para el scent; cero red extra).  Deja listo el insumo del
  ``CoCitationProjector`` (ADR 0014, no se toca) sin requerir ``enrich`` ni
  curación previa.  Ver ``Forager._build_seed_cited_by_updates``.

Solo él toca la red (a través del ``Source`` inyectado).  El núcleo de
scent es puro.  ``explain_candidate`` fue **eliminado** (R4, ADR 0022).
``_build_backward_candidate_row`` fue **eliminado** (#54): ya no se fabrica
ninguna fila-fantasma para candidatos backward.
``_build_forward_candidate_row`` fue **eliminado** (#78, opción A1): el forward
materializa metadata real vía ``fetch_citing_batch_with_works`` +
``source.work_to_row`` (cero red extra: los works viajan en las mismas páginas de
atribución).

``depth > 1`` lanza ``NotImplementedError`` claro (decisión e=A, ADR 0008).

Forward chaining requiere que el ``source`` tenga ``fetch_citing_batch``.
Si el source no lo tiene, falla ruidoso.

El forward chaining opera **sobre todas las semillas** (``is_seed=True``),
independientemente de su ``curation_status``.  El chaining corre antes de la
curación (ciclo: SEEDED → FORAGED → curación); restringir a ``accepted``
bloquearía el camino feliz ``b2g seed`` + ``b2g chain`` (las semillas nacen
``candidate``).  La restricción a ``accepted`` es del Enricher (post-curación).
``max_citing_per_paper`` acota el fetch por semilla.

Ver docs/API.md §5.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pyarrow as pa

from bib2graph.constants import DEFAULT_PROVIDER, Col
from bib2graph.corpus import Corpus, _rows_with_ids
from bib2graph.foraging.base import (
    CallBudget,
    Direction,
    GrowthPreview,
    RankedCandidates,
)
from bib2graph.foraging.scent import rank_candidates
from bib2graph.schemas import CORPUS_SCHEMA

#: Semillas por pedido de citantes (límite empírico de OpenAlex para el OR de
#: ``cites:``).  El forward avanza lote a lote para poder reanudar y mostrar
#: progreso por semilla (ADR 0076).
FORWARD_CHUNK = 50


def _make_empty_corpus() -> Corpus:
    """Corpus vacío con schema canónico."""
    return Corpus.from_arrow(
        pa.table(
            {col: [] for col in CORPUS_SCHEMA.names},
            schema=CORPUS_SCHEMA,
        )
    )


def _extract_seed_ids(
    corpus_rows: list[dict[str, Any]],
    *,
    origin_ids: set[str] | None = None,
) -> list[str]:
    """Extrae los source_id de las semillas del corpus (opcionalmente acotadas).

    El forward chaining corre antes de la curación (ciclo: SEEDED → FORAGED
    → curación); las semillas nacen con ``curation_status="candidate"`` y el
    paso de curación es posterior.  Restringir a ``accepted`` rompería el
    camino feliz ``b2g seed`` + ``b2g chain``.  La restricción a ``accepted``
    es responsabilidad del Enricher (post-curación, Hito 8b), no del Forager.

    Las no-semillas (candidatos traídos por chaining anterior, con
    ``is_seed=False``) sí se omiten: solo las semillas originales se forrajean.

    Args:
        corpus_rows: Filas del corpus como dicts.
        origin_ids: Si se pasa (#309, ``chain --ids``/``--top``/``--scope``),
            acota el resultado a las semillas cuyo ``id`` o ``source_id`` esté
            en este set — la unidad escopada del forrajeo.  ``None`` (default)
            preserva el comportamiento actual: todas las semillas.

    Returns:
        Lista de source_ids (IDs del motor de extracción) de las semillas
        (acotadas por ``origin_ids`` si se pasó), en orden de aparición
        (determinista).
    """
    result: list[str] = []
    for row in corpus_rows:
        if not (row.get(Col.IS_SEED) and row.get(Col.SOURCE_ID)):
            continue
        if origin_ids is not None:
            row_id = row.get(Col.ID)
            row_source_id = row.get(Col.SOURCE_ID)
            if str(row_id) not in origin_ids and str(row_source_id) not in origin_ids:
                continue
        result.append(str(row[Col.SOURCE_ID]))
    return result


def _estimate_forward_from_cited_by_detail(
    corpus_rows: list[dict[str, Any]],
    origin_rows: list[dict[str, Any]] | None = None,
) -> tuple[int, bool, int]:
    """Versión de diagnóstico que devuelve también el total sin cap.

    Args:
        corpus_rows: Filas del corpus completo como dicts (``to_pylist()``).
            Se usa para construir ``corpus_ids`` (exclusión de candidatos ya
            presentes) — SIEMPRE el corpus completo, sin importar el scoping,
            para no re-proponer papers que ya están en cualquier parte del
            corpus.
        origin_rows: Filas de origen (#309, unidad escopada): solo se cuenta
            el ``cited_by_id`` de estas filas.  ``None`` (default) = usa
            ``corpus_rows`` completo (comportamiento actual sin cambios).

    Returns:
        Tupla ``(count_capped_placeholder, available, total_uncapped)``
        donde ``total_uncapped`` es el conteo antes de aplicar cualquier cap.
        (El cap lo aplica el llamador; aquí siempre devuelve el total completo.)
    """
    corpus_ids: set[str] = set()
    for row in corpus_rows:
        id_val = row.get(Col.ID)
        source_id_val = row.get(Col.SOURCE_ID)
        if id_val:
            corpus_ids.add(str(id_val))
        if source_id_val:
            corpus_ids.add(str(source_id_val))

    rows_for_cited_by = origin_rows if origin_rows is not None else corpus_rows
    candidate_ids: set[str] = set()
    has_cited_by_data = False
    for row in rows_for_cited_by:
        cited_by = row.get(Col.CITED_BY_ID)
        if not cited_by or not isinstance(cited_by, list):
            continue
        has_cited_by_data = True
        for cid in cited_by:
            if cid and isinstance(cid, str) and cid not in corpus_ids:
                candidate_ids.add(cid)

    if not has_cited_by_data:
        return 0, False, 0

    total = len(candidate_ids)
    return total, True, total


def _filter_rows_to_origin(
    corpus_rows: list[dict[str, Any]],
    origin_ids: set[str] | None,
) -> list[dict[str, Any]]:
    """Filtra filas del corpus a las que son "origen" del chaining (#309).

    Una fila es origen si su ``id`` o ``source_id`` está en ``origin_ids``.
    Vista pura, no muta ``corpus_rows``.

    Args:
        corpus_rows: Filas del corpus completo.
        origin_ids: Set de ids/source_ids a los que acotar.  ``None`` =
            sin acotar (devuelve ``corpus_rows`` tal cual — comportamiento
            actual, todas las filas son origen).

    Returns:
        Subconjunto de ``corpus_rows`` cuyo id o source_id está en
        ``origin_ids``, o ``corpus_rows`` completo si ``origin_ids`` es
        ``None``.
    """
    if origin_ids is None:
        return corpus_rows
    result = []
    for row in corpus_rows:
        row_id = row.get(Col.ID)
        row_source_id = row.get(Col.SOURCE_ID)
        if str(row_id) in origin_ids or str(row_source_id) in origin_ids:
            result.append(row)
    return result


def _compute_backward_scent_scoped(
    corpus_rows: list[dict[str, Any]],
    origin_rows: list[dict[str, Any]],
) -> dict[str, float]:
    """Como ``compute_backward_scent`` pero solo cuenta referencias de ``origin_rows``.

    Reimplementa el cuerpo de ``compute_backward_scent`` (en vez de acotar su
    entrada directamente) porque la exclusión de candidatos ya presentes debe
    hacerse contra el **corpus completo** (``corpus_rows``), no solo contra las
    filas origen — de lo contrario un candidato que ya está en el corpus, pero
    fuera del subconjunto escopeado, se re-propondría como si fuera nuevo.

    Args:
        corpus_rows: Filas del corpus completo (para la exclusión).
        origin_rows: Filas origen (#309): solo estas cuentan como fuente de
            ``references_id`` para el scent backward.

    Returns:
        Dict ``{candidate_id: score}`` igual que ``compute_backward_scent``,
        pero el score solo cuenta papers-origen que referencian al candidato.
    """
    from bib2graph.networks.projectors import collect_item_to_papers

    corpus_ids: set[str] = set()
    for row in corpus_rows:
        id_val = row.get(Col.ID)
        source_id_val = row.get(Col.SOURCE_ID)
        if id_val:
            corpus_ids.add(str(id_val))
        if source_id_val:
            corpus_ids.add(str(source_id_val))

    ref_to_papers = collect_item_to_papers(origin_rows, Col.ID, Col.REFERENCES_ID)

    return {
        ref_id: float(len(set(papers)))
        for ref_id, papers in ref_to_papers.items()
        if ref_id not in corpus_ids
    }


# Materialización del backward (ADR 0064, #435)

#: IDs por request al traer referencias por ID (límite del filtro OR de OpenAlex).
MATERIALIZE_BATCH = 100


def select_backward_to_materialize(
    ranked: RankedCandidates, *, min_scent: float = 1.0
) -> list[tuple[str, float]]:
    """Elige qué referencias backward incorporar (``chain --materialize``).

    Solo las observadas por el backward (``observed_refs``; en ``both`` los
    citantes forward ya vienen materializados) con ``scent >= min_scent``, en
    el orden del ranking (ya acotado por ``max_candidates``).

    Args:
        ranked: Resultado de ``Forager.chain``.
        min_scent: Umbral de scent backward (nº de papers-origen que la citan).

    Returns:
        Lista ``(ref_id, scent)`` en orden de ranking.
    """
    observed = set(ranked.observed_refs)
    return [
        (ref_id, scent)
        for ref_id, scent in ranked.ranking
        if ref_id in observed and scent >= min_scent
    ]


def materialize_backward(
    source: Any,
    ref_ids: list[str],
    *,
    call_budget: CallBudget | None = None,
) -> tuple[Corpus, int]:
    """Trae por ID las referencias elegidas y las marca ``chaining_backward``.

    Un request por lote de ``MATERIALIZE_BATCH`` IDs; cada lote cuenta una
    llamada contra ``call_budget``.  Al agotarse, para limpio: lo no pedido
    queda registrado en ``referenced_but_not_fetched`` para otra corrida.

    Args:
        source: ``Source`` con ``fetch_works_by_ids(ids, *, source_kind=...)``.
        ref_ids: IDs a traer, en orden de prioridad.
        call_budget: Contador/tope compartido (``chain --budget``).

    Returns:
        ``(corpus, attempted)``: las filas traídas (candidatas, no semillas,
        provenance ``chaining:backward``) y cuántos IDs se llegaron a pedir.
    """
    corpus = _make_empty_corpus()
    attempted = 0
    for start in range(0, len(ref_ids), MATERIALIZE_BATCH):
        if call_budget is not None and call_budget.exhausted:
            break
        chunk = ref_ids[start : start + MATERIALIZE_BATCH]
        fetched = source.fetch_works_by_ids(chunk, source_kind="chaining_backward")
        if call_budget is not None:
            call_budget.record_call()
        attempted += len(chunk)
        corpus = corpus.merge(fetched) if len(corpus) else fetched
    return corpus, attempted


class Forager:
    """Orquesta el chaining sobre un Source, rankeando candidatos por scent.

    El scent mide el acoplamiento bibliométrico (ADR 0020/0022, R4):
    backward = cuántos corpus-papers listan al candidato en sus referencias;
    forward = cuántos corpus-papers cita el candidato directamente (citación
    directa al corpus, Wohlin; robusto ante ``references_id`` ralas en el corpus).

    El forward chaining opera sobre **todas las semillas** (``is_seed=True``,
    sin filtrar por ``curation_status``) y usa batcheo OR
    (``fetch_citing_batch``, ≤50 IDs/lote) para eliminar el patrón N+1.

    Uso::

        forager = Forager(OpenAlexSource(email="yo@example.com"), depth=1)
        preview = forager.preview(corpus)
        ranked = forager.chain(corpus)
        corpus_expandido = corpus.merge(ranked.corpus)

    Attributes:
        source: ``Source`` inyectado (``OpenAlexSource`` u otro compatible).
        depth: Profundidad de chaining; solo 1 está implementado.
        max_candidates: Tope de candidatos en el ranking; ``None`` = sin límite.
        max_citing_per_paper: Presupuesto de citantes por semilla en el forward
            chaining; ``None`` = sin tope.
        origin_ids: Unidad escopada (#309): si no es ``None``, acota los
            "papers origen" del chaining (semillas forward, base backward) a
            este set de ids/source_ids.  ``None`` = comportamiento actual sin
            cambios (todas las semillas/todo el corpus).
        call_budget: Tope de llamadas HTTP compartido con el ``source`` (#309,
            ``chain --budget N``).  ``None`` = sin tope (default).
    """

    def __init__(
        self,
        source: Any,
        *,
        depth: int = 1,
        max_candidates: int | None = None,
        max_citing_per_paper: int | None = 50,
        origin_ids: set[str] | None = None,
        call_budget: CallBudget | None = None,
        skip_seed_ids: set[str] | None = None,
    ) -> None:
        """Inicializa el Forager.

        Args:
            source: ``Source`` con acceso a la API externa.  Para forward
                chaining debe tener ``fetch_citing_batch``.
            depth: Profundidad de chaining (solo 1 implementado).
            max_candidates: Tope de candidatos en el ranking (``None`` = sin
                límite).
            max_citing_per_paper: Presupuesto de citantes por semilla para el
                forward chaining.  Default 50 (acota el fetch por semilla, no
                solo trunca el resultado).  Pasar ``None`` para sin tope.
            origin_ids: Unidad escopada del forrajeo (#309): acota qué
                papers cuentan como origen (semillas forward / base backward)
                a este set de ``id``/``source_id``.  ``None`` (default) =
                comportamiento actual: todas las semillas.
            call_budget: ``CallBudget`` compartido para topar llamadas HTTP
                (#309, ``chain --budget N``).  Al agotarse, el forward
                chaining para limpio SIN reintentar y devuelve lo
                materializado hasta ese punto.  ``None`` (default) = sin tope.
            skip_seed_ids: ``source_id`` de semillas que el forward NO consulta
                porque una corrida anterior cortada por ``--budget`` ya las
                forrajeó (reanudación, ADR 0076).  ``None`` = ninguna.

        Raises:
            NotImplementedError: Si ``depth > 1``.
        """
        if depth > 1:
            raise NotImplementedError(
                f"Forager: profundidad {depth} no implementada. "
                "depth > 1 es futuro (v0.3+). Usa depth=1."
            )
        self._source = source
        self._depth = depth
        self._max_candidates = max_candidates
        self._max_citing_per_paper = max_citing_per_paper
        self._origin_ids = origin_ids
        self._call_budget = call_budget
        self._skip_seed_ids = set(skip_seed_ids or ())
        # Estado de la última pasada forward (ADR 0076): semillas completas,
        # pendientes (no consultadas o cortadas por --budget) y salteadas.
        self._forward_done: list[str] = []
        self._forward_pending: list[str] = []
        self._forward_skipped = 0

    def preview(
        self,
        corpus: Corpus,
        *,
        direction: Direction = "both",
    ) -> GrowthPreview:
        """Estima cuántos papers nuevos agregaría un chaining.

        Opera **solo localmente, sin red**.  No realiza ninguna llamada a la
        API en ninguna dirección.

        - **Backward**: estimación exacta desde ``references_id`` local.
        - **Forward** (dos casos):
          - Si el corpus tiene ``cited_by_id`` poblado (pasó por ``b2g enrich``),
            se cuentan los IDs únicos en ``cited_by_id`` que aún no están en el
            corpus — estimación local exacta sin red.
          - Si ``cited_by_id`` está vacío (corpus recién sembrado), el conteo
            forward no es estimable sin red; ``forward_requires_fetch=True``
            y ``by_direction["forward"]`` vale ``0``.

        Si el ``Forager`` se construyó con ``origin_ids`` (#309, unidad
        escopada de ``chain --ids``/``--top``/``--scope``), la estimación se
        acota a los papers origen indicados: backward cuenta solo las
        ``references_id`` de esos papers; forward cuenta solo el
        ``cited_by_id`` de esas semillas.

        NO muta el corpus de entrada.

        Args:
            corpus: Corpus actual (semillas + curados).
            direction: ``'backward'``, ``'forward'`` o ``'both'``.

        Returns:
            ``GrowthPreview`` con la estimación de crecimiento local.
            Cuando ``forward_requires_fetch`` es ``True``, ``estimated_new``
            refleja solo el crecimiento estimable localmente (backward).
        """
        rows = corpus.to_arrow().to_pylist()
        origin_rows = _filter_rows_to_origin(rows, self._origin_ids)
        by_direction: dict[str, int] = {}
        forward_requires_fetch = False
        forward_from_cited_by = False
        capped_by_max = False

        if direction in ("backward", "both"):
            bwd_uncapped = _compute_backward_scent_scoped(rows, origin_rows)
            bwd_total = len(bwd_uncapped)
            if self._max_candidates is not None and bwd_total > self._max_candidates:
                by_direction["backward"] = self._max_candidates
                capped_by_max = True
            else:
                by_direction["backward"] = bwd_total

        if direction in ("forward", "both"):
            fwd_total, fwd_local, _ = _estimate_forward_from_cited_by_detail(
                rows, origin_rows
            )
            if fwd_local:
                # cited_by_id disponible localmente: estimación sin red.
                if (
                    self._max_candidates is not None
                    and fwd_total > self._max_candidates
                ):
                    by_direction["forward"] = self._max_candidates
                    capped_by_max = True
                else:
                    by_direction["forward"] = fwd_total
                forward_from_cited_by = True
            else:
                # cited_by_id vacío: el forward requiere fetch.
                by_direction["forward"] = 0
                forward_requires_fetch = True

        estimated_new = sum(by_direction.values())
        return GrowthPreview(
            estimated_new=estimated_new,
            by_direction=by_direction,
            direction=direction,
            forward_requires_fetch=forward_requires_fetch,
            forward_from_cited_by=forward_from_cited_by,
            capped_by_max=capped_by_max,
        )

    def backward_ranking(self, corpus: Corpus) -> list[tuple[str, float]]:
        """Ranking backward local (sin red), acotado por origen y ``max_candidates``.

        Es el mismo ranking que ``chain(direction="backward")`` usaría; sirve
        para que ``chain --preview --materialize`` estime cuántas referencias
        se traerían (ADR 0064).
        """
        rows = corpus.to_arrow().to_pylist()
        origin_rows = _filter_rows_to_origin(rows, self._origin_ids)
        return rank_candidates(
            _compute_backward_scent_scoped(rows, origin_rows),
            max_candidates=self._max_candidates,
        )

    def chain(
        self,
        corpus: Corpus,
        *,
        direction: Direction = "both",
        since: date | None = None,
    ) -> RankedCandidates:
        """Computa candidatos rankeados por *information scent*.

        **Opción B (#54):** los candidatos backward NO se materializan como
        filas del corpus — sus IDs salen en ``RankedCandidates.observed_refs``
        para que el comando CLI los persista en ``referenced_but_not_fetched``.
        El ranking backward SIGUE presente en ``RankedCandidates.ranking``.

        Los candidatos forward SÍ se materializan como filas en
        ``RankedCandidates.corpus`` (con metadata traída por ``fetch_citing_batch``).

        **ADR 0048 (#270):** en direction forward/both, ``corpus`` también
        incluye filas de **semillas ya existentes** con ``cited_by_id``
        actualizado (unión con los citantes traídos en esta pasada). No son
        candidatos nuevos: el merge posterior (``Corpus.merge``) las fusiona
        por ``id`` con la semilla ya persistida, sin duplicar filas.

        Devuelve un ``RankedCandidates`` con:
        - ``corpus``: candidatos forward + actualizaciones de cited_by_id de
          semillas (no mergeado con el corpus semilla).
        - ``ranking``: candidatos backward + forward rankeados por scent.
        - ``observed_refs``: IDs backward observados (no en corpus, tabla auxiliar).

        Si el ``Forager`` se construyó con ``origin_ids`` (#309, unidad
        escopada de ``chain --ids``/``--top``/``--scope``), solo esos papers
        cuentan como origen: backward solo mira sus ``references_id``; forward
        solo consulta citantes de esas semillas (menos llamadas HTTP).  Si el
        ``Forager`` se construyó con ``call_budget`` (``chain --budget N``),
        el forward chaining para limpio (sin reintentar) al agotarlo y
        ``RankedCandidates.budget_stopped`` queda en ``True`` con lo
        materializado hasta ese punto.

        NO muta el corpus de entrada.

        Args:
            corpus: Corpus actual (no muta).
            direction: ``'backward'``, ``'forward'`` o ``'both'``.

        Returns:
            ``RankedCandidates`` con candidatos, ranking y observed_refs.
        """
        rows = corpus.to_arrow().to_pylist()
        origin_rows = _filter_rows_to_origin(rows, self._origin_ids)
        fetched_at = datetime.now(UTC).isoformat()

        combined_scent: dict[str, float] = {}
        # Solo los candidatos forward tienen filas materializadas
        fwd_candidate_rows: dict[str, dict[str, Any]] = {}
        # IDs backward: se observan pero NO se materializan como corpus rows
        bwd_observed: set[str] = set()
        # ADR 0048 (#270): filas de semillas con cited_by_id actualizado.
        # NO son candidatos (no entran al ranking/scent): son actualizaciones
        # de filas ya existentes que el merge posterior fusiona por id.
        seed_cited_by_updates: dict[str, dict[str, Any]] = {}

        if direction in ("backward", "both"):
            bwd_scent = _compute_backward_scent_scoped(rows, origin_rows)
            for ref_id, scent_val in bwd_scent.items():
                combined_scent[ref_id] = combined_scent.get(ref_id, 0.0) + scent_val
                bwd_observed.add(ref_id)

        if direction in ("forward", "both"):
            fwd_scent, fwd_rows, seed_cited_by_updates = self._fetch_forward(
                rows, fetched_at=fetched_at, since=since
            )
            for cand_id, scent_val in fwd_scent.items():
                combined_scent[cand_id] = combined_scent.get(cand_id, 0.0) + scent_val
                if cand_id not in fwd_candidate_rows:
                    fwd_candidate_rows[cand_id] = fwd_rows[cand_id]

        ranking = rank_candidates(combined_scent, max_candidates=self._max_candidates)

        # observed_refs: IDs backward presentes en el ranking (respeta el cap),
        # en orden de ranking para reproducibilidad.
        ranked_ids_set = {cand_id for cand_id, _ in ranking}
        observed_refs = [
            cand_id
            for cand_id, _ in ranking
            if cand_id in bwd_observed
            and cand_id in ranked_ids_set
            and cand_id not in fwd_candidate_rows
        ]

        # R5: bulk-load — filas FORWARD materializadas + actualizaciones de
        # semillas (ADR 0048, #270). El orden del ranking se preserva
        # construyendo la lista de candidatos forward en ese orden; las
        # actualizaciones de semilla van al final (ya tienen id propio, no
        # participan del ranking). Ambas se fusionan con el corpus original
        # vía Corpus.merge (unión de sets en cited_by_id — D3, idempotente).
        fwd_rows_ordered = [
            fwd_candidate_rows[cand_id]
            for cand_id, _ in ranking
            if cand_id in fwd_candidate_rows
        ]
        all_rows = fwd_rows_ordered + list(seed_cited_by_updates.values())
        rows_with_ids = _rows_with_ids(all_rows)
        if rows_with_ids:
            table = pa.Table.from_pylist(rows_with_ids, schema=CORPUS_SCHEMA)
            candidates_corpus = Corpus.from_arrow(table)
        else:
            candidates_corpus = _make_empty_corpus()

        from bib2graph.corpus import ChainingParams

        new_manifest = candidates_corpus.manifest.model_copy(
            update={
                "chaining": ChainingParams(
                    depth=self._depth,
                    max_candidates=self._max_candidates,
                    direction=direction,
                )
            }
        )
        candidates_corpus = candidates_corpus.with_manifest(new_manifest)

        return RankedCandidates(
            corpus=candidates_corpus,
            ranking=ranking,
            observed_refs=observed_refs,
            budget_used=self._call_budget.used if self._call_budget else 0,
            budget_stopped=(
                self._call_budget.exhausted if self._call_budget else False
            ),
            forward_done_ids=list(self._forward_done),
            forward_pending_ids=list(self._forward_pending),
            forward_skipped=self._forward_skipped,
        )

    # Helpers internos

    def _fetch_forward(
        self,
        corpus_rows: list[dict[str, Any]],
        *,
        fetched_at: str,
        since: date | None = None,
    ) -> tuple[dict[str, float], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        """Trae citantes via batcheo, calcula scent forward y puebla ``cited_by_id``.

        Usa ``fetch_citing_batch_with_works`` del source (batcheo OR ≤50 IDs
        por request, presupuesto por semilla, retry/backoff incluidos) para
        materializar filas con metadata real (título/año/autores/etc.) en vez
        de placeholders ``[candidate:W...]`` (#78, opción A1).  CERO red extra:
        los works ya viajan en las mismas páginas que se usan para la atribución.

        Opera sobre todas las semillas (``is_seed=True``), independientemente
        del ``curation_status`` — el chaining corre antes de la curación.

        El scent forward se calcula directamente desde la re-atribución que
        devuelve ``fetch_citing_batch_with_works``: para cada citante, los
        seed IDs que cita ya están en el ``attribution`` dict.  El score es
        la intersección de esos seeds con ``corpus_ids`` (trivial: seed_ids ⊆
        corpus_ids porque son los source_id de las semillas).

        Cada fila candidata se construye con ``source.work_to_row`` (el mapeador
        canónico del proveedor, ADR 0053 D1.5), con ``is_seed=False``, ``chaining_hop=1`` y
        ``source_tag='chaining:forward'``.

        **ADR 0048 (#270):** además, puebla ``cited_by_id`` de las semillas del
        corpus alcanzadas por esta pasada (la atribución citante→semillas ya
        se trajo para calcular el scent; no requiere red extra).  Devuelve
        filas de actualización *completas* (copia de la fila semilla original
        con ``cited_by_id`` unido a los nuevos citantes) para que ``chain()``
        las incluya en ``RankedCandidates.corpus`` y el merge posterior
        (``Corpus.merge``, unión de sets — D3) las fusione de forma
        idempotente con la semilla ya persistida.  El ``CoCitationProjector``
        (ADR 0014, no se toca) consume ``cited_by_id`` como insumo.

        Si ``self._origin_ids`` no es ``None`` (#309, ``chain --ids``/``--top``/
        ``--scope``), solo se consultan citantes de esas semillas — menos
        llamadas HTTP, no solo menos candidatos materializados.  Si
        ``self._call_budget`` no es ``None`` y el source acepta el kwarg
        ``call_budget`` (p. ej. ``OpenAlexSource``), se lo pasa para que el
        fetch pare limpio (sin reintentar) al agotarse.

        Args:
            corpus_rows: Filas del corpus actual.
            fetched_at: Timestamp ISO del fetch.

        Returns:
            Tupla ``(scent_map, candidate_rows, seed_updates)`` donde
            ``candidate_rows`` tiene la fila completa (con metadata real) de
            cada candidato forward con score > 0, y ``seed_updates`` tiene,
            por ``id`` canónico de semilla, la fila de la semilla con
            ``cited_by_id`` actualizado (unión con los citantes de esta
            pasada).

        Raises:
            AttributeError: Si el ``source`` no tiene ``fetch_citing_batch``.
        """
        if not hasattr(self._source, "fetch_citing_batch"):
            raise AttributeError(
                f"El source {type(self._source).__name__!r} no implementa "
                "'fetch_citing_batch': el forward chaining requiere "
                "OpenAlexSource o un source con ese método."
            )

        # Alcance: todas las semillas (is_seed=True), o el subconjunto escopeado
        # por --ids/--top/--scope (#309); el chaining precede a la curación.
        all_seed_ids = _extract_seed_ids(corpus_rows, origin_ids=self._origin_ids)
        # ADR 0076: reanudación — las semillas ya forrajeadas por una corrida
        # anterior cortada por --budget no se vuelven a pedir.
        seed_ids = [s for s in all_seed_ids if s not in self._skip_seed_ids]
        self._forward_skipped = len(all_seed_ids) - len(seed_ids)
        self._forward_done = []
        self._forward_pending = list(seed_ids)
        if not seed_ids:
            return {}, {}, {}

        # Guardia de budget agotado ANTES de la primera llamada (#309): si ya
        # no queda presupuesto, no se hace ningún fetch adicional.
        if self._call_budget is not None and self._call_budget.exhausted:
            return {}, {}, {}

        # Se incluye source_id porque los IDs de motor (W… de OpenAlex) aparecen
        # en references_id y deben cruzar contra source_id W… del corpus.
        corpus_ids: set[str] = set()
        for row in corpus_rows:
            id_val = row.get(Col.ID)
            src_id_val = row.get(Col.SOURCE_ID)
            if id_val:
                corpus_ids.add(str(id_val))
            if src_id_val:
                corpus_ids.add(str(src_id_val))

        # Batcheo: trae atribución Y works JSON en un solo ciclo de páginas.
        use_with_works = hasattr(self._source, "fetch_citing_batch_with_works")
        citing_dict: dict[str, list[str]] = {}
        works_map: dict[str, dict[str, Any]] = {}

        # kwargs opcionales, solo se agregan si tienen valor (#309: call_budget
        # se pasa únicamente si el source lo soporta — inspect.signature evita
        # romper mocks/sources de terceros que no conocen el parámetro).
        import inspect

        _extra_kw: dict[str, Any] = {}
        if since is not None:
            _extra_kw["since"] = since
        _fetch_method = (
            self._source.fetch_citing_batch_with_works
            if use_with_works
            else self._source.fetch_citing_batch
        )
        if (
            self._call_budget is not None
            and "call_budget" in inspect.signature(_fetch_method).parameters
        ):
            _extra_kw["call_budget"] = self._call_budget

        # ADR 0076: lote a lote (FORWARD_CHUNK semillas por pedido, el mismo
        # corte que usa el source), con progreso por semilla y registro de qué
        # semillas quedaron completas para poder reanudar tras un --budget.
        chunks = [
            seed_ids[i : i + FORWARD_CHUNK]
            for i in range(0, len(seed_ids), FORWARD_CHUNK)
        ]
        from tqdm import tqdm as _tqdm

        done: list[str] = []
        with _tqdm(
            total=len(seed_ids),
            desc="forward chaining",
            unit="semilla",
            leave=False,
        ) as pbar:
            for chunk in chunks:
                if self._call_budget is not None and self._call_budget.exhausted:
                    break
                if use_with_works:
                    part, part_works = self._source.fetch_citing_batch_with_works(
                        chunk, max_per_paper=self._max_citing_per_paper, **_extra_kw
                    )
                    works_map.update(part_works)
                else:
                    part = self._source.fetch_citing_batch(
                        chunk, max_per_paper=self._max_citing_per_paper, **_extra_kw
                    )
                for seed_id, citers in part.items():
                    merged = set(citing_dict.get(seed_id) or []) | set(citers)
                    citing_dict[seed_id] = sorted(merged)
                # Cortado = el source dejó páginas sin pedir por el tope (no
                # basta con que el tope se alcance justo al terminar el lote).
                cut = self._call_budget is not None and self._call_budget.stopped
                if not cut:
                    done.extend(chunk)
                elif self._max_citing_per_paper is not None:
                    # Lote cortado por --budget: quedan completas las semillas
                    # que ya juntaron su tope de citantes.
                    done.extend(
                        s
                        for s in chunk
                        if len(part.get(s) or []) >= self._max_citing_per_paper
                    )
                pbar.update(len(chunk))
                if cut:
                    break
        done_set = set(done)
        self._forward_done = done
        self._forward_pending = [s for s in seed_ids if s not in done_set]

        # Invertir: {citer_id → [seed_ids que este citante cita]}
        citer_to_seeds: dict[str, list[str]] = {}
        for seed_id, citer_ids in citing_dict.items():
            for citer_id in citer_ids:
                if citer_id not in corpus_ids:
                    citer_to_seeds.setdefault(citer_id, []).append(seed_id)

        # ADR 0048 (#270): construir seed_updates = filas de semilla con
        # cited_by_id poblado, ANTES del early-return, porque citing_dict ya
        # trae la atribución completa (incluye citantes que ya estaban en el
        # corpus_ids, filtrados arriba solo de citer_to_seeds). Se reconstruye
        # la atribución completa (sin excluir citer_id ∈ corpus_ids) porque un
        # citante ya presente en el corpus también cuenta para cited_by_id.
        seed_updates = self._build_seed_cited_by_updates(corpus_rows, citing_dict)

        if not citer_to_seeds:
            return {}, {}, seed_updates

        # Construir filas con metadata real (vía source.work_to_row) cuando el source
        # proveyó los works; el score es len(seeds_citados ∩ corpus_ids).
        candidate_rows: dict[str, dict[str, Any]] = {}
        scent_map: dict[str, float] = {}
        for citer_id, seeds_cited in citer_to_seeds.items():
            score = float(sum(1 for s in seeds_cited if s in corpus_ids))
            if score > 0:
                scent_map[citer_id] = score
                work = works_map.get(citer_id)
                if work is not None:
                    # ADR 0050 D2 (#320): equation_id=None (era
                    # `chaining:forward`); source_kind="chaining_forward"
                    # desambigua el origen. source_tag se mantiene adrede
                    # (ADR 0020).
                    row = self._source.work_to_row(
                        work,
                        equation_id=None,
                        fetched_at=fetched_at,
                        is_seed=False,
                        action="fetched",
                        chaining_hop=1,
                        source_tag="chaining:forward",
                        source_kind="chaining_forward",
                    )
                else:
                    # Fallback (source sin fetch_citing_batch_with_works): fila
                    # con solo las seeds citadas en references_id para el score.
                    # No debería ocurrir con OpenAlexSource (#78 A1 requiere works).
                    from bib2graph.schemas import ProvenanceEvent

                    prov = ProvenanceEvent(
                        action="fetched",
                        equation_id=None,
                        chaining_hop=1,
                        source="chaining:forward",
                        fetched_at=fetched_at,
                        decided_by=None,
                        decided_at=None,
                        # ADR 0050 D2 (#320): source_kind="chaining_forward".
                        source_kind="chaining_forward",
                    )
                    from bib2graph.constants import CurationStatus

                    # ADR 0053 D2.1: el citante hereda el carril del corpus
                    # que se expande (un Corpus es mono-proveedor).
                    lane = next(
                        (
                            str(r[Col.PROVIDER])
                            for r in corpus_rows
                            if r.get(Col.PROVIDER)
                        ),
                        DEFAULT_PROVIDER.value,
                    )

                    row = {
                        Col.PROVIDER: lane,
                        Col.SOURCE_ID: citer_id,
                        Col.DOI: None,
                        Col.TITLE: f"[candidate:{citer_id}]",
                        Col.YEAR: None,
                        Col.ABSTRACT: None,
                        Col.SOURCE: None,
                        Col.LANGUAGE: None,
                        Col.PUBLISHER: None,
                        Col.RESEARCH_AREAS: None,
                        Col.IS_SEED: False,
                        Col.CURATION_STATUS: CurationStatus.CANDIDATE,
                        Col.PROVENANCE: ProvenanceEvent.dump_list([prov]),
                        Col.AUTHORS_RAW: None,
                        Col.AUTHORS_ID: None,
                        Col.AUTHORS_AFFILIATIONS: None,
                        Col.KEYWORDS_RAW: None,
                        Col.KEYWORDS_ID: None,
                        Col.INSTITUTIONS_RAW: None,
                        Col.INSTITUTIONS_ID: None,
                        Col.REFERENCES_ID: seeds_cited or None,
                        Col.REFERENCES_DOI: None,
                        Col.CITED_BY_ID: None,
                    }
                candidate_rows[citer_id] = row

        return scent_map, candidate_rows, seed_updates

    def _build_seed_cited_by_updates(
        self,
        corpus_rows: list[dict[str, Any]],
        citing_dict: dict[str, list[str]],
    ) -> dict[str, dict[str, Any]]:
        """Construye filas de semilla con ``cited_by_id`` actualizado (ADR 0048).

        Para cada semilla con citantes nuevos en ``citing_dict``, copia su fila
        original del corpus y le une (D3: unión de sets) los ``citer_id``
        encontrados a ``cited_by_id``.  Devuelve filas *completas* (no parches)
        para que ``Corpus.merge`` las fusione sin fabricar valores placeholder
        en columnas no-nullable (``title``, ``is_seed``, ``curation_status``).

        Si una semilla no tiene citantes nuevos, o ``cited_by_id`` ya contiene
        exactamente el mismo set, no se incluye en el resultado (idempotencia:
        no aporta nada nuevo al merge).

        Args:
            corpus_rows: Filas del corpus actual (incluye las semillas).
            citing_dict: ``{seed_source_id: [citer_id, ...]}`` devuelto por
                ``fetch_citing_batch``/``fetch_citing_batch_with_works``.

        Returns:
            Dict ``{id_canonico_semilla: fila_actualizada}``.
        """
        if not citing_dict:
            return {}

        # source_id (W...) → fila completa de la semilla en el corpus.
        seed_rows_by_source_id: dict[str, dict[str, Any]] = {}
        for row in corpus_rows:
            if row.get(Col.IS_SEED) and row.get(Col.SOURCE_ID):
                seed_rows_by_source_id[str(row[Col.SOURCE_ID])] = row

        updates: dict[str, dict[str, Any]] = {}
        for seed_source_id, citer_ids in citing_dict.items():
            seed_row = seed_rows_by_source_id.get(seed_source_id)
            if seed_row is None or not citer_ids:
                continue
            existing: list[str] = list(seed_row.get(Col.CITED_BY_ID) or [])
            merged = sorted(set(existing) | set(citer_ids))
            if set(merged) == set(existing):
                # Nada nuevo: no aporta al merge (idempotencia limpia).
                continue
            updated_row = dict(seed_row)
            updated_row[Col.CITED_BY_ID] = merged
            updates[str(seed_row[Col.ID])] = updated_row

        return updates
