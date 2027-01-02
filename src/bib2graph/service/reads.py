"""service.reads — Funciones de lectura de la capa de servicios (ADR 0028).

Capa de servicios neutral: sin ``print``, ``sys.exit``, Click ni FastAPI.
Cada función recibe el ``store_path`` o el ``Workspace`` ya resuelto (la
resolución de workspace se hace en el adaptador CLI), abre el store en
modo lectura, y devuelve un ``dict`` serializable o lanza un ``B2GError``
tipado.

Lecturas del Hito G2 (6 originales):
  - ``get_workspace`` — estado del workspace activo (nombre, loop_state, ronda,
    conteos, staleness de cache de redes).
  - ``list_rounds`` — snapshots sellados en ``<workspace>/snapshots/`` más una
    entrada sintética ``id="live"`` para el corpus vivo.
  - ``get_paper`` — fila completa del corpus resolviendo por id, doi o source_id
    (ADR 0036; antes solo por id). Prioridad: id > doi > source_id.
  - ``get_scent`` — score de acoplamiento + vecinos compartidos de un paper
    ya en el corpus.
  - ``get_network`` — red de la ronda viva (desde cache ``networks/`` o recomputo).
  - ``compare_rounds`` — diff entre dos snapshots (added/removed paper_ids +
    métricas básicas).

Lecturas del grupo ``read`` (sub-issues #156, #157):
  - ``list_papers`` — lista papers con filtros opcionales: query (título
    substring CI), status, is_seed, year. Payload mínimo para listados.
  - ``corpus_stats`` — estadísticas agregadas del corpus, agrupadas por
    ``status``, ``year`` o ``is_seed``.
  - ``get_top`` — nodos más centrales de la red ``kind`` + pares de co-citación
    con título resuelto (#157).
  - ``get_refs`` — la base intelectual: referencias no incorporadas ordenadas
    por nº de papers del corpus que las citan, con metadatos por lote (ADR 0064).

Decisiones de producto (Bifurcaciones B-G2-1/B-G2-2/B-G2-3):
  - Ronda = snapshot sellado (Opción A). ``list_rounds``/``compare_rounds``
    se anclan a los snapshots de ``<workspace>/snapshots/``.
  - ``get_scent`` expone el score de acoplamiento real (referencias compartidas
    + resoluciones de referencias e citantes en el corpus), NO 4 paneles cosméticos.
  - ``get_network`` sirve la red viva. ``kind`` inválido o sin red → ``DataError``.
  - ``get_top``: red vacía → honest-empty (exit 0 + bloques vacíos + reason/fix_command);
    NO ``DataError``.  ``n <= 0`` o ``kind`` inválido → ``DataError``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bib2graph._text import text_contains
from bib2graph.constants import (
    DEFAULT_PROVIDER,
    Col,
    NetworkKind,
    Provider,
    doi_to_url,
    normalize_doi,
)
from bib2graph.schemas import parse_provenance_migrated
from bib2graph.service._identity import resolve_ident_to_row
from bib2graph.service.errors import DataError, StoreError

if TYPE_CHECKING:
    from bib2graph.workspace import Workspace


# Helpers internos


def _open_readonly(
    path: Path,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
) -> Any:
    """Abre el store en modo lectura; falla accionable si no existe.

    Args:
        path: Ruta al archivo ``.duckdb``.
        provider: Carril que se lee (ADR 0053 D2.1).
        legacy_provider: Carril con el que se etiqueta un store v1 si abrirlo
            lo migra (``workspace.json.source``; D2.4).  ``None`` = ``provider``.

    Returns:
        ``DuckDBStore`` abierto y listo para leer.

    Raises:
        StoreError: Si el archivo no existe o no se puede abrir.
    """
    from bib2graph.backends.duckdb import StoreLockedError, StoreSchemaError
    from bib2graph.stores.duckdb import DuckDBStore

    if not path.exists():
        raise StoreError(
            f"El store '{path}' no existe. "
            "Verifica la ruta o inicia la investigación con 'b2g seed'."
        )
    try:
        return DuckDBStore(path, provider, legacy_provider or provider)
    except (StoreLockedError, StoreSchemaError) as exc:
        raise StoreError(str(exc)) from exc
    except OSError as exc:
        raise StoreError(
            f"No se puede abrir el store '{path}': {exc}. "
            "Verifica que el archivo no esté bloqueado por otro proceso."
        ) from exc


def _open_lane(ws: Workspace, provider: Provider | str | None) -> Any:
    """Abre el store del workspace sobre el carril pedido (ADR 0053 D2.1).

    ``provider=None`` = carril por defecto de la investigación.  El carril
    legacy para una migración v1→v2 es siempre ``ws.provider`` (nunca el
    carril pedido: una lectura con ``--source`` no puede re-etiquetar el
    store entero).
    """
    return _open_readonly(ws.library_path, provider or ws.provider, ws.provider)


def networks_cache_staleness(
    ws: Workspace, provider: Provider | str | None = None
) -> tuple[bool, Provider | None]:
    """Staleness de la cache ``networks/`` — regla única para status y reads.

    La cache es de UN carril (``networks/.provider``, ADR 0053 D2.3/R5) y se
    selló con un scope (``networks/.scope``, ADR 0056 D2).  Solo se evalúa si
    el carril consultado ES el sellado, y contra el scope sellado: comparar el
    hash de otro carril contra el sello ajeno daría un falso stale.

    Args:
        ws: Workspace resuelto.
        provider: Carril consultado (``None`` = por defecto de la investigación).

    Returns:
        ``(stale, sealed_lane)``.  ``sealed_lane`` es ``None`` si no hay cache
        sellada (sin ``.corpus_hash``); ``stale`` es ``False`` cuando el carril
        consultado no es el sellado.

    Raises:
        DataError: Si ``networks/.provider`` es ilegible.
    """
    from bib2graph.backends.memory import compute_corpus_hash

    if ws.read_networks_corpus_hash() is None:
        return False, None
    try:
        sealed_lane = ws.read_networks_provider()
    except ValueError as exc:
        raise DataError(
            f"networks/.provider ilegible: {exc}. Regenera la cache con 'b2g build'."
        ) from exc
    queried = provider or ws.provider
    if str(sealed_lane) != str(queried):
        return False, sealed_lane
    sealed_scope = ws.read_networks_scope()
    store = _open_lane(ws, sealed_lane)
    try:
        live = store.load().scoped(sealed_scope)
        # ADR 0069 D6: mismo recorte por etiquetas que selló ``build --tag``.
        sealed_tags = ws.read_networks_tags()
        if sealed_tags:
            from bib2graph.tags import restrict_to_ids

            live = restrict_to_ids(live, store.backend.ids_with_tags(sealed_tags))
        live_hash = compute_corpus_hash(live.to_arrow())
        stale = ws.is_networks_cache_stale(live_hash)
        if stale and not sealed_tags:
            # ADR 0075 D4 (#456 C-5): la migración del store cambia el hash sin
            # cambiar el corpus; si la cache se selló sobre el contenido previo
            # y nada cambió después, se re-sella en vez de avisar stale.
            reseal = getattr(store.backend, "migration_reseal_pair", None)
            pair = reseal(str(sealed_lane), sealed_scope) if reseal else None
            if pair == (ws.read_networks_corpus_hash(), live_hash):
                (ws.networks_dir / ".corpus_hash").write_text(
                    live_hash, encoding="utf-8"
                )
                stale = False
    finally:
        store.close()
    return stale, sealed_lane


def get_workspace(
    ws: Workspace, provider: Provider | str | None = None
) -> dict[str, Any]:
    """Lee el estado actual del workspace: nombre, loop_state, ronda y conteos.

    Reutiliza la misma lógica de lectura de ``run_status`` migrada a la capa
    de servicios. El command CLI ``b2g status`` puede delegarle la lectura y
    mantener solo el I/O (emit/handle_errors).

    Args:
        ws: Workspace resuelto (ADR 0029).

    Returns:
        Dict con: ``name``, ``root``, ``created_at``, ``bib2graph_version``,
        ``source``, ``loop_state``, ``round``, ``total_papers``,
        ``counts_by_status``, ``transitions_available``,
        ``curation_available``, ``networks_cache_stale``.

    Raises:
        StoreError: Si el store no existe o está bloqueado.
    """
    from bib2graph.constants import Col
    from bib2graph.cycle import CURATION_ACTIONS, available_transitions

    store = _open_lane(ws, provider)

    loop_state = store.backend.loop_state()
    state_str = loop_state.value if loop_state is not None else None
    current_round = store.backend.loop_round()

    counts_table = store.backend.query(
        f"SELECT {Col.CURATION_STATUS.value}, COUNT(*) as cnt FROM corpus_lane GROUP BY 1"
    )
    counts: dict[str, int] = {}
    if len(counts_table) > 0:
        for row in counts_table.to_pylist():
            status = str(row[Col.CURATION_STATUS])
            counts[status] = int(row["cnt"])

    total = sum(counts.values())

    # ADR 0056 D2 / ADR 0053 R5: regla compartida con ``b2g status``.
    networks_cache_stale, _sealed = networks_cache_staleness(ws, provider)

    transitions = available_transitions(loop_state)
    curation = list(CURATION_ACTIONS)

    manifest = ws.manifest
    return {
        "name": manifest.name if manifest else None,
        "root": str(ws.root),
        "created_at": manifest.created_at if manifest else None,
        "bib2graph_version": manifest.bib2graph_version if manifest else None,
        "source": ws.source,
        "loop_state": state_str,
        "round": current_round,
        "total_papers": total,
        "counts_by_status": counts,
        "transitions_available": transitions,
        "curation_available": curation,
        "networks_cache_stale": networks_cache_stale,
    }


def list_rounds(
    ws: Workspace, provider: Provider | str | None = None
) -> list[dict[str, Any]]:
    """Lista los snapshots sellados del workspace más la entrada "live".

    Escanea ``<workspace>/snapshots/`` y lee el ``manifest.json`` de cada
    subdirectorio. Agrega una entrada sintética ``id="live"`` con el estado
    actual del corpus.

    Args:
        ws: Workspace resuelto.

    Returns:
        Lista de dicts; cada snapshot tiene:
        ``{id, corpus_hash, created_at, total_papers, schema_version}``.
        La entrada viva tiene:
        ``{id="live", round, loop_state, total_papers}``.

    Raises:
        StoreError: Si el store no existe o está bloqueado.
    """
    # Snapshots sellados (helper read-only del Workspace; ronda = snapshot, B-G2-1)
    rounds: list[dict[str, Any]] = ws.list_snapshots()

    store = _open_lane(ws, provider)
    loop_state = store.backend.loop_state()
    current_round = store.backend.loop_round()

    corpus = store.load()
    rounds.append(
        {
            "id": "live",
            "round": current_round,
            "loop_state": loop_state.value if loop_state is not None else None,
            "total_papers": len(corpus),
        }
    )

    return rounds


def get_paper(
    ws: Workspace, ident: str, provider: Provider | str | None = None
) -> dict[str, Any]:
    """Devuelve la fila completa del corpus para un paper.

    Resuelve ``ident`` contra tres columnas en orden de prioridad:
    ``Col.ID`` (exacto) → ``Col.DOI`` (exacto) → ``Col.SOURCE_ID`` (exacto).
    Si varios matchean, gana el que coincide por ``id``.
    Coherente con ADR 0036 (identidad source-agnóstica, DOI ancla).

    Incluye todos los campos del ``CORPUS_SCHEMA``: id, source_id, doi,
    title, year, abstract, is_seed, curation_status, authors_raw,
    authors_id, keywords_id, references_id, cited_by_id, provenance.

    Args:
        ws: Workspace resuelto.
        ident: Valor a buscar; se prueba contra id, doi y source_id en ese
            orden.

    Returns:
        Dict con todos los campos de la fila del corpus.

    Raises:
        DataError: Si ``ident`` no coincide con ningún paper.
        StoreError: Si el store no existe o está bloqueado.
    """
    store = _open_lane(ws, provider)
    corpus = store.load()
    table = corpus.to_arrow()

    rows = table.to_pylist()

    # Prioridad: id > doi > source_id (ADR 0036) — resolución compartida con curate.
    row = resolve_ident_to_row(rows, ident)
    if row is None:
        raise DataError(
            f"Paper '{ident}' no encontrado en el corpus. "
            "Verifica el id con 'b2g read list' o 'b2g status'."
        )

    provenance_raw = row.get(Col.PROVENANCE)
    provenance: list[Any] = []
    if provenance_raw:
        # ADR 0050 D2 (#320): la lectura aplica la migración on-read de
        # corpus pre-D2 con `chaining:*` → `source_kind` poblado.
        # `parse_provenance_migrated` es el único callsite público de la
        # migración; también lo usa el camino de mutación
        # (`backends/memory._parse_provenance`) y la UDF de DuckDB.  Si el
        # JSON está corrupto devuelve un fallback string para no romper
        # `b2g read show` — la decisión de fallar duro se delega al
        # parseo canónico (no aquí).
        try:
            provenance = parse_provenance_migrated(str(provenance_raw))
        except (ValueError, TypeError):
            provenance = [str(provenance_raw)]

    return {
        "id": row.get(Col.ID),
        "source_id": row.get(Col.SOURCE_ID),
        "doi": row.get(Col.DOI),
        "title": row.get(Col.TITLE),
        "year": row.get(Col.YEAR),
        "abstract": row.get(Col.ABSTRACT),
        "is_seed": row.get(Col.IS_SEED),
        "curation_status": row.get(Col.CURATION_STATUS),
        "authors_raw": row.get(Col.AUTHORS_RAW),
        "authors_id": row.get(Col.AUTHORS_ID),
        "keywords_id": row.get(Col.KEYWORDS_ID),
        "references_id": row.get(Col.REFERENCES_ID),
        "cited_by_id": row.get(Col.CITED_BY_ID),
        "provenance": provenance,
        # ADR 0055 D5: ids equivalentes en otros carriles (lista siempre presente).
        "equivalents": store.backend.equivalents_of(str(row.get(Col.ID))),
    }


def get_scent(
    ws: Workspace, paper_id: str, provider: Provider | str | None = None
) -> dict[str, Any]:
    """Devuelve el score de acoplamiento real de un paper con el corpus.

    El scent se calcula usando el índice de acoplamiento bibliográfico:
    cuántos otros papers del corpus comparten referencias con el paper dado
    (``coupling``), más las resoluciones de sus ``references_id`` y
    ``cited_by_id`` contra los ids presentes en el corpus.

    No usa los 4 paneles cosméticos del mock. Expone los vecinos
    reales: ``coupling`` (papers del corpus con referencias compartidas),
    ``references`` (references_id del paper resueltas al corpus),
    ``cited_by`` (cited_by_id del paper resueltos al corpus).

    Args:
        ws: Workspace resuelto.
        paper_id: Valor de ``Col.ID`` del paper.

    Returns:
        Dict con: ``paper_id``, ``score`` (int, nº de referencias compartidas
        con otros papers del corpus), ``coupling`` (list[{paper_id, title,
        weight}]), ``references`` (list[{paper_id, title}]),
        ``cited_by`` (list[{paper_id, title}]).

    Raises:
        DataError: Si el ``paper_id`` no existe en el corpus.
        StoreError: Si el store no existe o está bloqueado.
    """
    from bib2graph.networks.projectors import collect_item_to_papers

    store = _open_lane(ws, provider)
    corpus = store.load()
    table = corpus.to_arrow()
    rows = table.to_pylist()

    matching = [r for r in rows if str(r.get(Col.ID)) == paper_id]
    if not matching:
        raise DataError(
            f"Paper '{paper_id}' no encontrado en el corpus. "
            "Verifica el id con 'b2g read list' o 'b2g status'."
        )

    paper_row = matching[0]

    ref_to_papers = collect_item_to_papers(rows, Col.ID, Col.REFERENCES_ID)

    id_to_title: dict[str, str | None] = {
        str(r.get(Col.ID)): str(r.get(Col.TITLE)) if r.get(Col.TITLE) else None
        for r in rows
        if r.get(Col.ID)
    }

    paper_refs: list[str] = list(paper_row.get(Col.REFERENCES_ID) or [])
    coupling_weights: dict[str, int] = {}
    for ref in paper_refs:
        if ref is None:
            continue
        for citing_paper in ref_to_papers.get(str(ref), []):
            if str(citing_paper) != paper_id:
                coupling_weights[str(citing_paper)] = (
                    coupling_weights.get(str(citing_paper), 0) + 1
                )

    coupling = [
        {
            "paper_id": pid,
            "title": id_to_title.get(pid),
            "weight": w,
        }
        for pid, w in sorted(coupling_weights.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    score = len(coupling_weights)

    corpus_ids: set[str] = set(id_to_title.keys())
    references = [
        {"paper_id": ref_id, "title": id_to_title.get(ref_id)}
        for ref_id in paper_refs
        if ref_id is not None and str(ref_id) in corpus_ids
    ]

    paper_cited_by: list[str] = list(paper_row.get(Col.CITED_BY_ID) or [])
    cited_by = [
        {"paper_id": cid, "title": id_to_title.get(cid)}
        for cid in paper_cited_by
        if cid is not None and str(cid) in corpus_ids
    ]

    return {
        "paper_id": paper_id,
        "score": score,
        "coupling": coupling,
        "references": references,
        "cited_by": cited_by,
    }


_VALID_KINDS: frozenset[str] = frozenset(
    {
        NetworkKind.BIBLIOGRAPHIC_COUPLING,
        NetworkKind.COCITATION,
        NetworkKind.AUTHOR_COLLAB,
        NetworkKind.INSTITUTION_COLLAB,
        NetworkKind.KEYWORD_COOCCURRENCE,
    }
)


def get_network(
    ws: Workspace,
    kind: str,
    provider: Provider | str | None = None,
    scope: str = "active",
) -> dict[str, Any]:
    """Devuelve la red de la ronda viva para el kind dado.

    Recomputa con ``Networks.build`` + ``decorate`` (función pura: mismo corpus
    → misma red, Louvain seeded por ``corpus_hash``, R2).  No lee la cache de
    ``<workspace>/networks/<kind>/`` todavía (optimización diferida a G3).

    ``kind`` debe ser uno de los ``NetworkKind`` del núcleo:
    ``bibliographic_coupling``, ``cocitation``, ``author_collab``,
    ``institution_collab``, ``keyword_cooccurrence``.

    Args:
        ws: Workspace resuelto.
        kind: Tipo de red (``NetworkKind`` como string).
        provider: Carril; ``None`` = el de la investigación.
        scope: Scope interno del corpus (``active`` default, ADR 0056 D4).

    Returns:
        Dict con:
        ``nodes`` (list[{id, label, degree_centrality, ?community, ?year,
        ?is_seed, ?curation_status}]),
        ``edges`` (list[{source, target, weight}]),
        ``metrics`` ({n_nodes, n_edges, density, num_components,
        avg_clustering, n_communities}).

    Raises:
        DataError: Si ``kind`` es inválido o no hay red para la ronda viva.
        StoreError: Si el store no existe o está bloqueado.
    """
    from bib2graph.networks.facade import Networks
    from bib2graph.networks.spec import NetworkSpec

    if kind not in _VALID_KINDS:
        valid = ", ".join(sorted(_VALID_KINDS))
        raise DataError(
            f"NetworkKind '{kind}' no reconocido. Valores válidos: {valid}."
        )

    store = _open_lane(ws, provider)
    corpus = store.load().scoped(scope)

    try:
        nk = NetworkKind(kind)
        spec = NetworkSpec(kind=nk)
        artifact = Networks.build(corpus, spec)
    except Exception as exc:
        raise DataError(
            f"No se pudo construir la red '{kind}': {exc}. "
            "Verifica que el corpus tenga datos suficientes para esta proyección."
        ) from exc

    graph = artifact.graph

    # Nodos con atributos
    nodes = []
    for node in graph.nodes():
        attrs = graph.nodes[node]
        node_dict: dict[str, Any] = {
            "id": str(node),
            "label": attrs.get("label", str(node)),
            "degree_centrality": attrs.get("degree_centrality", 0.0),
        }
        for optional_attr in ("community", "year", "is_seed", "curation_status"):
            if optional_attr in attrs:
                node_dict[optional_attr] = attrs[optional_attr]
        nodes.append(node_dict)

    edges = [
        {"source": str(u), "target": str(v), "weight": data.get("weight", 1)}
        for u, v, data in graph.edges(data=True)
    ]

    # #455: las métricas ya vienen del build (antes se recalculaban aquí).
    base_metrics = artifact.metrics

    n_communities: int = 0
    if artifact.communities:
        n_communities = len(set(artifact.communities.values()))

    metrics: dict[str, Any] = {
        "n_nodes": graph.number_of_nodes(),
        "n_edges": graph.number_of_edges(),
        "density": base_metrics.get("density", 0.0),
        "num_components": base_metrics.get("num_components", 0),
        "avg_clustering": base_metrics.get("avg_clustering", 0.0),
        "avg_clustering_method": base_metrics.get("avg_clustering_method", "exact"),
        "n_communities": n_communities,
    }
    if "avg_clustering_trials" in base_metrics:
        metrics["avg_clustering_trials"] = base_metrics["avg_clustering_trials"]

    return {
        "nodes": nodes,
        "edges": edges,
        "metrics": metrics,
    }


def compare_rounds(
    ws: Workspace,
    round_a: str,
    round_b: str,
    provider: Provider | str | None = None,
) -> dict[str, Any]:
    """Compara dos snapshots sellados y devuelve el diff de papers y métricas.

    Carga los parquets de los snapshots ``round_a`` y ``round_b`` en modo
    read-only y diferea por ``Col.ID``. Para la entrada especial ``"live"``
    usa el corpus vivo del store.

    Args:
        ws: Workspace resuelto.
        round_a: ID del primer snapshot (nombre del directorio en ``snapshots/``
            o ``"live"`` para el corpus vivo).
        round_b: ID del segundo snapshot.

    Returns:
        Dict con: ``round_a``, ``round_b``, ``added_paper_ids`` (ids en b no en
        a), ``removed_paper_ids`` (ids en a no en b), ``mutated_hubs`` (lista
        vacía, diferido), ``metrics_change`` ([{metric, before, after}]).

    Raises:
        DataError: Si alguno de los snapshots no existe o no tiene parquet.
        StoreError: Si el store no existe o está bloqueado.
    """
    import pyarrow.parquet as pq

    from bib2graph.schemas import CORPUS_SCHEMA

    def _load_ids_and_metrics(
        snapshot_id: str,
    ) -> tuple[set[str], int]:
        """Carga los ids y total_papers de un snapshot o del corpus vivo."""
        if snapshot_id == "live":
            store = _open_lane(ws, provider)
            corpus = store.load()
            table = corpus.to_arrow()
            ids = {str(row.get(Col.ID)) for row in table.to_pylist() if row.get(Col.ID)}
            return ids, len(ids)

        snap_dir = ws.snapshots_dir / snapshot_id
        parquet_path = snap_dir / "corpus.parquet"

        if not snap_dir.exists():
            raise DataError(
                f"Snapshot '{snapshot_id}' no encontrado en '{ws.snapshots_dir}'. "
                "Verifica los snapshots disponibles con 'list_rounds'."
            )
        if not parquet_path.exists():
            raise DataError(
                f"Snapshot '{snapshot_id}' no tiene corpus.parquet. "
                "El snapshot puede estar incompleto."
            )

        try:
            table = pq.read_table(parquet_path, schema=CORPUS_SCHEMA)
        except Exception as exc:
            raise DataError(
                f"No se pudo leer el parquet del snapshot '{snapshot_id}': {exc}."
            ) from exc

        ids = {str(row.get(Col.ID)) for row in table.to_pylist() if row.get(Col.ID)}
        return ids, len(ids)

    ids_a, total_a = _load_ids_and_metrics(round_a)
    ids_b, total_b = _load_ids_and_metrics(round_b)

    added = sorted(ids_b - ids_a)
    removed = sorted(ids_a - ids_b)

    metrics_change: list[dict[str, Any]] = [
        {
            "metric": "n_papers",
            "before": total_a,
            "after": total_b,
        }
    ]

    def _read_network_metrics(snapshot_id: str, kind: str) -> dict[str, Any] | None:
        # DIFERIDO (B-G2-3): hoy los snapshots NO materializan redes por kind
        # (corpus.snapshot() solo escribe corpus.parquet + manifest.json), así
        # que este path nunca existe todavía y el diff de métricas-por-red queda
        # inactivo (devuelve None). Se activará si/cuando se construyan redes por
        # snapshot. El diff de papers (added/removed) NO depende de esto.
        if snapshot_id == "live":
            return None
        metrics_path = (
            ws.snapshots_dir / snapshot_id / "networks" / kind / "metrics.json"
        )
        if not metrics_path.exists():
            return None
        try:
            loaded: dict[str, Any] = json.loads(
                metrics_path.read_text(encoding="utf-8")
            )
            return loaded
        except (json.JSONDecodeError, OSError):
            return None

    if round_a != "live" and round_b != "live":
        for nk in sorted(_VALID_KINDS):
            m_a = _read_network_metrics(round_a, nk)
            m_b = _read_network_metrics(round_b, nk)
            if m_a is None or m_b is None:
                continue
            for metric_key in ("n_communities", "density"):
                before = m_a.get(metric_key)
                after = m_b.get(metric_key)
                if before is not None and after is not None:
                    metrics_change.append(
                        {
                            "metric": f"{metric_key}:{nk}",
                            "before": before,
                            "after": after,
                        }
                    )

    return {
        "round_a": round_a,
        "round_b": round_b,
        "added_paper_ids": added,
        "removed_paper_ids": removed,
        "mutated_hubs": [],  # diferido: requiere redes construidas por snapshot
        "metrics_change": metrics_change,
    }


def list_papers(
    ws: Workspace,
    *,
    query: str | None = None,
    status: str | None = None,
    is_seed: bool | None = None,
    year: int | None = None,
    provider: Provider | str | None = None,
    tags: list[str] | None = None,
    work_types: list[str] | None = None,
    sort: str = "order",
    limit: int | None = None,
) -> dict[str, Any]:
    """Lista papers del corpus con filtros opcionales.

    Devuelve un payload mínimo por paper (id, title, year, curation_status,
    is_seed, work_type, cited_by_count) más el conteo total.  Diseñado para listar en el CLI/SPA sin
    cargar campos pesados (abstract, referencias, autores).

    Filtros combinables (todos opcionales, se aplican con AND lógico):
    - ``query``: substring sobre el título, insensible a mayúsculas y acentos.
    - ``status``: valor exacto de ``curation_status``
      (``"candidate"``, ``"accepted"``, ``"rejected"``).
    - ``is_seed``: ``True`` → solo semillas; ``False`` → solo no-semillas.
    - ``year``: año exacto de publicación.
    - ``tags``: papers con AL MENOS UNA de esas etiquetas (ADR 0069).
    - ``work_types``: papers cuyo ``work_type`` es uno de esos (ADR 0072).

    Cada paper lleva además ``tags`` (sus etiquetas de curación, ordenadas).

    Orden (ADR 0072): ``sort="order"`` (default) = orden de primera aparición;
    ``"cited_by_count"`` = citas globales del proveedor desc (sin dato al
    final); ``"year"`` = año desc (sin año al final).  Empates: orden de
    aparición.  ``limit`` recorta tras ordenar; ``count`` = total filtrado.

    Args:
        ws: Workspace resuelto.
        query: Texto a buscar en el título (substring, insensible a mayúsculas y acentos).
        status: Valor exacto de ``curation_status``.
        is_seed: Filtro por campo is_seed.
        year: Año exacto de publicación.
        work_types: Tipos de obra aceptados (``None`` = todos).
        sort: ``"order"``, ``"cited_by_count"`` o ``"year"``.
        limit: Máximo de papers devueltos (tras ordenar); ``None`` = todos.

    Returns:
        Dict con ``papers`` (lista de dicts mínimos), ``count`` (int, total
        filtrado, antes de ``limit``) y ``sort``.

    Raises:
        DataError: Si ``sort`` no es válido o ``limit <= 0``.
        StoreError: Si el store no existe o está bloqueado.
    """
    if sort not in LIST_SORTS:
        raise DataError(
            f"sort '{sort}' no válido. Valores admitidos: {', '.join(LIST_SORTS)}."
        )
    if limit is not None and limit <= 0:
        raise DataError(f"limit debe ser un entero positivo; se recibió {limit}.")
    wanted_types = {t.strip().lower() for t in work_types or [] if t.strip()}
    wanted: set[str] = set()
    if tags:
        from bib2graph.tags import normalize_tags

        try:
            wanted = set(normalize_tags(tags))
        except ValueError as exc:
            raise DataError(f"--tag inválido: {exc}") from exc

    store = _open_lane(ws, provider)
    try:
        rows = store.load().to_arrow().to_pylist()
        tags_by_id = store.backend.load_tags()
    finally:
        store.close()

    result: list[dict[str, Any]] = []
    for row in rows:
        paper_tags = tags_by_id.get(str(row.get(Col.ID)), [])
        if wanted and not wanted.intersection(paper_tags):
            continue

        if query is not None:
            title_val = str(row.get(Col.TITLE) or "")
            if not text_contains(title_val, query):
                continue

        if status is not None and str(row.get(Col.CURATION_STATUS)) != status:
            continue

        if is_seed is not None and bool(row.get(Col.IS_SEED)) != is_seed:
            continue

        if year is not None:
            row_year = row.get(Col.YEAR)
            if row_year is None or int(row_year) != year:
                continue

        if wanted_types and str(row.get(Col.WORK_TYPE) or "") not in wanted_types:
            continue

        result.append(
            {
                "id": row.get(Col.ID),
                "title": row.get(Col.TITLE),
                "year": row.get(Col.YEAR),
                "curation_status": row.get(Col.CURATION_STATUS),
                "is_seed": row.get(Col.IS_SEED),
                "work_type": row.get(Col.WORK_TYPE),
                "cited_by_count": row.get(Col.CITED_BY_COUNT),
                "tags": paper_tags,
            }
        )

    if sort != "order":
        key = "cited_by_count" if sort == "cited_by_count" else "year"
        # sorted() es estable: los empates conservan el orden de aparición.
        result = sorted(result, key=lambda p: (p[key] is None, -(p[key] or 0)))
    count = len(result)
    if limit is not None:
        result = result[:limit]
    return {"papers": result, "count": count, "sort": sort}


#: Órdenes válidos de ``read list --sort`` (ADR 0072).
LIST_SORTS: tuple[str, ...] = ("order", "cited_by_count", "year")


_GROUP_BY_COL: dict[str, str] = {
    "status": Col.CURATION_STATUS.value,
    "year": Col.YEAR.value,
    "is_seed": Col.IS_SEED.value,
    "language": Col.LANGUAGE.value,
    "provider": Col.PROVIDER.value,
    # ADR 0065 (#436): dimensión categórica de alta cardinalidad.
    "venue": Col.SOURCE.value,
    # ADR 0072 (#453): tipo de obra (article, preprint, book…; key null = sin dato).
    "type": Col.WORK_TYPE.value,
}

#: Dimensiones multivaluadas (ADR 0065): columna de id + columna de nombre
#: (``None`` = la clave ya es legible).  Un paper cuenta una vez por valor.
_MULTI_GROUP_BY_COLS: dict[str, tuple[str, str | None]] = {
    "author": (Col.AUTHORS_ID.value, Col.AUTHORS_RAW.value),
    "institution": (Col.INSTITUTIONS_ID.value, Col.INSTITUTIONS_RAW.value),
    "keyword": (Col.KEYWORDS_ID.value, None),
}

#: Dimensiones ordenadas por conteo desc (no por clave): las de alta cardinalidad.
_BY_COUNT_GROUP_BY: frozenset[str] = frozenset(
    {"language", "venue", "type", *_MULTI_GROUP_BY_COLS}
)

#: Dimensiones válidas de ``read stats --group-by`` (ADR 0057 + ADR 0065;
#: ``label`` = etiqueta de la ecuación, ADR 0067 D5, también multivaluada).
GROUP_BY_DIMENSIONS: tuple[str, ...] = (
    *_GROUP_BY_COL,
    *_MULTI_GROUP_BY_COLS,
    "label",
)

_VALID_GROUP_BY: frozenset[str] = frozenset(GROUP_BY_DIMENSIONS)


def _multi_valued_groups(
    rows: list[dict[str, Any]], id_col: str, name_col: str | None
) -> tuple[list[dict[str, Any]], int]:
    """Cuenta papers por valor de una columna-lista (ADR 0065).

    La clave es el id (``authors_id[i]``) y, si falta, el nombre alineado
    (``authors_raw[i]``); ``label`` = el nombre.  Un paper cuenta una sola vez
    por clave.  Devuelve ``(grupos, papers_sin_valor)``.
    """
    counts: dict[str, int] = {}
    labels: dict[str, str] = {}
    without = 0
    for row in rows:
        ids = row.get(id_col) or []
        names = (row.get(name_col) or []) if name_col is not None else []
        seen: set[str] = set()
        for i in range(max(len(ids), len(names))):
            ident = ids[i] if i < len(ids) else None
            name = names[i] if i < len(names) else None
            key = ident or name
            if not key:
                continue
            key = str(key)
            if key in seen:
                continue
            seen.add(key)
            counts[key] = counts.get(key, 0) + 1
            if name and key not in labels:
                labels[key] = str(name)
        if not seen:
            without += 1
    groups: list[dict[str, Any]] = []
    for key, cnt in counts.items():
        entry: dict[str, Any] = {"key": key, "count": cnt}
        if name_col is not None:
            entry["label"] = labels.get(key, key)
        groups.append(entry)
    return groups, without


def corpus_stats(
    ws: Workspace,
    *,
    group_by: str = "status",
    provider: Provider | str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Estadísticas del corpus agrupadas por una dimensión.

    Un ``GROUP BY`` sobre la columna de la dimensión en el carril pedido.
    Excepción (ADR 0057): ``provider`` cuenta **todos los carriles** del store
    (dentro de un carril la columna es constante); sirve para auditarlos.

    ADR 0065 (#436) suma ``venue`` (``Col.SOURCE``) y tres dimensiones
    **multivaluadas** — ``author``, ``institution``, ``keyword`` — donde un
    paper cuenta una vez por cada valor (la suma de ``count`` puede superar a
    ``total``).  Esas cuatro, ``type`` y ``language`` se ordenan por ``count``
    desc (y clave asc); el grupo ``key=None`` (papers sin valor) va al final.

    Args:
        ws: Workspace resuelto.
        group_by: Dimensión de agrupación.  Valores válidos:
            ``"status"`` (default), ``"year"``, ``"is_seed"``, ``"language"``
            (``key=None`` = sin idioma), ``"provider"``, ``"venue"``,
            ``"author"``, ``"institution"``, ``"keyword"`` y ``"type"``
            (``work_type``, ADR 0072; ``key=None`` = sin tipo).
        provider: Carril consultado (``None`` = el de la investigación).
            Ignorado con ``group_by="provider"``.
        limit: Máximo de grupos devueltos (tras ordenar); ``None`` = todos.
            ``n_groups`` dice cuántos había.

    Returns:
        Dict con:
        - ``group_by``: dimensión usada.
        - ``total``: total de papers del carril (del store con ``provider``).
        - ``groups``: lista de ``{key, count}`` (``label`` = nombre legible en
          ``author``/``institution``).
        - ``n_groups``: nº de grupos antes de ``limit``.
        - ``multi_valued``: ``True`` en ``author``/``institution``/``keyword``.

    Raises:
        DataError: Si ``group_by`` no es un valor válido o ``limit <= 0``.
        StoreError: Si el store no existe o está bloqueado.
    """
    if group_by not in _VALID_GROUP_BY:
        valid = ", ".join(sorted(_VALID_GROUP_BY))
        raise DataError(f"group_by '{group_by}' no válido. Valores admitidos: {valid}.")
    if limit is not None and limit <= 0:
        raise DataError(f"limit debe ser un entero positivo; se recibió {limit}.")

    store = _open_lane(ws, provider)
    extra: dict[str, Any] = {}
    try:
        groups: list[dict[str, Any]] = []
        total = 0
        multi = group_by in _MULTI_GROUP_BY_COLS or group_by == "label"
        if group_by == "label":
            groups, total, in_multiple = _label_groups(store)
            extra["papers_in_multiple_labels"] = in_multiple
        elif multi:
            id_col, name_col = _MULTI_GROUP_BY_COLS[group_by]
            cols = ", ".join(c for c in (id_col, name_col) if c is not None)
            rows = store.backend.query(f"SELECT {cols} FROM corpus_lane").to_pylist()
            total = len(rows)
            groups, without = _multi_valued_groups(rows, id_col, name_col)
            groups.sort(key=lambda g: (-g["count"], g["key"]))
            if without:
                groups.append({"key": None, "count": without})
        else:
            col = _GROUP_BY_COL[group_by]
            # ADR 0057: ``provider`` es la única lectura deliberada de todos los
            # carriles (``main.corpus``); el resto lee el carril (``corpus_lane``).
            source = "main.corpus" if group_by == "provider" else "corpus_lane"
            order = (
                f"{col} IS NULL, cnt DESC, {col}"
                if group_by in _BY_COUNT_GROUP_BY
                else "1 NULLS LAST"
            )
            counts_table = store.backend.query(
                f"SELECT {col}, COUNT(*) AS cnt FROM {source} GROUP BY 1 ORDER BY {order}"
            )
            for row in counts_table.to_pylist():
                cnt = int(row["cnt"])
                groups.append({"key": row.get(col), "count": cnt})
                total += cnt
    finally:
        store.close()

    n_groups = len(groups)
    if limit is not None:
        groups = groups[:limit]

    return {
        "group_by": group_by,
        "total": total,
        "groups": groups,
        "n_groups": n_groups,
        "multi_valued": multi,
        **extra,
    }


