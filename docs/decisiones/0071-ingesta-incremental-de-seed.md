# 0071 — Ingesta incremental de `seed`: sembrar sin reescribir el carril

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2027-01-01
- **Decidido por:** IA (coder), a partir del DoD de #451; pendiente de validación del PO.
- **Milestone:** 0.18.0.
- **Preserva:** [0031](0031-preprocesamiento-automatico-en-ingesta.md) (normalize + dedup de
  autores/keywords sobre la biblioteca completa), [0026](0026-dedup-fuzzy-determinista.md) (dedup
  fuzzy determinista), [0024](0024-orden-d3-columna-secuencia-duckdb.md) (orden D3 por `_seq`),
  [0055](0055-equivalencias-papers-sin-doi-entre-carriles.md) (equivalencias y sincronización de la
  curación entre carriles), [0061](0061-compatibilidad-duckdb-1x-2x.md) (DuckDB 1.x/2.x).
- **Origen:** [#451](https://github.com/complexluise/bib2graph/issues/451); hallazgo G3-4 del
  inventario (una investigación real de ~16 k papers: de 30 s a 30 min por `seed`).

## Contexto

Cada `seed` (ecuación, `--spec`, `--from-bib`, `--from-list`) hacía, sobre el carril entero:
`store.load()` (todo el carril a Arrow) → `merge` del lote en disco → `normalize_and_dedup` (una
pasada Python por fila y el dedup fuzzy de autores y keywords, que compara **todas las variantes
contra todas**, O(V²) en Python) → `persist_replace` (DELETE del carril + INSERT de todo) →
`register_external_ids` de todas las filas. El costo crecía con el store, no con el lote: el
benchmark de #447 medía 5,2 s/seed con 15 000 papers contra 2,0 s con 500 (y en el store real, con
decenas de miles de autores distintos, el O(V²) en Python dominaba: 30 min). Además no era atómico:
el merge se confirmaba en disco antes del dedup.

El dedup de ADR 0031 es **global** a propósito (un autor nuevo puede unir dos clusters viejos y
cambiar su canónico, que es el más frecuente del carril), así que no alcanza con deduplicar el lote.

## Decisión

- **D1 — `DuckDBStore.ingest(corpus) -> bool`** reemplaza la ruta de `seed` (las cuatro formas
  comparten `_ingest_seed`). Da **el mismo estado final** que
  `persist_replace(normalize_and_dedup(load().merge(corpus)))`:
  1. merge D3 del lote en SQL (`DuckDBBackend._merge_batch`, el mismo SQL y las mismas UDFs que
     `_upsert_table`) + `_after_write` de los ids del lote, como el merge de siempre;
  2. `normalize_rows` (= `normalize_row` + `normalize_doi`, lo que `normalize_and_dedup` le hace a
     cada fila) **solo sobre las filas del lote**;
  3. dedup fuzzy incremental (`preprocessors.dedup.remap_plan`): las variantes de las demás filas
     entran como frecuencias (SQL) y solo se comparan **las variantes nuevas contra todas**; las
     filas viejas que el remapeo cambia se leen con `list_has_any` y se reescriben;
  4. reescritura de las filas cambiadas conservando su `_seq` (DELETE + INSERT de esas filas) y
     `_after_write` de todo el carril (como `overwrite_corpus`).
- **D2 — Premisa verificada: el carril es un punto fijo.** Lo anterior solo es exacto si las filas
  que no trae el lote ya son la salida de la pipeline (entonces normalizarlas no las cambia y sus
  variantes no se parecen entre sí: no hay aristas viejo-viejo en el grafo de similitud). Se
  verifica, no se supone: cada ingesta sella en `store_meta["ingest_fixpoint:<carril>"]` una
  **huella** del carril junto con la versión de bib2graph, de rapidfuzz, los umbrales e
  `INGEST_PIPELINE_VERSION`. La huella es `(nº de filas, Σ MD5 por fila)` del JSON de `id` + las
  columnas que la pipeline reescribe (`doi`, textos libres, `*_raw`, `authors_id`, `keywords_id`,
  `language`), con las listas ordenadas. Es **aditiva**: tras una ingesta incremental se deriva
  restando y sumando las filas tocadas, sin recorrer el carril otra vez. Si la huella del carril no
  coincide con la marca (store nuevo o legacy, otro comando reescribió el carril —`chain`,
  `hydrate`, `build --thesaurus`, `restore`, un `UPDATE` a mano—, otra versión o DuckDB distinto),
  la ingesta **procesa el carril entero** por el mismo código (lote = todo el carril, sin base) y lo
  deja sellado: la próxima ya es incremental. La curación no invalida la marca (no toca esas
  columnas; el reordenamiento de listas del merge D3 se neutraliza con `list_sort`).
