"""cli.commands.chain — Subcomando ``b2g chain``.

Expande el corpus con candidatos rankeados por information scent.
Transiciona el CycleState a FORAGED tras persistir con éxito.

**Guardarraíles anti-footgun (#309):** el forrajeo forward es multiplicativo
(cada semilla dispara sus propias llamadas HTTP) y su costo es invisible hasta
que ya se gastó — un ``chain`` sin acotar sobre cientos de semillas puede
agotar la cuota de OpenAlex (429 account-wide, recuperación de horas).  Este
módulo agrega, TODOS aditivos (no cambian el default sin acotar, ver
Discussion #310):

- ``--ids``/``--top``/``--scope``: acotan la **unidad escopada** — de qué
  papers-origen se forrajea (ver ``_resolve_origin_ids``).
- ``--preview``: dry-run que estima el fanout sin fetchear (ya existía,
  ahora también refleja el scoping).
- ``--budget``: tope de llamadas HTTP; al alcanzarlo, para y reporta parcial
  SIN reintentar (ver ``foraging.base.CallBudget``).

**Materialización del backward (ADR 0064, #435):** por defecto el backward
solo REGISTRA las referencias observadas (``referenced_but_not_fetched``,
opción B de #54).  ``--materialize`` (acotado por ``--min-scent`` y/o
``--max-candidates``) las trae por ID y las incorpora como candidatas
``chaining:backward`` (no semillas).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import click
import httpx

from bib2graph.cli._enrich import enrich_corpus
from bib2graph.cli._envelope import build_envelope, emit, emit_human
from bib2graph.cli._errors import DataError, DependencyError, UsageError, handle_errors
from bib2graph.cli._ingest import normalize_and_dedup
from bib2graph.cli._options import (
    json_mode,
    json_option,
    provider_echo,
    reject_email_for,
    resolve_provider,
    source_option,
)
from bib2graph.cli._scope import map_scope
from bib2graph.cli._store import (
    open_store,
    resolve_workspace,
    workspace_echo,
    workspace_walkup_warning,
)
from bib2graph.constants import COCITATION_HINT, DEFAULT_PROVIDER, Col, Provider
from bib2graph.service.errors import NetworkError
from bib2graph.sources.registry import Capability, make_source, require

if TYPE_CHECKING:
    from bib2graph.corpus import Corpus


_VALID_SCOPES = ("active", "all", "accepted", "seeds")


def _resolve_origin_ids(
    corpus: Corpus,
    *,
    ids: tuple[str, ...],
    top: int | None,
    scope: str | None,
) -> set[str] | None:
    """Resuelve la unidad escopada del forrajeo (#309) a un set de ids.

    Los tres flags (``--ids``, ``--top``, ``--scope``) son mutuamente
    excluyentes en este MVP: combinar dos criterios de acotamiento distintos
    (p. ej. "estos 3 IDs" + "los 10 más centrales") no tiene una semántica
    obvia sin más contexto de producto — se deja para una iteración futura si
    hay necesidad real (ver Discussion #310).

    Args:
        corpus: Corpus cargado del store.
        ids: IDs explícitos de ``--ids`` (tupla vacía = no se usó el flag).
        top: Valor de ``--top`` (``None`` = no se usó el flag).
        scope: Valor de ``--scope`` (``None`` = no se usó el flag).

    Returns:
        Set de ``id``/``source_id`` a los que acotar el chaining, o ``None``
        si no se pasó ningún flag de scoping — comportamiento ACTUAL sin
        cambios: todas las semillas (#309, DoD "no cambiar los defaults").

    Raises:
        UsageError: Si se combina más de un flag de scoping, si ``--ids``
            referencia IDs que no existen en el corpus, o si ``--top`` es
            <= 0.
    """
    flags_used = sum([bool(ids), top is not None, scope is not None])
    if flags_used > 1:
        raise UsageError(
            "--ids, --top y --scope son mutuamente excluyentes: elige UN "
            "criterio para acotar la unidad escopada del forrajeo."
        )
    if flags_used == 0:
        return None

    if ids:
        corpus_ids: set[str] = set()
        rows = corpus.to_arrow().to_pylist()
        for row in rows:
            if row.get(Col.ID):
                corpus_ids.add(str(row[Col.ID]))
            if row.get(Col.SOURCE_ID):
                corpus_ids.add(str(row[Col.SOURCE_ID]))
        missing = [id_ for id_ in ids if id_ not in corpus_ids]
        if missing:
            raise UsageError(
                f"--ids referencia {len(missing)} id(s) que no están en el "
                f"corpus: {missing}. Verifica los IDs con 'b2g read' o quítalos."
            )
        return set(ids)

    if top is not None:
        if top <= 0:
            raise UsageError(f"--top debe ser un entero positivo (recibido {top}).")
        return _top_n_seed_ids(corpus, top)

    assert scope is not None  # flags_used == 1 y ni ids ni top: debe ser scope
    if scope not in _VALID_SCOPES:
        raise UsageError(
            f"--scope '{scope}' no reconocido. Usa: active, all, accepted, seeds."
        )
    internal_scope = map_scope(scope)
    scoped_corpus = corpus.scoped(internal_scope)
    scoped_rows = scoped_corpus.to_arrow().to_pylist()
    result: set[str] = set()
    for row in scoped_rows:
        if row.get(Col.ID):
            result.add(str(row[Col.ID]))
        if row.get(Col.SOURCE_ID):
            result.add(str(row[Col.SOURCE_ID]))
    return result


def _top_n_seed_ids(corpus: Corpus, top: int) -> set[str]:
    """Resuelve ``--top N``: las N semillas más "centrales" del corpus.

    **Criterio (#309):** nº de referencias (``len(references_id)``) como
    proxy simple de centralidad — una semilla con más referencias listadas
    tiene más superficie de acoplamiento bibliográfico potencial (backward) y
    tiende a ser un hub más citado en su propio campo.  Es una **degradación
    documentada** del criterio ideal (centralidad de acople sobre el grafo
    construido por ``b2g build``): no requiere un build previo ni artefactos
    en disco, es puro y determinista.  Si se necesita la centralidad real del
    acoplamiento bibliográfico, correr ``b2g build`` y usar ``--scope``/
    ``--ids`` con los IDs más centrales del ``metrics.json`` resultante.

    Desempate: ``id`` ascendente (mismo criterio de estabilidad que
    ``foraging.scent.rank_candidates``).

    Args:
        corpus: Corpus cargado del store.
        top: Cuántas semillas devolver (ya validado > 0 por el llamador).

    Returns:
        Set de ``id`` (no ``source_id``: alcanza para acotar, ``_resolve_origin_ids``
        ya matchea contra ambos en el llamador de ``Forager``) de las ``top``
        semillas con más referencias.  Si hay menos de ``top`` semillas, se
        devuelven todas.
    """
    rows = corpus.to_arrow().to_pylist()
    seed_rows = [row for row in rows if row.get(Col.IS_SEED)]
    ranked = sorted(
        seed_rows,
        key=lambda row: (
            -len(row.get(Col.REFERENCES_ID) or []),
            str(row.get(Col.ID)),
        ),
    )
    return {str(row[Col.ID]) for row in ranked[:top] if row.get(Col.ID)}


# Función núcleo (testeable, sin Click)
def run_chain(
    store_path: str | Path,
    *,
    direction: Literal["backward", "forward", "both"] = "both",
    depth: int = 1,
    max_candidates: int | None = None,
    max_citing_per_paper: int | None = 50,
    email: str | None = None,
    transport: Any = None,
    preview: bool = False,
    since: date | None = None,
    ids: tuple[str, ...] = (),
    top: int | None = None,
    scope: str | None = None,
    budget: int | None = None,
    provider: Provider = DEFAULT_PROVIDER,
    workspace_provider: Provider | None = None,
    materialize: bool = False,
    min_scent: float | None = None,
    restart: bool = False,
    _fsm_action: str | None = None,
) -> dict[str, Any]:
    """Expande el corpus con candidatos rankeados por information scent.

    Cuando ``preview=True``, estima el crecimiento potencial **sin fetchear**
    ni transicionar el estado del corpus.  La estimación backward es exacta
    (desde ``references_id``); la forward es exacta si el corpus tiene
    ``cited_by_id`` poblado (por un ``chain forward`` previo o la pasada
    cited_by de ``build``, ADR 0048), o indica que se requiere fetch si
    ``cited_by_id`` está vacío.

    **Unidad escopada (#309):** ``ids``/``top``/``scope`` acotan de qué
    papers-origen se forrajea (mutuamente excluyentes, ver
    ``_resolve_origin_ids``).  Si no se pasa ninguno, comportamiento ACTUAL
    sin cambios: todas las semillas.

    **Budget (#309):** ``budget`` topa las llamadas HTTP del forward
    chaining.  Al alcanzarlo, el forrajeo **para limpio (sin reintentar)** y
    el resultado queda marcado como parcial (``result["budget_stopped"]``).
    El tope cuenta TAMBIÉN las requests de la pasada refs→DOI posterior (N2:
    un request por lote de 100 referencias aún sin resolver).

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        direction: Dirección del chaining (``backward``, ``forward``, ``both``).
        depth: Profundidad del chaining (solo 1 soportado; >1 → NotImplementedError).
        max_candidates: Tope de candidatos (None = sin límite).
        max_citing_per_paper: Presupuesto de citantes por semilla en forward
            chaining (default 50; None = sin tope).
        email: Email para el polite pool de OpenAlex.
        transport: Transport inyectable para tests.
        preview: Si ``True``, solo estima el crecimiento sin fetchear ni
            transicionar estado (dry-run).
        ids: IDs explícitos de papers-origen (``--ids``, repetible).  Tupla
            vacía (default) = no acota.
        top: Acota a las ``top`` semillas más "centrales" (``--top``, ver
            ``_top_n_seed_ids``).  ``None`` (default) = no acota.
        scope: Acota al subconjunto ``all``/``accepted``/``seeds`` del
            corpus (``--scope``, reusa ``Corpus.scoped``).  ``None``
            (default) = no acota.
        budget: Tope de llamadas HTTP a OpenAlex (``--budget``).  ``None``
            (default) = sin tope (comportamiento actual).
        provider: Proveedor (ADR 0053 D1); decide la ``Source`` y las
            capacidades exigidas (``forward``/``backward`` según ``direction``).
        workspace_provider: Proveedor de la investigación (``workspace.json.source``):
            es el carril legacy con el que se etiqueta un store v1 si abrirlo
            dispara la migración (ADR 0053 D2.4); ``None`` = ``provider``.
        materialize: Si ``True`` (``--materialize``, ADR 0064), las referencias
            backward elegidas se traen por ID y entran al corpus como
            candidatas ``chaining:backward``.  Exige dirección backward/both y
            un tope (``min_scent`` y/o ``max_candidates``).
        min_scent: Umbral de scent backward para ``materialize`` (nº de
            papers-origen que citan la referencia).  ``None`` = sin umbral.
        restart: Si ``True`` (``--restart``), descarta el cursor de una pasada
            forward cortada por ``--budget`` y empieza desde la primera semilla
            (ADR 0076).  Por defecto la pasada se **reanuda**.

    Returns:
        Dict con ``candidates_found``, ``total_papers``, ``ranking_preview``,
        ``budget_used``, ``budget_stopped`` (modo normal); o con ``preview``,
        ``estimated_candidates``, ``by_direction``, ``capped_by_max``,
        ``forward_requires_fetch``, ``forward_from_cited_by``, ``origin_count``
        (modo preview).  ``candidates_found`` es el total de candidatos
        rankeados (backward observados + forward materializados, #269); NO
        cuenta solo lo materializado en el corpus, que en chaining puramente
        backward siempre da 0 (opción B, #54).

    Raises:
        UsageError: Si se combina más de un flag de scoping, o si
            ``--ids``/``--top`` son inválidos.
        DependencyError: Si el proveedor/source no soporta forward chaining.
        NetworkError: Si falla la conexión a OpenAlex.
        StoreError: Si el store está bloqueado.
    """
    # ADR 0053 D1.4: validaciones idénticas en preview y modo normal, ANTES de
    # abrir el store o tocar la red.
    if budget is not None and provider is not Provider.OPENALEX:
        # El presupuesto de llamadas HTTP solo lo implementa OpenAlexSource;
        # no se ignora en silencio.
        raise UsageError(
            f"--budget no está soportado por el proveedor '{provider.value}' "
            "(solo openalex). Quita --budget o usa --source openalex."
        )
    if direction in ("forward", "both"):
        require(provider, Capability.FORWARD)
    if direction in ("backward", "both"):
        require(provider, Capability.BACKWARD)
    _validate_materialize(
        direction=direction,
        materialize=materialize,
        min_scent=min_scent,
        max_candidates=max_candidates,
    )

    if preview:
        return _run_chain_preview(
            store_path,
            direction=direction,
            depth=depth,
            max_candidates=max_candidates,
            ids=ids,
            top=top,
            scope=scope,
            provider=provider,
            workspace_provider=workspace_provider,
            materialize=materialize,
            min_scent=min_scent,
        )

    if since is not None and direction == "backward":
        raise UsageError(
            "--since no es compatible con --direction backward.  "
            "Usa --direction forward (o 'both', donde la ventana aplica solo al tramo forward)."
        )

    # Cuando since está activo con direction='both', la ventana aplica solo
    # al tramo forward — opción más simple y clara (ADR 0037 §c).
    effective_direction = direction
    if since is not None and direction == "both":
        effective_direction = "forward"

    from bib2graph.cycle import apply_transition
    from bib2graph.foraging import CallBudget, Forager
    from bib2graph.foraging.forager import (
        _extract_seed_ids,
        materialize_backward,
        select_backward_to_materialize,
    )

    chain_warnings: list[str] = []
    if since is not None and provider is Provider.S2:
        # S2 no tiene filtro de fecha en /citations: se aproxima por año
        # (descarta year < since.year).  No se aproxima en silencio.
        chain_warnings.append(
            "--since con s2 se aproxima por año: S2 no filtra por fecha exacta, "
            f"así que se descartan los citantes con año < {since.year}; "
            "pueden quedar citantes del mismo año anteriores a la fecha."
        )

    # Selección de acción FSM: "monitor" si --since activo O si se fuerza
    # desde run_monitor (_fsm_action="monitor"); sino "chain" → FORAGED.
    fsm_action = (
        _fsm_action
        if _fsm_action is not None
        else ("monitor" if since is not None else "chain")
    )

    merged_backend_close = None
    store = open_store(store_path, provider, workspace_provider or provider)
    try:
        corpus = store.load()

        # R3 — fuente única de verdad: el destino de la transición lo dicta cycle.py,
        # no un literal en el comando (ADR 0016 enmendado §1).
        current_state = store.backend.loop_state()
        current_round = store.backend.loop_round()

        # Guarda corpus vacío (portada de monitor, ADR 0037 §c).
        if fsm_action == "monitor":
            if current_state is None:
                raise DataError(
                    "No hay corpus ni estado previo en el store.  "
                    "Inicia la investigación con 'b2g seed' antes de monitorear."
                )
            if len(corpus) == 0:
                raise DataError(
                    "El corpus está vacío.  "
                    "Usa 'b2g seed' para sembrar papers antes de monitorear."
                )

        new_state, new_round = apply_transition(
            current_state, fsm_action, current_round
        )

        # Unidad escopada (#309): resuelve --ids/--top/--scope contra el
        # corpus ANTES de tocar la red. None = comportamiento actual (todas
        # las semillas), sin cambios.
        origin_ids = _resolve_origin_ids(corpus, ids=ids, top=top, scope=scope)
        # ADR 0076: cursor de la pasada forward cortada por --budget.  Solo vale
        # para los mismos parámetros (tope por semilla y ventana --since).
        forward_params = _forward_params(max_citing_per_paper, since)
        resume_key = _forward_resume_key(provider)
        resume_state = (
            None
            if restart or effective_direction == "backward"
            else _load_forward_resume(store, resume_key, forward_params)
        )
        skip_seed_ids = set(resume_state or ())
        lane_seed_ids = (
            set(_extract_seed_ids(corpus.to_arrow().to_pylist()))
            if effective_direction != "backward"
            else set()
        )
        # F5 (e2e 0.16): el contador existe siempre (limit=None sin --budget) para
        # que budget_used cuente forrajeo + refs con o sin tope.
        call_budget = CallBudget(budget)

        source = make_source(provider, email=email, transport=transport)

        # Defensa en profundidad (la capacidad ya se verificó vía registro): si
        # la dirección requiere forward y el source no tiene
        # ``fetch_citing_batch`` (ni ``fetch_citing`` como fallback), fallamos
        # antes de entrar al Forager — así un ``AttributeError`` genuino que surja
        # dentro de chain/merge/_fetch_forward no queda disfrazado de "source no
        # soporta forward" (exit 3).
        if effective_direction in ("forward", "both") and not (
            hasattr(source, "fetch_citing_batch") or hasattr(source, "fetch_citing")
        ):
            raise DependencyError(
                f"El source {type(source).__name__!r} no soporta forward chaining: "
                "no tiene el método ``fetch_citing_batch`` ni ``fetch_citing``. "
                "Usa un source compatible (p. ej. OpenAlexSource) o cambia "
                "--direction a 'backward'."
            )

        try:
            forager = Forager(
                source,
                depth=depth,
                max_candidates=max_candidates,
                max_citing_per_paper=max_citing_per_paper,
                origin_ids=origin_ids,
                call_budget=call_budget,
                skip_seed_ids=skip_seed_ids,
            )
            ranked = forager.chain(corpus, direction=effective_direction, since=since)
        except NotImplementedError as exc:
            raise DependencyError(
                f"Profundidad {depth} no soportada aún: {exc}. Usa depth=1 (por defecto)."
            ) from exc
        # httpx.HTTPError y subclases (ConnectError, TimeoutException,
        # RemoteProtocolError, TransportError, etc.) se dejan propagar: el
        # decorador @handle_errors las captura por tipo y emite exit 4.
        # AttributeError genuino se propaga limpio (no se disfraza de exit 3).

        # #269: candidates_found debe reflejar el TOTAL de candidatos encontrados
        # por el ranking (backward + forward), no solo las filas materializadas
        # en ranked.corpus. Backward NO materializa filas (opción B, #54): sus IDs
        # viven en ranked.observed_refs / ranked.ranking, así que len(ranked.corpus)
        # da 0 en chaining puramente backward aunque haya miles de candidatos
        # observados — contradiciendo lo que --preview lista. ranked.ranking es la
        # lista completa (recortada solo por --max-candidates, igual que el preview),
        # separada del render truncado a 10 de ranking_preview.
        # ADR 0076: leídos con default por si el Forager es un doble de test.
        fwd_done = list(getattr(ranked, "forward_done_ids", []) or [])
        fwd_pending = list(getattr(ranked, "forward_pending_ids", []) or [])
        fwd_skipped = int(getattr(ranked, "forward_skipped", 0) or 0)
        forward_resume: dict[str, Any] | None = None
        if effective_direction in ("forward", "both"):
            forward_resume = {
                "skipped": fwd_skipped,
                "done": len(fwd_done),
                "pending": len(fwd_pending),
            }
            if fwd_skipped:
                chain_warnings.append(
                    f"Reanudando el forward: {fwd_skipped} semilla(s) ya "
                    "se forrajearon en una corrida anterior cortada por --budget "
                    "y no se vuelven a pedir ('--restart' empieza de cero)."
                )
        if ranked.budget_stopped:
            # #432: el corte del forrajeo por --budget avisa igual que el de
            # la pasada refs→DOI (antes solo quedaba budget_stopped=true).
            pending_n = len(fwd_pending)
            next_txt = (
                f"Quedan {pending_n} semilla(s) sin forrajear: la próxima "
                "'b2g chain' sigue por ellas (no repite las ya hechas)"
                if pending_n
                else "El forward alcanzó a todas las semillas del alcance; "
                "ejecuta 'b2g chain' de nuevo para completar lo que siga"
            )
            chain_warnings.append(
                "--budget agotado durante el forrajeo (dirección "
                f"{effective_direction}) "
                f"({ranked.budget_used} llamadas): el resultado es PARCIAL "
                f"({len(ranked.ranking)} candidatos encontrados hasta el corte). "
                f"{next_txt}. Sube --budget o acota las semillas con "
                "--ids/--top/--scope para terminar en menos corridas."
            )
        # ADR 0064 (#435): --materialize trae por ID las referencias backward
        # elegidas ANTES de la pasada refs→DOI (comparten --budget).
        materialize_info: dict[str, Any] | None = None
        materialize_budget_stopped = False
        materialized_corpus: Corpus | None = None
        materialized_ids: set[str] = set()
        if materialize:
            if not hasattr(source, "fetch_works_by_ids"):
                raise DependencyError(
                    f"El source {type(source).__name__!r} no puede traer "
                    "referencias por ID (no tiene ``fetch_works_by_ids``): "
                    "quita --materialize o usa --source openalex."
                )
            selected = select_backward_to_materialize(
                ranked, min_scent=min_scent if min_scent is not None else 1.0
            )
            selected_ids = [ref_id for ref_id, _ in selected]
            try:
                materialized_corpus, attempted = materialize_backward(
                    source, selected_ids, call_budget=call_budget
                )
            except (NetworkError, httpx.HTTPError) as exc:
                # Como la pasada refs→DOI (N1): un fallo de red no tira lo ya
                # forrajeado; las referencias siguen registradas para reintentar.
                chain_warnings.append(
                    "--materialize falló por red y no incorporó referencias; "
                    "siguen registradas. Reintenta 'b2g chain --direction "
                    f"backward --materialize'. Causa: {str(exc) or type(exc).__name__}"
                )
                materialized_corpus, attempted = None, 0
                network_failed = True
            else:
                network_failed = False
            fetched_rows = (
                materialized_corpus.to_arrow().to_pylist()
                if materialized_corpus is not None
                else []
            )
            fetched_source_ids = {
                str(r[Col.SOURCE_ID]) for r in fetched_rows if r.get(Col.SOURCE_ID)
            }
            materialized_ids = set(selected_ids[:attempted]) & fetched_source_ids
            pending = len(selected_ids) - attempted
            materialize_info = {
                "selected": len(selected_ids),
                "fetched": len(fetched_rows),
                "not_found": attempted - len(materialized_ids),
                "pending": pending,
                "min_scent": min_scent,
            }
            materialize_budget_stopped = bool(pending) and not network_failed
            if materialize_budget_stopped:
                chain_warnings.append(
                    f"--budget agotado durante --materialize: quedaron {pending} "
                    "referencias sin traer (siguen registradas). Ejecuta "
                    "'b2g chain --direction backward --materialize' de nuevo con "
                    "un --budget mayor para completarlas."
                )

        candidates_found = len(ranked.ranking)
        ranking_preview = [
            {"id": id_, "scent": scent} for id_, scent in ranked.ranking[:10]
        ]
        total_before = len(corpus)
        # Merge primero, dedup después sobre el corpus COMPLETO (fix cross-biblioteca, #88).
        # Los IDs backward (ranked.observed_refs) NO van al corpus — se persisten en la
        # tabla auxiliar ``referenced_but_not_fetched`` (#54, opción B).
        # El reloj se fija UNA vez por invocación (R2).
        ingest_at = datetime.now(UTC)
        # #399: el merge corre sobre una copia en memoria.  ``corpus`` viene del
        # store y su backend DuckDB apunta al archivo: mergear sobre él escribía
        # los citantes en disco ANTES de dedup/refs→DOI/persist_replace, así que
        # una corrida abortada (Ctrl-C, error no-de-red) dejaba el carril crecido
        # con el estado sin transicionar y el reintento los veía como ya
        # presentes (ranking forward vacío).  Ahora solo ``persist_replace``
        # escribe el carril.
        from bib2graph.corpus import Corpus as _Corpus

        working = _Corpus.from_arrow(corpus.to_arrow()).with_manifest(corpus.manifest)
        merged = working.merge(ranked.corpus)
        if materialized_corpus is not None and len(materialized_corpus):
            merged = merged.merge(materialized_corpus)
        merged_deduped = normalize_and_dedup(merged, applied_at=ingest_at)

        # Pasada refs→DOI: enriquecer el corpus mergeado+dedup con el mismo source
        # ya instanciado (forrajeo puro, ADR 0038 §enrich). Automático, sin flag.
        # El source reutiliza la misma conexión HTTP → sin overhead extra.
        # Capacidad faltante (p. ej. S2): la pasada se omite CON warning.
        # N2: la pasada cuenta sus requests (un lote de 100 ids = 1) contra el
        # mismo --budget del forrajeo; sin --budget solo se cuentan.
        refs_budget = call_budget
        used_before_refs = refs_budget.used
        # #396 (ADR 0058): mapeo parcial ref→DOI de corridas anteriores; la
        # pasada lo lee y lo deja con lo de las filas que siguen incompletas.
        ref_doi_cache = store.backend.load_ref_doi_cache()
        ref_doi_cache_before = dict(ref_doi_cache)
        try:
            enriched_deduped, enrich_metrics = enrich_corpus(
                merged_deduped,
                source,
                pass_name="refs_doi",
                provider=provider,
                warnings=chain_warnings,
                call_budget=refs_budget,
                ref_doi_cache=ref_doi_cache,
            )
        except (NetworkError, httpx.HTTPError) as exc:
            # N1: un fallo de red en la pasada no tira lo forrajeado.  Se
            # degrada: se persiste lo forrajeado, se transiciona a FORAGED y se
            # avisa; la pasada es idempotente/incremental y se reintenta con
            # el próximo `b2g chain`.  El caché queda como estaba.
            chain_warnings.append(_refs_doi_failure_warning(exc))
            enrich_metrics = {"refs_doi_failed": True}
            ref_doi_cache = ref_doi_cache_before
        else:
            merged_deduped = enriched_deduped
        refs_requests = refs_budget.used - used_before_refs
        if enrich_metrics.get("refs_pending"):
            chain_warnings.append(
                f"--budget agotado: quedaron {enrich_metrics['refs_pending']} "
                "referencias sin resolver a DOI; la próxima corrida retoma "
                "donde quedó (la pasada es incremental y guarda lo ya "
                "resuelto)."
            )

        total_papers = len(merged_deduped)
        # H3 (e2e 0.16): lo genuinamente nuevo es el delta del total del carril
        # (tras merge + dedup + enrich), no un diff de ids sobre ``ranked.corpus``:
        # los ids pre-dedup no coinciden con los finales y las filas de semillas
        # con cited_by actualizado tampoco son nuevas.  Mismo criterio que seed (#359).
        new_candidates_count = max(0, total_papers - total_before)
        # El forrajeo encontró al menos lo que terminó entrando al carril.
        candidates_found = max(candidates_found, new_candidates_count)
        merged_backend_close = getattr(merged_deduped._backend, "close", None)
        store.persist_replace(merged_deduped)
        # #141: persistir EnricherRef (refs_doi) para que manifest.enrichers sobreviva.
        store.backend.persist_enricher_refs(merged_deduped.manifest.enrichers)
        if ref_doi_cache != ref_doi_cache_before:
            store.backend.replace_ref_doi_cache(ref_doi_cache)

        # #54: persistir IDs backward observados en la tabla auxiliar; los
        # materializados (ADR 0064) ya están en el corpus y salen de ella.
        registered_new = 0
        to_register = [r for r in ranked.observed_refs if r not in materialized_ids]
        if to_register:
            registered_new = store.backend.add_referenced_refs(
                to_register, cycle_round=new_round
            )
        if materialized_ids:
            store.backend.discard_referenced_refs(sorted(materialized_ids))
        registered_total = store.backend.referenced_refs_count()

        if forward_resume is not None:
            _save_forward_resume(
                store,
                resume_key,
                forward_params,
                done=skip_seed_ids | set(fwd_done),
                lane_seeds=lane_seed_ids,
                cut=bool(fwd_pending),
                had_state=resume_state is not None,
            )
        store.backend.set_loop_state(new_state, cycle_round=new_round)
        # ADR 0053 Corte 2: source_id → external_ids[engine].
        # Idempotente y al final: si algo falla antes, la próxima ingesta lo rellena.
        store.register_external_ids(merged_deduped)
    finally:
        # Ver run_seed_from_bib: cierra explícitamente las conexiones DuckDB
        # para evitar segfault en Linux ante llamadas consecutivas al mismo archivo.
        if merged_backend_close is not None:
            merged_backend_close()
        store.close()

    result: dict[str, Any] = {
        "candidates_found": candidates_found,
        "new_candidates": new_candidates_count,
        "total_papers": total_papers,
        "direction": effective_direction,
        "depth": depth,
        "ranking_preview": ranking_preview,
        "observed_refs_count": len(ranked.observed_refs),
        "loop_state": new_state.value,
        "round": new_round,
        "enrichment": enrich_metrics,
        # #309/N2: llamadas HTTP del forward chaining MÁS las de la pasada
        # refs→DOI (un request por lote de 100 ids).  Con --budget ambas
        # comparten el tope; sin --budget solo se reporta el conteo.
        "budget_used": ranked.budget_used + refs_requests,
        "budget_stopped": ranked.budget_stopped
        or bool(enrich_metrics.get("refs_pending"))
        or materialize_budget_stopped,
        # ADR 0064 (#435): cuántas referencias quedaron registradas sin
        # incorporar, cuántas se incorporaron y cómo verlas/incorporarlas.
        "registered_refs": registered_new,
        "registered_refs_total": registered_total,
        "materialized": len(materialized_ids),
        "warnings": chain_warnings,
    }
    if materialize_info is not None:
        result["materialize"] = materialize_info
    if forward_resume is not None:
        result["forward_resume"] = forward_resume
    if effective_direction in ("backward", "both") and registered_total:
        result["next_commands"] = _backward_next_commands(scope)
    return result


#: Prefijo de la clave de ``store_meta`` con el cursor del forward (ADR 0076).
FORWARD_RESUME_META = "forward_resume"


def _forward_resume_key(provider: Provider) -> str:
    return f"{FORWARD_RESUME_META}:{provider.value}"


def _forward_params(max_citing: int | None, since: date | None) -> dict[str, Any]:
    return {
        "max_citing": max_citing,
        "since": since.isoformat() if since is not None else None,
    }


def _load_forward_resume(
    store: Any, key: str, params: dict[str, Any]
) -> list[str] | None:
    """Semillas ya forrajeadas por una pasada cortada con los mismos parámetros.

    ``None`` si no hay cursor, está vacío o se guardó con otro ``--max-citing``
    o ``--since`` (entonces la pasada empieza de cero).
    """
    import json

    raw = store.backend.meta_get(key)
    if not raw:
        return None
    try:
        state = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(state, dict) or state.get("params") != params:
        return None
    done = state.get("done")
    return [str(x) for x in done] if isinstance(done, list) else None


def _save_forward_resume(
    store: Any,
    key: str,
    params: dict[str, Any],
    *,
    done: set[str],
    lane_seeds: set[str],
    cut: bool,
    had_state: bool,
) -> None:
    """Guarda o limpia el cursor del forward (ADR 0076).

    Se escribe solo si la pasada quedó cortada por ``--budget`` o si ya había un
    cursor (una pasada acotada con ``--ids``/``--top`` no lo pierde). Se limpia
    cuando todas las semillas del carril quedaron forrajeadas.
    """
    import json

    if not cut and not had_state:
        return
    if not (lane_seeds - done):
        store.backend.meta_set(key, "")
        return
    store.backend.meta_set(
        key, json.dumps({"params": params, "done": sorted(done)}, ensure_ascii=False)
    )


def _validate_materialize(
    *,
    direction: str,
    materialize: bool,
    min_scent: float | None,
    max_candidates: int | None,
) -> None:
    """Valida ``--materialize``/``--min-scent`` antes de abrir el store (ADR 0064)."""
    if min_scent is not None and not materialize:
        raise UsageError("--min-scent solo aplica con --materialize.")
    if not materialize:
        return
    if direction == "forward":
        raise UsageError(
            "--materialize incorpora referencias del backward: usa "
            "--direction backward (o both). El forward ya incorpora sus citantes."
        )
    if min_scent is None and max_candidates is None:
        raise UsageError(
            "--materialize necesita un tope: --min-scent N (referencias citadas "
            "por al menos N papers) y/o --max-candidates N (las N más citadas). "
            "Para traer todas las registradas usa --min-scent 1."
        )
    if min_scent is not None and min_scent <= 0:
        raise UsageError(f"--min-scent debe ser positivo (recibido {min_scent}).")


def _backward_next_commands(scope: str | None) -> list[str]:
    """Comandos para ver e incorporar las referencias registradas (ADR 0064)."""
    scope_arg = f" --scope {scope}" if scope else ""
    return [
        f"b2g read refs --top 20{scope_arg}",
        f"b2g chain --direction backward --materialize --min-scent 2{scope_arg}",
    ]


def _refs_doi_failure_warning(exc: BaseException) -> str:
    """Warning accionable cuando la pasada refs→DOI de chain falla por red (N1)."""
    reason = str(exc) or type(exc).__name__
    if isinstance(exc, httpx.TimeoutException):
        reason = "el servidor tardó demasiado en responder (timeout)"
    from bib2graph.service.errors import is_auth_or_quota_failure

    cause = (
        "por autenticación/cuota del proveedor (no es la conexión)"
        if is_auth_or_quota_failure(exc)
        else "por red"
    )
    return (
        f"La pasada refs→DOI falló {cause} y se omitió; los papers forrajeados "
        "SÍ quedaron guardados y el estado pasó a FORAGED. Las referencias "
        "quedan sin DOI hasta que la pasada corra de nuevo: reintenta "
        "`b2g chain` (es incremental e idempotente; solo pide lo que falta). "
        f"Causa: {reason}"
    )


def _run_chain_preview(
    store_path: str | Path,
    *,
    direction: Literal["backward", "forward", "both"],
    depth: int,
    max_candidates: int | None,
    ids: tuple[str, ...] = (),
    top: int | None = None,
    scope: str | None = None,
    provider: Provider = DEFAULT_PROVIDER,
    workspace_provider: Provider | None = None,
    materialize: bool = False,
    min_scent: float | None = None,
) -> dict[str, Any]:
    """Implementación del modo preview (dry-run) de ``run_chain``.

    Estima el crecimiento potencial del corpus **sin hacer fetch ni transicionar
    estado**.  Abre el store, lee el corpus y llama a ``Forager.preview()``.

    Con ``--ids``/``--top``/``--scope`` (#309), la estimación de fanout se
    acota al subconjunto de papers-origen resuelto — el preview refleja
    fielmente lo que haría el ``chain`` real subsecuente sin ``--preview``.

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        direction: Dirección pedida.
        depth: Profundidad (solo 1 implementado; >1 → DependencyError).
        max_candidates: Tope de candidatos.
        ids: IDs explícitos de papers-origen (``--ids``).
        top: Acota a las ``top`` semillas más "centrales" (``--top``).
        scope: Acota al scope ``all``/``accepted``/``seeds`` (``--scope``).
        provider: Carril sobre el que se estima (ADR 0053 D2.1).
        workspace_provider: Proveedor de la investigación; es el carril legacy
            si abrir el store dispara la migración v1→v2 (el preview no debe
            re-etiquetar un store de otro proveedor).

    Returns:
        Dict con las claves del envelope de preview (``preview=True``,
        ``estimated_candidates``, ``by_direction``, ``direction``,
        ``capped_by_max``, ``forward_requires_fetch``, ``forward_from_cited_by``,
        ``origin_count``: cuántos papers-origen participan del fanout estimado).
    """
    from bib2graph.foraging import Forager

    store = open_store(store_path, provider, workspace_provider or provider)
    try:
        corpus = store.load()

        origin_ids = _resolve_origin_ids(corpus, ids=ids, top=top, scope=scope)
        rows = corpus.to_arrow().to_pylist()
        if origin_ids is not None:
            # Contar PAPERS (filas), no entradas del set (que incluye tanto
            # id como source_id por paper — contar el set duplicaría).
            origin_count = sum(
                1
                for row in rows
                if str(row.get(Col.ID)) in origin_ids
                or str(row.get(Col.SOURCE_ID)) in origin_ids
            )
        else:
            # Comportamiento actual sin scoping: origen = todas las semillas.
            origin_count = sum(1 for row in rows if row.get(Col.IS_SEED))

        try:
            forager = Forager(
                None,  # source no se usa en preview()
                depth=depth,
                max_candidates=max_candidates,
                origin_ids=origin_ids,
            )
        except NotImplementedError as exc:
            raise DependencyError(
                f"Profundidad {depth} no soportada aún: {exc}. "
                "Usa depth=1 (por defecto)."
            ) from exc

        growth = forager.preview(corpus, direction=direction)
        materialize_estimate: int | None = None
        if materialize:
            threshold = min_scent if min_scent is not None else 1.0
            materialize_estimate = sum(
                1 for _, sc in forager.backward_ranking(corpus) if sc >= threshold
            )
    finally:
        store.close()

    warnings: list[str] = []
    if growth.forward_requires_fetch:
        warnings.append(
            "El crecimiento forward no puede estimarse sin red: el corpus no tiene "
            "`cited_by_id` poblado. " + COCITATION_HINT
        )

    preview_result: dict[str, Any] = {
        "preview": True,
        "direction": direction,
        "estimated_candidates": growth.estimated_new,
        "by_direction": growth.by_direction,
        "capped_by_max": growth.capped_by_max,
        "forward_requires_fetch": growth.forward_requires_fetch,
        "forward_from_cited_by": growth.forward_from_cited_by,
        # #309: cuántos papers-origen participan del fanout estimado (todas
        # las semillas si no se pasó --ids/--top/--scope).
        "origin_count": origin_count,
        "warnings": warnings,
    }
    if materialize_estimate is not None:
        from bib2graph.foraging.forager import MATERIALIZE_BATCH

        # ADR 0064: cuántas referencias traería --materialize y cuántas
        # llamadas (un request por lote) costaría, sin contar la pasada refs→DOI.
        preview_result["materialize_estimate"] = materialize_estimate
        preview_result["materialize_calls"] = -(
            -materialize_estimate // MATERIALIZE_BATCH
        )
    return preview_result


# Comando Click
@click.command("chain")
@click.option(
    "--direction",
    type=click.Choice(["backward", "forward", "both"]),
    default="both",
    show_default=True,
    help="Dirección del chaining.",
)
@click.option(
    "--depth",
    type=int,
    default=1,
    show_default=True,
    help="Profundidad del chaining (solo 1 soportado).",
)
@click.option(
    "--max-candidates",
    type=int,
    default=None,
    help="Tope de candidatos (sin límite por defecto).",
)
@click.option(
    "--max-citing",
    "max_citing_per_paper",
    type=int,
    default=50,
    show_default=True,
    help="Presupuesto de citantes por semilla en forward chaining.",
)
@click.option(
    "--email",
    default=None,
    help="Email para el polite pool de OpenAlex.",
)
@click.option(
    "--preview",
    "preview",
    is_flag=True,
    default=False,
    help=(
        "Estima el crecimiento potencial SIN fetchear ni modificar el corpus "
        "(dry-run).  Backward: exacto desde references_id.  Forward: exacto "
        "si el corpus tiene cited_by_id (poblado por un chain forward previo), "
        "si no, indica que se necesita fetch."
    ),
)
@click.option(
    "--since",
    "since_str",
    default=None,
    help=(
        "Forrajeo incremental: solo trae citantes publicados desde esta fecha.  "
        "Acepta fecha ISO (YYYY-MM-DD) o atajo relativo (90d, 6m, 1y).  "
        "Fuerza direction=forward y transiciona a MONITORED (no a FORAGED).  "
        "Incompatible con --direction backward."
    ),
)
@click.option(
    "--ids",
    "ids",
    multiple=True,
    help=(
        "Forrajea SOLO desde estos papers-origen (repetible: --ids ID1 --ids ID2). "
        "Mutuamente excluyente con --top/--scope.  Sin este flag (default): "
        "todas las semillas (comportamiento actual, sin cambios)."
    ),
)
@click.option(
    "--top",
    "top",
    type=int,
    default=None,
    help=(
        "Forrajea desde las N semillas con más referencias (desempate por "
        "id). "
        "Mutuamente excluyente con --ids/--scope."
    ),
)
@click.option(
    "--scope",
    "scope",
    type=click.Choice(["active", "all", "accepted", "seeds"]),
    default=None,
    help=(
        "Forrajea desde este subconjunto del corpus (reusa Corpus.scoped; "
        "'active' = todo menos rechazados). "
        "Mutuamente excluyente con --ids/--top."
    ),
)
@click.option(
    "--budget",
    "budget",
    type=int,
    default=None,
    help=(
        "Tope de llamadas HTTP a OpenAlex: forward chaining MÁS la pasada "
        "refs→DOI (un request por lote de 100 referencias sin resolver).  Al "
        "alcanzarlo, PARA y reporta el estado parcial (papers materializados, "
        "budget usado) — nunca reintenta.  Sin límite por defecto."
    ),
)
@click.option(
    "--materialize",
    "materialize",
    is_flag=True,
    default=False,
    help=(
        "Backward: además de registrar las referencias observadas, las TRAE por "
        "ID y las incorpora al corpus como candidatas 'chaining:backward' (no "
        "semillas).  Exige un tope: --min-scent y/o --max-candidates.  Un "
        "request por lote de 100 (cuenta contra --budget)."
    ),
)
@click.option(
    "--min-scent",
    "min_scent",
    type=float,
    default=None,
    help=(
        "Con --materialize: solo las referencias citadas por al menos N "
        "papers-origen (scent backward >= N)."
    ),
)
@click.option(
    "--restart",
    "restart",
    is_flag=True,
    default=False,
    help=(
        "Descarta el avance de un forward cortado por --budget y empieza desde "
        "la primera semilla.  Por defecto la próxima corrida sigue por las "
        "semillas que faltaban."
    ),
)
@source_option
@json_option
@click.pass_context
@handle_errors("chain")
def chain_cmd(
    ctx: click.Context,
    direction: str,
    depth: int,
    max_candidates: int | None,
    max_citing_per_paper: int,
    email: str | None,
    preview: bool,
    since_str: str | None,
    ids: tuple[str, ...],
    top: int | None,
    scope: str | None,
    budget: int | None,
    materialize: bool,
    min_scent: float | None,
    restart: bool,
    source: str | None,
    json_output: bool,
) -> None:
    """Expande el corpus con candidatos rankeados por information scent.

    Con --preview (dry-run), solo muestra la estimación de crecimiento sin
    tocar la red ni el corpus.  Sin --preview, transiciona el estado a FORAGED.

    Guardarraíles anti-footgun (#309): --ids/--top/--scope acotan de qué
    papers-origen se forrajea (sin ninguno: todas las semillas, igual que
    siempre); --budget topa las llamadas HTTP y para limpio al agotarse, y
    la próxima corrida retoma el forward por las semillas que faltaban
    (--restart empieza de cero).
    """
    from bib2graph.cli._options import parse_since

    ws = resolve_workspace(ctx.obj)
    store_path = ws.library_path

    # ADR 0053 D1.2: --source > workspace.json.source > openalex.
    provider, origin = resolve_provider(source, ws)
    reject_email_for(provider, email)

    # Parsear --since en la frontera (R2/ADR 0017): el reloj se fija aquí.
    since: date | None = None
    if since_str is not None:
        since = parse_since(since_str, now=datetime.now(UTC).date())

    data = run_chain(
        store_path,
        direction=direction,  # type: ignore[arg-type]
        depth=depth,
        max_candidates=max_candidates,
        max_citing_per_paper=max_citing_per_paper,
        email=email,
        preview=preview,
        since=since,
        ids=ids,
        top=top,
        scope=scope,
        budget=budget,
        provider=provider,
        workspace_provider=ws.provider,
        materialize=materialize,
        min_scent=min_scent,
        restart=restart,
    )

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    # Canal único de warnings: top-level del envelope, NO duplicados en data
    # (mismo criterio que build.py).  run_chain conserva data["warnings"] para
    # sus tests; el pop ocurre solo en la superficie CLI.
    chain_warns: list[str] = list(data.pop("warnings", None) or [])

    if json_mode(json_output):
        envelope = build_envelope(
            command="chain",
            ok=True,
            data=data,
            exit_code=0,
            warnings=chain_warns + workspace_walkup_warning(ws),
        )
        emit(envelope)
    elif preview:
        emit_human(f"[preview] Dirección: {data['direction']}")
        emit_human(f"[preview] Papers-origen: {data['origin_count']}")
        emit_human(f"[preview] Candidatos potenciales: {data['estimated_candidates']}")
        for dir_name, count in data["by_direction"].items():
            emit_human(f"  {dir_name}: {count}")
        if data["capped_by_max"]:
            emit_human(f"  (acotado por --max-candidates={max_candidates})")
        if "materialize_estimate" in data:
            emit_human(
                f"[preview] --materialize traería {data['materialize_estimate']} "
                f"referencias ({data['materialize_calls']} llamadas)"
            )
        for warning in chain_warns:
            emit_human(f"Aviso: {warning}")
    else:
        emit_human(f"Candidatos encontrados: {data['candidates_found']}")
        emit_human(f"Total en corpus: {data['total_papers']}")
        fr = data.get("forward_resume")
        if fr and (fr["pending"] or fr["skipped"]):
            emit_human(
                f"Semillas forward: {fr['done']} completadas en esta corrida, "
                f"{fr['skipped']} de corridas anteriores, {fr['pending']} pendientes"
            )
        if data["ranking_preview"]:
            emit_human("Top candidatos por scent:")
            for item in data["ranking_preview"][:5]:
                emit_human(f"  {item['id']}: {item['scent']:.3f}")
        if "materialize" in data:
            emit_human(
                f"Referencias incorporadas (chaining:backward): {data['materialized']}"
            )
        if data.get("next_commands"):
            # ADR 0064 (#435): el backward dice cuántas quedaron registradas
            # (no incorporadas) y cómo verlas/incorporarlas.
            emit_human(
                f"Referencias registradas sin incorporar: "
                f"{data['registered_refs_total']} (nuevas: {data['registered_refs']})"
            )
            emit_human(f"  Ver las más citadas:  {data['next_commands'][0]}")
            emit_human(f"  Incorporarlas:        {data['next_commands'][1]}")
        # #432: el corte por --budget (forrajeo o refs→DOI) ya viene como
        # warning accionable en ``chain_warns``; no se repite aquí.
        for warning in chain_warns:
            emit_human(f"Aviso: {warning}")
