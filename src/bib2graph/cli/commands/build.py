"""cli.commands.build — Subcomando ``b2g build``.

Computa las redes bibliométricas y escribe artefactos a disco.
Transiciona el CycleState a BUILT tras persistir con éxito.

Modos de operación (ADR 0038, #159):
  - **Sin ``--spec``** (one-shot): usa ``Networks.quick``.  Construye las 4-5
    redes principales.
  - **Con ``--spec``** (declarativo): carga un YAML con ``load_specs`` y
    construye cada red con ``Networks.build``.  Absorbe la capacidad de
    ``b2g networks``, pero con transición de FSM y sellado de hash (D1).

En AMBOS modos:
  - ``--scope`` pre-filtra el corpus (``active`` / ``all`` / ``accepted`` / ``seeds``).
  - ``--min-weight`` filtra aristas con peso < N (default 1 = sin filtro).
  - Se transiciona a BUILT y se sella ``networks/.corpus_hash``.
  - Se diagnostican redes vacías en build-time, reusando ``predict_build_preview``
    (fuente única con ``status``, ADR 0037 §(e)).

ADR 0029 — workspace:
  El directorio de artefactos es ``<workspace>/networks/`` por defecto.
  Si se pasa ``--out-dir`` explícito, se usa ese.

ADR 0029 — sellado por corpus_hash:
  Escribe ``networks/.corpus_hash`` con el hash del corpus **filtrado** que
  produjo las redes. Permite detectar staleness sin un build system completo.

Los artefactos se escriben en ``<networks_dir>/<kind>/``:
  - ``network.graphml``: el grafo en formato GraphML.
  - ``metrics.json``: métricas de red calculadas.
  - ``clusters.csv``: tabla de resumen de comunidades (solo redes de paper
    con comunidades detectadas, issue #31).
"""

from __future__ import annotations

import csv as _csv
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click
import httpx

from bib2graph.cli._enrich import enrich_corpus
from bib2graph.cli._envelope import build_envelope, emit, emit_human
from bib2graph.cli._errors import DataError, DependencyError, handle_errors
from bib2graph.cli._options import (
    json_mode,
    json_option,
    provider_echo,
    reject_email_for,
    resolve_provider,
    source_option,
)
from bib2graph.cli._scope import map_scope as _map_scope
from bib2graph.cli._store import (
    open_store,
    resolve_workspace,
    workspace_echo,
    workspace_walkup_warning,
)
from bib2graph.constants import DEFAULT_PROVIDER, NetworkKind, Provider
from bib2graph.service.errors import NetworkError
from bib2graph.sources.registry import Capability, has, make_source

if TYPE_CHECKING:
    from bib2graph.corpus import Corpus
    from bib2graph.networks.spec import NetworkArtifact


# Helper compartido: carga de specs YAML + construcción de artefactos
_MSG_CITED_BY_NO_API_KEY = (
    "La pasada cited_by usa la red (OpenAlex) y OPENALEX_API_KEY no está"
    " configurada: la cuota gratis puede agotarse y OpenAlex responderá 401/429."
    " Configura OPENALEX_API_KEY para evitarlo."
)


def _build_from_spec_file(
    corpus: Corpus,
    spec_path: str | Path,
) -> list[NetworkArtifact]:
    """Carga specs YAML y construye artefactos con ``Networks.build``.

    Helper compartido entre ``run_build --spec`` y ``run_networks``.
    Centraliza la carga YAML + proyección para que ambos comandos no diverjan
    (frontera con #165: cuando ``networks`` se retire, no habrá reconciliación).

    Args:
        corpus: Corpus ya filtrado (scope aplicado por quien llama).
        spec_path: Ruta al archivo YAML con la definición de redes.

    Returns:
        Lista de ``NetworkArtifact`` en el orden del YAML.

    Raises:
        DataError: Si el YAML está malformado o alguna spec es inválida.
        DependencyError: Si falta ``python-louvain`` al detectar comunidades.
    """
    from bib2graph.networks.facade import Networks
    from bib2graph.networks.spec import load_specs

    try:
        specs = load_specs(spec_path)
    except (ValueError, FileNotFoundError) as exc:
        raise DataError(str(exc)) from exc

    try:
        return [Networks.build(corpus, spec) for spec in specs]
    except ImportError as exc:
        raise DependencyError(
            f"Dependencia faltante para detectar comunidades: {exc}. "
            "Instala python-louvain: uv add python-louvain."
        ) from exc