def _community_artifact(
    ws: Workspace,
    kind: str,
    provider: Provider | str | None,
    scope: str,
    recomputed: Any = None,
) -> tuple[Any, str]:
    """Artefacto con partición para ``read top --by-community`` (ADR 0065).

    Prefiere la partición del último ``b2g build`` (la misma que viaja en los
    exports) si la cache es del carril consultado, no está stale y se selló
    con el mismo scope; si no, recomputa (Louvain seeded, mismo camino que
    ``get_network``).  Devuelve ``(artifact, "build"|"recomputed")``.
    ``recomputed``: artefacto de la ronda viva ya construido por el llamador
    (``read top`` lo reusa en vez de proyectar dos veces, #455).
    """
    from bib2graph.service.export_network import load_artifact_from_disk

    stale, sealed = networks_cache_staleness(ws, provider)
    queried = Provider(provider or ws.provider)
    if (
        sealed is not None
        and Provider(sealed) is queried
        and not stale
        and ws.read_networks_scope() == scope
    ):
        if recomputed is not None and _matches_build(ws, kind, recomputed):
            # #455: la red viva es la del build (mismo corpus sellado, misma
            # spec, mismos conteos y mismas comunidades): se evita releer el
            # GraphML (~150 s para 3 M aristas con nx.read_graphml).
            return recomputed, "build"
        cached = load_artifact_from_disk(ws, kind)
        if cached is not None and cached.communities:
            return cached, "build"

    if recomputed is None:
        recomputed = _live_artifact(ws, kind, provider, scope)
    return recomputed, "recomputed"


