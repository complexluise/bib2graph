# 0075 — Compatibilidad con stores reales: red stale en el export, `.bib` válido, re-sellado tras migrar y mensajes de `validate` y del store

- **Estado:** Propuesta
- **Fecha:** 2027-01-01
- **Decidido por:** IA (coder), a partir del DoD de #456; pendiente de validación del PO.
- **Milestone:** 0.18.0.
- **Precisa:** [0052](0052-red-tipada-en-arrow-corpus.md) (red tipada en el Arrow),
  [0050](0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D4 (export BibTeX),
  [0061](0061-compatibilidad-duckdb-1x-2x.md) D4 (archivo de un DuckDB más nuevo),
  [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) D2.4 y
  [0054](0054-normalizador-unico-doi-migracion-v4.md) D2 (migración del store),
  [0056](0056-build-excluye-rechazados-scope-active.md) D2 (staleness por scope sellado).
- **Origen:** [#456](https://github.com/complexluise/bib2graph/issues/456), hallazgos C-2…C-6 de la
  prueba de compatibilidad con 43 stores reales (b2g-qa/04).

## Contexto

La prueba abrió 43 workspaces reales (creados entre 0.7.0 y 0.17.1) con `dev`. Todo funcionó, pero
con cinco asperezas:

- **C-2.** `export --format arrow` embebe la red de `networks/` aunque `status` la marque
  desactualizada. El consumidor recibe papers nuevos sin red (o con valores viejos) y nada lo avisa.
- **C-3.** Un autor con una llave sin pareja (`Ailton Ferreira [UNIFESP} Santos`) cierra el campo
  antes de tiempo y deja el `.bib` inválido.
- **C-4.** Un archivo con storage de DuckDB 2 abierto con DuckDB 1.x daba el mensaje de 0061 D4
  envuelto dos veces ("No se puede abrir el store …: No se puede abrir …") y terminaba con
  "verificá que el archivo no esté bloqueado", que es falso en este caso.
- **C-5.** En 32 de los 43 stores, `status` marcó la cache `networks/` como desactualizada sin que
  nadie tocara el corpus. La migración v1→v4 cambia el `corpus_hash`: se agrega la columna
  `provider`, se renombra `openalex_id` y se aplica el cast al esquema vigente. El contenido que usa la
  red es el mismo.
- **C-6.** `validate` con papers sin título informaba índices de fila, que no sirven para nada.
  Tampoco decía cómo arreglarlo. Y un paper sin título rechazado es advertencia (#337), pero nada
  llevaba al usuario de un caso al otro.

## Decisión

- **D1 — `export --format arrow` avisa si la red embebida está stale (C-2).** Cuando embebe la red,
  aplica la misma regla de staleness que `status` (`networks_cache_staleness`: carril y scope
  sellados, recorte por etiquetas). Si la cache está stale, agrega un warning a `data.warnings` / el
  envelope: `la red embebida (<kind>) está desactualizada … Corré 'b2g build --source <carril>' y
  volvé a exportar (o pasá --no-network …)`. La red se sigue embebiendo, porque no embeberla
  cambiaría el esquema del Arrow sin que nadie lo pidiera. No hay campo nuevo en el envelope.
- **D2 — El `.bib` siempre tiene las llaves balanceadas (C-3).** `BibtexExporter` quita de cada
  valor las llaves sin pareja (una `}` sin su `{`, o una `{` que nunca cierra). Las llaves
  balanceadas se conservan (`{DNA}` protege mayúsculas). No se escapan con `\{`: BibTeX cuenta
  también las llaves escapadas, así que escaparlas no arregla el archivo. El título y el resto de
  los campos de esa entrada se conservan.
- **D3 — Archivo de un DuckDB más nuevo: un solo mensaje, sin "bloqueado", con la receta (C-4).**
  Los cinco puntos que abren el store (`cli._store.open_store_readonly` y los `_open_*` de
  `service/`) pasan el `StoreSchemaError` tal cual, igual que el `StoreLockedError`, sin el prefijo
  ni la frase de bloqueo. El mensaje dice "No está bloqueado" e incluye la receta de 0061 para
  volver al formato 1.x: desde DuckDB 2, `ATTACH 'library.duckdb' AS src; ATTACH 'library_v1.duckdb'
  AS v1 (STORAGE_VERSION 'v1.0.0'); COPY FROM DATABASE src TO v1;`, y reemplazar el archivo. El
  exit code no cambia (`5`, `STORE_ERROR`).
- **D4 — La migración re-sella la cache si el contenido no cambió (C-5).** Dentro de la transacción
  de `_migrate`, el backend toma una huella por carril antes y después de migrar: el hash de los ids
  y el `corpus_hash` de los scopes `all` y `active` (los dos defaults que tuvo `build`). La huella
  "antes" se toma sobre la tabla cruda y, en un v1, antes del rename `openalex_id → source_id`, así
  que reproduce el hash que selló la versión anterior. La huella "después" lleva el cast de
  `to_arrow()`. En los carriles donde la migración **no cambió el conjunto de ids**, guarda
  `store_meta.migration_networks_reseal = {carril: {scope: [hash_antes, hash_después]}}`.
  `networks_cache_staleness` consulta esa clave cuando la cache da stale y no hay recorte por
  etiquetas (`DuckDBBackend.migration_reseal_pair(carril, scope)`). Si `networks/.corpus_hash` es
  `hash_antes` **y** el corpus vivo hashea `hash_después`, reescribe `.corpus_hash` con el hash vivo
  y devuelve `stale = false`. En cualquier otro caso queda stale: la cache ya estaba desactualizada
  antes de migrar, el corpus cambió después, la migración renombró o fusionó ids (v2→v3, v3→v4),
  o la cache se selló con `accepted`/`seeds_only`.
- **D5 — `validate` informa ids y el comando de arreglo (C-6).** Los papers sin título se informan
  por `id` (hasta 10, con `… (+N)` si hay más). El issue de los no rechazados agrega el comando que
  los lleva al caso de advertencia: `b2g curate reject --source <carril> --ids <id> …` (hasta 50
  ids). Los rechazados sin título siguen siendo advertencia (#337), ahora también con ids. El id
  nulo sigue informándose por fila, porque no tiene id. El exit code no cambia (`2` con issues).
  El envelope de error no gana campos: el comando viaja en el `message`.

## Consecuencias

- Con los stores reales de la prueba: los stores cuya cache coincidía con el corpus antes de migrar
  ya no quedan stale (verificado en copias de `ciencia-de-flujos`, `instrumentos-politica-publica`,
  `cider`, `salario_minimo/sintesis_latam`). Los que ya estaban desactualizados antes de migrar
  siguen avisando (`el-niño-godzilla`, `E16b`, `sociotecnico-neurosimbolico`).
- El re-sellado escribe `networks/.corpus_hash` desde una lectura (`status`, `read`, `export`).
  Es el único efecto de escritura de esas lecturas, y solo en el caso de D4.
- La migración calcula seis hashes más por carril (ids y dos scopes, antes y después). Es una sola vez por store y cuesta del orden de
  un `status`.
- Un `.bib` exportado puede diferir del texto crudo del store en las llaves huérfanas. Es a
  propósito: el `.bib` tiene que parsear.
- Enmienda la nota "`corpus_hash`" de la cadena de migraciones en `docs/API.md`: la cache ya no queda
  stale "una vez" tras migrar cuando el contenido efectivo es el mismo.