# Helper compartido: escritura de artefactos por red
def _write_artifacts(
    artifacts: list[NetworkArtifact],
    corpus: Corpus,
    artifacts_dir: Path,
) -> list[dict[str, Any]]:
    """Escribe GraphML + metrics.json + clusters.csv por cada ``NetworkArtifact``.

    Helper reutilizable por ``run_build`` y ``run_networks``.  Contiene SOLO la
    lógica de export de artefactos: NO transiciona ``CycleState`` ni sella
    ``.corpus_hash`` (esas responsabilidades quedan en quien llame a esta función).

    Args:
        artifacts: Lista de artefactos a exportar.
        corpus: Corpus origen (se necesita para ``cluster_table``).
        artifacts_dir: Directorio base donde se crean las subcarpetas ``<kind>/``.

    Returns:
        Lista de dicts con ``kind``, ``nodes``, ``edges``, ``graphml``,
        ``metrics_json`` y (si aplica) ``clusters_csv``.
    """
    from bib2graph.exporters.graphml import GraphMLExporter
    from bib2graph.networks.clusters import cluster_table

    exporter = GraphMLExporter()
    networks_info: list[dict[str, Any]] = []

    for art in artifacts:
        kind = art.spec.kind
        kind_dir = artifacts_dir / kind
        kind_dir.mkdir(parents=True, exist_ok=True)

        node_attrs: dict[str, object] = {**art.metrics}
        if art.communities:
            node_attrs["community"] = art.communities
        exporter.export(art.graph, node_attrs, kind_dir)

        metrics_path = kind_dir / "metrics.json"
        # Serializar métricas (pueden tener tipos no-JSON como nx.Graph)
        safe_metrics = {
            k: v
            for k, v in art.metrics.items()
            if isinstance(v, (int, float, str, bool, type(None)))
        }

        # D3 — incluir asortatividad en metrics.json cuando está disponible.
        # community_composition es un dict anidado; se incluye dentro de
        # assortativity para no alterar el schema de primer nivel.
        # ADR 0052 (#321): también se incluyen ``clustering``, ``resolution``,
        # ``scope`` de la NetworkSpec para que ``b2g export --format arrow
        # --network-type <kind>`` pueda re-llenar la metadata del Arrow sin
        # re-computar la red. Es aditivo (los readers existentes ignoran
        # campos desconocidos).
        metrics_payload: dict[str, object] = {
            "kind": kind,
            "nodes": art.graph.number_of_nodes(),
            "edges": art.graph.number_of_edges(),
            **safe_metrics,
            "clustering": art.spec.clustering,
            "resolution": art.spec.resolution,
            "scope": art.spec.scope,
        }
        if art.assortativity is not None:
            metrics_payload["assortativity"] = art.assortativity

        metrics_path.write_text(
            json.dumps(metrics_payload, ensure_ascii=False),
            encoding="utf-8",
        )

        # cluster_table devuelve [] si el kind no es de paper o no hay comunidades.
        clusters_path: str | None = None
        clusters = cluster_table(corpus.to_arrow(), art)
        if clusters:
            clusters_path = str(kind_dir / "clusters.csv")
            with open(clusters_path, "w", newline="", encoding="utf-8") as _f:
                _writer = _csv.DictWriter(
                    _f,
                    fieldnames=[
                        "cluster",
                        "size",
                        "seed_count",
                        "candidate_count",
                        "accepted_count",
                        "year_min",
                        "year_max",
                        "year_mean",
                        "top_authors",
                        "top_keywords",
                    ],
                )
                _writer.writeheader()
                for _row in clusters:
                    _writer.writerow(
                        {
                            **_row,
                            "top_authors": "|".join(_row["top_authors"]),
                            "top_keywords": "|".join(_row["top_keywords"]),
                        }
                    )

        net_entry: dict[str, Any] = {
            "kind": kind,
            "nodes": art.graph.number_of_nodes(),
            "edges": art.graph.number_of_edges(),
            "graphml": str(kind_dir / "network.graphml"),
            "metrics_json": str(metrics_path),
        }
        if art.assortativity is not None:
            net_entry["assortativity"] = art.assortativity
        if clusters_path is not None:
            net_entry["clusters_csv"] = clusters_path
        networks_info.append(net_entry)

    return networks_info


# Helper: aplicar thesaurus al corpus y persistir (ADR 0011, #164)
def _apply_thesaurus_and_persist(
    corpus: Corpus,
    thesaurus_path: str | Path,
    store: Any,
) -> tuple[Corpus, dict[str, Any]]:
    """Aplica el thesaurus al corpus completo y persiste (ADR 0011, #164).

    Sobrescribe keywords_id con los conceptos canonicos del mapa curado
    y persiste el resultado. El CycleState NO se modifica aqui.
    Se aplica al corpus COMPLETO (pre-scoping) para que la consolidacion
    impacte la co-ocurrencia de keywords sea cual sea el scope de la red.

    Args:
        corpus: Corpus a procesar (no muta; semantica de valor).
        thesaurus_path: Ruta al JSON del thesaurus (formato ADR 0011).
        store: Store abierto (para persist_replace).

    Returns:
        Tupla (corpus_actualizado, stats) con keywords_mapped,
        keywords_total, aliases_loaded y applied_at.

    Raises:
        DataError: Si el archivo no existe o tiene formato invalido.
    """
    from bib2graph.preprocessors.preprocessor import Preprocessor
    from bib2graph.preprocessors.thesaurus import load_thesaurus

    resolved = Path(thesaurus_path)
    try:
        lookup = load_thesaurus(resolved)
    except (FileNotFoundError, KeyError, ValueError, TypeError) as exc:
        raise DataError(
            f"No se pudo cargar el thesaurus '{resolved}': {exc}. "
            "Verifica el formato JSON ADR 0011."
        ) from exc

    applied_at = datetime.now(UTC)
    preprocessor = Preprocessor()
    updated = preprocessor.apply_thesaurus(corpus, resolved, applied_at=applied_at)

    # persist_replace: evita acumulacion de canonicos viejos (ADR 0011).
    store.persist_replace(updated)

    rows = updated.to_arrow().to_pylist()
    total_kw = sum(len(r["keywords_id"]) for r in rows if r.get("keywords_id"))
    canonical_set = set(lookup.values())
    mapped_kw = sum(
        1
        for r in rows
        if r.get("keywords_id")
        for kw in r["keywords_id"]
        if kw in canonical_set
    )
    stats: dict[str, Any] = {
        "keywords_mapped": mapped_kw,
        "keywords_total": total_kw,
        "aliases_loaded": len(lookup),
        "applied_at": applied_at.isoformat(),
    }
    return updated, stats


