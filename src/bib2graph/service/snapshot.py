"""service.snapshot — Servicios de snapshot y restore (ADR 0038, #163).

Capa neutral: sin ``print``, ``sys.exit``, Click ni FastAPI.

``run_snapshot`` — exporta una foto sellada del workspace, todos los carriles
o uno (parquet + manifest.json; ADR 0059 D1). No transiciona el CycleState.

``run_restore`` — rehidrata un corpus desde un parquet curado, lo mergea
carril por carril con el existente y aplica normalize+dedup; un workspace
nuevo retoma el estado del lazo sellado, si no transiciona a ``FILTERED``.

``decided_at`` se inyecta desde la frontera CLI (R2/ADR 0017): el servicio
no llama ``datetime.now()`` directamente.  El CLI (``cli/commands/snapshot.py``
y el shim ``cli/commands/restore.py``) son adaptadores delgados.

El subcomando ``snapshot create`` y ``snapshot restore`` delegan aquí;
el shim ``b2g restore`` también delega aquí (fuente única — ADR 0038 §163).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bib2graph.constants import DEFAULT_PROVIDER, Provider
from bib2graph.preprocessors.pipeline import normalize_and_dedup
from bib2graph.service.errors import DataError
from bib2graph.service.store import open_store as _open_store

if TYPE_CHECKING:
    import pyarrow as pa

    from bib2graph.corpus import Corpus
    from bib2graph.cycle import CycleState
    from bib2graph.stores.duckdb import DuckDBStore


def _read_sibling_manifest(corpus_path: Path) -> dict[str, Any]:
    """``manifest.json`` hermano del parquet como dict; ``{}`` si falta o es ilegible."""
    manifest_path = corpus_path.parent / "manifest.json"
    if not manifest_path.exists():
        return {}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _restore_equations_from_sibling_manifest(
    store: DuckDBStore, corpus_path: Path, default_engine: Provider | None = None
) -> None:
    """Reconstruye la tabla lateral ``equations`` desde el manifest hermano.

    ``snapshot create`` escribe ``corpus.parquet`` y ``manifest.json`` en el
    MISMO directorio (ver ``Corpus.snapshot``): el manifest sella
    ``equations`` (lista de ``EquationRef``), pero el parquet NO las lleva
    (son laterales al ``CORPUS_SCHEMA`` — R2/ADR 0017). Este helper busca ese
    ``manifest.json`` hermano y, si existe y declara ecuaciones, las
    re-persiste vía ``backend.persist_equation`` — mismo mapeo de campos que
    ``run_seed`` (``cli/commands/seed.py``): ``engine`` (fallback
    ``"openalex"``), ``raw_query`` desde ``params["raw_query"]`` (fallback al
    ``query`` histórico si el manifest no tiene ese campo), ``params_json``
    con el dict ``params`` completo serializado, ``label`` (ADR 0077; un
    manifest anterior sin el campo restaura sin etiqueta) y ``created_at``.

    Idempotente (``persist_equation`` hace upsert por ``equation_id`` — PK),
    así que restaurar el mismo snapshot dos veces no duplica filas.

    Graceful: si no hay ``manifest.json`` hermano (parquet curado externo
    suelto, sin snapshot de bib2graph detrás) o el manifest no declara
    ``equations``, no hace nada — no reconstruye ecuaciones, no lanza.

    Args:
        store: Store destino ya abierto (con el corpus mergeado persistido).
        corpus_path: Ruta al parquet pasado a ``run_restore``
            (``--from-corpus``); el manifest se busca en su mismo directorio.
        default_engine: Motor de una ecuación sin ``engine`` en el manifest.
            ``None`` = el carril del ``store``.
    """
    fallback = (default_engine or store.backend.provider).value
    equations = _read_sibling_manifest(corpus_path).get("equations") or []
    for eq in equations:
        params = eq.get("params") or {}
        raw_query = params.get("raw_query", eq.get("query"))
        if raw_query is None:
            # EquationRef sin query recuperable (manifest degenerado): sáltala,
            # no hay valor no-nulo aceptable para la columna NOT NULL.
            continue
        store.backend.persist_equation(
            str(eq["equation_id"]),
            engine=str(eq.get("engine") or fallback),
            raw_query=str(raw_query),
            params_json=json.dumps(params, ensure_ascii=False),
            label=str(eq["label"]) if eq.get("label") else None,
            created_at=eq.get("created_at"),
        )


def _restored_loop_state(
    current_state: CycleState | None,
    current_round: int,
    manifest: dict[str, Any],
) -> tuple[CycleState, int]:
    """Estado y ronda del lazo tras ``restore`` (ADR 0059 D2).

    - Store sin estado (workspace nuevo) y manifest con ``loop_state`` sellado:
      el workspace retoma el estado y la ronda del snapshot.
    - Si no: transición ``filter`` → ``FILTERED`` (el corpus restaurado ya pasó
      curación). Es permisiva: vale desde cualquier estado; un store sin estado
      arranca de un ``SEEDED`` ficticio. La ronda no cambia y nunca es < 1
      (``loop_round()`` da 0 en bases legacy y vacías).
    """
    from bib2graph.cycle import CycleState, apply_transition

    sealed = manifest.get("loop_state")
    if current_state is None and sealed in {s.value for s in CycleState}:
        sealed_round = manifest.get("loop_round")
        return CycleState(sealed), max(
            int(sealed_round) if isinstance(sealed_round, int) else 1, 1
        )
    return apply_transition(
        current_state or CycleState.SEEDED, "filter", max(current_round, 1)
    )


def _lane_counts(table: pa.Table) -> dict[str, int]:
    """``{carril: filas}`` de ``table``, ordenado por carril."""
    from collections import Counter

    from bib2graph.constants import Col

    counts = Counter(str(v) for v in table.column(Col.PROVIDER.value).to_pylist())
    return dict(sorted(counts.items()))


def _store_lanes(store_path: Path, legacy: Provider) -> list[Provider]:
    """Carriles con papers en el store, ordenados (abrirlo migra un store viejo)."""
    store = _open_store(store_path, legacy, legacy)
    try:
        return [Provider(p) for p in store.backend.lane_counts()]
    finally:
        store.close()


def _load_lanes(
    store_path: Path, lanes: list[Provider], legacy: Provider
) -> tuple[Corpus, list[Any]]:
    """Carga cada carril y los une en un ``Corpus`` en memoria (ADR 0059 D1).

    El manifest une las ecuaciones, filtros y enrichers de los carriles (cada
    ``EquationRef`` lleva su ``engine``, que es lo que ``restore`` necesita) y
    sella el estado del lazo (``loop_state``/``loop_round``).

    Returns:
        ``(corpus, stores)``: ``stores`` quedan abiertos si hay un solo carril
        (el ``Corpus`` está respaldado por su backend); el llamador los cierra.
    """
    import pyarrow as pa

    from bib2graph.backends import InMemoryBackend
    from bib2graph.corpus import Corpus

    stores: list[Any] = []
    corpora: list[Corpus] = []
    try:
        for lane in lanes:
            store = _open_store(store_path, lane, legacy)
            stores.append(store)
            corpora.append(store.load())
        # ADR 0059 D2: el lazo es del workspace (no del carril); se sella para
        # que restore en un workspace nuevo lo recupere.
        state = stores[0].backend.loop_state()
        backward_seen = any(s.backend.referenced_refs_count() > 0 for s in stores)
        sealed = {
            "loop_state": str(state) if state is not None else None,
            "loop_round": stores[0].backend.loop_round() if state is not None else None,
            # G2-12/G3-7: el chaining no se persiste como tal en el store; se
            # deriva de la procedencia para que el manifest no diga ``null``.
            "chaining": _derive_chaining(
                [c.to_arrow() for c in corpora], backward_seen=backward_seen
            ),
        }
        corpora = [
            c.with_manifest(c.manifest.model_copy(update=sealed)) for c in corpora
        ]
    except BaseException:
        for store in stores:
            store.close()
        raise
    if len(corpora) == 1:
        return corpora[0], stores
    try:
        table = pa.concat_tables(
            [c.to_arrow().replace_schema_metadata(None) for c in corpora]
        )
        manifest = corpora[0].manifest.model_copy(
            update={
                "equations": [e for c in corpora for e in c.manifest.equations],
                "filters": [f for c in corpora for f in c.manifest.filters],
                "enrichers": [e for c in corpora for e in c.manifest.enrichers],
            }
        )
    finally:
        for store in stores:
            store.close()
    return Corpus(InMemoryBackend(table), manifest), []


#: Archivo hermano del snapshot con las etiquetas de curación (ADR 0069 D5).
TAGS_FILENAME = "tags.parquet"

_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def _validate_label(label: str) -> str:
    """Valida ``--label``: nombre de carpeta portable (sin separadores ni ``..``)."""
    if not _LABEL_RE.match(label) or ".." in label:
        raise DataError(
            f"--label inválido: {label!r}. Usa letras, dígitos, '.', '_' o '-' "
            "(hasta 100 caracteres, sin '/' ni '..'), p. ej. 'ronda-2-curada'."
        )
    return label


def _resolve_snapshot_dir(
    *,
    out_dir: Path | None,
    snapshots_dir: Path | None,
    label: str | None,
    created_at: datetime | None,
    corpus_hash: str,
) -> Path:
    """Carpeta destino de ``snapshot create`` (ADR 0069 D5).

    - ``out_dir`` sin ``label``: esa carpeta tal cual (pedido explícito).
    - Si no: subcarpeta de ``out_dir`` (o ``snapshots_dir``) llamada ``label``
      o, sin label, ``<AAAAMMDD-HHMMSS>-<hash8>`` — nunca pisa un snapshot
      previo: un ``label`` ocupado es error; un nombre automático ocupado
      suma sufijo ``-2``, ``-3``…
    """
    if out_dir is not None and label is None:
        return out_dir
    base = out_dir if out_dir is not None else snapshots_dir
    if base is None:
        raise DataError("snapshot create necesita --out-dir o un workspace.")
    if label is not None:
        target = base / _validate_label(label)
        if (target / "corpus.parquet").exists():
            raise DataError(
                f"Ya existe un snapshot con --label {label!r} en '{target}'. "
                "Elige otro --label: snapshot create nunca pisa uno anterior."
            )
        return target
    stamp = (created_at or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}-{corpus_hash[:8]}"
    target = base / name
    n = 2
    while (target / "corpus.parquet").exists():
        target = base / f"{name}-{n}"
        n += 1
    return target


def _tags_snapshot_table(store_path: Path, legacy: Provider) -> pa.Table:
    """Tabla ``paper_tags`` del store (las etiquetas son del paper, no del carril)."""
    store = _open_store(store_path, legacy, legacy)
    try:
        table: pa.Table = store.backend.tags_table()
        return table
    finally:
        store.close()


def _derive_chaining(tables: list[Any], *, backward_seen: bool) -> Any:
    """Deriva ``Manifest.chaining`` de la procedencia del corpus (G2-12/G3-7).

    ``chain`` no persiste sus parámetros en el store vivo (el ``Manifest`` del
    lote de candidatos se descarta al fusionar), así que el snapshot sellaba
    ``chaining: null`` aunque la investigación hubiera encadenado.  Se
    reconstruye lo que sí queda: la dirección (eventos ``chaining_forward`` /
    ``chaining_backward`` de la procedencia, más las referencias backward
    observadas sin materializar) y la profundidad máxima (``chaining_hop``).
    ``max_candidates`` no es recuperable y queda ``None``.

    Args:
        tables: Tablas Arrow de los carriles fotografiados.
        backward_seen: ``True`` si algún carril registró referencias backward
            observadas (tabla ``referenced_but_not_fetched``).

    Returns:
        ``ChainingParams`` o ``None`` si nunca se encadenó.
    """
    from bib2graph.constants import Col
    from bib2graph.corpus import ChainingParams
    from bib2graph.schemas import parse_provenance_migrated

    forward = False
    backward = backward_seen
    depth = 0
    for table in tables:
        for raw in table.column(Col.PROVENANCE).to_pylist():
            if not raw:
                continue
            try:
                events = parse_provenance_migrated(raw)
            except ValueError:
                continue
            for event in events:
                kind = event.get("source_kind")
                if kind == "chaining_forward":
                    forward = True
                elif kind == "chaining_backward":
                    backward = True
                else:
                    continue
                hop = event.get("chaining_hop")
                depth = max(depth, int(str(hop)) if hop is not None else 1)
    if not forward and not backward:
        return None
    direction = "both" if forward and backward else "forward" if forward else "backward"
    return ChainingParams(depth=max(depth, 1), direction=direction)


def run_snapshot(
    store_path: str | Path,
    *,
    out_dir: str | Path | None = None,
    provider: Provider | None = None,
    legacy_provider: Provider | None = None,
    snapshots_dir: str | Path | None = None,
    label: str | None = None,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    """Exporta una foto sellada del workspace (o de un carril).

    Carga el corpus del store y exporta un snapshot sellado (parquet +
    manifest.json) al directorio indicado.  No transiciona el CycleState.

    ADR 0059 D1: sin ``provider`` el snapshot lleva **todos** los carriles
    (la columna ``provider`` distingue cada fila; PK ``(id, provider)``).

    ADR 0069 D5: cada snapshot va a su propia carpeta y nunca pisa uno
    anterior (ver ``_resolve_snapshot_dir``); si el store tiene etiquetas de
    curación, viajan en ``tags.parquet`` junto al corpus.

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        out_dir: Carpeta exacta del snapshot (sin ``label``) o base donde crear
            la subcarpeta ``label``.
        provider: Carril a fotografiar solo.  ``None`` = todos los carriles.
        legacy_provider: Carril con el que se etiqueta un store v1 si abrirlo
            lo migra (``workspace.json.source``; D2.4).  ``None`` = ``provider``
            o, si tampoco hay, ``openalex``.
        snapshots_dir: Base por defecto (``<workspace>/snapshots/``) cuando no
            hay ``out_dir``.
        label: Nombre de la subcarpeta del snapshot (error si ya existe).
        created_at: Instante inyectado por el llamador (R2) para el nombre
            automático ``<AAAAMMDD-HHMMSS>-<hash8>``.

    Returns:
        Dict con ``snapshot_dir``, ``label``, ``corpus_hash``, ``total_papers``,
        ``tags_count``, ``schema_version``, ``maturity`` y ``providers``
        (``{carril: papers}``).

    Raises:
        DataError: ``label`` inválido u ocupado, o sin destino.
        StoreError: Si el store está bloqueado o no se puede abrir.
    """
    import pyarrow.parquet as pq

    from bib2graph.service.maturity import compute_maturity

    path = Path(store_path)
    legacy = legacy_provider or provider or DEFAULT_PROVIDER
    if label is not None:
        _validate_label(label)
    lanes = [provider] if provider is not None else _store_lanes(path, legacy)
    corpus, stores = _load_lanes(path, lanes or [legacy], legacy)
    try:
        target = _resolve_snapshot_dir(
            out_dir=Path(out_dir) if out_dir is not None else None,
            snapshots_dir=Path(snapshots_dir) if snapshots_dir is not None else None,
            label=label,
            created_at=created_at,
            corpus_hash=_hash_of(corpus),
        )
        snap = corpus.snapshot(target)
        maturity = compute_maturity(corpus, scope="all", empty_network_kinds=[])
        providers = _lane_counts(corpus.to_arrow())
        total = len(corpus)
    finally:
        for store in stores:
            store.close()
    tags = _tags_snapshot_table(path, legacy)
    if len(tags) > 0:
        pq.write_table(tags, snap.path / TAGS_FILENAME)
    return {
        "snapshot_dir": str(snap.path),
        "label": label,
        "corpus_hash": snap.manifest.corpus_hash,
        "total_papers": total,
        "tags_count": len(tags),
        "schema_version": snap.manifest.schema_version,
        "maturity": maturity,
        "providers": providers,
    }


def _hash_of(corpus: Corpus) -> str:
    """``corpus_hash`` del contenido (para nombrar la carpeta antes de escribir)."""
    from bib2graph.backends.memory import compute_corpus_hash

    return compute_corpus_hash(corpus.to_arrow())


def _restore_tags_from_sibling(store: DuckDBStore, corpus_path: Path) -> int:
    """Re-persiste ``tags.parquet`` hermano del parquet restaurado (ADR 0069 D5).

    Graceful: sin archivo (snapshot anterior o parquet suelto) no hace nada.
    Suma etiquetas (no borra las que el workspace destino ya tenga).

    Returns:
        Pares ``(id, etiqueta)`` nuevos.
    """
    import pyarrow.parquet as pq

    tags_path = corpus_path.parent / TAGS_FILENAME
    if not tags_path.exists():
        return 0
    return store.backend.import_tags(pq.read_table(tags_path).to_pylist())


def run_restore(
    store_path: str | Path,
    corpus_path: str | Path,
    *,
    decided_at: datetime | None = None,
    provider: Provider = DEFAULT_PROVIDER,
) -> dict[str, Any]:
    """Carga un corpus curado desde un parquet y lo persiste en el store sin red.

    Lee el parquet con el schema canónico (``CORPUS_SCHEMA``), lo hidrata con
    ``Corpus.from_arrow``, hace merge con el corpus existente, aplica
    normalize + dedup y persiste.  Estado del lazo (ADR 0059 D2): un store
    sin estado (workspace nuevo) retoma el ``loop_state``/``loop_round`` que
    sella el ``manifest.json`` hermano; si no hay estado sellado, o el store ya
    tiene estado, transiciona a ``FILTERED`` (el corpus ya fue curado).

    Preserva las columnas de curación del parquet
    (``decision`` / ``curation_status`` / ``is_seed``): el merge de ``Corpus``
    respeta el ``curation_status`` más reciente (D3 del merge).

    QA 0.14.0 (hallazgo #1 continuado, ADR 0050 D1): si existe un
    ``manifest.json`` hermano del parquet (mismo directorio, producido por
    ``snapshot create``) y declara ``equations``, cada una se re-persiste en
    la tabla lateral ``equations`` del store destino vía
    ``backend.persist_equation`` — mismo mapeo de campos que usa ``run_seed``
    (``cli/commands/seed.py``) al sembrar: ``params["raw_query"]`` (fallback al
    ``query`` histórico si el manifest es más viejo y no tiene ese campo) y
    ``params`` completo serializado a ``params_json``. Sin esto, un
    ``snapshot restore`` recuperaba las filas del corpus pero
    ``backend.load_equations()`` quedaba en 0 (las ecuaciones solo viven en
    el manifest, no en el parquet — la tabla ``equations`` es lateral al
    ``CORPUS_SCHEMA``, R2/ADR 0017). Es **graceful**: si no hay manifest
    hermano (p.ej. un parquet curado externo suelto) o no declara
    ``equations``, restore no reconstruye nada — 0 ecuaciones, sin excepción.

    No instancia ``OpenAlexSource``, no hace requests.  Es el camino offline
    para rehidratar un corpus curado exportado con ``b2g snapshot create``.

    R2/ADR 0017: ``decided_at`` se inyecta desde la frontera CLI.  Si
    ``None``, el timestamp se genera internamente al pasar el control a los
    preprocesadores (el servicio no llama ``datetime.now()`` directamente).

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        corpus_path: Ruta al archivo ``.parquet`` con el corpus curado.
        decided_at: Timestamp inyectado por el llamador (R2/ADR 0017).
        provider: Carril de la investigación (``workspace.json.source``).  Los
            carriles destino NO salen de aquí sino del parquet (ADR 0059 D1):
            cada fila vuelve al carril de su columna ``provider``; un parquet
            v1 (sin la columna) se lee como ``openalex``.  ``provider`` sirve de
            carril legacy si abrir el store migra un v1, de carril cuando el
            parquet está vacío y de ``engine`` de las ecuaciones sin él cuando
            el parquet trae varios carriles.

    Returns:
        Dict con ``papers_loaded``, ``total_papers`` (suma de los carriles
        restaurados), ``state``, ``round``, ``providers`` (``{carril: papers
        del parquet}``) y, solo si el parquet trae un carril, ``provider``.

    Raises:
        DataError: Si el parquet no existe, no tiene el schema canónico o
            declara un proveedor desconocido.
        StoreError: Si el store está bloqueado.
    """
    from bib2graph.constants import Col
    from bib2graph.corpus import Corpus, read_corpus_parquet

    resolved = Path(corpus_path)
    if not resolved.exists():
        raise DataError(
            f"El parquet '{resolved}' no existe. Verifica la ruta al corpus curado."
        )

    try:
        # Compat snapshot v1 (ADR 0053 D2.3): completa provider si falta.
        table = read_corpus_parquet(resolved)
    except Exception as exc:
        raise DataError(
            f"No se pudo leer el parquet '{resolved}': {exc}. "
            "Verifica que el archivo tenga el schema canónico de bib2graph."
        ) from exc

    # ADR 0059 D1: cada fila va a su carril; un parquet vacío usa el del workspace.
    import pyarrow as pa

    tokens = sorted(
        {str(v) for v in table.column(Col.PROVIDER.value).unique().to_pylist()}
    )
    try:
        lanes = [Provider(t) for t in tokens] or [provider]
    except ValueError as exc:
        raise DataError(
            f"El parquet '{resolved}' declara un proveedor desconocido: {exc}."
        ) from exc

    row_lanes = table.column(Col.PROVIDER.value).to_pylist()
    incoming_by_lane: dict[Provider, Corpus] = {}
    for lane in lanes:
        lane_table = (
            table.filter(pa.array([v == lane.value for v in row_lanes]))
            if tokens
            else table
        )
        try:
            incoming_by_lane[lane] = Corpus.from_arrow(lane_table)
        except Exception as exc:
            raise DataError(
                f"El parquet '{resolved}' no cumple el schema canónico: {exc}."
            ) from exc

    new_state: CycleState | None = None
    new_round = 0
    total_papers = 0
    tags_restored = 0
    for lane, incoming in incoming_by_lane.items():
        store = _open_store(Path(store_path), lane, provider)
        try:
            # Merge y dedup en memoria: una sola conexión DuckDB por carril. Los
            # clones de DuckDBBackend que dejaría un merge sobre el store
            # comparten las UDF con conexiones ya cerradas al pasar al carril
            # siguiente en el mismo proceso (access violation en Windows).
            existing = Corpus.from_arrow(
                store.load().to_arrow().replace_schema_metadata(None)
            )
            if new_state is None:
                new_state, new_round = _restored_loop_state(
                    store.backend.loop_state(),
                    store.backend.loop_round(),
                    _read_sibling_manifest(resolved),
                )

            # Merge primero, dedup después sobre el carril COMPLETO (fix bug
            # cross-biblioteca). El reloj se fija UNA vez por invocación (R2).
            merged = existing.merge(incoming)
            merged_deduped = normalize_and_dedup(merged, applied_at=decided_at)
            total_papers += len(merged_deduped)
            store.persist_replace(merged_deduped)
            if lane == lanes[0]:
                store.backend.set_loop_state(new_state, cycle_round=new_round)
                # Cada ecuación lleva su engine; sin él, va al carril del parquet
                # (o al de la investigación si el parquet trae varios).
                _restore_equations_from_sibling_manifest(
                    store, resolved, lane if len(lanes) == 1 else provider
                )
                # ADR 0069 D5: las etiquetas son del paper (no del carril): una vez.
                tags_restored = _restore_tags_from_sibling(store, resolved)
            # ADR 0053 Corte 2: source_id → external_ids[engine]. Idempotente y al
            # final: si algo falla antes, la próxima ingesta lo rellena.
            store.register_external_ids(merged_deduped)
        finally:
            # Ver run_seed_from_bib: cierra explícitamente la conexión DuckDB
            # para evitar segfault en Linux ante llamadas consecutivas al mismo archivo.
            store.close()

    assert new_state is not None
    data: dict[str, Any] = {
        "papers_loaded": len(table),
        "total_papers": total_papers,
        "state": str(new_state),
        "round": new_round,
        "tags_restored": tags_restored,
        "providers": {
            lane.value: len(incoming) for lane, incoming in incoming_by_lane.items()
        },
    }
    if len(lanes) == 1:
        data["provider"] = lanes[0].value
    return data
