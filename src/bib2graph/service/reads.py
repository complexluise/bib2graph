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
    from bib2graph.backends.duckdb import StoreLockedError
    from bib2graph.stores.duckdb import DuckDBStore

    if not path.exists():
        raise StoreError(
            f"El store '{path}' no existe. "
            "Verificá la ruta o iniciá la investigación con 'b2g seed'."
        )
    try:
        return DuckDBStore(path, provider, legacy_provider or provider)
    except StoreLockedError as exc:
        raise StoreError(str(exc)) from exc
    except OSError as exc:
        raise StoreError(
            f"No se puede abrir el store '{path}': {exc}. "
            "Verificá que el archivo no esté bloqueado por otro proceso."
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
            f"networks/.provider ilegible: {exc}. Regenerá la cache con 'b2g build'."
        ) from exc
    queried = provider or ws.provider
    if str(sealed_lane) != str(queried):
        return False, sealed_lane
    store = _open_lane(ws, sealed_lane)
    try:
        live_hash = compute_corpus_hash(
            store.load().scoped(ws.read_networks_scope()).to_arrow()
        )
    finally:
        store.close()
    return ws.is_networks_cache_stale(live_hash), sealed_lane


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
            "Verificá el id con 'b2g read list' o 'b2g status'."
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
        # parseo canónico (no acá).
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
            "Verificá el id con 'b2g read list' o 'b2g status'."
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
    from bib2graph.networks.analyzer import network_metrics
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
            "Verificá que el corpus tenga datos suficientes para esta proyección."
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

    base_metrics = network_metrics(graph)

    n_communities: int = 0
    if artifact.communities:
        n_communities = len(set(artifact.communities.values()))

    metrics: dict[str, Any] = {
        "n_nodes": graph.number_of_nodes(),
        "n_edges": graph.number_of_edges(),
        "density": base_metrics.get("density", 0.0),
        "num_components": base_metrics.get("num_components", 0),
        "avg_clustering": base_metrics.get("avg_clustering", 0.0),
        "n_communities": n_communities,
    }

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
                "Verificá los snapshots disponibles con 'list_rounds'."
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
) -> dict[str, Any]:
    """Lista papers del corpus con filtros opcionales.

    Devuelve un payload mínimo por paper (id, title, year, curation_status,
    is_seed) más el conteo total.  Diseñado para listar en el CLI/SPA sin
    cargar campos pesados (abstract, referencias, autores).

    Filtros combinables (todos opcionales, se aplican con AND lógico):
    - ``query``: substring case-insensitive sobre el título.
    - ``status``: valor exacto de ``curation_status``
      (``"candidate"``, ``"accepted"``, ``"rejected"``).
    - ``is_seed``: ``True`` → solo semillas; ``False`` → solo no-semillas.
    - ``year``: año exacto de publicación.

    Args:
        ws: Workspace resuelto.
        query: Texto a buscar en el título (substring, case-insensitive).
        status: Valor exacto de ``curation_status``.
        is_seed: Filtro por campo is_seed.
        year: Año exacto de publicación.

    Returns:
        Dict con ``papers`` (lista de dicts mínimos) y ``count`` (int).

    Raises:
        StoreError: Si el store no existe o está bloqueado.
    """
    store = _open_lane(ws, provider)
    corpus = store.load()
    table = corpus.to_arrow()
    rows = table.to_pylist()

    result: list[dict[str, Any]] = []
    for row in rows:
        if query is not None:
            title_val = str(row.get(Col.TITLE) or "")
            if query.lower() not in title_val.lower():
                continue

        if status is not None and str(row.get(Col.CURATION_STATUS)) != status:
            continue

        if is_seed is not None and bool(row.get(Col.IS_SEED)) != is_seed:
            continue

        if year is not None:
            row_year = row.get(Col.YEAR)
            if row_year is None or int(row_year) != year:
                continue

        result.append(
            {
                "id": row.get(Col.ID),
                "title": row.get(Col.TITLE),
                "year": row.get(Col.YEAR),
                "curation_status": row.get(Col.CURATION_STATUS),
                "is_seed": row.get(Col.IS_SEED),
            }
        )

    return {"papers": result, "count": len(result)}


_GROUP_BY_COL: dict[str, str] = {
    "status": Col.CURATION_STATUS.value,
    "year": Col.YEAR.value,
    "is_seed": Col.IS_SEED.value,
    "language": Col.LANGUAGE.value,
    "provider": Col.PROVIDER.value,
}

#: Dimensiones válidas de ``read stats --group-by`` (ADR 0057).
GROUP_BY_DIMENSIONS: tuple[str, ...] = tuple(_GROUP_BY_COL)