def _matches_build(ws: Workspace, kind: str, artifact: Any) -> bool:
    """¿El artefacto recomputado es el que selló el último build? (#455).

    Se llama solo con la cache al día (mismo carril, scope y ``corpus_hash``).
    Compara lo que el build dejó en disco sin leer el GraphML:
    ``metrics.json`` (nodos, aristas, ``clustering``, ``resolution``,
    ``scope``) y ``clusters.csv`` (tamaño de cada comunidad).  Mismo corpus +
    misma spec → mismo grafo y misma partición (Louvain sembrado por el
    ``corpus_hash``, ADR 0017); los conteos cubren un ``--min-weight`` o un
    ``keyword_filter`` distinto del build.  Sin ``clusters.csv`` (redes que
    no son de paper) devuelve ``False`` y se usa el GraphML.
    """
    import csv
    from collections import Counter

    kind_dir = ws.networks_dir / kind
    try:
        raw = json.loads((kind_dir / "metrics.json").read_text(encoding="utf-8"))
        with open(kind_dir / "clusters.csv", newline="", encoding="utf-8") as fh:
            sizes = {int(r["cluster"]): int(r["size"]) for r in csv.DictReader(fh)}
    except (OSError, ValueError, KeyError, TypeError):
        return False
    spec = artifact.spec
    graph = artifact.graph
    if not artifact.communities or not isinstance(raw, dict):
        return False
    live_sizes = Counter(int(c) for c in artifact.communities.values())
    return bool(
        raw.get("nodes") == graph.number_of_nodes()
        and raw.get("edges") == graph.number_of_edges()
        and raw.get("clustering") == spec.clustering
        and raw.get("resolution") == spec.resolution
        and raw.get("scope") == spec.scope
        and sizes == dict(live_sizes)
    )


