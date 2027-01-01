# Referencia de comandos

`--source {openalex,s2,doaj}` y `--json` valen en casi todos los verbos (no se
repiten abajo). `b2g --workspace <ruta> <verbo>` apunta a otra investigación sin
moverte. Para cualquier flag, **`b2g <verbo> --help` es la fuente autoritativa**:
si algo de esta lista no coincide con el `--help` instalado, manda el `--help`.
Un test del repo exige que cada verbo y cada flag de la CLI aparezca en su
entrada de esta lista, y que aquí no haya flags que la CLI no tenga.

## Verbos (en el orden del flujo)

Calibrar y sembrar:

- `b2g init [TARGET]` — crea o adopta la investigación: `--name`.
- `b2g seed` — un modo: `--equation` | `--spec ecuacion.yaml` | `--from-bib x.bib`
  (`--resolve` trae DOI, abstract y referencias) | `--from-list refs.txt|.csv`
  (`--min-confidence`, default 0.85) | `--authors roster.csv` y/o
  `--institution <ROR>` | `--batch ecuaciones.tsv` (solo con `--preview`).
  Filtros: `--min-year` · `--max-year` · `--exclude` (no con `--native`) ·
  `--type article,review` · `--language es,pt` · `--native` (filtro crudo de
  OpenAlex; suma tipo/idioma/años) · `--max-results` (default 200; avisa si
  trunca) · `--label` (bloque de la ecuación) · `--email`. Calibrar:
  `--preview` (universo, conteos por año, top 10 por citas; no escribe pero
  usa la red: ~20 créditos de OpenAlex por ecuación o fila de `--batch`) ·
  `--windows 2016,2022` (cortes "desde AÑO") · `--offline` (solo traduce).

Salud y completar:

- `b2g status` — estado del lazo, conteos y bloque **salud**
  (`data.health`: % con referencias/abstract/DOI, % que entra a cada red, por
  idioma, duplicados probables).
- `b2g validate` — consistencia del store (exit 2 con issues). Cada issue trae
  los ids afectados y, para papers sin título, el `curate reject` listo para
  copiar.
- `b2g hydrate` — completa lo vacío desde OpenAlex: `--missing
  abstract,references,type,cited_by_count,…` (default todo) · `--scope`
  (default `active`) · `--preview` (cuenta sin red y estima requests) ·
  `--budget N` (tope de requests; lo que no entra sigue en la próxima corrida) ·
  `--email`.
- `b2g curate dedup` — versiones del mismo trabajo (preprint/publicado, v1/v2):
  `--preview` (default) · `--apply` (rechaza las no canónicas con
  `duplicado_de:<id>`) · `--threshold` (0.90) · `--year-window` (1) · `--by`.

Curar:

- `b2g curate dump` — `exports/curacion.csv` con `abstract`, `topics`, `tags`,
  `work_type`, `cited_by_count` (citas globales), `cited_by_in_corpus`:
  `--scope candidates|seeds|all` · `--out`. Re-dumpear conserva tus columnas y
  la `note`.
- `b2g curate apply <csv>` — aplica `decision` (y `tags` si la columna está),
  en lote con progreso: `--by`.
- `b2g curate accept` / `b2g curate reject` — `--ids` (id, DOI o `W…`) y/o
  selector: `--query` · `--year-gte` · `--year-lte` · `--language` · `--topic`
  (tópico/subfield a incluir; alias `--type`, NO es el tipo de obra) ·
  `--exclude-topic` (tópico a sacar; alias `--exclude-type`) ·
  `--min-citations` · `--by`.
- `b2g curate tag` — capas propias, ortogonales a la decisión: `--tag X` ·
  `--remove` · `--ids` y el mismo selector (`--query`, `--year-gte`,
  `--year-lte`, `--language`, `--topic`/`--type`, `--exclude-topic`/`--exclude-type`,
  `--min-citations`) ·
  `--by`.
- `b2g curate filter` — rechaza lo que NO cumple: `--year-gte` · `--year-lte` ·
  `--language` · `--topic`/`--type` · `--exclude-topic`/`--exclude-type` ·
  `--min-citations`.

Redes:

- `b2g chain` — `--direction backward|forward|both` (default `both`) ·
  `--depth 1` · `--max-citing` (default 50) · `--max-candidates` · `--preview` ·
  `--since 6m` (monitoreo) · origen acotado (excluyentes): `--ids` | `--top N` |
  `--scope` · `--budget N` (la próxima corrida sigue por las semillas que
  faltaban) · `--restart` (descarta ese avance) · `--materialize` con
  `--min-scent N` y/o `--max-candidates N` (el backward incorpora las
  referencias como candidatas) · `--email`.
- `b2g build` — `--scope active|all|accepted|seeds` (default `active`) · `--tag`
  (una capa) · `--spec` · `--min-weight` · `--max-citing` · `--thesaurus` ·
  `--out-dir` · `--email`.