_VALID_GROUP_BY: frozenset[str] = frozenset(GROUP_BY_DIMENSIONS)


def corpus_stats(
    ws: Workspace,
    *,
    group_by: str = "status",
    provider: Provider | str | None = None,
) -> dict[str, Any]:
    """Estadísticas del corpus agrupadas por una dimensión.

    Un ``GROUP BY`` sobre la columna de la dimensión en el carril pedido.
    Excepción (ADR 0057): ``provider`` cuenta **todos los carriles** del store
    (dentro de un carril la columna es constante); sirve para auditarlos.

    Args:
        ws: Workspace resuelto.
        group_by: Dimensión de agrupación.  Valores válidos:
            ``"status"`` (default), ``"year"``, ``"is_seed"``, ``"language"``
            (``key=None`` = sin idioma) y ``"provider"``.
        provider: Carril consultado (``None`` = el de la investigación).
            Ignorado con ``group_by="provider"``.

    Returns:
        Dict con:
        - ``group_by``: dimensión usada.
        - ``total``: total de papers en el corpus.
        - ``groups``: lista de ``{key, count}`` ordenada por clave.

    Raises:
        DataError: Si ``group_by`` no es un valor válido.
        StoreError: Si el store no existe o está bloqueado.
    """
    if group_by not in _VALID_GROUP_BY:
        valid = ", ".join(sorted(_VALID_GROUP_BY))
        raise DataError(f"group_by '{group_by}' no válido. Valores admitidos: {valid}.")

    store = _open_lane(ws, provider)
    col = _GROUP_BY_COL[group_by]
    # ADR 0057: ``provider`` es la única lectura deliberada de todos los
    # carriles (``main.corpus``); el resto lee el carril (``corpus_lane``).
    source = "main.corpus" if group_by == "provider" else "corpus_lane"

    counts_table = store.backend.query(
        f"SELECT {col}, COUNT(*) AS cnt FROM {source} GROUP BY 1 ORDER BY 1 NULLS LAST"
    )

    groups: list[dict[str, Any]] = []
    total = 0
    if len(counts_table) > 0:
        for row in counts_table.to_pylist():
            key = row.get(col)
            cnt = int(row["cnt"])
            groups.append({"key": key, "count": cnt})
            total += cnt

    return {
        "group_by": group_by,
        "total": total,
        "groups": groups,
    }


