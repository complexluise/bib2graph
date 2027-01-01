# 0070 — Deduplicar versiones del mismo trabajo con `curate dedup`

- **Estado:** Propuesta
- **Fecha:** 2026-12-31
- **Decidido por:** IA (coder), a partir del DoD de #441; pendiente de validación del PO.
- **Milestone:** 0.18.0.
- **Reutiliza:** [0026](0026-dedup-fuzzy-determinista.md) (dedup fuzzy determinista con
  `rapidfuzz`) y [0055](0055-equivalencias-papers-sin-doi-entre-carriles.md) (`_title_key`,
  `surname_key`, umbral de 3 tokens).
- **Origen:** [#441](https://github.com/complexluise/bib2graph/issues/441); hallazgos G4-6 y G2-8
  del inventario de investigaciones reales (b2g-qa).

## Contexto

El mismo trabajo entra al corpus como varias filas con ids distintos: el preprint de SSRN/NBER y el
artículo publicado (DOIs distintos, año ±1, título casi igual), las versiones v1/v2 de arXiv, o un
work que OpenAlex parte en varios registros. Tres investigaciones resolvieron esto con scripts
propios: `salario_minimo/consolidar.py` (48 duplicados, `difflib` > 0.9 y preferencia por la
versión con DOI, fuera de SSRN/RePEc, con abstract), `pensamiento-complejo/dedup.py` (por
`openalex_id`/DOI) y `cider/f_canon_consolidar.py` (apellido + primeras palabras del título, alias
a mano para traducciones).

Lo que ya había no cubre el caso: el dedup de la ingesta (ADR 0026) colapsa variantes de **autores y
keywords**, no de papers; las equivalencias de ADR 0055 unen ids **entre carriles** con clave exacta
(título + año + apellido) y descartan las clases con dos `doi:`, que es justo el caso preprint vs
publicado.

## Decisión

- **D1 — Subcomando `curate dedup`, transversal.** `--preview` (default) lista los grupos y no
  escribe; `--apply` rechaza las versiones no canónicas. No transiciona el `CycleState`. Opciones:
  `--threshold` (0.90), `--year-window` (1), `--by`, `--source`, `--json`.
- **D2 — Regla de agrupado (pura y determinista).** Función del núcleo
  `preprocessors.dedup.group_work_versions(records, *, threshold, year_window)`. Dos registros son
  versiones del mismo trabajo si:
  1. comparten `surname_key` del primer autor (bloqueo: se compara solo dentro del bloque);
  2. `|año_a − año_b| <= year_window`;
  3. tienen los mismos tokens numéricos/romanos en el título (`Part I` ≠ `Part II`);
  4. `rapidfuzz.fuzz.token_sort_ratio(_title_key(a), _title_key(b)) >= threshold * 100`.

  No son elegibles los registros sin año, sin primer autor o con título de menos de 3 tokens
  (`Editorial`, `Introduction`). Los grupos se cierran por transitividad (union-find). **Un grupo
  con dos DOIs distintos que no son de preprint se descarta entero**: dos publicaciones con DOI
  propio (artículo y capítulo, partes de una serie) no se adivinan. Solo entran los papers **no
  rechazados** del carril.
- **D3 — Canónico.** Se conserva, en este orden: la versión **no preprint**; con **DOI**; con
  **abstract**; ya **`accepted`**; el **año más reciente** (v2 sobre v1); el **id menor** como
  desempate. Preprint = DOI con prefijo de servidor de preprints o working papers (SSRN `10.2139`,
  NBER `10.3386`, arXiv `10.48550`, Research Square, bioRxiv/medRxiv, OSF, Preprints.org, TechRxiv,
  ChemRxiv, Zenodo) o venue que nombra SSRN, NBER, arXiv, RePEc, Research Square, `preprint`,
  `working paper` o `discussion paper`. Listas públicas: `PREPRINT_DOI_PREFIXES`,
  `PREPRINT_VENUE_MARKERS`.
- **D4 — `--apply` rechaza con nota.** Cada duplicado recibe un evento `rejected` cuyo `source` es
  `dedup:duplicado_de:<id canónico>` (campo ya existente del evento de provenance: sin cambio de
  schema). El canónico no se toca. Los duplicados que un humano había aceptado también se rechazan:
  `dedup --apply` es una decisión explícita, tomada después del preview que muestra el estado de
  cada versión. Una segunda corrida ya no ve los rechazados (idempotente).
- **D5 — La función de agrupado es reutilizable fuera del corpus.** Trabaja sobre dicts con `id`,
  `title`, `year`, `authors_raw` y, opcionales para el canónico, `doi`, `abstract`, `source`,
  `curation_status`. La consolidación del canon de referencias en `read refs` (#435, aún no
  existe) la usará para fundir los works que OpenAlex parte en varios ids.

## Consecuencias

- **No traduce:** el mismo trabajo en español y en inglés (Escobar 2008) no se detecta; la
  similitud de títulos traducidos ronda 60. Queda para una evidencia explícita (alias o ids
  externos), no para bajar el umbral.
- **Falsos negativos aceptados** a cambio de pocos falsos positivos: el umbral alto (0.90), el
  bloqueo por autor y la guarda de DOIs publicados dejan afuera casos dudosos; el preview los deja
  ver y `curate reject --ids` resuelve el resto a mano.
- **Costo:** O(n²) solo dentro de cada bloque de apellido; corpus de miles de papers en segundos.
- Cambio aditivo en la superficie pública (`docs/API.md`): subcomando nuevo del grupo `curate`, sin
  verbo nuevo de nivel superior (la poda de ADR 0037 se mantiene).
