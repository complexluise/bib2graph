"""foraging.base — tipos de datos del forrajeo.

Define ``Direction``, ``GrowthPreview``, ``RankedCandidates`` y ``CallBudget``.

``RankedCandidates`` necesita ``arbitrary_types_allowed`` porque ``Corpus``
no es un ``BaseModel`` de Pydantic.

Ver docs/API.md §5.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from bib2graph.corpus import Corpus

Direction = Literal["backward", "forward", "both"]


class CallBudget:
    """Tope mutable de llamadas HTTP a OpenAlex, compartido por referencia (#309).

    Guardarraíl anti-footgun: ``chain --budget N`` limita cuántas llamadas a
    la API se hacen durante un forward chaining.  Al llegar al tope, quien
    consulta ``exhausted`` **debe parar limpio, sin reintentar** — ni el
    retry/backoff ante 429/5xx (``OpenAlexSource._fetch_page_with_retry``) ni
    una página adicional de paginación por cursor.

    Se pasa por referencia (mismo objeto) entre ``Forager`` y ``OpenAlexSource``
    para que ambos vean el mismo contador sin acoplarlos por herencia ni
    parámetros posicionales adicionales en cada método de fetch.

    Attributes:
        limit: Tope de llamadas HTTP permitidas.  ``None`` = sin tope (default,
            comportamiento actual sin cambios).
        used: Llamadas HTTP realizadas hasta el momento.
        stopped: ``True`` si algún fetch cortó trabajo pendiente por el tope
            (no solo llegó justo al límite al terminar).  Lo usa el forward
            para saber si un lote de semillas quedó incompleto (ADR 0076).
    """

    def __init__(self, limit: int | None) -> None:
        self.limit = limit
        self.used = 0
        self.stopped = False

    @property
    def exhausted(self) -> bool:
        """``True`` si se alcanzó (o superó) el tope de llamadas."""
        return self.limit is not None and self.used >= self.limit

    def record_call(self) -> None:
        """Registra una llamada HTTP realizada (incrementa ``used``)."""
        self.used += 1

    def mark_stopped(self) -> None:
        """Registra que un fetch dejó trabajo sin hacer por el tope."""
        self.stopped = True


class GrowthPreview(BaseModel):
    """Estimación de cuántos papers agregaría un chaining antes de traerlos.

    Permite al investigador controlar el crecimiento del corpus sin hacer
    fetch (ADR 0008: control de crecimiento).

    ``preview()`` opera **solo localmente**, sin red.  El crecimiento
    backward se estima exactamente desde ``references_id``.

    Para el crecimiento forward hay dos casos:

    - Si el corpus fue enriquecido (``b2g enrich``), los papers tienen
      ``cited_by_id`` poblado: se calcula el número de IDs únicos aún no
      presentes en el corpus — estimación local exacta.  En este caso
      ``forward_requires_fetch`` es ``False`` y ``forward_from_cited_by``
      es ``True``.
    - Si ``cited_by_id`` está vacío (corpus recién sembrado, sin enrich),
      el crecimiento forward no es estimable sin red.  En este caso
      ``forward_requires_fetch`` es ``True``, ``forward_from_cited_by``
      es ``False`` y ``by_direction["forward"]`` vale ``0``.

    Attributes:
        estimated_new: Estimación total de candidatos nuevos (solo lo que
            puede calcularse localmente; forward vale 0 cuando
            ``forward_requires_fetch`` es ``True``).
        by_direction: Desglose por dirección (``backward``/``forward``).
            La entrada ``"forward"`` vale ``0`` cuando el crecimiento forward
            no es estimable sin red.
        direction: Dirección pedida (``backward``/``forward``/``both``).
        forward_requires_fetch: ``True`` cuando el crecimiento forward no puede
            estimarse localmente (corpus sin ``cited_by_id`` poblado) y es
            necesario llamar a ``chain()`` para obtener el conteo real.
            ``False`` cuando la dirección es solo backward, o cuando
            ``cited_by_id`` está disponible (estimación local exacta).
        forward_from_cited_by: ``True`` cuando el crecimiento forward se estimó
            localmente desde ``cited_by_id`` (corpus enriquecido con
            ``b2g enrich``).  ``False`` en los demás casos.
        capped_by_max: ``True`` cuando el resultado está acotado por
            ``max_candidates``; ``False`` si no se aplicó límite o si el
            número de candidatos es menor al límite.
    """

    estimated_new: int
    by_direction: dict[str, int]
    direction: Direction
    forward_requires_fetch: bool = False
    forward_from_cited_by: bool = False
    capped_by_max: bool = False


class RankedCandidates(BaseModel):
    """Resultado del ``Forager.chain()``: candidatos rankeados por scent.

    El corpus contiene los candidatos nuevos materializados (forward: filas
    reales; backward: vacío — los IDs backward van a ``observed_refs``) MÁS,
    en direction forward/both, filas de semillas ya existentes con
    ``cited_by_id`` actualizado (ADR 0048, #270).  El corpus NO se mergeó con
    el corpus semilla — eso lo hace el llamador (``Corpus.merge``, unión de
    sets en columnas lista — D3, idempotente).
    El ranking es una lista estable ordenada por scent descendente, con
    desempate por id ascendente.

    Attributes:
        corpus: Corpus de candidatos materializados con
            ``curation_status='candidate'`` (solo forward; backward = vacío)
            más las actualizaciones de ``cited_by_id`` de semillas (ADR 0048;
            estas últimas NO son candidatos: ya existen en el corpus semilla,
            el merge las fusiona por ``id``).
        ranking: Lista ``(id, information_scent)`` ordenada por scent desc.
            Incluye tanto candidatos forward (materializados) como backward
            (solo IDs observados, sin fila en corpus).  NO incluye las
            actualizaciones de ``cited_by_id`` de semillas (no son candidatos).
        observed_refs: IDs de OpenAlex observados en backward chaining pero
            NO materializados como filas del corpus (opción B — #54).  Son
            los candidatos backward que se persisten en la tabla auxiliar
            ``referenced_but_not_fetched`` por el comando CLI, no en el corpus.
            Vacío en chaining puramente forward.
        budget_used: Llamadas HTTP realizadas cuando ``chain --budget N`` está
            activo (#309).  ``0`` si no se pasó ``call_budget`` al ``Forager``.
        budget_stopped: ``True`` si el chaining se detuvo tempranamente por
            agotar ``call_budget`` (parada limpia, sin reintentar) — el
            resultado es parcial pero consistente.  ``False`` en el
            comportamiento normal (sin budget o budget no alcanzado).
        forward_done_ids: ``source_id`` de las semillas cuyo forward quedó
            completo en esta pasada (ADR 0076, reanudación tras ``--budget``).
        forward_pending_ids: ``source_id`` de las semillas del alcance que
            quedaron sin consultar o cortadas por ``--budget``.
        forward_skipped: Semillas salteadas porque una corrida anterior ya las
            había forrajeado (reanudación).
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    corpus: Corpus
    ranking: list[tuple[str, float]]
    observed_refs: list[str] = []
    budget_used: int = 0
    budget_stopped: bool = False
    forward_done_ids: list[str] = []
    forward_pending_ids: list[str] = []
    forward_skipped: int = 0