# Función núcleo (testeable, sin Click)
def _enrich_failure_warning(exc: BaseException) -> str:
    """Warning accionable cuando la pasada cited_by falla por red (H7)."""
    reason = str(exc) or type(exc).__name__
    if isinstance(exc, httpx.TimeoutException):
        reason = "el servidor tardó demasiado en responder (timeout)"
    elif isinstance(exc, (httpx.RemoteProtocolError, httpx.ReadError)):
        reason = "el servidor cortó la conexión sin responder"
    from bib2graph.service.errors import is_auth_or_quota_failure

    cause = (
        "por autenticación/cuota del proveedor (no es la conexión)"
        if is_auth_or_quota_failure(exc)
        else "por red"
    )
    return (
        f"La pasada cited_by falló {cause} y se omitió; las redes se "
        "construyeron con los datos ya almacenados (la co-citación puede "
        f"quedar incompleta o vacía). Causa: {reason} "
        "Reintenta `b2g build` más tarde (la pasada es idempotente) o "
        "puebla cited_by con `b2g chain --direction forward`."
    )


def _normalize_build_tags(tags: list[str] | None) -> list[str]:
    """Normaliza ``--tag`` de build (``DataError`` si alguna es inválida)."""
    if not tags:
        return []
    from bib2graph.tags import normalize_tags

    try:
        return normalize_tags(tags)
    except ValueError as exc:
        raise DataError(f"--tag inválido: {exc}") from exc


def _seal_tags(artifacts_dir: Path, tags: list[str]) -> None:
    """Sella ``networks/.tags`` (ADR 0069 D6); sin etiquetas, borra el sello."""
    seal = artifacts_dir / ".tags"
    if tags:
        seal.write_text("\n".join(tags), encoding="utf-8")
    elif seal.exists():
        seal.unlink()


def _empty_scope_message(
    provider: Provider, scope: str, lane_total: int
) -> tuple[str, str]:
    """Aviso y comando sugerido cuando el build queda sin papers (G3-5).

    Distingue "el carril está vacío: hay que sembrar" de "el scope filtró todo"
    (antes siempre sugería ``--scope=all``, aunque el scope ya fuera ``all``).

    Args:
        provider: Carril del build.
        scope: Scope pedido, en vocabulario CLI si se conoce.
        lane_total: Papers del carril antes de aplicar el scope.

    Returns:
        ``(mensaje, fix_command)``.
    """
    if lane_total == 0:
        fix = "b2g seed --equation '<ecuación>'"
        return (
            f"El carril '{provider.value}' no tiene papers: no hay nada que "
            f"construir. Siembra primero con `{fix}` (o `b2g seed --from-bib "
            "<archivo.bib>`).",
            fix,
        )
    if scope in ("accepted", "seeds", "seeds_only"):
        fix = "b2g build --scope active"
        hint = (
            "acepta papers con `b2g curate accept` o construye sobre el corpus "
            f"activo con `{fix}` (o todo el carril con `--scope all`)."
        )
    else:
        fix = "b2g build --scope all"
        hint = (
            "todos los papers del carril están rechazados: revisa la curación "
            f"(`b2g curate`) o incluye los rechazados con `{fix}`."
        )
    return (f"scope='{scope}' dejó 0 papers (de {lane_total} del carril); {hint}", fix)


