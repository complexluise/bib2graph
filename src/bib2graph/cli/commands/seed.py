"""cli.commands.seed — Subcomando ``b2g seed``.

Siembra el corpus desde una ecuación de búsqueda en OpenAlex, desde un
YAML declarativo, o desde un archivo BibTeX local.

Tres modos mutuamente excluyentes (exactamente uno requerido):
  --equation '<texto>'    siembra desde OpenAlex con la ecuación dada.
  --spec equation.yaml    siembra desde OpenAlex con los parámetros del YAML
                          (mismo resultado que ``--equation`` + flags).
  --from-bib archivo.bib  siembra desde un archivo BibTeX local (sin red).

R3 — reseed: si ya había un estado previo en el store (no es la primera
siembra), la acción se trata como ``reseed`` → loop-back a SEEDED con
ronda++ (ADR 0016 enmendado).  El corpus acumulado (lo curado) se conserva.

ADR 0030 — capa declarativa: ``--spec`` es equivalente a pasar ``--equation``
con los flags correspondientes; los campos del YAML mapean 1:1 a los argumentos
de ``run_seed``.

Para cargar un corpus curado desde un parquet sin red, usá ``b2g snapshot restore``.
"""

from __future__ import annotations

import json
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import click
from pydantic import ValidationError

from bib2graph.cli._envelope import build_envelope, emit, emit_human
from bib2graph.cli._errors import (
    DataError,
    DependencyError,
    NetworkError,
    UsageError,
    handle_errors,
)
from bib2graph.cli._ingest import normalize_and_dedup
from bib2graph.cli._options import (
    json_mode,
    json_option,
    provider_echo,
    reject_email_for,
    resolve_provider,
    source_option,
)
from bib2graph.cli._store import (
    open_store,
    resolve_workspace,
    workspace_echo,
    workspace_walkup_warning,
)
from bib2graph.cli.commands._seed_preview import (
    measure_seed_query,
    parse_windows,
    preview_seed_query,
    render_batch_human,
    render_preview_human,
)
from bib2graph.constants import DEFAULT_PROVIDER, Provider
from bib2graph.sources.equation import EquationSpec
from bib2graph.sources.registry import Capability, has, make_source, require

__all__ = ["preview_seed_query", "run_seed", "run_seed_from_bib", "seed_cmd"]

# #266: comando exacto por instalador (el ``uv sync --extra`` solo sirve en un
# checkout del repo; un agente que instaló el CLI necesita la forma de su instalador).
_MSG_BIBTEX_EXTRA = (
    "bibtexparser no está instalado: --from-bib necesita el extra [bibtex]. "
    "Instalalo con el mismo instalador que usaste para bib2graph: "
    'uv tool install "bib2graph[bibtex]" (CLI instalado con uv tool) · '
    'uv add "bib2graph[bibtex]" (proyecto uv) · '
    'pip install "bib2graph[bibtex]" (pip, en el mismo entorno de b2g). '
    "Luego re-corré el mismo comando."
)


def _net_new(total_before: int, total_after: int, fetched: int) -> int:
    """Papers realmente nuevos: delta del corpus del carril, acotado a [0, fetched].

    ``len(fetched)`` cuenta lo traído, incluidos los que ya estaban o colapsan
    por dedup; el delta del total del carril es lo que de verdad entró (#359).
    """
    return max(0, min(fetched, total_after - total_before))


def _split_counts(
    existing_ids: set[str],
    batch_ids: list[str],
    total_before: int,
    total_after: int,
) -> tuple[int, int, int]:
    """Parte lo traído en ``(added, existing, duplicated_in_batch)`` (H4, e2e 0.16).

    Invariante: ``added + existing + duplicated_in_batch == len(batch_ids)``.

    - ``added``: delta del total del carril (#359), acotado a lo traído.
    - ``existing``: ids únicos del lote que ya estaban en el carril antes de sembrar.
    - ``duplicated_in_batch``: el resto, es decir los colapsados por dedup
      dentro del mismo lote.
    """
    fetched = len(batch_ids)
    added = _net_new(total_before, total_after, fetched)
    existing = min(len(set(batch_ids) & existing_ids), fetched - added)
    return added, existing, fetched - added - existing


def _count_untitled(corpus: Any) -> int:
    """Cuenta registros ingestados sin título (vacío o nulo) (#337)."""
    from bib2graph.constants import Col

    return sum(1 for t in corpus.to_arrow().column(Col.TITLE).to_pylist() if not t)