def _live_artifact(
    ws: Workspace,
    kind: str,
    provider: Provider | str | None,
    scope: str,
    *,
    clustering: bool = True,
) -> Any:
    """Recomputa la red ``kind`` de la ronda viva sin métricas (#455).

    Mismo camino que ``get_network`` (``Networks.build``, Louvain seeded) pero
    sin ``network_metrics``, que ``read top`` no muestra.  ``clustering=False``
    omite Louvain cuando solo se leen las aristas (bloque ``cocitation``).
    """
    from bib2graph.networks.facade import Networks
    from bib2graph.networks.spec import NetworkSpec

    nk = NetworkKind(kind)
    spec = NetworkSpec(kind=nk) if clustering else NetworkSpec(kind=nk, clustering=None)
    store = _open_lane(ws, provider)
    try:
        corpus = store.load().scoped(scope)
        try:
            return Networks.build(corpus, spec, metrics=False)
        except Exception as exc:
            raise DataError(
                f"No se pudo construir la red '{kind}': {exc}. "
                "Verifica que el corpus tenga datos suficientes para esta proyección."
            ) from exc
    finally:
        store.close()


def _top_by_community(
    ws: Workspace,
    kind: str,
    provider: Provider | str | None,
    scope: str,
    k: int,
    id_to_title: dict[str, str | None],
    recomputed: Any = None,
) -> dict[str, Any]:
    """Bloque ``by_community`` de ``read top`` (ADR 0065, #436).

    Top ``k`` nodos de cada comunidad por ``intra_community_pagerank``
    (ADR 0052 D3: comparable entre comunidades de distinto tamaño).  Las
    comunidades de un solo nodo (aislados) no se listan: se cuentan en
    ``singletons``.
    """
    from bib2graph.networks.intra_community_pagerank import intra_community_pagerank

    artifact, source = _community_artifact(ws, kind, provider, scope, recomputed)
    graph = artifact.graph
    communities: dict[Any, int] = {
        node: int(cid)
        for node, cid in (artifact.communities or {}).items()
        if graph.has_node(node)
    }
    pagerank = intra_community_pagerank(graph, communities)

    members: dict[int, list[Any]] = {}
    for node, cid in communities.items():
        members.setdefault(cid, []).append(node)

    blocks: list[dict[str, Any]] = []
    singletons = 0
    for cid, nodes in members.items():
        if len(nodes) < 2:
            singletons += 1
            continue
        ranked = sorted(nodes, key=lambda nd: (-pagerank.get(nd, 0.0), str(nd)))[:k]
        top: list[dict[str, Any]] = []
        for node in ranked:
            attrs = graph.nodes[node]
            entry: dict[str, Any] = {
                "id": str(node),
                "title": id_to_title.get(str(node)) or attrs.get("label"),
            }
            if attrs.get("year") is not None:
                entry["year"] = int(attrs["year"])
            entry["intra_community_pagerank"] = float(pagerank.get(node, 0.0))
            entry["degree_centrality"] = float(attrs.get("degree_centrality", 0.0))
            top.append(entry)
        blocks.append({"community": cid, "size": len(nodes), "top": top})
    blocks.sort(key=lambda b: (-b["size"], b["community"]))

    spec = artifact.spec
    return {
        "by_community": blocks,
        "singletons": singletons,
        "partition": {
            "source": source,
            "algo": str(spec.clustering) if spec.clustering is not None else None,
            "resolution": float(spec.resolution),
            "n_communities": len(members),
        },
    }


