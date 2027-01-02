"""stores.duckdb — ``DuckDBStore``: fachada de costura sobre ``DuckDBBackend``.

Implementa el Protocol ``Store`` (``persist``/``load``) delegando toda la
I/O en ``DuckDBBackend``.  Es la costura por defecto para la biblioteca
viva (ADR 0009, 0015).

El ``DuckDBStore`` es una fachada delgada:
- ``persist`` hace un ``merge`` del corpus entrante en el backend persistido.
- ``load`` devuelve un ``Corpus`` respaldado por el ``DuckDBBackend`` del
  archivo (la bibliotheca viva acumulada).

Single-writer (ADR 0019): si el archivo está bloqueado por otro proceso,
``StoreLockedError`` se propaga; el CLI (Hito 6) lo mapea al exit code 5.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from pathlib import Path
from typing import cast

import pyarrow as pa

from bib2graph.backends.duckdb import _SEQ_SCHEMA, DuckDBBackend, StoreLockedError
from bib2graph.constants import DEFAULT_PROVIDER, Col, Provider
from bib2graph.corpus import Corpus
from bib2graph.cycle import CycleState
from bib2graph.schemas import CORPUS_SCHEMA

__all__ = ["CycleState", "DuckDBStore", "StoreLockedError"]


class DuckDBStore:
    """Fachada de persistencia sobre ``DuckDBBackend`` (ADR 0009, 0015).

    Implementa el Protocol ``Store``: ``persist`` / ``load``.

    ADR 0053 D2: el store guarda varios carriles (proveedores) pero cada
    instancia está atada a uno; ``load()`` devuelve un ``Corpus`` de ese carril.

    Args:
        path: Ruta al archivo ``.duckdb`` de la biblioteca viva.
        provider: Carril sobre el que opera el store (default ``openalex``).
        legacy_provider: Carril con el que se etiqueta un store v1 al migrarlo
            a v2 (``workspace.json.source``; ADR 0053 D2.4).
    """

    def __init__(
        self,
        path: str | Path,
        provider: Provider | str = DEFAULT_PROVIDER,
        legacy_provider: Provider | str = DEFAULT_PROVIDER,
    ) -> None:
        self._path = Path(path)
        # Abrir (o crear) el backend en disco; propaga StoreLockedError si bloqueado
        self._backend: DuckDBBackend = DuckDBBackend(
            path=self._path, provider=provider, legacy_provider=legacy_provider
        )

    @property
    def provider(self) -> Provider:
        """Carril sobre el que opera este store (ADR 0053 D2.1)."""
        return self._backend.provider

    def persist(self, corpus: Corpus) -> None:
        """Persiste el corpus en la biblioteca viva (idempotente).

        Hace un merge del corpus entrante en el backend persistido.
        Idempotente: persistir el mismo corpus dos veces no duplica filas
        (el upsert por ``id`` garantiza la idempotencia, D1/D3).

        Args:
            corpus: El ``Corpus`` a persistir.
        """
        self._backend._upsert_table(corpus.to_arrow())

    def persist_replace(self, corpus: Corpus) -> None:
        """Reemplaza toda la tabla ``corpus`` con el contenido de ``corpus``.

        Equivale a TRUNCATE + INSERT: el estado en disco queda siendo
        exactamente el corpus dado, sin residuos de variantes previas.
        Preserva las tablas hermanas (``loop_state_log``,
        ``referenced_but_not_fetched``).

        Úsalo en la ruta de ingesta (seed, restore, chain, thesaurus) donde
        ya tienes el corpus completo y deduplcado en memoria.  Para el caso
        «acumular papers de una nueva fuente sin dedup cross-biblioteca»,
        sigue usando ``persist`` (upsert-concat D3).

        Args:
            corpus: El ``Corpus`` completo y final a persistir.
        """
        self._backend.overwrite_corpus(corpus.to_arrow())

    def transaction(self) -> AbstractContextManager[None]:
        """Transacción sobre el store: todo lo escrito adentro se confirma junto.

        Reentrante (ADR 0071): ``ingest`` y las escrituras del backend que abren
        su propia transacción se pliegan a esta.  Ante cualquier excepción,
        ROLLBACK de todo.
        """
        return self._backend._transaction()

    def ingest(self, corpus: Corpus) -> bool:
        """Merge + ``normalize_and_dedup`` + persistencia del lote, sin reescribir el carril.

        ADR 0071 (#451).  Mismo estado final del carril (y de las tablas
        laterales que dependen de él) que ``persist_replace(normalize_and_dedup(
        load().merge(corpus)))``, pero en una sola transacción y tocando solo lo
        necesario:

        1. Merge D3 del lote en SQL (``_merge_batch``) + sincronización de
           curación y equivalencias (``_after_write``), como el merge de hoy.
        2. Si el carril es un **punto fijo** de la pipeline (su huella coincide
           con la marca ``store_meta.ingest_fixpoint:<carril>`` que dejó la ingesta
           anterior), solo se normalizan las filas del lote y el dedup fuzzy
           compara las variantes nuevas contra las existentes
           (``remap_plan``); las filas viejas se reescriben solo si el dedup
           las remapea.  Si no (store nuevo, escrito por otro comando, otra
           versión), se normaliza y deduplica el carril entero — el camino de
           siempre — y queda marcado para la próxima.
        3. Reescribe las filas cambiadas conservando su ``_seq`` (el orden D3),
           vuelve a sincronizar y sella la marca.

        Returns:
            ``True`` si fue incremental; ``False`` si procesó el carril entero.
        """
        from bib2graph.constants import Col
        from bib2graph.preprocessors.dedup import remap_plan, remap_rows, variant_freq
        from bib2graph.preprocessors.pipeline import (
            INGEST_STAMP_KEY,
            THRESHOLD_AUTHORS,
            THRESHOLD_KEYWORDS,
            ingest_stamp,
            normalize_rows,
        )
        from bib2graph.schemas import validate_table

        backend = self._backend
        stamp_key = f"{INGEST_STAMP_KEY}:{backend.provider.value}"
        with backend._transaction():
            stamp = backend.meta_get(stamp_key)
            before = backend.ingest_fingerprint()
            incremental = stamp is not None and stamp == ingest_stamp(before)
            incoming = corpus.to_arrow()
            batch_ids: list[str] = []
            if len(incoming):
                incoming_ids = cast("list[str]", incoming.column(Col.ID).to_pylist())
                # Huella aditiva: se descuenta lo que el lote va a cambiar.
                changed = [backend.ingest_fingerprint(incoming_ids)]
                ids = backend._merge_batch(incoming)
                backend._after_write(ids)
                batch_ids = cast("list[str]", ids.to_pylist())
            else:
                changed = []
            touched = backend.lane_ids(batch_ids) if incremental else backend.lane_ids()

            rows = normalize_rows(backend.lane_rows(touched).to_pylist())
            rewrite: dict[str, dict[str, object]] = {str(r[Col.ID]): r for r in rows}
            extra_ids: list[str] = []
            for col, threshold in (
                (Col.AUTHORS_ID, THRESHOLD_AUTHORS),
                (Col.KEYWORDS_ID, THRESHOLD_KEYWORDS),
            ):
                base = backend.lane_variant_freq(col, touched) if incremental else {}
                touched_freq = variant_freq(rows, col)
                if not base and not touched_freq:
                    continue  # _deduplicate_col no hace nada sin variantes
                remap = remap_plan(touched_freq, base, threshold=threshold)
                if incremental:
                    extra = backend.lane_rows_to_remap(
                        col, sorted(remap), touched, unclean=True
                    )
                    for row in extra.to_pylist():
                        if str(row[Col.ID]) not in rewrite:
                            rewrite[str(row[Col.ID])] = row
                            extra_ids.append(str(row[Col.ID]))
                keys = list(rewrite)
                remapped = remap_rows(list(rewrite.values()), col, remap)
                rewrite = dict(zip(keys, remapped, strict=True))
                # Las filas del lote siguen siendo ``rows`` para la frecuencia
                # de la columna siguiente (las demás cuentan en ``base``).
                rows = [rewrite[str(r[Col.ID])] for r in rows]

            if extra_ids:
                # Filas viejas que el dedup remapea: el merge no tocó sus
                # columnas de la huella, así que su huella "antes" es la actual.
                changed.append(backend.ingest_fingerprint(extra_ids))
            if rewrite:
                table = pa.Table.from_pylist(list(rewrite.values()), schema=_SEQ_SCHEMA)
                validate_table(table.drop_columns(["_seq"]))
                backend.rewrite_lane_rows(table)
            backend._after_write(backend.lane_ids())
            if incremental:
                after = backend.ingest_fingerprint([*batch_ids, *extra_ids])
                fingerprint = tuple(
                    b - sum(c[i] for c in changed) + a
                    for i, (b, a) in enumerate(zip(before, after, strict=True))
                )
            else:
                fingerprint = backend.ingest_fingerprint()
            backend.meta_set(stamp_key, ingest_stamp(fingerprint))
        return incremental

    def register_external_ids(
        self, corpus: Corpus, engine: Provider | None = None
    ) -> int:
        """Registra en ``external_ids`` el ``source_id`` de cada fila (ADR 0053 Corte 2).

        Registra ``(id, engine, source_id)`` de cada fila con ``source_id`` no
        nulo vía ``backend.add_external_ids_bulk``.  ``engine`` es el **carril**
        del store (ADR 0053 D2, Corte 3a): el backend atado al carril es quien
        sabe a qué proveedor pertenece cada ``source_id``.  Las filas sin
        ``source_id`` (p. ej. ``seed --from-bib`` sin ``--resolve``) no se
        registran.

        Bulk (una sentencia) y deja la tabla sin huérfanos **del carril**
        (``paper_id`` que ya no está en el carril).  Idempotente por la PK
        ``(paper_id, engine)``.
        Llamarlo al FINAL de la ingesta: si falla antes, la próxima ingesta
        rellena (es idempotente).  ``external_ids`` es una
        tabla lateral: no entra en ``corpus_hash`` (D4 de ADR 0042).

        Args:
            corpus: Corpus YA persistido (obligatorio: la limpieza de huérfanos
                usa la tabla ``corpus``) del que leer ``id`` y ``source_id``.
            engine: Opcional; si se pasa debe coincidir con el carril del store
                (compat con llamadores del Corte 2).  Por defecto, el carril.

        Returns:
            Cantidad de filas registradas.

        Raises:
            ProviderMismatchError: Si ``engine`` no es el carril del store.
        """
        import pyarrow as pa
        import pyarrow.compute as pc

        from bib2graph.backends.base import ProviderMismatchError

        lane = self._backend.provider
        if engine is not None and Provider(engine) != lane:
            raise ProviderMismatchError(
                f"register_external_ids: engine={Provider(engine).value!r} no es el "
                f"carril del store ({lane.value!r}); abre el store en ese carril "
                "(ADR 0053 D2)."
            )

        table = corpus.to_arrow()
        mask = pc.is_valid(table.column(Col.SOURCE_ID))
        valid = table.filter(mask)
        n = len(valid)
        ext = pa.table(
            {
                "paper_id": valid.column(Col.ID).cast(pa.string()),
                "engine": pa.array([lane.value] * n, type=pa.string()),
                "id": valid.column(Col.SOURCE_ID).cast(pa.string()),
            }
        )
        # Una sola sentencia + limpieza de huérfanos (ver add_external_ids_bulk).
        self._backend.add_external_ids_bulk(ext)
        return n

    def load(self) -> Corpus:
        """Carga el corpus acumulado desde la biblioteca viva.

        Devuelve un ``Corpus`` respaldado por el ``DuckDBBackend`` del
        archivo; las operaciones subsecuentes (``accept``, ``reject``,
        ``merge``) mutarán el archivo en disco.

        Ref #126: reconstruye ``manifest.filters`` desde ``filter_log`` para que
        los pasos PRISMA persistan entre sesiones.
        Ref #141: reconstruye ``manifest.enrichers`` desde ``enricher_log`` para
        que los ``EnricherRef`` persistan entre sesiones.
        QA 0.14.0 (hallazgo #1, ADR 0050 D1): reconstruye ``manifest.equations``
        desde la tabla lateral ``equations`` para que los ``EquationRef``
        persistan entre sesiones (antes se perdían: la tabla lateral se
        poblaba en ``seed``, pero ``load()`` nunca la leía de vuelta hacia el
        manifest, así que un ``snapshot create`` posterior sellaba
        ``equations: []`` pese a haber ecuaciones registradas).

        Returns:
            El ``Corpus`` acumulado en el store.
        """
        import json

        import pyarrow as pa

        from bib2graph.corpus import EnricherRef, EquationRef, FilterStep

        table = self._backend.to_arrow()
        if len(table) == 0:
            table = pa.table(
                {f.name: pa.array([], type=f.type) for f in CORPUS_SCHEMA},
                schema=CORPUS_SCHEMA,
            )
        corpus = Corpus.from_arrow(table, backend=self._backend)

        raw_steps = self._backend.load_filter_steps()
        if raw_steps:
            filter_steps = [
                FilterStep(
                    name=str(s["name"]),
                    criteria=str(s["criteria"]),
                    count_before=int(str(s["count_before"])),
                    count_after=int(str(s["count_after"])),
                )
                for s in raw_steps
            ]
            new_manifest = corpus.manifest.model_copy(update={"filters": filter_steps})
            corpus = corpus.with_manifest(new_manifest)

        raw_refs = self._backend.load_enricher_refs()
        if raw_refs:
            enricher_refs = [
                EnricherRef(
                    name=str(r["name"]),
                    params={str(k): str(v) for k, v in r["params"].items()},
                )
                for r in raw_refs
            ]
            new_manifest = corpus.manifest.model_copy(
                update={"enrichers": enricher_refs}
            )
            corpus = corpus.with_manifest(new_manifest)

        # QA 0.14.0 (hallazgo #1, ADR 0050 D1): reconstruye manifest.equations
        # desde la tabla lateral ``equations``. La tabla se crea con
        # ``CREATE TABLE IF NOT EXISTS`` en todo DuckDBBackend (incluidos
        # stores viejos pre-D1): ``load_equations()`` nunca lanza por tabla
        # ausente, simplemente devuelve ``[]`` cuando no hay ecuaciones
        # registradas — retrocompat sin excepciones.
        raw_equations = self._backend.load_equations()
        if raw_equations:
            equation_refs = []
            for eq in raw_equations:
                eq_params = dict(json.loads(str(eq["params_json"] or "{}")))
                # ``query`` es histórico: la query EJECUTADA (traducida), no la
                # cruda (ver docstring de EquationRef). ``params["executed_query"]``
                # la conserva; si falta (ecuación persistida sin ese campo), el
                # mejor fallback disponible es ``raw_query``.
                executed_query = eq_params.get("executed_query")
                translation_report = eq_params.get("translation_report") or []
                equation_refs.append(
                    EquationRef(
                        equation_id=str(eq["equation_id"]),
                        query=str(executed_query)
                        if executed_query is not None
                        else str(eq["raw_query"]),
                        translation_report=[str(x) for x in translation_report],
                        engine=str(eq["engine"])
                        if eq.get("engine") is not None
                        else None,
                        params=eq_params,
                        created_at=str(eq["created_at"])
                        if eq.get("created_at") is not None
                        else None,
                        label=str(eq["label"]) if eq.get("label") else None,
                    )
                )
            new_manifest = corpus.manifest.model_copy(
                update={"equations": equation_refs}
            )
            corpus = corpus.with_manifest(new_manifest)

        return corpus

    def close(self) -> None:
        """Cierra la conexión DuckDB y libera el lock de archivo.

        Delega en ``DuckDBBackend.close()``.  Idempotente: llamarlo varias
        veces no lanza error.  Debe llamarse explícitamente en comandos que
        abren el store y terminan (``run_seed_from_bib``, ``run_seed``, etc.)
        para garantizar que el lock se libera antes de la siguiente apertura
        en el mismo proceso, especialmente en Linux donde DuckDB no libera
        el lock al hacer GC del objeto.
        """
        self._backend.close()

    @property
    def backend(self) -> DuckDBBackend:
        """Acceso directo al ``DuckDBBackend`` subyacente.

        Permite usar extensiones propias como ``loop_state()``,
        ``set_loop_state()`` y ``query(sql)``.

        Returns:
            El ``DuckDBBackend`` de esta biblioteca viva.
        """
        return self._backend
