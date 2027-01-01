# 0057 — El Arrow registra el scope del build y `read stats` agrupa por idioma y proveedor

- **Estado:** Propuesta
- **Fecha:** 2026-12-31
- **Decidido por:** hallazgos O1 y O3 de la e2e de 0.16.0 ([#385](https://github.com/complexluise/bib2graph/issues/385),
  [#384](https://github.com/complexluise/bib2graph/issues/384)). El nombre de la clave, el vocabulario
  CLI y que `provider` cuente todos los carriles son **síntesis de la IA**; van en `registro-ia.md`
  (0057.x) para que el PO los valide.
- **Milestone:** 0.17.0. Aditivo: `schema="1"` intacto.
- **Enmienda a:** [0052](0052-red-tipada-en-arrow-corpus.md) D1 (metadata del Arrow) y D5 (envelope de
  `export --format arrow`); cierra la consecuencia diferida de [0056](0056-build-excluye-rechazados-scope-active.md)
  ("la metadata Arrow no registra el scope del corpus del build").
- **Relacionada con:** [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) D2 (carriles),
  [0021](0021-cli-agente-native-contrato.md) (contrato CLI).

## Contexto

- **#384.** Desde 0056, `b2g build` usa `--scope active` por default y `b2g export` sigue con `all`. El
  Arrow exportado trae a los rechazados con `community_id = -1` y la metadata no dice por qué: la única
  clave de scope, `network_scope`, es la de la `NetworkSpec` (`full`/`seeds_only`), no la del corpus con
  que se construyó la red. El dato ya existe: `build` lo sella en `networks/.scope`.
- **#385.** `read stats --group-by` acepta `status`, `year` e `is_seed`. Para auditar la cobertura por
  idioma (#338, #361) y los carriles hace falta agrupar por `language` y por `provider`. Pero toda lectura
  pasa por `corpus_lane` (un solo carril), donde `provider` es constante: agrupar ahí da un solo grupo.

## Decisión

### D1 — Metadata `network_corpus_scope` en el Arrow

- Cuando el export embebe una red (hay `network_type`), la metadata del schema suma
  **`network_corpus_scope`** = el scope sellado en `networks/.scope`, en **vocab CLI**
  (`active`/`all`/`accepted`/`seeds`, el mismo que se tipea en `build --scope`).
- Cache sin sello (anterior a 0.16.0) → `"all"`, igual que `Workspace.read_networks_scope` (0056 D2).
- Sin red embebida (modo degradado, `--no-network`, kind no-paper, BibTeX) la clave **no está**, como el
  resto de la metadata de red.
- El envelope `--json` de `export --format arrow` suma `data.network_corpus_scope` (`null` sin red).
  `corpus_hash` no cambia (la metadata no entra en el hash).

### D2 — `read stats --group-by language | provider`

- `language`: `GROUP BY language` sobre el carril; `key = null` agrupa los papers sin idioma.
- `provider`: cuenta **todos los carriles** del store (`main.corpus`), no solo el de `--source`. Es la única
  lectura de `read` que cruza carriles, a propósito: dentro de un carril la dimensión no informa nada.
  `total` es el del store entero y `--source` no cambia el resultado (el eco `data.provider` se mantiene).

## Alternativas descartadas

- **Reusar `network_scope`** para el scope del corpus: cambia el significado de una clave publicada (0052).
- **Vocab interno (`seeds_only`)** en la metadata: el consumidor ve `seeds` en `build --scope` y en
  `data.scope` del build; el interno solo aparece en `data.corpus_scope` por compatibilidad.
- **`provider` sobre el carril**: siempre un grupo; no sirve para auditar.
- **Un comando aparte para carriles** (`status --lanes`): más superficie para un conteo que `read stats` ya
  sabe hacer.

## Consecuencias

- **(+)** Un consumidor del Arrow sabe con qué corpus se armó la red y por qué hay papers con
  `community_id = -1`.
- **(+)** `read stats` audita idioma y carriles sin SQL a mano.
- **(−)** `read stats --group-by provider` tiene otro alcance que las demás dimensiones (todo el store);
  queda dicho en la ayuda y en `docs/API.md`.
- **(=)** Aditivo: claves y valores nuevos, ninguno cambia de significado.

## DoD

- [x] `cli/commands/export.py`: metadata `network_corpus_scope` + `data.network_corpus_scope`.
- [x] `cli/_scope.py::to_cli_scope` (inversa de `map_scope`).
- [x] `service/reads.py::corpus_stats` y `cli/commands/read.py`: `language` y `provider`.
- [x] `docs/API.md` (§`export`, metadata Arrow, envelope D5, §`read stats`, `corpus_stats`).
- [x] Tests: `TestNetworkCorpusScope384` (`test_cli_export_network_type.py`) y
      `test_corpus_stats_group_by_language`/`..._provider_cuenta_todos_los_carriles` + CLI (`test_cli_read.py`).
