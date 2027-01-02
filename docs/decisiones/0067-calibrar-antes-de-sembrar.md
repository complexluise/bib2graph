# 0067 — Calibrar antes de sembrar: preview con universo, lote de ecuaciones, tipo/idioma y etiquetas

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2026-12-31
- **Decidido por:** IA (coder), a partir del DoD de #438 y del punto de #437 sobre el tope de
  `--max-results`; pendiente de validación del PO.
- **Milestone:** 0.18.0.
- **Enmienda:** [0049](0049-fricciones-agente-native-287.md) #2 (`seed --preview` deja de ser solo
  traducción), [0030](0030-ecuacion-declarativa-corpus-ejemplo.md) (`EquationSpec` suma campos) y
  [0050](0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D1 (formato de `equation_id`; uso de
  `equations.label`).
- **Origen:** [#438](https://github.com/complexluise/bib2graph/issues/438),
  [#437](https://github.com/complexluise/bib2graph/issues/437) (hallazgos G4-7, G3-8, G4-8, G1-5,
  G1-4, G4-16, G2-10 del inventario de investigaciones).

## Contexto

En el uso real, antes de sembrar se calibraba la ecuación **fuera** de bib2graph: `curl` a mano
contra OpenAlex para leer `meta.count`, un `probar.py` que recorría 52 ecuaciones de un TSV y pedía
conteos por ventana de años (total, desde 2016, desde 2022) más el top por relevancia, y un
`count.py` con el top 5 por citas de tres variantes. `b2g seed --preview` solo traducía la
ecuación: no decía cuántos papers había ni cuáles.

El `EquationSpec` no admitía filtros de tipo ni de idioma (`extra="forbid"` → *"Extra inputs are
not permitted"*), así que quien los necesitaba escribía el filtro completo con `--native`
(`…,type:article|preprint,language:en|es|pt`). Las investigaciones con varias ecuaciones por
"pilar" no tenían forma de ver qué bloque trajo cada paper. Y `seed` llegaba al tope de
`--max-results` sin avisar: el corpus era una muestra y nadie lo sabía (199/200, 2000/2000).

## Decisión

- **D1 — `seed --preview` mide el universo.** Con un proveedor que declara la capacidad nueva
  `preview_count` (hoy solo `openalex`), el preview hace **dos requests** sobre el mismo filtro que
  usaría la siembra: `per_page=10&sort=cited_by_count:desc` (de ahí salen `meta.count` y el top 10)
  y `group_by=publication_year` (histograma por año). Las ventanas "desde AÑO" se derivan del
  histograma (`--windows 2016,2022`; default: hace 10 y hace 5 años) sin requests extra. No abre el
  store ni transiciona la FSM, y sigue funcionando sin workspace. `data` suma `counted`, `universe`,
  `by_year`, `windows`, `top`, `max_results`, `would_truncate` y `label`; si el universo supera
  `--max-results`, un `warning` lo dice. **`--offline`** conserva el preview anterior (solo
  traducción, sin red). Con `s2`/`doaj` el preview sigue siendo solo traducción (`counted=false`) y
  un `warning` nombra la capacidad que falta.
  **`--preview --batch ecuaciones.tsv`** compara varias ecuaciones en una corrida: TSV con
  encabezado cuyas columnas son campos de `EquationSpec` (`query` obligatoria; listas separadas por
  `|`; celda vacía o `-` = usar el flag del CLI o el default), `#` comenta. Un envelope con
  `data.batch = [<preview por ecuación>]`. `--batch` es un cuarto modo (excluyente con
  `--equation`/`--spec`/`--from-bib`) y exige `--preview`: sembrar en lote queda fuera.
  *Top por citas, no por relevancia:* `cited_by_count:desc` vale para cualquier filtro (también con
  `--native` sin `.search`), y responde "¿están los clásicos?"; `count.py` usaba el mismo orden.
- **D2 — Tipo e idioma como filtros de primera clase.** `--type`/`--language` (repetibles o
  separados por coma) y `types:`/`languages:` en el spec y en el TSV. Se traducen a predicados de
  OpenAlex separados por coma, **fuera** del `title_and_abstract.search`: `type:article|preprint`,
  `language:es|pt` (OR dentro de cada uno). **`--native` deja de ignorar flags en silencio:**
  `--type`/`--language`/`--min-year`/`--max-year` se agregan al filtro nativo como predicados
  separados por coma (`from_publication_date:`/`to_publication_date:`; no tocan la ecuación), y
  `--exclude` con `--native` es un error (exit 1) porque iría dentro del `.search` que escribe el
  usuario. Antes `--native` ignoraba años y exclusiones sin avisar. Validación de forma, no lista cerrada (OpenAlex suma tipos): tipos `^[a-z][a-z-]*$`,
  idiomas ISO 639-1 de dos letras; se normalizan a minúscula. Son parte de la capacidad
  `seed_filters`: con `s2` o `doaj` fallan con `DependencyError` (exit 3) antes de tocar la red.
  En DOAJ el idioma se filtra escribiéndolo en la query Lucene nativa
  (`bibjson.language:…`); S2 no tiene filtro de idioma. `params_json` de la ecuación suma `types`
  y `languages`. Con `--spec`, un flag dado explícitamente gana sobre el campo del YAML (antes los
  flags se ignoraban en silencio en ese modo).
- **D3 — `equation_id` con microsegundos.** `eq-<YYYYMMDDTHHMMSSffffff>` (UTC), generado por
  `sources.base.new_equation_id` en los tres proveedores. Dos siembras en el mismo segundo
  compartían id: el upsert de `equations` pisaba la etiqueta de la primera y su procedencia quedaba
  atribuida a la segunda. El prefijo `eq-` (lo único que leen la migración de procedencia y los
  consumidores) no cambia; los ids viejos siguen válidos.
- **D4 — Aviso de tope (#437).** `SeedResult.universe` trae el tamaño del universo que reporta el
  proveedor en la 1.ª página (`meta.count` en OpenAlex, `total` en S2/DOAJ). `seed` suma
  `data.universe`, `data.max_results` (tope efectivo) y `data.truncated`: con universo conocido,
  `universe > max_results`; sin él, lo traído llegó al tope. Si `truncated`, un `warning` dice
  cuánto se trajo de cuánto y cómo seguir.
- **D5 — Etiquetas por ecuación.** `seed --label <bloque>` (y `label:` en el spec) guarda la
  etiqueta en la columna `equations.label` que ya existía (ADR 0050 D1). **`read stats --group-by
  label`** cuenta los papers del carril por etiqueta siguiendo `provenance.equation_id →
  equations.label`: un paper traído por dos bloques suma en ambos (la suma de `groups` puede superar
  `total`) y `data.papers_in_multiple_labels` cuenta cuántos; `key = null` = ninguna ecuación
  etiquetada lo trajo (chain, `--from-bib`, ecuación sin etiqueta). `--label` con `--from-bib` →
  exit 1 (no hay ecuación que etiquetar).

## Consecuencias

- **BREAKING de comportamiento para `--preview`:** sin `--offline` ahora hace red (dos requests por
  ecuación) y puede fallar con exit 4 (429/401 sin key). Un agente que usaba el preview para razonar
  la query sin red tiene que pasar `--offline`.
- **BREAKING de comportamiento para `--native`:** con `--min-year`/`--max-year` trae menos papers
  (el filtro ahora se aplica) y con `--exclude` falla en vez de ignorarlo.
- Aditivo sobre el envelope (`schema="1"` intacto): campos nuevos en `data` de `seed` y de
  `read stats --group-by label`; exit codes sin cambios.
- `probar.py`/`count.py` quedan reemplazados por `b2g seed --preview --batch`. El reporte de
  solapamiento entre bloques más allá de `papers_in_multiple_labels` (matriz por pares) queda fuera.
- Sin bump de `schema_version` del store: `equations.label` ya existía.

## Alternativas descartadas

- **Un verbo nuevo (`b2g probe`/`count`).** Contra la poda de superficie (ADR 0037); calibrar es el
  paso previo de `seed` y vive en su `--preview`.
- **Preview por defecto sin red y `--count` para medir.** El DoD pide el universo en el preview; la
  forma barata (solo traducir) sigue a un flag de distancia.
- **Ventanas con una request cada una** (como `probar.py`). El `group_by` da el histograma en una
  sola request y cualquier ventana sale de ahí.
- **Lista cerrada de tipos de OpenAlex.** Se desactualiza cuando OpenAlex suma tipos; un tipo
  inexistente da 0 resultados, que el preview muestra.
