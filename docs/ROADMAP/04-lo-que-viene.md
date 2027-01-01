> ← Volver al [índice del ROADMAP](README.md)

# LO QUE VIENE (Hitos 7–9 HECHOS; 10 y 11 reevaluados)

> **Estado (2026-06-17):** los **Hitos 7, 8 y 9 están COMPLETOS ✅** (dedup fuzzy, `Enricher`
> de co-citación end-to-end, `NetworkSpec` YAML). Los Hitos 10 y 11 **dejaron de ser trabajo por
> venir:** el **10 (viz)** se **absorbe en la epic GUI #34** (la GUI es la capa de lectura visual) y el
> **11 (Zotero/Neo4j)** quedó **DESCARTADO** (decisión del PO, reabrible solo si aparece demanda real).

> **Tras la remediación R1–R5.** Estos hitos son los opcionales/de cierre hacia v1.0, ya
> reconciliados con el modelo nuevo (sin IA generativa, scent bibliométrico, FSM cíclico).

> **Actualización (2027-01-01):** 0.18.0 está publicada (ver el
> [índice del ROADMAP §Estado actual](README.md#estado-actual-2027-01-01-0180-publicada)). Lo que
> queda abierto después de ese corte está en
> [§Después de 0.18.0](#después-de-0180-backlog-abierto-al-2027-01-01), al final de este documento.

## Hito 7 — Deduplicación fuzzy (`rapidfuzz`; automática en la ingesta desde #88) — **COMPLETO ✅**

> **Hito 7 COMPLETO ✅ (2026-06-16, ADR [0026](../decisiones/0026-dedup-fuzzy-determinista.md)):**
> `deduplicate_authors`/`deduplicate_keywords` con **`rapidfuzz`** (determinista), **autores +
> keywords** (instituciones **diferidas** — `institutions_id` no está normalizada
> determinísticamente hoy). **Función de librería, sin subcomando CLI** (decisión del PO). `splink`
> (probabilístico/pesado) **diferido a post-V1**.
>
> **Enmienda #88 (2026-06-18, ADR [0031](../decisiones/0031-preprocesamiento-automatico-en-ingesta.md)):**
> el dedup deja de ser "función de librería sin CLI" y pasa a ejecutarse **automáticamente en la
> ingesta** (`seed`/`seed_from_bib`/`chain`/`restore`, sobre el corpus completo mergeado ⇒
> cross-biblioteca, helper `cli/_ingest.py::normalize_and_dedup`). **`rapidfuzz` pasa al núcleo** y
> **el extra `[dedup]` se elimina** (el import ya no es perezoso). El thesaurus es el único paso
> explícito del preproc (`b2g thesaurus`, 18° subcomando). El **algoritmo** de abajo no cambia.

**Alcance**

- `deduplicate_authors(corpus, *, threshold=0.92)` / `deduplicate_keywords(corpus, *,
  threshold=0.90)` (lo fuzzy; el determinístico ya está en el `Preprocessor` del Hito 5; API.md §11).
  Operan sobre `_id` (no `_raw`), después de normalize → thesaurus.

**Historias:** refina **C1** (autores limpios de duplicados aproximados; instituciones diferidas) y
**C2** (keywords fuera del thesaurus).

**Criterios de aceptación (DoD)**

- **✅** Combina variantes por similitud por encima de un `threshold` **por-campo** configurable;
  **determinista** (`token_sort_ratio` + Union-Find + canónico más-frecuente/desempate-id) e
  idempotente.
- **✅ (en el corte 0026; SUPERADO por #88/ADR 0031):** importación **perezosa** del extra
  `[dedup]` (= `rapidfuzz`). Desde #88 **`rapidfuzz` está en el núcleo** y el extra `[dedup]` se
  eliminó (el dedup es automático en la ingesta): ya no hay import perezoso ni `uv sync --extra dedup`.

**Tests (TDD — los justos)**

- Mapeo de un par de nombres/keywords casi-iguales por encima/por debajo del umbral.
- ~~Que sin el extra instalado el error sea explícito~~ **(obsoleto desde #88: `rapidfuzz` es núcleo,
  no hay extra que pueda faltar).**

**Se vuelve posible:** redes de autor/keyword limpias de duplicados aproximados.

---

## Hito 8 — `Enricher` opt-in: resolución de refs + co-citación (núcleo OpenAlex)

> **Partición (ADR [0025](../decisiones/0025-enricher-cocitacion-openalex.md), 2026-06-16) — Hito 8
> COMPLETO ✅:** el hito se hizo en **2 ciclos**. **8a ✅:** costura `Enricher` + refs→DOI + subcomando
> `b2g enrich`. **8b ✅:** co-citación end-to-end (poblar `cited_by_id`), **solo seeds aceptadas + tope
> configurable** (`--max-citing`). El Enricher vive en el **núcleo sobre OpenAlex**, **no** en el extra `[s2]`: ese
> `[s2]` era residuo pre-giro (ADR [0007](../decisiones/0007-openalex-backbone.md): S2 ya no es
> estructural) y queda **reservado** para un futuro `SemanticScholarEnricher` de señal adicional.

**Alcance**

- `Enricher` (ya **no estructural**; ADR 0007/0025, API.md §3): **resolver `references_id` a DOI
  canónico** (T8, **8a ✅**) y el **segundo nivel de fetch** (citantes ≡ `cited_by_id` compartido) que
  habilita la **co-citación** completa (**8b ✅**). El 2º nivel **solo puebla `cited_by_id`**; los
  citantes NO se materializan como filas del corpus (eso es del `Forager` + curación; decisión A).
- **Batching-por-OR de `fetch_citing`** (seguimiento heredado de R5, encuadrado aquí por el arquitecto
  2026-06-16, **resuelto en 8b ✅**): R5 entregó **retry/backoff** pero **difirió** el batching. El
  **2º nivel de fetch de este hito** lo materializa: **`OpenAlexSource.fetch_citing_batch`** agrupa
  varios `cites:` en una query `cites:W1|W2|...` (lotes ≤50) con **presupuesto por semilla**, matando
  el N+1 de requests (mejora de performance, no de correctitud: el N+1 ya era resiliente al
  rate-limit). Ver registro-ia R5.3 y "Cleanup pre-v0.3" C-seguimientos.
- **Forward chaining del `Forager` batcheado (#21) · ✅ HECHO (2026-06-16):** el forward del
  **`Forager`** (`b2g chain`/`b2g monitor`) también dejó de hacer N+1 — **reusa
  `fetch_citing_batch`** (mismo primitivo del 8b), suma **cap por semilla**
  `max_citing_per_paper`/**`--max-citing`** (default 50) y **preview sin red** (estima nº de semillas
  a forrajear). **Scope = `is_seed=True`** (todas las semillas, **sin** filtrar `curation_status`): el
  chaining precede a la curación; la restricción a `accepted` es del **Enricher** (8b), no del Forager
  (ADR [0020](../decisiones/0020-metodo-forrajeo-scent-filtros-reject.md) AS-BUILT #21; API.md §5).
  Gate verde, **422 tests**.

**Historias:** completa **D1** para la red de **co-citación** end-to-end (la más cara) y la
interoperabilidad de referencias cross-source (OpenAlex ↔ `.bib`).

**Criterios de aceptación (DoD)**

- **8a ✅** `enrich` es **idempotente** (reemplaza el `EnricherRef` por nombre, no duplica) y no pierde
  papers ante rate limit/reintentos. Subcomando `b2g enrich` propio; **NO** transiciona el `CycleState`
  (ortogonal al lazo, decisión C). `build` sigue puro/sin red.
- **8a ✅** Resuelve `references_id` → `references_doi` **batcheando por OR** (lotes ≤100,
  `openalex_id:W1|W2|...`, `select=id,doi`).
- **8b ✅** El 2º nivel habilita `CoCitationProjector` completo poblando `cited_by_id` (el projector
  **no cambia**: cuenta `cited_by_id` compartido = citantes compartidos; decisión F). Solo seeds
  aceptadas + tope configurable (`max_citing_per_paper` / `--max-citing`). `Networks.quick` devuelve
  **4 o 5 redes** según haya `cited_by_id` (incluye co-citación si está poblado; la omite graceful si
  no).
- **8b ✅** **`fetch_citing_batch` batchea por OR** (`cites:W1|W2|...`, lotes ≤50) con presupuesto
  por semilla: el N+1 de R5 deja de hacer una request por paper, sin starvation entre semillas
  (mejora de performance; el retry/backoff de R5 se conserva).
- Config/keys **inyectadas**, sin ramas muertas. **Sin red en CI** (mock). Núcleo sin importar
  `duckdb`; sin red al importar.

**Tests (TDD — los justos)**

- Resolución refs→DOI sobre respuesta mockeada; idempotencia del `enrich`.
- Que el 2º nivel pueble lo que la co-citación necesita (sobre datos mock).
- *No testear* el rate limiter en tiempo real; sí la política de reintento con un cliente mock.

**Se vuelve posible:** la red de **co-citación** end-to-end y la interoperabilidad de referencias
cross-source.

---

## Hito 9 — Capa declarativa: `NetworkSpec` (v0.2) — **COMPLETO ✅**

> **Hito 9 COMPLETO ✅ (2026-06-17):** `NetworkSpec` gana **carga declarativa desde YAML** vía
> **`load_specs(path)`** (`networks/spec.py`, re-exportada desde `bib2graph.networks`; esquema raíz
> `networks:` = lista, cada entrada validada con `NetworkSpec(**entry)`, errores accionables citando
> archivo + `red #<idx>` + campo). Suma el campo **`resolution: float = 1.0`** (resolución de Louvain,
> propagada por `_build_artifact` a `best_partition(..., resolution=...)`; ignorada en `label_prop`/
> `greedy_modularity`; **fuera del `corpus_hash`** → seed de Louvain intacto, R2) y
> **`extra="forbid"`** (campo desconocido → error). Nuevo **16° subcomando `b2g networks --spec
> <yaml>`** (escribe artefactos con el helper compartido `_write_artifacts`; mismo envelope que
> `build`; **NO** transiciona el `CycleState` ni sella `.corpus_hash`). `pyyaml` promovido al núcleo
> (import perezoso). Gate verde, **516 tests**. Ver API.md §10 + §convenciones CLI.

**Alcance**

- `NetworkSpec` como `BaseModel` con loader YAML (API.md §10); `b2g networks --spec redes.yaml
  --json`.
- **Parámetros por algoritmo de clustering** — entre ellos `resolution` de Louvain (diferido de
  **R2**, ADR 0017 punto 4): el `random_state` ya es seeded desde R2; aquí se expone `resolution`
  (y demás params) vía la spec declarativa.

**Historias:** profundiza **E1/E2** (pipelines reproducibles versionados en git: un YAML describe
qué se calcula). Abre la puerta a un GUI (editor de `NetworkSpec`).

**Criterios de aceptación (DoD)**

- **✅** Un `redes.yaml` válido carga y valida; uno inválido falla con error accionable.
- **✅** `Networks.build(corpus, spec)` desde YAML es **equivalente** a la spec correspondiente de
  `Networks.quick` (nodos + aristas + comunidades).

**Tests (TDD — los justos)**

- **✅** Carga/validación de un YAML válido y uno inválido (2 casos).
- **✅** Equivalencia `build(spec)` ≡ la spec de `quick` para una red.

**Se vuelve posible:** pipelines reproducibles versionados en git. Abre la puerta a un GUI.

---

## Hito 10 — Visualización (extra `[viz]`) — **REEVALUADO: DIFERIDO (absorbido por la epic GUI #34)**

> **Reevaluación 2026-06-17 (architect, encuadre pre-GUI):** este hito —figuras estáticas
> `matplotlib`/`seaborn` por red— **se difiere y se absorbe en la epic GUI
> [#34](https://github.com/complexluise/bib2graph/issues/34)**. Razón: la GUI es **exactamente**
> la capa de lectura visual de la estructura intelectual (historia D), y su MVP es **read-only
> visualizar** (Nota 10/T-MVP). Construir ahora figuras estáticas separadas sería trabajo
> tirado o duplicado cuando llegue la SPA. **No es "terreno pre-GUI".** La **capa de export
> visual** que sí es separable (layout determinista, atributos de nodo para herramientas
> externas) **ya existe**: `networks/decorate.py` (#25 ✅, `label`/`year`/`is_seed`/`community`/
> `degree_centrality`) + `clusters.csv` (#31 ✅) hacen que el GraphML abra legible en
> Gephi/VOSviewer/Cytoscape **sin código**. Es decir, el "core/export" de viz pre-GUI **ya está
> cubierto**; lo que queda (render propio) es la GUI. **Verdadero alcance restante = render
> dentro de #34**, no un extra `[viz]` aparte.

**Alcance (original — diferido)**

- Figuras de redes/comunidades con `matplotlib`/`seaborn`, fuera del núcleo liviano.

**Historias:** apoyo visual a **D** (lectura de la estructura intelectual) — **cubierto por #34**.

**Criterios de aceptación (DoD)**

- Genera una figura por red sin romper el núcleo liviano; import **perezoso** de `[viz]`.

**Tests (TDD — los justos)**

- Que la función produzca un objeto figura / archivo (smoke test); **no** comparar píxeles.

---

## Hito 11 — Costuras externas de biblioteca/persistencia (Zotero/Neo4j) — **DESCARTADO (decisión del PO, 2026-06-17)**

> **Decisión del PO (2026-06-17):** **no se hace.** Ni `ZoteroStore` ni `Neo4jStore` son
> necesarios. La biblioteca viva propia (DuckDB) es el corazón de V1.0 (ADR 0009/0002) y la GUI
> se construye **sobre el workspace local**, no sobre integraciones externas. Se retira del
> ROADMAP; si en el futuro aparece demanda real (p.ej. round-trip con un Zotero existente), se
> reabrirá como un hito nuevo con su propio encuadre. No bloquea nada.

---

## Costuras futuras (NO planificadas — declaradas explícitamente)

Marcadas como no implementadas hasta que exista decisión de producto y código real (lección 5):

- `Source`: `RisSource`, `CsvSource`.
- `Enricher`: `CrossRefEnricher`, `ScopusEnricher`.
- Tool schemas JSON / servidor MCP → posterior, si la demanda lo justifica. El CLI ya cubre la
  frontera programática desde el Hito 6.

No se prometen ni se cablean clientes que no se usan.

## Backlog / ideas pendientes (sin hito ni DoD todavía)

- **Labels legibles en los nodos de las redes (#25) · ✅ HECHO (2026-06-16):** las redes salían con
  `id` crudo (`oa:…`, `I185261750`, un ORCID), ilegibles en Gephi/VOSviewer/Cytoscape (síntoma B3 de
  la [Nota 09](../Notas/09-sesion-qa-prueba-ecologia-valoraciones.md)). Se agregó la **capa frontera
  `decorate`** (`networks/decorate.py`: `decorate_graph`/`decorate`) entre los proyectores puros y el
  export/GUI, aplicada en `facade.py:_build_artifact`: inyecta `label` legible (mapeo por
  `NetworkKind`; paper → `"título (año)"` truncado a `LABEL_MAX_CHARS`=60) + atributos de nodo
  (`year`/`is_seed`/`curation_status`/`degree_centrality`/`community`). `Networks.quick`/`build`
  devuelven artefactos **decorados**; los proyectores **siguen puros** (ADR
  [0014](../decisiones/0014-proyeccion-redes-pesos-asortatividad.md) AS-BUILT #25). Reemplaza el
  workaround local `_label_for_kind` de `prueba/06_redes_y_grafos.py`. Ver API.md §7.1.
- **Tabla de clusters a CSV (#31) · ✅ HECHO (2026-06-17):** las redes salían con comunidades en el
  GraphML pero sin una vista tabular legible de **qué cae en cada cluster** (composición por comunidad).
  Se agregó la **función pura `cluster_table(table, artifact)`** (`networks/clusters.py`, re-exportada
  desde `networks/__init__.py`): una fila por comunidad con `cluster, size, seed_count, candidate_count,
  accepted_count, year_min, year_max, year_mean, top_authors, top_keywords`. **Solo redes de paper**
  (coupling/cocitación; redes de autor/keyword/institución → `[]`, no crash). Cruza nodo→fila por
  **`Col.ID`** (lección B6 de la [Nota 09](../Notas/09-sesion-qa-prueba-ecologia-valoraciones.md), no
  `openalex_id`); `top_authors` de `authors_raw`, `top_keywords` de `keywords_id`. **Determinista**
  (desempate `(-freq, nombre alfabético)`, reproducible cross-`PYTHONHASHSEED` y entre métodos de
  clustering; ADR [0017](../decisiones/0017-reproducibilidad-historia-snapshot.md)). **`b2g build`**
  escribe `<networks_dir>/<kind>/clusters.csv` (listas con separador `|`) cuando la red tiene
  comunidades, y el envelope `--json` suma `clusters_csv` **condicional** por red. Gate verde, **498
  tests**. Ver `API.md` §7.2 + §9 + §convenciones CLI.
- **Workspace por investigación · ✅ HECHO (2026-06-16, ADR
  [0029](../decisiones/0029-workspace-por-investigacion.md); issues #32/#38/#39):** cada investigación
  = una carpeta auto-contenida (`workspace.json` + `library.duckdb` + `networks/`/`snapshots/`/
  `exports/`), en vez de un `.duckdb` suelto. Evolucionó el modelo "una investigación = un archivo"
  (enmienda a ADR [0009](../decisiones/0009-biblioteca-viva-duckdb.md) /
  [0019](../decisiones/0019-concurrencia-diferida.md)). Construido: módulo `workspace.py`, **14°
  subcomando `b2g init`**, `--store` opcional + `--workspace` con resolución ambiente; el `.duckdb`
  suelto sigue válido (workspace degenerado). Prerequisito de la epic GUI local
  ([#34](https://github.com/complexluise/bib2graph/issues/34),
  [Nota 07](../Notas/07-frontend-tool-for-thought.md)). **Remanentes cerrados · ✅ HECHO (2026-06-17,
  #32):** `b2g snapshot`/`b2g export` ya resuelven por workspace (`--out-dir` pasó a override opcional
  → `<workspace>/snapshots|exports/`; modo degenerado = dir hermano) y `b2g status` suma
  `networks_cache_stale: bool` + `warnings` cuando el `networks/.corpus_hash` no coincide con el
  corpus vivo (**avisa, NO regenera**: invalidación por hash, no build-system). `Workspace` ganó
  `read_networks_corpus_hash()`/`is_networks_cache_stale()`. **El modelo workspace queda COMPLETO**
  (sin remanentes). Gate verde, **534 tests**.
- **Caso real reproducido: ecuación declarativa + `restore` + corpus de ejemplo (#33, ADR
  [0030](../decisiones/0030-ecuacion-declarativa-corpus-ejemplo.md)) · ✅ HECHO (9a+9b, 2026-06-17) ·
  #33 CERRADO:** prerequisito del gate de la epic GUI [#34](https://github.com/complexluise/bib2graph/issues/34)
  (un tercero reproduce el lazo end-to-end sobre un corpus real, **sin red**) — **cubierto**.
  - **9a ✅ HECHO (2026-06-17):** **(1)** capa declarativa de la ecuación — `EquationSpec` +
    `load_equation_spec` (`sources/equation.py`, Pydantic `extra="forbid"`, clave raíz `equation:`,
    errores accionables como `load_specs`) y **2º modo de `b2g seed`: `--spec equation.yaml`**
    (mutuamente excluyente con `--equation`; mismo `executed_query`). `min_year`/`max_year` estaban en el
    modelo pero **en 9a aún no filtraban** contra OpenAlex (filtro de año **construido en el Ciclo 10**,
    abajo). **(2)** **17° subcomando `b2g restore --from-corpus <parquet>`**
    (`cli/commands/restore.py`): rehidrata un corpus **ya curado sin red** (inverso de `snapshot`;
    `CORPUS_SCHEMA` → `Corpus.from_arrow` → merge+persist), **preserva la curación**
    (`decision`/`curation_status`/`is_seed`) y transiciona el `CycleState` a **`FILTERED`** (reusa la
    transición permisiva `filter`, ADR [0016](../decisiones/0016-maquina-estados-lazo.md); deja correr
    `build`/`networks` sin re-forrajeo). Ronda normalizada con `max(loop_round(), 1)` (evita ronda 0 en
    bases legacy pre-R3). Gate verde, **564 tests**. Ver `API.md` §2 + §convenciones CLI.
  - **9b ✅ HECHO (2026-06-17):** **workspace de ejemplo `examples/valoraciones/`** (corpus curado
    congelado en `corpus.parquet`, **137 filas: 7 `accepted` / 130 `candidate` / 107 seeds**, reducción
    determinista del corpus real del PO CC0/OpenAlex + `equation.yaml` de procedencia + `README.md` +
    `build_corpus.py` de regeneración — *nota: el Ciclo B (más abajo) **superseded** este `build_corpus.py`;
    la procedencia del ejemplo pasó a ser **receta CLI**, así que no leer esto como exigencia viva*) como **excepción al `.gitignore`** de datos de usuario
    (`!examples/` + regla defensiva `examples/**/*.duckdb`). El **gate de reproducibilidad R2**
    (`tests/unit/test_example_r2_gate.py`, 7 tests) corre `restore --from-corpus` → `build` →
    `networks`/`clusters` **sin red** sobre el corpus real y verifica **`corpus_hash` estable** +
    **comunidades Louvain deterministas entre corridas** (cierra el agujero R2 de la
    [Nota 09](../Notas/09-sesion-qa-prueba-ecologia-valoraciones.md)). **Con 9b, #33 queda CERRADO** y
    el gate de #34 cubierto. Gate verde, **571 tests**. Ver `API.md` §2.1.
  - **Ciclo 10 · ✅ HECHO (2026-06-17, cierra #50):** **`b2g seed --from-bib <archivo.bib>`** (3er modo
    de seed, BibTeX local **sin red** — cablea el `BibtexSource.load` ya existente; exit 3 si falta
    `bibtexparser`, exit 1 si se combina con flags OpenAlex) + su ejemplo **`examples/bibtex/`**
    (`sample.bib` + README CLI-puro) + **filtro de año real** (`min_year`/`max_year` → `from_publication_date`/
    `to_publication_date`, flags en `--equation` + campos del YAML). Ya **no** es "diferido". Gate verde,
    **594 tests**. Ver `API.md` §2 y ADR 0030 §AS-BUILT Ciclo 10.
  - **Ciclo B · ✅ HECHO (2026-06-17):** **`examples/valoraciones/` rehecho 100% por CLI** (principio
    CLI-puro del PO, sin escribir código). `build_corpus.py` **eliminado**; el ejemplo se arma y se
    reproduce **por CLI**: `seed --spec equation.yaml` (`max_results: 80`) → `curate --from-csv
    curacion.csv` (10 `accepted`) → `enrich --max-citing 25` → `snapshot`. Corpus = **~80 filas**
    (70 `candidate` + 10 `accepted` enriquecidos), parquet 168 KB. **`curacion.csv` nuevo artefacto
    congelado** (receta determinista de curación). **Co-citación presente** (rala: 2 nodos / 1 arista)
    + coupling/author/institution/keyword sustanciales (5 redes). Gate R2 ajustado: piso `n>=50` (antes
    100) + `test_cocitacion_con_datos` (5 redes), estabilidad de hash/comunidades intacta. La
    **procedencia de un ejemplo deja de ser un script y pasa a ser la receta CLI del README** +
    `equation.yaml` + `curacion.csv` (supersede la convención de 9b/§2.1). Gate verde, **598 tests**
    por defecto (+2 `network` fuera del gate). Ver `API.md` §2.1 y ADR 0030 §AS-BUILT Ciclo B.
- **Curación a escala vía CSV (#22 dump + #26 import) · ✅ HECHO (2026-06-16):** marcar papers de a
  uno con `accept`/`reject --ids` no escala (síntomas B4/B5/P1 de la
  [Nota 09](../Notas/09-sesion-qa-prueba-ecologia-valoraciones.md)). Se agregó el **15° subcomando
  `b2g curate`** (`cli/commands/curate.py`) con dos modos mutuamente excluyentes: **`--dump`** escribe
  `curacion.csv` (default `<workspace>/exports/`; `--out` override; `--all` para todo el corpus, default
  solo candidatos) para revisar offline en Excel/Calc, y **`--from-csv`** aplica las decisiones en lote
  (`accepted`→accept / `rejected`→reject / `undecided`→no-op). Columnas: `id, openalex_id, title, year,
  authors, scent_score, cluster, decision, note` (solo `decision`/`note` editables). **Idempotente**
  (reimportar = mismo `corpus_hash`; `decided_at` inyectado en la frontera, R2/ADR
  [0017](../decisiones/0017-reproducibilidad-historia-snapshot.md)), **validación accionable** y reporte
  de **IDs huérfanos** (`not_found_count`, cierra el no-op silencioso). **Curación transversal** (NO
  transiciona el `CycleState`; ADR [0016](../decisiones/0016-maquina-estados-lazo.md) enmendado R3).
  **Fuera de este corte:** `note` es **advisory** (round-trip en el dump, ignorada al importar —
  `ProvenanceEvent` no tiene campo de anotación; persistirla sería un ADR futuro); `scent_score`
  best-effort (vacío hasta que el Forager guarde scent en provenance) y `cluster` diferido (integración
  con redes). Gate verde, **459 tests**. Ver `API.md` §convenciones CLI.

- **Ergonomía de `b2g seed` (#14 `--max-results` + #30 `--exclude`) · ✅ HECHO (2026-06-16):** dos
  flags que afinan el seed sin tocar el contrato `Source`. **`--max-results INT` (#14)** propaga a
  `OpenAlexSource(max_results=...)` (sin flag = default del source, 200) para explorar con muestras
  chicas (síntoma B1 de la [Nota 09](../Notas/09-sesion-qa-prueba-ecologia-valoraciones.md)).
  **`--exclude TEXT` repetible (#30)** son **negaciones quirúrgicas**: `seed(..., exclude=[...])` y
  `_translate(exclude=...)` inyectan cada `AND NOT "<término>"` **dentro** de la única expresión
  `title_and_abstract.search:((query) AND NOT "<término>")` (el campo **no se repite**) y las
  **reportan en el `translation_report`** del `SeedResult` (ejercicio consciente, query
  visible); comillas internas saneadas; **ignorado con `native=True`**. Gate verde, **476 tests**. Ver
  `API.md` §2 + §convenciones CLI.
  *(**Corrección AS-BUILT 2026-06-17, `fix/openalex-exclude-filter`:** el corte original de #30 serializaba*
  *cada negación **repitiendo el campo** (`…search:(query) AND NOT …search:"x"`), forma que OpenAlex no parsea*
  *→ **0 resultados**. Los tests de #30 eran solo unit con `MockTransport` y assertaban la **forma buggeada** del*
  *string → falso positivo. El fix mueve el `AND NOT "x"` **dentro** del único `search:((…))` y agrega (a) un*
  *assert-guardia `executed.count("title_and_abstract.search:") == 1` en unit y (b) un test `@pytest.mark.network`*
  *contra la **API real** —0 → ~3958 resultados—, fuera del gate por defecto.)*

> **RETIRADO del producto (ADR [0022](../decisiones/0022-producto-sin-ia-generativa.md), 2026-06-15):**
> el **fallback fuzzy/semántico del thesaurus por LLM** y la **"máquina de tensiones"** (la antigua
> "inserción de IA nº2") **ya no son costuras futuras: se borran**. El producto **no usa IA
> generativa**; el extra `[llm]` se elimina (Hito R4). El sensemaking de tensiones es **humano**,
> asistido por las redes. El **dedup fuzzy del thesaurus** que sí queda (Hito 7) es **determinista**
> (`rapidfuzz`, núcleo desde #88; Hito 7 ✅), no semántico/LLM. La única "inteligencia" que asiste es el
> **scent bibliométrico** (Hito R4), que no es IA.

## Después de 0.18.0 (backlog abierto al 2027-01-01)

Issues abiertos en GitHub tras publicar 0.18.0 (`gh issue list --state open`). No tienen hito ni
versión asignados; la prioridad la fija el PO. Agrupados por tema:

- **Posiblemente cubiertos por 0.18.0 (verificar contra el CHANGELOG y cerrar si aplica):**
  - #358 detectar versiones duplicadas (preprint/publicado) → `curate dedup` (ADR 0070).
  - #304 preview de `seed` con conteo de artículos → calibrar antes de sembrar (ADR 0067).
  - #338 cobertura de referencias por idioma en `status` → bloque `health` con `by_language`
    (ADR 0066).
  - #336 sembrar muchas ecuaciones en el mismo workspace se vuelve lento y agota la memoria →
    ingesta incremental de `seed` (ADR 0071); falta medirlo con muchas ecuaciones.
- **Rendimiento y fuentes:**
  - #362 forward chaining lento después del fetch.
  - #352 helper común de retry/backoff con subcode para OpenAlex, S2 y DOAJ.
  - #339 filtros de OpenAlex en `equation.yaml` (continente, país, idioma) sin pasar a modo nativo.
  - #303 configuración de la API key de OpenAlex.
- **Redes:** #363 unificar variantes con guion en keywords.
- **Skills:** #340 retroalimentación de `mapeo-estado-arte` (estrato fuera de red, abstracts por
  lote, extracción a escala); #263 skill `auditar-proyecto` (milestones ↔ project board); #262
  variante de orquestación en `/retro-ciclo` sin subagentes.
- **Tests/CI:** #235 benchmark `@slow` huérfano en CI y test de duplicados + nuevas mezcladas.
- **Dirección (requieren decisión del PO, `scope-future`):** #206 adoptar patrones del repo gemelo
  BibGraph (TS); #205 colaboración por Git como flujo de primera clase.

Sigue abierto el camino a **1.0.0** (API congelada + caso real reproducido por un usuario distinto
del autor; ver [`VERSIONING.md`](../../VERSIONING.md)).

---
