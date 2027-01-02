# 0069 — Curación rica: etiquetas, filtro por tópico, apply en lote y snapshot sin pisar

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2026-12-31
- **Decidido por:** el **PO** abrió [#440](https://github.com/complexluise/bib2graph/issues/440) con
  el DoD (etiquetas/capas, filtro por tópico, dump con abstract y `cited_by_count`, apply en lote con
  progreso, `snapshot create --label` sin pisar). La forma concreta (tabla lateral, semántica de
  reemplazo de la columna `tags`, nombres de flags y de carpetas) es **síntesis de la IA**; va en
  `registro-ia.md` (0069.x) para que el PO la valide.
- **Milestone:** 0.18.0. Aditivo: envelope `schema="1"`, exit codes y FSM intactos; `store_meta.schema_version`
  sigue en `"4"`.
- **Relacionada con:** [0055](0055-equivalencias-papers-sin-doi-entre-carriles.md) y
  [0058](0058-cache-mapeo-parcial-refs-doi.md) (tablas laterales sin bump de `schema_version`),
  [0061](0061-compatibilidad-duckdb-1x-2x.md) (stores legibles por DuckDB 1.x),
  [0056](0056-build-excluye-rechazados-scope-active.md) (sello de scope y staleness),
  [0059](0059-snapshot-de-workspace-estado-y-fusion-v4.md) (snapshot de workspace),
  [0044](0044-precedencia-inclusion-manual-en-curate.md) (`filter` no toca `accepted`).

## Contexto

El inventario de uso real (local; hallazgos G4-5, G1-7, G2-17, G4-11, G4-9, G4-3) mostró que la
curación binaria `accepted`/`rejected` no alcanza y que los investigadores la completan fuera de
bib2graph:

- **Capas** (G4-5): salario mínimo mantiene `capas.csv` (`id, capa, ronda`: `nucleo`, `contraste`…) y
  prefijos `[NUCLEO]` en el título; luego filtra a mano antes de construir redes.
- **Matriz propia** (G1-7): columnas de posicionamiento y notas en una planilla; re-dumpear el CSV de
  curación las borraba.
- **Ruido por disciplina** (G2-17): 47 % del corpus de un subfield ajeno; OpenAlex trae
  `primary_topic` pero bib2graph dejaba `research_areas` vacío, así que `--type` no servía.
- **Apply lento** (G4-11): 612 filas, 2–3 min sin salida. Medido: ~36 s por el UPSERT fila a fila de
  `apply_curation` (cada fila un `INSERT … ON CONFLICT` con UDFs).
- **Snapshot que pisa** (G4-9): `snapshot create` escribía siempre en `snapshots/`.
- **Dump pobre** (G4-3): sin abstract y con `cited_by_count` vacío.

## Decisión

### D1 — Etiquetas en la tabla lateral `paper_tags`

```
paper_tags(id VARCHAR NOT NULL, tag VARCHAR NOT NULL, tagged_by VARCHAR, tagged_at VARCHAR,
           PRIMARY KEY (id, tag))
```

- Ortogonales a la decisión: un paper puede tener varias o ninguna; etiquetar no cambia
  `curation_status` ni transiciona la FSM.
- **Del paper (`id`), no del carril:** sin columna `provider`.
- Normalización (`bib2graph/tags.py`, núcleo puro): `strip` + minúsculas; vacía, con `|` o con salto
  de línea → error.
- **Sin migración:** `CREATE TABLE IF NOT EXISTS` al abrir, como `paper_equivalences`/`ref_doi_cache`.
  No sube `schema_version`: una bib2graph anterior ignora la tabla y DuckDB 1.x lee el archivo (solo
  tipos `VARCHAR`, ADR 0061). A diferencia de esas dos, **no es derivada** (es juicio del
  investigador): viaja en el snapshot (D5).
- Superficie: `curate tag --tag X [--remove] [--ids …] [SELECTOR]` (mismo direccionamiento que
  `curate accept`: unión de ids y selector). `curate dump` escribe la columna `tags`
  (`nucleo | contraste`); `curate apply` con columna `tags` deja las etiquetas de cada id **exactamente**
  como dice su celda (vacía = sin etiquetas); sin la columna no las toca.

### D2 — Tópico OpenAlex en `research_areas` + `--exclude-type`

- La fuente OpenAlex pide `primary_topic` y llena `research_areas` con
  `[tópico, subfield, field, domain]` (nombres, sin repetidos). No cambia `CORPUS_SCHEMA`: la columna ya
  existía (S2/DOAJ la usaban). Los corpus ya sembrados no se rellenan solos: se completan al volver a
  ingerir esos works (el upsert une listas).
- `curate filter|accept|reject|tag` ganan **`--exclude-type`** (repetible, criterio PRISMA `type not_in`).
  `--type` (incluir) ya existía sobre la misma columna. `--exclude-type` **conserva** los papers sin
  tópico; `--type` los rechaza (semántica previa de `in`).

### D3 — `curate dump` más rico y columnas del usuario preservadas

- Columnas nuevas: `topics` (= `research_areas`), `tags`, `abstract` (al final, es largo).
  `cited_by_count`/`references_count` = largo de `cited_by_id`/`references_id` (la misma medida que
  `--min-citations`; vacío si no hay datos).
- Re-dumpear sobre un CSV existente **conserva por id** la `note` y toda columna que no sea de
  `CSV_COLUMNS` (se agregan al final). `decision` y `tags` salen del store.

### D4 — `curate apply` en lote con progreso

- `DuckDBBackend.apply_curation` escribe las filas tocadas con **un** `UPDATE … FROM` set-based
  (`_BULK_UPDATE_EXISTING_SQL`, la misma semántica de merge D3 que el upsert: las filas ya existen, el
  `ON CONFLICT` caía siempre en el `DO UPDATE`) dentro de **una** transacción junto con la
  sincronización entre carriles. 612 decisiones: ~36 s → ~1,7 s. Beneficia también a
  `accept`/`reject`/`filter`.
- `run_curate_from_csv(progress=callable)` emite un mensaje por fase; el CLI los manda a **stderr solo
  en modo humano** (el stdout `--json` queda limpio).

### D5 — `snapshot create` nunca pisa

- Sin `--out-dir`: `snapshots/<AAAAMMDD-HHMMSS>-<hash8>/` (instante inyectado por el CLI, R2); un
  nombre automático ocupado suma `-2`, `-3`… **`--label NOMBRE`** usa `snapshots/NOMBRE/`; si ya tiene
  `corpus.parquet`, `DataError` exit 2. Label válido: `[A-Za-z0-9][A-Za-z0-9._-]{0,99}`, sin `..`.
- `--out-dir` sin `--label` sigue siendo la carpeta exacta (pedido explícito); con `--label`, es la base.
- Es coherente con lo que ya leían `Workspace.list_snapshots` y `read` (subcarpetas de `snapshots/`).
- Si hay etiquetas, se escriben en **`tags.parquet`** junto a `corpus.parquet`; `snapshot restore` lo
  lee si existe (suma etiquetas, no borra) y devuelve `data.tags_restored`. `data` de `create` suma
  `label` y `tags_count`.

### D6 — Filtros `--tag` mínimos

- **`build --tag X`** (repetible = OR): recorta el corpus **después** del `--scope` (intersección). Sella
  `networks/.tags` (sin `--tag` lo borra) y la staleness de `status` aplica el mismo recorte. `data.tags`.
- **`read list --tag X`** y `data.papers[].tags` siempre presente.
- **`export --tag X`** para `arrow`/`bibtex`; con `graphml`/`csv` se ignora con warning (como `--scope`).

## Consecuencias

- Las capas de salario mínimo (`capas.csv`) se cargan con `curate tag` o con la columna `tags` del dump,
  y `build --tag nucleo` reemplaza el filtrado a mano.
- El filtro por subfield requiere works traídos con esta versión (o re-ingeridos).
- Un snapshot sin `--out-dir` ya no queda en `snapshots/corpus.parquet`: quien lo leía de ahí debe usar
  la carpeta que devuelve `data.snapshot_dir`.
- `curate dump` pasa de 16 a 19 columnas (aditivo; `apply` sigue exigiendo solo `id`/`decision`).

## Alternativas rechazadas

- **Columna `tags VARCHAR[]` en `corpus`** con migración v4→v5: entraría en el `corpus_hash` (una
  etiqueta volvería *stale* las redes sin cambiar nada bibliográfico), obligaría a decidir el merge
  entre carriles y rompería la lectura con bib2graph anteriores. La tabla lateral es más segura.
- **Etiquetas como `curation_status` nuevos:** mezclan decisión PRISMA con organización y romperían a
  los consumidores que esperan `{candidate, accepted, rejected}` (ADR 0050).
- **Flags `--exclude-subfield`/`--exclude-topic` separados:** `research_areas` ya trae todos los niveles;
  un solo `--exclude-type` simétrico a `--type` alcanza.
- **Progreso por fila:** con el UPDATE set-based ya no hay bucle por fila que reportar.
