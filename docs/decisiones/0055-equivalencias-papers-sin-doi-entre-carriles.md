# 0055 — Curación de papers sin DOI entre carriles por equivalencias (sin cambiar ids)

- **Estado:** Aceptada
- **Fecha:** 2026-12-30
- **Decidido por:** el **PO** decidió en [#351](https://github.com/complexluise/bib2graph/issues/351)
  que la curación de papers sin DOI viaje entre proveedores **por equivalencias**, **sin re-anclar a
  `tt:` y sin cambiar ids**. La regla de evidencia, el modelo de la tabla, la política ante
  conflictos y el recorte MVP/diferido son **síntesis de la IA (architect)** contra `dev` (base
  `06fff3b`); van en `registro-ia.md` (0055.x) para que el PO los valide.
- **Milestone:** 0.16.0.
- **Enmienda a:** [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) D2.2 (la curación se
  sincroniza por **clase de equivalencia**, no solo por `id`) y cierra su riesgo **R3**.
- **Depende de:** [0054](0054-normalizador-unico-doi-migracion-v4.md) (DOI canónico). Se implementa
  **después**: la regla anti-falso-merge de D2 compara ids `doi:`, que tienen que estar normalizados.
- **Relacionada con:** [0036](0036-identidad-source-id-agnostica-doi-ancla.md) (`external_ids`),
  [0013](0013-identidad-hash-merge-corpus.md) D2 (`corpus_hash`),
  [0044](0044-precedencia-inclusion-manual-en-curate.md) (precedencia de curación).

## Contexto

ADR 0053 D2.2 sincroniza la curación entre carriles **por `id`**. Para papers con DOI funciona: el
`id` es el mismo `doi:` en todos los carriles. Para papers **sin DOI** no: `_compute_id` usa `src:`
(hash del id del proveedor) antes que `tt:`, así que el mismo trabajo tiene un `id` distinto en cada
carril y la curación no viaja (0053 R3). Pesa con DOAJ, donde cerca de 2/3 de los artículos no traen
DOI (0053, enmienda del Corte 5, punto 8).

El PO descartó re-anclar la precedencia (`tt` antes que `src`): cambiaría ids, arrastraría una
migración más y haría que la identidad de un paper con id de proveedor dependiera de la calidad de
su título. Lo que se busca es que la **curación** viaje, no que los registros se fundan.

Hechos del código que condicionan el diseño:

- **`external_ids` no tiene evidencia cruzada hoy.** La tabla guarda `(paper_id, engine, id)` con
  `engine` = carril, y cada carril registra solo el `source_id` de **sus** filas
  (`register_external_ids`, API.md §1.1). Ninguna fuente registra ids de otros esquemas (PMID, MAG,
  arXiv), así que no existe ningún par "este `paperId` de S2 es este `W…` de OpenAlex". Una
  equivalencia por "external_ids cruzados" **no tiene datos de los que salir** sin cambiar las
  fuentes.
- **La clave `tt` ya existe y es pura** (`corpus.py::_title_key`, ADR 0053 D3): match exacto, sin
  fuzzy, con los casos de falsos splits y falsos merges ya testeados.
- **La sincronización es una sentencia SQL** (`_SYNC_CURATION_SQL`, `backends/duckdb.py:465`) con
  `PARTITION BY id`, llamada al final de `_upsert_table`, `overwrite_corpus`, `add_paper` y
  `apply_curation`.

## Decisión

### D1 — Una tabla lateral derivada: `paper_equivalences`

```sql
CREATE TABLE IF NOT EXISTS paper_equivalences (
    id       VARCHAR PRIMARY KEY,   -- id canónico (cualquier prefijo)
    class_id VARCHAR NOT NULL,      -- MIN(id) de la clase: determinista
    evidence VARCHAR NOT NULL       -- 'title_year_author' (único valor en el MVP)
);
```

- Solo guarda ids que están en una clase de **dos o más** ids distintos. Un id que no figura es su
  propia clase (como hoy).
- **Es derivada**: se recalcula entera desde `corpus` (todos los carriles) con una función pura. No
  se edita a mano, no viaja en el snapshot y no entra en el `corpus_hash` (tabla lateral, como
  `external_ids`).
- **No cambia ningún id ni fusiona registros.** Cada carril conserva sus filas; la equivalencia solo
  dice "estos ids son el mismo trabajo a efectos de curación".

### D2 — Evidencia: título + año + primer autor, exactos y únicos por carril (MVP)

La función pura `bib2graph.equivalence.compute_equivalences(table: pa.Table) -> pa.Table` (núcleo,
sin `duckdb`; entrada: `id, provider, doi, title, year, authors_raw, curation_status, provenance` de
todos los carriles) arma las clases así:

1. **Clave por fila:** `(_title_key(title), year, surname_key(authors_raw[0]))`, donde
   `surname_key(nombre)` toma la parte antes de la coma si hay coma (`"Morin, Edgar"`) o el nombre
   entero si no (`"Edgar Morin"`), le aplica `_title_key` y se queda con el **último token**
   (`"morin"`; `"Higuera-Cárdenas, Luis"` y `"Luis Higuera Cárdenas"` dan `"cardenas"`).
2. **Filas elegibles:** la clave de título tiene **3 o más tokens**, `year` no es nulo y hay primer
   autor con `surname_key` no vacío. Si falta cualquiera de las tres, la fila no participa. Esto deja
   afuera los títulos genéricos cortos (`Editorial`, `Introduction`, `Book review`) y los registros
   sin autor, que son los que más falsos merges producen.
3. **Unicidad dentro del carril:** si en un carril dos o más ids comparten la clave, **ninguno** de
   ellos participa (es ambiguo: no se sabe cuál es el equivalente).
4. **Grupos entre carriles:** se agrupan las filas elegibles por clave. Un grupo une ids de
   carriles **distintos**; las clases se cierran por ids compartidos (un `doi:` presente en dos
   carriles puede unir dos grupos).
5. **Rechazo de la clase entera** (conservador: ante la duda, no hay equivalencia):
   - si contiene **dos o más ids `doi:` distintos** (dos DOIs distintos son dos trabajos, o un
     preprint y su versión publicada, que no se curan juntos sin decisión humana);
   - si contiene dos ids distintos del **mismo carril**;
   - si sus miembros tienen **`curation_status` distintos y más de uno de ellos tiene una decisión
     humana** (D3).
6. `class_id = MIN(id)`; `evidence = 'title_year_author'`.

Se compara el `curation_status` **efectivo**, no el historial de la provenance. Después de formarse
la clase, la sincronización iguala los estados, así que la clase es estable entre recálculos: una
decisión nueva en un carril se propaga y no la hace "conflictiva".

### D3 — Propagación: D2.2 por clase, sin pisar decisiones humanas al formarse

- **`_SYNC_CURATION_SQL` particiona por `COALESCE(e.class_id, c.id)`** (`LEFT JOIN
  paper_equivalences e ON e.id = c.id`) en vez de por `id`, y el conjunto de ids tocados se expande a
  todos los miembros de sus clases. La regla de quién gana no cambia: la decisión humana más reciente
  por `decided_at`; desempate `accepted` > `rejected` > `candidate`. El evento de provenance queda
  solo en el carril donde se decidió.
- **Una equivalencia nueva nunca pisa una decisión humana.** Si al formarse la clase dos miembros
  tienen decisiones humanas con estados distintos, la clase se descarta (D2 paso 5) y cada carril
  queda como está. Si solo uno tiene decisión humana, la clase se forma y esa decisión se propaga a
  los miembros sin decidir. Es más estricto que D2.2 para un DOI compartido, y es a propósito: un
  título igual es evidencia más débil que un DOI igual.
- **Si una equivalencia desaparece** (un título editado, una fila nueva que vuelve ambigua la clave),
  los estados ya sincronizados se quedan como están; solo deja de propagar las decisiones futuras.
- `is_seed` sigue siendo por carril (D2.2).

### D4 — Cuándo se recalcula

`DuckDBBackend._rebuild_equivalences()` lee `corpus` sin filtro de carril (segundo método del backend
que cruza carriles, junto a `lane_counts`), llama a `compute_equivalences` y reemplaza la tabla en una
sentencia. Corre **dentro del backend**, para que ningún camino pueda olvidarlo (la lección del Corte
2 de 0053, punto 7):

- al final de `_upsert_table`, `overwrite_corpus` y `add_paper`, **antes** de
  `_sync_curation_across_lanes`, que pasa a recibir también los ids de las clases nuevas o cambiadas;
- `apply_curation` **no** recalcula (la curación no cambia título, año ni autores), solo sincroniza;
- **atajo:** con un solo carril en el store no hace nada (el mismo `SELECT … LIMIT 1` que ya usa la
  sincronización);
- **población inicial:** si `store_meta` no tiene `equivalences_version = "1"`, `_setup()` la
  recalcula una vez y sella la clave. Cubre los stores 0.15.x (que pasan por la migración de 0054) y
  los de `dev` ya migrados a v4. **No sube `schema_version`**: la tabla se crea con
  `CREATE TABLE IF NOT EXISTS` como las demás hermanas y es derivada, así que perderla o vaciarla no
  pierde información.

`InMemoryBackend` no la implementa: un `Corpus` en memoria es mono-carril.

### D5 — Superficie: `read show` muestra los equivalentes

- **`read show --id <id>`** suma `data.equivalents`: lista **siempre presente** (vacía si no hay),
  aditiva sobre `schema="1"`, con un elemento por id equivalente:
  `{"id": "src:…", "providers": ["doaj"], "evidence": "title_year_author"}`. `providers` son los
  carriles donde existe ese id. El modo humano agrega una línea `Equivalentes: src:… (doaj)`.
- `service.reads.get_paper` la arma con un método nuevo del backend, `equivalents_of(id) ->
  list[dict]`, que lee `paper_equivalences` y `corpus`.

### MVP y diferido

**Entra en 0.16.0 (MVP):** D1–D5 tal cual: una sola evidencia (`title_year_author`), la tabla
derivada, la sincronización por clase, la población inicial y `read show`.

**Queda diferido** (cada punto, issue propio si el uso lo pide):

- **Evidencia por ids externos cruzados** (PMID, PMCID, arXiv, MAG): exige que OpenAlex (`ids.pmid`,
  `ids.mag`) y S2 (`externalIds.PubMed`, `.ArXiv`, `.MAG`) registren esos ids, un esquema de
  `engine` que no sea solo `Provider` y reglas de cierre transitivo entre dos evidencias. Es la
  evidencia más fuerte, pero hoy no hay datos.
- Equivalencias **dentro** de un carril (un `.bib` sin DOI y el mismo trabajo traído por OpenAlex en
  el mismo carril): es un problema de dedup, no de curación entre carriles.
- `status` con conteo de clases, la columna de equivalentes en `curate dump`, `read show --id` que
  resuelva un id de otro carril a su equivalente, y reportar en el envelope de la ingesta las clases
  descartadas por conflicto.
- Cachear la clave de título en una columna, si el recálculo completo se vuelve caro.

## Alternativas descartadas

- **Re-anclar la precedencia (`tt` antes que `src` para papers sin DOI).** Descartada por el PO:
  cambia ids, necesita otra migración y la identidad pasaría a depender de la calidad del título.
- **Solo "external_ids cruzados".** Hoy no hay datos (ver Contexto); en 0.16.0 no resolvería nada.
- **Título + año sin autor.** Más cobertura, pero los títulos genéricos del mismo año (reseñas,
  editoriales, "Presentación del dossier") son justo los falsos merges que 0053 D3 quiso evitar. El
  primer autor los corta a costa de algunos falsos splits (formas de nombre que no coinciden), que se
  ven y no hacen daño.
- **Fuzzy de título o de autor.** Descartado por el PO en 0053 D3 (falsos merges irreversibles,
  dependencia del orden de llegada). Una equivalencia es reversible, pero propaga curación, y esa
  curación propagada no se deshace sola.
- **Tabla de pares `(id_a, id_b)` con clausura en lectura.** Más flexible para varias evidencias,
  pero obliga a cada lectura a calcular componentes conexas. Con una sola evidencia, la tabla de
  clase es más simple y la sincronización queda en una sola sentencia.
- **Tabla editable por el usuario** (`curate link`/`unlink`). Útil para corregir falsos splits, pero
  es superficie nueva y otra fuente de verdad. Si hace falta, se suma después como otra `evidence`
  (`manual`).
- **Ante conflicto, aplicar D2.2 tal cual** (gana la decisión más reciente). Con evidencia débil
  pisaría una decisión humana explícita por una coincidencia de título.

## Consecuencias

- **(+)** Cierra 0053 R3 sin tocar ids, `CORPUS_SCHEMA`, el `corpus_hash` de cada fila ni la
  migración: aceptar un artículo DOAJ sin DOI lo acepta en OpenAlex si es el mismo título, año y
  primer autor.
- **(+)** Todo es derivado y determinista: se puede borrar la tabla y recalcularla.
- **(−)** Cobertura parcial por diseño: un nombre de autor escrito distinto, un año que difiere
  entre proveedores (online first vs. impreso) o un título traducido dejan la equivalencia sin
  formar. Son falsos splits: la curación no viaja, como hoy.
- **(−)** La sincronización por clase cambia `curation_status` en filas de otros carriles, y con
  eso el `corpus_hash` de esos carriles (lo mismo que D2.2 ya hace con un DOI compartido). `status`
  puede avisar *stale* tras curar en otro carril.
- **(−)** Costo por escritura: un recálculo completo O(n) sobre todos los carriles, con `_title_key`
  en Python. Con decenas de miles de filas sigue en el orden de un segundo; la caché de la clave
  queda diferida.
- **(=)** Contrato: `read show` suma `data.equivalents` (aditivo). El test guardarraíl de SQL crudo
  sigue verde porque el recálculo vive en `backends/`.

## DoD

**Código** (`coder`):

- [ ] `src/bib2graph/equivalence.py` (nuevo, núcleo puro): `surname_key`, `compute_equivalences`
      (D2), docstrings con la regla.
- [ ] `backends/duckdb.py`: DDL `paper_equivalences` en `_setup()`; `_rebuild_equivalences()` (D4) en
      `_upsert_table`/`overwrite_corpus`/`add_paper` antes de la sincronización; población inicial
      con `store_meta.equivalences_version`; `_SYNC_CURATION_SQL` particiona por clase y expande los
      ids tocados (D3); `equivalents_of(id)`.
- [ ] `service/reads.py::get_paper` + `cli/commands/read.py` (`show`): `data.equivalents` y la línea
      humana (D5).
- [ ] `docs/API.md` ya describe el contrato (§1.1 tabla `paper_equivalences`, §4.0 curación, §`read
      show`); el PR que lo implementa quita la marca "en implementación".

**Tests TDD mínimos:**

- `tests/unit/test_equivalence.py` (puro, tablas Arrow armadas a mano):
  - se unen: OpenAlex `src:W1` y DOAJ `src:D1` con `Café y complejidad` / `Cafe y Complejidad`,
    2019, `Edgar Morin` / `Morin, Edgar`; un `doi:` en OpenAlex y un `src:` de DOAJ sin DOI con la
    misma clave.
  - no se unen: año distinto; año nulo; sin autores; primer autor distinto; título de menos de 3
    tokens (`Editorial`); dos ids de DOAJ con la misma clave (ambiguo); dos `doi:` distintos con la
    misma clave; mismo carril.
  - conflicto: `accepted` humano en un carril y `rejected` humano en otro → sin clase; `accepted`
    humano y `candidate` → clase.
  - determinismo: misma entrada → misma tabla; `class_id = MIN(id)`; el orden de las filas de
    entrada no cambia el resultado.
- `tests/integration/test_equivalences_store.py`:
  - aceptar en `doaj` un artículo sin DOI → la fila equivalente de `openalex` queda `accepted`; el
    evento de provenance queda solo en `doaj`.
  - rechazar después en `openalex` → ambos `rejected` (D2.2 por clase).
  - conflicto previo a la equivalencia → ningún estado cambia.
  - store con un solo carril → `paper_equivalences` vacía y sin costo extra (no llama a la función
    pura).
  - población inicial en un store v4 sin `equivalences_version`; segunda apertura no recalcula.
  - `corpus_hash` de un carril sin cambios de curación es idéntico con y sin la tabla.
- `test_read_show_equivalents` (`--json`: lista vacía y con un elemento; modo humano).
- `test_no_sql_crudo_sobre_corpus_fuera_de_backends` sigue verde.

## Notas de implementación (2026-12-30)

- **Conflicto humano** se evalúa como "las decisiones humanas de la clase tienen estados efectivos
  distintos". Dos `accepted` humanos más un `candidate` **no** son conflicto (la lectura literal
  anterior lo descartaba sin motivo).
- La población inicial se sella con `store_meta.equivalences_version = "1"` (sin subir
  `schema_version`); `store_meta` deja de tener una sola clave.
- Tras recalcular, se sincronizan también los ids de clases nuevas o cambiadas, no solo los escritos.
- El recálculo es O(n) en Python sobre todo el carril en cada escritura multi-carril; su costo a
  escala se mide en la tanda de rendimiento de 0.17.0.
