# 0065 — Comunidad y metadatos por nodo en los exports, `read top --by-community` y más `read stats --group-by`

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2026-12-31
- **Decidido por:** hallazgos G2-5, G4-10, G3-11, G3-16, G3-17 y G4-14 del inventario de
  investigaciones reales ([#436](https://github.com/complexluise/bib2graph/issues/436); evidencia en
  un inventario de uso real, local y no versionado). Nombres de flags y campos, el orden de
  los grupos y la regla de partición de `--by-community` son **síntesis de la IA**; van en
  `registro-ia.md` (0065.x) para que el PO los valide.
- **Milestone:** 0.18.0. Aditivo: `schema="1"` intacto; el Arrow del corpus no cambia.
- **Extiende:** [0052](0052-red-tipada-en-arrow-corpus.md) D3 (`intra_community_pagerank`, ahora también
  en los exports de red y en `read top`) y [0057](0057-scope-del-build-en-arrow-y-stats-por-idioma-proveedor.md)
  D2 (`read stats --group-by`).
- **Relacionada con:** [0021](0021-cli-agente-native-contrato.md) (contrato CLI),
  [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) D2.3 (una red = un carril),
  [0056](0056-build-excluye-rechazados-scope-active.md) D2 (sello `networks/.scope`).

## Contexto

En las investigaciones revisadas casi todos terminaron abriendo `library.duckdb` con scripts propios
para lo que los exports no daban:

- **G2-5 / G4-10.** "La comunidad solo está en el GraphML": para figuras y análisis por comunidad
  cruzaron el GraphML con el corpus a mano (`fig6_v*.py`, `c2.py`, `generate_figures.py`). El
  `nodos.csv` del export de red ya traía `community` y parte de los metadatos de `decorate`, pero el
  título venía **truncado a 60 caracteres** (el `label`), sin `abstract` ni nº de referencias.
- **G3-17.** Abstracts y nº de referencias en lote sin abrir la base (`muestra_ampliada.py`).
- **G3-11.** "Top por comunidad": los centrales de cada comunidad, con una métrica comparable entre
  comunidades de distinto tamaño. La métrica ya existe (`intra_community_pagerank`, ADR 0052 D3) pero
  solo vive en el Arrow.
- **G3-16 / G4-14.** Descriptivos por autor, institución, keyword, revista y tipo
  (`analyze_corpus.py`, `data_quality_report.json`).
- **G2-14.** Dos particiones conviviendo (la de `build` y otra recomputada): un análisis por comunidad
  tiene que usar la misma partición que viaja en el export.

## Decisión

### D1 — Metadatos por nodo en los exports de red (`graphml`/`csv`)

`export --format graphml|csv` sigue releyendo `networks/<kind>/network.graphml`, y **antes de
serializar** completa cada nodo:

| Campo | Redes | Origen |
|---|---|---|
| `title` | paper (`bibliographic_coupling`, `cocitation`) | corpus: título **completo** |
| `n_references` | paper | corpus: `len(references_id)` (`0` si vacío) |
| `abstract` | paper | corpus; **solo si se pide con `--fields`** (pesado) |
| `intra_community_pagerank` | toda red con `community` | PageRank en el subgrafo de la comunidad del nodo (ADR 0052 D3) |

Siguen los atributos de `decorate`: `label`, `year`, `authors`, `keywords`, `venue`, `doi`, `url`,
`cited_by_count`, `is_seed`, `curation_status`, `community`, `degree_centrality`.

- Los metadatos salen del **carril de la red** (`networks/.provider`; sin sello, el de la investigación),
  no del `--source` pedido: los ids de nodo son de ese carril.
- `title`/`abstract` se limpian de caracteres de control que XML 1.0 no admite (un abstract con `\x0b`
  dejaba un GraphML ilegible).
- Si el store no se puede abrir, el export sale igual con los atributos del build y un **warning**.
- El Arrow del corpus **no cambia**: ya trae `title`, `year`, `authors_raw`, `keywords_id`, `abstract`,
  `references_id` y, con red, `community_id` + `intra_community_pagerank` (ADR 0052). BibTeX no lleva
  comunidad.

### D2 — `export --fields a,b,c` (solo `csv`/`graphml`)

- Catálogo cerrado (`exporters.node_fields.NODE_FIELDS`): `label, title, year, authors, keywords,
  abstract, n_references, cited_by_count, venue, doi, url, is_seed, curation_status, community,
  degree_centrality, intra_community_pagerank`. `id` se acepta y se ignora (siempre va primero).
- **CSV:** `nodos.csv` = `id` + los campos **en el orden pedido**; celda vacía si el nodo no tiene el
  atributo (p. ej. `title` en una red de autores). `aristas.csv` no cambia.
- **GraphML:** quedan solo esos atributos de nodo **más `label`** (Gephi lo usa de etiqueta).
- Sin `--fields`: todo lo presente **menos `abstract`** (comportamiento previo + los campos nuevos de D1).
- Campo desconocido, lista vacía o `--fields` con `arrow`/`bibtex` → `USAGE_ERROR` (exit 1).
- El envelope suma `data.fields` (lista pedida, `null` sin el flag).

### D3 — `read top --by-community [--k N]`

- Flag aditivo: `central` y `cocitation` no cambian; `data` suma:
  - `by_community`: `[{community, size, top: [{id, title, year?, intra_community_pagerank,
    degree_centrality}]}]`, top `k` (default 5) por `intra_community_pagerank` desc (id asc en empate),
    ordenado por `size` desc y `community` asc. Comunidades de **un nodo** no se listan.
  - `singletons`: cuántas comunidades de un nodo se omitieron.
  - `partition`: `{source, algo, resolution, n_communities}`.
- **Qué partición (G2-14):** la del último `b2g build` (`source: "build"`) si la cache es del carril
  consultado, no está stale y se selló con el mismo `--scope`; si no, se recomputa como `get_network`
  (`source: "recomputed"`, Louvain seeded por `corpus_hash`). Así, con build al día, `community` coincide
  con la del `nodos.csv`/GraphML/Arrow.
- `--k` < 1 → error de uso (exit 1); `get_top(k<=0)` desde Python → `DataError`.

### D4 — `read stats --group-by venue|author|institution|keyword` + `--limit`

- `venue` = `Col.SOURCE` (un valor por paper).
- `author`, `institution`, `keyword` son **multivaluadas**: un paper cuenta **una vez por valor** (la suma
  de `count` puede superar a `total`). La clave es el id (`authors_id[i]`, `institutions_id[i]`,
  `keywords_id[i]`) y, si falta, el nombre alineado; `label` = nombre legible (`authors_raw[i]`,
  `institutions_raw[i]`; `keyword` no lleva `label`, la clave ya es legible).
- Esas cuatro se ordenan por `count` desc y clave asc; el grupo `key = null` (papers sin valor) va
  **al final**. Las dimensiones previas mantienen su orden por clave.
- `total` = papers del carril. `data` suma `n_groups` (grupos antes de `--limit`) y `multi_valued`.
- `--limit N` (≥ 1) recorta los grupos tras ordenar, para cualquier dimensión.

### Fuera de alcance: `--group-by type`

El tipo de obra (`article`, `book`…) se pide a OpenAlex pero **no se guarda**: no hay columna canónica
en `CORPUS_SCHEMA`. Agregarla es un cambio de schema con migración de store y contrato del Arrow (§1.7);
queda para un issue aparte. `read stats` no ofrece `type` hasta entonces.

## Alternativas descartadas

- **Poner `title`/`abstract` en `decorate`** (y así en `networks/`): agranda cada `network.graphml` del
  build (abstracts) y mezcla lo que la red necesita con lo que el lector quiere exportar. Completar al
  exportar deja `networks/` como estaba.
- **Un formato nuevo de corpus en CSV** (`--format corpus-csv`): otro formato para lo que el `nodos.csv`
  ya cubre; la tabla del corpus completo, con comunidad, ya es el Arrow.
- **`read communities` como subcomando nuevo** (G4-10): el ranking por comunidad es una vista de `read
  top`; un flag no suma verbos (ADR 0037).
- **Recomputar siempre en `--by-community`**: con un `build --resolution` distinto del default, la
  partición de `read top` no coincidiría con la del export (G2-14).
- **Agrupar autores por nombre**: parte a un autor con variantes de nombre y junta homónimos; el id es la
  identidad y el nombre va como `label`.

## Consecuencias

- **(+)** El `nodos.csv` alcanza para figuras y análisis por comunidad sin abrir `library.duckdb`.
- **(+)** `read top --by-community` da los representantes de cada comunidad con la partición del export.
- **(+)** Descriptivos por autor/institución/keyword/revista sin scripts.
- **(−)** El export de red abre el store (lectura) para los metadatos; sin store, sale sin ellos y avisa.
- **(−)** `read top --by-community` puede construir la red una vez más cuando la cache no sirve.
- **(=)** Aditivo: columnas y claves nuevas; ninguna cambia de significado.

## DoD

- [x] `exporters/node_fields.py` (catálogo, `parse_fields`, `enrich_paper_nodes`,
      `add_intra_community_pagerank`); `CsvExporter`/`GraphMLExporter` con `fields`.
- [x] `cli/commands/export.py`: enriquecimiento, `--fields`, `data.fields`.
- [x] `service/reads.py`: `get_top(by_community, k)`, `corpus_stats(limit)` y dimensiones nuevas;
      `cli/commands/read.py`: `--by-community`, `--k`, `--limit`.
- [x] `docs/API.md` (§`export`, §`read`, §0.1, §9).
- [x] Tests: `tests/unit/test_export_comunidad_436.py`.
