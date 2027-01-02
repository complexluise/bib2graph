# 0077 — Curación coherente: selector sin acentos, duplicados con una sola definición, CSV de Excel, etiquetas que viajan

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2027-01-01
- **Decidido por:** IA (coder), a partir de las simulaciones pre-release de 0.18; pendiente de
  validación del PO.
- **Milestone:** 0.18.0.
- **Precisa:** [0066](0066-panel-de-salud-del-corpus-en-status.md) (panel de salud),
  [0070](0070-dedup-versiones-del-mismo-trabajo.md) (`curate dedup`),
  [0069](0069-curacion-rica-etiquetas-topicos-lote-snapshot.md) (etiquetas y CSV de curación),
  [0067](0067-calibrar-antes-de-sembrar.md) D5 (etiqueta de ecuación),
  [0065](0065-comunidad-y-metadatos-por-nodo-en-exports-y-lecturas.md) (metadatos por nodo) y
  [0052](0052-red-tipada-en-arrow-corpus.md) (Arrow del corpus).
- **Origen:** simulaciones pre-release de 0.18 (escenarios de uso real en español y portugués),
  hallazgos S-4, S-5, S-6, S-7, S-13, S-15 y S-22.

## Contexto

Las simulaciones recorrieron el ciclo completo con corpus en varios idiomas. La curación funcionaba, pero
con costuras que hacían perder datos o confianza:

- **S-4.** la misma palabra con y sin tilde (`--query economia` vs `--query economía`) devolvía conjuntos muy distintos. El selector comparaba
  con `lower()`, así que un `curate reject --query` dejaba afuera las variantes con o sin tilde.
- **S-5.** El panel de salud (ADR 0066) contaba 20 papers en 8 grupos de "duplicados probables"
  (clave de título exacta, sin mirar autor ni año: títulos genéricos de otros autores caían juntos);
  `curate dedup` (ADR 0070), el verbo que los resuelve, veía 3 grupos.
- **S-6.** La etiqueta de la ecuación (`seed --label`) vive en la tabla lateral `equations`, pero
  `EquationRef` no la llevaba: tras `snapshot create` + `restore`, `read stats --group-by label`
  daba todo `None`.
- **S-7.** Excel con configuración regional es-ES guarda el CSV con `;`. `curate apply` lo leía con
  coma y decía que faltaban `id` y `decision`, que sí estaban. Y `curate dump` salía sin BOM, así
  que Excel mostraba los acentos rotos.
- **S-13.** Las etiquetas de curación (ADR 0069) recortaban exports con `--tag`, pero no salían en
  ninguno: ni columna en el Arrow ni campo en `--fields`.
- **S-15 / S-22.** El modo humano imprimía `None` (`→ None` en el preview de redes de un carril
  sin citas; grupos `None: N` en `read stats`), y `read stats --group-by language --limit 2` daba los
  dos primeros idiomas por orden alfabético, no los más frecuentes.

## Decisión

- **D1 — `--query` no distingue mayúsculas ni acentos (S-4).** `_text.text_contains` compara
  `fold_text` de ambos lados: `casefold` → NFKD → sin marcas combinantes → `casefold`. Es el único
  criterio del selector: `read list --query` y `curate accept|reject|tag --query` lo usan.
- **D2 — Un solo "duplicado probable" (S-5).** `status.data.health.probable_duplicates` se calcula
  con `preprocessors.dedup.group_work_versions` y los defaults de `curate dedup` (umbral 0.90, año
  ±1) sobre el scope `active` (= los no rechazados que mira `curate dedup`). Se reemplaza la clave de
  título de ADR 0066. El bloque pasa a `{groups, papers, duplicates, fix_command}`:
  `groups`/`duplicates` son los `groups_count`/`duplicates_count` de `curate dedup`; `papers` = papers
  en algún grupo; `fix_command = "b2g curate dedup"` (o `null`). El modo humano dice cuántos sobran y
  con qué comando revisarlos y resolverlos. Lee solo 8 columnas del carril y agrupa por apellido del
  primer autor, así que sigue siendo apto para stores grandes.
- **D3 — `EquationRef.label` (S-6).** Campo aditivo `label: str | None = None`. `DuckDBStore.load`
  lo llena desde `equations.label`, el manifest del snapshot lo sella y `restore` lo re-persiste. Un
  manifest anterior (sin el campo) restaura sin etiqueta, como antes.
- **D4 — CSV de curación tolerante y Excel-friendly (S-7).** `curate apply` (y la relectura del CSV
  previo en `curate dump`) detecta el separador en el encabezado: el más frecuente entre coma, `;` y
  tabulador (coma si no hay ninguno). Quita el BOM de los nombres de columna. Si faltan `id`/`decision`,
  el error dice el separador usado y las columnas que encontró. `curate dump` escribe con BOM UTF-8
  (`utf-8-sig`), como los CSV de `export`. Un lector `utf-8` estricto ve `﻿id` como primera
  columna: hay que leerlo con `utf-8-sig` (pandas: `encoding="utf-8-sig"`).
- **D5 — Las etiquetas salen en los exports (S-13).** `tags.with_tags_column` agrega `tags`
  (`list<string>`, ordenada, `[]` si no hay) al Arrow del corpus (`export --format arrow`). En los
  exports de red, `tags` es un campo más del catálogo `--fields` (`NODE_FIELDS`) y un atributo por nodo
  (`"contraste | nucleo"`, ausente si no hay). Sin `--fields` sale con el resto. BibTeX no cambia.
  Es aditivo: el Arrow no toca las 19 columnas que lee el consumidor programático (ADR 0050).
- **D6 — Lecturas sin `None` y `language` por frecuencia (S-15, S-22).** `read stats --group-by
  language` ordena por `count` desc (null al final), como `venue`/`type`/multivaluadas. En modo humano
  el grupo `key = null` se nombra (`(sin idioma)`, `(sin etiqueta de ecuación)`, `(sin tipo: …)`,
  `(sin dato)`), y una red vacía del preview de `status` sin comando de arreglo dice "el proveedor del
  carril no trae ese dato" en vez de `→ None`. El JSON no cambia (`key: null`, `fix_command: null`).

## Consecuencias

- Los conteos de `status` y `curate dedup` coinciden; el panel deja de marcar títulos genéricos de
  obras distintas. Papers sin autor o sin año no se agrupan (misma limitación que `curate dedup`).
- `--query` puede seleccionar más papers que antes (variantes con/sin tilde). Es el comportamiento
  buscado; un `curate reject --query` conviene previsualizarlo con `read list --query`.
- Los scripts que leían `curacion.csv` con `utf-8` estricto tienen que pasar a `utf-8-sig`.
- El Arrow del corpus gana una columna al final; los consumidores que seleccionan columnas por
  nombre no se enteran.
- `probable_duplicates` cambia de semántica (antes: clave de título exacta) y gana dos campos. El
  nombre del bloque se conserva.