def _bib_network_warnings(
    data: dict[str, Any], bib_path: str, *, resolved: bool
) -> list[str]:
    """Avisos de ``--from-bib`` sobre la red a OpenAlex (#266).

    - Sin ``--resolve``: el corpus queda como metadata local (sin ``source_id``),
      así que ``chain`` trae 0 y ``build`` da redes vacías hasta resolver. Se
      avisa desde el inicio, no recién en ``build``.
    - Con ``--resolve`` y 0 papers con DOI: explica la causa del 0 (el ``.bib``
      no trae campo ``doi``) y el siguiente paso.
    - Con ``--resolve``, DOIs pendientes y 0 resueltos: OpenAlex no reconoció
      ninguno.
    """
    if not resolved:
        if int(data.get("papers_fetched", 0)) == 0:
            return []
        return [
            "Sembrado desde .bib sin --resolve: estos papers son solo metadata local "
            "(sin source_id de OpenAlex, sin referencias ni autores enlazados), así que "
            "`b2g chain` traerá 0 candidatos y `b2g build` dará redes vacías. "
            "Siguiente paso (requiere red a api.openalex.org y campo `doi` en el .bib): "
            f"`b2g seed --from-bib {bib_path} --resolve --email <tu@email>` "
            "(idempotente: solo resuelve lo pendiente)."
        ]
    r = data.get("resolve")
    if not isinstance(r, dict):
        return []
    total_with_doi = int(r.get("total_with_doi", 0))
    if total_with_doi == 0:
        return [
            "0 papers con DOI en el corpus: el .bib no trae el campo `doi`, así que no "
            "hay nada que resolver contra OpenAlex (chain y build seguirán vacíos). "
            "Agregá `doi = {10.xxxx/...}` a las entradas y re-corré "
            f"`b2g seed --from-bib {bib_path} --resolve`, o sembrá desde OpenAlex con "
            "`b2g seed --equation '<ecuación>'`."
        ]
    pending = total_with_doi - int(r.get("already_resolved", 0))
    listed = _unresolved_listing(r)
    if pending > 0 and int(r.get("resolved", 0)) == 0:
        return [
            f"OpenAlex no reconoció ninguno de los {pending} DOI(s) pendientes"
            f"{listed}: revisá que estén bien escritos (p. ej. `10.1234/abcd`, sin "
            "URL rota) o sembrá desde OpenAlex con `b2g seed --equation '<ecuación>'`."
        ]
    unresolved = int(r.get("unresolved", 0))
    if unresolved > 0:
        return [
            f"OpenAlex no reconoció {unresolved} de los {pending} DOI(s) pendientes"
            f"{listed}: esos papers quedan sin source_id (chain no los expande). "
            "Revisá que estén bien escritos; la lista (hasta 50) está en "
            "data.resolve.unresolved_dois."
        ]
    return []


def _unresolved_listing(r: dict[str, Any], shown: int = 5) -> str:
    """Sufijo ``" (a, b, … y N más)"`` con los DOIs no resueltos (#433)."""
    dois = [str(d) for d in r.get("unresolved_dois") or []]
    if not dois:
        return ""
    total = int(r.get("unresolved", len(dois)))
    more = f" y {total - shown} más" if total > shown else ""
    return f" ({', '.join(dois[:shown])}{more})"


def _seed_warnings(data: dict[str, Any]) -> list[str]:
    """Advertencias de ingesta (registros sin título)."""
    out: list[str] = []
    n = int(data.get("untitled", 0))
    if n:
        out.append(
            f"{n} registros ingestados sin título; `b2g validate` los reporta "
            "(rechazalos con `b2g curate reject` si no sirven)."
        )
    skipped = int(data.get("skipped_entries", 0))
    if skipped:
        out.append(
            f"{skipped} entrada(s) del .bib se descartaron por no tener título "
            "(no cuentan en papers_fetched); completá el campo `title` y re-sembrá."
        )
    out.extend(str(w) for w in data.get("load_warnings", []))
    if data.get("truncated"):
        universe = data.get("universe")
        of = (
            f"un universo de {universe}"
            if universe is not None
            else "un universo desconocido"
        )
        out.append(
            f"La siembra llegó al tope --max-results={data['max_results']}: se "
            f"trajeron {data['papers_fetched']} de {of}. El corpus es una muestra; "
            "subí --max-results, acotá la ecuación (--min-year, --type, --language, "
            "--exclude) o medí antes con `b2g seed --preview`."
        )
    return out


def _truncation(fetched: int, max_results: int | None, universe: int | None) -> bool:
    """``True`` si la siembra se cortó por ``--max-results`` (ADR 0067 D4).

    Con universo conocido: el universo supera el tope. Sin universo: lo traído
    llegó al tope (puede haber más).
    """
    if max_results is None:
        return False
    if universe is not None:
        return universe > max_results
    return fetched >= max_results


def _human_counts(data: dict[str, Any], suffix: str = "") -> None:
    """Línea humana: nuevos vs ya existentes, más warnings."""
    emit_human(
        f"Sembrados {data['papers_added']} papers nuevos{suffix} "
        f"({data['papers_existing']} ya existían"
        + (
            f", {data['papers_duplicated_in_batch']} duplicados en el lote"
            if data.get("papers_duplicated_in_batch")
            else ""
        )
        + f"; {data['papers_fetched']} traídos)."
    )
    for w in _seed_warnings(data):
        emit_human(f"Advertencia: {w}")


# Función núcleo: siembra desde OpenAlex (testeable, sin Click)