Leer:

- `b2g read top` — `--top N` · `--kind` · `--scope` · `--by-community` (top
  `--k` de cada comunidad por PageRank intra-comunidad; usa la partición del
  último build si está al día).
- `b2g read refs` — base intelectual: referencias más citadas aún no
  incorporadas, consolidadas por DOI y versiones: `--top N` · `--scope` ·
  `--min-count` · `--no-network` · `--budget` · `--email`.
- `b2g read list` — `--query` · `--status` · `--seeds` | `--candidates` ·
  `--year` · `--tag` · `--type` (tipo de obra) · `--sort
  order|cited_by_count|year` · `--limit`.
- `b2g read show` — `--id` (id interno, DOI o `W…`).
- `b2g read stats` — `--group-by status|year|is_seed|language|provider|venue|`
  `author|institution|keyword|label|type` · `--limit`.

Exportar y cerrar:

- `b2g export` — `--format graphml|csv|arrow|bibtex` · `--scope` y `--tag`
  (arrow/bibtex) · `--network-type` | `--no-network` (arrow) · `--fields`
  (csv/graphml: `label,title,year,authors,keywords,abstract,n_references,`
  `work_type,cited_by_count,cited_by_in_corpus,venue,doi,url,is_seed,`
  `curation_status,community,degree_centrality,intra_community_pagerank`) ·
  `--out-dir`. Otro carril escribe `corpus.<carril>.<ext>`.
- `b2g snapshot create` — `--label` (nunca pisa; sin label, fecha y hash) ·
  `--out-dir`. Guarda también las etiquetas (`tags.parquet`).
- `b2g snapshot restore` — `--from-corpus <ruta>/corpus.parquet` (hace merge y
  devuelve las etiquetas).

Meta:

- `b2g schema` — JSON-schema del envelope y mapa código↔exit.
- `b2g skill add` — `--skill bib2graph|mapeo-estado-arte|all` · `--user` |
  `--project` · `--force` · `--provider`.
- `b2g skill providers` — dónde instala cada proveedor de agente.

## Store: migración y mensajes

- **Store de una versión anterior:** se migra solo al abrirlo, con cualquier
  comando (hoy schema v5: `work_type` y `cited_by_count`; sin reescribir filas,
  sin tocar curación, y la próxima `seed` sigue incremental). Antes de migrar
  copia el archivo a `library.duckdb.schema-v<N>.pre-v5.bak` y lo avisa una vez
  en stderr; sin espacio para la copia, no migra (exit 5). Una bib2graph más
  vieja ya no abre el store migrado: para volver atrás, usa el `.bak`
  (renombrado a `library.duckdb`). Después: `b2g hydrate --missing
  type,cited_by_count`.
- **"Más nuevo que el que entiende esta bib2graph"**: actualiza bib2graph.
- **Archivo de un DuckDB más nuevo** (exit 5, "No está bloqueado"): el mensaje
  trae la receta para convertirlo; no es un bloqueo, no esperes.
- **Bloqueado** (`StoreLockedError`): hay otro `b2g` o script con el store
  abierto. Espera a que termine (`windows.md`).
- **Red desactualizada:** `status` y `export` (todos los formatos de red) avisan
  si la red de `networks/` no corresponde al corpus actual; `b2g build` y
  reexporta. `networks/` guarda un solo carril: si `status` dice que tiene las
  redes de otro carril, ejecuta `b2g build --source <carril>`.
- Cualquier error inesperado sale igual como envelope `--json`
  (`error.code = INTERNAL_ERROR`, exit 1); rutea por `error.code`.

## Lo que todavía no existe (y el camino honesto hoy)

Pedidos frecuentes del uso real que **no** son comandos ni flags de esta
versión. No los inventes; usa el camino disponible y díselo al usuario.

| Necesidad | No existe | Camino actual |
|---|---|---|
| Sembrar muchas ecuaciones de una vez | `seed --batch` sin `--preview` | `--batch` solo compara; siembra cada una en serie con su `--label` |
| Matriz de solapamiento entre bloques | reporte por pares | `read stats --group-by label` (`papers_in_multiple_labels`) |
| Fundir duplicados en un solo registro | merge de versiones | `curate dedup --apply` rechaza las no canónicas (quedan trazadas) |
| Comunidad por paper en `read list` | columna de comunidad | `read top --by-community`, o `export --format csv --fields label,community` |
| Fusionar dos workspaces | un verbo de fusión | `snapshot create` en uno + `snapshot restore --from-corpus` en el otro |
| Otra partición (Leiden, barrido de γ) | flag de algoritmo en `build` | la skill `mapeo-estado-arte` (`b2g skill add --skill mapeo-estado-arte`) |
