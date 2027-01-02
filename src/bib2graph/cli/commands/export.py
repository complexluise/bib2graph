"""cli.commands.export — Subcomando ``b2g export``.

Serializa artefactos al formato pedido. NO transiciona el CycleState.

Dos familias de formato (ADR 0050 D4, issue #293):
  - **Redes de build** (``graphml``/``csv``, ya existentes): releen
    ``<workspace>/networks/<kind>/network.graphml`` — ya vienen scopeados
    de ``b2g build --scope``; ``--scope`` de este comando se **ignora** para
    estos formatos (con un warning si se pasa explícito).
  - **Corpus** (``arrow``/``bibtex``, nuevos): serializan
    ``corpus.scoped(scope).to_arrow()`` — ``--scope`` de este comando SÍ
    aplica (vocab CLI ``seeds`` → ``seeds_only``, igual que ``build``).

ADR 0052 (#321) — red tipada en el Arrow:
  ``--network-type <kind>`` (default ``bibliographic_coupling``) controla qué
  red del ``b2g build`` se embebe como columnas struct anidadas en la tabla
  ``papers`` del ``.arrow`` (``community_id``, ``degree_weighted``,
  ``intra_community_pagerank``, ``network_edges``, ``network_communities``)
  + 5 claves de metadata del schema (network_type, network_type_algo,
  network_resolution, network_scope y network_corpus_scope, el scope del
  corpus sellado por ``build``, ADR 0057). Solo aplica a ``--format arrow``.

  Modo degradado (ADR 0052 D4): si no hay artefacto de build para el kind
  pedido, el export sale igual, las columnas de red están AUSENTES,
  ``network_type`` ausente en metadata, y se emite un warning en el envelope
  ``--json`` (``data.warnings`` → top-level ``warnings``).

  ``--no-network`` (enmienda post-0.15.0 al ADR 0052 D4): pide el modo
  degradado explícitamente aunque haya build previo — sin columnas de red,
  sin metadata de red y sin warning. Excluyente con ``--network-type``.

  Kinds no-paper (author_collab / institution_collab / keyword_cooccurrence):
  warning en envelope + sin columnas de red (los nodos de esas redes no son
  papers; no se pueden anclar por paper en el Arrow).

  ``cocitation`` sin ``cited_by_id`` poblado en el corpus: error accionable
  (DataError, exit 2 — la red de co-citación no es construible sin
  citantes).

ADR 0029 — workspace:
  El directorio de salida es ``<workspace>/exports/`` por defecto.
  Si se pasa ``--out-dir`` explícito, se usa ese (override opcional).
  La fuente de artefactos de build es ``<workspace>/networks/`` por defecto.

ADR 0065 (#436) — metadatos por nodo en ``graphml``/``csv``:
  el export completa los nodos-paper con ``title`` completo y ``n_references``
  (``abstract`` solo con ``--fields``) desde el corpus del carril de la red, e
  ``intra_community_pagerank`` en toda red con comunidades. ``--fields a,b,c``
  fija las columnas de ``nodos.csv`` (y filtra los atributos del GraphML).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Literal

import click

from bib2graph.cli._envelope import build_envelope, emit, emit_human
from bib2graph.cli._errors import DataError, UsageError, handle_errors
from bib2graph.cli._options import (
    json_mode,
    json_option,
    provider_echo,
    resolve_provider,
    source_option,
)
from bib2graph.cli._scope import map_scope as _map_scope
from bib2graph.cli._scope import to_cli_scope
from bib2graph.cli._store import (
    open_store_readonly,
    resolve_workspace,
    workspace_echo,
    workspace_walkup_warning,
)
from bib2graph.constants import DEFAULT_PROVIDER, NetworkKind, Provider

#: Formatos que serializan artefactos de build (redes); ignoran ``--scope``.
_NETWORK_FORMATS = frozenset({"graphml", "csv"})
#: Formatos que serializan el corpus; respetan ``--scope`` (ADR 0050 D4).
_CORPUS_FORMATS = frozenset({"arrow", "bibtex"})

#: Kinds de NetworkKind no-papers: warning en envelope + sin columnas de red.
_NON_PAPER_KINDS: frozenset[str] = frozenset(
    {
        NetworkKind.AUTHOR_COLLAB,
        NetworkKind.INSTITUTION_COLLAB,
        NetworkKind.KEYWORD_COOCCURRENCE,
    }
)


def _export_networks(
    format: str,
    *,
    out_dir: str | Path,
    networks_dir: str | Path | None,
    store_path: str | Path,
    fields: list[str] | None = None,
    metadata_lane: Provider | str | None = None,
    legacy_provider: Provider | str | None = None,
) -> dict[str, Any]:
    """Relee artefactos de build (redes) y los serializa a GraphML o CSV.

    ADR 0065 (#436): antes de serializar, completa los metadatos por nodo
    que el ``network.graphml`` del build no trae — ``title`` completo y
    ``n_references`` (redes de paper; ``abstract`` solo si está en
    ``fields``) desde el corpus del carril de la red, e
    ``intra_community_pagerank`` en toda red con comunidades. ``fields``
    elige y ordena las columnas de ``nodos.csv`` (y filtra el GraphML).

    Args:
        format: ``"graphml"`` o ``"csv"``.
        out_dir: Directorio de salida para los archivos exportados.
        networks_dir: Directorio base de artefactos de build (default:
            ``<store_dir>/networks/``).
        store_path: Ruta al archivo ``.duckdb`` (metadatos por nodo y default
            de ``networks_dir``).
        fields: Campos por nodo pedidos con ``--fields`` (``None`` = todos
            los presentes menos ``abstract``).
        metadata_lane: Carril del que se leen los metadatos (el de la red).
            ``None`` = no enriquecer desde el corpus.
        legacy_provider: Carril para etiquetar un store v1 si abrirlo lo migra.

    Returns:
        Dict con ``format``, ``out_dir``, ``files_written``,
        ``networks_exported``, ``fields`` y ``warnings``.

    Raises:
        DataError: Si no hay artefactos de build disponibles.
    """

    from bib2graph.constants import PAPER_NETWORK_KINDS
    from bib2graph.exporters.csv import CsvExporter
    from bib2graph.exporters.graphml import GraphMLExporter, read_graphml
    from bib2graph.exporters.node_fields import (
        OPT_IN_FIELDS,
        add_intra_community_pagerank,
        enrich_paper_nodes,
    )

    if format not in _NETWORK_FORMATS:
        raise DataError(f"Formato '{format}' no reconocido. Usa 'graphml' o 'csv'.")

    store_path_obj = Path(store_path)
    if networks_dir is None:
        nets_dir = store_path_obj.parent / "networks"
    else:
        nets_dir = Path(networks_dir)

    if not nets_dir.exists():
        raise DataError(
            f"No hay artefactos de build en '{nets_dir}'. Ejecuta primero 'b2g build'."
        )

    kind_dirs = [d for d in nets_dir.iterdir() if d.is_dir()]
    if not kind_dirs:
        raise DataError(
            f"No se encontraron redes en '{nets_dir}'. Ejecuta primero 'b2g build'."
        )

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    warnings: list[str] = []
    include_abstract = fields is not None and any(f in OPT_IN_FIELDS for f in fields)
    table = None
    needs_table = any(
        d.name in PAPER_NETWORK_KINDS and (d / "network.graphml").exists()
        for d in kind_dirs
    )
    if metadata_lane is not None and needs_table:
        table = _load_lane_table(
            store_path_obj, metadata_lane, legacy_provider or metadata_lane, warnings
        )

    files_written = []
    for kind_dir in sorted(kind_dirs, key=lambda d: d.name):
        graphml_src = kind_dir / "network.graphml"
        if not graphml_src.exists():
            continue
        g = read_graphml(graphml_src)
        metrics_path = kind_dir / "metrics.json"
        metrics = {}
        if metrics_path.exists():
            metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        if table is not None and kind_dir.name in PAPER_NETWORK_KINDS:
            enrich_paper_nodes(g, table, include_abstract=include_abstract)
        add_intra_community_pagerank(g)
        kind_out = out_path / kind_dir.name
        if format == "graphml":
            GraphMLExporter().export(g, metrics, kind_out, fields=fields)
            files_written.append(str(kind_out / "network.graphml"))
        else:
            CsvExporter().export(g, metrics, kind_out, fields=fields)
            files_written.append(str(kind_out / "nodos.csv"))
            files_written.append(str(kind_out / "aristas.csv"))

    return {
        "format": format,
        "out_dir": str(out_path),
        "files_written": files_written,
        "networks_exported": len(kind_dirs),
        "fields": fields,
        "warnings": warnings,
    }


def _load_lane_table(
    store_path: Path,
    lane: Provider | str,
    legacy_provider: Provider | str,
    warnings: list[str],
) -> Any:
    """Tabla Arrow del carril ``lane`` para los metadatos por nodo (ADR 0065).

    Si el store no se puede abrir, el export de red sale igual (con los
    atributos del build) y se agrega un warning: la red ya está en disco y
    no depende del store.
    """
    from bib2graph.service.errors import StoreError

    try:
        store = open_store_readonly(store_path, lane, legacy_provider)
    except StoreError as exc:
        warnings.append(
            f"sin metadatos del corpus en el export de red ({exc}); salen solo "
            "los atributos del build (sin title completo, n_references ni abstract)."
        )
        return None
    try:
        from bib2graph.tags import with_tags_column

        # ADR 0077 (S-13): ``tags`` como metadato por nodo (``--fields tags``).
        return with_tags_column(store.load().to_arrow(), store.backend.load_tags())
    finally:
        store.close()


def corpus_export_filename(provider: Provider, ext: str) -> str:
    """Nombre del archivo de export del corpus según el carril (#433, ADR 0063).

    El carril ``openalex`` conserva el nombre histórico (``corpus.<ext>``);
    cualquier otro lo lleva en el nombre (``corpus.doaj.bib``) para que exportar
    un carril no pise en silencio el export de otro.

    Args:
        provider: Carril exportado.
        ext: Extensión sin punto (``"arrow"`` o ``"bib"``).

    Returns:
        Nombre del archivo (sin directorio).
    """
    if provider is Provider.OPENALEX:
        return f"corpus.{ext}"
    return f"corpus.{provider.value}.{ext}"


def _export_corpus(
    format: str,
    *,
    out_dir: str | Path,
    store_path: str | Path,
    scope: str,
    networks_dir: str | Path,
    network_type: str,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Serializa el corpus (scopeado) a Arrow (Feather) o BibTeX.

    Para ``format == "arrow"`` y ``network_type`` no vacío, intenta embeber
    la red tipada del ``b2g build`` en la tabla ``papers`` (ADR 0052 D1):

      - ``network_type`` en kinds no-paper (author_collab, etc.) → warning
        en ``corpus_warnings``, NO se embebe red.
      - ``network_type == "cocitation"`` con corpus sin ``cited_by_id``
        poblado → ``DataError`` accionable (la red no se puede construir).
      - Si existe ``<networks_dir>/<network_type>/network.graphml`` → se
        reconstruye el ``NetworkArtifact`` desde disco y se embebe vía
        ``arrow_with_network``. Si no existe → modo degradado (ADR 0052 D4)
        con warning.

    Args:
        format: ``"arrow"`` o ``"bibtex"``.
        out_dir: Directorio de salida para el archivo exportado.
        store_path: Ruta al archivo ``.duckdb``.
        scope: Vocab interno de scope (``all``/``accepted``/``seeds_only``).
        networks_dir: Directorio base de artefactos de build
            (``<workspace>/networks/``).
        network_type: ``NetworkKind`` a embeber (``"bibliographic_coupling"``
            por default; vacío = sin red).
        provider: Carril que se exporta (ADR 0053 D2.1).  El Arrow lleva su
            token en la metadata ``provider`` (D2.3).
        legacy_provider: Carril con el que se etiqueta un store v1 si abrirlo
            lo migra (``workspace.json.source``).  ``None`` = ``provider``.

    Returns:
        Dict con ``format``, ``out_dir``, ``files_written``, ``rows_exported``
        y ``warnings`` (lista, puede ser vacía). Para ``format == "arrow"``
        incluye el warning accionable de ``build_equation_metadata`` cuando el
        corpus tiene 0 o >1 ecuaciones registradas (ADR 0050 D3), y los
        warnings de red del ADR 0052 (modo degradado, kind no-paper, etc.).

    Raises:
        DataError: Si ``format`` no se reconoce, si ``network_type`` no
            aplica al corpus (``cocitation`` sin ``cited_by_id``) o si la red de
            ``networks/`` es de otro carril que el exportado (ADR 0053 R5).
        ImportError: Si falta ``bibtexparser`` (formato ``bibtex``, extra
            ``[bibtex]``).
    """
    from bib2graph.backends.memory import build_equation_metadata
    from bib2graph.exporters.arrow import (
        ArrowExporter,
        arrow_with_network,
        partition_modularity,
    )
    from bib2graph.exporters.bibtex import BibtexExporter
    from bib2graph.service.export_network import (
        is_paper_kind,
        load_artifact_from_disk,
    )
    from bib2graph.workspace import Workspace

    corpus_warnings: list[str] = []
    embedded_ws: Any = None
    network_meta: dict[str, Any] = {
        "network_type": None,
        "network_nodes": 0,
        "network_edges": 0,
        "network_communities": 0,
        "network_modularity": None,
        "network_type_algo": None,
        "network_resolution": None,
        "network_corpus_scope": None,
    }

    store = open_store_readonly(store_path, provider, legacy_provider or provider)
    try:
        corpus = store.load().scoped(scope)
        # ADR 0069 D6: recorte por etiquetas de curación (intersección con scope).
        if tags:
            from bib2graph.tags import restrict_to_ids

            corpus = restrict_to_ids(corpus, store.backend.ids_with_tags(tags))
        # Materializar la tabla ANTES de cerrar el store: para scope='all',
        # corpus.scoped() devuelve el mismo Corpus respaldado por el
        # DuckDBBackend vivo (lazy); to_arrow() debe correr con la conexión
        # todavía abierta.
        table = corpus.to_arrow()
        # ADR 0077 (S-13): las etiquetas de curación viajan en el Arrow.
        tags_by_id = store.backend.load_tags() if format == "arrow" else {}
        if format == "arrow":
            # to_arrow() ya puebla equation_hash en la metadata cuando aplica
            # (ADR 0050 D3), pero descarta el warning ahí a propósito (no es
            # ruidoso para llamadas internas). Este es el punto de consumo
            # real visible al usuario: propagamos el warning si corresponde.
            _metadata, warning = build_equation_metadata(store.backend.load_equations())
            if warning is not None:
                corpus_warnings.append(warning)

            # ADR 0052 — embeber la red tipada si network_type está presente.
            if network_type:
                if not is_paper_kind(network_type):
                    corpus_warnings.append(
                        f"network_type={network_type} not supported in Arrow "
                        "export; use --format graphml for this kind"
                    )
                elif network_type == NetworkKind.COCITATION and not _any_cited_by(
                    table
                ):
                    raise DataError(
                        "--network-type cocitation requires cited_by_id to be "
                        "populated in the corpus (run 'b2g chain --direction forward' to populate "
                        "it from the accepted seeds)."
                    )
                else:
                    # Necesitamos el Workspace para resolver el directorio de
                    # artefactos de build. ``networks_dir`` puede venir como
                    # Path absoluto o relativo; si no contiene un workspace.json
                    # en su raíz, ``Workspace.open`` va a fallar — el caller
                    # garantiza que ``networks_dir`` es ``<workspace>/networks``.
                    ws_root = Path(networks_dir).parent
                    try:
                        ws = Workspace.open(ws_root, source="flag")
                    except Exception:
                        ws = None

                    artifact = None
                    if ws is not None:
                        artifact = load_artifact_from_disk(ws, network_type)

                    if artifact is not None:
                        # ADR 0053 R5: adherir la red de un carril a los papers
                        # de otro rompería el cierre papers.id ↔ neighbor_id.
                        _check_network_lane(networks_dir, ws, provider)

                    if artifact is None:
                        # Modo degradado (ADR 0052 D4): sin b2b build para
                        # este kind. No es un error: el corpus se exporta,
                        # las columnas de red están AUSENTES, warning al
                        # usuario.
                        corpus_warnings.append(
                            "no hay red calculada: el corpus se exporta sin "
                            "columnas de red. Ejecuta 'b2g build' para adjuntar "
                            "una red tipada al export (o pasa --no-network para "
                            "exportar sin red y sin este aviso)."
                        )
                    else:
                        table = arrow_with_network(table, artifact)
                        embedded_ws = ws
                        # #384 (ADR 0057): el scope del corpus con que ``build``
                        # armó la red, en vocab CLI.  Explica por qué papers
                        # del export quedan con ``community_id = -1``.
                        build_scope = to_cli_scope(
                            ws.read_networks_scope() if ws is not None else "all"
                        )
                        table = table.replace_schema_metadata(
                            {
                                **(table.schema.metadata or {}),
                                b"network_corpus_scope": build_scope.encode("utf-8"),
                            }
                        )
                        network_meta["network_corpus_scope"] = build_scope
                        # Poblar el bloque aditivo del envelope (ADR 0052 D5).
                        spec = artifact.spec
                        network_meta["network_type"] = str(spec.kind)
                        network_meta["network_nodes"] = artifact.graph.number_of_nodes()
                        network_meta["network_edges"] = artifact.graph.number_of_edges()
                        if artifact.communities is not None:
                            network_meta["network_communities"] = len(
                                {int(c) for c in artifact.communities.values()}
                            )
                        if spec.clustering is not None:
                            network_meta["network_type_algo"] = str(spec.clustering)
                        network_meta["network_resolution"] = float(spec.resolution)

                        # Modularidad global (nx.community.modularity sobre la
                        # partición del artifact si tiene comunidades).
                        # C-8: ``arrow_with_network`` ya la calculó y la dejó en
                        # ``network_communities``; recalcular costaba ~10 s en
                        # redes densas.  Solo una tabla sin filas la recalcula.
                        if artifact.communities:
                            network_meta["network_modularity"] = partition_modularity(
                                table
                            )
                        if (
                            artifact.communities
                            and network_meta["network_modularity"] is None
                        ):
                            try:
                                import networkx as nx

                                comm_ids = sorted(
                                    {int(c) for c in artifact.communities.values()}
                                )
                                by_comm: dict[int, set[Any]] = {
                                    cid: set() for cid in comm_ids
                                }
                                for node, cid in artifact.communities.items():
                                    if artifact.graph.has_node(node):
                                        by_comm[int(cid)].add(node)
                                mod = nx.community.modularity(
                                    artifact.graph,
                                    [by_comm[cid] for cid in comm_ids],
                                )
                                network_meta["network_modularity"] = float(mod)
                            except Exception:
                                network_meta["network_modularity"] = None
    finally:
        store.close()

    if embedded_ws is not None:
        # #456 C-2: la red embebida sale del último ``build``; si el corpus
        # cambió desde entonces, avisar (misma regla que ``status``).
        from bib2graph.service.reads import networks_cache_staleness

        stale, _sealed = networks_cache_staleness(embedded_ws, provider)
        if stale:
            lane = Provider(provider).value
            corpus_warnings.append(
                f"la red embebida ({network_type}) está desactualizada: el corpus "
                "cambió desde el último build (papers nuevos quedan sin red y los "
                f"valores pueden ser viejos). Ejecuta 'b2g build --source {lane}' y "
                "vuelve a exportar (o pasa --no-network para exportar sin red)."
            )

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    if format == "arrow":
        lane = Provider(provider)
        # ADR 0053 D2.3: la metadata del schema declara el carril (aditiva).
        table = table.replace_schema_metadata(
            {**(table.schema.metadata or {}), b"provider": lane.value.encode("utf-8")}
        )
        if lane is not Provider.OPENALEX:
            # R4: el consumidor externo asume ids OpenAlex (W...).
            corpus_warnings.append(
                f"carril '{lane.value}': source_id/references_id no son ids "
                "OpenAlex (W...); un consumidor que asuma OpenAlex ingestaría "
                "este Arrow sin error y armaría un grafo vacío o incorrecto. "
                "Coordina con el consumidor antes de usarlo."
            )
        from bib2graph.tags import with_tags_column

        table = with_tags_column(table, tags_by_id)
        dest = out_path / corpus_export_filename(lane, "arrow")
        ArrowExporter().export(table, dest)
    elif format == "bibtex":
        dest = out_path / corpus_export_filename(Provider(provider), "bib")
        BibtexExporter().export(table, dest)
    else:
        raise DataError(f"Formato '{format}' no reconocido. Usa 'arrow' o 'bibtex'.")

    data: dict[str, Any] = {
        "format": format,
        "out_dir": str(out_path),
        "files_written": [str(dest)],
        "rows_exported": table.num_rows,
        "warnings": corpus_warnings,
    }
    # ADR 0052 D5: campos aditivos del envelope ``--json`` para ``--format
    # arrow``. ``network_type=None`` y los counts en 0 cuando el kind no se
    # embebe (modo degradado / kind no-paper / bibtex).
    if format == "arrow":
        data.update(network_meta)
    return data


def _check_network_lane(
    networks_dir: str | Path, ws: Any, provider: Provider | str
) -> None:
    """Falla (``DataError``, exit 2) si la red de ``networks/`` es de otro carril.

    ADR 0053 D2.3/R5.  Sin ``networks/.provider`` (cache anterior a #253) el
    carril es el de la investigación (``ws.provider``).
    """
    from bib2graph.workspace import read_sealed_provider

    lane = Provider(provider)
    try:
        sealed = read_sealed_provider(Path(networks_dir))
    except ValueError as exc:
        raise DataError(
            f"networks/.provider ilegible: {exc}. Regenera la cache con 'b2g build'."
        ) from exc
    if sealed is None and ws is not None:
        sealed = ws.provider
    if sealed is not None and sealed is not lane:
        raise DataError(
            f"La red de networks/ es del carril '{sealed.value}' y se pidió exportar "
            f"el carril '{lane.value}': adherirla rompería el cierre papers.id ↔ "
            f"neighbor_id. Ejecuta 'b2g build --source {lane.value}' (o exporta con "
            f"--source {sealed.value}, o con --no-network)."
        )


def _network_export_stale_warning(
    networks_dir: Path, lane: Provider | str
) -> str | None:
    """Aviso si las redes de ``networks/`` no corresponden al corpus vivo.

    Misma regla que ``status`` y que ``export --format arrow``
    (``networks_cache_staleness``): se compara contra el carril y el scope con
    que se selló el build.  Sin workspace resoluble o sin cache sellada, no
    hay aviso (no hay contra qué comparar).
    """
    from bib2graph.service.errors import DataError as ServiceDataError
    from bib2graph.service.errors import StoreError as ServiceStoreError
    from bib2graph.service.reads import networks_cache_staleness
    from bib2graph.workspace import Workspace

    try:
        ws = Workspace.open(networks_dir.parent, source="flag")
    except Exception:
        return None
    try:
        stale, sealed = networks_cache_staleness(ws, lane)
    except (ServiceDataError, ServiceStoreError):
        # Cache ilegible o store inabrible: el export de red no depende de él
        # (``_load_lane_table`` ya avisa si faltan metadatos del corpus).
        return None
    if not stale or sealed is None:
        return None
    return (
        f"las redes de networks/ (carril '{sealed.value}') están desactualizadas: "
        "el corpus cambió desde el último build, así que el export sale con "
        "nodos y métricas viejos. Ejecuta "
        f"'b2g build --source {sealed.value}' y vuelve a exportar."
    )


def _any_cited_by(table: Any) -> bool:
    """True sii al menos un paper del corpus tiene ``cited_by_id`` no vacío.

    Helper para validar ``network_type=cocitation`` (ADR 0052 D2): la red
    de co-citación requiere que el corpus tenga citantes poblados. Sin
    esto, la red saldría con 0 aristas y el usuario debe saberlo.

    Args:
        table: Tabla Arrow del Corpus.

    Returns:
        ``True`` si al menos un row tiene ``cited_by_id`` con ≥1 elemento.
    """
    from bib2graph.constants import Col

    if Col.CITED_BY_ID not in table.schema.names:
        return False
    for val in table.column(Col.CITED_BY_ID).to_pylist():
        if isinstance(val, list) and any(e is not None for e in val):
            return True
    return False


def run_export(
    store_path: str | Path,
    *,
    format: Literal["graphml", "csv", "arrow", "bibtex"] = "graphml",
    out_dir: str | Path,
    networks_dir: str | Path | None = None,
    scope: str = "all",
    scope_explicit: bool = False,
    network_type: str = "bibliographic_coupling",
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
    tags: list[str] | None = None,
    fields: list[str] | None = None,
) -> dict[str, Any]:
    """Serializa artefactos al formato pedido.

    Para ``graphml``/``csv`` relee los artefactos de build de
    ``<store_dir>/networks/<kind>/network.graphml`` (``scope`` se ignora:
    esos artefactos ya vienen scopeados de ``b2g build --scope``).

    Para ``arrow``/``bibtex`` (ADR 0050 D4) serializa
    ``corpus.scoped(scope).to_arrow()`` del store vivo — ``scope`` sí aplica.

    Para ``--format arrow``, ``network_type`` controla la red tipada del
    ADR 0052 (D1/D2/D4/D5): default ``bibliographic_coupling``. Solo aplica
    a ``arrow``; para ``bibtex`` la red no se embebe (los kinds no-paper
    no tienen dónde anclarse).

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        format: Formato de salida (``graphml``, ``csv``, ``arrow`` o
            ``bibtex``).
        out_dir: Directorio de salida para los archivos exportados.
        networks_dir: Directorio base de artefactos de build (solo
            ``graphml``/``csv``/``arrow`` con red; default:
            ``<store_dir>/networks/``).
        scope: Vocab interno de scope (``all``/``accepted``/``seeds_only``).
            Solo aplica a ``arrow``/``bibtex`` (ADR 0050 D4).
        scope_explicit: ``True`` si el caller pasó ``--scope`` explícito en
            la CLI. Se usa para emitir el warning de scope-ignorado cuando
            ``format`` es de red y el usuario igual pasó ``--scope``.
        network_type: ``NetworkKind`` a embeber en el Arrow. Default
            ``"bibliographic_coupling"`` (la más robusta en one-shot, D2).
            ``""`` = sin red (lo que pide ``--no-network``). Solo aplica a
            ``--format arrow``.
        tags: Etiquetas de curación (ADR 0069): recorta el corpus de
            ``arrow``/``bibtex`` a los papers con alguna de ellas.  Con
            ``graphml``/``csv`` se ignora con warning (usa ``build --tag``).
        fields: Campos por nodo de ``--fields`` (ADR 0065). Solo aplica a
            ``graphml``/``csv``; ``None`` = todos los presentes menos
            ``abstract``.

    Returns:
        Dict con ``format``, ``out_dir``, ``files_written`` y, según la
        familia de formato, ``networks_exported`` (redes) o ``rows_exported``
        (corpus). Incluye ``warnings`` (lista, puede ser vacía) y, para
        ``--format arrow``, los 7 campos aditivos del envelope
        (``network_type``, ``network_nodes``, ``network_edges``,
        ``network_communities``, ``network_modularity``, ``network_type_algo``,
        ``network_resolution``).

    Raises:
        DataError: Si no hay artefactos de build disponibles (redes), el
            formato no se reconoce, o ``network_type=cocitation`` sin
            ``cited_by_id`` poblado.
        StoreError: Si el store está bloqueado.
        ImportError: Si falta ``bibtexparser`` (formato ``bibtex``).
    """
    warnings: list[str] = []
    norm_tags: list[str] = []
    if tags:
        from bib2graph.tags import normalize_tags

        try:
            norm_tags = normalize_tags(tags)
        except ValueError as exc:
            raise DataError(f"--tag inválido: {exc}") from exc

    if format in _NETWORK_FORMATS:
        if norm_tags:
            warnings.append(
                f"--tag se ignora con --format {format}: las redes ya vienen "
                "recortadas por 'b2g build --tag'. --tag solo aplica a "
                "--format arrow|bibtex."
            )
        if scope_explicit:
            warnings.append(
                f"--scope se ignora con --format {format}: las redes de build ya "
                "vienen scopeadas por 'b2g build --scope'. --scope solo aplica a "
                "--format arrow|bibtex (ADR 0050 D4)."
            )
        # ADR 0053 R5: las redes de networks/ son de UN carril; si no es el
        # pedido, no se ignora en silencio (no hay red de otro carril que servir).
        from bib2graph.workspace import read_sealed_provider

        nets = (
            Path(networks_dir)
            if networks_dir is not None
            else Path(store_path).parent / "networks"
        )
        try:
            sealed = read_sealed_provider(nets)
        except ValueError:
            sealed = None
        # Misma heurística que arrow: una cache sin sello (pre-#253) es del carril
        # de la investigación.
        if sealed is None and legacy_provider is not None:
            sealed = Provider(legacy_provider)
        if sealed is not None and sealed is not Provider(provider):
            warnings.append(
                f"las redes de networks/ son del carril '{sealed.value}', no del "
                f"pedido ('{Provider(provider).value}'); se exportan tal cual. Para "
                f"el otro carril: 'b2g build --source {Provider(provider).value}'."
            )
        # Misma regla que arrow (#456 C-2): si el corpus del carril de la red
        # cambió desde el último build, las redes que se exportan son viejas.
        stale_warning = _network_export_stale_warning(nets, sealed or provider)
        if stale_warning is not None:
            warnings.append(stale_warning)
        # ADR 0065: los metadatos por nodo salen del carril de la RED (el
        # sellado), no del pedido: si difieren, los ids no cruzarían.
        data = _export_networks(
            format,
            out_dir=out_dir,
            networks_dir=networks_dir,
            store_path=store_path,
            fields=fields,
            metadata_lane=sealed or Provider(provider),
            legacy_provider=legacy_provider,
        )
    elif format in _CORPUS_FORMATS:
        if fields is not None:
            raise DataError(
                f"--fields no aplica a --format {format}: el corpus ya sale con "
                "todas sus columnas. Úsalo con --format csv|graphml (ADR 0065)."
            )
        if networks_dir is None:
            effective_networks_dir: Path = Path(store_path).parent / "networks"
        else:
            effective_networks_dir = Path(networks_dir)
        data = _export_corpus(
            format,
            out_dir=out_dir,
            store_path=store_path,
            scope=scope,
            networks_dir=effective_networks_dir,
            network_type=network_type,
            provider=provider,
            legacy_provider=legacy_provider,
            tags=norm_tags or None,
        )
    else:
        raise DataError(
            f"Formato '{format}' no reconocido. Usa 'graphml', 'csv', 'arrow' o 'bibtex'."
        )

    # Fusionar (no pisar): _export_corpus ya puede traer sus propios warnings
    # (p. ej. equation_hash omitido, ADR 0050 D3) en data["warnings"]. Este
    # dict es el contrato de ``run_export`` (usado directo en tests, sin
    # pasar por el envelope) — mantiene ``data["warnings"]`` como fuente única
    # de verdad para callers no-CLI. QA 0.14.0 (hallazgo #3): es el caller CLI
    # (``export_cmd``) quien debe evitar duplicarlas al construir el envelope
    # (ver ahí: se extraen de ``data`` en vez de copiarse a un canal aparte).
    data["warnings"] = warnings + list(data.get("warnings") or [])
    return data


@click.command("export")
@click.option(
    "--format",
    "fmt",
    type=click.Choice(["graphml", "csv", "arrow", "bibtex"]),
    default="graphml",
    show_default=True,
    help=(
        "Formato de salida. 'graphml'/'csv' serializan redes de build; "
        "'arrow'/'bibtex' serializan el CORPUS (ADR 0050 D4)."
    ),
)
@click.option(
    "--scope",
    "scope",
    type=click.Choice(["active", "all", "accepted", "seeds"]),
    default=None,
    help=(
        "Filtra el corpus antes de exportar. Solo aplica a --format arrow|bibtex "
        "(ADR 0050 D4); se IGNORA con --format graphml|csv (esas redes ya vienen "
        "scopeadas por 'b2g build --scope'). 'all' = corpus completo (default); "
        "'active' = todo menos rechazados; "
        "'accepted' = semillas + aceptados; 'seeds' = solo semillas."
    ),
)
@click.option(
    "--network-type",
    "network_type",
    type=click.Choice(
        [
            NetworkKind.BIBLIOGRAPHIC_COUPLING.value,
            NetworkKind.COCITATION.value,
            NetworkKind.AUTHOR_COLLAB.value,
            NetworkKind.INSTITUTION_COLLAB.value,
            NetworkKind.KEYWORD_COOCCURRENCE.value,
        ],
        case_sensitive=False,
    ),
    default=NetworkKind.BIBLIOGRAPHIC_COUPLING.value,
    show_default=True,
    help=(
        "Red del b2g build a embeber en el Arrow (ADR 0052 D2). Solo aplica a "
        "--format arrow: agrega columnas de red (community_id, degree_weighted, "
        "intra_community_pagerank, network_edges, network_communities) + "
        "metadata del schema. Kinds no-paper (author_collab, institution_collab, "
        "keyword_cooccurrence) salen sin red + warning. cocitation requiere "
        "cited_by_id poblado (sino: error accionable). Si no hay b2g build "
        "previo, modo degradado (sin columnas de red) + warning."
    ),
)
@click.option(
    "--no-network",
    "no_network",
    is_flag=True,
    default=False,
    help=(
        "Exporta el Arrow SIN red tipada aunque haya un b2g build previo (modo "
        "degradado del ADR 0052 D4, pedido explícito: sin warning). Excluyente "
        "con --network-type."
    ),
)
@click.option(
    "--fields",
    "fields_spec",
    default=None,
    help=(
        "Solo --format csv|graphml (ADR 0065). Campos por nodo separados por "
        "coma, en el orden de las columnas de nodos.csv (id va siempre "
        "primero; en GraphML se conserva label). Válidos: label, title, year, "
        "authors, keywords, abstract, n_references, work_type, cited_by_count, "
        "cited_by_in_corpus, venue, doi, "
        "url, is_seed, curation_status, tags, community, degree_centrality, "
        "intra_community_pagerank. Sin --fields salen todos menos abstract."
    ),
)
@click.option(
    "--out-dir",
    default=None,
    help=(
        "Directorio de salida para los archivos exportados "
        "(default: <workspace>/exports/ o <store_dir>/exports/)."
    ),
)
@click.option(
    "--tag",
    "tags",
    multiple=True,
    help=(
        "Solo papers con esta etiqueta de curación (repetible = cualquiera; "
        "se intersecta con --scope). Aplica a --format arrow|bibtex."
    ),
)
@source_option
@json_option
@click.pass_context
@handle_errors("export")
def export_cmd(
    ctx: click.Context,
    fmt: str,
    scope: str | None,
    network_type: str,
    no_network: bool,
    fields_spec: str | None,
    out_dir: str | None,
    tags: tuple[str, ...],
    source: str | None,
    json_output: bool,
) -> None:
    """Serializa artefactos al formato pedido.

    No transiciona el CycleState.

    - 'graphml'/'csv': re-emiten las redes de build (ya scopeadas por
      ``b2g build --scope``).
    - 'arrow'/'bibtex' (ADR 0050 D4): serializan el CORPUS del store vivo,
      scopeado por ``--scope`` de este comando. ``--format arrow`` admite
      ``--network-type`` para embeber la red tipada del último ``b2g build``
      (ADR 0052), o ``--no-network`` para exportarlo sin red aunque haya
      build previo (ADR 0052 D4, enmienda post-0.15.0).

    El directorio de salida por defecto es ``<workspace>/exports/``.
    Con ``--out-dir`` se puede especificar un directorio alternativo.
    """
    # ADR 0029: resolver workspace para obtener dirs canónicos
    ws = resolve_workspace(ctx.obj)
    # #433: ruta absoluta en el envelope, como el resto de los comandos.
    effective_out_dir: Path = (
        Path(out_dir).resolve() if out_dir is not None else ws.exports_dir
    )
    # ADR 0053 D2: --source > workspace.json.source > openalex.
    lane, origin = resolve_provider(source, ws)

    fields: list[str] | None = None
    if fields_spec is not None:
        from bib2graph.exporters.node_fields import parse_fields

        if fmt not in _NETWORK_FORMATS:
            raise UsageError(
                f"--fields solo aplica a --format csv|graphml (no a {fmt}): el "
                "corpus ya sale con todas sus columnas."
            )
        try:
            fields = parse_fields(fields_spec)
        except ValueError as exc:
            raise UsageError(str(exc)) from exc

    scope_explicit = scope is not None
    internal_scope = _map_scope(scope) if scope is not None else "all"

    if no_network:
        nt_source = ctx.get_parameter_source("network_type")
        if nt_source is not None and nt_source != click.core.ParameterSource.DEFAULT:
            raise UsageError(
                "--no-network y --network-type son mutuamente excluyentes."
            )
        # ``network_type=""`` = sin red: ``_export_corpus`` saltea el embebido
        # sin emitir el warning de modo degradado (el usuario lo pidió).
        network_type = ""

    data = run_export(
        ws.library_path,
        format=fmt,  # type: ignore[arg-type]
        out_dir=effective_out_dir,
        networks_dir=ws.networks_dir,
        scope=internal_scope,
        scope_explicit=scope_explicit,
        network_type=network_type,
        provider=lane,
        legacy_provider=ws.provider,
        tags=list(tags) if tags else None,
        fields=fields,
    )

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(lane, origin)

    # QA 0.14.0 (hallazgo #3): el envelope tiene UN solo canal canónico de
    # warnings — el ``warnings`` top-level (ADR 0021 §C). Antes ``data``
    # (con su propia clave ``warnings``, p. ej. el aviso de equation_hash
    # omitido, ADR 0050 D3) se pasaba completo como ``data=data`` Y además
    # se copiaban las mismas warnings al top-level, duplicando el texto en
    # ``data.warnings`` y en ``warnings``. Se extraen (``pop``, no ``get``)
    # de ``data`` para que sobrevivan en un solo lugar.
    data_warnings: list[str] = list(data.pop("warnings", None) or [])

    if json_mode(json_output):
        all_warnings: list[str] = list(data_warnings)
        all_warnings.extend(workspace_walkup_warning(ws))
        envelope = build_envelope(
            command="export",
            ok=True,
            data=data,
            exit_code=0,
            warnings=all_warnings or None,
        )
        emit(envelope)
    else:
        for w in data_warnings:
            print(f"ADVERTENCIA: {w}", file=sys.stderr)
        if "networks_exported" in data:
            emit_human(f"Exportados {data['networks_exported']} redes en formato {fmt}")
        else:
            emit_human(f"Exportadas {data['rows_exported']} filas en formato {fmt}")
        emit_human(f"Directorio: {data['out_dir']}")
        for f in data["files_written"]:
            emit_human(f"  {f}")