def run_seed(
    store_path: str | Path,
    equation: str,
    *,
    native: bool = False,
    email: str | None = None,
    transport: Any = None,
    max_results: int | None = None,
    exclude: list[str] | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    provider: Provider = DEFAULT_PROVIDER,
    workspace_provider: Provider | None = None,
    types: list[str] | None = None,
    languages: list[str] | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    """Siembra el corpus desde el proveedor elegido y persiste en el store.

    Lee el estado actual del store, siembra los papers de la ecuación,
    hace merge con el corpus existente, persiste y transiciona a SEEDED.

    ``types``/``languages`` se traducen a ``type:``/``language:`` de OpenAlex
    (capacidad ``seed_filters``); ``label`` se guarda en ``equations.label``
    (ADR 0067 D2/D5).

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        equation: Ecuación de búsqueda (WoS-style o nativa si ``native=True``).
        native: Si es ``True``, pasa la ecuación cruda a OpenAlex sin traducir.
        email: Email para el polite pool de OpenAlex.
        transport: Transport inyectable para tests (``httpx.MockTransport``).
        max_results: Tope de resultados a traer de OpenAlex (#14).  ``None``
            usa el default del source (200).
        exclude: Términos a excluir del título/abstract vía ``AND NOT`` (#30).
            ``None`` o lista vacía = sin exclusiones.
        min_year: Año mínimo de publicación.  Genera
            ``from_publication_date:<min_year>-01-01`` en el filtro de OpenAlex.
        max_year: Año máximo de publicación.  Genera
            ``to_publication_date:<max_year>-12-31`` en el filtro de OpenAlex.
        provider: Proveedor (ADR 0053 D1).  Default ``openalex``.
        workspace_provider: Proveedor de la investigación (``workspace.json.source``):
            es el carril legacy con el que se etiqueta un store v1 si abrirlo
            dispara la migración (ADR 0053 D2.4); ``None`` = ``provider``.

    Returns:
        Dict con ``executed_query``, ``translation_report``, ``papers_added``,
        ``total_papers``, ``round``, ``reseeded``, ``label``, ``universe``,
        ``max_results`` y ``truncated`` (ADR 0067 D4).

    Raises:
        DataError: Si la ecuación está vacía.
        UsageError: Si un tipo o idioma no tiene forma válida.
        DependencyError: Si el proveedor no declara una capacidad requerida
            (``seed_filters`` con ``--native/--exclude/--min-year/--max-year/
            --type/--language``); falla antes de tocar la red.
        NetworkError: Si falla la conexión al proveedor.
        StoreError: Si el store está bloqueado.
    """
    from bib2graph.cycle import apply_transition
    from bib2graph.sources.equation import normalize_languages, normalize_types

    if not equation or not equation.strip():
        raise DataError("La ecuación de búsqueda no puede estar vacía.")
    try:
        types = normalize_types(types or [])
        languages = normalize_languages(languages or [])
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    label = (label or "").strip() or None
    if native and any(t and t.strip() for t in exclude or []):
        # ADR 0067 D2: no se ignora en silencio (misma regla que ``_translate``).
        raise UsageError(
            "--exclude no se combina con --native: las exclusiones van dentro del "
            "title_and_abstract.search, que en modo nativo escribís vos. Agregá "
            'AND NOT "<término>" dentro de tu .search:(…).'
        )

    # ADR 0053 D1.4: capacidades verificadas ANTES de abrir el store o la red;
    # nunca se ignora un flag en silencio.
    require(provider, Capability.SEED)
    if (
        native
        or exclude
        or types
        or languages
        or min_year is not None
        or max_year is not None
    ):
        require(provider, Capability.SEED_FILTERS)

    merged_backend_close = None
    store = open_store(store_path, provider, workspace_provider or provider)
    try:
        existing = store.load()
        total_before = len(existing)
        existing_ids = set(existing.to_arrow().column("id").to_pylist())

        # R3 — reseed: si ya había un estado previo, es un re-sembrado.
        current_state = store.backend.loop_state()
        current_round = store.backend.loop_round()
        if current_state is not None:
            # Re-sembrado (la idea muta): reseed → SEEDED, ronda++
            new_state, new_round = apply_transition(
                current_state, "reseed", current_round
            )
        else:
            new_state, new_round = apply_transition(None, "seed", current_round)

        try:
            try:
                source = make_source(
                    provider,
                    email=email,
                    transport=transport,
                    max_results=max_results,
                )
            except ValueError as exc:  # p. ej. max_results fuera de rango en S2
                raise UsageError(str(exc)) from exc
            if has(provider, Capability.SEED_FILTERS):
                result = source.seed(
                    equation,
                    native=native,
                    exclude=exclude,
                    min_year=min_year,
                    max_year=max_year,
                    types=types,
                    languages=languages,
                )
            else:
                # Proveedor sin filtros de ecuación (S2): query nativa tal cual
                # (los flags de filtro ya fallaron en require() arriba).
                result = source.seed(equation)
        except ImportError as exc:
            raise NetworkError(
                f"Error importando httpx: {exc}. Verificá la instalación del núcleo."
            ) from exc
        # httpx.HTTPError y subclases (ConnectError, TimeoutException,
        # RemoteProtocolError, TransportError, etc.) se dejan propagar: el
        # decorador @handle_errors las captura por tipo y emite exit 4.

        # Merge primero, dedup después sobre el corpus COMPLETO (fix bug cross-biblioteca).
        # El reloj se fija UNA vez por invocación (R2).
        ingest_at = datetime.now(UTC)
        merged = existing.merge(result.corpus)
        merged_deduped = normalize_and_dedup(merged, applied_at=ingest_at)
        total_papers = len(merged_deduped)
        papers_fetched = len(result.corpus)
        papers_added, papers_existing, papers_dup = _split_counts(
            existing_ids,
            result.corpus.to_arrow().column("id").to_pylist(),
            total_before,
            total_papers,
        )
        untitled = _count_untitled(result.corpus)
        # Capturá close() del backend CLONADO (merged._backend, no merged_deduped)
        # normalize_and_dedup devuelve un corpus con InMemoryBackend;
        # el clone DuckDB está en merged._backend (fix #93).
        merged_backend_close = getattr(merged._backend, "close", None)
        store.persist_replace(merged_deduped)
        store.backend.set_loop_state(new_state, cycle_round=new_round)

        # ADR 0050 (D1): persistir la ecuación en la tabla lateral ``equations``
        # de la biblioteca viva (antes solo se sellaba en el manifest del
        # snapshot; ver `Corpus.snapshot`). Idempotente por `equation_id` (PK).
        for eq_ref in result.corpus.manifest.equations:
            store.backend.persist_equation(
                eq_ref.equation_id,
                engine=eq_ref.engine or provider.value,
                raw_query=str(eq_ref.params.get("raw_query", equation)),
                params_json=json.dumps(eq_ref.params, ensure_ascii=False),
                label=label,
                created_at=eq_ref.created_at,
            )
        # ADR 0053 Corte 2 (D4 de 0042): source_id → external_ids[engine].
        # Idempotente y al final: si algo falla antes, la próxima ingesta lo rellena.
        store.register_external_ids(merged_deduped)
    finally:
        # Ver run_seed_from_bib: cierra explícitamente las conexiones DuckDB
        # para evitar segfault en Linux ante llamadas consecutivas al mismo archivo.
        if merged_backend_close is not None:
            merged_backend_close()
        store.close()

    # ADR 0067 D4 (#437): avisar cuando la siembra es una muestra del universo.
    effective_max = getattr(source, "max_results", max_results)
    universe = getattr(result, "universe", None)
    return {
        "executed_query": result.executed_query,
        "translation_report": result.translation_report,
        "papers_added": papers_added,
        "papers_fetched": papers_fetched,
        "papers_existing": papers_existing,
        "papers_duplicated_in_batch": papers_dup,
        "untitled": untitled,
        "total_papers": total_papers,
        "round": new_round,
        "reseeded": current_state is not None,
        "label": label,
        "universe": universe,
        "max_results": effective_max,
        "truncated": _truncation(papers_fetched, effective_max, universe),
    }


# Función núcleo: siembra desde BibTeX (testeable, sin Click)


def run_seed_from_bib(
    store_path: str | Path,
    bib_path: str | Path,
    *,
    resolve: bool = False,
    email: str | None = None,
    transport: Any = None,
    provider: Provider = DEFAULT_PROVIDER,
    workspace_provider: Provider | None = None,
) -> dict[str, Any]:
    """Siembra el corpus desde un archivo BibTeX y persiste en el store.

    Lee el archivo ``.bib`` con ``BibtexSource.load``, hace merge con el
    corpus existente, persiste y transiciona a SEEDED (o reseed si ya había
    un estado previo, igual que ``run_seed``).

    Sin red: no instancia ``OpenAlexSource`` ni hace requests.  Todos los
    papers cargados quedan con ``is_seed=True`` y
    ``curation_status='candidate'``.

    Si ``resolve=True``, encadena la resolución DOI→source_id después de
    la siembra (llama a ``service.resolve.resolve_dois``).  El ``email``
    se propaga al polite pool de OpenAlex en esa llamada (cierra GAP-2,
    ADR 0035 / issue #112).

    Mapea ``ImportError`` de ``bibtexparser`` a ``DependencyError`` (exit 3),
    igual que el patrón de ``[dedup]``.  El ``ImportError`` de la ruta OpenAlex
    (httpx) NO aplica acá.

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        bib_path: Ruta al archivo ``.bib``.
        resolve: Si es ``True``, encadena la resolución DOI→source_id tras
            la siembra.  Default ``False``.
        email: Email para el polite pool de OpenAlex (solo relevante cuando
            ``resolve=True``).
        transport: Transport inyectable para tests (``httpx.MockTransport``);
            solo relevante cuando ``resolve=True``.
        provider: Proveedor (ADR 0053 D1); solo relevante con ``resolve=True``,
            que exige la capacidad ``resolve_doi``.
        workspace_provider: Proveedor de la investigación (``workspace.json.source``):
            es el carril legacy con el que se etiqueta un store v1 si abrirlo
            dispara la migración (ADR 0053 D2.4); ``None`` = ``provider``.

    Returns:
        Dict con ``papers_added``, ``total_papers``, ``round``, ``reseeded``.
        Si ``resolve=True``, suma ``resolve`` con las métricas de resolución.
        No incluye ``executed_query`` ni ``translation_report`` (no aplican
        a BibTeX).

    Raises:
        DependencyError: Si ``bibtexparser`` no está instalado (exit 3).
        DataError: Si el archivo ``.bib`` no existe o está mal formado.
        NetworkError: Si ``resolve=True`` y falla la conexión a OpenAlex.
        StoreError: Si el store está bloqueado.
    """
    from bib2graph.cycle import apply_transition
    from bib2graph.sources.bibtex import BibtexSource

    if resolve:
        # ADR 0053 D1.4: antes de abrir el store o tocar la red.
        require(provider, Capability.RESOLVE_DOI)

    resolved_bib = Path(bib_path)
    if not resolved_bib.exists():
        raise DataError(
            f"El archivo BibTeX '{resolved_bib}' no existe. "
            "Verificá la ruta al archivo .bib."
        )

    merged_backend_close = None
    store = open_store(store_path, provider, workspace_provider or provider)
    resolve_data: dict[str, Any] | None = None
    try:
        existing = store.load()
        total_before = len(existing)
        existing_ids = set(existing.to_arrow().column("id").to_pylist())

        # R3 — reseed: misma lógica que run_seed.
        current_state = store.backend.loop_state()
        current_round = store.backend.loop_round()
        if current_state is not None:
            new_state, new_round = apply_transition(
                current_state, "reseed", current_round
            )
        else:
            new_state, new_round = apply_transition(None, "seed", current_round)

        try:
            source = BibtexSource(provider=provider)
            # H5: los avisos del parser (entradas descartadas, archivo vacío) se
            # capturan y viajan al envelope; no salen crudos por stderr.
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                corpus = source.load(str(resolved_bib))
            load_warnings = [
                str(w.message)
                for w in caught
                if issubclass(w.category, UserWarning)
                and "no tener título" not in str(w.message)  # ya va en skipped_entries
            ]
        except ImportError as exc:
            raise DependencyError(_MSG_BIBTEX_EXTRA) from exc
        except ValueError as exc:
            raise DataError(str(exc)) from exc

        # Merge primero, dedup después sobre el corpus COMPLETO (fix bug cross-biblioteca).
        # El reloj se fija UNA vez por invocación (R2).
        ingest_at = datetime.now(UTC)
        merged = existing.merge(corpus)
        merged_deduped = normalize_and_dedup(merged, applied_at=ingest_at)
        total_papers = len(merged_deduped)
        papers_fetched = len(corpus)
        papers_added, papers_existing, papers_dup = _split_counts(
            existing_ids,
            cast("list[str]", corpus.to_arrow().column("id").to_pylist()),
            total_before,
            total_papers,
        )
        untitled = _count_untitled(corpus)
        # Capturá close() del backend CLONADO (merged._backend, no merged_deduped)
        # antes de persistir.  normalize_and_dedup devuelve un corpus con
        # InMemoryBackend; el clone DuckDB está en merged._backend (fix #93).
        merged_backend_close = getattr(merged._backend, "close", None)
        store.persist_replace(merged_deduped)
        store.backend.set_loop_state(new_state, cycle_round=new_round)
        # Filas sin source_id (--from-bib sin --resolve) no se registran; las
        # resueltas por --resolve las registra ``_resolve_dois_on_store``.
        # Idempotente y al final: si algo falla antes, la próxima ingesta lo rellena.
        store.register_external_ids(merged_deduped)

        # Encadenar resolución DOI→source_id DENTRO del mismo try, con el store
        # ya abierto.  Llamar a resolve_dois(store_path) tras store.close() reabre
        # el mismo .duckdb en el mismo proceso y corrompe las UDFs de DuckDB →
        # segfault (exit 139, #110, #93).  _resolve_dois_on_store opera sobre el
        # store abierto sin ciclo de vida propio.
        if resolve:
            from bib2graph.service.resolve import _resolve_dois_on_store

            resolve_data = _resolve_dois_on_store(
                store, email=email, transport=transport
            )
    finally:
        # Cierra explícitamente TODAS las conexiones DuckDB de esta
        # invocación.  En Linux DuckDB retiene el lock de archivo hasta
        # close() explícito; depender del GC entre llamadas consecutivas
        # sobre el mismo archivo causa segfault (exit 139).
        #
        # merged._backend es una conexión DuckDB CLONADA abierta por
        # Corpus.merge() → DuckDBBackend._clone(); debe cerrarse antes de
        # que la siguiente llamada abra el mismo archivo en disco.
        if merged_backend_close is not None:
            merged_backend_close()
        store.close()

    seed_result: dict[str, Any] = {
        "papers_added": papers_added,
        "papers_fetched": papers_fetched,
        "papers_existing": papers_existing,
        "papers_duplicated_in_batch": papers_dup,
        "untitled": untitled,
        "skipped_entries": source.skipped_entries,
        "load_warnings": load_warnings,
        "total_papers": total_papers,
        "round": new_round,
        "reseeded": current_state is not None,
    }

    if resolve_data is not None:
        seed_result["resolve"] = resolve_data

    return seed_result


def _preview_provider(ctx: click.Context, flag: str | None) -> tuple[Provider, Any]:
    """Proveedor del ``--preview`` (puro: funciona fuera de un workspace).

    ``--source`` gana; si no, se usa el del workspace si existe, y si no hay
    workspace, el default.  Un ``workspace.json`` inválido sí falla.
    """
    from bib2graph.workspace import (
        Workspace,
        WorkspaceManifestError,
        WorkspaceNotFoundError,
    )

    if flag is not None:
        return Provider(flag), "flag"
    try:
        ws = Workspace.resolve(workspace=ctx.obj.get("workspace"))
    except WorkspaceNotFoundError:
        return DEFAULT_PROVIDER, "default"
    except WorkspaceManifestError as exc:
        raise UsageError(str(exc)) from exc
    return resolve_provider(None, ws)


# Ecuación desde flags / spec / lote (ADR 0067): todo pasa por ``EquationSpec``


def _flag_fields(
    *,
    native: bool,
    max_results: int | None,
    exclude: tuple[str, ...],
    min_year: int | None,
    max_year: int | None,
    types: tuple[str, ...],
    languages: tuple[str, ...],
    label: str | None,
) -> dict[str, Any]:
    """Campos de ``EquationSpec`` dados explícitamente por flag (los demás se omiten)."""
    given: dict[str, Any] = {
        "native": native or None,
        "max_results": max_results,
        "exclude": list(exclude) or None,
        "min_year": min_year,
        "max_year": max_year,
        "types": list(types) or None,
        "languages": list(languages) or None,
        "label": label,
    }
    return {k: v for k, v in given.items() if v is not None}


def _validation_message(exc: ValidationError) -> str:
    first = exc.errors()[0]
    field = ".".join(str(loc) for loc in first["loc"]) or "<root>"
    return f"campo '{field}': {first['msg']}"


def _equation_spec(
    equation: str | None, spec_path: str | None, flags: dict[str, Any]
) -> EquationSpec:
    """``EquationSpec`` de ``--equation`` + flags, o de ``--spec`` con los flags encima.

    Un flag dado explícitamente gana sobre el campo del YAML (nunca se ignora
    en silencio). Tipos/idiomas inválidos → ``UsageError``; YAML inválido →
    ``DataError``.
    """
    base: dict[str, Any]
    if spec_path is not None:
        from bib2graph.sources.equation import load_equation_spec

        try:
            base = load_equation_spec(spec_path).model_dump()
        except (ValueError, FileNotFoundError) as exc:
            raise DataError(str(exc)) from exc
    else:
        base = {"query": equation or ""}
    try:
        return EquationSpec(**{**base, **flags})
    except ValidationError as exc:
        raise UsageError(_validation_message(exc)) from exc


def _load_batch(path: str, flags: dict[str, Any]) -> list[EquationSpec]:
    """Lote de ``--batch``: los flags son defaults de las celdas vacías."""
    from bib2graph.sources.equation import load_equation_batch

    try:
        return load_equation_batch(path, defaults=flags)
    except (ValueError, FileNotFoundError) as exc:
        raise DataError(str(exc)) from exc


def _emit_batch_preview(
    specs: list[EquationSpec],
    *,
    provider: Provider,
    origin: Any,
    windows: list[int],
    offline: bool,
    email: str | None,
    json_output: bool,
) -> None:
    """Preview de cada ecuación del lote; un solo envelope con ``data.batch``."""
    items = [
        measure_seed_query(
            spec, provider=provider, windows=windows, offline=offline, email=email
        )
        for spec in specs
    ]
    # Los avisos por ecuación quedan en cada ítem; al envelope suben con su etiqueta.
    envelope_warnings = [
        f"[{item['label']}] {w}"
        for item in items
        for w in (*item.get("translation_report", []), *item.get("warnings", []))
    ]
    data = {
        "preview": True,
        "count": len(items),
        "windows": windows,
        "batch": items,
        "provider": provider_echo(provider, origin),
    }
    if json_mode(json_output):
        emit(
            build_envelope(
                command="seed",
                ok=True,
                data=data,
                exit_code=0,
                warnings=envelope_warnings or None,
            )
        )
    else:
        render_batch_human(items)


# Comando Click


@click.command("seed")
@click.option(
    "--equation",
    "equation",
    default=None,
    help=(
        "Ecuación de búsqueda bibliográfica (se traduce al proveedor de --source). Los términos "
        "se combinan en AND dentro de title_and_abstract.search: agregar términos "
        "REDUCE los resultados. Usá --preview para ver la query sin gastar la "
        "llamada, o --exclude para AND NOT."
    ),
)
@click.option(
    "--spec",
    "spec_path",
    default=None,
    type=click.Path(),
    help=(
        "Ruta a un YAML con la ecuación de búsqueda declarativa "
        "(equation.yaml; mutuamente excluyente con --equation y --from-bib)."
    ),
)
@click.option(
    "--from-bib",
    "bib_path",
    default=None,
    type=click.Path(),
    help=(
        "Ruta a un archivo BibTeX (.bib) para sembrar sin red "
        "(mutuamente excluyente con --equation y --spec; requiere el extra "
        "[bibtex]). Sin --resolve el corpus es solo metadata: chain y build "
        "quedan vacíos hasta resolver los DOIs contra OpenAlex."
    ),
)
@click.option(
    "--native",
    is_flag=True,
    default=False,
    help="Pasar la ecuación cruda a OpenAlex sin traducción (solo con --equation).",
)
@click.option(
    "--email",
    default=None,
    help="Email para el polite pool de OpenAlex (recomendado; solo con --equation/--spec).",
)
@click.option(
    "--max-results",
    "max_results",
    type=int,
    default=None,
    help=(
        "Tope de resultados a traer del proveedor, default: 200; S2 y DOAJ "
        "admiten 1..1000 (solo con --equation/--spec)."
    ),
)
@click.option(
    "--exclude",
    "exclude",
    multiple=True,
    help=(
        "Término a excluir del título/abstract (repetible; solo con --equation/--spec). "
        'Cada valor agrega AND NOT title_and_abstract.search:"…" al filtro.'
    ),
)
@click.option(
    "--min-year",
    "min_year",
    type=int,
    default=None,
    help=(
        "Año mínimo de publicación (solo con --equation/--spec). "
        "Genera from_publication_date:<min_year>-01-01 en el filtro de OpenAlex."
    ),
)
@click.option(
    "--max-year",
    "max_year",
    type=int,
    default=None,
    help=(
        "Año máximo de publicación (solo con --equation/--spec). "
        "Genera to_publication_date:<max_year>-12-31 en el filtro de OpenAlex."
    ),
)
@click.option(
    "--resolve",
    "do_resolve",
    is_flag=True,
    default=False,
    help=(
        "Tras cargar el .bib, resolver DOIs a source_id de OpenAlex "
        "(solo con --from-bib; resuelve automáticamente en la misma invocación)."
    ),
)
@click.option(
    "--preview",
    "preview",
    is_flag=True,
    default=False,
    help=(
        "Calibra SIN sembrar ni tocar el corpus (solo con --equation/--spec/--batch): "
        "muestra la query traducida, el universo (meta.count), conteos por ventana "
        "de años y el top 10 por citas. Con --offline solo traduce (sin red)."
    ),
)
@click.option(
    "--batch",
    "batch_path",
    default=None,
    type=click.Path(),
    help=(
        "TSV con varias ecuaciones para comparar con --preview (encabezado con "
        "columnas de equation.yaml: query obligatoria; label, types, languages, "
        "min_year, max_year, exclude, native, max_results opcionales; listas con |)."
    ),
)
@click.option(
    "--windows",
    "windows_raw",
    default=None,
    help=(
        "Años de corte para los conteos 'desde AÑO' del --preview, separados por "
        "coma (default: hace 10 y hace 5 años)."
    ),
)
@click.option(
    "--offline",
    is_flag=True,
    default=False,
    help="Con --preview: solo traduce la ecuación, sin consultar el universo.",
)
@click.option(
    "--type",
    "types",
    multiple=True,
    help=(
        "Tipo de obra de OpenAlex (repetible o separado por coma: article,preprint). "
        "Genera type:a|b en el filtro. Solo OpenAlex (S2/DOAJ → exit 3)."
    ),
)
@click.option(
    "--language",
    "languages",
    multiple=True,
    help=(
        "Idioma ISO 639-1 (repetible o separado por coma: es,pt). Genera "
        "language:es|pt en el filtro. Solo OpenAlex (S2/DOAJ → exit 3)."
    ),
)
@click.option(
    "--label",
    "label",
    default=None,
    help=(
        "Etiqueta de la ecuación (p. ej. un pilar o bloque). Se guarda con la "
        "ecuación y agrupa `b2g read stats --group-by label`."
    ),
)
@source_option
@json_option
@click.pass_context
@handle_errors("seed")
def seed_cmd(
    ctx: click.Context,
    equation: str | None,
    spec_path: str | None,
    bib_path: str | None,
    native: bool,
    email: str | None,
    max_results: int | None,
    exclude: tuple[str, ...],
    min_year: int | None,
    max_year: int | None,
    do_resolve: bool,
    preview: bool,
    batch_path: str | None,
    windows_raw: str | None,
    offline: bool,
    types: tuple[str, ...],
    languages: tuple[str, ...],
    label: str | None,
    source: str | None,
    json_output: bool,
) -> None:
    """Siembra el corpus. Exactamente uno de los modos es requerido.

    \b
    Modos mutuamente excluyentes:
      --equation '<texto>'    siembra desde OpenAlex con la ecuación dada.
      --spec equation.yaml    siembra desde OpenAlex con parámetros del YAML.
      --from-bib archivo.bib  siembra desde un archivo BibTeX local (sin red).
      --batch ecuaciones.tsv  compara varias ecuaciones (solo con --preview).

    \b
    Calibrar antes de sembrar (no escribe nada):
      b2g seed --equation '"policy mix"' --preview
      b2g seed --preview --batch ecuaciones.tsv --windows 2016,2022

    \b
    --from-bib sin --resolve NO toca la red, pero deja un corpus de solo
    metadata (sin source_id de OpenAlex): chain trae 0 candidatos y build da
    redes vacías. Para forrajear y graficar, resolvé los DOIs (requiere red a
    api.openalex.org y campo doi en el .bib):
      b2g seed --from-bib semillas.bib --resolve --email <tu@email>

    \b
    Para cargar un corpus curado desde un parquet sin red, usá b2g snapshot restore.

    \b
    Tras el seed, el estado del lazo transiciona a SEEDED.

    \b
    Ejemplos:
      b2g seed --equation "unequal exchange"
      b2g seed --spec equation.yaml
      b2g seed --from-bib semillas.bib
      b2g seed --equation "ecological debt" --source s2
      b2g seed --equation 'bibjson.title:"pensamiento complejo"' --source doaj
    """
    modes = {
        "--equation": equation is not None,
        "--spec": spec_path is not None,
        "--from-bib": bib_path is not None,
        "--batch": batch_path is not None,
    }
    active = [name for name, given in modes.items() if given]
    if not active:
        raise UsageError(
            "Debés especificar un modo: --equation '<texto>', --spec <equation.yaml> "
            "o --from-bib <archivo.bib> (o --batch <ecuaciones.tsv> con --preview)."
        )
    if len(active) > 1:
        raise UsageError(
            f"Los modos {' y '.join(active)} son mutuamente excluyentes. "
            "Usá exactamente uno por invocación."
        )
    if not preview:
        preview_only = [
            flag
            for flag, given in (
                ("--batch", batch_path is not None),
                ("--windows", windows_raw is not None),
                ("--offline", offline),
            )
            if given
        ]
        if preview_only:
            raise UsageError(
                f"{', '.join(preview_only)} solo aplica(n) con --preview "
                "(calibrar sin sembrar)."
            )

    # --email se permite con --from-bib cuando se usa junto a --resolve (cierra GAP-2 / #112).
    if bib_path is not None:
        openalex_flags_usados: list[str] = [
            flag
            for flag, given in (
                ("--native", native),
                ("--max-results", max_results is not None),
                ("--exclude", bool(exclude)),
                ("--min-year", min_year is not None),
                ("--max-year", max_year is not None),
                ("--type", bool(types)),
                ("--language", bool(languages)),
                ("--label", label is not None),
            )
            if given
        ]
        if openalex_flags_usados:
            raise UsageError(
                f"Los flags {', '.join(openalex_flags_usados)} son exclusivos del modo "
                "OpenAlex (--equation/--spec) y no pueden usarse con --from-bib."
            )
        if email is not None and not do_resolve:
            raise UsageError(
                "--email con --from-bib requiere --resolve (el email se usa en la "
                "resolución DOI→source_id). "
                "Usá: b2g seed --from-bib <archivo> --resolve --email <tu@email.com>"
            )
    else:
        if do_resolve:
            raise UsageError(
                "--resolve solo es válido con --from-bib. "
                "Para un corpus existente, corré b2g seed --from-bib <archivo> --resolve "
                "de nuevo (idempotente: solo resuelve los DOIs pendientes)."
            )

    # #287 fricción #2: --preview traduce y muestra la query sin fetchear ni
    # tocar el corpus (dry-run). Corta antes de resolver workspace: es puro.
    if preview:
        if bib_path is not None:
            raise UsageError(
                "--preview no aplica a --from-bib (no hay query que traducir). "
                "Usalo con --equation o --spec."
            )
        preview_provider, preview_origin = _preview_provider(ctx, source)
        reject_email_for(preview_provider, email)
        flag_fields = _flag_fields(
            native=native,
            max_results=max_results,
            exclude=exclude,
            min_year=min_year,
            max_year=max_year,
            types=types,
            languages=languages,
            label=label,
        )
        windows = parse_windows(windows_raw)
        if batch_path is not None:
            _emit_batch_preview(
                _load_batch(batch_path, flag_fields),
                provider=preview_provider,
                origin=preview_origin,
                windows=windows,
                offline=offline,
                email=email,
                json_output=json_output,
            )
            return
        spec = _equation_spec(equation, spec_path, flag_fields)
        data = measure_seed_query(
            spec,
            provider=preview_provider,
            windows=windows,
            offline=offline,
            email=email,
        )
        data["provider"] = provider_echo(preview_provider, preview_origin)
        if json_mode(json_output):
            preview_warnings = data.pop("warnings")
            emit(
                build_envelope(
                    command="seed",
                    ok=True,
                    data=data,
                    exit_code=0,
                    warnings=(
                        list(data.get("translation_report", [])) + preview_warnings
                    )
                    or None,
                )
            )
        else:
            render_preview_human(data)
        return

    ws = resolve_workspace(ctx.obj)
    store_path = ws.library_path
    ws_warnings = workspace_walkup_warning(ws)

    # ADR 0053 D1.2: --source > workspace.json.source > openalex.
    provider, origin = resolve_provider(source, ws)
    reject_email_for(provider, email)
    ws_provider: Provider = ws.provider

    if bib_path is not None:
        data = run_seed_from_bib(
            store_path,
            bib_path,
            resolve=do_resolve,
            email=email,
            provider=provider,
            workspace_provider=ws_provider,
        )
        data["workspace"] = workspace_echo(ws)
        data["provider"] = provider_echo(provider, origin)
        bib_warnings = _bib_network_warnings(data, bib_path, resolved=do_resolve)
        if json_mode(json_output):
            envelope = build_envelope(
                command="seed",
                ok=True,
                data=data,
                exit_code=0,
                warnings=(_seed_warnings(data) + bib_warnings + ws_warnings) or None,
            )
            emit(envelope)
        else:
            _human_counts(data, " desde BibTeX")
            emit_human(f"Total en corpus: {data['total_papers']}")
            if do_resolve and "resolve" in data:
                r = data["resolve"]
                emit_human(
                    f"Resolución DOI→source_id: "
                    f"{r['resolved']} resueltos de {r['total_with_doi']} con DOI."
                )
            for w in bib_warnings:
                emit_human(f"Advertencia: {w}")
        return

    spec = _equation_spec(
        equation,
        spec_path,
        _flag_fields(
            native=native,
            max_results=max_results,
            exclude=exclude,
            min_year=min_year,
            max_year=max_year,
            types=types,
            languages=languages,
            label=label,
        ),
    )
    data = run_seed(
        store_path,
        spec.query,
        native=spec.native,
        email=email,
        max_results=spec.max_results,
        exclude=spec.exclude or None,
        min_year=spec.min_year,
        max_year=spec.max_year,
        types=spec.types or None,
        languages=spec.languages or None,
        label=spec.label,
        provider=provider,
        workspace_provider=ws_provider,
    )
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="seed",
            ok=True,
            data=data,
            exit_code=0,
            warnings=list(data.get("translation_report", []))
            + _seed_warnings(data)
            + ws_warnings,
        )
        emit(envelope)
    else:
        _human_counts(data)
        emit_human(f"Query ejecutada: {data['executed_query']}")
        if data.get("translation_report"):
            emit_human("Advertencias de traducción:")
            for w in data["translation_report"]:
                emit_human(f"  - {w}")
        emit_human(f"Total en corpus: {data['total_papers']}")