def run_build(
    store_path: str | Path,
    *,
    out_dir: str | Path | None = None,
    corpus_scope: str = "active",
    spec_path: str | Path | None = None,
    min_weight: int = 1,
    scope_cli_token: str | None = None,
    email: str | None = None,
    transport: Any = None,
    max_citing: int | None = None,
    thesaurus_path: str | Path | None = None,
    provider: Provider = DEFAULT_PROVIDER,
    workspace_provider: Provider | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Computa redes bibliométricas y escribe artefactos a disco.

    Modos de operación (#159 — absorción de ``networks``):
    - **Sin ``spec_path``**: usa ``Networks.quick(corpus, min_weight=min_weight)``
      para las 4-5 redes principales.
    - **Con ``spec_path``**: carga YAML con ``load_specs`` y construye cada red
      con ``Networks.build``.

    En AMBOS modos:
    - ``corpus_scope`` pre-filtra el corpus antes de construir redes.
    - Se transiciona a BUILT y se sella ``networks/.corpus_hash`` (y
      ``networks/.provider``, el carril; ADR 0053 D2.3) con el hash
      del corpus **filtrado** (D1 — ADR 0038).
    - Se diagnostican redes vacías usando ``predict_build_preview`` como fuente
      única (ADR 0037 §(e) — no-divergencia con ``status``).
    - Si hay seeds aceptadas, corre la pasada cited_by ANTES de proyectar las
      redes (ADR 0038 §enrich), de modo que la co-citación salga poblada.
      Si no hay seeds aceptadas, la pasada es no-op graceful (→ 4 redes).

    Para redes de paper con comunidades detectadas escribe también clusters.csv
    (tabla de resumen de comunidades, issue #31).

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        out_dir: Directorio base de salida. Default: ``<workspace>/networks/``.
        corpus_scope: Filtro de curación aplicado antes de construir las redes.
            ``'all'`` (default) = corpus completo; ``'accepted'`` = semillas +
            aceptados; ``'seeds_only'`` = solo semillas.
        spec_path: Ruta al YAML de specs (opcional). Si se omite, usa quick.
        min_weight: Peso mínimo de arista. Default 1 = sin filtro.
            Solo aplica al modo quick (sin spec); en modo spec, ``NetworkSpec``
            del YAML lleva su propio ``min_weight``.
        scope_cli_token: Token CLI tal como lo tipió el usuario
            (``'seeds'``/``'accepted'``/``'all'``). Si se pasa, ``data["scope"]``
            expone este token en lugar del vocab interno. Permite que #160
            (maturity) y la CLI sean consistentes. Si se omite (llamadas directas
            sin CLI), ``data["scope"]`` queda igual a ``corpus_scope``.
        email: Email para el polite pool de OpenAlex (pasada cited_by).
        transport: Transport inyectable para tests (``httpx.MockTransport``).
        max_citing: Tope de citantes por seed en la pasada cited_by.
            ``None`` = sin tope.
        provider: Proveedor de la pasada cited_by (ADR 0053 D1).  Si no
            declara ``enrich_cited_by`` la pasada se omite con warning.
        workspace_provider: Proveedor de la investigación (``workspace.json.source``):
            es el carril legacy con el que se etiqueta un store v1 si abrirlo
            dispara la migración (ADR 0053 D2.4); ``None`` = ``provider``.
        tags: Etiquetas de curación (ADR 0069): si se dan, el corpus scopeado
            se recorta a los papers con AL MENOS UNA de ellas.  Se sella en
            ``networks/.tags`` para que la staleness compare el mismo recorte.

    Returns:
        Dict con ``networks_built``, ``artifacts_dir``, ``corpus_hash``,
        ``corpus_scope`` (vocab interno), ``scope`` (token CLI o vocab interno),
        lista de redes, ``warnings``, ``empty_networks``, ``maturity``
        y ``enrichment`` (bloque aditivo con métricas de la pasada cited_by).

    Raises:
        DataError: Si ``spec_path`` está malformado (modo spec).
        DependencyError: Si falta ``python-louvain``.
        StoreError: Si el store está bloqueado.
    """

    from bib2graph.cycle import apply_transition
    from bib2graph.networks.facade import Networks, predict_build_preview

    store = open_store(store_path, provider, workspace_provider or provider)
    thesaurus_stats: dict[str, Any] | None = None
    try:
        corpus_full = store.load()

        # Aplicar thesaurus ANTES del scoping y ANTES de proyectar redes (#164).
        # Persiste el corpus con keywords_id canonicos para builds posteriores.
        if thesaurus_path is not None:
            corpus_full, thesaurus_stats = _apply_thesaurus_and_persist(
                corpus_full, thesaurus_path, store
            )

        # R3 — fuente única de verdad: el destino de la transición lo dicta cycle.py,
        # no un literal en el comando (ADR 0016 enmendado §1).
        current_state = store.backend.loop_state()
        current_round = store.backend.loop_round()
        new_state, new_round = apply_transition(current_state, "build", current_round)

        store_path_obj = Path(store_path)
        if out_dir is None:
            artifacts_dir = store_path_obj.parent / "networks"
        else:
            artifacts_dir = Path(out_dir)

        # Pasada cited_by: enriquecer con citantes ANTES de proyectar redes
        # (ADR 0038 §enrich).  Solo si hay seeds aceptadas; si no, no-op graceful
        # (→ 4 redes en vez de 5, sin error).  Persiste el corpus enriquecido para
        # que la co-citación quede disponible en runs posteriores (idempotente).
        from bib2graph.constants import COCITATION_HINT, Col, CurationStatus

        _rows = corpus_full.to_arrow().to_pylist()
        _has_accepted_seeds = any(
            row.get(Col.IS_SEED)
            and row.get(Col.CURATION_STATUS) == CurationStatus.ACCEPTED
            for row in _rows
        )
        enrich_metrics: dict[str, Any] = {}
        # Pasadas omitidas por capacidad faltante del proveedor (ADR 0053 D1.4):
        # se reportan como warnings, nunca en silencio.
        enrich_warnings: list[str] = []
        if (
            _has_accepted_seeds
            and provider == Provider.OPENALEX
            and not os.environ.get("OPENALEX_API_KEY")
        ):
            # #356: la pasada cited_by consume muchas llamadas; sin API key la
            # cuota gratis se agota y OpenAlex responde 401/429.
            enrich_warnings.append(_MSG_CITED_BY_NO_API_KEY)
        if _has_accepted_seeds:
            _source = make_source(provider, email=email, transport=transport)
            try:
                _enriched, _metrics = enrich_corpus(
                    corpus_full,
                    _source,
                    max_citing=max_citing,
                    pass_name="cited_by",
                    provider=provider,
                    warnings=enrich_warnings,
                )
            except (NetworkError, httpx.HTTPError) as exc:
                # H7 (e2e 0.16): las redes NO necesitan red; si la pasada
                # cited_by falla por red, se degrada: se construyen las redes
                # con lo que hay en el store (corpus_full intacto: el
                # enriquecimiento es en memoria y no se persistió nada) y se
                # avisa de forma accionable.  Sin esto un ReadTimeout tumbaba
                # el build entero.
                enrich_warnings.append(_enrich_failure_warning(exc))
                enrich_metrics = {"cited_by_failed": True}
            else:
                corpus_full, enrich_metrics = _enriched, _metrics
                store.persist_replace(corpus_full)
                # #141: persistir EnricherRef (cited_by) para que manifest.enrichers sobreviva.
                store.backend.persist_enricher_refs(corpus_full.manifest.enrichers)
                # ADR 0053 Corte 2: source_id → external_ids[engine].
                # Idempotente y al final: si algo falla antes, la próxima ingesta lo rellena.
                store.register_external_ids(corpus_full)

        # #287 fricción #5: si hay semillas pero ninguna aceptada y cited_by_id
        # está vacío, la red de cocitación saldrá vacía y el gate (accepted,
        # ADR 0025) empujaba a aceptar en masa —un acto de juicio científico—
        # solo para computar. En vez de eso apuntamos al camino de ADR 0048:
        # `chain forward` puebla cited_by_id sin depender de la curación.
        _has_seeds = any(row.get(Col.IS_SEED) for row in _rows)
        _any_cited_by = any(row.get(Col.CITED_BY_ID) for row in _rows)
        cocitation_hint: str | None = None
        if (
            _has_seeds
            and not _has_accepted_seeds
            and not _any_cited_by
            and has(provider, Capability.FORWARD)
        ):
            cocitation_hint = "Red de cocitación vacía: " + COCITATION_HINT

        # Filtrar el corpus según el scope ANTES de construir redes (#56).
        # El corpus filtrado también es el que se pasa a _write_artifacts para que
        # clusters.csv cuadre con los nodos del grafo (sin drift).
        corpus = corpus_full.scoped(corpus_scope)
        # ADR 0069 D6: recorte por etiquetas DESPUÉS del scope (intersección).
        norm_tags = _normalize_build_tags(tags)
        if norm_tags:
            from bib2graph.tags import restrict_to_ids

            corpus = restrict_to_ids(corpus, store.backend.ids_with_tags(norm_tags))

        build_warnings: list[str] = []
        if not has(provider, Capability.BACKWARD) and not has(
            provider, Capability.FORWARD
        ):
            # Proveedor solo sembrador (p. ej. DOAJ): no hay datos de citas, así
            # que las redes de citas salen vacías. Un solo aviso: cubre también
            # la pasada cited_by omitida (no se repite como warning aparte).
            build_warnings.append(
                f"El proveedor '{provider.value}' no expone citas: las redes de "
                "acoplamiento bibliográfico y co-citación quedan vacías u omitidas. Las "
                "redes de coautoría y co-ocurrencia de keywords se construyen "
                "con los datos que el proveedor sí trae."
            )
        else:
            build_warnings.extend(enrich_warnings)
        if cocitation_hint is not None:
            build_warnings.append(cocitation_hint)
        if len(corpus) == 0:
            _scope_shown = (
                scope_cli_token if scope_cli_token is not None else corpus_scope
            )
            msg, empty_fix = _empty_scope_message(
                provider, _scope_shown, len(corpus_full)
            )
            if norm_tags and len(corpus_full.scoped(corpus_scope)) > 0:
                # ADR 0069 D6: el scope dejaba papers; los sacó el recorte --tag.
                empty_fix = "b2g curate tag --tag <etiqueta> --ids <id>"
                msg = (
                    f"scope='{_scope_shown}' con --tag {', '.join(norm_tags)} dejó "
                    f"0 papers; etiqueta con `{empty_fix}` o revisa las etiquetas."
                )
            # C-7: el aviso viaja solo por ``warnings`` (envelope / stderr humano);
            # sin ``UserWarning`` crudo duplicado.
            build_warnings.append(msg)
            artifacts_dir.mkdir(parents=True, exist_ok=True)
            # C-7: sellar el hash real del corpus (vacío) filtrado, el mismo que
            # recalcula ``networks_cache_staleness``; un sello "" quedaba stale
            # para siempre.
            from bib2graph.backends.memory import compute_corpus_hash

            empty_hash = compute_corpus_hash(corpus.to_arrow())
            (artifacts_dir / ".corpus_hash").write_text(empty_hash, encoding="utf-8")
            (artifacts_dir / ".provider").write_text(provider.value, encoding="utf-8")
            (artifacts_dir / ".scope").write_text(corpus_scope, encoding="utf-8")
            _seal_tags(artifacts_dir, norm_tags)
            store.backend.set_loop_state(new_state, cycle_round=new_round)
            _scope_display_empty = (
                scope_cli_token if scope_cli_token is not None else corpus_scope
            )
            from bib2graph.service.maturity import compute_maturity as _compute_maturity

            _maturity_empty = _compute_maturity(
                corpus_full,
                scope=_scope_display_empty,
                empty_network_kinds=[],
            )
            return {
                "networks_built": 0,
                "artifacts_dir": str(artifacts_dir),
                "corpus_hash": empty_hash,
                "corpus_scope": corpus_scope,
                "scope": _scope_display_empty,
                "tags": norm_tags,
                "networks": [],
                "warnings": build_warnings,
                "empty_networks": [],
                "maturity": _maturity_empty,
                "enrichment": enrich_metrics,
                "thesaurus": thesaurus_stats,
                "fix_command": empty_fix,
            }

        # Diagnóstico pre-build (ADR 0037 §(e), fuente única con status-time).
        _can_cite = has(provider, Capability.FORWARD) or has(
            provider, Capability.BACKWARD
        )
        preview_by_kind = {
            str(e["kind"]): e
            for e in predict_build_preview(
                corpus,
                can_resolve=has(provider, Capability.RESOLVE_DOI),
                has_citations=_can_cite,
            )
        }

        if spec_path is not None:
            artifacts = _build_from_spec_file(corpus, spec_path)
        else:
            try:
                artifacts = Networks.quick(corpus, min_weight=min_weight)
            except ImportError as exc:
                raise DependencyError(
                    f"Dependencia faltante para detectar comunidades: {exc}. "
                    "Instala python-louvain: uv add python-louvain."
                ) from exc
            # #392: con cited_by_id parcial, ``Networks.quick`` construye la
            # co-citación aunque salga vacía.  Se trata igual que sin ningún
            # cited_by_id: no se escribe ni cuenta en ``networks_built`` (el
            # bloque N5 de abajo la lista en ``empty_networks``).
            artifacts = [
                a
                for a in artifacts
                if not (
                    str(a.spec.kind) == str(NetworkKind.COCITATION)
                    and (
                        a.graph.number_of_nodes() == 0 or a.graph.number_of_edges() == 0
                    )
                )
            ]

        networks_info = _write_artifacts(artifacts, corpus, artifacts_dir)

        # Reusa los reason/fix_command del preview (fuente única — ADR 0037 §(e)).
        empty_networks: list[dict[str, object]] = []
        for art in artifacts:
            kind_str = str(art.spec.kind)
            is_empty = (
                art.graph.number_of_nodes() == 0 or art.graph.number_of_edges() == 0
            )
            if not is_empty:
                continue

            preview_entry = preview_by_kind.get(kind_str)
            if preview_entry and preview_entry["would_be_empty"]:
                # Preview ya predijo vacía — usar su reason/fix_command (no-divergencia).
                reason: str = (
                    str(preview_entry["reason"])
                    if preview_entry["reason"]
                    else "Red vacía"
                )
                fix_cmd: str | None = (
                    str(preview_entry["fix_command"])
                    if preview_entry["fix_command"]
                    else None
                )
            elif spec_path is None and min_weight > 1:
                reason = f"0 aristas con peso ≥ {min_weight}; baja --min-weight"
                fix_cmd = f"b2g build --min-weight {min_weight - 1}"
            elif spec_path is not None and art.spec.min_weight > 1:
                # El --min-weight de la CLI NO se usa en modo spec → no sugerir bajarlo.
                reason = (
                    f"0 aristas con peso ≥ {art.spec.min_weight} "
                    f"(min_weight del spec '{kind_str}'); ajusta el spec"
                )
                fix_cmd = None
            else:
                reason = "Red vacía (sin datos suficientes)"
                fix_cmd = None

            empty_networks.append(
                {"kind": kind_str, "reason": reason, "fix_command": fix_cmd}
            )
            # Los diagnósticos de red vacía van solo en data["empty_networks"].
            # data["warnings"] queda reservado para avisos de corpus-scope
            # (p. ej. "0 papers"); esto mantiene la compat con tests pre-0.10.0
            # que verifican data["warnings"] == [] cuando el corpus no está vacío.

        # N5: contrato único — la co-citación vacía SIEMPRE figura en
        # ``empty_networks`` (con reason + fix_command), se construya el
        # artefacto o no.  ``Networks.quick`` la omite si ningún paper tiene
        # ``cited_by_id``; sin esto el agente veía ``empty_networks: []``.
        if spec_path is None and not any(
            str(a.spec.kind) == str(NetworkKind.COCITATION) for a in artifacts
        ):
            coc_prev = preview_by_kind.get(str(NetworkKind.COCITATION))
            coc_reason = (
                str(coc_prev["reason"])
                if coc_prev and coc_prev["reason"]
                else "Red de cocitación omitida (sin cited_by_id)"
            )
            coc_fix = (
                str(coc_prev["fix_command"])
                if coc_prev and coc_prev["fix_command"]
                else None
            )
            empty_networks.append(
                {
                    "kind": str(NetworkKind.COCITATION),
                    "reason": coc_reason,
                    "fix_command": coc_fix,
                }
            )
            # #392: la cocitación vacía siempre avisa (un solo warning), haya
            # cited_by_id parcial o ninguno.  Se omite si otro aviso ya la
            # cubre: el hint de #287, la pasada cited_by fallida o un
            # proveedor sin citas.
            if (
                cocitation_hint is None
                and not enrich_metrics.get("cited_by_failed")
                and has(provider, Capability.FORWARD)
            ):
                build_warnings.append(
                    f"Red de cocitación vacía ({coc_reason}): " + COCITATION_HINT
                )

        # ADR 0029 — sellar con corpus_hash del corpus FILTRADO (no del vivo completo).
        # D1: en AMBOS modos (quick y spec) transicionar + sellar (ADR 0038).
        from bib2graph.backends.memory import compute_corpus_hash

        corpus_hash = compute_corpus_hash(corpus.to_arrow())
        hash_file = artifacts_dir / ".corpus_hash"
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        hash_file.write_text(corpus_hash, encoding="utf-8")
        # ADR 0053 D2.3/R5: la cache es de UN carril; status/export lo comparan.
        (artifacts_dir / ".provider").write_text(provider.value, encoding="utf-8")
        # ADR 0056 D2: sellar el scope; status compara contra ese subconjunto.
        (artifacts_dir / ".scope").write_text(corpus_scope, encoding="utf-8")
        # ADR 0069 D6: sellar el recorte por etiquetas (sin --tag se borra).
        _seal_tags(artifacts_dir, norm_tags)

        store.backend.set_loop_state(new_state, cycle_round=new_round)

        # FIX 2 — gancho para #160 (maturity): "scope" expone el token CLI tal como
        # lo tipió el usuario ("seeds"/"accepted"/"all"), NO el vocab interno
        # ("seeds_only"). Esto hace que la superficie de agents-first sea consistente.
        # Cuando se llama sin CLI (tests unitarios directos), scope_cli_token=None
        # y se usa corpus_scope como fallback (preserva compat pre-0.10.0).
        scope_display = scope_cli_token if scope_cli_token is not None else corpus_scope

        # Maturity (#160): computar DENTRO del try para acceder a corpus_full
        # antes del store.close() en finally.  Extrae los kinds de empty_networks
        # (lista de dicts {kind, reason, fix_command}) sin duplicar reason/fix_command.
        from bib2graph.service.maturity import compute_maturity as _compute_maturity

        empty_network_kinds = [str(en["kind"]) for en in empty_networks]
        maturity = _compute_maturity(
            corpus_full,
            scope=scope_display,
            empty_network_kinds=empty_network_kinds,
        )
    finally:
        store.close()

    return {
        "networks_built": len(artifacts),
        "artifacts_dir": str(artifacts_dir),
        "corpus_hash": corpus_hash,
        "corpus_scope": corpus_scope,
        "scope": scope_display,
        "tags": norm_tags,
        "networks": networks_info,
        "warnings": build_warnings,
        "empty_networks": empty_networks,
        "maturity": maturity,
        "enrichment": enrich_metrics,
        "thesaurus": thesaurus_stats,
    }


#: Textos de ``warnings`` que ya explican que la red de ese kind sale vacía; el
#: modo humano no repite la línea de ``empty_networks`` (simulaciones 0.18).
_EMPTY_KIND_COVERED_BY: dict[str, tuple[str, ...]] = {
    str(NetworkKind.COCITATION): (
        "Red de cocitación vacía",
        "acoplamiento bibliográfico y co-citación quedan vacías",
    ),
    str(NetworkKind.BIBLIOGRAPHIC_COUPLING): (
        "acoplamiento bibliográfico y co-citación quedan vacías",
    ),
}


def _already_warned(kind: str, warnings: list[str]) -> bool:
    """``True`` si algún warning ya avisa que la red ``kind`` sale vacía."""
    markers = _EMPTY_KIND_COVERED_BY.get(kind, ())
    return any(m in w for w in warnings for m in markers)


# Comando Click
@click.command("build")
@click.option(
    "--out-dir",
    default=None,
    help=("Directorio base de artefactos (default: <workspace>/networks/)."),
)
@click.option(
    "--scope",
    "scope",
    type=click.Choice(["active", "all", "accepted", "seeds"]),
    default="active",
    show_default=True,
    help=(
        "Filtra el corpus antes de construir las redes. "
        "'active' (default) = todo el carril menos los rechazados. "
        "'all' = todo el carril, incluidos los rechazados. "
        "'accepted' = semillas + aceptados, sin los rechazados (una semilla "
        "rechazada queda fuera). "
        "'seeds' = solo las semillas, incluidas las rechazadas (la cohorte de "
        "partida). "
        "Si el scope deja 0 papers, termina con exit 0 y un warning accionable."
    ),
)
@click.option(
    "--spec",
    "spec_path",
    type=click.Path(exists=True, dir_okay=False),
    default=None,
    help=(
        "Ruta al YAML con la especificación de redes. "
        "Si se pasa, usa Networks.build por spec en lugar de Networks.quick. "
        "Sigue transicionando a BUILT y sellando corpus_hash (D1)."
    ),
)
@click.option(
    "--min-weight",
    "min_weight",
    type=int,
    default=1,
    show_default=True,
    help=(
        "Peso mínimo de arista (default 1 = sin filtro). "
        "Aristas con peso < N se descartan. "
        "Solo aplica al modo quick (sin --spec); en modo spec el YAML lleva su propio min_weight."
    ),
)
@click.option(
    "--max-citing",
    "max_citing",
    default=None,
    type=int,
    help=(
        "Tope de citantes por seed en la pasada cited_by automática. "
        "Default: sin tope. Solo aplica cuando hay seeds aceptadas."
    ),
)
@click.option(
    "--email",
    default=None,
    help="Email para el polite pool de OpenAlex (pasada cited_by).",
)
@click.option(
    "--thesaurus",
    "thesaurus_path",
    type=click.Path(exists=True, dir_okay=False),
    default=None,
    help=(
        "Ruta al JSON del thesaurus multilingüe (formato ADR 0011). "
        "Aplica consolidacion conceptual cross-lingue sobre keywords_id "
        "ANTES de proyectar redes, y persiste el corpus actualizado. "
        "Absorbe la capacidad del verbo retirado b2g thesaurus (#164)."
    ),
)
@click.option(
    "--tag",
    "tags",
    multiple=True,
    help=(
        "Construye solo con los papers que tienen esta etiqueta de curación "
        "(repetible = cualquiera de ellas; se intersecta con --scope). "
        "Las etiquetas se ponen con 'b2g curate tag'."
    ),
)
@source_option
@json_option
@click.pass_context
@handle_errors("build")
def build_cmd(
    ctx: click.Context,
    out_dir: str | None,
    scope: str,
    spec_path: str | None,
    min_weight: int,
    max_citing: int | None,
    email: str | None,
    thesaurus_path: str | None,
    tags: tuple[str, ...],
    source: str | None,
    json_output: bool,
) -> None:
    """Computa redes bibliométricas y escribe artefactos.

    Sin --spec: usa Networks.quick (4-5 redes principales).
    Con --spec: carga el YAML y construye cada red con Networks.build.

    En ambos modos transiciona a BUILT y sella networks/.corpus_hash.
    """
    # ADR 0029: usar networks_dir del workspace si no se especifica --out-dir
    ws = resolve_workspace(ctx.obj)
    effective_out_dir: str | Path | None = out_dir
    if effective_out_dir is None:
        effective_out_dir = ws.networks_dir

    # ADR 0053 D1.2: --source > workspace.json.source > openalex.
    provider, origin = resolve_provider(source, ws)
    reject_email_for(provider, email)

    internal_scope = _map_scope(scope)
    cli_token = scope

    # FIX 1a — footgun: --min-weight se ignora en modo spec.
    # Avisar explícitamente para no perder la intención del usuario en silencio.
    if spec_path is not None and min_weight > 1:
        print(
            "--min-weight se ignora con --spec; cada red usa el min_weight de su YAML.",
            file=sys.stderr,
        )

    data = run_build(
        ws.library_path,
        out_dir=effective_out_dir,
        corpus_scope=internal_scope,
        spec_path=spec_path,
        min_weight=min_weight,
        scope_cli_token=cli_token,
        email=email,
        max_citing=max_citing,
        thesaurus_path=thesaurus_path,
        provider=provider,
        workspace_provider=ws.provider,
        tags=list(tags) if tags else None,
    )

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    # Canal único de warnings: viven en el top-level del envelope, NO duplicados en
    # data (mismo criterio que export.py). run_build conserva data["warnings"] para
    # sus tests; el pop ocurre solo en la superficie CLI, tras el retorno de run_build.
    build_warns: list[str] = list(data.pop("warnings", None) or [])

    if json_mode(json_output):
        all_warnings: list[str] = build_warns + list(workspace_walkup_warning(ws))
        envelope = build_envelope(
            command="build",
            ok=True,
            data=data,
            exit_code=0,
            warnings=all_warnings or None,
        )
        emit(envelope)
    else:
        # Warnings van a stderr en modo humano (ADR 0021 §C; patrón de status.py).
        for w in build_warns:
            print(f"ADVERTENCIA: {w}", file=sys.stderr)
        for en in data.get("empty_networks", []):
            if _already_warned(str(en["kind"]), build_warns):
                # Un solo aviso por red vacía: la cocitación ya tiene el suyo
                # (hint de chain forward, #392) en build_warns.
                continue
            fix = f" Sugerencia: {en['fix_command']}" if en.get("fix_command") else ""
            print(
                f"ADVERTENCIA: Red '{en['kind']}' vacía — {en['reason']}.{fix}",
                file=sys.stderr,
            )
        if data.get("thesaurus"):
            th = data["thesaurus"]
            emit_human(
                f"Thesaurus aplicado: {th['keywords_mapped']} keywords mapeadas "
                f"(de {th['keywords_total']} totales, {th['aliases_loaded']} aliases cargados)."
            )
        emit_human(f"Redes construidas: {data['networks_built']}")
        emit_human(f"Artefactos en: {data['artifacts_dir']}")
        emit_human(f"corpus_hash: {data['corpus_hash']}")
        for net in data["networks"]:
            emit_human(f"  {net['kind']}: {net['nodes']} nodos, {net['edges']} aristas")