def _label_groups(store: Any) -> tuple[list[dict[str, Any]], int, int]:
    """Conteos por etiqueta de ecuación (ADR 0067 D5).

    Cada paper cuenta en cada etiqueta de las ecuaciones que lo trajeron
    (``provenance.equation_id`` → ``equations.label`` del carril): un paper
    traído por dos bloques suma en ambos, así que la suma de ``groups`` puede
    superar ``total``. ``key = null`` = ninguna ecuación etiquetada lo trajo
    (chain, ``--from-bib``, ecuación sin ``--label``).

    Returns:
        ``(groups, total, papers_in_multiple_labels)``; ``groups`` ordenado por
        clave con ``None`` al final.
    """
    label_of = {
        str(eq["equation_id"]): str(eq["label"])
        for eq in store.backend.load_equations()
        if eq.get("label")
    }
    table = store.backend.query(f"SELECT {Col.PROVENANCE.value} FROM corpus_lane")
    counts: dict[str | None, int] = {}
    multi = 0
    for row in table.to_pylist():
        labels: set[str | None] = {
            label_of[str(ev.get("equation_id"))]
            for ev in parse_provenance_migrated(row.get(Col.PROVENANCE.value))
            if str(ev.get("equation_id")) in label_of
        }
        if len(labels) > 1:
            multi += 1
        for key in labels or {None}:
            counts[key] = counts.get(key, 0) + 1
    groups = [
        {"key": key, "count": counts[key]}
        for key in sorted(counts, key=lambda k: (k is None, k or ""))
    ]
    return groups, len(table), multi