- **D3 — Atómico.** `DuckDBStore.transaction()` (reentrante: `_transaction` no anida en DuckDB, la
  externa confirma) envuelve merge, dedup, reescritura, marca, la transición del lazo y
  `external_ids`. Un fallo en cualquier punto no deja nada (antes el merge quedaba confirmado).
- **D4 — `external_ids` en SQL.** `DuckDBBackend.sync_lane_external_ids()` deja la tabla igual que
  `register_external_ids` sobre el carril completo (inserta o corrige `(id, carril, source_id)` y
  borra huérfanos del carril), sin pasar las filas por Python.
- **D5 — Dedup en C++ con la misma decisión.** `rapidfuzz.process.extract` (C++) preselecciona
  candidatos con un punto de margen bajo el umbral y cada par se confirma con la misma llamada que
  `_build_clusters` (`token_sort_ratio(menor, mayor) >= umbral*100`). La partición y el canónico son
  los mismos; también en el camino completo, que ahora no es O(V²) en Python.

## Verificación

- `tests/unit/test_seed_incremental_451.py`: la misma secuencia de lotes (duplicados por DOI dentro
  del lote y contra el store, `tt:`, `is_seed` OR, provenance, curación previa, segundo carril con
  equivalencia y curación sincronizada, autor que une dos clusters y cambia su canónico, escritura
  ajena) sembrada por el camino viejo (copia textual) y por el nuevo deja **idénticos** el carril
  (filas, orden y `corpus_hash`) y `paper_equivalences`, `external_ids`, `loop_state_log`,
  `ref_doi_cache`, `paper_tags`, `referenced_but_not_fetched` y `store_meta`; `remap_plan` contra el
  dedup completo en datos aleatorios; atomicidad (fallo tras la reescritura y en la transición del
  lazo); caída al camino completo ante un `UPDATE` ajeno; el modo incremental no lee el carril.
  Corre en DuckDB 1.x y 2.x (job `test-duckdb1`).
- Benchmark `tests/unit/test_bench_seed_sucesivos.py` (20 seeds de 200 papers, misma máquina):

  | Store inicial | Antes (media s/seed) | Después (media s/seed) |
  |---|---|---|
  | 500 papers | 1,96 | 0,66 |
  | 15 000 papers | 5,19 | 1,10 |
  | Razón grande/chico | 2,7× | 1,7× |

  El resto proporcional al store es SQL (huella, frecuencias) y el checkpoint de DuckDB al cerrar.

## Consecuencias

- Lo que queda proporcional al carril en el modo incremental es SQL, no Python: la huella (un
  recorrido), las frecuencias de variantes (`UNNEST` + `GROUP BY`) y la lista de ids para
  `_after_write`. Con más de un carril, `_rebuild_equivalences` sigue recalculando
  `paper_equivalences` entera (ADR 0055 D4) en cada escritura, igual que antes.
- El cierre del archivo (checkpoint de DuckDB) sigue costando una fracción fija por seed.
- **Fuera de alcance (pendiente):** `chain` (incluido `--materialize`), `hydrate`, `restore` y
  `build --thesaurus` siguen con `persist_replace` del carril completo. `chain` además recorre el
  carril entero en la pasada refs→DOI; pasarlo por `ingest` requiere una pasada refs→DOI
  incremental y queda para otro issue. Consecuencia práctica: la primera `seed` después de uno de
  esos comandos procesa el carril completo una vez (ahora con el dedup en C++) y las siguientes
  vuelven a ser incrementales.
- `_seq` ya no se renumera desde 1 en cada seed; el orden relativo (D3) es el mismo y ningún
  consumidor depende de los valores absolutos.
- Sin cambio de schema ni de `schema_version`: la marca vive en `store_meta` (aditiva, legible por
  versiones anteriores, que la ignoran). Una versión anterior que escriba el carril la invalida por
  huella.
- Superficie pública (`docs/API.md` §4.1): `DuckDBStore.ingest` y `DuckDBStore.transaction`
  (aditivos); `persist_replace` no cambia.