def get_top(
    ws: Workspace,
    *,
    n: int = 10,
    kind: str = "bibliographic_coupling",
    provider: Provider | str | None = None,
    scope: str = "active",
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

    Raises:
        DataError: Si ``kind`` no es un ``NetworkKind`` válido, si
            ``n <= 0``, o si la construcción de alguna red falla
            (error genuino, no vaciedad).
        StoreError: Si el store no existe o está bloqueado.
    """
    if kind not in _VALID_KINDS:
        valid = ", ".join(sorted(_VALID_KINDS))
        raise DataError(
            f"NetworkKind '{kind}' no reconocido. Valores válidos: {valid}."
        )
    if n <= 0:
        raise DataError(f"top N debe ser un entero positivo; se recibió {n}.")

    store = _open_lane(ws, provider)
    corpus = store.load()
    table = corpus.to_arrow()
    id_to_title: dict[str, str | None] = {
        str(r.get(Col.ID)): (str(r.get(Col.TITLE)) if r.get(Col.TITLE) else None)
        for r in table.to_pylist()
        if r.get(Col.ID)
    }

    # Bloque "central": top N nodos por degree_centrality en --kind
    central_net = get_network(ws, kind, provider, scope)
    sorted_nodes = sorted(
        central_net["nodes"],
        key=lambda node: node["degree_centrality"],
        reverse=True,
    )[:n]

    central: list[dict[str, Any]] = []
    for node in sorted_nodes:
        node_id = node["id"]
        # Redes de paper → id es un Col.ID → resolvible al título del corpus.
        # Otras redes → id es un id de entidad → usar label decorado.
        title = id_to_title.get(node_id) or node.get("label")
        entry: dict[str, Any] = {
            "id": node_id,
            "title": title,
            "degree_centrality": node["degree_centrality"],
        }
        if "community" in node:
            entry["community"] = node["community"]
        central.append(entry)

    # Bloque "cocitation": top N pares por peso (SIEMPRE red cocitation)
    coc_net = (
        central_net
        if kind == NetworkKind.COCITATION
        else get_network(ws, NetworkKind.COCITATION, provider, scope)
    )

    sorted_edges = sorted(
        coc_net["edges"],
        key=lambda e: e["weight"],
        reverse=True,
    )[:n]

    cocitation: list[dict[str, Any]] = []
    for edge in sorted_edges:
        src_id = str(edge["source"])
        tgt_id = str(edge["target"])
        cocitation.append(
            {
                "source": src_id,
                "source_title": id_to_title.get(src_id),
                "target": tgt_id,
                "target_title": id_to_title.get(tgt_id),
                "weight": edge["weight"],
            }
        )

    result: dict[str, Any] = {
        "kind": kind,
        "top": n,
        "central": central,
        "cocitation": cocitation,
    }

    # Honest-empty: si co-citación vacía, agregar reason/fix_command.
    # Igual que "build" con red vacía → exit 0, NO DataError.
    coc_is_empty = not coc_net["edges"]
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
    """Consolida referencias que son el mismo trabajo (punto de extensión, ADR 0064).

    Hoy agrupa por DOI normalizado: dos ids de motor con el mismo DOI (versiones
    duplicadas en OpenAlex) suman sus citantes (unión, no suma) y quedan como
    una sola entrada; el id con más citantes (desempate: id asc) es el
    principal y los demás van a ``aliases``.

    Extensión prevista: el agrupador de versiones de ``curate dedup`` (#441,
    título difuso + año) se enchufa acá para consolidar también las
    referencias sin DOI.  El contrato de entrada/salida no cambia.

    Args:
        entries: Dicts ``{ref_id, citers: set, doi, title, year, aliases}``.

    Returns:
        Lista consolidada con la misma forma (entradas nuevas, no muta).
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    singles: list[dict[str, Any]] = []
    for entry in entries:
        doi = entry.get("doi")
        if doi:
            groups.setdefault(doi, []).append(entry)
        else:
            singles.append(dict(entry))
    result = singles
    for members in groups.values():
        members = sorted(members, key=lambda e: (-len(e["citers"]), e["ref_id"]))
        head = dict(members[0])
        head["citers"] = set().union(*(m["citers"] for m in members))
        aliases = set(head.get("aliases") or [])
        for other in members[1:]:
            aliases.add(other["ref_id"])
            aliases.update(other.get("aliases") or [])
            for field in ("title", "year"):
                if head.get(field) is None and other.get(field) is not None:
                    head[field] = other[field]
        head["aliases"] = sorted(aliases)
        result.append(head)
    return result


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
        # Lo resuelto puede revelar que una referencia ya está en el corpus
        # (mismo DOI) o que dos ids son el mismo trabajo.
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
            "título. Subí --budget o bajá --top."
        )
    if not network and refs:
        warnings.append(
            "Sin red: títulos y años sin resolver (se muestran ids y DOIs "
            "conocidos). Corré sin --no-network para resolverlos por lotes."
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

#: Largo mínimo de la clave de título para contar un grupo como duplicado
#: probable: por debajo, títulos genéricos ("Introduction", "Editorial") son
#: obras distintas con el mismo nombre, no versiones de un mismo trabajo.
HEALTH_DUP_MIN_KEY_LEN = 20

# Alcance del panel = scope ``active`` del build por default (ADR 0056).
_HEALTH_SCOPE_SQL = (
    f"SELECT * FROM corpus_lane WHERE COALESCE({Col.CURATION_STATUS.value}, '') "
    "<> 'rejected'"
)


def _metric(n: int, total: int) -> dict[str, Any]:
    """``{"n", "pct"}`` con el porcentaje redondeado a 1 decimal (0 si vacío)."""
    return {"n": n, "pct": round(100.0 * n / total, 1) if total else 0.0}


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
        - ``probable_duplicates``: ``{groups, papers}`` — papers que comparten
          la clave de título normalizada (sin acentos, solo letras y dígitos,
          ≥ ``HEALTH_DUP_MIN_KEY_LEN`` caracteres) con otro paper del alcance.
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

    # Duplicados probables: misma clave de título (sin acentos, solo letras y
    # dígitos).  El dedup de la ingesta ya fundió los casos fuertes; lo que
    # queda son versiones (preprint/publicada, año o DOI distinto).
    title_key = (
        f"regexp_replace(lower(strip_accents(COALESCE({Col.TITLE.value}, ''))), "
        "'[^\\pL\\pN]+', '', 'g')"
    )
    dup = backend.query(
        "SELECT COUNT(*) AS groups, COALESCE(SUM(cnt), 0) AS papers FROM ("
        f"SELECT {title_key} AS k, COUNT(*) AS cnt FROM ({_HEALTH_SCOPE_SQL}) s "
        f"GROUP BY 1 HAVING length(k) >= {HEALTH_DUP_MIN_KEY_LEN} AND COUNT(*) >= 2)"
    ).to_pylist()[0]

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
        "probable_duplicates": {
            "groups": int(dup["groups"]),
            "papers": int(dup["papers"]),
        },
        "networks": networks,
        "by_language": by_language,
    }