def get_top(
    ws: Workspace,
    *,
    n: int = 10,
    kind: str = "bibliographic_coupling",
    provider: Provider | str | None = None,
    scope: str = "active",
    by_community: bool = False,
    k: int = 5,
) -> dict[str, Any]:
    """Devuelve los nodos más centrales de la red ``kind`` y los pares de co-citación.

    El bloque "central" se extrae de la red del ``kind`` solicitado, ordenando
    los nodos por ``degree_centrality`` descendente y tomando los primeros ``n``.
    El bloque "cocitation" es **siempre** la red ``cocitation`` (top N pares
    por peso descendente), independientemente del ``kind`` elegido.

    La función es idempotente y no requiere ``build`` previo: recomputa las
    redes en tiempo de lectura (mismo camino que ``get_network``).

    Para redes de paper (``bibliographic_coupling``, ``cocitation``), los ids
    de nodo son ids del corpus y se resuelven al título completo.  Para otras
    redes (``author_collab``, ``institution_collab``, ``keyword_cooccurrence``),
    los ids son ids de entidad y se usa el ``label`` decorado como título.

    Red vacía → honest-empty (exit 0 + bloque vacío + ``reason``/``fix_command``),
    NO ``DataError``.

    Args:
        ws: Workspace resuelto.
        n: Número de nodos/pares a devolver (default 10). Debe ser > 0.
        kind: Tipo de red para el bloque central. Uno de los 5 ``NetworkKind``
            (default ``bibliographic_coupling``).
        provider: Carril del que salen el corpus y las redes (ADR 0053 D1);
            ``None`` = carril por defecto de la investigación.
        scope: Scope interno del corpus (``active`` default, ADR 0056 D4);
            ``maturity.scope`` refleja este valor.
        by_community: ADR 0065 (#436). Si ``True``, agrega ``by_community``
            (top ``k`` por ``intra_community_pagerank`` en cada comunidad de
            ≥2 nodos), ``singletons`` y ``partition``.
        k: Nodos por comunidad con ``by_community`` (> 0).

    Returns:
        Dict con:

        - ``kind``: tipo de red usado para el bloque central.
        - ``top``: ``n`` pedido.
        - ``central``: lista de hasta ``n`` nodos ``{id, title,
          degree_centrality, ?community}`` ordenados por
          ``degree_centrality`` descendente.
        - ``cocitation``: lista de hasta ``n`` pares ``{source,
          source_title, target, target_title, weight}`` ordenados
          por ``weight`` descendente.
        - ``reason`` / ``fix_command``: presentes solo cuando
          ``cocitation`` está vacío (honest-empty; NOT un error).
        - Con ``by_community`` (ADR 0065): ``by_community`` = lista de
          ``{community, size, top: [{id, title, year?,
          intra_community_pagerank, degree_centrality}]}`` ordenada por
          ``size`` desc; ``singletons`` = nº de comunidades de 1 nodo
          (omitidas); ``partition`` = ``{source: "build"|"recomputed",
          algo, resolution, n_communities}``.

    Raises:
        DataError: Si ``kind`` no es un ``NetworkKind`` válido, si
            ``n <= 0`` o ``k <= 0``, o si la construcción de alguna red
            falla (error genuino, no vaciedad).
        StoreError: Si el store no existe o está bloqueado.
    """
    if kind not in _VALID_KINDS:
        valid = ", ".join(sorted(_VALID_KINDS))
        raise DataError(
            f"NetworkKind '{kind}' no reconocido. Valores válidos: {valid}."
        )
    if n <= 0:
        raise DataError(f"top N debe ser un entero positivo; se recibió {n}.")
    if by_community and k <= 0:
        raise DataError(f"k debe ser un entero positivo; se recibió {k}.")

    store = _open_lane(ws, provider)
    corpus = store.load()
    table = corpus.to_arrow()
    id_to_title: dict[str, str | None] = {
        str(r.get(Col.ID)): (str(r.get(Col.TITLE)) if r.get(Col.TITLE) else None)
        for r in table.to_pylist()
        if r.get(Col.ID)
    }

    # Bloque "central": top N nodos por degree_centrality en --kind.
    # #455: se lee del artefacto (sin ``get_network``): sin métricas de red
    # (avg_clustering no terminaba en redes densas) ni listas de 3 M aristas.
    central_art = _live_artifact(ws, kind, provider, scope)
    central_graph = central_art.graph
    sorted_nodes = sorted(
        central_graph.nodes(data=True),
        key=lambda item: item[1].get("degree_centrality", 0.0),
        reverse=True,
    )[:n]

    central: list[dict[str, Any]] = []
    for node, attrs in sorted_nodes:
        node_id = str(node)
        # Redes de paper → id es un Col.ID → resolvible al título del corpus.
        # Otras redes → id es un id de entidad → usar label decorado.
        title = id_to_title.get(node_id) or attrs.get("label", node_id)
        entry: dict[str, Any] = {
            "id": node_id,
            "title": title,
            "degree_centrality": attrs.get("degree_centrality", 0.0),
        }
        if "community" in attrs:
            entry["community"] = attrs["community"]
        central.append(entry)

    # Bloque "cocitation": top N pares por peso (SIEMPRE red cocitation).
    # Solo se leen aristas: sin Louvain si no es la red central.
    coc_graph = (
        central_graph
        if kind == NetworkKind.COCITATION
        else _live_artifact(
            ws, NetworkKind.COCITATION, provider, scope, clustering=False
        ).graph
    )

    sorted_edges = sorted(
        coc_graph.edges(data=True),
        key=lambda e: e[2].get("weight", 1),
        reverse=True,
    )[:n]

    cocitation: list[dict[str, Any]] = []
    for u, v, data in sorted_edges:
        src_id = str(u)
        tgt_id = str(v)
        cocitation.append(
            {
                "source": src_id,
                "source_title": id_to_title.get(src_id),
                "target": tgt_id,
                "target_title": id_to_title.get(tgt_id),
                "weight": data.get("weight", 1),
            }
        )

    result: dict[str, Any] = {
        "kind": kind,
        "top": n,
        "central": central,
        "cocitation": cocitation,
    }

    if by_community:
        result.update(
            _top_by_community(ws, kind, provider, scope, k, id_to_title, central_art)
        )

    # Honest-empty: si co-citación vacía, agregar reason/fix_command.
    # Igual que "build" con red vacía → exit 0, NO DataError.
    coc_is_empty = coc_graph.number_of_edges() == 0
    if coc_is_empty:
        from bib2graph.constants import Provider
        from bib2graph.networks.facade import predict_build_preview
        from bib2graph.sources.registry import Capability, has

        # ADR 0053: no sugerir comandos que el carril no soporta (p. ej. doaj).
        lane = Provider(provider or ws.provider)
        preview = predict_build_preview(
            corpus,
            can_resolve=has(lane, Capability.RESOLVE_DOI),
            has_citations=has(lane, Capability.FORWARD)
            or has(lane, Capability.BACKWARD),
        )
        coc_entry = next(
            (p for p in preview if p["kind"] == str(NetworkKind.COCITATION)),
            None,
        )
        if coc_entry is not None:
            result["reason"] = coc_entry["reason"]
            result["fix_command"] = coc_entry["fix_command"]

    # Maturity (#160): siempre presente en read top (scope del corpus, redes vacías inferidas).
    from bib2graph.service.maturity import compute_maturity

    empty_network_kinds = ["cocitation"] if coc_is_empty else []
    result["maturity"] = compute_maturity(
        corpus,
        scope="seeds" if scope == "seeds_only" else scope,
        empty_network_kinds=empty_network_kinds,
    )

    return result


# ---------------------------------------------------------------------------
# 10. resolve_doi / resolve_url  (issue #212 — opción 1)
# ---------------------------------------------------------------------------


def resolve_doi(
    ws: Workspace, paper_id: str, provider: Provider | str | None = None
) -> str | None:
    """Devuelve el DOI del paper identificado por ``paper_id``, o ``None``.

    Busca ``paper_id`` en ``Col.ID`` del corpus y devuelve el valor de
    ``Col.DOI`` para esa fila.  Devuelve ``None`` tanto si el id no existe
    como si el paper no tiene DOI; no lanza ``DataError``.

    No toca la red: opera sobre el corpus ya cargado del workspace.
    Criterio de derivación compartido con ``networks/decorate.py`` vía
    ``doi_to_url`` en ``constants.py`` (fuente única, sin drift).

    Args:
        ws: Workspace resuelto (ADR 0029).
        paper_id: Valor de ``Col.ID`` del paper a resolver.

    Returns:
        String DOI (sin prefijo URL) si el paper existe y tiene DOI;
        ``None`` en cualquier otro caso.

    Raises:
        StoreError: Si el store no existe o está bloqueado.
    """
    store = _open_lane(ws, provider)
    corpus = store.load()
    table = corpus.to_arrow()

    ids = table.column(Col.ID).to_pylist()
    dois = table.column(Col.DOI).to_pylist()

    for pid, doi in zip(ids, dois, strict=False):
        if pid is not None and str(pid) == paper_id:
            return str(doi) if doi else None
    return None


def resolve_url(
    ws: Workspace, paper_id: str, provider: Provider | str | None = None
) -> str | None:
    """Devuelve la URL canónica del paper identificado por ``paper_id``, o ``None``.

    Deriva ``https://doi.org/<doi>`` usando el mismo criterio que
    ``networks/decorate.py``: solo cuando hay un DOI string no vacío.
    Ambas funciones comparten ``doi_to_url`` de ``constants.py`` como
    fuente única, sin drift.

    No toca la red: opera sobre el corpus ya cargado del workspace.

    Args:
        ws: Workspace resuelto (ADR 0029).
        paper_id: Valor de ``Col.ID`` del paper a resolver.

    Returns:
        ``"https://doi.org/<doi>"`` si el paper existe y tiene DOI;
        ``None`` en cualquier otro caso.

    Raises:
        StoreError: Si el store no existe o está bloqueado.
    """
    return doi_to_url(resolve_doi(ws, paper_id, provider))


# ---------------------------------------------------------------------------
# 11. get_refs — la base intelectual (ADR 0064, #435)
# ---------------------------------------------------------------------------

#: IDs por request al resolver metadatos de referencias (filtro OR de OpenAlex).
_REFS_RESOLVE_BATCH = 100


