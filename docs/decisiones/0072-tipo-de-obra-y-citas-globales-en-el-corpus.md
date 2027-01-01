# 0072 — Tipo de obra y citas globales en el corpus canónico (schema v5)

- **Estado:** Propuesta
- **Fecha:** 2027-01-01
- **Decidido por:** el **PO** abrió [#453](https://github.com/complexluise/bib2graph/issues/453) con el
  DoD (columnas `work_type` y `cited_by_count`, migración v4→v5, `hydrate`, `read stats --group-by
  type`, orden por citas, exports). La forma concreta (vocabulario, mapeos por fuente, exclusión del
  `corpus_hash`, `read list --sort` como "equivalente" de `read top --sort`, renombre del conteo en el
  store a `cited_by_in_corpus`) es **síntesis de la IA**, pendiente de validación del PO.
- **Milestone:** 0.18.0. **BREAKING** para stores (v5 sin vuelta atrás) y para el Arrow del corpus
  (dos columnas nuevas), como [0054](0054-normalizador-unico-doi-migracion-v4.md).
- **Enmienda:** [0065](0065-comunidad-y-metadatos-por-nodo-en-exports-y-lecturas.md) D4 (`type` quedaba
  fuera por no haber columna), [0069](0069-curacion-rica-etiquetas-topicos-lote-snapshot.md)
  (`cited_by_count` del dump era `len(cited_by_id)`) y [0050](0050-contrato-export-corpus-arrow-bibtex-ecuacion.md)
  D4 (el `@tipo` del `.bib` era siempre `@article`).
- **Preserva:** [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md)/[0054](0054-normalizador-unico-doi-migracion-v4.md)
  (cadena de migraciones en una transacción), [0061](0061-compatibilidad-duckdb-1x-2x.md) (archivos
  legibles por DuckDB 1.x), [0071](0071-ingesta-incremental-de-seed.md) (huella `ingest_fixpoint`),
  [0068](0068-sembrar-desde-listas-autores-institucion-e-hidratar.md) (`hydrate` solo rellena lo vacío).

## Contexto

OpenAlex ya devolvía `type` (se pedía en el `select`) y `cited_by_count`, pero ninguno llegaba al
schema canónico. Consecuencias en el uso real (G4-14, G3-16, `b2g-qa/06-skill/mapeo/REPORTE.md`):

- no había forma de ver ni filtrar la composición por tipo (artículos contra preprints, libros,
  capítulos, tesis): `read stats --group-by type` no existía;
- lo que bib2graph llamaba `cited_by_count` en `curate dump`, en los nodos de red (`decorate`) y en
  `export --fields` era `len(cited_by_id)`: los citantes que el store conoce, casi siempre 0 sin un
  `chain --direction forward`. La skill mapeo-estado-arte lo usaba como proxy de "más citados" y lo
  descartó por engañoso;
- el `.bib` exportado marcaba todo como `@article` porque "el schema no trae un campo" (ADR 0050 D4).

Son 43 stores reales en v4 (`b2g-qa/04-compat-stores-reales`), algunos de ~16 000 papers: la migración
tiene que ser barata y no romper la ingesta incremental recién llegada (ADR 0071).

## Decisión

- **D1 — Dos columnas nullable al final de `CORPUS_SCHEMA`** (`SCHEMA_VERSION = "5"`):
  - `work_type: string` — vocabulario de `type` de OpenAlex (`article`, `preprint`, `book`,
    `book-chapter`, `review`, `dissertation`, `report`, `dataset`, `other`…), en minúscula.
  - `cited_by_count: int64` — citas **globales** que informa el proveedor al traer el registro.
  Van al final para que la migración sea un `ALTER TABLE ADD COLUMN` y el orden de columnas de un
  store migrado sea el de uno nuevo.
- **D2 — Poblado en la ingesta, por fuente.** OpenAlex: `type` y `cited_by_count` (se suma
  `cited_by_count` al `select`; lo usan seed, chain, `fetch_works_by_ids` y `hydrate`). S2:
  `citationCount` y `publicationTypes` mapeado al vocabulario de OpenAlex por prioridad (`Review`/
  `MetaAnalysis` → `review`, `Book` → `book`, `BookSection` → `book-chapter`, `JournalArticle`/
  `Conference`/`CaseReport`/`ClinicalTrial`/`Study` → `article`…; sin equivalente → `other`). DOAJ:
  `work_type = "article"` (solo indexa artículos de revista), sin conteo. BibTeX: `@tipo` mapeado
  (`@book` → `book`, `@incollection`/`@inbook` → `book-chapter`, `@phdthesis` → `dissertation`,
  `@techreport` → `report`, `@inproceedings` → `article`, desconocido → `other`), sin conteo.
- **D3 — Merge D3: el entrante no nulo gana** (`COALESCE(entrante, actual)`, igual que los demás
  escalares). Para `cited_by_count` eso es "el conteo más reciente"; un nulo no borra lo que había.
- **D4 — `corpus_hash`:** `cited_by_count` **no entra** (es una observación del momento del fetch y
  cambia a diario: incluirlo marcaría como desactualizadas redes que no dependen de él) y `work_type`
  entra **solo con valor**. Así el hash de un corpus migrado, con las columnas en nulo, es el de antes
  (no suma un falso *stale* como el de #456 C-5).
- **D5 — Migración del store v4 → v5.** `ALTER TABLE corpus ADD COLUMN IF NOT EXISTS` de ambas
  columnas dentro de la transacción de `_migrate`, **antes** de los pasos v1→v4 (que leen y escriben
  `corpus` por los nombres de `CORPUS_SCHEMA`). No reescribe filas, no toca `_seq`, ids, curación ni
  tablas hermanas; la DDL de un store nuevo pone las columnas después de `_seq` para que ambos tengan
  el mismo orden físico. **Respeta la huella `ingest_fixpoint`** (ADR 0071): la huella no cubre estas
  columnas y la pipeline de ingesta no las reescribe, así que el carril sigue siendo punto fijo y la
  próxima `seed` sigue incremental. Un parquet `< "5"` se lee con ambas columnas en nulo.
- **D6 — `hydrate --missing type,cited_by_count`** completa un store migrado (dos campos nuevos de
  `HYDRATE_FIELDS`, incluidos en el default "todos"). Solo rellena lo vacío: un `0` es un valor.
- **D7 — Un solo significado de `cited_by_count`.** En todo lo público (`curate dump`, nodos de
  `build`/`export`, `--fields`, `read list`, Arrow) `cited_by_count` es la columna. El conteo que antes
  llevaba ese nombre pasa a llamarse **`cited_by_in_corpus`** (`len(cited_by_id)`) en el dump y en los
  nodos. `export --format csv|graphml` relee `work_type`, `cited_by_count` y `cited_by_in_corpus` del
  corpus al exportar, así un `hydrate` posterior al build se ve sin reconstruir y un GraphML de una
  versión anterior no filtra la semántica vieja. `curate --min-citations` sigue midiendo
  `len(cited_by_id)` (sin cambios; su ayuda ya lo dice).
- **D8 — Lecturas.** `read stats --group-by type` (ordenado por conteo, `key = null` al final).
  `read list` suma `--type T` (repetible), `--sort order|cited_by_count|year` (nulos al final, empates
  en orden de aparición) y `--limit N`, y cada paper trae `work_type` y `cited_by_count`. Es el
  "equivalente" de `read top --sort cited_by_count` del DoD: `read top` ordena por centralidad en una
  red (y se está rehaciendo por rendimiento en #455); ordenar por un atributo del paper es una lista.
- **D9 — `.bib`:** el `@tipo` sale de `work_type` (`book-chapter` → `@incollection`, `dissertation` →
  `@phdthesis`, `report` → `@techreport`, `preprint`/`dataset`/`other` → `@misc`); sin dato, el
  `@article` de ADR 0050 D4.

## Verificación

- `tests/unit/test_tipo_citas_453.py`: schema y orden de columnas (nuevo = migrado), mapeos de las
  cuatro fuentes, merge en memoria y DuckDB, `corpus_hash`, migración v4→v5 (conteos, `_seq`, ids,
  curación y hash intactos; one-shot; transaccional; la ingesta siguiente sigue incremental), snapshot
  v4 y v5, `read stats --group-by type`, `read list --sort/--type/--limit`, `curate dump`, nodos de
  red, Arrow y `hydrate` sobre un store migrado. Corre en DuckDB 1.x y 2.x (job `test-duckdb1`).
- Sobre la copia de un store real migrado a v4 (`b2g-qa/04-compat-stores-reales/copias/_mig_v5_453/`):
  apertura con la rama, conteos por carril y `corpus_hash` iguales antes y después, y el archivo
  sigue abriendo con DuckDB 1.x.

## Consecuencias

- (−) **BREAKING para stores:** un bib2graph 0.17.x ve `schema_version = "5"` y lanza
  `StoreSchemaError`. Antes de actualizar, `b2g snapshot create` (un snapshot v5 sí lo lee una versión
  anterior, que ignora las columnas que no conoce).
- (−) **BREAKING para consumidores del Arrow/CSV/GraphML:** dos columnas nuevas en el Arrow y en el
  dump; `cited_by_count` cambia de significado en los nodos y en el dump (antes `len(cited_by_id)`,
  ahora citas globales; el valor viejo sigue como `cited_by_in_corpus`).
- (+) La migración es O(1) en filas; los stores quedan con las columnas en nulo hasta la próxima
  ingesta o `hydrate` (`b2g hydrate --missing type,cited_by_count` las completa en lotes de 100).
- `work_type` de S2/BibTeX es un mapeo aproximado al vocabulario de OpenAlex; entre carriles puede
  diferir para el mismo paper (cada carril guarda lo suyo, ADR 0053).
- **Fuera de alcance:** filtrar o rechazar por tipo de obra en `curate` (hoy `--type` de `curate`
  filtra `research_areas`, ADR 0069 D2) y en `build`; queda para otro issue.