def _lane_identity(lane_rows: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    """``(ids + source_ids, DOIs)`` del carril completo."""
    lane_ids: set[str] = set()
    lane_dois: set[str] = set()
    for row in lane_rows:
        for col in (Col.ID, Col.SOURCE_ID):
            if row.get(col):
                lane_ids.add(str(row[col]))
        doi = normalize_doi(row.get(Col.DOI))
        if doi:
            lane_dois.add(doi)
    return lane_ids, lane_dois


def _unincorporated_refs(
    citing_rows: list[dict[str, Any]],
    lane_ids: set[str],
    lane_dois: set[str],
    ref_dois: dict[str, str],
) -> dict[str, set[str]]:
    """``{ref_id: {papers que la citan}}`` para referencias que NO están en el carril.

    Cuentan como citantes solo ``citing_rows`` (el scope pedido); la exclusión
    se hace contra el carril completo: por ``id``, por ``source_id`` y por DOI
    (una referencia cuyo DOI ya está en el corpus está incorporada aunque el
    corpus la tenga bajo otro id de motor).
    """
    citers: dict[str, set[str]] = {}
    for row in citing_rows:
        paper_id = str(row.get(Col.ID) or "")
        for ref in row.get(Col.REFERENCES_ID) or []:
            ref_id = str(ref)
            if ref_id in lane_ids or ref_dois.get(ref_id) in lane_dois:
                continue
            citers.setdefault(ref_id, set()).add(paper_id)
    return citers


def _local_ref_dois(
    lane_rows: list[dict[str, Any]],
    ref_doi_cache: dict[str, str | None] | None,
) -> dict[str, str]:
    """DOI conocido sin red de cada referencia: par alineado + caché (ADR 0062/0058)."""
    dois: dict[str, str] = {}
    for ref_id, doi in (ref_doi_cache or {}).items():
        norm = normalize_doi(doi)
        if norm:
            dois[str(ref_id)] = norm
    for row in lane_rows:
        refs = row.get(Col.REFERENCES_ID) or []
        ref_dois = row.get(Col.REFERENCES_DOI) or []
        if len(refs) != len(ref_dois):
            continue  # par no alineado: no se puede atribuir DOI por posición
        for ref_id, doi in zip(refs, ref_dois, strict=True):
            norm = normalize_doi(doi)
            if norm:
                dois[str(ref_id)] = norm
    return dois


def consolidate_refs(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Consolida referencias que son el mismo trabajo (ADR 0064).

    Dos pasadas; en cada grupo los citantes se **unen** (un paper que cita dos
    versiones cuenta una vez) y los demás ids van a ``aliases``:

    1. **Mismo DOI normalizado** (ids de motor duplicados): principal = el id
       con más citantes (desempate: id asc).
    2. **Versiones de la misma obra** con el agrupador de ``curate dedup``
       (``preprocessors.dedup.group_work_versions``, ADR 0070: apellido del
       primer autor + año ±1 + título difuso; preprint y publicada).  Necesita
       título, año y ``authors_raw``, así que solo actúa sobre referencias ya
       resueltas (sin red no hay títulos y esta pasada no agrupa nada).
       Principal = el canónico que elige el agrupador (prefiere la versión
       publicada).

    Args:
        entries: Dicts ``{ref_id, citers: set, doi, title, year, aliases}`` y,
            opcional, ``authors_raw``.

    Returns:
        Lista consolidada con la misma forma (entradas nuevas, no muta).
    """
    from bib2graph.preprocessors.dedup import group_work_versions

    by_doi: dict[str, list[dict[str, Any]]] = {}
    result: list[dict[str, Any]] = []
    for entry in entries:
        doi = entry.get("doi")
        if doi:
            by_doi.setdefault(doi, []).append(entry)
        else:
            result.append(dict(entry))
    for members in by_doi.values():
        members = sorted(members, key=lambda e: (-len(e["citers"]), e["ref_id"]))
        result.append(_merge_ref_group(members[0], members[1:]))

    groups = group_work_versions(
        {
            "id": e["ref_id"],
            "title": e.get("title"),
            "year": e.get("year"),
            "authors_raw": e.get("authors_raw"),
            "doi": e.get("doi"),
        }
        for e in result
    )
    if not groups:
        return result
    by_id = {e["ref_id"]: e for e in result}
    grouped: set[str] = set()
    merged: list[dict[str, Any]] = []
    for group in groups:
        grouped.update(group.members)
        merged.append(
            _merge_ref_group(
                by_id[group.canonical], [by_id[d] for d in group.duplicates]
            )
        )
    return [e for e in result if e["ref_id"] not in grouped] + merged


def _merge_ref_group(
    head: dict[str, Any], others: list[dict[str, Any]]
) -> dict[str, Any]:
    """Funde ``others`` en ``head``: citantes unidos, ids a ``aliases``."""
    out = dict(head)
    out["citers"] = set().union(head["citers"], *(o["citers"] for o in others))
    aliases = set(head.get("aliases") or [])
    for other in others:
        aliases.add(other["ref_id"])
        aliases.update(other.get("aliases") or [])
        for field in ("title", "year", "doi", "authors_raw"):
            if out.get(field) is None and other.get(field) is not None:
                out[field] = other[field]
    out["aliases"] = sorted(aliases)
    return out


def _rank_refs(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(entries, key=lambda e: (-len(e["citers"]), e["ref_id"]))


def _resolve_ref_metadata(
    source: Any,
    ref_ids: list[str],
    budget: Any,
) -> tuple[dict[str, dict[str, Any]], str | None]:
    """Trae título/año/DOI de ``ref_ids`` por lotes; degrada sin tirar la lectura.

    Returns:
        ``({ref_id: {title, year, doi}}, warning | None)``.
    """
    import httpx

    from bib2graph.service.errors import NetworkError

    found: dict[str, dict[str, Any]] = {}
    try:
        for start in range(0, len(ref_ids), _REFS_RESOLVE_BATCH):
            if budget.exhausted:
                break
            chunk = ref_ids[start : start + _REFS_RESOLVE_BATCH]
            fetched = source.fetch_works_by_ids(chunk)
            budget.record_call()
            for row in fetched.to_arrow().to_pylist():
                key = row.get(Col.SOURCE_ID)
                if key:
                    found[str(key)] = {
                        "title": row.get(Col.TITLE),
                        "year": row.get(Col.YEAR),
                        "doi": normalize_doi(row.get(Col.DOI)),
                        "authors_raw": row.get(Col.AUTHORS_RAW),
                    }
    except (NetworkError, httpx.HTTPError) as exc:
        reason = str(exc) or type(exc).__name__
        return found, (
            "No se pudieron resolver los títulos por red; se muestra lo que hay "
            f"en la biblioteca (ids y DOIs conocidos). Causa: {reason}"
        )
    return found, None


def get_refs(
    ws: Workspace,
    *,
    n: int = 20,
    scope: str = "active",
    min_count: int = 1,
    provider: Provider | str | None = None,
    source: Any = None,
    budget: int | None = None,
) -> dict[str, Any]:
    """La base intelectual: referencias NO incorporadas, por nº de papers que las citan.

    Cuenta, para cada id de ``references_id`` del scope pedido que no está en
    el carril (ni por id, ni por ``source_id``, ni por DOI), cuántos papers
    del scope la citan.  Consolida duplicados por DOI (``consolidate_refs``),
    ordena (citantes desc, id asc) y devuelve las ``n`` primeras.

    **Metadatos:** sin red (``source=None``, CLI ``--no-network``) usa lo que
    hay en la biblioteca: el DOI del par alineado ``references_id``/
    ``references_doi`` (ADR 0062) y del caché ``ref_doi_cache`` (ADR 0058);
    título y año quedan ``None``.  Con ``source``, resuelve título/año/DOI de
    las ``n`` listadas por lotes de 100 ids (un request por lote, contado
    contra ``budget``).  Un fallo de red degrada a lo local con un warning.
    Es una lectura: no escribe nada en el store.

    Args:
        ws: Workspace resuelto.
        n: Cuántas referencias devolver (> 0).
        scope: Scope interno de los papers citantes (``active`` default).
        min_count: Solo referencias citadas por al menos ``min_count`` papers.
        provider: Carril (``None`` = el de la investigación).
        source: ``Source`` con ``fetch_works_by_ids``; ``None`` = sin red.
        budget: Tope de requests de la resolución; ``None`` = sin tope.

    Returns:
        Dict ``{scope, top, min_count, total, refs: [{ref_id, count, title,
        year, doi, aliases, registered}], resolved, network, budget_used,
        budget_stopped, registered_total, fix_command, warnings}``.

    Raises:
        DataError: Si ``n <= 0``, ``min_count <= 0`` o ``budget < 0``.
        StoreError: Si el store no existe o está bloqueado.
    """
    from bib2graph.foraging.base import CallBudget

    if n <= 0:
        raise DataError(f"--top debe ser un entero positivo; se recibió {n}.")
    if min_count <= 0:
        raise DataError(f"--min-count debe ser positivo; se recibió {min_count}.")
    if budget is not None and budget < 0:
        raise DataError(f"--budget no puede ser negativo; se recibió {budget}.")

    store = _open_lane(ws, provider)
    try:
        corpus = store.load()
        lane_rows = corpus.to_arrow().to_pylist()
        citing_rows = corpus.scoped(scope).to_arrow().to_pylist()
        ref_doi_cache = store.backend.load_ref_doi_cache()
        registered = set(store.backend.referenced_refs())
    finally:
        store.close()

    local_dois = _local_ref_dois(lane_rows, ref_doi_cache)
    lane_ids, lane_dois = _lane_identity(lane_rows)
    citers = _unincorporated_refs(citing_rows, lane_ids, lane_dois, local_dois)
    entries = consolidate_refs(
        [
            {
                "ref_id": ref_id,
                "citers": papers,
                "doi": local_dois.get(ref_id),
                "title": None,
                "year": None,
                "aliases": [],
            }
            for ref_id, papers in citers.items()
        ]
    )
    entries = _rank_refs([e for e in entries if len(e["citers"]) >= min_count])

    warnings: list[str] = []
    call_budget = CallBudget(budget)
    network = source is not None
    if network and entries and not hasattr(source, "fetch_works_by_ids"):
        warnings.append(
            "El proveedor de este carril no resuelve referencias por id: se "
            "muestran solo ids y DOIs conocidos."
        )
        network = False
    pending_ids: list[str] = []
    if network and entries:
        pending_ids = [e["ref_id"] for e in entries[:n]]
        meta, net_warning = _resolve_ref_metadata(source, pending_ids, call_budget)
        if net_warning:
            warnings.append(net_warning)
        for entry in entries:
            info = meta.get(entry["ref_id"])
            if info is None:
                continue
            entry["title"] = info["title"]
            entry["year"] = info["year"]
            entry["doi"] = entry["doi"] or info["doi"]
            entry["authors_raw"] = info["authors_raw"]
        # Lo resuelto puede revelar que una referencia ya está en el corpus
        # (mismo DOI) o que dos ids son el mismo trabajo (mismo DOI, o
        # versiones de la misma obra: solo entre las resueltas).
        entries = [e for e in entries if not (e["doi"] and e["doi"] in lane_dois)]
        entries = _rank_refs(consolidate_refs(entries))
        pending_ids = [e["ref_id"] for e in entries[:n] if e["ref_id"] not in meta]

    top_entries = entries[:n]
    refs = [
        {
            "ref_id": e["ref_id"],
            "count": len(e["citers"]),
            "title": e["title"],
            "year": e["year"],
            "doi": e["doi"],
            "aliases": e["aliases"],
            "registered": e["ref_id"] in registered,
        }
        for e in top_entries
    ]
    budget_stopped = network and call_budget.exhausted and bool(pending_ids)
    if budget_stopped:
        warnings.append(
            f"--budget agotado: {len(pending_ids)} referencias quedaron sin "
            "título. Sube --budget o baja --top."
        )
    if not network and refs:
        warnings.append(
            "Sin red: títulos y años sin resolver (se muestran ids y DOIs "
            "conocidos). Ejecuta sin --no-network para resolverlos por lotes."
        )

    cli_scope = "seeds" if scope == "seeds_only" else scope
    fix_command: str | None = None
    if refs:
        threshold = refs[-1]["count"]
        fix_command = (
            "b2g chain --direction backward --materialize "
            f"--scope {cli_scope} --min-scent {threshold}"
        )
    result: dict[str, Any] = {
        "scope": cli_scope,
        "top": n,
        "min_count": min_count,
        "total": len(entries),
        "refs": refs,
        "resolved": sum(1 for r in refs if r["title"]),
        "network": network,
        "budget_used": call_budget.used,
        "budget_stopped": budget_stopped,
        "registered_total": len(registered),
        "fix_command": fix_command,
        "warnings": warnings,
    }
    if not refs:
        result["reason"] = (
            "No hay referencias sin incorporar en este scope: el corpus no tiene "
            "references_id (p. ej. sembrado desde .bib sin resolver) o ya "
            "incorporó todo lo que cita."
        )
    return result


# Panel de salud del corpus (#437, ADR 0066)

# Alcance del panel = scope ``active`` del build por default (ADR 0056).
_HEALTH_SCOPE_SQL = (
    f"SELECT * FROM corpus_lane WHERE COALESCE({Col.CURATION_STATUS.value}, '') "
    "<> 'rejected'"
)


def _metric(n: int, total: int) -> dict[str, Any]:
    """``{"n", "pct"}`` con el porcentaje redondeado a 1 decimal (0 si vacío)."""
    return {"n": n, "pct": round(100.0 * n / total, 1) if total else 0.0}


def _probable_duplicates(backend: Any) -> dict[str, Any]:
    """Versiones probables del mismo trabajo en el scope ``active`` (ADR 0077).

    Usa ``preprocessors.dedup.group_work_versions`` con los defaults de
    ``curate dedup`` sobre los papers no rechazados: el conteo es exactamente
    lo que ``b2g curate dedup`` muestra y ``--apply`` resolvería.

    Returns:
        ``{groups, papers, duplicates, fix_command}``: ``papers`` = papers en
        algún grupo; ``duplicates`` = los que ``curate dedup --apply``
        rechazaría (todos menos el canónico de cada grupo); ``fix_command`` =
        ``"b2g curate dedup"`` si hay grupos, si no ``None``.
    """
    from bib2graph.preprocessors.dedup import group_work_versions
    from bib2graph.service.dedup import (
        DEFAULT_DEDUP_THRESHOLD,
        DEFAULT_DEDUP_YEAR_WINDOW,
    )

    cols = ", ".join(
        c.value
        for c in (
            Col.ID,
            Col.TITLE,
            Col.YEAR,
            Col.AUTHORS_RAW,
            Col.DOI,
            Col.ABSTRACT,
            Col.SOURCE,
            Col.CURATION_STATUS,
        )
    )
    rows = backend.query(f"SELECT {cols} FROM ({_HEALTH_SCOPE_SQL}) s").to_pylist()
    groups = group_work_versions(
        rows, threshold=DEFAULT_DEDUP_THRESHOLD, year_window=DEFAULT_DEDUP_YEAR_WINDOW
    )
    duplicates = sum(len(g.duplicates) for g in groups)
    return {
        "groups": len(groups),
        "papers": duplicates + len(groups),
        "duplicates": duplicates,
        "fix_command": "b2g curate dedup" if groups else None,
    }


def _shared_item_ids_sql(col: str, *, seeds_only: bool = False) -> str:
    """SQL de los ids cuyo ``col`` comparte ≥1 ítem con otro paper del alcance.

    Espeja ``_has_shared_item`` (networks/facade.py): el paper aporta ≥1 arista
    a la red de ítems compartidos (acoplamiento por ``references_id``,
    co-citación por ``cited_by_id`` entre semillas).
    """
    seed_filter = f" AND {Col.IS_SEED.value}" if seeds_only else ""
    return (
        f"WITH s AS ({_HEALTH_SCOPE_SQL}{seed_filter}), "
        f"u AS (SELECT DISTINCT {Col.ID.value} AS id, UNNEST({col}) AS item FROM s), "
        "shared AS (SELECT item FROM u WHERE item IS NOT NULL "
        "GROUP BY item HAVING COUNT(DISTINCT id) >= 2) "
        "SELECT DISTINCT u.id FROM u JOIN shared USING (item)"
    )


def _multi_distinct_count_sql(col: str) -> str:
    """SQL que cuenta papers con ≥2 entidades distintas no nulas en ``col``.

    Espeja ``_has_paper_with_multi_distinct`` (networks/facade.py): el paper
    aporta ≥1 arista a la red de co-ocurrencia.  ``list_distinct`` descarta los
    ``NULL`` y evita lambdas (cuya sintaxis difiere entre DuckDB 1.x y 2.x,
    ADR 0061).
    """
    return (
        f"SELECT COUNT(*) AS n FROM ({_HEALTH_SCOPE_SQL}) s "
        f"WHERE len(list_distinct({col})) >= 2"
    )


def corpus_health(backend: Any) -> dict[str, Any]:
    """Panel de salud y cobertura del carril (#437, ADR 0066).

    Todo se calcula con consultas agregadas en DuckDB sobre ``corpus_lane``
    (no carga el corpus en Python): apto para stores de decenas de miles de
    papers.  Alcance: scope ``active`` (todo el carril menos los rechazados),
    el mismo que usa ``build`` por default (ADR 0056).

    Args:
        backend: Backend DuckDB abierto sobre un carril (``store.backend``).

    Returns:
        Dict con:

        - ``scope``: ``"active"``.
        - ``total``: papers en el alcance.
        - ``with_references`` / ``with_abstract`` / ``with_doi``: ``{n, pct}``.
        - ``probable_duplicates``: ``{groups, papers, duplicates,
          fix_command}`` — versiones del mismo trabajo con la misma definición
          que ``curate dedup`` (ver ``_probable_duplicates``, ADR 0077).
        - ``networks``: por red, ``{n, pct}`` de papers que aportan ≥1 arista
          (co-citación sobre las semillas, con ``base = "seeds"``).
        - ``by_language``: lista por idioma (``language=None`` = sin idioma),
          orden descendente por tamaño, con ``total`` y ``{n, pct}`` de
          ``with_references``, ``with_abstract``, ``with_doi`` y
          ``in_bibliographic_coupling``.
    """
    ref = Col.REFERENCES_ID.value
    coupled_sql = _shared_item_ids_sql(ref)

    lang_rows = backend.query(
        f"WITH s AS ({_HEALTH_SCOPE_SQL}), c AS ({coupled_sql}) "
        f"SELECT s.{Col.LANGUAGE.value} AS language, COUNT(*) AS total, "
        f"COUNT(*) FILTER (WHERE len(list_distinct(s.{ref})) > 0) "
        "AS with_references, "
        f"COUNT(*) FILTER (WHERE NULLIF(TRIM(s.{Col.ABSTRACT.value}), '') IS NOT NULL) "
        "AS with_abstract, "
        f"COUNT(*) FILTER (WHERE NULLIF(TRIM(s.{Col.DOI.value}), '') IS NOT NULL) "
        "AS with_doi, "
        "COUNT(c.id) AS in_coupling "
        f"FROM s LEFT JOIN c ON s.{Col.ID.value} = c.id "
        "GROUP BY 1 ORDER BY total DESC, language NULLS LAST"
    ).to_pylist()

    total = sum(int(r["total"]) for r in lang_rows)
    sums = {
        k: sum(int(r[k]) for r in lang_rows)
        for k in ("with_references", "with_abstract", "with_doi", "in_coupling")
    }

    by_language = [
        {
            "language": r["language"],
            "total": int(r["total"]),
            "with_references": _metric(int(r["with_references"]), int(r["total"])),
            "with_abstract": _metric(int(r["with_abstract"]), int(r["total"])),
            "with_doi": _metric(int(r["with_doi"]), int(r["total"])),
            "in_bibliographic_coupling": _metric(
                int(r["in_coupling"]), int(r["total"])
            ),
        }
        for r in lang_rows
    ]

    # Duplicados probables (S-5, ADR 0077): la MISMA definición que ``curate
    # dedup`` (``group_work_versions`` con sus defaults: título difuso + primer
    # autor + año ±1), así el panel y el verbo que lo resuelve coinciden.
    dup = _probable_duplicates(backend)

    n_seeds = int(
        backend.query(
            f"SELECT COUNT(*) AS n FROM ({_HEALTH_SCOPE_SQL}) s "
            f"WHERE {Col.IS_SEED.value}"
        ).to_pylist()[0]["n"]
    )
    n_cocit = int(
        backend.query(
            "SELECT COUNT(*) AS n FROM "
            f"({_shared_item_ids_sql(Col.CITED_BY_ID.value, seeds_only=True)})"
        ).to_pylist()[0]["n"]
    )

    def _multi(col: Col) -> int:
        return int(
            backend.query(_multi_distinct_count_sql(col.value)).to_pylist()[0]["n"]
        )

    networks: dict[str, dict[str, Any]] = {
        str(NetworkKind.BIBLIOGRAPHIC_COUPLING): _metric(sums["in_coupling"], total),
        str(NetworkKind.COCITATION): {**_metric(n_cocit, n_seeds), "base": "seeds"},
        str(NetworkKind.AUTHOR_COLLAB): _metric(_multi(Col.AUTHORS_ID), total),
        str(NetworkKind.INSTITUTION_COLLAB): _metric(
            _multi(Col.INSTITUTIONS_ID), total
        ),
        str(NetworkKind.KEYWORD_COOCCURRENCE): _metric(_multi(Col.KEYWORDS_ID), total),
    }

    return {
        "scope": "active",
        "total": total,
        "with_references": _metric(sums["with_references"], total),
        "with_abstract": _metric(sums["with_abstract"], total),
        "with_doi": _metric(sums["with_doi"], total),
        "probable_duplicates": dup,
        "networks": networks,
        "by_language": by_language,
    }
