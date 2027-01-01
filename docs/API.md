# API — superficie pública de bib2graph

> Contratos de las costuras y del núcleo: el "producto" que ve quien la integra o la extiende.
> Son **bocetos de interfaz** (firmas + docstrings), no la implementación: el código es la fuente de
> verdad última y este doc describe el contrato que ese código cumple. Diseño de fondo en
> [`ARCHITECTURE.md`](ARCHITECTURE.md); método en `Notas/metodología.md`.
>
> El `Corpus` es una **tabla Arrow validada con Pydantic v2** (ADR
> [0006](decisiones/0006-tabla-canonica-y-networkspec.md)) respaldada por un **`TabularBackend`**
> (`InMemoryBackend` puro / `DuckDBBackend` por defecto; ADR
> [0015](decisiones/0015-corpus-tabular-backend.md)); `Paper`/`Author`/`Keyword`/`Institution` son
> **vistas derivadas**, no tipos. El estado del lazo (`CycleState`) vive en el backend persistente (ADR
> [0016](decisiones/0016-maquina-estados-lazo.md)). El contrato `Source` separa **mínimo universal vs
> enriquecimiento opcional** (ADR [0018](decisiones/0018-source-agnostico-calidad.md)). El **producto
> no usa IA generativa** (ADR [0022](decisiones/0022-producto-sin-ia-generativa.md)): la asistencia del
> forrajeo es estructura bibliométrica determinista (*information scent*).
>
> La superficie pública —núcleo, costuras, capa de servicios neutral `service/`, y el **CLI de 10
> verbos** (ADR [0037](decisiones/0037-superficie-cli-10-verbos-ciclo.md)/[0038](decisiones/0038-destino-verbos-huerfanos-0037.md))—
> está **construida**; lo marcado **`futuro`** está declarado pero no implementado (no falsamente
> prometido). Las firmas de abajo se verifican contra `src/bib2graph/`.

## Convenciones

- Tipado estático en todas las firmas públicas. Las costuras se definen como `Protocol` o ABC.
- **Funciones puras** en el núcleo (proyectores, analizadores, preprocesador): sin red, sin
  estado global. El estado (biblioteca viva + `LoopState`) vive en el backend persistente
  (`DuckDBBackend`), no en la sesión.
- Estado de implementación: **`v1`** vs **`futuro`** (declarado, NO implementado — marcado como
  tal, no falsamente prometido; lección 5 de v0).

### Convenciones del CLI agente-native (ADR 0010 / 0021)

El CLI `b2g` (paquete `bib2graph.cli`, **único** entry point `b2g = "bib2graph.cli:main"`) cumple el
contrato del ADR [0021](decisiones/0021-cli-agente-native-contrato.md). Cada subcomando lleva `--json`
(envelope estable/versionado, también activable con **`B2G_JSON=1`**, ver §Envelope JSON) y exit codes
(`0` éxito · `1` uso (B2GError `UsageError`) · `2` datos (`DataError`; también errores de parseo de
Click tras la enmienda 2026-10-11 #283, re-canalizados como envelope en modo JSON) · `3` dependencia ·
`4` red · `5` store/snapshot corrupto o bloqueado). Una excepción **inesperada** (bug) también respeta
el canal: con `--json` sale un envelope `ok:false`, `error.code="INTERNAL_ERROR"`, exit 1, y el
traceback va a stderr; si el lector cierra el pipe del stdout (`b2g … --json | head`) el proceso sale
con exit 1 sin traceback (ADR [0063](decisiones/0063-pulido-cli-y-envelope-ante-errores-inesperados.md)).
La salida (envelope o texto) es siempre UTF-8, aun con la consola en cp1252.
**Sin estado entre invocaciones:** el estado vive en el `library.duckdb` del **workspace** (opción global
**opcional** `--workspace`; `--store` fue eliminada en #75).

**Superficie — 11 verbos del ciclo + `skill` + `schema` = 13 registros exactos** (ADR
[0037](decisiones/0037-superficie-cli-10-verbos-ciclo.md)/[0038](decisiones/0038-destino-verbos-huerfanos-0037.md)/[0039](decisiones/0039-skill-comando-meta-distribucion.md)/[0045](decisiones/0045-cerrar-tres-grietas-agent-native.md)).
La superficie mapea 1:1 el ciclo (*más es menos*); el conteo es **verificable contra `b2g --help`** (13
comandos de nivel superior, ni uno más):

- **11 verbos del ciclo:** `init`, `seed`, `chain`, `hydrate`, `curate` (grupo), `build`, `read`
  (grupo), `export`, `snapshot` (grupo), `status`, `validate`. (El par EXPORT/SNAPSHOT cuenta como uno;
  ADR 0037; `hydrate` por ADR [0068](decisiones/0068-sembrar-desde-listas-autores-institucion-e-hidratar.md).)
- **3 grupos noun-verb:** `read {list,stats,show,top,refs}`, `curate {dump,apply,accept,reject,tag,filter,dedup}`,
  `snapshot {create,restore}`. Un grupo **sin subcomando** imprime ayuda y sale **exit 0**; el `command`
  del envelope usa la **ruta completa** (`"read list"`).
- **2 comandos meta** fuera de los verbos del ciclo (no son pasos del ciclo; ni FSM ni workspace):
  **`skill`** (grupo `{add,providers}`; ADR 0039, ADR 0046 #193) y **`schema`** (ADR 0045 #260, ver
  §`schema`). Un grupo `skill` **sin subcomando** imprime ayuda y sale **exit 0** (como los demás grupos).

**Retirado en `0.12.0` (BREAKING, #207, ADR 0038 P1 ejecutado):** los **9 verbos planos deprecados**
—`accept`, `reject`, `filter`, `inspect`, `monitor`, `networks`, `enrich`, `restore`, `resolve`— ya
**no se registran** (invocarlos da el error estándar de Click `No such command`). Su lógica vive en las
formas canónicas del ciclo (ver tabla en §Formas canónicas de los verbos retirados). También se
retiraron el **entry-point legado `bib2graph`** (queda solo `b2g`), el flag **`build --corpus-scope`**
(queda `build --scope`, hoy con default `active`) y el módulo `cli/_deprecation.py`. **`thesaurus` nunca fue
alias: se retiró por completo** (su capacidad es `build --thesaurus`, #164).

**`status`** expone el ciclo: estado actual del FSM (`SEEDED/FORAGED/FILTERED/BUILT/MONITORED`, dominio
en `bib2graph.cycle`), `transitions_available` (solo **verbos reales** del CLI, `cycle.CLI_VERBS`:
re-sembrar = `seed`, curar = `curate`, leer = `read`; ADR
[0063](decisiones/0063-pulido-cli-y-envelope-ante-errores-inesperados.md)), `curation_available` (`accept`/`reject` siempre
disponibles, curación transversal), `round` (contador de ronda con `reseed`), conteos por
`curation_status`, `workspace: {root, source}` (el bloque hoy es **universal** en los comandos del
ciclo, ADR 0045 #259 — ver §Envelope), `migration_v4_conflicts` (hasta 10 ids con conflicto de curación de la
migración v3→v4 aún no re-decididos, ADR 0054) + `migration_v4_conflicts_total` (total real, aditivo),
`store_schema_version` (versión del `library.duckdb` en `store_meta`, §4.0; no confundir con
`workspace.json.schema_version`, que versiona el formato del manifest del workspace; ADR
[0059](decisiones/0059-snapshot-de-workspace-estado-y-fusion-v4.md) D2), `networks_cache_stale: bool` (+ `warnings` accionable
cuando la cache de `networks/` quedó obsoleta: compara contra el hash del carril sellado **filtrado por
el scope sellado** en `networks/.scope`, o `all` si la cache no lo tiene; 0.16.0, ADR
[0056](decisiones/0056-build-excluye-rechazados-scope-active.md); solo se evalúa si el carril consultado
con `--source` es el sellado en la cache, #357 — avisa, NO regenera; desde 0.16.0 también avisa de los
papers en los que la migración v3→v4 juntó decisiones humanas en conflicto, hasta que se re-deciden,
ADR [0054](decisiones/0054-normalizador-unico-doi-migracion-v4.md), §4.0), `networks_provider` (carril
sellado en `networks/.provider`, o `null` sin cache; aditivo; con `warning` si el carril consultado tiene
papers y **no** es el de la red en disco, porque un build de otro carril pisó `networks/`: "networks/
tiene las redes del carril '<sellado>' … Ejecuta 'b2g build --source <consultado>' …"), `referenced_not_fetched` (nº de
IDs que el backward chaining observó sin materializar; §4/§5) y **`equations`** (lista de las
ecuaciones registradas en el store, leída de `backend.load_equations()`; QA 0.14.0 #2, ADR 0050 D1):
cada entrada es `{equation_id, raw_query, engine, created_at}`; **siempre presente** (`[]` si no hay
ecuaciones, sin romper). En modo humano se imprime la sección **"Ecuaciones registradas (N):"**. Así
la procedencia deja de ser invisible (antes solo se veía en la metadata del `.arrow` exportado) **sin
agregar un verbo** (es estado, no una acción — ADR 0037). Todos campos aditivos, `schema="1"`
intacto. **`validate`** chequea la consistencia del workspace (read-only).

**`status.data.health`** (ADR [0066](decisiones/0066-panel-de-salud-del-corpus-en-status.md), #437):
salud y cobertura del carril sobre el scope **`active`** (lo que `build` proyecta por defecto),
calculada con SQL agregado (`service.reads.corpus_health`, sin cargar el corpus). Campos: `scope`,
`total`; `with_references`, `with_abstract`, `with_doi` como `{n, pct}` (`pct` con un decimal);
`probable_duplicates: {groups, papers, duplicates, fix_command}` = **la misma definición que `curate
dedup`** (`group_work_versions` con sus defaults: título difuso + primer autor + año ±1; ADR [0077](decisiones/0077-curacion-coherente-selector-csv-etiquetas-en-exports.md)):
`groups` y `duplicates` coinciden con `groups_count`/`duplicates_count` del preview de `curate dedup`,
`papers` = papers en algún grupo y `fix_command` = `"b2g curate dedup"` (o `null` sin grupos); solo informa; `networks: {<kind>: {n, pct}}` = papers que aportan ≥1 arista a cada
red, con los predicados de `build_preview` (`cocitation` cuenta semillas y lleva `base: "seeds"`);
`by_language: [{language, total, with_references, with_abstract, with_doi,
in_bibliographic_coupling}]`, de mayor a menor (`language: null` = sin idioma). En modo humano,
sección "Salud del corpus (scope active, N papers):" con los 5 idiomas más grandes.

**Carriles en `status`/`validate`** (ADR 0053 D2.3, Corte 3b). Ambos toman **`--source`** y ecoan
`data.provider`. En `status`, `total_papers`, `counts_by_status`, `build_preview`, `readiness` y
`equations` son **del carril activo** (`--source` o `workspace.json.source`); el bloque aditivo
**`data.providers = {<carril>: <n_papers>}`** cuenta **todo** el store (un `GROUP BY provider`, vía
`DuckDBBackend.lane_counts()`; `{}` si está vacío; no es una vista unificada). En modo humano se
imprime "Papers por proveedor: …". La **staleness** de `networks/` se evalúa contra el carril
**sellado** en `networks/.provider` (no contra el pedido, para no dar falsos *stale*), y el warning
nombra ese carril y sugiere `b2g build --source <carril>`. Si `--source` consulta **otro** carril que el
sellado, no se evalúa la staleness (`networks_cache_stale=false`, #357), pero si ese carril tiene
papers se avisa que `networks/` tiene las redes de otro carril (`data.networks_provider`). Una cache sin `.provider` (anterior a #253)
se asume del carril de `workspace.json.source`; un `.provider` con un valor desconocido → `DataError`
exit 2. `validate` valida el schema y la consistencia **del carril activo**. Las inconsistencias de
papers `rejected` (título vacío, id nulo) son **advertencias** en `data.warnings`, no errores: exit 0 si
no hay otros problemas (#337). Los papers sin título se informan **por `id`** (hasta 10, `… (+N)` si
hay más; el id nulo, por fila). El issue de los no rechazados trae el arreglo:
`b2g curate reject --source <carril> --ids <id> …` (hasta 50 ids), que los pasa al caso de
advertencia (ADR [0075](decisiones/0075-compatibilidad-con-stores-reales.md) D5, #456).

**`status` con un proveedor sin citas** (sin `forward` ni `backward`; hoy `doaj`, ADR 0053 Corte 5). La
FSM (`cycle.py`) no cambia; `status` ajusta lo que ofrece según el carril activo. `chain` **sale de
`transitions_available`** y, si el FSM proponía `chain` como `next_best_action` (p. ej. tras `seed`),
pasa a **`build`**. `build_preview` sale de `predict_build_preview(corpus, can_resolve=…,
has_citations=…)` con las capacidades del proveedor, así que no sugiere `fix_command`s que el
proveedor no puede ejecutar (§`build`).

**`init`** (ADR [0029](decisiones/0029-workspace-por-investigacion.md)): scaffold de un workspace.
`b2g init <name>` crea `<name>/` con `workspace.json` + `library.duckdb` +
`networks/`/`snapshots/`/`exports/`; **`b2g init .`** inicializa el cwd (adopta un `.duckdb` legacy). Si
la carpeta ya es workspace → `WorkspaceExistsError`. **NO transiciona.** `data = {workspace_dir,
library_path, manifest}`; `manifest` = el contenido de `workspace.json` (`name`, `created_at`,
`bib2graph_version`, `schema_version` —formato de `workspace.json`, no la versión del store—, `source`).
**`--source {openalex,s2,doaj}`** (ADR
[0053](decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md) D1, #251) fija el
**proveedor por defecto de la investigación** y lo escribe como `"source"` en `workspace.json`
(sin el flag: `openalex`). Ver §`--source`.

**`seed`** (ADR [0030](decisiones/0030-ecuacion-declarativa-corpus-ejemplo.md)): **modos
mutuamente excluyentes** (exactamente uno; ninguno o más de uno → exit 1): `--equation`, `--spec`,
`--from-bib`, `--from-list`, `--authors`/`--institution` (un solo modo, se combinan entre sí) y
`--batch` (solo con `--preview`).

El proveedor de la siembra lo elige **`--source`** (default = `workspace.json.source`, y si falta,
`openalex`; ver §`--source`). Lo que sigue describe el comportamiento con **OpenAlex**; con
`--source s2` o `--source doaj` la ecuación va **nativa** (sin traducción; en DOAJ, sintaxis
Elasticsearch/Lucene, p. ej. `bibjson.title:"pensamiento complejo"`) y los flags de filtro no aplican.

- **`--equation '<texto>'`** — ecuación cruda (modo OpenAlex directo, con red). Los **términos se
  combinan en AND** dentro de la única expresión `title_and_abstract.search:(...)`: **más términos ⇒
  menos resultados** (el `--help` del flag lo explicita, ADR 0049 #287, para que un agente que obtiene
  0 papers sepa aflojar la ecuación en vez de agregarle términos).
- **`--spec equation.yaml`** — la misma siembra parametrizada por un YAML versionable (clave raíz
  `equation:`, modelo `EquationSpec`, §2; paridad 1:1 flag ⇄ campo).
- **`--from-bib <archivo.bib>`** — siembra desde BibTeX local **sin red** (`BibtexSource.load`; un
  `.bib` que no es UTF-8 se lee como cp1252 con un `warning`, ADR 0063);
  `is_seed=True`/`candidate`, transiciona a `SEEDED` (o reseed → ronda++). `data = {papers_added,
  papers_fetched, papers_existing, papers_duplicated_in_batch, untitled, skipped_entries, total_papers, round, reseeded}` (sin
  `executed_query`/`translation_report`). **Conteos (todas las formas de `seed`, #359):** `papers_added`
  = papers **nuevos netos** en el carril (antes informaba lo traído); `papers_fetched` = lo que trajo el
  proveedor; `papers_existing` = traídos cuyo id ya estaba en el carril antes de sembrar; `papers_duplicated_in_batch` (aditivo) = traídos colapsados por dedup dentro del mismo lote; invariante `papers_fetched == papers_added + papers_existing + papers_duplicated_in_batch`; `skipped_entries` (solo `--from-bib`, aditivo) = entradas `.bib` descartadas por no tener título (no cuentan en `papers_fetched`; van a `data.warnings`/envelope `warnings`, sin `UserWarning` crudo por stderr); `untitled` = registros ingestados con título
  vacío (además, `warning`). Falta `bibtexparser`
  (`[bibtex]`) → `DependencyError` exit 3 (el mensaje da el comando exacto por instalador: `uv tool
  install`, `uv add` o `pip install` de `"bib2graph[bibtex]"`, #266); archivo inexistente / `.bib` mal
  formado → `DataError` exit 2. **Sin `--resolve`** (y con ≥1 paper traído) emite un `warning` desde
  el inicio: el corpus queda de solo metadata (sin `source_id`), así que `chain` trae 0 y `build` da
  redes vacías hasta resolver los DOIs (#266).
  - **`--resolve`** (solo con `--from-bib`): tras cargar, encadena la resolución DOI→`source_id`
    (`service/resolve.py::resolve_dois`) reusando el store abierto; suma `data["resolve"]`.
    **`--email`** se permite con `--from-bib` solo junto a `--resolve` (se propaga al polite pool).
    Si `resolve.total_with_doi == 0` (el `.bib` no trae `doi`) o si ningún DOI pendiente se resolvió,
    emite un `warning` con la causa y el siguiente paso (#266). Los `warnings` son aditivos: la forma
    de `data` no cambia. **Trae el registro completo** (ADR
    [0068](decisiones/0068-sembrar-desde-listas-autores-institucion-e-hidratar.md) D7): tras resolver,
    hidrata todos los campos vacíos de las filas del `.bib` (ver §`hydrate`) y suma `data["hydrate"]`.
- **`--from-list <refs.txt|.csv|.tsv>`** (ADR
  [0068](decisiones/0068-sembrar-desde-listas-autores-institucion-e-hidratar.md) D1–D3, capacidad
  `seed_list`): siembra las obras de una lista. `.txt` = una por línea (`#` comenta; separadores y
  numeración se ignoran); `.csv`/`.tsv` = encabezado con alguna de `doi`, `arxiv`,
  `openalex_id`/`id`, `title`, `year`, `author`, `citation`/`reference` (sin ninguna → exit 2). Cada
  entrada se resuelve por DOI → id de OpenAlex → arXiv (DOI `10.48550/arxiv.<id>`) → título (si un id
  no está en OpenAlex y hay título, se intenta por título). **Cita libre**: parseo por reglas
  (título, año, primer autor), candidatos `title.search` y confianza determinista
  (`sources.reflist.score_candidate`); se acepta con **`--min-confidence`** (0–1, default 0.85; solo
  con `--from-list`, si no exit 1). Lo resuelto entra como semilla con su registro completo; la lista
  se guarda en `equations` como `raw_query = "list:<archivo>"` (`params_json` con cada resolución) y
  acepta **`--label`**. `data` = conteos de `seed` + `list = {path, entries, resolved, distinct,
  unresolved, by_method, min_confidence}`, `resolved = [{line, input, kind, method, openalex_id,
  confidence, (matched_title, matched_year, alternatives, note, duplicate_of_line)}]` (una línea que
  resuelve al mismo trabajo que otra lleva `duplicate_of_line`, se siembra una vez y lo dice un
  `warning`; ADR 0076 D9), `unresolved = [{line, input, kind, reason,
  best_candidate}]`, `equation_id`, `seeded`, `label`. **Lo no resuelto no se siembra** (`warning` con
  las líneas); nada resuelto → `seeded=false` y el store no se toca. Los flags de filtro
  (`--native`, `--max-results`, `--exclude`, años, `--type`, `--language`) → exit 1.
  **`--preview`** resuelve sin escribir (`data.preview=true`, `resolved_online=true`); con
  **`--offline`** solo parsea (`entries = [{line, input, kind, doi, arxiv, openalex_id, title, year,
  author}]`).
- **`--authors <roster.csv|.tsv|.txt>`** y/o **`--institution <ROR|I…>`** (repetible; ADR
  [0068](decisiones/0068-sembrar-desde-listas-autores-institucion-e-hidratar.md) D4–D5): compilan el
  filtro nativo `authorships.author.id:A1|A2` / `authorships.institutions.ror:https://ror.org/<ror>`
  (ROR con o sin URL) o `authorships.institutions.id:I…` (no se mezclan ROR e `I…`: exit 1; un ROR
  o `I…` que OpenAlex no conoce → exit 2 nombrándolo, salvo `--offline`; con `--equation`/`--spec`
  → exit 1 con la receta del filtro nativo combinado, ADR 0076 D7) y siguen
  el camino de `--equation --native`: valen `--preview`, `--min-year`/`--max-year`, `--type`,
  `--language`, `--max-results`, `--label` y el aviso de tope. Juntos se intersectan. Más de 100
  valores → exit 1. El roster admite columnas `openalex_id`/`id`, `orcid` y `name`/`persona`
  (`.txt`: un id `A…`, ORCID o nombre por línea). Los ORCID se resuelven a `A…` en lote; **un nombre
  sin id no se siembra**: va a `data.authors.pending = [{line, name, orcid, reason, candidates: [{id,
  display_name, orcid, works_count, cited_by_count, institutions}]}]` con un `warning`, para que el
  usuario escriba el id en el roster. Un ORCID que OpenAlex tiene partido en varios perfiles siembra
  **todos** (del de más obras al de menos) y los lista en `split_profiles = [{line, name, orcid,
  ids}]` con un `warning` (ADR 0076 D6). `data.authors = {ids, from_roster, by_orcid,
  ids_by_orcid, split_profiles, pending}` (`from_roster`/`by_orcid` cuentan autores; `ids_by_orcid`
  cuenta los ids que aportan los ORCID, así `len(ids)` = ids únicos del roster + `ids_by_orcid`). El preview anclado no explica la semántica AND y sus ventanas se
  limitan a las que caen dentro de `--min-year`/`--max-year`. Si ningún
  autor tiene id → `seeded=false`, no se siembra. `--authors` exige `seed_list` y ambos
  `seed_filters` (S2/DOAJ → exit 3). Con `--preview --offline` solo cuentan los ids explícitos.

Flags OpenAlex (**solo con `--equation`/`--spec`**): **`--max-results INT`** (default del source 200;
muestras chicas); **`--exclude TEXT`** (repetible) = negaciones quirúrgicas inyectadas **dentro** de la
única expresión `title_and_abstract.search:((query) AND NOT "<término>")` (campo no repetido), en el
`translation_report`; **`--min-year`/`--max-year`** filtran contra OpenAlex
(`from_publication_date`/`to_publication_date` como predicado separado por coma, fuera del `search`);
**`--type TEXT`/`--language TEXT`** (repetibles o separados por coma; campos `types:`/`languages:` del
spec) → `type:article|preprint` / `language:es|pt` como predicados separados por coma (tipos con forma
`^[a-z][a-z-]*$`, idiomas ISO 639-1; inválido → exit 1; ADR
[0067](decisiones/0067-calibrar-antes-de-sembrar.md) D2);
**`--native`** = query cruda (sin traducción); años, tipo e idioma **se agregan** al filtro nativo con
coma y **`--exclude` con `--native` → exit 1** (iría dentro del `.search` que escribes tú).
**`--label TEXT`** (campo `label:` del spec) guarda la etiqueta en `equations.label` (§1.5) y agrupa
`read stats --group-by label`. Con `--spec`, un flag dado explícitamente gana sobre el campo del YAML.
**Aviso de tope (#437):** `data` suma **`universe`** (tamaño del universo según el proveedor:
`meta.count` en OpenAlex, `total` en S2/DOAJ; `null` si no vino), **`max_results`** (tope efectivo),
**`truncated`** (`universe > max_results`, o lo traído llegó al tope si no hay universo) y
**`label`**; con `truncated` emite un `warning` con cuánto se trajo de cuánto. **Combinar cualquier flag
OpenAlex (incluidos `--type`/`--language`/`--label`) con `--from-bib` → exit 1** (salvo `--email` junto a `--resolve`). **No existe
`seed --from-corpus`** (rehidratar un parquet curado es `snapshot restore`). Con un proveedor sin la
capacidad `seed_filters` (hoy `s2` y `doaj`), **`--native`/`--exclude`/`--min-year`/`--max-year`/`--type`/`--language`** (como flag o
como campo de `--spec`) → `DependencyError` **exit 3** antes de tocar la red; **`--max-results`** sí
aplica (en S2 y DOAJ, rango 1..1000; fuera de rango → exit 1). `--from-bib --resolve` exige `resolve_doi`
(con `s2` o `doaj` → exit 3). `--from-bib` **sin** `--resolve` no hace red, pero escribe en el corpus: las
filas BibTeX entran en el carril del proveedor resuelto (§`--source` · Carriles) y ecoa `data.provider`.

- **`--preview`** (calibrar sin sembrar, ADR 0049 #287 → ADR
  [0067](decisiones/0067-calibrar-antes-de-sembrar.md) D1): traduce la ecuación y, con un proveedor que
  declara **`preview_count`** (hoy solo `openalex`), **mide el universo** con dos requests sobre el mismo
  filtro de la siembra (`per_page=10&sort=cited_by_count:desc` y `group_by=publication_year`), **SIN
  sembrar ni tocar el corpus**. **Solo válido con `--equation`/`--spec`/`--batch`** (con `--from-bib` →
  `UsageError` exit 1). **Corta antes de resolver workspace** → funciona **sin workspace** (no
  transiciona la FSM). `data = {preview: true, executed_query, translation_report, label, counted,
  universe, by_year: [{year, count}], windows: [{since, count}], top: [{id, doi, title, year,
  cited_by_count, language, type}], max_results, would_truncate, provider}`; **no** trae
  `papers_added`/`total_papers`. `windows` = conteos "desde AÑO" derivados del histograma
  (**`--windows 2016,2022`**; default hace 10 y hace 5 años). Si `universe > max_results`, un `warning`
  lo dice. **`--offline`** = solo traducción, sin red (`counted=false`, `universe=null`, listas vacías).
  Como ahora hace red, el preview puede fallar con exit 4 (429/401). `--windows`/`--offline`/`--batch`
  sin `--preview` → exit 1.
  - **`--preview --batch ecuaciones.tsv`** compara varias ecuaciones: TSV con encabezado cuyas columnas
    son campos de `EquationSpec` (`query` obligatoria; `label`, `types`, `languages`, `min_year`,
    `max_year`, `exclude`, `native`, `max_results` opcionales; columna desconocida → exit 2), listas
    separadas por `|`, celda vacía o `-` = el valor del flag del CLI (o el default), `#` comenta; sin
    `label`, cada fila se etiqueta `L<n>` (número de línea). `data = {preview: true, count, windows,
    batch: [<data de un preview por ecuación>], provider}`; los `warnings` del envelope llevan el
    prefijo `[<label>]`. `--batch` es excluyente con los otros modos; sembrar en lote no existe.
  - Sin `preview_count`: con **`--source s2`** devuelve la query **nativa** (`executed_query` = la ecuación
  tal cual), `counted=false` y un `translation_report` de una línea que declara "sin traducción" (ADR 0042 D3); sigue
  sin red. Con **`--source doaj`**, lo mismo con la línea propia de DOAJ (`sources/doaj.py::TRANSLATION_REPORT_LINE`:
  *"DOAJ: query interpretada con sintaxis nativa de DOAJ (Elasticsearch/Lucene); sin traducción WoS"*).
  El preview **no** valida la sintaxis Lucene: un error de sintaxis solo aparece al sembrar (400 →
  exit 2, §2). Suma **`data.provider`** (§`--source`). Proveedor del preview: `--source` si se pasó; si
  no, el del workspace **si hay uno resoluble** (sin workspace → `openalex`, `origin="default"`); un
  `workspace.json` con `source` inválido sí falla (exit 1).

**Credenciales de OpenAlex (`seed`/`chain`/`build`; ADR [0012](decisiones/0012-openalex-credenciales.md)).**
Dos credenciales, ambas **inyectadas**, ninguna obligatoria:

- **API key** — env **`OPENALEX_API_KEY`** (no hay flag `--api-key` en los verbos vivos: es un
  secreto, entra solo por entorno para no aparecer en el envelope `--json`). Precedencia:
  **argumento `api_key=` (solo Python) > env `OPENALEX_API_KEY` > ausencia ⇒ polite pool**. Con key se
  manda como header **`Authorization: Bearer <key>`**. Sube el rate limit (relevante con el modelo de
  créditos de OpenAlex 2026, #124). **Sin key el `Source` no rompe:** corre en polite pool con menor
  límite, y el CLI lo avisa **una vez por invocación** (en `warnings` con `--json`, por stderr en
  modo humano; nunca imprime el valor de una key; `service.notices`, ADR 0076 D8). **Paginación:** OpenAlex exige key para paginar por `cursor`, así que **sin key se pagina con
  `page=N`** (`per_page=100` fijo) hasta el tope de OpenAlex `page*per_page ≤ 10000`; al llegar ahí corta
  con un aviso que pide la key o acotar la consulta. **Con key, por `cursor`** sin ese tope (0.16.0).
- **`--email` (polite pool)** — no es secreto (identificador de cortesía); viaja como **`mailto`** en la
  query y mueve las peticiones al *polite pool* (límite más generoso que el anónimo).

Ante **429/5xx**, `seed` **reintenta con backoff exponencial** (3 intentos, el **mismo camino** que el
forrajeo forward; ADR 0049 #287): antes `seed` fallaba a la primera con un `429`; ahora sólo aflora el
error **al agotar** los reintentos. Sin cambio de contrato: **mismos exit codes** al agotar y **mismo
mensaje accionable** (ADR [0012](decisiones/0012-openalex-credenciales.md)). Un **429** agotado tras
retry/backoff aflora como **`NetworkError`** (exit 4) con mensaje accionable (remedio principal:
`OPENALEX_API_KEY`; el cupo diario se renueva; muestra `Retry-After`/`X-RateLimit-Reset` si vinieron; no
nombra ningún verbo del CLI) y **`error.subcode = "RATE_LIMITED"`** en el envelope `--json` (grieta 3a, ADR
[0045](decisiones/0045-cerrar-tres-grietas-agent-native.md) #258); análogamente un 504 agotado da
`error.subcode = "UPSTREAM_TIMEOUT"`. Ver `error.subcode` en §Envelope.

**Credenciales de Semantic Scholar (`--source s2`; ADR [0042](decisiones/0042-semantic-scholar-segundo-motor.md) D2).**
Solo **API key** por entorno **`S2_API_KEY`** (no hay flag; el CLI no la pasa por argumento). S2 no
tiene polite pool: **`--email` con un proveedor ≠ `openalex` → `UsageError` exit 1** (no se ignora en
silencio). Asimetría por rol: la **siembra** (`/paper/search`) prácticamente exige la key (sin ella,
429 sostenido → `NetworkError` exit 4 con `subcode="RATE_LIMITED"` y mensaje que pide la key); el
**forrajeo** (`chain`, pasada `cited_by` de `build`) funciona sin key a bajo volumen.

**DOAJ (`--source doaj`; ADR [0053](decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md)
Corte 5, #252).** El search es público: **sin key ni polite pool** (la key de DOAJ es para editores que
cargan datos). `--email` con `doaj` → `UsageError` exit 1, con el mensaje *"la búsqueda de DOAJ no
requiere credenciales"*. DOAJ es **solo sembrador**: no expone grafo de citas (§2, matriz en §`--source`).

**`chain`** (paso CHAIN): expande el corpus con candidatos rankeados por *information scent*
(forward/backward batcheado, §5). **`--direction [backward|forward|both]`** (default `both`),
**`--depth`** (solo 1), **`--max-candidates`**, **`--max-citing`** (presupuesto de citantes por semilla
en forward, default 50), **`--email`**, **`--preview`** (dry-run sin red ni transición: backward exacto
desde `references_id`; forward exacto solo si hay `cited_by_id`). Transiciona a **`FORAGED`** y corre
**automática la pasada refs→DOI** (§Enricher absorbido): el `--json` suma `data["enrichment"]`. `data =
{candidates_found, new_candidates, total_papers, direction, depth, ranking_preview, observed_refs_count,
loop_state, round, enrichment, budget_used, budget_stopped, registered_refs, registered_refs_total,
materialized, materialize?, forward_resume?, next_commands?, workspace, provider}`.

- **La base intelectual: el backward registra y, con `--materialize`, incorpora** (ADR [0064](decisiones/0064-base-intelectual-read-refs-y-backward-materialize.md), #435).
  Sin flags, el backward solo registra lo observado en `referenced_but_not_fetched` (#54). La salida dice
  cuántas quedaron: **`registered_refs`** (nuevas en esta corrida), **`registered_refs_total`** (del
  carril) y **`materialized`**; en backward/both con referencias registradas suma
  **`next_commands`** = `["b2g read refs --top 20", "b2g chain --direction backward --materialize
  --min-scent 2"]` (con el `--scope` de la corrida, si se pasó), que el modo humano imprime.
  - **`--materialize`** (solo `--direction backward`/`both`; con `forward` → exit 1) trae por id las
    referencias backward elegidas y las incorpora como **candidatas** (`is_seed=false`,
    `curation_status=candidate`), provenance `action="fetched"`, `chaining_hop=1`,
    `source="chaining:backward"`, `source_kind="chaining_backward"`. Salen de
    `referenced_but_not_fetched`; las no traídas siguen registradas. **Exige un tope:**
    **`--min-scent N`** (citadas por al menos N papers-origen) y/o `--max-candidates N` (las N más
    citadas; `--top` ya es la unidad escopada de semillas). Sin tope → exit 1 (sugiere `--min-scent 1`);
    `--min-scent` sin `--materialize` → exit 1. Un request por lote de 100 ids, contado contra
    `--budget`; al agotarse para limpio (`budget_stopped=true` + warning). Un fallo de red en la
    materialización degrada con warning (no tira lo forrajeado). Suma
    **`data["materialize"] = {selected, fetched, not_found, pending, min_scent}`**. La pasada refs→DOI
    corre después y cubre las filas nuevas. `--preview --materialize` suma `materialize_estimate` y
    `materialize_calls`.

- **Forrajeo acotado — guardarraíles anti-footgun (#309, MVP aditivo).** El forrajeo forward es
  **multiplicativo** (cada semilla dispara sus propias llamadas) y su costo es invisible hasta que ya se
  gastó: un `chain` sin acotar sobre cientos de semillas puede agotar la cuota de OpenAlex (429
  account-wide, recuperación de horas). Estos flags acotan y presupuestan, **todos aditivos** — los
  **defaults NO cambian** (sin ninguno: **todas las semillas**, comportamiento previo). El flip a un
  default seguro/acotado (`--exhaustive` como opt-in) es la [Discussion #310](https://github.com/complexluise/bib2graph/discussions/310).
  - **Unidad escopada** (de qué papers-origen se forrajea), **mutuamente excluyentes** entre sí:
    **`--ids`** (repetible; IDs explícitos de papers-origen, valida contra el corpus), **`--top N`**
    (las N semillas más "centrales"), **`--scope [active|all|accepted|seeds]`** (reusa `Corpus.scoped`,
    vocab CLI `seeds`→`seeds_only`; `active` desde 0.16.0, ADR
    [0056](decisiones/0056-build-excluye-rechazados-scope-active.md), sin cambiar el comportamiento sin
    flags: todas las semillas, incluidas las rechazadas). Combinar dos → `UsageError` exit 1.
  - **`--top N` usa el nº de `references_id` como PROXY de centralidad** (**degradación documentada**):
    ordena las semillas por `len(references_id)` desc (desempate `id` asc), no por la centralidad real
    del acoplamiento bibliográfico sobre el grafo construido. Es puro y no requiere un `build` previo ni
    artefactos en disco. Para la centralidad real, correr `b2g build` y pasar los IDs más centrales del
    `metrics.json` vía `--ids`/`--scope` (`cli/commands/chain.py::_top_n_seed_ids`).
  - **`--preview` refleja el scoping** (#309): la estimación de fanout se acota al subconjunto
    resuelto; suma **`data["origin_count"]`** (cuántos papers-origen participan del fanout estimado).
  - **`--budget N`** topa las **llamadas HTTP** del forward chaining; al alcanzarlo el forrajeo **para
    limpio, sin reintentar** (nunca reintenta en loop sobre 429, complemento de #306). El resultado
    queda **parcial pero consistente** y marcado con **`data["budget_stopped"] = true`** +
    **`data["budget_used"]`** (llamadas realizadas) + un **warning accionable** en `warnings` (corte del
    forrajeo, #432, o refs→DOI pendientes). `budget_used` **incluye** las requests de la pasada
    refs→DOI posterior (un request por lote de 100 referencias aún sin resolver; ADR 0038 enmienda N1/N2):
    comparten el mismo tope y, si se agota, la pasada para limpia (`enrichment.refs_pending > 0`,
    `budget_stopped=true`). La pasada es **incremental** y arma los lotes recorriendo las filas en orden de `id` (cada corrida cortada persiste las filas completas, y lo ya resuelto de una fila incompleta queda en la tabla lateral `ref_doi_cache`, ADR 0058, así que corridas sucesivas siempre avanzan): solo pide las refs que no estén en `references_doi` ni en el caché
    (`enrichment.refs_requested`/`refs_reused`/`refs_requests`; `refs_reused` incluye lo del caché). Si falla por red, `chain` degrada: persiste
    lo forrajeado, `loop_state=FORAGED`, exit 0, `enrichment={"refs_doi_failed": true}` + `warnings`.
    Sin `--budget`: sin tope (`budget_used` = requests realizadas de forrajeo + refs→DOI, `budget_stopped=false`). Ver `CallBudget` en §5. **Solo `openalex`:**
    `--budget` con otro proveedor → `UsageError` exit 1 (no se ignora en silencio).
  - **El forward se reanuda** (ADR [0076](decisiones/0076-reanudar-chain-hydrate-y-siembra-anclada.md)):
    pide citantes lote a lote (50 semillas) y, si el tope lo corta, guarda las semillas completas en
    `store_meta["forward_resume:<carril>"]` (con `--max-citing` y `--since`); la próxima corrida con
    los mismos parámetros **saltea** esas semillas (warning "Reanudando el forward") y sigue por las
    que faltan. Al completar todas las semillas del carril el cursor se limpia. **`--restart`**
    empieza de cero. En forward/both, `data.forward_resume = {skipped, done, pending}`. La barra de
    progreso (stderr) cuenta semillas.

- **`chain` con otro proveedor (§`--source`).** La dirección pide capacidades: `forward`/`both` exige
  `forward`, `backward`/`both` exige `backward` (faltante → `DependencyError` exit 3 antes de la red).
  **`doaj` no declara ninguna de las dos**: `chain --source doaj` falla con exit 3 en toda dirección,
  también con `--preview` y `--since`; para forrajear se usa el carril `openalex` o `s2`.
  **`chain --preview` valida igual que el modo normal** (capacidad por dirección y `--budget` con
  proveedor ≠ `openalex`), aunque no haga red.
  Si el proveedor no declara `enrich_refs_doi` (hoy `s2`), la pasada automática refs→DOI **se omite
  con warning** (en el `warnings` top-level del envelope, canal único). Con `s2`,
  `--since` se **aproxima por año** (S2 no tiene filtro de fecha nativo: se descartan citantes con
  `year < since.year`).

- **`chain forward`/`both` puebla `cited_by_id` de las semillas alcanzadas** (ADR 0048, #270): el
  forrajeo hacia adelante ya trae los citantes; con esta decisión completa además la columna
  `cited_by_id` de esas semillas (unión idempotente vía `Corpus.merge`), dejando listo el insumo del
  `CoCitationProjector`. Así el lazo natural `seed → chain forward → curate accept → build` produce la
  red de co-citación **sin `enrich`** ni flag que descubrir. `chain backward` puro no toca
  `cited_by_id`.
- **`candidates_found`** es el **total de candidatos rankeados** que ve `--preview` (backward observados
  + forward materializados, recortado por `--max-candidates`), **NO** el número de filas materializadas
  en el corpus (#269). En chaining puramente backward los IDs observados no se materializan como filas
  (opción B, #54): viven en `observed_refs`/el ranking, así que `candidates_found` puede **exceder**
  `total_papers` (el corpus no crece con backward). No confundir con `new_candidates` = delta del total
  del carril tras merge+dedup+enrich (lo que realmente entró; `candidates_found >= new_candidates`).

- **`--since` (forrajeo incremental, absorbe `monitor`):** trae **solo citantes desde** una fecha
  (**ISO `YYYY-MM-DD`** o atajo `90d`/`6m`/`1y`, parseado en `cli/_options.py::parse_since`). **Fuerza
  forward** y transiciona a **`MONITORED`**. `backward + --since` → exit 1; `both + --since` → la ventana
  aplica solo al tramo forward. Sin corpus/estado previo → `DataError` exit 2 (sugiere `b2g seed`). **No
  existe estado `CHAINED`.** (El forrajeo incremental que antes hacía `b2g monitor` vive aquí; ese verbo
  suelto se retiró en 0.12.0.)

**Enricher absorbido en `chain`/`build` (#162):** el `OpenAlexEnricher` (§3) no es verbo propio. La
pasada **refs→DOI** corre automática en `chain`; la pasada **co-citación** (`cited_by`) corre automática
en `build` cuando hay semillas aceptadas (no-op de red sin ellas). Por eso **`build` ya NO es
estrictamente "sin red"** (ADR 0025 enmendado). Ambos suman `data["enrichment"]`. (El ex verbo suelto
`b2g enrich`, que corría ambas pasadas sin transicionar, se retiró en 0.12.0: usa `b2g chain` para la
pasada refs→DOI y `b2g build` para la de co-citación.)

> **`build` ya no es el único ni el primer poblador de `cited_by_id`** (ADR 0048, #270): desde que
> `chain forward`/`both` puebla `cited_by_id` de las semillas alcanzadas, el insumo de la co-citación
> suele llegar **ya poblado** al `build`. La pasada 8b de `build` sigue existiendo (la frase de arriba
> sigue siendo cierta) y **se solapa transitoriamente** con lo que dejó `chain`; el solapamiento es
> inocuo porque la unión sobre `cited_by_id` es **idempotente** (no duplica ni corrompe). Diferencia de
> alcance: `chain forward` puebla `cited_by_id` de las semillas al traer los citantes (independiente de
> la curación); la pasada 8b de `build` está atada a `accepted`.

**`curate {dump,apply,accept,reject,tag,filter,dedup}`** (grupo noun-verb, #155; `dedup` #441). **La transición la define el
VERBO:** solo **`curate filter`→`FILTERED`**; el resto transversal. **BREAKING:** la forma-flag
`curate --dump`/`--from-csv`/`--all` fue **eliminada sin alias**. Lógica fuente única en
`service/curate.py` (`dedup`: `service/dedup.py`). Los siete subcomandos toman **`--source`** (carril sobre el que leen y deciden;
default `workspace.json.source`) y ecoan `data.provider`. La decisión es **del paper** (`id`): el store
la sincroniza a las filas del mismo `id` en los otros carriles (§4.0, ADR 0053 D2.2).

- **`curate dump`** escribe un CSV revisable offline. **`--out`** override (default
  `<workspace>/exports/curacion.csv`); **`--scope [candidates|seeds|all]`** (default `candidates`:
  `candidate AND NOT is_seed`; `seeds` = `is_seed`; `all` = todo). Sin candidatos → error que sugiere
  `--scope all`/`b2g chain`. Columnas (21, orden estable): `id, source_id, title, year, authors, venue,
  work_type, doi, keywords, topics, cited_by_count, cited_by_in_corpus, references_count, is_seed,
  openalex_url, scent_score, cluster, tags, decision, note, abstract` — **editables
  `decision`/`tags`/`note`**. `topics` = `research_areas` (` | `); `work_type`/`cited_by_count` = las
  columnas del corpus (tipo de obra y citas globales del proveedor, ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md); vacío si no vinieron,
  `0` es un valor); `cited_by_in_corpus`/`references_count` = largo de `cited_by_id`/`references_id`
  (vacío si no hay datos); `tags` = etiquetas del paper (`nucleo | contraste`); `scent_score`/`cluster` pueden salir
  vacías. **Re-dumpear sobre un CSV existente conserva por id la `note` y las columnas que agregó el
  usuario** (al final, en su orden; ADR [0069](decisiones/0069-curacion-rica-etiquetas-topicos-lote-snapshot.md)
  D3). Se escribe con **BOM UTF-8** (`utf-8-sig`) para que Excel lo abra con los acentos bien (ADR
  [0077](decisiones/0077-curacion-coherente-selector-csv-etiquetas-en-exports.md); `curate apply` y cualquier lector `utf-8-sig` lo ignoran). `data = {csv_path, papers_exported,
  columns, user_columns_kept}`.
- **`curate apply <csv>`** aplica decisiones en lote (`accepted`→accept, `rejected`→reject,
  `undecided`→no-op; case-insensitive). **Idempotente** (`decided_at` inyectado en la frontera CLI, R2).
  **Separador detectado** por el encabezado: coma, punto y coma (Excel con configuración regional
  es-ES/pt-BR) o tabulador (ADR [0077](decisiones/0077-curacion-coherente-selector-csv-etiquetas-en-exports.md)). CSV sin `id`/`decision` → `DataError` exit 2 que dice el
  separador usado y las columnas que encontró; `decision` inválida → `DataError` exit 2. IDs huérfanos → `not_found_count` +
  aviso (no no-op silencioso). **Columna `tags` opcional** (ADR 0069 D1): si está, las etiquetas de
  cada id encontrado quedan **exactamente** como dice su celda (vacía = sin etiquetas); etiqueta
  inválida → `DataError` exit 2 antes de escribir; sin la columna no se tocan. Se aplica **en lote**
  (un `UPDATE` set-based por decisión, una transacción; ADR 0069 D4) y en modo humano escribe el
  progreso por fase en **stderr** (con `--json`, nada). `data = {accepted_count, rejected_count,
  skipped_count, not_found_count, total_rows, tags_updated_count, warnings}`. **`note` se ignora en
  apply** (advisory). Lee el CSV con `utf-8-sig`: **tolera el
  BOM UTF-8** que Excel-Windows agrega al guardar como UTF-8 (#238, política Excel-friendly de #214); si
  el archivo no es UTF-8 (Excel lo guardó en cp1252) lo lee como cp1252 y lo avisa en `warnings`. La
  columna `id` acepta id interno, DOI en cualquier forma (`https://doi.org/…`, `DOI: …`, mayúsculas) o
  `source_id`, igual que `curate accept`/`reject` (ADR 0063).
- **`curate accept [--ids ...] [SELECTOR] [--by NOMBRE]`** / **`curate reject [--ids ...] [SELECTOR]
  [--by NOMBRE]`** — acepta/rechaza por **identificador** y/o por **selector declarativo** (curación
  masiva, #308). **`--ids` ya NO es obligatorio.** **Cada `--ids` acepta las tres formas: id interno,
  DOI crudo o `source_id`** (ADR 0049 #287), con la **misma prioridad que `read show`: id > doi >
  source_id** (ADR [0036](decisiones/0036-identidad-source-id-agnostica-doi-ancla.md)). La resolución
  vive en el helper compartido `service/_identity.py::resolve_idents`, reusado por `curate` y por
  `read.get_paper` (fuente única de identidad). Si algún identificador no resuelve, el error **lista los
  no resueltos** y aclara que se aceptan las tres formas.
  - **SELECTOR declarativo (#308):** **`--query`** (substring de título, **insensible a mayúsculas
    y acentos** —`economia` = `economía`, ADR [0077](decisiones/0077-curacion-coherente-selector-csv-etiquetas-en-exports.md)—, mismo criterio que `read list --query`), **`--year-gte`**/**`--year-lte`**, **`--language`** (repetible),
    **`--topic`**/**`--exclude-topic`** (repetibles; alias históricos `--type`/`--exclude-type`:
    en `curate` son el **tópico/área**, no el tipo de obra de `seed --type`/`read list --type`/`hydrate --missing type`; si
    el valor es un tipo de obra —`article`, `book`…— el envelope lleva un `warning` que lo aclara),
    **`--min-citations`** — misma semántica que `curate filter`. El conjunto
    afectado es la **UNIÓN** de `--ids` resueltos y lo que matchea el selector; se combinan libremente
    (no hace falta que se solapen). **Sin `--ids` ni selector → `DataError` exit 2** (mensaje que lista
    los criterios). Los ids resueltos por selector nunca fallan por "no encontrado" (se derivan del
    corpus mismo).
  - **`data = {accepted_count|rejected_count, ids, selector_matched_count}`.** `ids` = todos los ids
    afectados (unión, ordenados); **`selector_matched_count`** = cuántos vinieron del selector (`0` si
    no se usó). Usan `accept_papers`/`reject_papers` de `service/curate.py` (fuente única de curación).
  - **`curate accept` por selector PUEDE revertir un `rejected` → `accepted`** —no es una
    inconsistencia. Esto es distinto de `curate filter`, que **nunca toca** un `accepted` (ADR
    [0044](decisiones/0044-precedencia-inclusion-manual-en-curate.md): la inclusión manual gana). La
    asimetría es deliberada: `filter` es exclusión PRISMA automática (respeta la decisión manual
    previa); `accept`/`reject` **son** la decisión manual explícita y por eso **sobrescriben** el estado
    anterior, incluso vía selector. Un `curate accept --query "..."` que matchea un paper antes
    rechazado lo re-acepta a propósito.
- **`curate tag --tag X [--tag Y] [--remove] [--ids ...] [SELECTOR] [--by NOMBRE]`** (ADR
  [0069](decisiones/0069-curacion-rica-etiquetas-topicos-lote-snapshot.md) D1): agrega (o quita con
  `--remove`) **etiquetas/capas** propias (`nucleo`, `contraste`…) a papers direccionados como en
  `curate accept` (unión de `--ids` y selector). Ortogonales a `accepted`/`rejected` (no cambian
  `curation_status`, no transicionan); idempotente. Se normalizan a minúsculas sin espacios extremos;
  vacía o con `|`/salto de línea → `DataError` exit 2. Son **del paper** (`id`), no del carril (tabla
  lateral `paper_tags`, §4.0). `data = {action: "add"|"remove", tags, ids, papers_count, changed_count,
  selector_matched_count}`. Se filtran con `--tag` en `build`, `read list` y `export arrow|bibtex`.
- **`curate filter`** (`--year-gte`/`--year-lte`, `--language`, `--topic`/`--type`,
  `--exclude-topic`/`--exclude-type`, `--min-citations`): aplica
  inclusión/exclusión PRISMA **marcando `rejected`** (no borra) con conteo por paso. **Transiciona a
  `FILTERED`.** Comparte `filter_corpus(store_path, *, year_gte, year_lte, language, type_in,
  exclude_type, min_citations, decided_at)` de `service/curate.py` (fuente única). `--type`/`--exclude-type`
  operan sobre `research_areas` (`in`/`not_in`); para OpenAlex es el **tópico primario con su subfield,
  field y dominio** (ADR 0069 D2), así que `--exclude-type "Agronomy"` saca un subfield ajeno.
  `--exclude-type` **conserva** los papers sin tópico; `--type` los rechaza. **La inclusión manual gana** (ADR
  [0044](decisiones/0044-precedencia-inclusion-manual-en-curate.md)): el filtro **omite los papers
  `accepted`** (nunca los rechaza, aunque no cumplan el criterio), igual que ya omite a los `rejected`;
  solo marca `rejected` a los **no-aceptados** (`candidate` y demás) que no pasan.
- **`curate dedup [--preview|--apply] [--threshold 0.90] [--year-window 1] [--by NOMBRE]`** (#441, ADR
  [0070](decisiones/0070-dedup-versiones-del-mismo-trabajo.md)): detecta **versiones del mismo
  trabajo** (preprint SSRN/NBER vs publicado, arXiv v1/v2, works partidos) entre los papers **no
  rechazados** del carril. Agrupa por **apellido del primer autor** (`surname_key`) + **año ±
  `--year-window`** + **título difuso** (`token_sort_ratio` sobre `_title_key` ≥ `threshold*100`),
  con los mismos tokens numéricos/romanos (`Part I` ≠ `Part II`); título de < 3 tokens, sin año o sin
  autor → no elegible; grupo con **dos DOIs publicados distintos → descartado**. Canónico: no
  preprint > con DOI > con abstract > ya `accepted` > año más reciente > id menor. **`--preview`
  (default) no escribe**; **`--apply`** rechaza los duplicados con evento `source =
  "dedup:duplicado_de:<id canónico>"` (idempotente: una segunda corrida no los ve). **Transversal**
  (no transiciona). `data = {mode, threshold, year_window, papers_considered, groups_count,
  duplicates_count, rejected_count, groups: [{canonical, duplicates}]}`; cada paper trae `{id, title,
  year, first_author, doi, venue, has_abstract, preprint, curation_status}`. `threshold` fuera de
  `[0, 1]` o `year_window < 0` → `DataError` exit 2. No detecta traducciones (es/en).

**`build` y `export` separados** (ADR 0021 §B). `build` computa `Networks.quick` (4-5 redes) y escribe
a `<workspace>/networks/<kind>/` (transiciona a `BUILT`); `export --format graphml|csv` **relee** esos
artefactos (`ws.networks_dir`) y los serializa (sin transición). **`export --out-dir`** override
opcional (default `<workspace>/exports/`, = `ws.exports_dir`).

**Metadatos por nodo en `export --format graphml|csv` y `--fields`** (ADR
[0065](decisiones/0065-comunidad-y-metadatos-por-nodo-en-exports-y-lecturas.md), #436). Antes de
serializar, el export completa cada nodo con lo que el `network.graphml` del build no trae: en redes de
**paper** (`bibliographic_coupling`, `cocitation`) **`title`** (completo; `label` va truncado a 60
caracteres), **`n_references`** (`len(references_id)`), **`work_type`**, **`cited_by_count`**
(citas globales del proveedor) y **`cited_by_in_corpus`** (`len(cited_by_id)`) —los tres releídos del
corpus al exportar, ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md): reflejan un `hydrate` posterior al build y corrigen un GraphML de una
versión anterior, donde `cited_by_count` era `len(cited_by_id)`— y —solo si se pide con `--fields`—
**`abstract`**, leídos del corpus del **carril de la red** (`networks/.provider`; sin sello, el de la
investigación); en **toda** red con comunidades, **`intra_community_pagerank`** (ADR 0052 D3, calculado
sobre el atributo `community` del build). `title`/`abstract` se limpian de caracteres de control
inválidos en XML. Si el store no se puede abrir, el export sale con los atributos del build y un
`warning`. Campos por artefacto:

| Artefacto | Comunidad | Metadatos por paper |
|---|---|---|
| `exports/<kind>/nodos.csv` (`--format csv`) | `community` (int) + `intra_community_pagerank` | `label`, `title`, `year`, `authors` (`\|`), `keywords` (`\|`), `venue`, `doi`, `url`, `work_type`, `cited_by_count`, `cited_by_in_corpus`, `n_references`, `is_seed`, `curation_status`, `tags` (`\|`, etiquetas de curación, ADR [0077](decisiones/0077-curacion-coherente-selector-csv-etiquetas-en-exports.md)), `degree_centrality`; `abstract` solo con `--fields` |
| `exports/<kind>/network.graphml` (`--format graphml`) | ídem, como node attributes | ídem (atributos ausentes cuando el valor es vacío) |
| `exports/corpus.arrow` (`--format arrow`, con red) | `community_id` (`-1` = sin asignar) + `intra_community_pagerank` (§1.8) | columnas del corpus (§1.1): `title`, `year`, `authors_raw`, `keywords_id`, `abstract`, `references_id`, `source`, `work_type`, `cited_by_count`… + **`tags`** (`list<string>`, etiquetas de curación del paper, `[]` si no tiene; ADR [0077](decisiones/0077-curacion-coherente-selector-csv-etiquetas-en-exports.md)) |
| `exports/corpus.bib` | — | `title`, `author`, `year`, `doi`, `journal`, `url` (ADR 0050 D4); el `@tipo` sale de `work_type` (`@article` si no hay, ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md)) |

**`--fields a,b,c`** (solo `--format csv|graphml`): catálogo cerrado `label, title, year, authors,
keywords, abstract, n_references, work_type, cited_by_count, cited_by_in_corpus, venue, doi, url,
is_seed, curation_status, tags, community,
degree_centrality, intra_community_pagerank` (`exporters.node_fields.NODE_FIELDS`; `id` se acepta y se
ignora). En CSV, `nodos.csv` = `id` + los campos **en el orden pedido** (celda vacía si el nodo no tiene
el atributo, p. ej. `title` en `author_collab`); en GraphML quedan esos atributos **más `label`**.
Sin `--fields` sale todo lo presente menos `abstract`. Campo desconocido, lista vacía o `--fields` con
`arrow`/`bibtex` → `USAGE_ERROR` exit 1. `data.fields` ecoa la lista (`null` sin el flag).

**`export --format arrow|bibtex` — serializa el CORPUS** (ADR
[0050](decisiones/0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D4, #293, **extendido** por ADR
[0052](decisiones/0052-red-tipada-en-arrow-corpus.md) #321 para embeber la red tipada cuando hay
`b2g build` previo). `export` gana **dos formatos nuevos** al `--format` existente (`graphml`/`csv`):
**NO es un verbo nuevo** (respeta la poda de 10 verbos; `export`/`snapshot` = un verbo) y **no
transiciona** la FSM. A diferencia de `graphml`/`csv` (que serializan **redes de build** releyendo
`networks/`), estos serializan el **corpus** del store vivo:

- **Nombre por carril** (ADR 0063): el carril `openalex` escribe `corpus.arrow`/`corpus.bib`; cualquier
  otro lleva el carril en el nombre (`corpus.s2.arrow`, `corpus.doaj.bib`), así exportar un carril no
  pisa el archivo de otro. Un `--out-dir` relativo se devuelve absoluto en `data.out_dir`.
- **`--format arrow`** → escribe **`corpus.arrow`** = **Feather / Arrow IPC** (**no** parquet), vía
  `ArrowExporter` (`exporters/arrow.py`). Si hay `b2g build` previo del kind pedido, la tabla se
  extiende con la **red tipada** (columnas struct anidadas + metadata `network_type`/…; ADR 0052 D1) —
  ver §1.8 *Red tipada en el Arrow del corpus*. Si no, la tabla se exporta sin columnas de red (modo
  degradado honesto, ADR 0052 D4). La metadata de ecuación + `equation_hash` (§1.6) **viaja dentro**
  del Feather → **archivo autoverificable** que el consumidor programático sube y valida. Es un
  artefacto **distinto de `snapshot create`** (parquet + `manifest.json`, reproducibilidad interna): no
  se solapan.
  - **`--network-type <kind>`** (default `bibliographic_coupling`): selecciona **qué red tipada** se
    embebe (reusa el `NetworkKind` StrEnum de `constants.py`, fuente única, ADR [0023](decisiones/0023-capa-constants-modelos-schema.md);
    ADR 0052 D2). **Solo aplica a `--format arrow`** (no a `bibtex`/`graphml`/`csv`). **Una red por
    Arrow** (multi-red en un mismo Arrow: `futuro`). Kinds no-papers
    (`author_collab`/`institution_collab`/`keyword_cooccurrence`): los nodos no son papers, no se pueden
    anclar en el struct anidado → la tabla sale **sin columnas de red** y se emite un `warning`
    accionable (`"network_type=<kind> not supported in Arrow export; use --format graphml for this
    kind"`). `cocitation` con corpus sin `cited_by_id` poblado →
    `DataError` (exit 2, accionable: "run 'b2g chain --direction forward' first").
  - **`--no-network`** (enmienda post-0.15.0 al ADR 0052 D4): exporta el Arrow **sin red** aunque haya
    un `b2g build` previo — mismo resultado que el modo degradado (sin columnas ni metadata de red,
    campos D5 en `null`/`0`) pero **sin warning** (es un pedido explícito). Excluyente con
    `--network-type` explícito (`USAGE_ERROR`, exit 1). Desde Python, el equivalente es serializar
    `corpus.to_arrow()` sin pasar por `arrow_with_network`.
  - **Red desactualizada** (ADR [0075](decisiones/0075-compatibilidad-con-stores-reales.md) D1, #456):
    si la red embebida viene de una cache `networks/` *stale* (misma regla que `status`:
    `networks_cache_staleness`), se embebe igual y se agrega a `warnings` `"la red embebida (<kind>)
    está desactualizada: … Ejecuta 'b2g build --source <carril>' y vuelve a exportar (o pasa
    --no-network …)"`. Sin campos nuevos en el envelope.
- **`--format bibtex`** → escribe **`corpus.bib`** parseable, vía `BibtexExporter`
  (`exporters/bibtex.py`; extra **`[bibtex]`** — import perezoso de `bibtexparser`, falta → exit 3).
  **Defaults del MVP (ADR 0050 D4, congelados):** entry-type **inferido** con **`@article`** default
  (heurística mínima: `booktitle`/sin `journal` → `@inproceedings`); **citekey = el `id` interno** del
  paper (`doi:…`/`src:…`/`tt:…`, estable y sin colisiones), el DOI va como **campo** (`doi = {…}` +
  `url = https://doi.org/<doi>`); campos mínimos universales `title`, `author` (` and `-joined),
  `year`, `doi`, venue (`source`) y `url` — **`keywords`/`abstract` fuera del MVP**. El venue va en
  el campo que corresponde al `@tipo` (`exporters.bibtex.VENUE_FIELD`): `journal` en `@article`,
  `booktitle` en `@incollection`/`@inproceedings`, `publisher` en `@book`, `school` en `@phdthesis`,
  `institution` en `@techreport`, `howpublished` en `@misc`. Los **autores corporativos** (paréntesis,
  `&`, dígitos, una palabra institucional como *Panel*/*Organization*/*Instituto*; sin coma — el largo del
  nombre **no** cuenta: un nombre personal ibérico largo sigue siendo persona) van entre llaves (`author = {{World Health Organization} and Ana Ejemplo}`) para que BibTeX no
  los parta en nombre y apellido; scope =
  el corpus **scopeado por `--scope`**, **sin** filtrar por "metadata suficiente" (las entradas
  incompletas se emiten con los campos que haya, no se descartan). **Llaves sin pareja** (ADR
  [0075](decisiones/0075-compatibilidad-con-stores-reales.md) D2): de cada valor se quitan las `{`/`}`
  huérfanas (p. ej. `Ana [INST} Ejemplo` → `Ana [INST Ejemplo`); las
  balanceadas (`{DNA}`) se conservan. Así el `.bib` siempre parsea.

**`--scope [active|all|accepted|seeds]`** (default `all`; `Choice`): filtra el corpus **antes** de serializar,
reusando `Corpus.scoped(scope)` (vocab CLI `seeds`→`seeds_only`; §1.2). El default sigue en `all`
aunque `build` use `active`: el export serializa el corpus con su `curation_status`, y un consumidor
PRISMA necesita ver a los rechazados (`active` desde 0.16.0, ADR
[0056](decisiones/0056-build-excluye-rechazados-scope-active.md) D4). **`accepted` EXCLUYE a los
`rejected`** aunque sean semillas (ADR [0051](decisiones/0051-scope-accepted-excluye-rejected.md), #307):
un paper rechazado por `curate reject`/`filter` NO sale en `--scope accepted` —coincide con
`.exclude(curation_status='rejected')` sobre el Arrow. **Solo aplica a los formatos de
CORPUS (`arrow`/`bibtex`).** Con `graphml`/`csv` **se IGNORA** (esas redes ya vienen scopeadas por `b2g
build --scope`); si se pasa `--scope` explícito con un formato de red, `export` emite un **`warning`**
accionable (no error). `--scope` es propio de `export` — es distinto del `build --scope` de §build.

**`--tag X`** (repetible = cualquiera; ADR 0069 D6): recorta el corpus de `arrow`/`bibtex` a los papers
con alguna de esas etiquetas (se intersecta con `--scope`). Con `graphml`/`csv` se ignora con `warning`
(las redes ya vienen recortadas por `build --tag`).

**Redes desactualizadas en `graphml`/`csv`.** Misma regla que `status` y que la red embebida del
Arrow (`networks_cache_staleness`, ADR [0075](decisiones/0075-compatibilidad-con-stores-reales.md) D1):
si el corpus del carril de la red cambió desde el último `build`, las redes se exportan igual y
`warnings` lleva `"las redes de networks/ (carril '<carril>') están desactualizadas: … Ejecuta 'b2g build
--source <carril>' y vuelve a exportar."`. Sin campos nuevos.

**`--source` en `export` — un carril por archivo** (ADR 0053 D2.3/R4/R5, Corte 3b). `export` toma
`--source` (default `workspace.json.source`) y ecoa `data.provider`.

- **`--format arrow|bibtex`** serializan **solo** las filas de ese carril. El Arrow lleva la clave
  aditiva **`provider`** en la metadata del schema (§1.6).
- **`--format arrow` con red:** si hay artefacto de build del kind pedido y `networks/.provider` es de
  **otro** carril → `DataError` **exit 2**, sin escribir (adherirla rompería el cierre
  `papers.id ↔ network_edges[].neighbor_id`, ADR 0052). Sin `.provider` (cache anterior a #253) se
  asume el carril de `workspace.json.source`. El mensaje ofrece tres salidas: `b2g build --source
  <carril>`, exportar con el `--source` de la red, o `--no-network`.
- **Warning R4:** exportar a Arrow un carril ≠ `openalex` agrega un warning (con o sin red):
  `source_id`/`references_id` no son ids OpenAlex (`W…`), y un consumidor que asuma OpenAlex lo
  ingesta sin error y arma un grafo vacío o incorrecto (§1.7).
- **`--format graphml|csv`** exportan las redes de `networks/` **tal cual**: si `networks/.provider`
  declara un carril distinto del pedido, emiten un **warning** (no error) que sugiere
  `b2g build --source <pedido>`. Sin sello, no avisan.

**Envelope `--json`** (aditivo, `schema="1"` intacto): `data = {format, out_dir, files_written,
workspace}` **más una clave según la familia** — **`rows_exported`** (nº de filas del corpus)
para `arrow`/`bibtex`, **`networks_exported`** (nº de redes) para `graphml`/`csv`. **Son claves
distintas, NO unificadas:** el consumidor sabe por cuál mira qué familia exportó. **Para `--format
arrow` se suman 8 campos aditivos del bloque de red (ADR 0052 D5 + ADR 0057)** — `network_type`,
`network_nodes`, `network_edges`, `network_communities`, `network_modularity`, `network_type_algo`,
`network_resolution` — más `network_corpus_scope` (ADR 0057) — todos `null`/`0` cuando no hay red
embebida (modo degradado o kind no-paper);
ver §1.8. Los avisos (p. ej. `--scope` ignorado con `graphml`/`csv`, `equation_hash` omitido, modo
degradado, kind no-paper) van en el **`warnings` top-level del envelope, NO en `data`** (canal único,
§Envelope). `--out-dir` override (default `ws.exports_dir`).

`build` tiene **dos modos**: **quick** (sin `--spec`) y **declarativo** (**`build --spec <redes.yaml>`**:
`load_specs` con clave raíz `networks:` → `Networks.build` por red; helper único `_build_from_spec_file`).
**Ambos transicionan a `BUILT` y sellan `networks/.corpus_hash`** (decisión D1) **y
`networks/.provider`** (el carril del build, ADR 0053 D2.3/R5; en `--out-dir` si se pasa). Flags:

- **`--scope [active|all|accepted|seeds]`** (**default `active`** desde 0.16.0, ADR
  [0056](decisiones/0056-build-excluye-rechazados-scope-active.md), #360 — BREAKING
  de comportamiento): filtra el corpus por curación **antes** de proyectar (`Corpus.scoped`, §1.2).
  `active` = todo el carril **menos los `rejected`**; `all` = todo, **incluidos** los rechazados (el
  comportamiento anterior, explícito); `accepted` = `is_seed` + aceptados **menos los `rejected`** (ADR
  [0051](decisiones/0051-scope-accepted-excluye-rejected.md), #307: rechazar una semilla la saca de
  `accepted`); `seeds` = solo semillas (incluye rechazadas). El
  `.corpus_hash` se sella con el corpus **filtrado** y el scope en **`networks/.scope`** (token
  interno), para que `status` compare contra el mismo subconjunto; `clusters.csv`/`decorate` reflejan
  ese subset. En un corpus sin rechazados, `active` y `all` dan el mismo hash.
  Scope con **0 papers** → **exit 0** + `warning` (no error). **No confundir con `NetworkSpec.scope`**
  (§10, por-red sobre `is_seed`). Es la **única** forma: el flag `--corpus-scope` (y su vocab interno
  `seeds_only`) se retiró en 0.12.0 (#207, BREAKING).
- **`--tag X`** (repetible = cualquiera; ADR [0069](decisiones/0069-curacion-rica-etiquetas-topicos-lote-snapshot.md)
  D6): recorta el corpus scopeado a los papers con alguna de esas etiquetas (`curate tag`). Se sella en
  **`networks/.tags`** (una por línea; un build sin `--tag` borra el sello) y la staleness de `status`
  aplica el mismo recorte. `data.tags` = las etiquetas normalizadas (`[]` sin `--tag`).
- **`--min-weight N`** (solo quick): descarta aristas con peso < N. Con `--spec` se usa el `min_weight`
  por-red del YAML; pasarlo junto a `--spec` emite warning y se ignora.
- **`--thesaurus <archivo>`** (#164): aplica un thesaurus multilingüe (JSON ADR 0011) sobre
  `keywords_id` **antes** de scopear/proyectar, persiste con `persist_replace` (§4.1) y suma
  `data["thesaurus"] = {keywords_mapped, keywords_total, aliases_loaded, applied_at}`. Inexistente/mal
  formado → `DataError` exit 2.
- **`--email` / `--max-citing INT`**: parametrizan la pasada `cited_by` (co-citación; ver Enricher
  absorbido).
- **`--source {openalex,s2,doaj}`** (§`--source`): proveedor de la pasada `cited_by`. Si no declara
  `enrich_cited_by`, la pasada se omite con warning (`openalex` y `s2` la declaran; `doaj` no). `--email` solo con
  `openalex`. **Proveedor sin citas** (sin `backward` ni `forward`; hoy `doaj`): `build` **no falla**.
  Agrega al canal `warnings` **un solo** aviso, *"El proveedor 'doaj' no expone citas: las redes de
  acoplamiento bibliográfico y co-citación quedan vacías u omitidas…"*. Ese aviso absorbe el de la
  pasada `cited_by` omitida, que con este proveedor no se emite aparte. El acoplamiento sale vacío y
  la co-citación vacía u omitida. La red de coautoría sale de `authors_id` y la de co-ocurrencia de
  keywords de `keywords_id`, que `DoajSource` llena desde `bibjson.keywords` (§2), así que las dos traen
  aristas. La de instituciones sale vacía (DOAJ no trae instituciones estructuradas). El diagnóstico
  `empty_networks` usa las capacidades del proveedor (ver abajo) y no sugiere arreglos que fallarían.
  El hint de co-citación → `chain forward` **no** se emite si el proveedor no declara `forward`. Además fija el **carril** del build: proyecta solo las filas de ese proveedor, la pasada
  `cited_by` persiste en ese carril y el sello `networks/.provider` lo registra. Un segundo build con
  otro `--source` **pisa** `networks/`; para comparar proveedores sin pisar, usa `--out-dir`
  (§`--source` · Carriles).

**Artefactos por red:** todas escriben `network.graphml` + `metrics.json` (`metrics.json` declara
`avg_clustering_method` = `exact`\|`approx` y, si es aproximado, `avg_clustering_trials`: ADR
[0074](decisiones/0074-metricas-de-red-en-redes-densas.md)); **`clusters.csv` solo las
redes de paper** (`bibliographic_coupling`, `cocitation`) con comunidades (las de
autor/institución/keyword devuelven `[]` y omiten el archivo, por diseño). **Diagnóstico de red-vacía:**
`build` reusa `predict_build_preview` (la **misma** fuente que `status`, no-divergencia por-corpus) y lo
emite en `data["empty_networks"]` (lista de `{kind, reason, fix_command}`, separada de `data["warnings"]`
corpus-level). **Contrato único de co-citación vacía (N5):** si la co-citación saldría vacía figura
**siempre** en `empty_networks` con su `reason` y `fix_command` (`b2g chain --direction forward`) y
lleva **un** `warning`, haya `cited_by_id` parcial o ninguno. En modo quick la co-citación vacía **no se
escribe** en `networks/cocitation/` ni cuenta en `networks_built` (#392); con `--spec` se escribe
porque se pidió explícitamente. **Capacidades en el diagnóstico (ADR 0053 Corte 5):**
`predict_build_preview(corpus, *, can_resolve=True, has_citations=True)` recibe del proveedor activo
`can_resolve = has(resolve_doi)` y `has_citations = has(forward) or has(backward)`. El arreglo de
un campo faltante es **`b2g hydrate --missing <campo>`** (`references`, `authors`, `institutions`,
`keywords`; `null` si todos los papers ya tienen el campo) y, con el carril vacío, **`b2g seed
--equation '<ecuación>' --preview`** para toda red (ADR
[0076](decisiones/0076-reanudar-chain-hydrate-y-siembra-anclada.md) D5). Con `can_resolve=False`
no sugiere `hydrate`, y con `has_citations=False` no sugiere arreglos para las redes de citas
(`hydrate` para acoplamiento, `b2g chain --direction forward` para co-citación). En esos casos
`fix_command` es `null` y `reason` se mantiene. Los defaults conservan el comportamiento previo
para llamadas sin proveedor. **Hint de co-citación → `chain forward`** (ADR 0049 #287): si hay **semillas pero ninguna
aceptada** y `cited_by_id` está vacío, `build` agrega un `warning` que apunta a **`b2g chain --direction forward`**
para poblar `cited_by_id` (camino de ADR 0048) **sin** aceptar en masa —en vez de forzar aceptar todos
los candidatos sólo para computar la red—. Es **sólo descubribilidad**: el gate del enricher **no
cambia** (la pasada 8b de co-citación sigue atada a `accepted`, ADR 0025). **`--json.data`:** `networks_built`, `artifacts_dir`, `corpus_hash`, `scope` (token CLI),
`corpus_scope` (vocab interno, backward-compat), `tags` (recorte de `--tag`, `[]` sin él), `networks`
(con `clusters_csv` condicional), `warnings`,
`empty_networks`, `maturity` (ver Apéndice), `enrichment` (si la pasada de red `cited_by` falla —
timeout, 401/403—, `build` **no falla**: construye las redes con lo que hay, suma un `warning`
accionable y `enrichment = {"cited_by_failed": true}`; 0.16.0), `thesaurus` (si se pasó `--thesaurus`),
`workspace` y `provider` (§`--source`). **Build sin papers** (ADR 0063): si el carril está vacío el
`warning` pide sembrar y `data.fix_command = "b2g seed --equation '<ecuación>'"`; si el scope filtró todo,
el `warning` dice cuántos papers quedaron afuera y `fix_command` propone otro scope (`--scope active` para
`accepted`/`seeds`, `--scope all` si todo está rechazado).

**`snapshot {create, restore}`** (grupo noun-verb, #163). Fuente única en `service/snapshot.py`. La
transición la define el verbo.

- **`snapshot create`** (= ex `snapshot` plano, BREAKING sin alias): sella una foto reproducible
  (parquet + `manifest.json`, ADR 0017). **Nunca pisa uno anterior** (ADR
  [0069](decisiones/0069-curacion-rica-etiquetas-topicos-lote-snapshot.md) D5): por defecto va a
  `<workspace>/snapshots/<AAAAMMDD-HHMMSS>-<hash8>/` (un nombre ocupado suma `-2`, `-3`…);
  **`--label NOMBRE`** usa `snapshots/NOMBRE/` y, si ya tiene `corpus.parquet`, `DataError` exit 2
  (label: `[A-Za-z0-9][A-Za-z0-9._-]{0,99}`, sin `..`). **`--out-dir`** sin `--label` = carpeta exacta;
  con `--label`, carpeta base. Si hay etiquetas de curación, van en **`tags.parquet`** junto al corpus.
  **NO transiciona.** `data = {snapshot_dir, label, corpus_hash, total_papers, tags_count,
  schema_version, maturity, providers}`; `providers = {<carril>: <papers>}` de lo que lleva el
  snapshot; `snapshot_dir` siempre absoluto. El `manifest.json` trae las `equations` de la tabla lateral
  y un `chaining` **derivado de la procedencia** (`direction` según los eventos `chaining_forward`/
  `chaining_backward` y las refs backward observadas, `depth` = `chaining_hop` máximo,
  `max_candidates = null`); `null` si nunca se encadenó (ADR 0063).
- **`snapshot restore --from-corpus <parquet>`** (= ex verbo plano `restore`): **rehidrata un corpus ya
  curado SIN red** (lee con `CORPUS_SCHEMA`, `Corpus.from_arrow`, merge+dedup+persist; cero llamadas a
  OpenAlex). **Preserva la curación** (`decision`/`curation_status`/`is_seed`, D3) y **reconstruye la
  tabla `equations`** (D1, ADR 0050) desde el `manifest.json` **hermano** del parquet si existe —graceful:
  sin manifest hermano (o `equations` ausente) → 0 ecuaciones, sin error—, cerrando el round-trip de
  procedencia con `snapshot create`. **Estado del lazo** (ADR 0059 D2): `snapshot create` sella
  `loop_state`/`loop_round` en el `manifest.json`; en un store **sin estado** (workspace nuevo),
  `restore` retoma ese estado y esa ronda. Si el manifest no los trae (snapshot anterior, parquet
  externo) o el store ya tiene estado, **transiciona a `FILTERED`** (transición permisiva `filter`,
  ronda sin cambio). Si hay `tags.parquet` hermano, suma esas etiquetas (no borra las del destino).
  Parquet inexistente o schema no canónico → `DataError` exit 2. `data = {papers_loaded,
  total_papers, state, round, tags_restored, providers}`; `providers = {<carril>: <papers del parquet>}`. (El verbo
  suelto `b2g restore` se retiró en 0.12.0; su capacidad es `b2g snapshot restore`.)
- **Carriles (ADR [0059](decisiones/0059-snapshot-de-workspace-estado-y-fusion-v4.md) D1).**
  `snapshot create` sin `--source` fotografía **todos** los carriles del workspace: cada fila lleva su
  `provider` y la identidad es `(id, provider)`, como en el store. El `corpus_hash` ordena por
  `(id, provider)` (en un carril da lo mismo que por `id`) y `manifest.equations`/`filters`/`enrichers`
  unen los de todos los carriles. **`snapshot create --source <p>`** fotografía solo ese carril y ecoa
  `data.provider` (§`--source`); sin el flag no hay `data.provider` (no hay un carril único).
  `snapshot restore` **no tiene `--source`**: cada fila vuelve al carril que **declara el parquet**.
  Lo lee con `read_corpus_parquet` (§1.2), así que un parquet v1 (sin `provider`) se restaura como
  `openalex`, uno `< "3"` (según el metadata del parquet o su `manifest.json` hermano, §1.2) recalcula
  sus ids `tt:` y uno `< "4"` sus ids `doi:` antes de mergear. Un proveedor desconocido → `DataError`
  exit 2, sin escribir; un parquet vacío (no declara carril) usa `workspace.json.source`. Cada carril se
  mergea, deduplica y persiste por separado (con sus `external_ids`); las ecuaciones del manifest vuelven
  con su `engine` (sin `engine`: el carril del parquet, o `workspace.json.source` si trae varios). Si el
  parquet trae **un** carril, `data` suma `provider = {"name": <carril>, "origin": "snapshot"}`
  (`origin` dice que el carril salió del parquet); con varios, solo `data.providers`. En Python,
  `run_snapshot(provider=None)` fotografía todos los carriles y `run_restore` devuelve `provider` como
  token (`str`) solo si el parquet trae un carril; el CLI lo envuelve.

**`read {list,stats,show,top,refs}`** (grupo noun-verb, #156/#157; `refs` en #435): lectura pura del corpus (no transiciona).
Lógica en `service/reads.py` (§0.1). Los cinco toman **`--source`** y leen **solo ese carril**
(default `workspace.json.source`; ADR 0053 D2.1); `data.provider` ecoa cuál (§`--source`).

- **`read list`** — filtros AND combinables: `--query TEXT` (substring sobre el **título**,
  insensible a mayúsculas y acentos: casefold + NFKD sin diacríticos, `_text.text_contains`), `--status {candidate,accepted,rejected}`, `--seeds`/`--candidates` (por `is_seed`),
  `--year INT`, `--tag X` (repetible = cualquiera; ADR 0069 D6), `--type T` (`work_type`; repetible =
  cualquiera). **`--sort {order,cited_by_count,year}`** (default `order` = primera aparición;
  `cited_by_count` = citas globales del proveedor desc y `year` = más recientes primero, ambos con los
  nulos al final y empates en orden de aparición) y **`--limit N`** (≥ 1, tras ordenar), ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md).
  `data = {papers: [{id, title, year, curation_status, is_seed, work_type, cited_by_count, tags}],
  count, sort}` (`count` = total filtrado, antes de `--limit`). Es el "más citados" de `read`: `read
  top` ordena por centralidad en la red, no por citas.
- **`read stats --group-by {status,year,is_seed,language,provider,venue,author,institution,keyword,label,type}
  [--limit N]`** (default `status`): conteos
  agrupados. `data = {group_by, total, groups: [{key, count}]}`. `language`: `key = null` = papers sin
  idioma. `provider` cuenta **todos los carriles** del store (audita carriles; ignora `--source`) y su
  `total` es el del store entero (ADR [0057](decisiones/0057-scope-del-build-en-arrow-y-stats-por-idioma-proveedor.md)).
  **`label`** (ADR [0067](decisiones/0067-calibrar-antes-de-sembrar.md) D5) cuenta por la etiqueta de
  las ecuaciones que trajeron cada paper (`provenance.equation_id` → `equations.label` del carril): un
  paper traído por dos bloques suma en ambos (la suma de `groups` puede superar `total`), `key = null` =
  ninguna ecuación etiquetada lo trajo (la etiqueta viaja en `manifest.equations[].label` y sobrevive a
  `snapshot create`/`restore`, ADR [0077](decisiones/0077-curacion-coherente-selector-csv-etiquetas-en-exports.md)); orden por clave (null al final), `multi_valued = true`, y `data` suma `papers_in_multiple_labels`.
  `--group-by` inválido → exit 1 (UsageError de `Choice`).
  **ADR [0065](decisiones/0065-comunidad-y-metadatos-por-nodo-en-exports-y-lecturas.md) (#436)** suma
  **`venue`** (`Col.SOURCE`) y tres dimensiones **multivaluadas**: **`author`** (clave `authors_id[i]`,
  `label` = `authors_raw[i]`), **`institution`** (`institutions_id[i]` / `institutions_raw[i]`) y
  **`keyword`** (`keywords_id[i]`, sin `label`). Si falta el id, la clave es el nombre alineado. En las
  multivaluadas un paper cuenta **una vez por valor** (la suma de `count` puede superar a `total`, que
  sigue siendo el nº de papers del carril). **`type`** (`work_type`, ADR 0072) agrupa por tipo de obra
  (`key = null` = sin dato). Esas cinco y **`language`** (ADR [0077](decisiones/0077-curacion-coherente-selector-csv-etiquetas-en-exports.md)) se ordenan por **`count` desc** y
  clave asc, con el grupo `key = null` (papers sin valor) **al final**; las demás conservan el orden por
  clave. En modo humano el grupo `key = null` se nombra (`(sin idioma)`, `(sin etiqueta de ecuación)`,
  `(sin dato)`…), nunca `None`. **`--limit
  N`** (≥ 1, cualquier dimensión) recorta los grupos tras ordenar. `data` suma **`n_groups`** (grupos
  antes de `--limit`) y **`multi_valued`** (bool); `groups[].label` solo en `author`/`institution`.
- **`read show --id <ID>`**: delega en `get_paper` (resuelve **id | doi | source_id**, prioridad
  id>doi>source_id, ADR 0036, vía el helper compartido `service/_identity.py::resolve_idents` —**misma**
  resolución que `curate accept`/`reject`, ADR 0049). El DOI de entrada pasa por `normalize_doi` antes
  de comparar: `https://doi.org/10.1/X` resuelve igual que `10.1/x` (0.16.0, ADR
  [0054](decisiones/0054-normalizador-unico-doi-migracion-v4.md)). `data` = la fila completa del corpus (~14 campos)
  más **`equivalents`** (0.16.0, ADR [0055](decisiones/0055-equivalencias-papers-sin-doi-entre-carriles.md)):
  lista **siempre presente** (vacía si no hay), aditiva, de los ids que §1.1
  *Equivalencias* da por el mismo trabajo en otros carriles, cada uno `{id, providers: [<carril>…],
  evidence}`. El modo humano suma la línea `Equivalentes: <id> (<carriles>)`.
  `--id` sin match → `DataError` exit 2.
- **`read top`** — la **salida de investigación**: dos bloques sobre redes recomputadas en lectura (**no
  requiere `build`**). **`--top N`/`-n`** (default 10), **`--kind`** (`Choice` sobre los 5 `NetworkKind`,
  **default `bibliographic_coupling`** porque es robusto en el one-shot frío: no necesita
  `chain --forward`), **`--scope [active|all|accepted|seeds]`** (default `active`, el mismo que
  `build`: las redes recomputadas excluyen a los rechazados; 0.16.0, ADR
  [0056](decisiones/0056-build-excluye-rechazados-scope-active.md) D4). `data = {kind, top, central: [{id, title, degree_centrality, community?}],
  cocitation: [{source, source_title, target, target_title, weight}], reason?, fix_command?, maturity}`.
  `central` = top N nodos de `--kind` por `degree_centrality`; `cocitation` = **SIEMPRE** la red
  cocitation, top N aristas por `weight`. **Honest-empty (exit 0, no error):** cocitación vacía (sin
  `cited_by_id`) → bloque `[]` + `reason`/`fix_command` (de `predict_build_preview`; el `fix_command` es
  `b2g chain --direction forward`, el mismo que sugieren `status`, `build` y `chain --preview`, #357). `--kind` inválido →
  exit 1; `n <= 0` o red que falla genuinamente → `DataError` exit 2.
  **`--by-community [--k N]`** (ADR [0065](decisiones/0065-comunidad-y-metadatos-por-nodo-en-exports-y-lecturas.md),
  #436; `--k` default 5, ≥ 1): aditivo, `central`/`cocitation` no cambian y `data` suma
  **`by_community`** = `[{community, size, top: [{id, title, year?, intra_community_pagerank,
  degree_centrality}]}]` — top `k` de cada comunidad de la red `--kind` por `intra_community_pagerank`
  desc (ADR 0052 D3; id asc en empate), comunidades ordenadas por `size` desc y `community` asc; las de
  **un nodo** no se listan y se cuentan en **`singletons`**. **`partition`** = `{source, algo,
  resolution, n_communities}`: `source = "build"` si usó la partición de `networks/<kind>/` (cache del
  carril consultado, no stale y sellada con el mismo `--scope`) —la misma `community` que viaja en
  `nodos.csv`/GraphML/Arrow—; si no, `"recomputed"` (mismo camino que `get_network`).
- **`read refs`** — **la base intelectual** (ADR [0064](decisiones/0064-base-intelectual-read-refs-y-backward-materialize.md), #435): las referencias de `references_id` que
  **no** están en el carril (ni por `id`, ni por `source_id`, ni por DOI), ordenadas por cuántos papers
  del scope las citan (desempate id asc). Consolida en una entrada los ids de motor con el mismo DOI
  y, entre las resueltas por red, las versiones de la misma obra (`group_work_versions` de
  `curate dedup`, ADR 0070); los citantes se unen y los demás ids van a `aliases`. **`--top N`/`-n`** (default 20), **`--scope
  [active|all|accepted|seeds]`** (qué papers cuentan como citantes; default `active`), **`--min-count
  N`** (default 1), **`--no-network`**, **`--budget N`**, `--email`, `--source`. Título, año y DOI de las
  N listadas se resuelven **por lotes de 100** (`fetch_works_by_ids`, un request por lote contra
  `--budget`); con `--no-network` se usa lo local (DOI del par alineado `references_id`/`references_doi`
  y del caché `ref_doi_cache`; título/año `null`) y se avisa. Un fallo de red degrada a lo local con
  warning (exit 0). Es **read-only**. `data = {scope, top, min_count, total, refs: [{ref_id, count,
  title, year, doi, aliases, registered}], resolved, network, budget_used, budget_stopped,
  registered_total, fix_command, reason?}`; `fix_command` = `b2g chain --direction backward
  --materialize --scope <scope> --min-scent <count de la última listada>`. Sin referencias → `refs: []`
  + `reason` (exit 0). `--no-network` con `--budget`/`--email` → exit 1; `--top`/`--min-count` ≤ 0 →
  `DataError` exit 2.

**`skill add [--skill bib2graph|mapeo-estado-arte|all] [--provider claude-code|opencode] [--user|--project] [--force]`** (comando meta, ADR
[0039](decisiones/0039-skill-comando-meta-distribucion.md), enmendado por ADR
[0046](decisiones/0046-skill-distribucion-agnostica-proveedor.md) #193): **instala la skill end-user**
que enseña al agente a usar bib2graph (los verbos del ciclo + el one-shot `init→seed→chain→build→read`). La
skill viaja **vendoreada en el wheel** bajo `src/bib2graph/skill/` (`SKILL.md` + `reference/`, fuente
commiteada vía `packages = ["src/bib2graph"]`): el version-lock skill==cli garantiza que la skill enseñe
los verbos que el CLI expone. `skill add` **copia** la skill al directorio del cliente elegido por
**`--provider`** (default `claude-code`; el provider es un **dato**, no una rama de control, ADR 0046) y
scope **`--user`** (default) o **`--project`**:

| `--provider` | `--user` (default) | `--project` |
|---|---|---|
| `claude-code` (default) | `~/.claude/skills/bib2graph/` | `.claude/skills/bib2graph/` |
| `opencode` | `~/.config/opencode/skills/bib2graph/` | `.opencode/skills/bib2graph/` |

La transformación del contenido es **identidad** (mismo `SKILL.md` para todo provider; OpenCode ya lee
`.claude/skills/` de todos modos — ADR 0046, fase 1). **Idempotente**; si el destino existe y difiere,
falla accionable y **`--force`** pisa. **Funciona SIN workspace** y emite `--json` `schema="1"` **sin
transición de FSM**. La skill `bib2graph` es **solo markdown** (sin código ejecutable, scripts ni hooks; `skill
--help` lo declara para que un agente no tenga que auditarla a ciegas, #266) sin dependencias Python (la IA está en el Claude Code / OpenCode
del usuario, no en el producto; ADR 0022). `data = {skill, install_path, scope, provider, installed,
already_present, skill_md, reference_dir, how_to, skills}`.

**`--skill bib2graph|mapeo-estado-arte|all`** (ADR [0073](decisiones/0073-skill-mapeo-estado-arte-vendida.md)
#454; default `bib2graph`, sin cambios respecto de antes): elige qué skill vendida se instala en
`<raíz de skills del provider>/<skill>/`. `mapeo-estado-arte` (estado del arte por comunidades y tensiones)
vive en `src/bib2graph/skills/mapeo-estado-arte/` y trae, además de markdown, `assets/*.yaml` y scripts
Python A–E que `add` **no ejecuta**: el investigador los copia a su investigación y los corre con
`uv run scripts/<x>.py .` (dependencias en un bloque PEP 723 por script = extra `bib2graph[mapeo]`;
nunca en el núcleo). `all` instala ambas y valida todos los destinos antes de copiar (si uno difiere sin
`--force`, no escribe nada). Los campos de primer nivel de `data` son los de la primera skill instalada;
`skills` trae el mismo dict por cada una. La idempotencia ignora `__pycache__`/`*.pyc`.

**`skill providers [--json]`** (comando meta, ADR 0046 #193): **enumera los providers soportados** por
`skill add`, para que un agente descubra por introspección qué clientes puede targetear sin leer el
código ni la doc. Sigue el patrón de `skill`/`schema`: **no transiciona la FSM, no resuelve workspace, no
lee el store ni hace red**. `data = {providers: [{name, default, description, project_root, user_root,
skills_root_project, skills_root_user}], default_provider, skills: [{name, default, description}],
default_skill}` (con `default_provider = "claude-code"` y `default_skill = "bib2graph"`; `project_root`/
`user_root` son el destino de la skill default; las rutas van relativas, tal como se resuelven contra
cwd/home; ADR 0073 suma `skills*`).

**`schema`** (comando meta, ADR [0045](decisiones/0045-cerrar-tres-grietas-agent-native.md) #260):
**introspección del contrato por el mismo canal de invocación**, para que un agente en frío conozca la
forma del envelope y los exit codes sin salir a `docs/API.md` en prosa. Sigue el patrón de `skill`: **no
transiciona la FSM, no resuelve workspace, no lee el store ni hace red** — determinista y estático (mismo
resultado en cualquier invocación). `data = {contract_version, envelope_schema, exit_codes,
surface_summary}`: **`contract_version`** = `ENVELOPE_SCHEMA_VERSION` (hoy `"1"`); **`envelope_schema`**
= JSON-schema Draft-07 simplificado del envelope `{schema, ok, command, exit_code, data, warnings,
error}` (incluye `error.subcode` como propiedad opcional); **`exit_codes`** = los 6 (0–5) con `name` y
`meaning` (el 4 menciona `subcode`; el 1 suma `also_exit_codes: [2]` —los errores de parseo de Click
llevan `USAGE_ERROR` con exit 2— y `also_error_codes: ["INTERNAL_ERROR"]`, ADR 0063); **`surface_summary`** = descripción textual de la superficie
("11 verbos del ciclo —con `hydrate`— + skill + schema"; un test verifica que nombre todos los
comandos registrados). Ver `cli/commands/schema.py::build_schema_data()`.

```bash
b2g schema --json      # envelope con el contrato legible por máquina
b2g schema             # resumen humano: versión, exit codes y superficie (stderr)
```

**Resolución DOI→`source_id`** (`seed --from-bib --resolve`, ADR 0035): resuelve los DOIs del corpus a
`source_id` de OpenAlex (cierra el GAP del flujo BibTeX: sin `source_id`, `chain` da 0). Filtra
`doi != NULL AND source_id IS NULL`, consulta OpenAlex
(`OpenAlexSource.fetch_dois_to_openalex_ids` vía `service/resolve.py::resolve_dois`) y puebla
`source_id`; **idempotente**, persiste con `persist_replace`. **`--email`** (polite pool). Suma
`data["resolve"] = {resolved, total_with_doi, already_resolved, total_papers, unresolved,
unresolved_dois}` (`unresolved_dois`: los DOIs canónicos que OpenAlex no reconoció, hasta 50; un
`warning` los nombra, ADR 0063). **NO transiciona.** Red
caída → `NetworkError` exit 4; store bloqueado → `StoreError` exit 5. (El ex verbo suelto `b2g resolve`
se retiró en 0.12.0: su ruta única es `seed --from-bib --resolve`.) Desde ADR 0068 `--resolve` además hidrata las filas del `.bib` (§`hydrate`); para completar un corpus existente, `b2g hydrate`.

**`hydrate`** (ADR [0068](decisiones/0068-sembrar-desde-listas-autores-institucion-e-hidratar.md)
D6, capacidad `hydrate`): completa los campos **vacíos** de las filas del carril con el registro de
OpenAlex (`service/hydrate.py::hydrate_on_store`), por `source_id` o, si falta, por DOI (y entonces
puebla `source_id` y `external_ids`); lotes de 100. **`--missing a,b`** elige campos entre
`abstract`, `references`, `authors` (nombres + ids + afiliaciones), `institutions`, `keywords`,
`language`, `venue`, `year`, `type` (`work_type`) y `cited_by_count` (default: todos; desconocido →
exit 1; `type,cited_by_count` completa un store migrado a v5, ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md)); un grupo se escribe entero cuando
su columna testigo está vacía. **Nunca pisa** un valor presente ni toca `id`, DOI, curación o
`is_seed`; suma un evento `hydrated` a la procedencia. El testigo de `authors` es `authors_id`: un
paper con nombres pero sin ids (un `.bib`) recibe el grupo entero de OpenAlex (ADR
[0076](decisiones/0076-reanudar-chain-hydrate-y-siembra-anclada.md) D4). **`--scope
active|all|accepted|seeds`** (default `active`). **`--preview`** cuenta sin red ni escritura e
incluye las requests estimadas; sin `--preview` la estimación sale por stderr antes de la red.
**`--budget N`** (≥ 1) topa las requests (lotes de 100): lo que no entra queda diferido y la corrida
siguiente deja al final lo ya intentado (`store_meta["hydrate_attempted:<carril>"]`). `--email`
(polite pool). `data = {fields, scope, papers_in_scope, candidates, without_identifier, requested,
not_found, unavailable_upstream, hydrated, source_id_filled, filled: {campo: n}, missing_before,
missing_after, dry_run, requests_estimated, requests_planned, budget, deferred, budget_stopped,
workspace, provider}`; `warnings` para lo que no tiene identificador, lo no encontrado, lo que
OpenAlex tampoco tiene y lo diferido por `--budget`. **NO transiciona.** Red caída → exit 4.

### Formas canónicas de los verbos retirados

Los **9 verbos planos** que existieron como alias deprecados durante 0.10.x **se retiraron en 0.12.0**
(#207, ADR 0038 P1, BREAKING). Invocarlos hoy da el error estándar de Click (`No such command`). Su
lógica no se perdió: vive en la superficie del ciclo (fuente única en `service/`).

| Verbo retirado (0.12.0) | Forma canónica |
|---|---|
| `b2g accept` | `b2g curate accept` |
| `b2g reject` | `b2g curate reject` |
| `b2g filter` | `b2g curate filter` |
| `b2g inspect` | `b2g read show` (papers) / `b2g status` (manifest/FSM) |
| `b2g monitor` | `b2g chain --since` |
| `b2g networks --spec` | `b2g build --spec` (paso BUILD pleno: transiciona y sella `.corpus_hash`) |
| `b2g enrich` | `b2g chain` (refs→DOI) + `b2g build` (co-citación) |
| `b2g restore` | `b2g snapshot restore` |
| `b2g resolve` | `b2g seed --from-bib --resolve` |

**Además** se retiraron el **entry-point legado `bib2graph`** (queda solo `b2g`) y el flag
**`build --corpus-scope`** (queda `build --scope`). `thesaurus` nunca fue alias: se retiró por completo
en su momento; su capacidad es `build --thesaurus` (#164).

**`--workspace` global (OPCIONAL).** Va en el grupo `b2g`, **antes** del subcomando. **`--store` fue
ELIMINADA** (#75, BREAKING): pasarla da el error estándar de Click (`No such option`). El modo degenerado
(`.duckdb` suelto) **dejó de existir**; un `.duckdb` legacy se adopta con `b2g init .`. **Resolución
ambiente** (precedencia): (1) `--workspace` explícito, (2) `B2G_WORKSPACE` (env), (3) **walk-up** del cwd
buscando `workspace.json`. Sin ninguno → error accionable que sugiere `b2g init`.

**`--source` — proveedor por invocación (ADR [0053](decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md) D1, #251, v1).**
Opción **local** (después del verbo, como `--json`). En **`init`, `seed`, `chain` y `build`** elige la
`Source` (Corte 1, #251). Desde el Corte 3b de #253 elige también el **carril** que leen o escriben
**`curate {dump,apply,accept,reject,tag,filter,dedup}`, `read {list,stats,show,top,refs}`, `status`, `validate`,
`export` y `snapshot create`** (en `snapshot create` el default no es un carril sino **todos**, ADR
0059 D1). `snapshot restore` **no** la tiene: usa el carril del parquet (§`snapshot`). Valores: `click.Choice` derivado del registro de proveedores
(`sources/registry.py::PROVIDERS`): hoy **`openalex | s2 | doaj`** (`doaj` entró con #252, Corte 5;
no se publica un proveedor antes de que su `Source` exista). Un proveedor por invocación; no hay `--source a,b` ni
variable de entorno.

- **Precedencia:** `--source` > `workspace.json.source` > `openalex`. En `init`, el flag no pisa nada:
  **escribe** el default de la investigación.
- **`workspace.json.source`** (campo aditivo; `schema_version` sigue en `"1"` porque versiona el
  **formato de `workspace.json`**, no el store: migrar el `library.duckdb` no lo toca; la versión del
  store la informa `status.data.store_schema_version`, ADR 0059 D2): un manifest **sin** el
  campo se lee como `openalex`, sin reescribir el archivo. Acepta `openalex`, `s2` y `doaj`. Un valor desconocido → `UsageError`
  **exit 1** que lista los proveedores válidos. En Python: `Workspace.provider` (`Workspace.source`
  sigue siendo el origen de la resolución, `flag|env|cwd|init`).
- **Envelope:** todos los comandos con `--source` (salvo `init`) suman
  **`data.provider = {"name": <proveedor>, "origin": "flag" | "workspace" | "default"}`** (aditivo,
  `schema="1"` intacto); `seed --preview` también. `origin="workspace"` solo si `workspace.json`
  declara `source` explícitamente. `snapshot restore` ecoa `origin="snapshot"` (el carril sale del
  parquet). Excepción: `snapshot create` sin `--source` y `snapshot restore` de un parquet con varios
  carriles no traen `data.provider` (no hay carril único); traen `data.providers`. **No** se toca `data.workspace.source`. `init` lo refleja en `data.manifest.source`.
- **Capacidades (proveedor como dato, no como `if`).** Cada proveedor declara capacidades en
  `PROVIDERS`; pedir una que no tiene falla **antes de abrir el store o tocar la red** con
  `DependencyError` **exit 3**: *"El proveedor 's2' no soporta la capacidad 'seed_filters' (declara:
  …). Usa otro proveedor con --source o quita el flag que la requiere."* Las **pasadas de
  enriquecimiento** automáticas no fallan: si falta su capacidad, se **omiten con warning** (canal
  `warnings` top-level).

  | Capacidad | Qué la pide | `openalex` | `s2` | `doaj` |
  |---|---|---|---|---|
  | `seed` | `seed --equation`/`--spec` | sí | sí | sí |
  | `seed_filters` | `--native`/`--exclude`/`--min-year`/`--max-year`/`--type`/`--language` (flag, `--spec` o `--batch`) | sí | **no** → exit 3 | **no** → exit 3 |
  | `preview_count` | universo/histograma/top de `seed --preview` | sí | **no** → solo traducción + warning | **no** → solo traducción + warning |
  | `backward` | `chain --direction backward\|both` | sí | sí | **no** → exit 3 |
  | `forward` | `chain --direction forward\|both` (y `--since`) | sí | sí | **no** → exit 3 |
  | `enrich_refs_doi` | pasada refs→DOI automática de `chain` | sí | **no** → se omite con warning | **no** (no se llega: `chain` falla antes) |
  | `enrich_cited_by` | pasada `cited_by` automática de `build` | sí | sí | **no** → se omite (el aviso va dentro del warning único "no expone citas") |
  | `resolve_doi` | `seed --from-bib --resolve` | sí | **no** → exit 3 | **no** → exit 3 |
  | `seed_list` | `seed --from-list` y `seed --authors` (ADR 0068) | sí | **no** → exit 3 | **no** → exit 3 |
  | `hydrate` | `hydrate` (ADR 0068) | sí | **no** → exit 3 | **no** → exit 3 |

  `doaj` declara solo `seed`: es un proveedor **sembrador** (sin grafo de citas). Lo que eso implica en
  `build` está en §`build` (`--source`).

- **Flags exclusivos de OpenAlex** (validación explícita, no capacidad): `--email` con otro proveedor
  → exit 1 (en `seed`, `chain`, `build`); `chain --budget` con otro proveedor → exit 1.
- **Carriles (ADR 0053 D2, Corte 3b de #253).** Cada proveedor tiene su **carril** en el store
  (§4.0) y **conviven en la misma investigación**: `seed`/`chain`/`build --source s2` en una
  investigación `openalex` escriben en el carril `s2` **sin tocar** `openalex`. Todo comando opera
  sobre **un** carril (el de `--source`, si no el de `workspace.json.source`); no hay vista unificada
  ni `--source a,b`. `workspace.json.source` es el carril **por defecto** y el carril legacy con el que
  se etiqueta un store v1 al migrar (§4.0); un `--source` nunca lo reescribe.
  - **Guard R1: retirado en el Corte 3b.** Entre el Corte 1 y el 3a, un `--source` distinto de
    `workspace.json.source` en un comando que escribe daba `DataError` exit 2. Ese exit 2 **ya no
    existe**.
  - **`ProviderMismatchError` → `DataError` exit 2** (`DATA_ERROR`) en toda la CLI (`handle_errors`):
    una escritura o merge entre carriles distintos es un dato inválido, no un crash (§1.2).
  - **Cache `networks/` de un carril (R5).** `build` sella `networks/.provider`. `status` evalúa la
    staleness contra el carril sellado (§`status`). `export --format arrow` con red falla (exit 2) si
    la red es de otro carril; `graphml`/`csv` la exportan igual, con warning (§`export`). Dos builds con
    distinto `--source` **sobre `networks/` se pisan**; para tener los dos, el segundo va con
    `build --out-dir <dir>` (receta en [Guía: Leer las redes · Comparar proveedores](guias/leer-redes.md#comparar-proveedores)).
  - **La FSM es de la investigación, no del carril** (R6): `seed --source s2` después de un `build`
    de `openalex` cuenta como *reseed* (ronda++).
- **Tokens:** el valor del CLI es el valor persistido (`Provider`, `StrEnum` en `constants.py`):
  `equations.engine` y `ProvenanceEvent.source` de los fetch de S2 valen **`s2`** (no
  `semanticscholar`; enmienda de ADR 0042 D4 por ADR 0053 D1.6). Los de DOAJ valen **`doaj`**.

**Transiciones automáticas del ciclo** (ADR 0021 §F): `seed`→`SEEDED` (con estado previo = `reseed`,
ronda++), `chain`→`FORAGED`, `chain --since`→`MONITORED`, `curate filter`→`FILTERED`, `build`→`BUILT`,
`snapshot restore`→`FILTERED` (en un workspace sin estado, el estado sellado del snapshot si lo
trae; ADR 0059 D2). El resto (`read`, `export`, `snapshot create`, `status`, `validate`,
`curate {dump,apply,accept,reject,tag}`, `skill`, `schema`) **no transiciona**. El estado destino lo dicta
`bib2graph.cycle.apply_transition` (fuente única; los comandos no hardcodean el destino).

**Envelope JSON común y versionado** (ADR 0021 §C): en modo `--json`, cada subcomando emite **un objeto
JSON** con `schema="1"`:

```json
{
  "schema": "1",
  "ok": true,
  "command": "seed",
  "exit_code": 0,
  "data": { },
  "warnings": [],
  "error": null
}
```

En error conocido: `ok=false`, `data={}`, `error={"code": <CODE>, "message": <accionable>}`.

**Canal único de `warnings` (ADR 0021 §C, enmienda QA 0.14.0 #3).** Los avisos no fatales van
**SIEMPRE** en el campo **`warnings` top-level** del envelope y **NUNCA** duplicados dentro de `data`:
el consumidor mira **un solo lugar**. Aunque un servicio interno (`run_export`/`run_build`) devuelva un
`data["warnings"]` propio (lo conserva para sus tests), la **superficie CLI lo extrae** (`pop`, no
`get`) antes de emitir, así el texto sobrevive en un único lugar. **Excepción por diseño:**
`data["empty_networks"]` de `build` **no** es un warning sino un diagnóstico estructurado por-red
(`{kind, reason, fix_command}`) que vive en `data`, separado del canal `warnings` (§build).

Los exit
codes se mapean **por tipo de error** (ADR 0021 §D): `DataError`→2, `ImportError`/`DependencyError`/
`NotImplementedError`→3, `httpx.HTTPError`→4, `StoreLockedError`/`OSError`→5. `AttributeError` **no** se
mapea (un bug real no se disfraza de "capacidad faltante"); la capacidad-de-source-faltante se convierte
en `DependencyError` con un **pre-check en el comando**: desde #251, `registry.require(provider,
capability)` antes de abrir el store o la red (ADR 0053 D1.4); el `hasattr` de `chain` antes del
`Forager` queda como defensa en profundidad.

**`error.subcode` — desambiguación de red (ADR [0045](decisiones/0045-cerrar-tres-grietas-agent-native.md) #258).**
El objeto `error` puede llevar un campo **opcional** `subcode`, poblado **solo** para
`code="NETWORK_ERROR"` (exit 4). Valores: **`RATE_LIMITED`** (HTTP 429, transitorio → reintentar con
backoff), **`UPSTREAM_TIMEOUT`** (HTTP 504 o timeout de lectura/conexión **tras reintentos con
backoff**; también cuando el servidor **corta la conexión** sin responder —`RemoteProtocolError`/`ReadError`,
que se reintentan igual que un timeout—; el mensaje dice que el servidor tardó/cortó y sugiere reintentar,
no "revisa tu conexión"; solo un `ConnectError` real —DNS/sin red— apunta a la conectividad local),
**`AUTH_OR_QUOTA`** (HTTP 401: sin `OPENALEX_API_KEY` la cuota gratis se agota, o la key es inválida;
el mensaje pide configurar la key y agrega un **motivo con texto propio** cuando el body de OpenAlex es
un motivo conocido —"API key not found", "API key required…"—; el texto de terceros **nunca** se
reenvía, porque puede traer instrucciones dirigidas a agentes — #356, N6) y **`FORBIDDEN`** (HTTP 403: dominio bloqueado por
allowlist/proxy/firewall; el mensaje lo dice en vez de "conexión a internet" — #356, #266). Cuando
no aplica, el campo **no aparece** (no se emite `subcode: null`). Es **aditivo**: `code` sigue
`NETWORK_ERROR` y `exit_code` sigue 4, sin cambios en el mapeo. El source lo puebla al agotar reintentos
(`sources/openalex.py` en 429/504); si una `httpx.HTTPStatusError`/`httpx.TimeoutException` cruda llega a
`handle_errors` sin traducir, el borde CLI lo deriva del `response.status_code` (429/504/401/403) o asume
`UPSTREAM_TIMEOUT` para timeouts (`cli/_errors.py::_subcode_for_http_error`; `service/errors.py::subcode_for_status`).

```json
{ "code": "NETWORK_ERROR", "message": "…", "subcode": "RATE_LIMITED" }
```

**Mensaje accionable del `RATE_LIMITED` (#306).** Un `429` **no** es un problema de conexión y
*"reintenta"* es el consejo **contrario** al correcto ante un rate-limit account-wide (recuperación de
**horas**): un agente que lo sigue al pie de la letra reintenta en loop y quema más cuota. Por eso el
`message` de un 429 **NO** usa el genérico *"Error de red… Verifica tu conexión… reintenta"*; nombra el
error como **rate-limit / cuota**, incluye el **`Retry-After`** si el upstream lo declaró, y sugiere
**esperar el reset** o **reducir el alcance de la consulta** (texto genérico, sin flags: el mismo mensaje sirve a `seed` —`--max-results`— y a `chain` —`--top`/`--ids`/`--budget`—). El
subcode `RATE_LIMITED` sigue siendo la señal para ramificar sin parsear texto; el mensaje solo deja de
misdiagnosticar el caso humano. Aplica tanto al 429 traducido por `OpenAlexSource`
(`sources/openalex.py::_build_rate_limit_message`) como al 429 crudo que llegue al borde CLI
(`cli/_errors.py::_rate_limit_fallback_message`).

**`data.workspace` universal + warning de walk-up (ADR 0045 #259).** Todos los comandos del ciclo que
resuelven un workspace ecoan `data["workspace"] = {"root": <str|null>, "source": <str>}` (antes solo lo
hacía `status`). `source` ∈ {`flag`, `env`, `cwd`, `init`}, según la precedencia de resolución (ADR 0029;
la precedencia **no cambió**). Cuando `source == "cwd"` (resolución implícita por walk-up del cwd, sin
`--workspace`/`B2G_WORKSPACE`) **y se subió de directorio** (`Workspace.walked_up`; si el cwd es la raíz
con `workspace.json` no hay warning, #382) se anexa a `warnings` el mensaje literal (constante
`WORKSPACE_WALKUP_WARNING`, `cli/_store.py`):

```text
workspace resuelto por walk-up del cwd; usa --workspace o B2G_WORKSPACE para fijarlo explícitamente
```

Los comandos meta que corren **sin** workspace (`init`, `skill`, `schema`) **no** ecoan `data.workspace`
ni emiten este warning.

**Borde: el error de uso de Click se re-canaliza al envelope en modo JSON (enmienda 2026-10-11, #283).**
Ante una opción requerida faltante, una opción desconocida (p. ej. `--store`) o un comando inexistente
(`NoSuchCommand`), Click aborta el parseo **antes** de entrar al cuerpo del subcomando, así que el
decorador `@handle_errors` (que cubre el camino de errores de dominio) nunca los ve:

- **Modo JSON** (`--json` flag local **o** env `B2G_JSON` truthy): stdout recibe **una línea** envelope
  con `schema="1"`, `ok=false`, `error.code='USAGE_ERROR'`, `error.message=<click message>`,
  `exit_code=2`, y `command` best-effort (parseado del mensaje para `NoSuchCommand`, de
  `exc.ctx.command_path` para el resto; es la **ruta completa** sin el programa raíz, p. ej.
  `curate reject` en un grupo noun-verb, #381; `""` si no se puede determinar). `stderr` queda vacío.
- **Modo humano** (sin flag ni env): comportamiento previo intacto — texto a `stderr` + exit 2.

**`--json` en argv antes del parseo (fix post-0.15.0).** Click aborta en el primer token inválido y
nunca alcanza el `--json` del subcomando (p. ej. `b2g monitor --json`, `b2g export --json --format
wrongformat`). Por eso `main()` busca `--json` en el **argv crudo** (hasta el separador `--`) además de
`B2G_JSON`; ambos caminos dan el mismo envelope. Hasta 0.15.0 solo funcionaba `B2G_JSON=1` (bug B1
reportado por la validación de Atalaya). `--json` puesto **antes** del verbo (`b2g --json monitor`) lo
rechaza el grupo raíz: también sale como envelope, con `command="b2g"`.

El interceptor vive en `cli/_click_error_handler.py` (helper puro +
`emit_click_usage_error_envelope`) y se cablea en `main()`. El envelope tiene la misma forma que
cualquier error:

```json
{
  "schema": "1",
  "ok": false,
  "command": "monitor",
  "exit_code": 2,
  "data": {},
  "warnings": [],
  "error": {"code": "USAGE_ERROR", "message": "No such command 'monitor'."}
}
```

**stdout puro en modo JSON (ENFORCED, #151).** En modo JSON (por `--json` o `B2G_JSON`) stdout emite
**exactamente una línea** (el envelope), también en el camino de error (`ok=false` → envelope en stdout).
El texto humano va a **stderr**.

**`B2G_JSON` — modo JSON por entorno (#151).** Además de `--json` (post-verbo: `b2g <cmd> --json`), el
modo JSON se activa con `B2G_JSON` truthy (`1`/`true`/`yes`, case-insensitive) en **todos** los comandos.
Precedencia: `--json` explícito gana; no existe `--no-json`. Recomendación agents-first: `export
B2G_JSON=1` una vez y correr el ciclo sin repetir el flag. Aditivo: envelope/exit codes/FSM no cambian.

**Apéndice — bloque `maturity` del one-shot (#160, ADR 0037 §f).** Los artefactos del camino **one-shot**
llevan un bloque **aditivo** `data["maturity"]` que **se autodeclara borrador sin pulir** (honestidad por
construcción), para que ni un agente que optimiza por `exit 0` ni un humano apurado confundan un one-shot
con un resultado terminado. **`schema="1"` intacto.**

```json
"maturity": {"curated": false, "scope": "active", "saturated": false, "empty_networks": []}
```

**Forma estable: SIEMPRE 4 claves** (orden y tipos fijos):

| clave | tipo | regla de derivación |
|---|---|---|
| `curated` | `bool` | `true` si el corpus **completo** (pre-scope) tiene ≥1 paper con `curation_status` ∈ {`accepted`, `rejected`}. Independiente del scope y del FSM. |
| `scope` | `str` \| `null` | el **token CLI** (`active`/`all`/`accepted`/`seeds`, no el vocab interno `seeds_only`). En `build` y `read top` es el `--scope` usado (default `"active"` desde 0.16.0, ADR [0056](decisiones/0056-build-excluye-rechazados-scope-active.md)); en `snapshot create` es `"all"`. |
| `saturated` | `bool` | **`false` constante** en one-shot (no sobre-afirmar; gancho futuro: convergencia de `referenced_refs_count()`). |
| `empty_networks` | `list[str]` | **solo los tokens `kind`** de las redes vacías (`reason`/`fix_command` no se duplican: viven en `data["empty_networks"]`). |

Aparece **siempre** en `build` (incl. early-return de corpus vacío), `snapshot create` y `read top`;
**ausente** en `read list`/`read stats`/`read show`. Lo calcula la función pura
`service.maturity.compute_maturity(corpus, *, scope, empty_network_kinds)` (§0).

### Verbos deprecados retirados (histórico, ADR [0038](decisiones/0038-destino-verbos-huerfanos-0037.md) P1)

Durante 0.10.x, la consolidación del 0037 dejó vivos —con aviso de deprecación a stderr— los 9 verbos
planos que solapaban con la superficie del ciclo. **Ese periodo terminó: en 0.12.0 (#207, BREAKING) los
9 aliases, el entry-point legado `bib2graph`, el flag `build --corpus-scope` y el módulo
`cli/_deprecation.py` se retiraron por completo.** Ya no hay aliases vivos ni avisos de deprecación:
invocar un verbo retirado da el error estándar de Click (`No such command`).

El mapeo de cada verbo retirado a su forma canónica vive en **§Formas canónicas de los verbos
retirados** (arriba). `thesaurus` nunca fue alias: se retiró por completo; su capacidad es
`b2g build --thesaurus <archivo>` (#164, ver §`build`).

---

## 0. Capa de servicios `service/` — contrato neutral compartido (ADR 0028)

`src/bib2graph/service/` es la **capa de servicios neutral** de la que el CLI es un adaptador delgado
(ADR [0028](decisiones/0028-arquitectura-gui-api-capa-servicios.md), inversión de dependencia ports &
adapters). Aloja **el contrato** (envelope versionado + jerarquía de errores + mapeo error→código) y
las **lecturas read-only del corpus** (`service/reads.py`, §0.1, que consume el grupo CLI `read`). El
contrato externo del CLI (envelope `schema="1"`, exit codes 0–5, ADR 0021) **no cambia**.

**Invariante de neutralidad de transporte (estricta).** `service/` es **agnóstica de transporte**:
**sin `print`, `sin sys.exit`, sin Click, sin FastAPI**. Es el límite que mantiene el contrato
reutilizable por cualquier adaptador. El I/O (`emit`/`emit_human` en `cli/_envelope.py`,
`handle_errors`/`_emit_error_envelope` en `cli/_errors.py`) **se queda en el adaptador CLI**.

**Contrato público** (re-exportado desde `bib2graph.service.__init__`):

```python
# service/envelope.py — envelope JSON común y versionado
ENVELOPE_SCHEMA_VERSION: str = "1"   # versión del contrato del envelope (ADR 0021)

def build_envelope(
    *,
    command: str,
    ok: bool,
    data: dict[str, Any],
    exit_code: int,
    warnings: list[str] | None = None,
    error: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Construye el envelope JSON estable del contrato (schema="1").
    {schema, ok, command, exit_code, data, warnings, error}. Función pura, sin I/O."""


# service/errors.py — jerarquía de errores tipados (ADR 0021)
class B2GError(Exception):
    """Base de los errores accionables. Atributos de clase: exit_code: int, code: str;
    instancia: .message. Subclases con su (exit_code, code):"""
    exit_code: int = 1
    code: str = "B2G_ERROR"

class UsageError(B2GError):      exit_code = 1; code = "USAGE_ERROR"       # uso (opción faltante/inválida)
class DataError(B2GError):       exit_code = 2; code = "DATA_ERROR"        # schema/ids/filtro inválido
class DependencyError(B2GError): exit_code = 3; code = "DEPENDENCY_ERROR"  # ImportError / capacidad faltante
class NetworkError(B2GError):    exit_code = 4; code = "NETWORK_ERROR"     # httpx.HTTPError / timeout
    # ADR 0045 #258: __init__(message, *, subcode=None) — subcode aditivo (RATE_LIMITED / UPSTREAM_TIMEOUT),
    # propagado a error.subcode del envelope solo para NETWORK_ERROR (ver §Envelope).
class StoreError(B2GError):      exit_code = 5; code = "STORE_ERROR"       # store/snapshot bloqueado o corrupto

# Subcodes de red (ADR 0045 #258) + mapeo de status HTTP → subcode
RATE_LIMITED = "RATE_LIMITED"; UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
def subcode_for_status(status_code: int) -> str | None:
    """429 → RATE_LIMITED, 504 → UPSTREAM_TIMEOUT, otro → None. Función pura."""


def code_for(exc: BaseException) -> int:
    """Mapeo PURO error→exit code (0–5, ADR 0021), sin I/O ni sys.exit:
    B2GError → su .exit_code; OSError (incl. StoreLockedError) → 5; ImportError → 3;
    httpx.HTTPError → 4. Excepción no mapeada → TypeError (el llamador decide).
    Lo usan la capa de servicio y los adaptadores para derivar exit code / HTTP status
    sin duplicar la política."""


# service/maturity.py — bloque maturity del one-shot (#160, ADR 0037 §f / 0038 P3)
def compute_maturity(
    corpus: Corpus, *, scope: str | None, empty_network_kinds: list[str]
) -> dict[str, Any]:
    """Bloque maturity para el --json de build/snapshot create/read top (ver Apéndice maturity).
    Función PURA, sin I/O. Devuelve EXACTAMENTE 4 claves:
    {curated: bool, scope: str|None, saturated: bool, empty_networks: list[str]}.
    curated = corpus tiene ≥1 paper con curation_status ∈ {accepted, rejected};
    saturated = False constante (one-shot never over-claims; gancho futuro referenced_refs_count);
    empty_networks = solo los kind (reason/fix_command NO se duplican)."""
```

**Adaptadores (el contrato se re-exporta, no se duplica).** `cli/_envelope.py` y `cli/_errors.py`
hacen `from bib2graph.service... import ...` y re-exportan los **mismos objetos**, así que los imports
existentes del CLI y los tests (`from bib2graph.cli._envelope import build_envelope`,
`from bib2graph.cli._errors import B2GError, DataError, …`) siguen funcionando sin cambios. El
decorador `handle_errors` (CLI) conserva su propia escalera `try/except` por tipo de error + el
`sys.exit` y la emisión del envelope de error; `code_for` es el mapeo puro disponible para cualquier
adaptador. El mapeo de `code_for` y el de `handle_errors` describen la **misma política** (ADR 0021 §D).

### 0.1 Lecturas de servicio `service/reads.py` — lecturas read-only del corpus

`src/bib2graph/service/reads.py` expone las **lecturas read-only del corpus** que consume el **grupo
CLI `read`** (`list_papers`, `corpus_stats`, `get_paper`, `get_top` — §Grupo `read`), re-exportadas
desde `bib2graph.service.__init__`. Cada una recibe un **`Workspace` ya resuelto** (la resolución
ambiente vive en el adaptador CLI, ADR 0029) y un `provider=None` opcional (el carril; `None` =
`ws.provider`; Corte 3b de ADR 0053), abre el store **read-only** sobre ese carril, y devuelve un
`dict`/`list[dict]` **serializable** o lanza un `B2GError` tipado. **Sin red, sin mutación, sin
transición de ciclo**; determinismo R2 (mismo corpus → misma lectura).

El módulo conserva además funciones de lectura más ricas (`get_workspace`, `list_rounds`, `get_scent`,
`get_network`, `compare_rounds`) que hoy ningún comando consume (su poda opcional es trabajo de
limpieza, [#191](https://github.com/complexluise/bib2graph/issues/191)), más la **resolución inversa
id→DOI/URL** (`resolve_doi`, `resolve_url`; [#212](https://github.com/complexluise/bib2graph/issues/212),
aditiva, devuelven `None` sin lanzar). Decisiones de modelado:
**ronda = snapshot sellado** (no el contador `loop_round`), `get_scent` = **score de acoplamiento real
+ vecinos**, `get_network` = **red de la ronda viva recomputada**.

```python
def get_workspace(ws: Workspace) -> dict[str, Any]:
    """Estado del workspace activo. Devuelve:
    {name, root, created_at, bib2graph_version, source, loop_state (str|None),
     round (int), total_papers (int), counts_by_status (dict[str,int]),
     transitions_available (list[str]), curation_available (list[str]),
     networks_cache_stale (bool)}. Raises StoreError."""

def list_rounds(ws: Workspace) -> list[dict[str, Any]]:
    """Snapshots sellados (vía Workspace.list_snapshots()) + una entrada sintética "live".
    Por snapshot: {id, corpus_hash, created_at, total_papers, schema_version}.
    Entrada viva: {id="live", round, loop_state, total_papers}. Raises StoreError.
    Ronda = snapshot (B-G2-1 Opción A); el contador loop_round se ve en la entrada "live"."""

def get_paper(ws: Workspace, ident: str) -> dict[str, Any]:
    """Fila del corpus (CORPUS_SCHEMA) resuelta por identidad source-agnóstica
    (ADR 0036): `ident` matchea contra **id | doi | source_id**, con prioridad
    `id` > `doi` > `source_id` (devuelve el primer match). Devuelve:
    {id, source_id, doi, title, year, abstract, is_seed, curation_status,
     authors_raw, authors_id, keywords_id, references_id, cited_by_id,
     provenance (list, parseada del JSON)}.
    Raises DataError si `ident` no matchea ningún id/doi/source_id;
    StoreError si el store falla. `read show --id` delega en esta lectura
    (§Convenciones CLI · grupo `read`)."""

def get_scent(ws: Workspace, paper_id: str) -> dict[str, Any]:
    """Score de acoplamiento bibliográfico real + vecinos compartidos (B-G2-2). Devuelve:
    {paper_id, score (int = nº de corpus-papers con >=1 referencia compartida),
     coupling (list[{paper_id, title, weight}], ordenada por peso desc),
     references (list[{paper_id, title}] resueltas al corpus),
     cited_by (list[{paper_id, title}] resueltos al corpus)}.
    Raises DataError si el id no existe; StoreError si el store falla."""

def get_network(ws: Workspace, kind: str) -> dict[str, Any]:
    """Red de la ronda VIVA recomputada con Networks.build + decorate (B-G2-3; función pura,
    Louvain seeded por corpus_hash, R2). `kind` en NetworkKind del núcleo
    (bibliographic_coupling, cocitation, author_collab, institution_collab,
     keyword_cooccurrence). Devuelve:
    {nodes (list[{id, label, degree_centrality, community?, year?, is_seed?, curation_status?}]),
     edges (list[{source, target, weight}]),
     metrics ({n_nodes, n_edges, density, num_components, avg_clustering,
              avg_clustering_method, ?avg_clustering_trials, n_communities})}.
    Las métricas salen del artefacto (no se recalculan); `avg_clustering` puede ser aproximado
    en redes densas, declarado en `avg_clustering_method` (ADR 0074).
    Raises DataError si kind es inválido o la red no se puede construir; StoreError si el store falla."""

def compare_rounds(ws: Workspace, round_a: str, round_b: str) -> dict[str, Any]:
    """EL DIFERENCIADOR (ADR 0027). Diff entre dos snapshots por Col.ID; "live" usa el corpus vivo.
    Devuelve:
    {round_a, round_b, added_paper_ids (ids en b no en a), removed_paper_ids (ids en a no en b),
     mutated_hubs ([], DIFERIDO — requiere redes por snapshot, B-G2-3),
     metrics_change (list[{metric, before, after}], hoy con n_papers; las métricas por red
       solo aparecen si ambos snapshots tienen networks/<kind>/metrics.json, que hoy no se
       materializa por snapshot)}.
    Raises DataError si un snapshot no existe o no tiene corpus.parquet; StoreError si el store falla."""


# --- Lecturas detrás del grupo CLI `read` (#156/#157; ver §Grupo `read`) ---

def list_papers(ws: Workspace, *, query=None, status=None, is_seed=None, year=None,
                provider=None, tags=None, work_types=None, sort="order",
                limit=None) -> dict[str, Any]:
    """Lista mínima del corpus con filtros AND (todos opcionales). Devuelve:
    {papers: [{id, title, year, curation_status, is_seed, work_type, cited_by_count, tags}],
     count: int, sort: str}.
    query = substring sobre el título, insensible a mayúsculas y acentos; status =
    curation_status exacto; is_seed True/False; year exacto; tags = alguna de esas etiquetas
    (ADR 0069); work_types = alguno de esos tipos de obra (ADR 0072). sort = "order" (primera
    aparición) | "cited_by_count" (citas globales desc) | "year" (más recientes primero), con
    los nulos al final; limit recorta tras ordenar y count es el total filtrado.
    Raises StoreError, DataError (etiqueta inválida). (Detrás de `read list`.)"""

def corpus_stats(ws: Workspace, *, group_by="status", provider=None, limit=None) -> dict[str, Any]:
    """Conteos agrupados por status (default) | year | is_seed | language | provider
    (este último sobre todos los carriles, ADR 0057) | venue | author | institution | keyword
    (ADR 0065; las tres últimas multivaluadas, ordenadas por count desc con null al final)
    | label (etiqueta de la ecuación, ADR 0067; multivaluada, ordenada por clave con null
    al final; suma papers_in_multiple_labels) | type (work_type, ADR 0072; por count desc).
    language y type también se ordenan por count desc con null al final (ADR 0077).
    Devuelve: {group_by, total, groups: [{key, count, label?}], n_groups, multi_valued}.
    `limit` recorta groups tras ordenar. Raises DataError si group_by inválido o limit <= 0;
    StoreError si el store falla. (Detrás de `read stats`.)"""

def get_top(ws: Workspace, *, n=10, kind="bibliographic_coupling", provider=None,
            scope="active", by_community=False, k=5) -> dict[str, Any]:
    """Salida de investigación (#157): nodos centrales + pares de co-citación con título,
    sobre redes recomputadas (NO requiere `build`; mismo camino que get_network). Devuelve:
    {kind, top, central: [{id, title, degree_centrality, community?}],
     cocitation: [{source, source_title, target, target_title, weight}], reason?, fix_command?,
     maturity}.
    `central` = top n nodos de la red `kind` por degree_centrality desc (título completo en redes
    de paper; label de entidad en author/institution/keyword). `cocitation` = SIEMPRE la red
    cocitation, top n aristas por weight desc.
    Honest-empty: co-citación vacía (sin cited_by_id) → bloque [] + reason/fix_command
    (de predict_build_preview), NO error. `maturity` (aditivo, #160, ver Apéndice `maturity`):
    SIEMPRE presente, scope = el `scope` pedido (default "active", ADR 0056),
    empty_networks=["cocitation"] si la co-citación quedó vacía.
    by_community=True (ADR 0065) suma by_community, singletons y partition (ver §`read top`).
    Raises DataError si kind inválido, n <= 0, k <= 0 con by_community, o la red
    falla genuinamente; StoreError si el store falla. (Detrás de `read top`.)"""

def get_refs(ws: Workspace, *, n=20, scope="active", min_count=1, provider=None,
             source=None, budget=None) -> dict[str, Any]:
    """La base intelectual (ADR 0064, #435): referencias NO incorporadas (id/source_id/DOI) por nº
    de papers del `scope` que las citan, consolidadas por DOI y por versiones de la misma obra
    (`consolidate_refs`). `source=None` = sin red (DOIs locales: par alineado +
    `ref_doi_cache`); con `source` resuelve título/año/DOI de las n listadas por lotes de 100
    (`fetch_works_by_ids`), contando requests contra `budget`; un fallo de red degrada con warning.
    Read-only. Devuelve {scope, top, min_count, total, refs: [{ref_id, count, title, year, doi,
    aliases, registered}], resolved, network, budget_used, budget_stopped, registered_total,
    fix_command, warnings, reason?}. Raises DataError si n/min_count <= 0 o budget < 0; StoreError.
    (Detrás de `read refs`.)"""

def consolidate_refs(entries: list[dict]) -> list[dict]:
    """Une entradas {ref_id, citers: set, doi, title, year, aliases, authors_raw?} que son el mismo
    trabajo: (1) mismo DOI (principal = más citantes, desempate id asc); (2) versiones según
    `preprocessors.dedup.group_work_versions` (ADR 0070; necesita título/año/autores; principal =
    su canónico). Citantes unidos; el resto de ids en `aliases`. Pura."""


# --- Resolución inversa id→DOI/URL (#212, opción 1; sin red, sobre el corpus cargado) ---

def resolve_doi(ws: Workspace, paper_id: str) -> str | None:
    """DOI desnudo del paper con `Col.ID == paper_id`, o `None`. Devuelve `None`
    (NO lanza DataError) cuando el id no existe, el paper no tiene DOI, o el DOI es
    cadena vacía `""` (mismo criterio de "vacío = ausente" que networks/decorate.py).
    Sin red: opera sobre el corpus ya cargado. Raises StoreError si el store falla."""

def resolve_url(ws: Workspace, paper_id: str) -> str | None:
    """URL canónica `https://doi.org/<doi>` del paper, o `None` en los mismos casos
    que resolve_doi (id inexistente / sin DOI / DOI vacío). Deriva vía
    `doi_to_url(resolve_doi(...))`. Sin red. Raises StoreError si el store falla.
    `doi_to_url(doi: str|None) -> str|None` (bib2graph.constants) es la FUENTE ÚNICA
    de la derivación DOI→URL, compartida con la decoración del atributo `url` de redes
    (#209, ver §8 nota) — sin drift."""
```

**Nota de fidelidad al núcleo.** Las lecturas no inventan campos que el núcleo no sostiene:
`get_paper` expone `authors_raw`/`authors_id` (no objetos autor con ORCID), `get_network` no entrega
`modularity` ni un id de red persistido, y `compare_rounds` deja `mutated_hubs=[]` mientras no haya
redes por snapshot.

## 1. Modelo de dominio — `Corpus`

Wrapper sobre un **`TabularBackend`** (Protocol) cuyo contenido es una **tabla Arrow** (`pa.Table`)
con schema fijo por paper, validada con **Pydantic v2** (ADR 0006). El `Corpus` **delega las
mutaciones** al backend (ADR [0015](decisiones/0015-corpus-tabular-backend.md)): los métodos
siguen devolviendo un `Corpus` (semántica de valor a nivel de API), pero `accept`/`reject`/
`merge`/`add_paper` no reconstruyen la tabla entera en memoria — piden la operación al backend.

- **`InMemoryBackend`** — puro, sin I/O: *working set* efímero y backend de los **tests** (el
  núcleo se testea sin DuckDB). Es el comportamiento del Hito 1, movido al backend.
- **`DuckDBBackend`** — la **biblioteca viva** (ADR 0009): archivo `.duckdb` o `:memory:`,
  mutaciones por SQL `UPDATE`/`MERGE` por `(id, provider)` (un carril por instancia, §4). Es el
  **backend por defecto** con persistencia, y
  donde vive el `LoopState` (ADR [0016](decisiones/0016-maquina-estados-lazo.md)).

Las reglas de identidad/hash/merge (ADR [0013](decisiones/0013-identidad-hash-merge-corpus.md),
D1/D2/D3) son **contrato que cada backend cumple** (InMemory en Python, DuckDB en SQL).
`corpus.to_arrow()` es el puente estable a los proyectores/analizadores puros (§7–§8): **solo
cambia el contenedor, no el núcleo de análisis**.

**Símbolos públicos del Hito 1/1.5** (`from bib2graph import ...`): `Corpus`, `Manifest`,
`CorpusSnapshot`, `SchemaError` (la excepción de contrato que lanzan `Corpus.from_arrow()` y
`add_paper()` al violarse el schema canónico), y —del rework del Hito 1.5— `TabularBackend`
(Protocol) e `InMemoryBackend` (ver §1.4).

### 1.1 Schema de la tabla (columnas canónicas)

| Columna | Tipo Arrow | Nullable | Notas |
|---|---|---|---|
| `id` | `string` | no | id interno estable (hash de `doi`/`source_id`; ver §1.1 *Identidad*, ADR [0036](decisiones/0036-identidad-source-id-agnostica-doi-ancla.md)) |
| `provider` | `string` | no | **carril**: token `Provider` del proveedor que entregó el registro (`openalex` \| `s2` \| `doaj`; ADR [0053](decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md) D2.1, desde `SCHEMA_VERSION="2"`). Lo sella cada `Source`; `BibtexSource` lo recibe por argumento (un `.bib` no es proveedor). Entra al `corpus_hash` |
| `source_id` | `string` | sí | id del **motor de extracción** que entregó el paper (p. ej. `W...` para OpenAlex). Agnóstico al motor (ADR [0036](decisiones/0036-identidad-source-id-agnostica-doi-ancla.md)): el nombre del motor vive en `provenance.source`, no en la columna |
| `doi` | `string` | sí | DOI **canónico**: salida de `bib2graph.constants.normalize_doi` (minúsculas, sin prefijo de resolvedor `doi.org` ni `doi:`; `None` si el valor no empieza con `10.` o no tiene `/`). Toda `Source` lo escribe así (ADR [0054](decisiones/0054-normalizador-unico-doi-migracion-v4.md), 0.16.0) |
| `title` | `string` | no | título completo |
| `year` | `int32` | sí | año de publicación |
| `abstract` | `string` | sí | |
| `source` | `string` | sí | revista / venue |
| `language` | `string` | sí | código ISO 639-1 |
| `publisher` | `string` | sí | atributo, no entidad |
| `research_areas` | `list[string]` | — | atributos, no entidades. OpenAlex: `[tópico primario, subfield, field, domain]` (ADR [0069](decisiones/0069-curacion-rica-etiquetas-topicos-lote-snapshot.md) D2); S2: `fieldsOfStudy`; DOAJ: `subject[].term` |
| `is_seed` | `bool` | no | `True` si entró por la ecuación/semilla; `False` si lo trajo el chaining. **OR en todo merge** (ADR [0054](decisiones/0054-normalizador-unico-doi-migracion-v4.md) §Enmienda): una vez semilla, siempre semilla |
| `curation_status` | `string` | no | `candidate` / `accepted` / `rejected` (biblioteca viva) |
| `provenance` | `string` | sí | JSON: **lista de eventos** (log append-only). Cada evento `{action, equation_id, chaining_hop, source, fetched_at, decided_by, decided_at, source_kind}`. Ver nota abajo (ADR [0013](decisiones/0013-identidad-hash-merge-corpus.md) D4, [0050](decisiones/0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D2) |
| `authors_raw` / `authors_id` | `list[string]` | — | nombres crudos / ids canónicos (ORCID si hay) |
| `authors_affiliations` | `list[string]` | — | **per-autor** (de OpenAlex `authorships`); habilita geografía/asortatividad |
| `keywords_raw` / `keywords_id` | `list[string]` | — | crudos / canónicos (post-thesaurus) |
| `institutions_raw` / `institutions_id` | `list[string]` | — | crudos / ids canónicos (ROR si hay) |
| `references_id` | `list[string]` | — | obras citadas (ids OpenAlex); **vienen de OpenAlex**, no de un Enricher |
| `references_doi` | `list[string]` | — | refs resueltas a DOI (las puebla un Enricher opt-in; OpenAlex las da como URLs internas) |
| `cited_by_id` | `list[string]` | — | citantes (ids OpenAlex); habilita forward chaining y co-citación |
| `work_type` | `string` | sí | tipo de obra en el vocabulario de `type` de OpenAlex (`article`, `preprint`, `book`, `book-chapter`, `review`, `dissertation`…; ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md)). OpenAlex: `type`; S2: `publicationTypes` mapeado; DOAJ: `article`; BibTeX: `@tipo` mapeado. Merge: el entrante no nulo gana |
| `cited_by_count` | `int64` | sí | citas **globales** que informa el proveedor al traer el registro (OpenAlex `cited_by_count`, S2 `citationCount`; DOAJ/BibTeX: nulo). No es `len(cited_by_id)` (citantes que el store conoce). Merge: el entrante no nulo gana (el conteo más reciente). **Fuera del `corpus_hash`** (observación volátil) |

El schema exacto vive en `bib2graph.schemas` (26 columnas). La validación se hace en
`Corpus.from_arrow()` y en cada `Source.seed()/load()`.

> **`SCHEMA_VERSION = "5"`** (`schemas.py`; versión del corpus que se sella en `Manifest.schema_version`,
> distinta del envelope y de `store_meta.schema_version` de §4). Historia:
>
> - **`"1"` → `"2"`**: columna `provider` (ADR 0053 Corte 3a, #253). El `corpus_hash` de todo corpus
>   cambió una vez (la columna es contenido) y `PaperRow` exige `provider`. Un parquet `"1"` (sin la
>   columna) se lee con `read_corpus_parquet` (§1.2), que completa `provider = "openalex"`. La columna
>   es **aditiva** para el consumidor del Arrow (§1.7): `test_arrow_schema_contract.py` sigue verde.
> - **`"2"` → `"3"`**: clave `tt` normalizada fuerte (ADR 0053 D3, Corte 4, #254; ver *Identidad*
>   abajo). **No cambia columnas**, cambia el valor de los ids `tt:`. Un parquet `< "3"` recalcula sus
>   `tt:` al leerse (§1.2). El `corpus_hash` solo cambia en corpus que tienen ids `tt:`
>   (`examples/valoraciones` tiene 0: su hash sigue en `9141a8c6…ae84844`).
> - **`"3"` → `"4"`** (0.16.0, ADR [0054](decisiones/0054-normalizador-unico-doi-migracion-v4.md),
>   #353): DOI canónico único (`normalize_doi`). **No cambia columnas**: normaliza
>   la columna `doi` y recalcula los ids `doi:`. Un parquet `< "4"` hace lo mismo al leerse (§1.2).
> - **`"4"` → `"5"`** (0.18.0, ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md), #453): columnas `work_type` y `cited_by_count`, nullable, al
>   final del schema. Un parquet `< "5"` se lee con ambas en nulo (§1.2). El `corpus_hash` **no cambia**
>   mientras estén vacías: `cited_by_count` nunca entra y `work_type` solo entra con valor.

> **Tabla lateral `external_ids(paper_id, engine, id)`** (ADR
> [0036](decisiones/0036-identidad-source-id-agnostica-doi-ancla.md) opción C; poblada desde el Corte 2
> de ADR [0053](decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md), #255/#120): registra
> 1↔N los IDs que cada motor asignó al mismo paper (unificados por el `id` canónico, DOI primero). PK
> `(paper_id, engine)`; lectura por `backend.external_ids_for(paper_id)` / `backend.all_external_ids()`.
>
> - **Quién escribe:** `DuckDBStore.register_external_ids(corpus, engine=None) -> int` (§4.1), en
>   **bulk** (una sola sentencia `INSERT OR REPLACE … SELECT` vía `backend.add_external_ids_bulk`) sobre
>   las filas con `source_id` no nulo; las filas sin `source_id` (p. ej. `seed --from-bib` sin
>   `--resolve`) no se registran. **`engine` = carril del store** (Corte 3a): el argumento es opcional y,
>   si se pasa, debe coincidir con el carril (si no, `ProviderMismatchError`). En la misma operación
>   **borra los huérfanos del carril** (`engine = carril` y `paper_id` que ya no está en `corpus_lane`);
>   las entradas de otros `engine` no se tocan. Devuelve cuántas filas registró. Precondición: el corpus
>   **ya está persistido** (la limpieza de huérfanos lee el carril en disco). `seed` usa en cambio
>   `backend.sync_lane_external_ids()` (ADR 0071): el mismo estado final sobre el carril completo,
>   en SQL, escribiendo solo las entradas que faltan o cambiaron.
> - **Cuándo:** al **final** de cada ingesta (después de `persist_replace`, `set_loop_state` y de
>   persistir ecuación / enricher refs; si falla, la próxima ingesta rellena porque es idempotente):
>   `seed` (ecuación/spec), `seed --from-bib`, `chain`, `build` (pasada `cited_by`, que vuelve a
>   registrar las filas del corpus; los citantes no son filas) y `snapshot restore` registran **todas**
>   las filas del corpus persistido; `--resolve` registra **solo** las filas que resolvió.
> - **Valores de `engine`:** el token `Provider` del carril (`openalex` | `s2` | `doaj`, ADR 0053 D1.6; nunca
>   `semanticscholar`). La resolución DOI→id (`--resolve`) pasa `engine=openalex` explícito (solo
>   OpenAlex la ofrece); como exige la capacidad `resolve_doi`, hoy solo corre en el carril `openalex`.
>   `snapshot restore` registra en el carril **del parquet** (Corte 3b; antes, en el de
>   `workspace.json.source`).
> - **Propiedades:** idempotente (`INSERT OR REPLACE` por la PK: re-ingerir no duplica; un `source_id`
>   nuevo para el mismo `(paper_id, engine)` reemplaza al anterior). **No entra en `corpus_hash`**
>   (tabla lateral, como `referenced_but_not_fetched`) y **no viaja en el snapshot/parquet**: `restore`
>   la reconstruye desde `source_id`.
> - **Límites conocidos:** el límite del Corte 2 (un `restore` de un parquet de otro proveedor
>   registraba el `engine` equivocado) **ya no aplica**: desde el Corte 3b ese `restore` restaura y
>   registra en el carril del parquet (§`snapshot`). Si el `id` canónico de un paper cambia, la fila
>   vieja se borra en el siguiente registro del mismo carril: no quedan huérfanos. La migración v2→v3
>   del store (§4.0) remapea `paper_id` en el lugar al recalcular los ids `tt:` y la v3→v4 al
>   recalcular los `doi:`. No hay evidencia **cruzada** entre motores (cada carril registra solo su
>   propio `source_id`), por eso las equivalencias de §1.1 no la usan todavía. Hoy ningún comando la
>   **lee**: la identidad y el dedup siguen resolviéndose solo por el `id` canónico.

**`provenance` es un log append-only** (ADR [0013](decisiones/0013-identidad-hash-merge-corpus.md),
D4), no un objeto único: la columna `string` guarda un JSON que es una **lista de eventos**. Cada
evento tiene la forma:

```json
{
  "action": "fetched | accepted | rejected",
  "equation_id": "string | null",
  "chaining_hop": "int | null",
  "source": "string | null",
  "fetched_at": "ISO8601 | null",
  "decided_by": "string | null",
  "decided_at": "ISO8601 | null",
  "source_kind": "seed_equation | chaining_forward | chaining_backward | null"
}
```

`accept()`/`reject()` **agregan** un evento (`action='accepted'`/`'rejected'`, con `decided_by` y
`decided_at`) sin borrar los previos. `None`/cadena vacía equivalen a "sin eventos".

**`source_kind` (ADR [0050](decisiones/0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D2, 0.15.0)
desambigua el origen semántico del evento** sin sobrecargar `equation_id`:

- `"seed_equation"` — el paper entró por una ecuación de búsqueda (`equation_id="eq-…"` FK a la tabla
  `equations`, §1.5; `chaining_hop=null`).
- `"chaining_forward"` — citante traído por forward chaining (`equation_id=null`; `chaining_hop=1+`).
- `"chaining_backward"` — referencia forrajeada por backward chaining (`equation_id=null`; `chaining_hop=1+`).
- `null` — eventos que no aplican (`load` desde BibTeX, `fetched_by_id`, curación `accepted`/`rejected`).

`chaining_hop` **no se renombra** (constraint del consumidor programático, §1.7). **`equation_id` deja de
contener el prefijo `chaining:`** en escritura nueva: el campo pasa a ser FK pura a `equations.equation_id`
o `null`. Corpus viejos con `equation_id="chaining:…"` se migran **on-read** vía
`parse_provenance_migrated` (`bib2graph.schemas`, #320): el prefijo se traduce a `source_kind` y se
confirma `chaining_hop`; el `equation_id` queda `null` en la vista migrada. Los seeds pre-D2 con
`equation_id="eq-…"` (acción no de curación) derivan `source_kind="seed_equation"` y **conservan** el
`equation_id` (#327). La serialización que sale al
parquet/Feather sigue siendo el JSON canónico del evento (Pydantic v2, orden determinista).

**`id` estable y determinista** (ADR [0013](decisiones/0013-identidad-hash-merge-corpus.md), D1;
precedencia invertida por ADR [0036](decisiones/0036-identidad-source-id-agnostica-doi-ancla.md), D1'):
`id = f"{prefix}:{sha256(valor)[:16]}"` con precedencia `doi` canónico (`doi:`, `valor =
normalize_doi(doi)`; un valor que no es DOI cuenta como ausente, ADR
[0054](decisiones/0054-normalizador-unico-doi-migracion-v4.md)) → `source_id`
(`src:`) → `title+year` (`tt:`). El **DOI es el ancla universal e interoperable entre motores** (un
paper con DOI tiene el mismo `id` venga de OpenAlex, de Semantic Scholar o de un `.bib`); `source_id`
es el fallback para papers sin DOI, antes de caer a `title+year`. El mismo paper produce el
mismo `id` entre corridas; es la base de la dedup en `merge` y en la biblioteca viva. **En el store**
un mismo `id` puede tener **un registro por carril** (PK `(id, provider)`, ADR 0053 D2.1, §4); dentro
de un `Corpus` (siempre mono-proveedor) el `id` sigue siendo único.

**Clave `tt`** (ADR [0053](decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md) D3,
desde `SCHEMA_VERSION = "3"`, #254). La rama `tt` hashea `valor = f"{_title_key(title)}|{year}"`.
`_title_key` (`bib2graph.corpus`, privada y pura) aplica, en este orden:

1. `casefold()` (`"ß"` → `"ss"`). Va **antes** de NFKD: `"İ".casefold()` produce una `i` más U+0307,
   y esa marca la quita el paso 4.
2. `unicodedata.normalize("NFKD", …)` (ancho completo, ligaduras y diacríticos se descomponen).
3. `casefold()` **otra vez**. NFKD puede reintroducir mayúsculas (`™` → `TM`, `℃` → `°C`, `№` →
   `No`), y sin este paso la función no sería idempotente.
4. Se descartan las marcas combinantes (`Mn`) y los caracteres de formato (`Cf`: guion blando U+00AD,
   ZWSP U+200B, BOM U+FEFF), frecuentes en títulos copiados de un PDF.
5. La puntuación (categoría Unicode `P*`) se **reemplaza por un espacio**, no se borra. Los símbolos
   (`S*`, p. ej. `+`) se conservan.
6. Los espacios se colapsan y se recortan.

**Fallback por clave vacía.** Si el resultado queda vacío porque el título es solo puntuación (`"..."`,
`"???"`), la rama `tt` usa la clave anterior a #254, `title.lower().strip()`. Sin este fallback, todos
esos títulos del mismo año caerían en un solo `tt:` y se fusionarían en masa. Un título `""` o `None`
da el mismo id que antes de #254.

El año es exacto (`year=None` → `"None"`). Es **match exacto, sin fuzzy**: no consulta el corpus. Las
ramas `doi` y `src` no cambiaron (mismos digests que antes), y tampoco la precedencia. (ADR 0053,
enmienda del Corte 4, punto 7.)

| Mismo `tt` (se unen) | Distinto `tt` (siguen separados) |
|---|---|
| `Café y Complejidad` / `Cafe y complejidad` | mismo título, 2019 / 2020 |
| `Self-Organization` / `Self organization` | `year=None` / `2020` |
| `"  Título   con  espacios "` / `Título con espacios` | `C++ programming` / `C programming` |
| `Straße` / `STRASSE`; `İstanbul` / `istanbul` | `Parte I` / `Parte II` |
| `ＡＢＣ` (ancho completo) / `ABC`; `Title.` / `Title`; comillas tipográficas / rectas | mismas palabras en otro orden |
| `Self` + U+00AD + `Organization` (guion blando) / `SelfOrganization`; título con ZWSP o BOM / sin ellos | `"..."` / `"???"` (fallback a la clave vieja) |

**Alcance.** La rama `tt` solo corre si el registro **no tiene DOI ni `source_id`**, y en la práctica
eso es la ingesta de archivo (BibTeX/RIS sin DOI). Un paper sin DOI de un proveedor tiene `source_id` y
cae en `src:`, que es distinto en cada proveedor. Su curación viaja entre carriles por
**equivalencias**, no por `id` (abajo).

**Equivalencias entre carriles** (0.16.0, ADR
[0055](decisiones/0055-equivalencias-papers-sin-doi-entre-carriles.md), #351). Tabla
lateral **derivada** `paper_equivalences(id PK, class_id, evidence)` que agrupa ids distintos de
carriles distintos que son el mismo trabajo, **sin cambiar ids ni fusionar registros**. Solo sirve
para que la curación viaje (§4.0). La calcula la función pura
`bib2graph.equivalence.compute_equivalences(table)` sobre todos los carriles:

- **Evidencia (única en 0.16.0, `evidence = "title_year_author"`):** misma `_title_key(title)` con
  **3 o más tokens**, mismo `year` (no nulo) y mismo apellido del primer autor (`surname_key`: la parte
  antes de la coma, o el nombre entero, pasada por `_title_key`, último token). Una fila sin alguno de
  los tres no participa.
- **Anti falso merge:** una clave repetida dentro de un carril no participa (ambigua); una clase con
  dos ids `doi:` distintos, con dos ids del mismo carril, o cuyos miembros tienen `curation_status`
  distintos con más de una decisión humana, **se descarta entera**.
- `class_id = MIN(id)`. Solo figuran ids en clases de dos o más; el resto es su propia clase.
- **No entra en el `corpus_hash`** ni viaja en el snapshot. Se recalcula entera en cada escritura del
  store con más de un carril y una vez al abrir un store que no la tiene (`store_meta.equivalences_version`).

### 1.2 `Corpus` (wrapper)

```python
class Corpus:
    """Wrapper sobre un TabularBackend + un Manifest (ADR 0015).

    Lo que circula por el pipeline: Source lo siembra, el Forager lo expande,
    el humano lo cura, el Preprocessor lo normaliza, el backend lo persiste (biblioteca
    viva), los Projectors lo consumen vía to_arrow(). Las mutaciones se DELEGAN al
    backend (InMemoryBackend puro / DuckDBBackend por defecto): la API mantiene
    semántica de valor (devuelve Corpus), pero no copia la tabla entera en memoria.
    """
    manifest: Manifest

    @classmethod
    def from_arrow(cls, table: pa.Table, *, backend: "TabularBackend | None" = None) -> "Corpus":
        """Valida con Pydantic y construye el Corpus sobre `backend` (default InMemoryBackend).
        Falla ruidoso si el schema no coincide."""

    def to_arrow(self) -> pa.Table:
        """Materializa el contenido del backend como pa.Table. Puente a los proyectores puros.
        ADR 0050 D3: puebla la METADATA del schema Arrow con `equation_hash`/`equation_hash_algo`/
        `equation_expression`/`equation_id` cuando hay exactamente 1 ecuación en la tabla `equations`
        (§1.5/§1.6). Con 0 o >1 ecuaciones la metadata se omite (silenciosa aquí; el warning lo emite
        el punto de consumo). El schema de columnas + el dominio de `curation_status` son contrato con
        consumidores externos (el consumidor programático, §1.7)."""
    def seeds(self) -> pa.Table:        """Vista is_seed == True."""
    def candidates(self) -> pa.Table:   """Vista curation_status == 'candidate'."""
    def accepted(self) -> pa.Table:     """Vista curation_status == 'accepted' (la biblioteca curada)."""

    def scoped(self, scope: str) -> "Corpus":
        """Vista PURA por estado de curación: devuelve un Corpus NUEVO con el subconjunto de filas
        (no muta el original). Valores: `'all'` = corpus completo; `'active'` =
        `curation_status != 'rejected'` (todo menos los rechazados; default de `build`/`read top`,
        ADR 0056); `'accepted'` =
        `(is_seed == True OR curation_status == 'accepted') AND curation_status != 'rejected'`
        (ADR 0051, #307: una semilla RECHAZADA queda EXCLUIDA de `accepted` aunque sea semilla —
        rechazar refleja la curación PRISMA); `'seeds_only'` = `is_seed == True` (**NO** excluye
        rejected: una semilla rechazada SÍ aparece — scope estructural "qué entró", numerador PRISMA;
        decisión explícita del ADR 0051, no omisión). Scope inválido →
        `ValueError` accionable. Determinista: dos llamadas con el mismo scope dan corpora con el
        mismo `corpus_hash` (subset estable). `'all'` reusa el backend; los otros materializan el
        filtro en un `InMemoryBackend`. Lo usa `b2g build --scope` (vocab CLI `seeds`→`seeds_only`
        internamente) para sellar el hash del
        corpus FILTRADO. Issue #56 / #159 / #307. **NO confundir con `NetworkSpec.scope`** (§10): aquel
        es un eje por-red (`full`/`seeds_only`) sobre `is_seed`; `scoped()` filtra el corpus entero por
        curación antes de proyectar."""

    def with_manifest(self, manifest: Manifest) -> "Corpus":
        """Devuelve un Corpus nuevo con el MISMO contenido y otro Manifest (semántica de valor:
        el original no muta). No toca el backend; el `corpus_hash` no cambia (el hash es sobre la
        tabla, no sobre el Manifest). API canónica para que las costuras (Source/Forager/Filter)
        sellen su metadata —p. ej. `OpenAlexSource.seed()` puebla `openalex_version`/`equations`—
        sin reconstruir el corpus. v1 (Hito 4)."""

    @property
    def provider(self) -> str | None:
        """Carril del corpus (ADR 0053 D2.1): el único `provider` de sus filas, o `None` si está
        vacío. Un Corpus es SIEMPRE mono-proveedor: si la tabla mezcla proveedores →
        `ProviderMismatchError`."""

    def add_paper(self, row: dict) -> "Corpus":
        """Valida la fila (PaperRow) y agrega el paper. Calcula `id` (D1) si no viene. Si la fila
        no trae `provider`, HEREDA el carril del corpus (`self.provider`; corpus vacío → el carril del
        backend si está atado a uno, si no `DEFAULT_PROVIDER` = `openalex`). Una fila de otro carril → `ProviderMismatchError`."""
    def merge(self, other: "Corpus") -> "Corpus":
        """Combina deduplicando por `id` (idempotente). Combinación por campo: escalar no-nulo
        gana (ambos no-nulos → `other`); columnas de lista = unión deduplicada (preserva `None`),
        salvo `references_doi`, que se reproyecta alineado sobre la unión de `references_id`
        (mapeo `ref → doi` de ambos lados; `NULL` si alguna ref queda sin mapeo, ADR 0062);
        `curation_status` por decisión humana más reciente (`provenance.decided_at`), fallback
        `accepted`>`rejected`>`candidate`; `provenance` = unión de eventos únicos (log).
        Orden de filas: **primera aparición** (filas de `self` en orden, luego las nuevas de
        `other`). Ver ADR 0013 (D3). Los dos corpora deben ser del MISMO carril (un corpus vacío
        combina con cualquiera): proveedores distintos → `ProviderMismatchError` (ADR 0053 D2.1;
        dos proveedores nunca se mergean)."""
    def accept(self, ids: list[str], *, by: str = "human", decided_at: datetime | None = None) -> "Corpus":
        """Marca papers como 'accepted' y AGREGA un evento al log de provenance. Devuelve Corpus nuevo.
        `decided_at` se inyecta desde la frontera CLI (Hito R2, ADR 0017); `None` → el backend usa
        `datetime.now(UTC)` como fallback de librería. El `decided_at` NO entra al `corpus_hash`."""
    def reject(self, ids: list[str], *, by: str = "human", decided_at: datetime | None = None) -> "Corpus": ...
    def materialize(self, view: Literal["author", "keyword", "institution"]) -> pa.Table: ...
    def snapshot(self, path: Path) -> "CorpusSnapshot":
        """Exporta una FOTO sellada del estado actual (parquet + manifest.json) para reportar/
        reproducir. CALCULA el `corpus_hash` real (D2) y lo escribe en el Manifest del snapshot.
        NO es la persistencia (eso es el Store DuckDB); es un export derivable."""

    def __eq__(self, other: object) -> bool:
        """Igualdad canónica vía `corpus_hash` (D2): mismo contenido semántico, insensible al
        orden de filas y al orden interno de las columnas de lista; no compara el Manifest.
        Robusta ante cualquier `PYTHONHASHSEED`. Ver ADR 0013."""
```

**Notas de contrato** (ADR [0013](decisiones/0013-identidad-hash-merge-corpus.md)):

- **`__eq__` es por `corpus_hash`, no por `pa.Table.equals`:** dos `Corpus` con el mismo contenido en
  distinto orden de filas (o de listas) son iguales. El `corpus_hash` **excluye `provenance`/timestamps**
  (identidad = contenido bibliográfico; la procedencia audita, no identifica) pero **incluye
  `curation_status`** (contenido curado), nunca campos volátiles del Manifest (D2). También excluye
  `cited_by_count` (conteo global que cambia con cada consulta) y omite `work_type` nulo (ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md)).
- **`merge` emite filas en orden determinista** (primera aparición): habilita diffs y snapshots
  reproducibles. Es idempotente: `c.merge(c) == c`.

**Carriles en memoria** (ADR [0053](decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md)
D2.1, Corte 3a):

- **`ProviderMismatchError(ValueError)`** (`bib2graph.backends`, definida en `backends/base.py`): se
  lanza al mezclar carriles — `Corpus.merge`/`InMemoryBackend.merge` de dos proveedores, `add_paper`
  con una fila de otro carril, `Corpus.provider` sobre una tabla mixta, y en el store (§4) toda
  escritura con filas de otro carril o sin `provider`. Es subclase de `ValueError`, **no** de
  `B2GError`. Desde el Corte 3b el decorador CLI `handle_errors` la mapea a **`DataError` exit 2**
  (`DATA_ERROR`) en todos los comandos; `run_restore` ya no la traduce por su cuenta. (`code_for`, el
  mapeo puro de §0, todavía no la reconoce: ver ADR 0053, enmienda del Corte 3b.)
- **`read_corpus_parquet(path, schema_version=None) -> pa.Table`** (`bib2graph.corpus`): lee un
  `corpus.parquet` y lo devuelve con exactamente `CORPUS_SCHEMA`. El archivo en disco no se toca. La
  usan `CorpusSnapshot.corpus` (pasa `manifest.schema_version`) y `snapshot restore` (no la pasa).
  - **Compat v1:** si el archivo no tiene la columna `provider` (todo parquet pre-#253 es OpenAlex por
    construcción), la completa con `"openalex"`.
  - **Compat `< "3"`** (Corte 4, #254): recalcula los ids `tt:` con la clave vigente (§1.1) para que
    `restore` no duplique papers contra un store ya migrado. Solo toca ids `tt:`, conserva el prefijo
    y no re-ancla a `doi:`/`src:`. Si dos filas del mismo carril colapsan al mismo `id`, se fusionan
    con `_merge_rows` (D3 de ADR 0013) en la posición de la primera. **Se recalcula solo si hay una
    señal de versión `< "3"`, no siempre**: un id `tt:` se asignó con el título de ese momento, y si el
    título se editó después, recalcularlo cambia el id de un paper que ya estaba bien identificado. La
    versión se toma de la primera fuente disponible, en este orden:
    1. La clave `bib2graph.schema_version` del **metadata del schema del parquet**. La sella la escritura del
       snapshot desde el Corte 4.
    2. El `schema_version` del manifest: el argumento (`CorpusSnapshot.corpus` pasa
       `manifest.schema_version`) o, sin argumento, el `manifest.json` hermano. Si el manifest existe
       pero no tiene la clave, la versión es **desconocida** y se pasa a la fuente 3.
    3. La columna `provider`: si falta, es v1 y se recalcula. Si está, se trata como v3.

    Ver ADR 0053, enmienda del Corte 4, puntos 3 y 7, y `registro-ia.md` 256.11 y 256.15.
  - **Compat `< "4"`** (0.16.0, ADR [0054](decisiones/0054-normalizador-unico-doi-migracion-v4.md)):
    normaliza la columna `doi` con `normalize_doi` y recalcula los ids `doi:` (un valor que no es DOI
    cae a `src:`/`tt:`), con la misma señal de versión. Colisiones del mismo carril: `_merge_rows` en
    la posición de la primera, con `is_seed` = OR. Recalcular un `doi:` es seguro aunque la única señal
    sea "columna `provider` presente" (fuente 3), porque el `doi:` es función pura de la columna `doi`.
  - **Compat `< "5"`** (ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md)): las columnas ausentes (`work_type`, `cited_by_count`) se
    completan con nulos.
  - Los ejemplos commiteados (`examples/`, §2.1) siguen en parquet v1 y se leen por esta vía.

**Backend y estado del lazo** (ADR [0015](decisiones/0015-corpus-tabular-backend.md) /
[0016](decisiones/0016-maquina-estados-lazo.md)):

- **Las mutaciones se delegan al `TabularBackend`.** D1/D2/D3 son contrato que cada backend cumple
  (InMemory en Python, DuckDB por SQL). El `corpus_hash` (D2) se computa siempre sobre `to_arrow()`.
- **El `CycleState`** (`SEEDED → FORAGED → FILTERED → BUILT → MONITORED`, transiciones permisivas) vive
  en el **backend persistente** (`DuckDBBackend`), no en el `Corpus` efímero (tabla `loop_state_log`
  append-only; estado actual = última fila), expuesto vía `loop_state()`/`set_loop_state()` (§4) y
  `b2g status`.

### 1.3 `Manifest` y `CorpusSnapshot`

```python
class Manifest(BaseModel):
    """Metadatos del Corpus. Se serializa a manifest.json junto al parquet del snapshot."""
    # Obligatorios (sin default) — D5
    schema_version: str
    corpus_hash: str
    lib_version: str
    created_at: datetime
    # Con default — D5
    openalex_version: str | None = None          # versión/fecha del snapshot de OpenAlex usado
    equations: list[EquationRef] = []            # ecuaciones + query OpenAlex ejecutada + reporte de traducción
                                                  # EquationRef vive en `bib2graph.corpus` (NO en `schemas`).
                                                  # ADR 0050 D1: extendida con engine/params/created_at;
                                                  # se PERSISTE en la tabla `equations` del store vivo (§1.5)
                                                  # y `DuckDBStore.load()` la RECONSTRUYE de vuelta (D1
                                                  # completo, QA 0.14.0 #1): el snapshot sella la tabla
                                                  # fielmente, no `[]`.
    chaining: ChainingParams | None = None       # profundidad, topes, dirección
    preprocessors: list[PreprocRef] = []         # normalize + thesaurus aplicados
    filters: list[FilterStep] = []               # criterios incl/excl con conteos (flujo PRISMA)
    enrichers: list[EnricherRef] = []            # opcional (resolución de refs / 2º nivel)
    loop_state: str | None = None                # estado del lazo del workspace al sellar (ADR 0059 D2);
    loop_round: int | None = None                # None en manifests anteriores o corpus sin store.
                                                  # `snapshot restore` lo retoma en un workspace sin estado.

class CorpusSnapshot:
    """Carpeta con corpus.parquet + manifest.json: EXPORT sellado del estado vivo en un instante.
    Reproducible y versionable (git-lfs / DVC). No es la biblioteca viva, es su foto."""
    path: Path
    manifest: Manifest

    @property
    def corpus(self) -> Corpus: ...
```

**Notas de contrato** (ADR [0013](decisiones/0013-identidad-hash-merge-corpus.md); D5/D6):

- **`corpus_hash` se calcula al sellar:** el Manifest en memoria lleva `corpus_hash=""` (placeholder);
  el hash real (D2) se computa en `snapshot()` y vive en `CorpusSnapshot.manifest`.
- **Obligatorios** (D5): `schema_version`, `corpus_hash`, `lib_version`, `created_at`; el resto con
  default. Si `importlib.metadata` no resuelve la versión instalada, `lib_version = "unknown"` (no
  `"0.0.0"` inventado — honesto sobre la reproducibilidad).
- **`schema_version`** (D6): se escribe y round-tripea (hoy `"5"`, §1.1). Al **leer** un snapshot,
  `"1"` a `"3"` se aceptan por compat (`read_corpus_parquet`, §1.2: completa `provider` y recalcula
  los `tt:` y los `doi:`); no hay rechazo por versión del parquet. El **store vivo** tiene su propia versión y
  migración (`store_meta`, §4.0).

### 1.4 `TabularBackend` (Protocol) e `InMemoryBackend`

El **contenedor** del `Corpus` es un `TabularBackend` (Protocol `@runtime_checkable`); el `Corpus`
**delega** en él (ADR [0015](decisiones/0015-corpus-tabular-backend.md)). El núcleo depende **solo
del Protocol** (no de `duckdb`). Las **mutaciones tienen semántica de valor**: cada operación
devuelve una **instancia nueva** del backend; la original no muta. `id` ya viene calculado por
`Corpus.add_paper` (D1 se valida antes de delegar). Las reglas D1/D2/D3 (ADR
[0013](decisiones/0013-identidad-hash-merge-corpus.md)) son **contrato de este Protocol**: cada
implementación las cumple a su manera (InMemory en Python, DuckDB en SQL).

```python
@runtime_checkable
class TabularBackend(Protocol):
    """Respalda el contenido del Corpus. Cumple D1/D2/D3 (ADR 0013).
    Implementaciones: InMemoryBackend (puro, tests) / DuckDBBackend (biblioteca viva, Hito 3)."""

    def to_arrow(self) -> pa.Table: ...
        # Contenido completo como tabla Arrow canónica. Puente a los proyectores puros.
    def add_paper(self, row: dict) -> "TabularBackend": ...
        # `id` ya calculado y fila ya validada por Corpus.add_paper. Devuelve backend nuevo.
    def merge(self, other_table: pa.Table) -> "TabularBackend": ...
        # Fusión D3: orden por primera aparición (filas de self, luego nuevas), dedup por `id`.
    def apply_curation(self, ids: list[str], *, action: str, by: str,
                       decided_at: str | None = None) -> "TabularBackend": ...
        # accept/reject: AGREGA un evento al log `provenance` (action/decided_by/decided_at).
        # `decided_at` (ISO8601 UTC) inyectado desde la frontera (Hito R2, ADR 0017);
        # `None` → fallback `datetime.now(UTC)` (uso como librería). NO entra al corpus_hash.
    def filter_view(self, view: Literal["seeds", "candidates", "accepted"]) -> pa.Table: ...
        # Vista filtrada (is_seed / curation_status == 'candidate' | 'accepted').
    def corpus_hash(self) -> str: ...        # D2, order-independent, sobre el contenido
    def __len__(self) -> int: ...
    def __eq__(self, other: object) -> bool: ...   # igualdad canónica por corpus_hash (D2)

    # #54: tabla hermana `referenced_but_not_fetched` (append-only, par de
    # loop_state_log) — los IDs que el backward chaining OBSERVA sin materializar en el corpus (§5).
    # FUERA de la tabla `corpus` y del corpus_hash (son estado, no contenido; ADR 0017).
    def add_referenced_refs(self, ref_ids: list[str], *, cycle_round: int) -> "TabularBackend": ...
        # Registra IDs observados (idempotente por existencia de `ref_id`; observed_at = now() del backend).
    def referenced_refs_count(self) -> int: ...    # nº de IDs observados distintos
    def referenced_refs(self) -> list[str]: ...    # los ref_id observados, en orden de inserción

    # ADR 0050 D1: tabla hermana `equations` (objeto ecuación de 1ª clase; FUERA del corpus_hash,
    # como referenced_but_not_fetched). Firmas y schema en §1.5.
    def persist_equation(self, equation_id: str, *, engine: str, raw_query: str,
                         params_json: str, label: str | None = None,
                         created_at: str | None = None) -> None: ...   # upsert idempotente por equation_id
    def load_equations(self) -> list[dict[str, object]]: ...           # filas persistidas, orden de inserción
```

| Implementación | Estado | Notas |
|----------------|--------|-------|
| `InMemoryBackend` | **v1** | **Núcleo puro, sin I/O.** *Working set* efímero y backend de los tests (el núcleo se testea sin DuckDB). Semántica de valor; hereda la lógica del Hito 1 (mutación en Python sobre listas de dicts, table-rebuild). No persiste. |
| `DuckDBBackend` | **v1, por defecto** | La **biblioteca viva** (ADR 0009/0015): **construido** (Hito 3). Mutación por SQL puro (`INSERT … ON CONFLICT (id, provider) DO UPDATE` + merge D3 en SQL/UDF, **atado a un carril**, §4), persiste entre corridas (`.duckdb` o `:memory:`), aloja el `LoopState` (ADR 0016). Pasa la suite de contrato de backend (D1/D2/D3). Carga **perezosa** (PEP 562): no se importa con `import bib2graph`. Ver §4. |

`TabularBackend` e `InMemoryBackend` son **símbolos públicos v1** (`from bib2graph import
TabularBackend, InMemoryBackend`). El contrato D1/D2/D3 se verifica con una **suite parametrizada
por backend** (`tests/unit/test_backends.py`), ahora parametrizada **también con `DuckDBBackend`**
(Hito 3, construido): el backend SQL cumple los mismos invariantes que el InMemory.

### 1.5 Objeto/tabla `equations` — la ecuación como objeto de 1ª clase (ADR 0050 D1, v1)

La ecuación de búsqueda **se persiste como objeto de 1ª clase** en el store vivo (ADR
[0050](decisiones/0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D1, 0.14.0), no solo como el
`equation_id` string suelto dentro del JSON de `provenance`. Es una **tabla hermana** del backend
(análoga a `loop_state_log`/`referenced_but_not_fetched`): SQL en `DuckDBBackend`, estructura
equivalente en `InMemoryBackend`. Schema de la tabla `equations` (PK `equation_id`):

| Campo | Tipo | Nullable | Notas |
|---|---|---|---|
| `equation_id` | `string` (**PK**) | no | formato `eq-<YYYYMMDDTHHMMSSffffff>` (UTC con microsegundos, `sources.base.new_equation_id`, ADR [0067](decisiones/0067-calibrar-antes-de-sembrar.md) D3; los ids viejos `eq-<YYYYMMDDTHHMMSS>` siguen válidos); mismo que en `provenance`. Estable. |
| `engine` | `string` | no | motor que ejecutó la búsqueda: token `Provider` (`openalex` \| `s2` \| `doaj`; futuro `crossref`). |
| `raw_query` | `string` | no | la ecuación **cruda** tal como la escribió el usuario (`EquationSpec.query` / `--equation`), **antes** de traducir a filtros OpenAlex. Es lo que el consumidor programático confirma y hashea (§1.6). |
| `params_json` | `string` (JSON) | no (default `'{}'`) | superconjunto de `EquationRef` + los flags de `seed`: `{exclude, max_results, native, min_year, max_year, types, languages, executed_query, translation_report}`. |
| `label` | `string \| null` | sí | etiqueta del bloque (`seed --label` / `label:` del spec); la usa `read stats --group-by label`. |
| `created_at` | `string` (ISO8601 UTC) | no | sello de creación de la ecuación. |

- **`provenance.equation_id` es una FK / denormalización** a `equations.equation_id`. **La tabla
  `equations` es la fuente de verdad; el `equation_id` string en `provenance` es cache/denormalización.**
  Retrocompat total: los consumidores que solo leen `provenance.equation_id` **no rompen** (el string
  sigue ahí). En escritura nueva **ya no contiene el prefijo `chaining:`** — el overload se disuelve vía
  `source_kind` (ADR [0050](decisiones/0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D2, §1.1
  `ProvenanceEvent`). Corpus viejos con `chaining:*` se migran **on-read**
  (`parse_provenance_migrated`, §1.1) — la escritura nueva va limpia.
- **Se persiste al sembrar.** `b2g seed --equation`/`--spec` escribe una fila en `equations` en la
  biblioteca viva (`store.backend.persist_equation(...)`, idempotente por `equation_id` PK: `INSERT OR
  REPLACE` en DuckDB, upsert por posición en InMemory). El `raw_query` que se persiste es la ecuación
  cruda; `params_json` serializa `EquationRef.params`.
- **El chaining NO crea filas en `equations`** (un citante forrajeado no vino de una ecuación; queda
  con `equation_id=null` + `source_kind="chaining_forward"`/`"chaining_backward"`).
- **Round-trip completo (D1, QA 0.14.0 #1).** `DuckDBStore.load()` **reconstruye `manifest.equations`**
  desde esta tabla al rehidratar (mismo patrón que `filters`/`enrichers`, ver §4 "Procedencia del
  Manifest persistida entre cargas"). Por eso el `manifest.json` que sella `snapshot create` **refleja
  fielmente la tabla `equations`**, no un `[]` vacío: la persistencia y la carga cierran el ciclo, la
  procedencia sobrevive entre sesiones. (`b2g status` la expone directo de `load_equations()`, sin
  pasar por el manifest reconstruido; ver §Convenciones CLI · `status`.)

**`EquationRef`** (`bib2graph.corpus`, **NO** `schemas`) es la vista Python de esta fila, reusada en el
`Manifest` del snapshot (§1.3). ADR 0050 D1 la **extiende** (aditivo, retrocompat):

```python
class EquationRef(BaseModel):
    """Referencia a una ecuación ejecutada. Vive en bib2graph.corpus (ADR 0030 + 0050 D1).
    Se sella en Manifest.equations (snapshot) Y se persiste en la tabla `equations` (store vivo)."""
    equation_id: str                                    # PK, `eq-<YYYYMMDDTHHMMSS>` (seed)
    query: str                                          # query EJECUTADA (traducida) — campo histórico
    translation_report: list[str] = Field(default_factory=list)
    engine: str | None = None                           # ADR 0050: motor (token Provider: `openalex`|`s2`|`doaj`)
    params: dict[str, object] = Field(default_factory=dict)  # ADR 0050: raw_query, exclude, max_results,
                                                        # native, min_year, max_year, executed_query
    created_at: str | None = None                       # ADR 0050: sello ISO8601 UTC
    label: str | None = None                            # ADR 0077: equations.label (sobrevive a snapshot/restore)
```

> **`query` = query traducida (histórico); la ecuación CRUDA vive en `params["raw_query"]`** (= la
> columna `raw_query` de la tabla y lo que se hashea, §1.6). No se confunden: `query` mantiene el uso
> histórico del campo; `raw_query` es lo que el usuario escribió.

**Métodos del backend (aditivos al Protocol `TabularBackend`, §1.4):**

```python
def persist_equation(self, equation_id: str, *, engine: str, raw_query: str,
                     params_json: str, label: str | None = None,
                     created_at: str | None = None) -> None: ...
    # Upsert idempotente por equation_id (PK). created_at=None → datetime.now(UTC).
def load_equations(self) -> list[dict[str, object]]: ...
    # Filas persistidas (equation_id, engine, raw_query, params_json, label, created_at),
    # en orden de inserción. Copia defensiva.
```

**D2 (`source_kind`) implementado en 0.15.0 (#320).** El `ProvenanceEvent` ya lleva `source_kind`
(§1.1) aditivo al lado de `chaining_hop`, que **no se toca** (constraint del consumidor programático,
§1.7). Escritura nueva: `equation_id=null` + `source_kind="chaining_forward"`/`"chaining_backward"`
para citantes; `equation_id="eq-…"` + `source_kind="seed_equation"` para semillas. **Corpus pre-D2 con
`equation_id="chaining:…"` se migran on-read** vía `parse_provenance_migrated` (y los seeds `eq-…` derivan
`source_kind="seed_equation"`, #327; sin reescribir stores;
el parser se mantiene en runtime, no es breaking). `corpus_hash` intacto (R2 excluye `provenance`).

### 1.6 Metadata del schema Arrow — `equation_hash` (ADR 0050 D3, v1) — contrato con el consumidor programático

`to_arrow()` (§1.2) puebla la **metadata del schema Arrow** (`pa.schema(...).with_metadata({...})`,
bytes→bytes) con la ligadura ecuación↔corpus, **cuando hay exactamente una ecuación** en la tabla
`equations` (§1.5). Claves (bytes UTF-8):

| Clave | Valor |
|---|---|
| `equation_hash` | SHA-256 (hex, **minúsculas**) de la ecuación cruda normalizada (ver abajo). |
| `equation_hash_algo` | `"sha256"` (constante; explícito para versionar el algoritmo del digest). |
| `equation_expression` | la ecuación **cruda** (`raw_query`), para trazabilidad. |
| `equation_id` | la FK (`eq-…`), para cruzar con la tabla `equations` (§1.5). |

**Clave `provider` (ADR 0053 D2.3, Corte 3b; aditiva).** `b2g export --format arrow` agrega además
`provider` = token del carril exportado (`openalex`, `s2`), **siempre**, haya o no ecuación. La pone
el exportador CLI (`cli/commands/export.py`), no `to_arrow()`. El consumidor la usa para saber de qué
namespace son `source_id`/`references_id` (§1.7, ADR 0053 R4).

**Normalización canónica del hash — `strip()` puro, CONGELADO (contrato de verificación del consumidor).** Se
hashea la ecuación **cruda** (`raw_query` = lo que el usuario escribió, **antes** de traducir a filtros
OpenAlex):

```python
equation_hash = hashlib.sha256(raw_query.strip().encode("utf-8")).hexdigest()
```

Es decir: **solo `str.strip()`** (elimina espacios al inicio/final) → codificar en **UTF-8** →
**SHA-256** → **hexdigest en minúsculas**. **NO** colapsa espacios internos, **NO** cambia mayúsculas,
**NO** normaliza comillas ni Unicode (NFC/NFKC). Esta definición es **exactamente** la del contrato de
verificación del consumidor y **se congela**: una vez que el consumidor programático empiece a verificar,
cambiar la normalización rompería la verificación (por eso `equation_hash_algo` deja versionar el
algoritmo para evoluciones controladas).

- **Regla 1-ecuación → presente / 0-o-N → omitida** (congelada, ADR 0050 D3). Exactamente **una**
  ecuación en `equations` → la metadata (`equation_hash`/`equation_hash_algo`/`equation_expression`/
  `equation_id`) se puebla. **Cero o múltiples** ecuaciones → la metadata se **omite por completo** y
  `build_equation_metadata` devuelve un **`warning`** accionable. **Nunca se inventa un hash** para 0 o
  >1 ecuaciones (fallar suave y honesto, no mentir un hash que el consumidor programático no podría
  verificar). El helper puro `build_equation_metadata(equations) -> tuple[dict[bytes, bytes], str | None]`
  (`bib2graph.backends.memory`) implementa la regla; `to_arrow()` lo aplica silenciosamente (el
  `warning` lo emite el punto de consumo, p. ej. `b2g export --format arrow`).
- **Contrato a FUTURO, no bloqueante.** La verificación por hash **aún no está implementada del lado del
  consumidor** (su contrato de verificación en estado Propuesta). bib2graph emite el hash bien (strip
  exacto) para dejar la ligadura lista **para cuando** el consumidor programático la active; su ausencia
  no frena nada.

> **El schema de columnas de `to_arrow()` (los 19 nombres+tipos que el consumidor programático lee) y el
> dominio de `curation_status` (`candidate | accepted | rejected`) son CONTRATO con consumidores
> externos** — ver §1.7. La metadata de ecuación (D1/D3) es **aditiva**: no toca esas columnas.

### 1.7 Contrato con consumidores externos — schema del Arrow congelado

Un **consumidor programático** carga corpus reales subiendo el **Arrow que produce `to_arrow()`**
(Feather de `b2g export --format arrow`, §CLI). Un usuario programático que integra el Arrow de bib2graph
reportó que su ingest impone un **constraint DURO** sobre el schema (ADR 0050 §Constraints del consumidor
programático): estos dos elementos son **contrato con consumidores externos y no se cambian sin coordinar
cross-repo**:

1. **El schema de columnas del Arrow — los 19 nombres+tipos load-bearing que el consumidor programático
   lee** (`INGESTED_COLUMNS`): `id`, `doi`, `source_id`, `references_id`, `references_doi`, `title`,
   `year`, `abstract`, `source`, `curation_status`, `is_seed`, `provenance`, `authors_raw`, `authors_id`,
   `authors_affiliations`, `keywords_raw`, `keywords_id`, `institutions_raw`, `institutions_id`.
   `source_id`/`references_id` deben seguir siendo ids OpenAlex del **mismo namespace** (`W…`): el
   consumidor programático joinea `references_id` de un paper contra `source_id` de otro para armar el
   grafo de citas. Un rename/retipo los vuelve **invisibles sin error** (rompe en silencio).
   **Multi-proveedor (ADR 0053 R4):** esto vale para el carril `openalex`. Un Arrow de otro carril es
   coherente por dentro (un solo namespace por archivo), pero sus ids **no** son `W…`: lo declara la
   metadata `provider` (§1.6) y `export` emite un warning. Coordinar con el consumidor antes de
   entregarle un carril ≠ `openalex`.
2. **El dominio de `curation_status` — exactamente `candidate | accepted | rejected`**. El ingest del
   consumidor programático hace `.exclude(rejected)`; renombrar un estado filtra mal los papers rechazados.

**Regla: aditivo es seguro; renombrar/retipar/estrechar NO.** **Agregar** columnas nuevas a
`CORPUS_SCHEMA` o metadata nueva al schema (como `equation_hash`, D3) es **100% seguro** — el consumidor
programático ignora todo lo que no está en `INGESTED_COLUMNS` y toda metadata que no consume. **Renombrar,
retipar o estrechar el dominio** sobre lo que el consumidor programático lee **rompe la carga** (varios
rompen en silencio).

Esto lo blinda el **test guardarraíl `tests/unit/test_arrow_schema_contract.py`** (#296, ya en dev): una
**copia congelada** de los 19 nombres+tipos + el dominio de `curation_status`, que falla si alguien
renombra/retipa una columna load-bearing o cambia el dominio. Agregar columnas nuevas lo deja pasar
(verificado). Referencia normativa: **ADR 0050 §Constraints del consumidor programático**.

### 1.8 Red tipada en el Arrow del corpus (ADR 0052, v1, #321)

`b2g export --format arrow` extiende el contrato del Feather con la **red tipada** del último
`b2g build` sobre el corpus scopeado, en el **mismo archivo autoverificable** (sin multi-tabla ni hacks
de Arrow IPC estándar). El cierre **asociativo** `papers.id ↔ network_edges[].neighbor_id` es exacto por
construcción. Es **aditivo** sobre §1.6/§1.7: **no toca** los 19 nombres+tipos load-bearing del
consumidor programático, ni el dominio de `curation_status`, ni el `corpus_hash`: `compute_corpus_hash` **excluye** las 5 columnas de red
(`constants.ARROW_NETWORK_COLUMNS`), así que el mismo corpus exportado con y sin red da el mismo
`corpus_hash` (ADR 0052 §Constraints; corregido post-0.15.0 — en 0.15.0 el hash de la tabla con red
difería).

#### 5 columnas nuevas en la tabla `papers`

Pobladas **si y solo si** hay `NetworkArtifact` disponible del `b2g build` para el `--network-type`
pedido. **Ausentes** (no `null`/no vacías — el Arrow no las trae; el schema no las declara) si el
corpus no tiene red computada (modo degradado, abajo).

| Columna | Tipo Arrow | Nullable | Semántica |
|---|---|---|---|
| `community_id` | `int64` | **no** | id de la comunidad del paper en la red. **Negativo (`-1`) = outlier/no asignado** (paper sin aristas o sin match en el grafo). |
| `degree_weighted` | `int64` | **no** | suma de los pesos de las aristas del paper. Aislados = `0`. |
| `intra_community_pagerank` | `float64` | **no** | PageRank del paper **dentro del subgrafo de su comunidad**, ponderado por `weight` (ADR 0052 D3). Robusto al tamaño: una comunidad de 5 nodos y una de 500 dan PageRanks comparables. **0.0** para papers sin match en el grafo. |
| `network_edges` | `list<struct<neighbor_id: string, weight: int64>>` | **no** | aristas **salientes** del paper. `neighbor_id` = `Col.ID` canónico del vecino (`doi:…` / `src:…` / `tt:…` — la misma regla de identidad del corpus, **NO** `source_id` crudo). `weight` = peso de la arista. **Lista vacía** si el nodo está aislado. |
| `network_communities` | `list<struct<community_id: int64, size: int64, modularity: float64>>` | **no** | partición **global** de la red, **idéntica para todos los papers** del Arrow (no es por-nodo). Lista de un solo elemento si la partición tiene 1 comunidad; vacía si `detect_communities` no corrió. `modularity` es la de Newman **de la partición entera** (misma por entrada, por consistencia de tipo). |

**Cruce estable:** el `neighbor_id` de `network_edges` es el `Col.ID` (`doi:…` cuando hay DOI,
`source_id:…` cuando no, `tt:…` cuando tampoco — la misma regla que el resto del corpus). El
consumidor joinea con `papers.id` por igualdad exacta de string. **No** se exportan aristas con
`source_id` crudo: el `source_id` ya está como columna de `papers` (§1.7, constraint duro del
consumidor programático). Esta es la **decisión más contraintuitiva** del ADR 0052 pero la única que
mantiene la coherencia con la identidad DOI-ancla del corpus (ADR [0036](decisiones/0036-identidad-source-id-agnostica-doi-ancla.md)).

#### 5 claves nuevas en la metadata del schema Arrow (aditivas sobre §1.6)

`arrow_with_network` extiende la metadata con (solo si hay `NetworkArtifact`):

| Clave | Valor | Cuándo |
|---|---|---|
| `network_type` | `"bibliographic_coupling"` \| `"cocitation"` | Una red por Arrow. **Ausente** en modo degradado. |
| `network_type_algo` | `"louvain"` \| `"label_prop"` \| `"greedy_modularity"` | Solo presente si `network_type` está presente. Refleja el `clustering` del `NetworkSpec` del `b2g build` que produjo la red. |
| `network_resolution` | float como string | Solo presente si `network_type` está presente. Refleja la `resolution` del `NetworkSpec`. |
| `network_scope` | `"full"` \| `"seeds_only"` | Solo presente si `network_type` está presente. Refleja el `scope` del `NetworkSpec`. |
| `network_corpus_scope` | `"active"` \| `"all"` \| `"accepted"` \| `"seeds"` | Solo presente si `network_type` está presente. Scope del **corpus** con que `b2g build` armó la red (sello `networks/.scope`, vocab CLI; cache sin sello → `"all"`). Explica los `community_id = -1` de los papers que el export incluye y el build no (p. ej. rechazados con `build` default y `export --scope all`). ADR [0057](decisiones/0057-scope-del-build-en-arrow-y-stats-por-idioma-proveedor.md). |

Conviven con `equation_hash` / `equation_hash_algo` / `equation_expression` / `equation_id` de §1.6.
La metadata es **inmutable** una vez escrita; el consumidor la lee y, si `network_type` está ausente,
sabe que está en **modo degradado** (abajo).

#### Una red por Arrow, configurable (`b2g export --network-type`, ADR 0052 D2)

- **Default:** `bibliographic_coupling` (la más robusta en one-shot, la primera del `Networks.quick`).
- **Override:** nuevo flag **`--network-type`** que reusa el `NetworkKind` StrEnum existente en
  `bib2graph.constants` (fuente única, ADR [0023](decisiones/0023-capa-constants-modelos-schema.md)) — no se introduce literal nuevo.
- **Kinds no-papers** (`author_collab` / `institution_collab` / `keyword_cooccurrence`): los nodos de
  esas redes **no son papers**; el struct anidado `network_edges`/`network_communities` no aplica.
  `arrow_with_network` rechaza esos kinds con `ValueError` y la CLI los cubre con un **`warning`**
  accionable y exporta igual la tabla pelada (`"network_type=<kind> not supported in Arrow export;
  use --format graphml for this kind"`). Para esos kinds, usar `--format graphml`.
- **`PAPER_NETWORK_KINDS`** (`bib2graph.constants`, ADR 0023) es la fuente única que decide qué kinds
  se pueden embeber: `frozenset({NetworkKind.BIBLIOGRAPHIC_COUPLING, NetworkKind.COCITATION})`.
- **`cocitation` requiere `cited_by_id` poblado** (ADR 0052 D2). Si se pide `--network-type cocitation`
  pero ningún paper del corpus tiene `cited_by_id` no-vacío, `b2g export` emite **`DataError` (exit 2)**
  accionable ("run 'b2g chain --direction forward' first") — no exporta un Arrow con red vacía.
- **Multi-red en un mismo Arrow** queda **diferida a 0.16.0+** (el struct puede explotar de tamaño si
  hay 5 redes con miles de aristas cada una; se decide bajo demanda).

#### Modo degradado honesto (ADR 0052 D4)

`b2g export --format arrow` sobre un corpus sin `b2g build` previo (o build que falló, o restaurado
de un snapshot anterior al build): el Arrow se exporta **igual**, pero las **columnas de red están
ausentes** (no `null`/no vacías — el Arrow no las trae, el schema no las declara), `network_type`
**ausente** en metadata. El envelope `--json` lleva un `warning` top-level:

```json
{
  "warnings": [
    "no hay red calculada: el corpus se exporta sin columnas de red. Ejecuta 'b2g build' para adjuntar una red tipada al export (o pasa --no-network para exportar sin red y sin este aviso)."
  ]
}
```

**Exit code = `0`** (export exitoso, modo degradado documentado). El consumidor lee la **ausencia de
`network_type` en la metadata del schema** como "esto es un corpus pelado" y obra en consecuencia.

Por qué no exportamos structs vacíos con `null`/`[]`: ocuparía espacio y mentiría sobre la presencia
de una red que no existe. La forma del Arrow cambia con y sin red; el consumidor **debe** validar la
presencia/ausencia de las columnas de red (es la disciplina que el constraint "rompen-en-silencio" del
§1.7 ya impone).

#### Envelope `--json` aditivo para `export --format arrow` (ADR 0052 D5)

`schema="1"` intacto. Se agregan al dict `data` los siguientes 8 campos **siempre** presentes en
`--format arrow` (los otros formatos de `export` no los llevan), todos `null`/`0` cuando no hay red
embebida:

| Campo | Tipo | Semántica |
|---|---|---|
| `network_type` | `string` \| `null` | Refleja la metadata del Arrow. `null` en modo degradado o kind no-paper. |
| `network_nodes` | `int` | Nº de nodos en la red (papers con al menos una arista). `0` en modo degradado. |
| `network_edges` | `int` | Nº de aristas en la red. `0` en modo degradado. |
| `network_communities` | `int` | Nº de comunidades detectadas. `0` en modo degradado. |
| `network_modularity` | `float` \| `null` | Modularidad de Newman de la partición (`nx.community.modularity`). `null` en modo degradado. |
| `network_type_algo` | `string` \| `null` | `"louvain"` \| `"label_prop"` \| `"greedy_modularity"`. `null` en modo degradado. |
| `network_resolution` | `float` \| `null` | Resolución del `NetworkSpec`. `null` en modo degradado. |
| `network_corpus_scope` | `string` \| `null` | Igual a la metadata `network_corpus_scope` (ADR 0057). `null` en modo degradado. |

Son **informativos** (el consumidor puede sacarlos del Arrow leyendo la metadata y las columnas, pero
tenerlos en el envelope le evita parsear el schema). El bloque `maturity` existente se mantiene intacto
(§Envelope, #160).

#### Función núcleo y dependencias

- `networks/intra_community_pagerank.py::intra_community_pagerank(graph, communities, *, weight="weight")
  -> dict[node, float]` — función pura (núcleo; sin I/O, sin red, sin duckdb). Computa PageRank
  restringido al subgrafo de cada comunidad. Costo total O(|V| + |E|) en subgrafos disjuntos. Para
  comunidades de 1 nodo aislado, PageRank = `1.0` por convención de `nx.pagerank`.
- `exporters/arrow.py::arrow_with_network(table, artifact) -> pa.Table` — función pura: si
  `artifact is None`, devuelve `table` intacta (modo degradado); si no, exige `kind ∈ PAPER_NETWORK_KINDS`,
  adhiere las 5 columnas (con `nullable=False` enforced vía cast del schema) y extiende la metadata
  con las 4 claves de red. No toca I/O, no muta `table`, no afecta `corpus_hash`.
- **Dependencia nueva:** `scipy>=1.17.1` al núcleo (`[project.dependencies]`, `pyproject.toml`).
  `nx.pagerank` lo requiere. **No** es opt-in ni `[extra]`: vive en el núcleo porque la red tipada es
  núcleo puro.

---

## 2. Costura `Source` — sembrar un corpus

El contrato `Source` es **agnóstico de la forma de OpenAlex** (ADR
[0018](decisiones/0018-source-agnostico-calidad.md)): separa lo que **todo** corpus necesita para
existir de lo que **algunas** fuentes pueden o no entregar.

- **Mínimo universal** (obligatorio para toda `Source`): `id`, `title`, `year`, `authors_raw`,
  `keywords_raw`. Habilita ya las redes de **co-autoría** y **co-ocurrencia de keywords**.
- **Enriquecimiento opcional** (la `Source` puede omitirlo; el schema admite nulos): `references_id`
  / `references_doi`, `cited_by_id`, `authors_affiliations` (per-autor), `institutions_id`.
  Habilita acoplamiento, co-citación, redes de instituciones y asortatividad geográfica.

Una `Source` que solo provee el mínimo es **ciudadana legítima** (habilita fuentes
latinoamericanas — SciELO, Redalyc, La Referencia — sin obligarlas a entregar lo que no tienen);
los proyectores de enriquecimiento producen redes parciales sobre esos papers y lo **reportan**
(no fallan). *(El contrato se declara en v0.1; las fuentes nuevas e impl son posteriores.)*

```python
class Source(Protocol):
    """Convierte una entrada externa en un Corpus. Acceso a campos DEFENSIVO (sin KeyError).
    Debe entregar el MÍNIMO UNIVERSAL (id, title, year, authors_raw, keywords_raw); el
    enriquecimiento (refs/citantes/afiliaciones/instituciones) es OPCIONAL (ADR 0018)."""

    def seed(self, query: str, *, exclude: list[str] | None = None) -> "SeedResult":
        """Siembra desde una ecuación de búsqueda. Devuelve el Corpus + la query ejecutada
        y el reporte de traducción (qué mapeó, qué se aproximó, qué se descartó).
        `exclude` (negaciones quirúrgicas, opcional): cada término se inyecta DENTRO de la
        única expresión `title_and_abstract.search:((query) AND NOT "<término>")` (el campo
        NO se repite) y se REPORTA en el
        translation_report (query visible, ejercicio consciente). Las comillas internas del
        término se sanean. Ignorado con `native=True` (query cruda). Una Source que no siembra
        por ecuación (p. ej. BibtexSource) lanza NotImplementedError."""
    def load(self, path: str) -> Corpus:
        """Siembra desde un archivo (export/pearls). is_seed=True."""

class SeedResult(BaseModel):
    corpus: Corpus
    executed_query: str        # la query OpenAlex EXACTA ejecutada (consciencia, ADR 0007)
    translation_report: list[str]   # mapeos limpios / aproximados / descartados (p. ej. NEAR no soportado) + negaciones aplicadas (exclude, #30)
    universe: int | None = None     # ADR 0067 D4 — meta.count (OpenAlex) / total (S2, DOAJ) de la 1.ª página
```

`OpenAlexSource.preview(query, *, native, exclude, min_year, max_year, types, languages, top=10)`
(ADR 0067 D1) mide sin sembrar: `{executed_query, translation_report, universe, by_year, top}` con el
mismo retry que `seed`. Las tres fuentes exponen `max_results` (tope efectivo, solo lectura).
`load_equation_batch(path, defaults=None) -> list[EquationSpec]` (`sources/equation.py`) carga el TSV
de `seed --preview --batch` (formato en §Convenciones CLI · `seed`).

**Capa declarativa de la ecuación — `EquationSpec` + `load_equation_spec`** (Ciclo 9a, ADR
[0030](decisiones/0030-ecuacion-declarativa-corpus-ejemplo.md); `src/bib2graph/sources/equation.py`).
Empaqueta los parámetros de `b2g seed` en un YAML versionable (el artefacto "qué se busca"), **análogo
a `NetworkSpec`/`load_specs`** del Hito 9. Clave raíz **`equation:`** (objeto, **no** lista — una
ecuación por archivo). El modo `b2g seed --spec equation.yaml` (§convenciones CLI) carga la spec y la
mapea a `run_seed`; equivale a `--equation` + flags.

```python
class EquationSpec(BaseModel):
    """Configuración declarativa de una ecuación de búsqueda (ADR 0030).
    model_config = ConfigDict(extra="forbid"): campo desconocido en el YAML → error accionable."""
    query: str                          # requerido (no vacío) — la ecuación de búsqueda
    exclude: list[str] = []             # #30 — AND NOT "…" DENTRO de la search:((query) AND NOT "…")
    max_results: int | None = None      # #14 — tope (None → default del source, 200)
    native: bool = False                # passthrough crudo a OpenAlex (sin traducción)
    min_year: int | None = None         # filtra: from_publication_date contra OpenAlex
    max_year: int | None = None         # filtra: to_publication_date contra OpenAlex
    types: list[str] = []               # ADR 0067 — type:a|b (minúscula, forma validada)
    languages: list[str] = []           # ADR 0067 — language:es|pt (ISO 639-1)
    label: str | None = None            # ADR 0067 — equations.label (read stats --group-by label)

def load_equation_spec(path: str | Path) -> EquationSpec:
    """Carga/valida la EquationSpec desde un YAML (clave raíz `equation:`).
    Errores accionables (mismo patrón que `load_specs`): YAML malformado → ValueError;
    clave raíz ausente → ValueError; campo desconocido/tipo incorrecto → ValueError
    citando archivo + campo. Importación perezosa de PyYAML."""
```

| Implementación | Estado | Notas |
|----------------|--------|-------|
| `OpenAlexSource` | **v1** | **Referencia/backbone**, sobre `httpx`. Entrega mínimo + enriquecimiento (refs inline + afiliaciones per-autor + instituciones; `cited_by_id` lo puebla el chaining/Enricher, no el seed; `research_areas` sale de `primary_topic`, ADR 0069 D2). Traducción **passthrough**: envuelve la ecuación en `title_and_abstract.search:(...)` y **reporta** los límites WoS (NEAR/comodín/tags) sin traducirlos. Flag `native=True` (query cruda). **Negaciones (`exclude`):** cada `AND NOT "<término>"` se inyecta **dentro** de la única expresión `search:((query) AND NOT "<término>")` (campo no repetido; el filtro de año queda como predicado separado por coma, fuera del `search`) y se reporta en el `translation_report`; con `native` es `ValueError` (años, `types` y `languages` sí se agregan al filtro nativo, ADR 0067 D2). Credenciales inyectadas: la **api_key** se resuelve `arg` → env `OPENALEX_API_KEY` → ausencia ⇒ polite pool (ADR 0012); con key viaja en el header `Authorization: Bearer <key>`. El **email** (arg `email=`/`--email`) viaja como `mailto` en la query (polite pool). Sin key el source **no rompe**: corre en polite pool, solo con menor límite. Paginación por `cursor` con key y por `page=` sin key (tope de OpenAlex: 10 000), con tope `max_results` (default 200). Puebla `Manifest.openalex_version` (ADR 0017). `transport` inyectable (tests sin red). Un **429** agotado → `NetworkError` (exit 4, `RATE_LIMITED`) con mensaje **accionable**: configurar `OPENALEX_API_KEY` es el remedio principal; el cupo diario se renueva, y se muestran `Retry-After`/`X-RateLimit-Reset` si vienen (0.16.0; antes sugería `--email`, que no ayuda con el límite de créditos diarios). Desconexiones (`RemoteProtocolError`/`ReadError`) y timeouts se reintentan con backoff; agotados → `UPSTREAM_TIMEOUT`. |
| `SemanticScholarSource` | **v1, 2º motor** (`--source s2`) | ADR [0042](decisiones/0042-semantic-scholar-segundo-motor.md). Academic Graph API sobre `httpx`. Mínimo universal + `doi`, `source_id`=`paperId`, `references_id`/`references_doi`, `cited_by_id`, `abstract`. **Query nativa, sin traducción** (D3): `executed_query` = la query tal cual, `translation_report` de una línea que lo declara. `seed(query)` **no** acepta `native`/`exclude`/`min_year`/`max_year` (capacidad `seed_filters` ausente). `max_results` ∈ 1..1000. Key por env `S2_API_KEY` (siembra prácticamente la exige; forrajeo no); retry 3 intentos con backoff ante 429/5xx → `NetworkError` con `subcode`. Tokens: `equations.engine = "s2"`, `provenance.source = "s2"`. Expone `fetch_citing_batch`/`fetch_citing_batch_with_works` (`since` aproximado por año), `fetch_works_by_ids` y `work_to_row`. |
| `DoajSource` | **v1, 1ª fuente Sur-global, solo sembradora** (`--source doaj`) | ADR [0053](decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md) Corte 5 (#252). API de búsqueda **v4** de DOAJ sobre `httpx`: `GET /api/v4/search/articles/{query}?page=&pageSize=`, con la query percent-encodeada en el path. **Sin key** (el search es público) y sin polite pool. `pageSize` **fijo** (`min(100, max_results)`, porque DOAJ calcula el offset como `(page-1)*pageSize` y variarlo en la última página saltaría o duplicaría resultados); pagina hasta `max_results` ∈ 1..1000 (default 200; fuera de rango → `ValueError`, que el CLI convierte en exit 1). **Query nativa Elasticsearch/Lucene, sin traducción** (como S2, ADR 0042 D3): `executed_query` = `raw_query` = la query tal cual, y `translation_report` es una línea que lo declara. `seed(query)` **no** acepta filtros (capacidad `seed_filters` ausente). **Capacidad única `seed`**: sin `backward`/`forward` ni enriquecimientos, y no expone `fetch_citing*`, `fetch_works_by_ids` ni `work_to_row`. **Identidad:** `source_id` = id de artículo DOAJ. El DOI sale **solo** del `bibjson.identifier` con `type == "doi"` (los `pissn`/`eissn` de la revista no cuentan) y se normaliza con `bib2graph.constants.normalize_doi`, la regla única del paquete (§1.1, ADR [0054](decisiones/0054-normalizador-unico-doi-migracion-v4.md), 0.16.0). Con DOI, el `id` canónico es el mismo `doi:` que en OpenAlex; sin DOI (≈2/3 en las muestras) queda en **`src:`** (no en `tt:`) y su curación viaja entre carriles solo por equivalencias (§1.1 *Equivalencias*, ADR [0055](decisiones/0055-equivalencias-papers-sin-doi-entre-carriles.md), 0.16.0). **Mapeo:** llena `doi`, `title`, `year` (string → int), `abstract`, `source` (título de la revista), `publisher`, `research_areas` (`subject[].term`), `authors_raw`, `authors_id` (ORCID en forma corta `0000-…`, sin el prefijo `https://orcid.org/`, si hay; si no, el nombre), `authors_affiliations` (texto libre), `keywords_raw` (`bibjson.keywords` con `strip`) y `keywords_id`. DOAJ no da ids de concepto, así que `keywords_id` es la forma normalizada de cada keyword (`casefold`, sin `.`, `;` ni `,` al final, deduplicada por paper) y la red de co-ocurrencia de keywords se arma sin `--thesaurus`. `language` sale de `bibjson.language` y, si falta, del primer idioma de la revista (`bibjson.journal.language`) como aproximación, normalizado a ISO 639-1 minúscula ([#361](https://github.com/complexluise/bib2graph/issues/361)). Deja en `None` `institutions_raw`/`institutions_id` y `references_id`/`references_doi`, y `cited_by_id = []`. **Errores:** retry 3 intentos con backoff ante 429/5xx (copia propia de la política; helper común en [#352](https://github.com/complexluise/bib2graph/issues/352)). Un **400** (Lucene inválido) → `DataError` **exit 2** sin reintentar, con un mensaje que recuerda la sintaxis. Un 429 agotado → `NetworkError` exit 4 `subcode="RATE_LIMITED"` (con `Retry-After` si viene). Un 504 agotado → exit 4 `subcode="UPSTREAM_TIMEOUT"`. Los otros 5xx agotados y los otros 4xx salen como `httpx.HTTPStatusError` (exit 4). `load()` → `NotImplementedError` accionable. Tokens: `equations.engine = "doaj"`, `provenance.source = "doaj"`. |
| `BibtexSource` | **v1, secundaria** | Sembrar desde *pearls* vía `load()`. Extra **`[bibtex]`** (import perezoso de `bibtexparser`); acceso defensivo (campos faltantes sin `KeyError`). Mínimo universal. `seed()` lanza `NotImplementedError`. `.bib` con error grave → `ValueError`; sin entradas válidas → `UserWarning` (no no-op silencioso). Carga bulk con `from_arrow`. **`BibtexSource(provider=DEFAULT_PROVIDER)`** (ADR 0053 D2.1): un `.bib` no es proveedor, así que sus filas se sellan con el carril que recibe (el CLI pasa el activo); la procedencia conserva `source="bibtex"`. Valor desconocido → `ValueError`. |
| `ScieloSource` / `RedalycSource` / `LaReferenciaSource` | futuro | Fuentes regionales, mínimo universal. Declaradas, no implementadas (ADR 0018). |
| `RisSource` / `CsvSource` | futuro | No implementados. |

> **Cada `Source` sella su carril** (ADR 0053 D2.1, Corte 3a): toda fila que produce trae
> `provider` = su token (`OpenAlexSource` → `openalex`, `SemanticScholarSource` → `s2`,
> `DoajSource` → `doaj`, `BibtexSource` → el que recibe). Los citantes que materializa el `Forager` heredan el carril del
> corpus que se expande. Una fila sin `provider` no se puede escribir en el store
> (`ProviderMismatchError`, §4.0).

**Capacidades de `OpenAlexSource` fuera del Protocol `Source`** (específicas del backbone; las consumen
el `Forager` y el `Enricher`):

- **`fetch_citing(openalex_id) -> list[dict]`** (singular, forward chaining): `GET works?filter=cites:`,
  con retry/backoff ante 429/5xx. Al **agotar** los reintentos con **429** → `NetworkError` (exit 4)
  **accionable** (polite pool/`--email`; ADR 0012, #210); los 5xx agotados conservan
  `httpx.HTTPStatusError`. Asimetría deliberada: solo el 429 tiene remedio del lado del usuario.
- **`fetch_citing_batch(ids, *, max_per_paper, since=None) -> dict[seed_id, list[citer_id]]`**: trae los
  citantes **batcheando por OR** (`cites:W1|W2|...`, lotes ≤50), pagina por cursor (con key; sin key, por `page=`) y **atribuye página a
  página** con **presupuesto por semilla** (corta cuando todas alcanzan `max_per_paper`; sin starvation).
  **`since`** filtra a los publicados desde esa fecha (`from_publication_date`; lo usa `chain --since`).
  Lo consume el Enricher para poblar `cited_by_id`.
- **`fetch_citing_batch_with_works(ids, *, max_per_paper, since=None) -> tuple[dict[...], dict[citer_id,
  work]]`**: variante que **conserva la metadata** (`works_map`) que la misma request ya trae (cero red
  extra). La consume el Forager para materializar filas reales en el forward (no placeholders).
- **`fetch_dois_for(ids) -> dict`**: resuelve `references_id`→DOI batcheando por OR (≤100, `select=id,doi`).
- **`fetch_works_by_ids(ids, *, source_kind=None, equation_id=None) -> Corpus`**: materializa works desde sus IDs OpenAlex (batcheo OR ≤100).
  Devuelve un `Corpus` con `is_seed=False`, `candidate`, `provenance[action="fetched_by_id"]`; con
  `source_kind="chaining_backward"` (lo usa `chain --materialize`, ADR 0064) el evento es
  `action="fetched"`, `chaining_hop=1`, `source="chaining:backward"` (mismo kwarg en S2); con
  `source_kind="seed_equation"` y `equation_id` (`seed --from-list`, ADR 0068) entran como
  semillas de esa ecuación; IDs
  inexistentes se omiten sin error; orden determinista; lista vacía → `Corpus` vacío sin tocar la red. Es
  el primitivo que materializaría lo observado por el backward chaining. Centraliza el mapeo JSON→Arrow
  vía `_work_to_row` (parametrizado por `is_seed`/`action`/`chaining_hop`/`source_tag`).
- **Listas, autores e hidratación** (ADR 0068): `fetch_works_json(*, openalex_ids=None, dois=None) ->
  list[dict]` (works crudos con `_FIELDS`, lotes ≤100; lo usa `hydrate`); `search_titles(title, *,
  per_page=5)` (candidatos `title.search` de una cita libre); `search_authors(name, *, per_page=5)`
  (candidatos de `/authors?search=`); `authors_by_orcid(orcids) -> {orcid: [A…, …]}` (todos los
  perfiles con ese ORCID, del de más obras al de menos; ADR 0076 D6); `institutions_found(kind,
  values) -> set[str]` (ROR o `I…` que existen, para validar `--institution`).
  El parseo y el puntaje son núcleo puro: `sources/reflist.py` (`load_reference_list`,
  `parse_citation`, `score_candidate`, `DEFAULT_MIN_CONFIDENCE = 0.85`) y `sources/roster.py`
  (`load_author_roster`, `authors_filter`, `institution_filter`, `MAX_FILTER_VALUES = 100`).

**`work_to_row` (ADR 0053 D1.5, v1).** Toda `Source` con capacidad `forward` expone
`work_to_row(work, *, equation_id, fetched_at, is_seed=True, action="fetched", chaining_hop=None,
source_tag=<token>, source_kind=None) -> dict` (duck-typed): mapea un work crudo de su
`works_map` a la fila canónica. El `Forager` materializa los candidatos forward con
`self._source.work_to_row(...)` y **ya no importa** `sources.openalex._work_to_row`.
`OpenAlexSource.work_to_row` envuelve `_work_to_row`; `SemanticScholarSource.work_to_row` envuelve
`_paper_to_row`.

**Registro de proveedores — `sources/registry.py` (ADR 0053 D1.4, v1).** El proveedor es un dato:

```python
class Capability(StrEnum):   # seed, seed_filters, preview_count, backward, forward,
    ...                      # enrich_cited_by, enrich_refs_doi, resolve_doi, seed_list, hydrate

@dataclass(frozen=True)
class ProviderSpec:
    factory: Callable[..., Any]          # (email, api_key, transport, max_results) -> Source
    capabilities: frozenset[Capability]

PROVIDERS: dict[Provider, ProviderSpec]  # openalex: todas; s2: seed, backward, forward, enrich_cited_by; doaj: seed

def make_source(provider, *, email=None, api_key=None, transport=None, max_results=None) -> Source
def has(provider, capability) -> bool
def require(provider, capability) -> None   # DependencyError (exit 3) que nombra proveedor y capacidad
```

Sin efectos de import (las `Source` se importan perezosamente en cada fábrica). La matriz por
proveedor está en §Convenciones del CLI → `--source`. Agregar un proveedor = una `Source` + una fila
en `PROVIDERS` + el valor en `Provider`.

**Reporte de cobertura/calidad** (concepto declarado, concreto **futuro**; ADR 0018): por seed/source,
mide % de refs resueltas, % con DOI, distribución idioma/región y completitud del enriquecimiento;
alimenta el juicio de cuándo cambiar de Source. Se declara como contrato (función pura sobre `pa.Table`),
sin cablearse vacío.

### 2.1 Convención `examples/` — corpus de ejemplo commiteado

`examples/` es la **única** excepción al `.gitignore` de datos de usuario (ADR
[0030](decisiones/0030-ecuacion-declarativa-corpus-ejemplo.md)): un corpus real, curado y reducido
(CC0/OpenAlex) commiteado al árbol como **caso real reproducible sin red**. Reglas:

- **Un ejemplo = una carpeta de propósito único** (`examples/<nombre>/`), autocontenida, con:
  **`corpus.parquet`** (curado y congelado, schema `CORPUS_SCHEMA`; **parquet/CSV, NUNCA `.duckdb`**),
  **`equation.yaml`** (ecuación de procedencia, `EquationSpec`), **`curacion.csv`** (decisiones de
  curación congeladas que `b2g curate apply` consume — receta determinista) y **`README.md`** (la
  procedencia: la **receta CLI**, no un script).
- **Cómo se restaura:** `b2g snapshot restore --from-corpus examples/<nombre>/corpus.parquet` rehidrata
  el corpus **sin red**, preserva la curación y transiciona a `FILTERED`; luego `build` corre localmente.
- **`.gitignore`:** `!examples/` trackea el ejemplo; `examples/**/*.duckdb` protege de que un store vivo
  se cuele.
- **Ejemplos existentes:**
  - **`examples/valoraciones/`**: ~80 filas (70 `candidate` + 10 `accepted`), armado **100% por CLI**
    (`seed --spec equation.yaml` → `curate apply curacion.csv` → `build --max-citing 25` →
    `snapshot create`). Co-citación presente (rala) + las otras 4 redes sustanciales. Verificado por el
    gate R2 (`tests/unit/test_example_r2_gate.py`: `corpus_hash` + comunidades Louvain estables).
  - **`examples/bibtex/`**: un `sample.bib` chico (10 entradas, con
    variedad deliberada de campos faltantes para ejercitar el parser defensivo) + `README.md` con la
    receta 100% CLI (`b2g init` → `b2g seed --from-bib examples/bibtex/sample.bib` → `b2g build`).
    Demuestra el segundo camino de seed (BibTeX local, sin red). El `.bib` queda trackeado por la
    excepción `!examples/` ya existente.

---

## 3. Costura `Enricher` — señal extra (opt-in, ya NO estructural)

Con OpenAlex como backbone, refs y citantes **ya vienen en el corpus** (ADR 0007). El `Enricher`
queda opt-in para **resolver `references` a DOI** y el **segundo nivel de fetch** (poblar `cited_by_id`
≡ citantes compartidos) que habilita la **co-citación end-to-end**. Vive en el **núcleo sobre OpenAlex**
(ADR [0025](decisiones/0025-enricher-cocitacion-openalex.md)), **no** en `[s2]` (reservado para un
futuro `SemanticScholarEnricher`). **No se invoca por verbo propio** (#162): la pasada refs→DOI corre
automática en `chain` y la de co-citación en `build` (helper único `cli/_enrich.py::enrich_corpus`). El
ex verbo suelto `b2g enrich` se retiró en 0.12.0.

```python
@runtime_checkable
class Enricher(Protocol):
    """Config (API keys) INYECTADA, nunca embebida. Sin ramas muertas. Rate limit/reintentos
    sin perder papers. Idempotente. NO transiciona el CycleState (ortogonal al lazo, ADR 0025)."""
    def enrich(self, corpus: Corpus) -> Corpus: ...
```

| Implementación | Estado | Aporta |
|----------------|--------|--------|
| `OpenAlexEnricher` | **v1, opt-in** | `enrich(corpus)` hace **2 pasadas**. **refs→DOI:** resuelve los `references_id` únicos batcheando por OR (≤100, `select=id,doi`), rellena `references_doi` y registra un `EnricherRef` idempotente en el `Manifest`. **co-citación:** para las **semillas aceptadas** trae sus citantes vía `OpenAlexSource.fetch_citing_batch` (§2) y **mergea sus `openalex_id` en `cited_by_id`** (unión idempotente); **no** materializa citantes como filas (no crece el corpus). Constructor con **`max_citing_per_paper`** (tope por semilla). Frontera: el Source hace I/O + atribución; el Enricher **solo une**. |
| `SemanticScholarEnricher` | futuro | señal de citas adicional (reserva del `[s2]`, no estructural) |
| `CrossRefEnricher` / `ScopusEnricher` | futuro | No implementados. |

---

## 4. Costura `Store` / backend de persistencia (biblioteca viva)

La persistencia por defecto es el **`DuckDBBackend`** del `Corpus` (ADR
[0015](decisiones/0015-corpus-tabular-backend.md)): no un `Store` que persiste un `Corpus` Arrow
aparte, sino el **backend por defecto** del `Corpus` (mutaciones por SQL). El `Store` sigue siendo la
**costura/punto de extensión** para destinos externos opt-in (Zotero, Neo4j). El `CycleState` (ADR 0016)
vive en el backend persistente.

Desde el Corte 3a de ADR 0053 el `.duckdb` guarda **un carril por proveedor** y cada backend está atado
a uno (§4.0). El contrato `TabularBackend` (Protocol) y su firma completa viven en **§1.4** (`to_arrow`, `add_paper`,
`merge`, `apply_curation`, `filter_view`, `corpus_hash`, `__len__`, `__eq__`, y la tabla hermana
append-only `referenced_but_not_fetched` vía `add_referenced_refs`/`referenced_refs_count`/
`referenced_refs` y `discard_referenced_refs` (quita las que `chain --materialize` incorporó, ADR 0064),
fuera del `corpus_hash`; §1.4 + §5). El `Store` de abajo es la costura de
persistencia/intercambio **externa**, distinta del backend del `Corpus`.

```python
class Store(Protocol):
    """Costura de persistencia/intercambio externa. El respaldo por defecto del Corpus es el
    DuckDBBackend; esta costura cubre destinos opt-in (Zotero, Neo4j) y export (Parquet)."""
    def persist(self, corpus: Corpus) -> None:
        """Funde el corpus en la biblioteca viva (merge idempotente + log de procedencia)."""
    def load(self) -> Corpus:
        """Devuelve el corpus ACUMULADO (estado entre corridas)."""
```

| Implementación | Estado | Notas |
|----------------|--------|-------|
| `DuckDBBackend` | **v1, por defecto** | **Biblioteca viva** (ADR 0009/0015): backend del `Corpus`, stateful, acumula entre corridas, **mutación por SQL puro** (`INSERT … ON CONFLICT (id, provider) DO UPDATE` + merge D3 en SQL/UDF, dentro de un carril), log de procedencia/curación + `LoopState`, query SQL. Es **núcleo**, no extra. `:memory:` o archivo. (El `DuckDBStore` es su fachada de costura.) |
| `InMemoryBackend` | **v1** | Backend puro (tests + working set efímero). Sin I/O. No persiste. |
| `ParquetStore` | **futuro (no implementado)** | Formato de **export/intercambio** del snapshot. Hoy lo cubre `Corpus.snapshot()` (parquet + `manifest.json`); un `Store` de export dedicado solo se construye si hace falta (lección 5: no se publica vacío). |
| `ZoteroStore` | **futuro (V1.1, `[zotero]`)** | Sincroniza la biblioteca con una colección Zotero. Costura, no el corazón. |
| `Neo4jStore` | **futuro (post-V1, `[neo4j]`)** | Adaptador tabla→grafo para Cypher. Ya no es sustrato (ADR 0002). |

> **Concurrencia (ADR [0019](decisiones/0019-concurrencia-diferida.md)):** DuckDB es
> single-writer. V1 asume **1 archivo `.duckdb` = 1 escritor** (lecturas concurrentes OK). Si el
> archivo está bloqueado por otro escritor, `DuckDBBackend`/`DuckDBStore` lanzan `StoreLockedError`
> (subclase de `OSError`); el CLI (Hito 6) lo mapea al exit code `5`. Multi-escritor concurrente es
> post-v1.0.

### 4.0 Carriles por proveedor y esquema del store (ADR 0053 D2/D3, Cortes 3a y 4 — **BREAKING para stores**)

Un `.duckdb` guarda **varios carriles** (un carril = los registros de un proveedor) en la **misma**
tabla `corpus`; cada instancia de `DuckDBBackend`/`DuckDBStore` está **atada a un carril** y todo lo
que sale de ella (`load()`, `to_arrow()`, `query`) es de ese carril
(ADR [0053](decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md) D2.1).

- **PK `(id, provider)`.** `corpus.provider VARCHAR NOT NULL`, `PRIMARY KEY (id, provider)`; el upsert
  D3 es `ON CONFLICT (id, provider)`: un mismo `id` (DOI) puede tener un registro por proveedor y el
  merge D3 ocurre **solo dentro de un carril**.
- **Vista temporal `corpus_lane`** = `SELECT * FROM main.corpus WHERE provider = '<carril>'`, creada en
  cada conexión (el carril es un `Provider` validado; un valor desconocido → `ValueError` que lista
  los válidos). **Toda lectura** del backend (`to_arrow`, `filter_view`, `__len__`, `MAX(_seq)`) usa
  `corpus_lane`, y **`query(sql)` debe leer `FROM corpus_lane`, nunca `FROM corpus`** (que ve todos los
  carriles). Un test guardarraíl falla si aparece `FROM corpus` crudo fuera de `backends/`.
- **Escrituras selladas.** Toda escritura (`_upsert_table`, `add_paper`, `overwrite_corpus`) valida
  que cada fila traiga `provider = <carril>`: una fila de otro carril o sin `provider` →
  `ProviderMismatchError` (§1.2) **antes** de escribir.
- **`overwrite_corpus` (= `persist_replace`) es por carril:** `DELETE FROM corpus WHERE provider = ?` +
  INSERT; los otros carriles no se tocan (salvo la sincronización de curación de abajo).
- **`_seq` (ADR 0024) es por carril:** el orden de primera aparición se mide dentro del carril y
  `overwrite_corpus` reasigna `_seq` solo para el carril que reescribe.
- **Curación por `id`, sincronizada entre carriles (D2.2).** Al final de `_upsert_table`,
  `overwrite_corpus`, `add_paper` y `apply_curation`, el backend escribe en **todas** las filas de
  cada `id` tocado que exista en más de un carril el **estado efectivo**: gana la decisión humana más
  reciente por `decided_at` y desempata la prioridad `accepted` > `rejected` > `candidate` (la regla de
  `_merge_curation_status` extendida a N filas). Se hace en una sola sentencia `UPDATE` set-based; con
  un solo carril en el store cuesta un `SELECT … LIMIT 1`. El **evento** de curación
  (`ProvenanceEvent`) queda solo en el carril donde se decidió: las filas hermanas reciben el estado,
  no el evento. Invariante: ningún `id` tiene dos `curation_status` distintos en el store. Un paper
  aceptado en un carril **entra aceptado** en otro, y `curate filter` en un carril no rechaza lo que
  otro aceptó (ADR 0044). `is_seed` **sí** es por carril.
  **Por clase de equivalencia** (0.16.0, ADR
  [0055](decisiones/0055-equivalencias-papers-sin-doi-entre-carriles.md)): la
  sentencia particiona por `COALESCE(paper_equivalences.class_id, id)` y expande los ids tocados a sus
  clases, así que la curación también viaja entre ids distintos que §1.1 *Equivalencias* da por el
  mismo trabajo (papers sin DOI). `paper_equivalences` se recalcula al final de `_upsert_table`,
  `overwrite_corpus` y `add_paper`, **antes** de sincronizar; `apply_curation` solo sincroniza. Una
  equivalencia nueva no pisa decisiones humanas (una clase en conflicto no se forma).
- **Tablas hermanas por carril.** `referenced_but_not_fetched`, `filter_log` y `enricher_log` ganan
  la columna `provider` y se leen/escriben filtradas por carril (`persist_*(…, replace=True)` borra
  solo el carril). `equations` se filtra por **`engine = carril`** en `load_equations()`, así que
  `manifest.equations` y la regla "1 ecuación → `equation_hash`" (§1.6) son por carril.
  `external_ids` es por `engine` (= carril, §4.1). **`loop_state_log` queda por workspace** (la FSM es
  de la investigación, no del carril; ADR 0053 R6).
- **`ref_doi_cache(provider, ref_id, doi)`** (ADR [0058](decisiones/0058-cache-mapeo-parcial-refs-doi.md)):
  caché por carril del mapeo ref→DOI de las filas que la pasada refs→DOI de `chain` aún no completó
  (`doi` nulo = intentada, sin DOI). Derivada: se poda a filas incompletas, no viaja en el snapshot, no
  entra en el `corpus_hash` y no sube `schema_version`. `DuckDBBackend.load_ref_doi_cache()` /
  `replace_ref_doi_cache(mapping)`.
- **`paper_tags(id, tag, tagged_by, tagged_at, PRIMARY KEY (id, tag))`** (ADR
  [0069](decisiones/0069-curacion-rica-etiquetas-topicos-lote-snapshot.md) D1): etiquetas de curación
  **del paper** (sin columna `provider`). Lateral y aditiva (`CREATE TABLE IF NOT EXISTS`): no sube
  `schema_version`, no entra en el `corpus_hash`, un store con ella sigue legible por DuckDB 1.x y por
  bib2graph anteriores. **No es derivada:** viaja en el snapshot (`tags.parquet`). `DuckDBBackend.load_tags()`,
  `ids_with_tags(tags)`, `add_tags(ids, tags, *, by, tagged_at)`, `remove_tags(ids, tags)`,
  `set_tags(mapping, *, by, tagged_at)` (reemplazo por id), `import_tags(rows)`, `tags_table()`.
- **`store_meta(key VARCHAR PRIMARY KEY, value VARCHAR)`** guarda `schema_version` del **store**
  (distinta de `SCHEMA_VERSION` del corpus, §1.1). Ausente = `"1"`. Un store nuevo nace en `"5"`.

**Cadena de migraciones (one-shot, al abrir; ADR 0053 D2.4 y D3, ADR
[0054](decisiones/0054-normalizador-unico-doi-migracion-v4.md) D2, ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md)).** `_setup()` lee
`store_meta.schema_version` y, si es `"1"` a `"4"`, corre `_migrate(version)`: **una sola
transacción** que encadena los pasos que falten y sella `store_meta.schema_version = "5"` al final.
El paso v4→v5 corre **primero** (las migraciones anteriores leen y escriben `corpus` por los nombres
de `CORPUS_SCHEMA`, que ya incluye sus columnas).

| Versión al abrir | Pasos | Resultado |
|---|---|---|
| `"1"` (0.15.x, pre-#253) | aditivas históricas → v4→v5 → v1→v2 → v2→v3 → v3→v4 | `"5"` |
| `"2"` (Corte 3a) | v4→v5 → v2→v3 → v3→v4 | `"5"` |
| `"3"` (Corte 4) | v4→v5 → v3→v4 | `"5"` |
| `"4"` (0.16.0–0.17.x) | v4→v5 | `"5"` |
| `"5"` | nada (no-op) | `"5"` |
| `> "5"` | `StoreSchemaError` (exit 5) | sin tocar |

**Respaldo antes de migrar** (ADR [0078](decisiones/0078-respaldo-antes-de-migrar-el-store.md)).
Antes de abrir para escribir, el backend lee la versión con una conexión de solo lectura; si es `"1"` a
`"4"`, copia el archivo (y su `.wal`) a `<store>.schema-v<origen>.pre-v5.bak` junto al store (nunca
pisa uno existente: `….pre-v5.1.bak`, …) y expone la ruta en `DuckDBBackend.migration_backup`. Sin
espacio o con la copia fallida → `StoreSchemaError` (exit 5) y **no migra**. La apertura que migra
emite **un** aviso: versión de origen y destino, ruta del respaldo y que versiones anteriores de
bib2graph no abren el store migrado. Desde el CLI va a `warnings` del envelope con `--json` (no se
repite en stderr) y a stderr (`Aviso: …`) en modo humano; usado como biblioteca, a stderr. Vale para
cualquier comando, también `status`.

Si cualquier paso falla, `ROLLBACK`: el store queda en su versión **original**, también un v1 que
falla en un paso posterior, y la próxima apertura reintenta. Las UDF de `_register_udfs()` se registran
antes de migrar, porque la sincronización de curación las usa.

**Paso v1 → v2 (ADR 0053 D2.4).** Si el store tiene tabla `corpus` y no tiene
`store_meta.schema_version`, `_setup()` corre primero las migraciones aditivas históricas sobre la
tabla vieja (fuera de la transacción). Después, dentro de `_migrate`, reconstruye `corpus`
(`CREATE corpus_v2` con la DDL nueva → `INSERT … SELECT` de todas las filas con
`provider = <carril legacy>` y el `_seq` intacto → `DROP corpus` → `RENAME`) y reconstruye igual las
tres tablas hermanas con `provider NOT NULL` (esquema idéntico a un store nuevo).

**Paso v2 → v3 (ADR 0053 D3, Corte 4, #254).** Recalcula **solo** los ids `tt:` con la clave vigente
(§1.1). Los `doi:`/`src:` no se tocan. Mantiene el prefijo y **no** re-ancla a `doi:`/`src:` aunque la
fila haya ganado DOI o `source_id` después. Los títulos que caen en el fallback de clave vacía (solo
puntuación) conservan su id. El id nuevo se calcula con el título **actual** de la fila.

- **Mapa en un paso Arrow, el resto set-based (#336).** Se leen las filas `tt:`
  (`id, provider, title, year`), se calcula `(old_id, provider) → new_id` y se registra como tabla
  temporal. `corpus` se reconstruye (`corpus_v3`, porque DuckDB no actualiza la PK en el lugar) con
  tres `INSERT … SELECT`: filas intactas, filas remapeadas sin colisión (solo cambia el `id`) y filas
  fusionadas. Solo los grupos que colisionan pasan por Python. Sin filas `tt:`, o sin ids que cambien
  ni colisionen, el paso no hace nada.
- **Colisiones dentro de un carril.** Las filas que caen en el mismo `(new_id, provider)` se fusionan
  con `_merge_rows` (D3 de ADR 0013) en orden de `_seq`, y la fila fusionada conserva el **menor
  `_seq`**. Es el efecto buscado: `Café` y `Cafe` del mismo año son el mismo paper. **Entre carriles
  no se fusiona nada:** el mismo `tt:` en dos carriles da dos registros, como cualquier otro `id`.
- **`external_ids.paper_id` se remapea.** Es la única tabla hermana que referencia un `paper_id` (las
  demás usan `ref_id` de proveedor o no referencian papers). Se reconstruye con la PK
  `(paper_id, engine)`. Si dos filas fusionadas tenían una entrada del mismo `engine`, queda el
  **menor valor de `id` externo** (`MIN(id)`, determinista; ver `registro-ia.md` 256.12).
- **Curación.** Al final se re-sincroniza la curación entre carriles (D2.2) para los ids nuevos.

**Paso v3 → v4 (0.16.0, ADR [0054](decisiones/0054-normalizador-unico-doi-migracion-v4.md) D2, #353).**
DOI canónico único.

- **Columna `doi`:** `normalize_doi(doi)` en **todas** las filas. Las filas `src:`/`tt:` con DOI no se
  re-anclan a `doi:`.
- **Ids `doi:`:** se recalculan con `_compute_id` sobre el DOI canónico. Si el DOI era basura
  (`normalize_doi` → `None`), el id cae a `src:`/`tt:`: es el único cambio de prefijo del paso.
- **Colisiones dentro de un carril** (mismo DOI escrito de dos formas), `_merge_collision_group`
  (ADR [0059](decisiones/0059-snapshot-de-workspace-estado-y-fusion-v4.md) D3): una fila **ancla**
  aporta los escalares y el `curation_status`, así título y estado salen de la misma fila. Ancla = la
  decisión humana más reciente por `decided_at` (con decisión le gana a sin decisión); empate →
  `accepted > rejected > candidate`; empate → menor `_seq`. Los nulos del ancla se completan con el
  primer no nulo de las otras filas en orden de `_seq`; listas = unión ordenada (`references_doi`
  alineado a `references_id`, ADR [0062](decisiones/0062-merge-references-par-alineado.md)); **`is_seed` = OR**;
  menor `_seq`. La `provenance` es la unión de eventos únicos **ordenada por instante**
  (`decided_at` o `fetched_at`; los eventos sin instante van primero), así que la decisión que no
  ganó queda en el log. Entre carriles no se fusiona nada.
- **`external_ids.paper_id`** se remapea como en v2→v3 (`MIN(id)` ante colisión del mismo `engine`) y
  la curación se re-sincroniza entre carriles (D2.2) para los ids nuevos.
- **Reporte:** `store_meta.migration_v4 = {migrated_at, ids_changed, rows_merged, curation_conflicts}`.
  `curation_conflicts` son los ids donde se juntaron decisiones humanas con estados distintos;
  `b2g status` los avisa (hasta 10) mientras no tengan una decisión humana posterior a `migrated_at`.

**Paso v4 → v5 (0.18.0, ADR [0072](decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md), #453).** `ALTER TABLE corpus ADD COLUMN IF NOT EXISTS` de
`work_type VARCHAR` y `cited_by_count BIGINT` (nullable, sin default): no reescribe la tabla ni toca
ids, `_seq`, curación o tablas hermanas (cuesta lo mismo con 100 que con 16 000 papers). Las columnas
quedan al final de la tabla, y por eso la DDL de un store nuevo también las pone **después de
`_seq`**: migrado y nuevo tienen el mismo orden físico. Quedan en nulo hasta que una ingesta o
`b2g hydrate --missing type,cited_by_count` las traiga. **No invalida la huella `ingest_fixpoint`**
(ADR 0071: la huella no cubre estas columnas y la pipeline no las reescribe) ni cambia el
`corpus_hash` (§1.1). El archivo sigue en el formato de storage que tenía (ADR 0061): un store de
DuckDB 1.x migrado por DuckDB 2 sigue abriendo en 1.x.

**Propiedades comunes de la cadena:**

- **Carril legacy (solo paso v1→v2) = `workspace.json.source` vigente al migrar** (default `openalex`), no `openalex`
  fijo: un workspace creado con `source: s2` queda etiquetado `s2`. El backend no conoce el workspace:
  lo recibe como `legacy_provider` al abrirse. `b2g init .` sobre un `.duckdb` legacy lo migra con el
  `--source` del `init`. Los registros de BibTeX se etiquetan con el carril legacy, como el resto.
- **La segunda apertura es no-op** (ve `schema_version = "5"`).
- **Sin downgrade:** un bib2graph anterior no puede escribir un store migrado. Uno pre-#253 no
  encuentra la restricción única de su `ON CONFLICT (id)`. Uno que entiende hasta `"2"`, `"3"` o `"4"` ve
  una versión mayor y lanza `StoreSchemaError`. Para volver a una versión anterior se usa el respaldo
  `<store>.schema-v<origen>.pre-v5.bak` (ADR 0078), renombrado al nombre del store; `b2g snapshot
  create` antes de actualizar (ADR 0017) sigue siendo la forma recomendada de guardar el estado.
- **Versión futura:** un store con `schema_version` mayor que la que entiende esta bib2graph →
  `StoreSchemaError` (`backends.duckdb`, subclase de `OSError`, como `StoreLockedError`) → el CLI lo
  mapea a **exit 5**. El mensaje pide actualizar bib2graph. Lo mismo para un **archivo de un DuckDB
  más nuevo** (ADR [0061](decisiones/0061-compatibilidad-duckdb-1x-2x.md) D4): los puntos de apertura
  del CLI y de `service/` pasan el `StoreSchemaError` tal cual. Queda un solo mensaje, sin la frase de
  bloqueo, con la receta para volver al formato 1.x (`ATTACH … (STORAGE_VERSION 'v1.0.0')` +
  `COPY FROM DATABASE`; ADR 0075 D3).
- **`corpus_hash`.** El paso v1→v2 lo cambia en todo corpus (la columna `provider` es contenido). El
  paso v2→v3 lo cambia solo en carriles con ids `tt:`. **Re-sellado** (ADR
  [0075](decisiones/0075-compatibilidad-con-stores-reales.md) D4, #456): `_migrate` guarda en
  `store_meta.migration_networks_reseal` los pares `[hash_antes, hash_después]` por carril y scope
  (`all`, `active`) de los carriles cuyo conjunto de ids no cambió. El "antes" se calcula sobre la tabla
  cruda, previa al rename `openalex_id → source_id`, y el "después" con el cast de `to_arrow()`.
  `networks_cache_staleness` (y con ella `status`, `read` y `export`) re-sella `networks/.corpus_hash`
  con el hash vivo si el sellado es `hash_antes` y el vivo es `hash_después`
  (`DuckDBBackend.migration_reseal_pair(lane, scope) -> tuple[str, str] | None`). Queda *stale*, y se
  resuelve con `b2g build`, si la cache ya estaba desactualizada antes de migrar, si el corpus cambió
  después, si la migración renombró o fusionó ids, si se selló con `--tag` o si el scope sellado es
  `accepted`/`seeds_only`. El paso v4→v5 no lo cambia.

> **Superficie CLI de los carriles (Corte 3b de #253).** El estado transitorio entre 3a y 3b terminó:
> el **guard R1 se retiró** y todos los comandos que leen o escriben el corpus eligen carril con
> `--source` (§Convenciones CLI · `--source` · Carriles); `snapshot restore` restaura en el carril del
> parquet (§`snapshot`); `build` sella `networks/.provider`, `status` suma `data.providers` y el Arrow
> lleva la metadata `provider` (§1.6). Los ejemplos de `examples/` siguen en parquet v1 y se leen por
> compat (`read_corpus_parquet`, §1.2).

### 4.1 `DuckDBStore` — fachada de costura + extensiones del backend

`DuckDBStore(path, provider=DEFAULT_PROVIDER, legacy_provider=DEFAULT_PROVIDER)` (en
`bib2graph.stores.duckdb`, re-exportado perezosamente como `bib2graph.DuckDBStore`) implementa el
Protocol `Store` (`persist`/`load`) delegando en un `DuckDBBackend` **atado al carril `provider`**
sobre el archivo (§4.0). `load()` devuelve un `Corpus` de ese carril respaldado por ese backend (las
mutaciones subsiguientes tocan el archivo en disco).

```python
class DuckDBStore:
    def __init__(self, path: str | Path,
                 provider: Provider | str = DEFAULT_PROVIDER,          # carril sobre el que opera
                 legacy_provider: Provider | str = DEFAULT_PROVIDER,   # carril de un store v1 al migrar
                 ) -> None: ...  # abre/crea/migra el .duckdb (v1/v2 → v3, §4.0); StoreLockedError
                                 # si bloqueado, StoreSchemaError si es de una versión futura (ambos → exit 5)
    @property
    def provider(self) -> Provider: ...                   # carril del store
    def persist(self, corpus: Corpus) -> None: ...       # merge idempotente por (id, provider) (upsert-concat D3) en el carril
    def persist_replace(self, corpus: Corpus) -> None: ...# DELETE+INSERT del CARRIL: el carril en disco queda
                                                          # EXACTAMENTE el corpus dado; no toca otros carriles ni
                                                          # las tablas hermanas (loop_state_log, referenced_but_not_fetched)
    def ingest(self, corpus: Corpus) -> bool: ...        # ADR 0071: mismo estado final que
                                                          # persist_replace(normalize_and_dedup(load().merge(corpus)))
                                                          # sin reescribir el carril (merge D3 en SQL, normaliza el lote,
                                                          # dedup incremental, reescribe solo las filas que cambian,
                                                          # conserva _seq). True = incremental; False = el carril no era
                                                          # punto fijo (huella ≠ store_meta["ingest_fixpoint:<carril>"])
                                                          # y se procesó entero. Atómico. Lo usan las 4 formas de `seed`
    def transaction(self) -> AbstractContextManager[None]: ...
                                                          # ADR 0071: transacción reentrante del store (ROLLBACK de todo)
    def load(self) -> Corpus: ...                         # corpus acumulado del carril, respaldado por el DuckDBBackend
    def register_external_ids(self, corpus: Corpus,
                              engine: Provider | None = None) -> int: ...
                                                          # engine = carril; otro engine → ProviderMismatchError (§1.1)
    @property
    def backend(self) -> "DuckDBBackend": ...            # acceso al backend para las extensiones de abajo

# backends/duckdb.py
class DuckDBBackend:
    def __init__(self, table: pa.Table | None = None, *, path: str | Path | None = None,
                 provider: Provider | str = DEFAULT_PROVIDER,
                 legacy_provider: Provider | str = DEFAULT_PROVIDER) -> None: ...
    @property
    def provider(self) -> Provider: ...                   # _clone() conserva provider/legacy_provider
    def lane_counts(self) -> dict[str, int]: ...          # Corte 3b: {carril: n_papers} de TODO el store
                                                          # (GROUP BY provider, ordenado; {} si vacío). Único
                                                          # método que no lee corpus_lane; lo usa `status`.
```

**Firmas que ganaron `provider`** (Corte 3a, y `legacy_provider` en el 3b; todas con default
`DEFAULT_PROVIDER` = `openalex`, así las llamadas existentes siguen funcionando sobre el carril
`openalex`; el CLI pasa el carril resuelto por `--source` > `workspace.json.source`). Además, el Corte
3b agregó `Workspace.read_networks_provider()` (carril sellado en `networks/.provider`; sin sello →
`ws.provider`; valor desconocido → `ValueError`) y la función de módulo
`workspace.read_sealed_provider(networks_dir) -> Provider | None`:

| Función | Firma |
|---|---|
| `service.store.open_store` | `open_store(path, provider=…, legacy_provider=…)` |
| `cli._store.open_store_readonly` | `open_store_readonly(path, provider=…, legacy_provider=…)` |
| `sources.bibtex.BibtexSource` | `BibtexSource(provider=…)` — carril en el que se ingesta el `.bib` |
| `service.snapshot.run_snapshot` | `run_snapshot(store_path, *, out_dir=None, provider=…, legacy_provider=None, snapshots_dir=None, label=None, created_at=None)` — fotografía un carril (o todos con `provider=None`); carpeta según ADR 0069 D5 |
| `service.snapshot.run_restore` | `run_restore(store_path, corpus_path, *, decided_at=None, provider=…)` — restaura en el carril **del parquet**; `provider` (= `workspace.json.source`) solo es el carril legacy ante una migración v1→v2 y el carril de un parquet vacío. Devuelve además `provider` (token del carril restaurado) |
| `service.resolve.resolve_dois` | `resolve_dois(store_path, *, email=None, transport=None, provider=…)` |
| `service.curate.*` | `run_curate_dump`, `run_curate_from_csv` (+ `progress=None`), `filter_corpus`, `accept_papers`, `reject_papers`, `tag_papers` (ADR 0069), `curate_paper`: kwargs `provider=…`, `legacy_provider=None`; los de selector suman `exclude_type=None` |
| `cli.commands.status.run_status` | `run_status(store_path, provider=…, legacy_provider=None)` — devuelve además `providers` |
| `cli.commands.validate.run_validate` | `run_validate(store_path, provider=…, legacy_provider=None)` |
| `cli.commands.export.run_export` | `run_export(…, provider=…, legacy_provider=None)` |
| `service.reads.*` | `get_workspace`, `list_rounds`, `get_paper`, `get_scent`, `get_network`, `compare_rounds`, `list_papers`, `corpus_stats`, `get_top`, `resolve_doi`, `resolve_url`: `provider=None` opcional (Corte 3b) |

**`provider` vs `legacy_provider`** (Corte 3b). `provider` es el carril sobre el que se opera;
`legacy_provider` es el carril con el que se etiqueta un store v1 si abrirlo dispara la migración
(§4.0). `None` = `provider`. El CLI pasa siempre `legacy_provider = workspace.json.source`, para que
una lectura con `--source s2` no re-etiquete como `s2` un store legacy entero. En `service/reads.py`
`provider=None` es el carril de `ws.provider`, y el carril legacy es siempre `ws.provider`.

> **`persist_replace` vs `persist` (#88, ADR [0031](decisiones/0031-preprocesamiento-automatico-en-ingesta.md)).**
> **`seed` (todas sus formas) persiste con `ingest`** desde ADR
> [0071](decisiones/0071-ingesta-incremental-de-seed.md): mismo resultado, sin reescribir el carril.
> El resto de la **ingesta automática** (`chain`/`restore`) y la pasada **`build
> --thesaurus`** (#164) persisten
> con **`persist_replace`** (→ `DuckDBBackend.overwrite_corpus`, DELETE+INSERT reasignando `_seq`
> desde 0, ADR 0024), porque ya tienen el corpus **completo, normalizado y deduplicado** en memoria y
> el upsert-concat D3 (`persist`) **reintroduciría** las variantes que el dedup cross-biblioteca acaba
> de colapsar. **`persist`/upsert queda intacto** para el resto de los llamadores (caso "mismo paper
> desde dos fuentes", D3). Ambos preservan las tablas hermanas. Desde el Corte 3a ambos operan **solo
> sobre el carril** del store: "cross-biblioteca" significa "en todo el carril" (§4.0, ADR 0031 nota).

**Procedencia del `Manifest` persistida entre cargas.** Los bloques de procedencia del `Manifest`
(§1.3) que no son contenido del corpus se guardan en **tablas hermanas** del `.duckdb` y `DuckDBStore.load()`
los **reconstruye** al rehidratar, para que sobrevivan a un ciclo persist/load:

- **`manifest.filters`** ⇄ tabla **`filter_log`** — vía `DuckDBBackend.persist_filter_steps()` /
  `load_filter_steps()` (#126).
- **`manifest.enrichers`** ⇄ tabla **`enricher_log`** — vía `DuckDBBackend.persist_enricher_refs()` /
  `load_enricher_refs()` (#141), **mismo patrón** que `filters`: la pasada de enriquecimiento
  (`chain` refs→DOI, `build` co-citación) sella sus `EnricherRef` y `load()` los recompone, así el
  snapshot reporta qué enriquecimiento se aplicó sin re-correrlo.
- **`manifest.equations`** ⇄ tabla **`equations`** (§1.5) — vía `DuckDBBackend.persist_equation()` /
  `load_equations()` (QA 0.14.0 #1, ADR 0050 D1), **mismo patrón**: `seed --equation`/`--spec` sella
  la fila y **`load()` reconstruye `manifest.equations`** al rehidratar. Así el `manifest.json` del
  snapshot **refleja fielmente la tabla lateral `equations`** (D1 completo): antes era un bug —la
  tabla se poblaba pero `load()` no la leía de vuelta, y un `snapshot create` posterior sellaba
  `equations: []` pese a haber ecuaciones registradas, perdiendo la procedencia—. `load_equations()`
  nunca lanza por tabla ausente (stores pre-D1 devuelven `[]`, retrocompat sin excepciones).

**Extensiones del `DuckDBBackend`, FUERA del Protocol `Store`/`TabularBackend`** (se acceden vía
`store.backend.…`): son específicas de DuckDB y no parte del contrato genérico:

```python
class DuckDBBackend:
    # ... cumple TabularBackend (§1.4) ...
    def loop_state(self) -> "CycleState | None": ...     # estado actual del ciclo (None si no hubo transiciones)
    def loop_round(self) -> int: ...                     # contador de ronda (0 sin estado; 1 primera; 2+ re-sembrados)
    def set_loop_state(self, state: "CycleState", *, cycle_round: int | None = None) -> None: ...
                                                         # registra una transición + ronda (log append-only, permisiva)
    def query(self, sql: str) -> pa.Table: ...           # consulta SQL de SOLO lectura; leer `FROM corpus_lane` (§4.0)
```

**El ciclo es un concepto de dominio puro** (`bib2graph.cycle`); el backend **solo lo persiste**:

```python
# bib2graph/cycle.py — dominio puro, sin DuckDB (ADR 0016 enmendado, R3)
class CycleState(StrEnum):
    SEEDED = "SEEDED"; FORAGED = "FORAGED"; FILTERED = "FILTERED"; BUILT = "BUILT"; MONITORED = "MONITORED"

def apply_transition(state: CycleState | None, action: str, round: int) -> tuple[CycleState, int]: ...
    # reseed → (SEEDED, round+1); seed/chain/filter/build/monitor → estado de cadena, misma ronda
def available_transitions(state: CycleState | None) -> list[str]: ...   # transiciones de ciclo desde el estado
CURATION_ACTIONS: list[str] = ["accept", "reject"]                      # transversal: siempre disponible, no transiciona
```

El estado + la **ronda** se persisten en `loop_state_log` (append-only; estado actual = última fila;
columna `round`); las transiciones son **permisivas** (ADR 0016: no se bloquea ningún salto). `reseed`
es de **primera clase** (loop-back a `SEEDED` + ronda++, acumula sobre lo curado); `seed.py` lo cablea
cuando hay estado previo. **Fuente única de verdad:** `chain`/`filter`/`build` derivan su destino de
`apply_transition`, no de un literal. **`MONITORED`** es **alcanzable** vía **`b2g chain --since`**
(#158, forrajeo incremental; el ex verbo `b2g monitor` se retiró en 0.12.0), que dispara
`apply_transition(state, "monitor", round)` (paso 8 del ciclo).
El comando `b2g status` consume `loop_state()`/`loop_round()`/`available_transitions()` y expone
`curation_available`/`round` (ver §convenciones CLI).

> **Carga perezosa (PEP 562):** `DuckDBBackend` y `DuckDBStore` se exponen vía `__getattr__` en
> `bib2graph/__init__.py`, de modo que **`import bib2graph` NO importa `duckdb`** (el núcleo
> permanece puro y testeable sin DuckDB). Solo `bib2graph.DuckDBBackend` / `bib2graph.DuckDBStore`
> cargan el módulo bajo demanda. `CycleState` y `StoreLockedError` se
> importan desde `bib2graph.backends.duckdb` (o `bib2graph.stores.duckdb`); `bib2graph.cycle`
> (`CycleState`/`apply_transition`/`available_transitions`/`CURATION_ACTIONS`) es **núcleo puro**, sin
> DuckDB.

---

## 5. Núcleo — Forrajeo / chaining (asistencia algorítmica, SIN IA)

El *information scent* es **estructura bibliométrica de cita con el corpus** (ADR
[0020](decisiones/0020-metodo-forrajeo-scent-filtros-reject.md)). Es una **función pura** sobre el
primitivo `collect_item_to_papers` (índice `{ref → corpus-papers que lo citan}`):

- **Backward** (puro, local): scent = **fuerza de co-citación con el corpus** = nº de corpus-papers
  que listan al candidato en `references_id`. No toca la red (las refs ya vienen en el corpus).
- **Forward** (requiere red): scent = **fuerza de citación directa al corpus**
  (`forward_score(Y) = |{ref ∈ Y.references_id : ref ∈ corpus_ids}|`, emite con `direct > 0`) — señal
  primaria robusta. Exige traer los citantes vía `source.fetch_citing(...)`.
- **Centralidad** del candidato: **diferida** (viz).

El ranking es descendente por scent con **desempate por `id` ascendente** (estable ante cualquier
`PYTHONHASHSEED`).

```python
Direction = Literal["backward", "forward", "both"]   # bib2graph.foraging.Direction

class Forager:
    """Orquesta el chaining sobre un Source, rankeando candidatos por *information scent*
    bibliométrico (co-citación backward / citación directa forward, ADR 0008/0020/0022).
    El scent consume el primitivo de proyectores. Solo el Forager toca la red; el núcleo
    de scent es puro."""
    def __init__(self, source: Source, *, depth: int = 1, max_candidates: int | None = None,
                 max_citing_per_paper: int | None = 50, origin_ids: set[str] | None = None,
                 call_budget: "CallBudget | None" = None,
                 skip_seed_ids: set[str] | None = None) -> None:
        """depth=1 por defecto; depth>1 lanza NotImplementedError (futuro).
        max_candidates = tope configurable del ranking (None = sin límite).
        max_citing_per_paper = tope de citantes POR SEMILLA en el forward batcheado (default 50;
        acota el fetch vía fetch_citing_batch; CLI `--max-citing`; #21).
        origin_ids (#309, CLI `chain --ids`/`--top`/`--scope`): si NO es None, acota los papers-origen
        del forrajeo a las filas cuyo `id` o `source_id` está en el set (matchea ambos). None (default)
        = todas las semillas (comportamiento previo, sin cambios).
        call_budget (#309, CLI `chain --budget N`): `CallBudget` compartido por referencia con el
        `source` para topar las llamadas HTTP del forward; al agotarse, el chaining PARA limpio (sin
        reintentar) y `RankedCandidates.budget_stopped` queda True con lo materializado hasta ese punto.
        None = sin tope.
        skip_seed_ids (ADR 0076, CLI: cursor `forward_resume` de `chain`): semillas cuyo forward ya se
        completó en una corrida cortada por el tope; se saltan y se cuentan en `forward_skipped`.
        None = ninguna."""

    def preview(self, corpus: Corpus, *, direction: Direction = "both") -> "GrowthPreview":
        """'Esta expansión sumaría ~N papers' SIN traerlos. Opera SOLO localmente, SIN red.
        Backward: estimación EXACTA local desde references_id. Forward: NO estimable sin red
        (cited_by_id está vacío tras el seed) → estima el nº de SEMILLAS a forrajear (is_seed,
        SIN filtrar curation_status) con by_direction['forward']=0 y forward_requires_fetch=True;
        el conteo de citantes reales solo llega con chain(). NO muta el corpus."""

    def chain(self, corpus: Corpus, *, direction: Direction = "both",
              since: date | None = None) -> "RankedCandidates":
        """Computa candidatos (curation_status='candidate', is_seed=False) rankeados por scent.
        Devuelve SOLO los candidatos nuevos (no mergeados): el humano hace
        corpus.merge(ranked.corpus). NO muta el corpus de entrada. Sella Manifest.chaining.
        `since` (#158, forrajeo incremental): propaga a fetch_citing_batch(since=) →
        from_publication_date en OpenAlex; solo afecta el tramo forward. Lo usa `b2g chain --since`
        (transición a MONITORED)."""

class GrowthPreview(BaseModel):
    estimated_new: int             # total estimable localmente (forward=0 si requiere fetch)
    by_direction: dict[str, int]   # {'backward': N, 'forward': 0 si requiere fetch}
    direction: Direction
    forward_requires_fetch: bool = False   # True si se pidió forward/both → forward desconocido sin red

class RankedCandidates(BaseModel):
    corpus: Corpus                     # SOLO los candidatos nuevos (no mergeado con el corpus semilla).
                                       # Forward (#78): materializa filas con metadata REAL (título/año/
                                       # autores), NO placeholders — vía fetch_citing_batch_with_works.
                                       # Backward (#54): NO materializa filas — observa, ver observed_refs.
    ranking: list[tuple[str, float]]   # (id, information_scent), desc scent / asc id
    observed_refs: list[str] = []      # #54: IDs observados por el backward SIN
                                       # materializarlos en .corpus (orden de ranking, respeta
                                       # max_candidates). El backward observa; el forward materializa.
                                       # b2g chain los persiste en `referenced_but_not_fetched` (§4),
                                       # fuera del corpus_hash. Materializar = diferido a #71.
    budget_used: int = 0               # #309: llamadas HTTP realizadas cuando `chain --budget N` está
                                       # activo. 0 si no se pasó call_budget al Forager.
    budget_stopped: bool = False       # #309: True si el chaining se detuvo temprano por agotar el
                                       # call_budget (parada limpia, sin reintentar) → resultado PARCIAL
                                       # pero consistente. b2g chain avisa y sugiere re-correr acotado.
    forward_done_ids: list[str] = []    # ADR 0076: source_id de semillas con el forward completo
    forward_pending_ids: list[str] = [] # ADR 0076: semillas sin pedir o cortadas por el tope
    forward_skipped: int = 0           # ADR 0076: salteadas por el cursor (Forager(skip_seed_ids=…))

class CallBudget:                      # bib2graph.foraging.CallBudget (#309, CLI `chain --budget N`)
    """Tope mutable de llamadas HTTP a OpenAlex, COMPARTIDO POR REFERENCIA entre Forager y
    OpenAlexSource (mismo objeto, sin acoplarlos por herencia). Guardarraíl anti-footgun: al llegar al
    tope, quien consulta `exhausted` DEBE parar limpio, SIN reintentar —ni el retry/backoff ante 429/5xx
    ni una página más de paginación por cursor. `limit=None` → sin tope (default)."""
    limit: int | None                  # tope de llamadas (None = sin tope)
    used: int                          # llamadas realizadas hasta el momento
    @property
    def exhausted(self) -> bool: ...    # True si used >= limit (limit no-None)
    def record_call(self) -> None: ...  # incrementa `used`
    stopped: bool                      # ADR 0076: un fetch dejó páginas sin pedir por el tope
    def mark_stopped(self) -> None: ... # lo marca la source al cortar

# RETIRADO (ADR 0022): `explain_candidate` y el extra `[llm]` se ELIMINAN del producto.
# El producto no usa IA generativa. El "porqué" de un candidato lo explica la ESTRUCTURA
# VISIBLE (con qué del corpus se acopla/co-cita), no un LLM. Ver ROADMAP Hito R4.
```

**Notas de contrato** (ADR [0020](decisiones/0020-metodo-forrajeo-scent-filtros-reject.md)):

- **Forward chaining requiere `source.fetch_citing_batch(ids, *, max_per_paper)`** (§2, capacidad de
  `OpenAlexSource`, **no** del Protocol `Source` — una source de solo-mínimo no habilita forward). El
  comando `chain` hace un **pre-check `hasattr`** y lanza `DependencyError` (exit 3) si el source no lo
  soporta (un `AttributeError` genuino no se disfraza de "source sin forward").
- **Forward batcheado + cap por semilla:** `fetch_citing_batch` batchea por OR (≤50) con presupuesto por
  semilla (`max_citing_per_paper`, default 50 — CLI `--max-citing`), sin N+1. El **alcance del forward es
  `is_seed=True`** (todas las semillas, **sin** filtrar `curation_status`): el chaining precede a la
  curación. La restricción a `accepted` es del **Enricher** (co-citación, §3), no del Forager.
- **Backward observa sin contaminar:** no crea filas-fantasma en el corpus; los IDs observados salen por
  **`RankedCandidates.observed_refs`** y `b2g chain` los persiste en la tabla hermana
  **`referenced_but_not_fetched`** (§4), **fuera del `corpus_hash`**. **Forward sí materializa** filas con
  metadata real (vía `fetch_citing_batch_with_works`, §2; cero red extra). Asimetría deliberada.
- **`preview` y `chain` no mutan** el corpus de entrada (semántica de valor). `fetch_citing` (singular,
  con retry/backoff ante 429/5xx) sigue disponible; el forward lo consume vía la variante batcheada.
- **Forrajeo acotado y presupuestado (#309):** `origin_ids` (unidad escopada, CLI
  `chain --ids`/`--top`/`--scope`) y `call_budget` (`CallBudget`, CLI `chain --budget N`) son
  **aditivos**: sin ellos, el `Forager` se comporta como antes (todas las semillas, sin tope). Al agotar
  el `call_budget` el chaining **para limpio sin reintentar** y expone lo parcial vía
  `RankedCandidates.budget_used`/`budget_stopped`. Ver §CLI `chain` para los defaults y la
  [Discussion #310](https://github.com/complexluise/bib2graph/discussions/310) (flip a default acotado).

---

## 6. Núcleo — `Preprocessor` + filtros PRISMA

```python
class Preprocessor:
    """Determinístico e idempotente. La parte fuzzy vive en §11 (ahora núcleo, no extra). Registra un
    PreprocRef en el Manifest por cada operación aplicada. `applied_at` se inyecta desde la frontera
    (R2): un único datetime.now(UTC) por invocación, igual que `decided_at` en curación."""
    def normalize(self, corpus: Corpus, *, applied_at: datetime | None = None) -> Corpus:
        """Normalización CONSERVADORA (decisión b=A): authors_id (lowercase + quitar acentos +
        colapso de espacios) y language (subtag ISO 639-1 primario); además repara a UTF-8 válido
        los textos libres (title/abstract/source/publisher y listas *_raw): mojibake cp1252 en el
        rango C1 y sustitutos sueltos (ADR 0063). SIN fuzzy (eso es el dedup,
        §11), SIN columna de periodización. Idempotente. NO muta el corpus de entrada. Corre
        AUTOMÁTICAMENTE en la ingesta (helper `normalize_and_dedup`, ADR 0031)."""
    def apply_thesaurus(self, corpus: Corpus, thesaurus: dict | Path, *,
                        applied_at: datetime | None = None) -> Corpus:
        """Lee keywords_raw y SOBRESCRIBE keywords_id con los conceptos canónicos del thesaurus
        multilingüe CURADO (en/es/pt), dict canónico→aliases en JSON o Path a ese JSON.
        Determinista e idempotente (ADR 0011). SIN fallback semántico/LLM (ADR 0011 enmendado /
        0022): lo que no matchea queda fuera, sin inventar conceptos con un modelo. Paso EXPLÍCITO
        (flag `b2g build --thesaurus`, #164), NO automático: requiere el mapeo del usuario (ADR 0031)."""
```

**Filtros de inclusión/exclusión** (funciones puras, flujo PRISMA; ADR
[0020](decisiones/0020-metodo-forrajeo-scent-filtros-reject.md)):

```python
class FilterCriterion(BaseModel):
    field: Literal["year", "type", "language", "min_citations"]
    op: Literal["gte", "lte", "in", "not_in", "eq"]
    value: int | str | list[str]
    # year: gte/lte · type: in/not_in (sobre research_areas) · language: eq/in/not_in
    # min_citations: gte (sobre len(cited_by_id))

def apply_filter(corpus: Corpus, criterion: FilterCriterion) -> tuple[Corpus, FilterStep]: ...
def apply_filters(corpus: Corpus, criteria: list[FilterCriterion]) -> tuple[Corpus, list[FilterStep]]:
    """Encadena los criterios en orden y SELLA Manifest.filters con todos los pasos
    (reemplaza: una corrida = una secuencia PRISMA). Devuelve (corpus_final, [FilterStep, ...])."""
```

**Notas de contrato** (ADR [0020](decisiones/0020-metodo-forrajeo-scent-filtros-reject.md)):

- **Los filtros MARCAN `rejected`, NO borran:** un paper excluido queda en la tabla con
  `curation_status='rejected'` vía `corpus.reject(...)` (con el criterio en `provenance`), nunca se
  borra. La exclusión es curación **reversible y auditable** (biblioteca viva, ADR 0009/0013).
- **La inclusión manual gana — el filtro OMITE `accepted`** (ADR
  [0044](decisiones/0044-precedencia-inclusion-manual-en-curate.md)): un paper `accepted` a mano queda
  **intacto** aunque no cumpla el criterio; el filtro **nunca** lo mueve `accepted`→`rejected` (lo
  excluye del conjunto a rechazar, igual que ya excluye a los `rejected`). Solo actúa sobre **no-aceptados**
  (`candidate` y demás). Precisa el scope de 0020 §C, sin revertirlo. Un `accepted` sale del corpus solo
  por decisión humana explícita (`curate reject --ids ...`).
- **Conteo PRISMA por paso:** cada `FilterStep` lleva `count_before`/`count_after` sobre los papers
  **no-rejected** (candidate + accepted). Los `accepted` **nunca abandonan** ese conjunto por efecto de
  un filtro (ADR 0044).
- **`keywords_id` es post-thesaurus:** los proyectores de co-ocurrencia de keywords (§7) deben correr
  **después** de `apply_thesaurus`.
- **Campo/operador desconocido LANZA** `ValueError` accionable (lista los válidos); no es no-op
  silencioso (endurece el flujo PRISMA, sin exclusiones perdidas).
- **Símbolos públicos** (`from bib2graph import ...`): `Forager`, `GrowthPreview`, `RankedCandidates`,
  `Preprocessor`, `FilterCriterion`, `apply_filters`. `apply_filter` (singular) desde
  `bib2graph.filters`. **`CallBudget`** (#309) se exporta desde **`bib2graph.foraging`** (junto a
  `Forager`/`RankedCandidates`/`GrowthPreview`), no del top-level.

---

## 7. Núcleo — `Projector` (funciones puras)

```python
class Projector(Protocol):
    def project(self, table: pa.Table, *, min_weight: int = 1,
                scope: Literal["full", "seeds_only"] = "full") -> nx.Graph: ...
```

| Proyector | Estado | Insumo | Scope por defecto | Requiere Enricher |
|-----------|--------|--------|-------------------|-------------------|
| `BibliographicCouplingProjector` | **v1** | `references_id` | **`full`** (corpus completo) | No (refs ya en corpus) |
| `AuthorCollaborationProjector` | **v1** | `authors_id` | `full` | No |
| `InstitutionCollaborationProjector` | **v1** | `institutions_id` | `full` | No |
| `KeywordCoOccurrenceProjector` | **v1** | `keywords_id` (post-thesaurus) | `full` | No |
| `CoCitationProjector` | **v1** | `cited_by_id` + citas de citantes | `seeds_only` | **Sí** (2º nivel de fetch) |

El **acoplamiento** (barato, mira adelante) es ciudadano de primera y opera sobre el **corpus
completo** (crítica #2). La **co-citación** es la más cara (segundo nivel de fetch).

**Notas de contrato** (Hito 2, ADR [0014](decisiones/0014-proyeccion-redes-pesos-asortatividad.md)):

- **Peso = conteo crudo** de ítems compartidos (D1); `min_weight` (default 1) descarta aristas
  con `weight < min_weight`. Sin normalización (Salton/Jaccard) en v1.
- **Tipo de nodo** (D2): co-autoría / instituciones / co-word → la **entidad** es el nodo
  (`authors_id` / `institutions_id` / `keywords_id`); acoplamiento / co-citación → el **paper**
  (`id`) es el nodo.
- **Co-citación:** el `CoCitationProjector` cuenta **`cited_by_id` compartido** = los **citantes
  compartidos** de la metodología (la frase "citantes con sus citas" ≡ `cited_by_id` compartido).
  Proyecta con scope `seeds_only`. La co-citación es **end-to-end**: `cited_by_id` se puebla con el 2º
  nivel de fetch — desde **`chain forward`/`both`** (ADR 0048/#270, al traer los citantes de las
  semillas alcanzadas) y/o desde la pasada `cited_by` de **`build`** (cuando hay aceptadas; ADR
  0007/0025), unión idempotente entre ambas —, y `Networks.quick` la incluye cuando esa columna está
  poblada (§10).
- **Los proyectores siguen PUROS — NO setean atributos de nodo** (ADR 0014): producen
  un `nx.Graph` con **ids crudos** como nodos (`doi:…`, `I185261750`, un ORCID), **sin** `label`. La
  legibilidad (label + atributos) la inyecta la **capa `decorate` (§7.1)**, que es la **frontera**
  entre la proyección pura y el export. Esta separación es deliberada (ADR 0014).

---

## 7.1 Frontera — `decorate` (label legible + atributos de nodo)

`bib2graph.networks.decorate` es la **capa de frontera** entre los proyectores puros (§7) y los
exportadores (§9). Los proyectores devuelven grafos con **ids crudos** como nodos y **sin atributos**;
`decorate` transforma esos ids en **labels legibles** e inyecta atributos de
curación/comunidad/centralidad, para que las redes no salgan ilegibles en Gephi/VOSviewer/Cytoscape.

```python
LABEL_MAX_CHARS: int = 60   # tope del label de paper; título largo → truncado + "..."

def decorate_graph(graph: nx.Graph, table: pa.Table, kind: str, *,
                   communities: dict[Any, int] | None = None) -> None:
    """Inyecta label + atributos en los nodos del grafo IN-PLACE (no copia; el llamador/
    exporter copia si necesita preservar el original). No muta el corpus ni la tabla.
    Determinista; no importa duckdb (núcleo puro)."""

def decorate(artifact: NetworkArtifact, table: pa.Table) -> None:
    """Atajo sobre decorate_graph: extrae kind y communities del NetworkArtifact.
    Es el punto de integración en facade.py (_build_artifact)."""
```

`networks/__init__.py` re-exporta `decorate`/`decorate_graph`.

**Atributos de nodo inyectados:**

| Atributo | Kinds | Origen |
|---|---|---|
| `label` | todos | string legible (mapeo por kind, abajo) |
| `degree_centrality` | todos | `float`, vía `nx.degree_centrality` |
| `year` | paper (coupling/cocitation) | `int` (ausente si `None` en el corpus) |
| `doi` | paper (coupling/cocitation) | `string` desde `Col.DOI` (DOI desnudo/normalizado, p. ej. `10.1234/abc`); **ausente si el paper no tiene DOI** (mismo criterio que `year`) |
| `url` | paper (coupling/cocitation) | `string` derivada **DOI-first**: `https://doi.org/<doi>` si hay DOI; **fallback** `https://openalex.org/<source_id>` si no hay DOI pero sí `source_id` de OpenAlex (#203); **ausente** si no hay ninguno de los dos (no es columna del corpus, ver nota abajo) |
| `venue` | paper (coupling/cocitation) | `string` desde `Col.SOURCE` (revista / fuente); **ausente** si el paper no tiene fuente (#203) |
| `authors` | paper (coupling/cocitation) | `string`: nombres de `Col.AUTHORS_RAW` unidos con `"\|"`; **ausente** si no hay autores (#203) |
| `keywords` | paper (coupling/cocitation) | `string`: keywords de `Col.KEYWORDS_ID` unidas con `"\|"`; **ausente** si no hay keywords (#203) |
| `cited_by_count` | paper (coupling/cocitation) | `int` **derivado** `len(Col.CITED_BY_ID)` (nº de citantes conocidos en el corpus); **ausente** si la lista es vacía/`None`. **Puede subestimar** el conteo real si el corpus no pasó por la pasada `cited_by` de `build` (#203) |
| `is_seed` | paper | `bool` |
| `curation_status` | paper | `string` |
| `community` | todos | `int`, **solo** si se provee `artifact.communities` |

`doi`/`url`/`venue`/`authors`/`keywords`/`cited_by_count` aplican **solo a paper-kinds**
(`bibliographic_coupling` y `cocitation`); los nodos de autor/institución/keyword **no los reciben**.
`url` es **derivada** (no es columna del corpus) y **DOI-first con fallback a OpenAlex**: el DOI es la
única identidad de primera clase (ADR 0036), pero cuando el paper no tiene DOI la URL cae al recurso de
OpenAlex (`https://openalex.org/<source_id>`) para no perder el enlace navegable (#203). La derivación
vive en `resolve_paper_url(doi: str|None, source_id: str|None) -> str|None` (`bib2graph.constants`),
que compone `doi_to_url` y `openalex_id_to_url` (**fuente única** de cada regla, compartida con
`resolve_url` §0.1, #212 — sin drift). Ausencia condicional como `year`: sin DOI **ni** `source_id`, el
nodo no recibe `url`; `venue`/`authors`/`keywords`/`cited_by_count` se omiten cuando su valor es vacío/
`None`. Los exporters CSV/GraphML (§9) propagan **todos** estos atributos **automáticamente** cuando
están presentes (son genéricos y omiten `None`) — sin cambios en exporters.

**Mapeo de `label` por `NetworkKind`:**

| Kind | Nodo | `label` |
|---|---|---|
| `bibliographic_coupling` / `cocitation` | paper (`id`) | `"título (año)"`, truncado a `LABEL_MAX_CHARS` (60) + `"..."`; fallback al id crudo si no hay título |
| `author_collab` | `authors_id` | `authors_raw` correlativo al `authors_id` (fallback al id) |
| `institution_collab` | `institutions_id` | `institutions_raw` correlativo (fallback al id) |
| `keyword_cooccurrence` | `keywords_id` | la keyword (ya legible) |
| (kind desconocido) | — | fallback al id crudo (extensible, no falla) |

**Cableado:** `decorate` se aplica en `facade.py:_build_artifact`, de modo que `Networks.quick` /
`Networks.build` (§10) ya devuelven **artefactos decorados** y `b2g build`/`export` salen con `label`
legible sin pasos extra. **Los proyectores (§7) NO se tocan** (siguen puros, ADR 0014): la decoración
es la única capa que sabe de labels.

---

## 7.2 Núcleo — `cluster_table` (resumen de comunidades)

`bib2graph.networks.cluster_table` es una **función pura** que cruza los nodos de una red con el
corpus para producir **una fila de resumen por comunidad** (quién/qué/cuándo cae en cada comunidad),
base del `clusters.csv` que escribe `b2g build`. Con `--scope`, `build` le pasa el corpus **filtrado**,
así que sus conteos cuadran con los nodos del grafo (sin drift).

```python
def cluster_table(table: pa.Table, artifact: NetworkArtifact) -> list[dict[str, Any]]:
    """Una fila por comunidad de `artifact.communities`. Función pura (sin red, sin duckdb).
    Cruza nodo→fila por Col.ID (id canónico), NUNCA por source_id. Devuelve [] si el kind
    no es de paper o si no hay comunidades. Orden determinista por `cluster` ascendente."""
```

`networks/__init__.py` re-exporta `cluster_table`. **Solo aplica a redes de paper**
(`bibliographic_coupling`/`cocitation`); para autor/institución/keyword devuelve `[]` (no crash), por
eso `clusters.csv` se emite **únicamente** para esas dos redes.

**Columnas de cada fila** (orden estable):

| Columna | Tipo | Origen |
|---|---|---|
| `cluster` | `int` | id de comunidad |
| `size` | `int` | nº de nodos en la comunidad (incluye nodos sin match en el corpus) |
| `seed_count` | `int` | nodos con `is_seed=True` |
| `candidate_count` | `int` | nodos con `curation_status='candidate'` |
| `accepted_count` | `int` | nodos con `curation_status='accepted'` |
| `year_min` / `year_max` | `int \| None` | rango de año (`None` si ningún nodo tiene año) |
| `year_mean` | `float \| None` | media de año redondeada a 1 decimal (`None` si no hay años) |
| `top_authors` | `list[str]` | hasta 5 autores más frecuentes, de **`authors_raw`** |
| `top_keywords` | `list[str]` | hasta 5 keywords más frecuentes, de **`keywords_id`** (post-thesaurus) |

**Notas de contrato:**

- **Cruce por `Col.ID`, no `source_id`:** el nodo del grafo **es** un `Col.ID` (`doi:…`/`src:…`);
  indexar por `source_id` daría 0 cruces. Un nodo sin match en el corpus suma al `size` pero no aporta
  año/autores/keywords.
- **Determinista** (ADR 0017): el top de autores/keywords se ordena por `(-frecuencia, nombre asc)`,
  reproducible independiente del método de clustering y de `PYTHONHASHSEED`.
- **Pura:** sin red ni `duckdb`. Combina con `community_composition` (§8, % por categoría del atributo).

---

## 8. Núcleo — `Analyzer` (funciones puras)

```python
def network_metrics(g: nx.Graph, *,
                    exact_clustering_max_work: int = EXACT_CLUSTERING_MAX_WORK) -> dict:
    """Densidad, nº de componentes, clustering promedio.
    ADR 0074 (#455): `avg_clustering` es exacto mientras `clustering_work(g)` (Σ grado²) no
    supere `EXACT_CLUSTERING_MAX_WORK` (10⁸); por encima se estima por muestreo
    (`networkx.algorithms.approximation.average_clustering`, `APPROX_CLUSTERING_TRIALS` = 50 000,
    semilla fija → determinista, error estándar ≤ 0,0023). Siempre declara
    `avg_clustering_method` ("exact" | "approx"); si es aproximado, también
    `avg_clustering_trials`. Estas claves viajan a `metrics.json` y a `get_network`."""

def centrality(g: nx.Graph) -> dict:
    """Centralidad de grado e intermediación por nodo."""

def detect_communities(g: nx.Graph, method: str = "louvain", *,
                       random_state: int | None = None) -> dict:
    """method ∈ {'louvain', 'label_prop', 'greedy_modularity'}. Louvain requiere
    `python-louvain` (DECLARADO); si falta, FALLA explícito (lección 7).
    `random_state` (Hito R2, ADR 0017): semilla determinista de Louvain. `facade.py` la
    deriva del `corpus_hash` de contenido (`_louvain_seed_from_hash`) → comunidades
    reproducibles entre corridas. `None` = Louvain sin semilla. (`resolution`: Hito 9.)"""

def assortativity(g: nx.Graph, *, attribute: str | None = None,
                  by_degree: bool = True, proxy: str | None = None) -> dict:
    """Asortatividad por un ATRIBUTO categórico configurable (p. ej. 'region') y/o por grado.
    `attribute` y sus categorías son config del USUARIO (no hardcodear; crítica #5).
    `proxy` documenta si el atributo es un proxy (p. ej. 'affiliation_per_paper'): se reporta
    en el output como disclaimer ('fácil pero consciente'). Validado en el sandbox IED."""

def community_composition(g: nx.Graph, communities: dict, attribute: str) -> dict:
    """% de cada categoría del atributo dentro de cada comunidad.
    (Composición bibliográfica de las comunidades de una red de paper → `cluster_table`, §7.2.)"""

def cocitation_quality_report(corpus: Corpus, g: nx.Graph, *,
                              thresholds: "QualityThresholds | None" = None) -> dict:
    """Informe de calidad (metodología §4). Umbrales CONFIGURABLES (no fijos del estudio de
    semiconductores; crítica #5). Defaults sensatos si thresholds is None."""

class QualityThresholds(BaseModel):
    min_volume: int = 200
    min_doi_refs_pct: float = 0.90
    min_countries: int = 5
    min_recurrent_authors: int = 10
```

**Notas de contrato** (Hito 2, ADR [0014](decisiones/0014-proyeccion-redes-pesos-asortatividad.md)):

- **`assortativity` con `proxy`** añade una clave `proxy_disclaimer` al dict de salida (D4): el
  atributo es un proxy del campo real, no el campo real ("fácil pero consciente").
- **`cocitation_quality_report` devuelve `{criterio: {valor, umbral, pasa, ...}}` + `overall_pass`**
  (sin score ponderado; D6). El criterio `min_countries` usa `institutions_id` como **proxy** de
  países (cuenta ids de institución únicos) y lo marca con un disclaimer en su entrada; el lookup
  ROR→país real es `futuro`.

---

## 9. Núcleo — `Exporter`

Dos familias de exportador: **de red** (serializan un `nx.Graph` de build) y **de corpus** (serializan
la tabla Arrow del corpus). Los consume `b2g export --format …` (§CLI, ADR 0050 D4).

```python
# --- Exportadores de RED (build → networks/) ---
class Exporter(Protocol):
    def export(self, g: nx.Graph, results: dict, out_dir: str) -> None: ...

class GraphMLExporter: ...   # v1 — para Gephi / VOSviewer / Cytoscape
class CsvExporter: ...       # v1 — nodos.csv + aristas.csv para pandas
# Ambos aceptan `export(g, results, out_dir, *, fields=None)` (ADR 0065): `fields` fija las
# columnas de nodos.csv (id + fields, en orden) / filtra los atributos del GraphML (+ label).

# exporters/node_fields.py (ADR 0065) — metadatos por nodo del export de red
NODE_FIELDS: tuple[str, ...]          # catálogo cerrado de `--fields`
def parse_fields(spec: str) -> list[str]: ...   # ValueError si vacío o desconocido
def enrich_paper_nodes(g, table, *, include_abstract=False) -> int: ...  # title, n_references, work_type, cited_by_count, cited_by_in_corpus, tags, abstract?
def add_intra_community_pagerank(g) -> None: ...  # sobre el atributo `community`

# --- Exportadores de CORPUS (ADR 0050 D4, v1) — serializan Corpus.scoped(scope).to_arrow() ---
class ArrowExporter:         # v1 — `corpus.arrow` (Feather / Arrow IPC)
    def export(self, table: pa.Table, out_path: str | Path) -> Path: ...
        # Serializa la tabla TAL CUAL con pyarrow.feather.write_feather: NO toca schema ni metadata.
        # La metadata de ecuación + equation_hash (§1.6) ya viene en el schema de to_arrow() y viaja
        # dentro del Feather (archivo autoverificable para el consumidor programático).

class BibtexExporter:        # v1 — `corpus.bib` (BibTeX). Extra [bibtex] (bibtexparser, import perezoso).
    def export(self, table: pa.Table, out_path: str | Path) -> Path: ...
        # entry-type inferido (@article default); citekey = id interno; DOI como campo; campos mínimos
        # universales title/author/year/doi/journal/url (ADR 0050 D4; ver §CLI export). Quita las
        # llaves sin pareja de cada valor (ADR 0075 D2). ImportError si falta bibtexparser → exit 3.
```

**Notas de contrato** (Hito 2, ADR [0014](decisiones/0014-proyeccion-redes-pesos-asortatividad.md), D5):

- **`CsvExporter`** escribe `aristas.csv` (`source,target,weight`) y `nodos.csv` (`id,label` +
  atributos de nodo + métricas de `results` —degree/betweenness/community— unidas por id). Orden
  de filas determinista. Ambos CSV se escriben con **BOM UTF-8** (`encoding="utf-8-sig"`) para que
  Excel-Windows autodetecte UTF-8 y no rompa tildes (#214). El `label` (y `year`/`doi`/`url`/`venue`/
  `authors`/`keywords`/`cited_by_count`/`is_seed`/`curation_status`/`community`) lo inyecta la capa
  `decorate` (§7.1) antes del export, no el exporter; `doi`/`url`/`venue`/`authors`/`keywords`/
  `cited_by_count` salen solo en paper-kinds y solo cuando su valor está presente. `url` es DOI-first
  con fallback a OpenAlex (#203, §7.1); `authors`/`keywords` van con separador `"|"`.
- **`GraphMLExporter`** escribe esos atributos como node attributes, **omite** los atributos con
  valor `None` (Gephi / `nx.write_graphml` no los admiten) y **no muta** el grafo original (opera
  sobre una copia).
- **`clusters.csv` (#31):** además de `network.graphml` + `metrics.json`, **`b2g build`**
  escribe `<networks_dir>/<kind>/clusters.csv` cuando la red es de **paper** y tiene comunidades
  (`cluster_table` no vacío, §7.2). Una fila por comunidad; las columnas de lista (`top_authors`/
  `top_keywords`) se serializan **con separador `|`**. No lo emite un `Exporter` —lo arma el comando
  `build` a partir de `cluster_table`—; las redes sin comunidades o no-paper no generan el archivo.
  **Solo lo generan `bibliographic_coupling` y `cocitation`**: `author_collab`, `institution_collab`
  y `keyword_cooccurrence` emiten `network.graphml` + `metrics.json` pero **no** `clusters.csv`, por
  diseño (sus nodos no son papers; ver §7.2).

---

## 10. Capa declarativa — `NetworkSpec`

```python
class NetworkSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")   # Hito 9: campo desconocido en el YAML → error
                                                 # accionable (no se ignora en silencio)
    kind: NetworkKind        # R5: enum de constants.py (fuente única, ADR 0023);
                             # antes era un Literal[...] duplicado (eliminado)
    min_weight: int = 1
    min_year: int | None = None
    max_year: int | None = None
    scope: Literal["full", "seeds_only"] = "full"
    clustering: Literal["louvain", "label_prop", "greedy_modularity"] | None = "louvain"
    resolution: float = 1.0  # Hito 9: resolución de Louvain (python-louvain best_partition).
                             # Default 1.0 = comportamiento anterior. Ignorado en label_prop/
                             # greedy_modularity (sin error). FUERA del corpus_hash (param de spec,
                             # no de contenido — como min_weight/scope; el seed de Louvain sigue
                             # siendo función pura del corpus_hash, R2).
    assortativity_attribute: str | None = None     # p. ej. "region"
    layout: Literal["spring", "kamada_kawai", "circular"] | None = None
    keyword_filter: list[str] | None = None  # Issue #113: sub-red temática. Filtra el corpus ANTES
                                             # de proyectar a los papers cuyo keywords_raw matchee
                                             # (ANY, substring, case-insensitive) algún término.
                                             # None/[] = sin filtro. Param de spec, FUERA del
                                             # corpus_hash (como min_weight/scope).


def load_specs(path: str | Path) -> list[NetworkSpec]:
    """Carga y valida una lista de NetworkSpec desde YAML (Hito 9). Re-exportada desde
    bib2graph.networks. Clave raíz `networks:` = lista; cada entrada se valida con
    NetworkSpec(**entry) (no se redefine el schema). Errores accionables (ValueError):
    YAML malformado, falta de raíz `networks:`, entrada no-dict, y ValidationError citando
    archivo + `red #<idx>` (0-based) + campo."""

class NetworkArtifact:
    graph: nx.Graph
    metrics: dict
    communities: dict | None
    assortativity: dict | None
    layout: dict | None
    spec: NetworkSpec

class Networks:
    @staticmethod
    def build(corpus: Corpus, spec: NetworkSpec, *, metrics: bool = True) -> NetworkArtifact:
        """`metrics=False` (ADR 0074): omite `network_metrics` (`artifact.metrics == {}`) para
        lecturas que no las muestran (`read top`)."""
    @staticmethod
    def quick(corpus: Corpus) -> list[NetworkArtifact]:
        """Arma las specs razonables y devuelve sus artefactos (caso 'investigador, baja
        fricción'). Devuelve **4 o 5 redes**: coupling (full), co-autoría, institución, co-word
        siempre; la **co-citación** se incluye (→5) cuando el corpus tiene `cited_by_id` poblado
        (tras la pasada `cited_by` de `build`) y se **omite graceful** (log) si está vacío (→4).
        Los artefactos vienen **decorados** (label legible + atributos de nodo, §7.1)."""
```

**Modo quick** cubre baja fricción; **modo spec** (YAML) cubre el pipeline declarativo versionable, vía
`load_specs(redes.yaml)` + `Networks.build` por red (subcomando `build --spec`, §convenciones CLI).

**Notas de contrato** (ADR [0014](decisiones/0014-proyeccion-redes-pesos-asortatividad.md)):

- **`Networks.quick` arma 4 o 5 redes:** coupling `full`, co-autoría, institución y co-word **siempre**
  (4); suma la **co-citación** (→5) cuando el corpus tiene `cited_by_id` poblado (2º nivel de fetch del
  Enricher, ADR 0025), y la omite avisando por log (→4) si esa columna está vacía.
- **Artefactos decorados:** `Networks.build`/`quick` devuelven artefactos con `label` legible + atributos
  de nodo (vía `decorate`, §7.1); los proyectores (§7) siguen puros (ADR 0014). El símbolo público
  re-exportado desde `bib2graph` es `NetworkArtifact` (`NetworkSpec` se importa desde `bib2graph.networks`).
- **`resolution`** (Louvain) e **`keyword_filter`** (issue #113, sub-red temática: filtra el corpus a los
  papers cuyo `keywords_raw` matchee ANY substring case-insensitive antes de proyectar) son params de
  spec, **fuera del `corpus_hash`** (como `min_weight`/`scope`): el seed de Louvain sigue siendo función
  pura del `corpus_hash` (R2).
- **`load_specs`** (clave raíz `networks:` = lista; cada entrada se valida con `NetworkSpec(**entry)`)
  da errores accionables (`ValueError`): YAML malformado, falta de raíz, entrada no-dict, o
  `ValidationError` citando archivo + `red #<idx>` + campo.

**Campos válidos de cada entrada del YAML** (`kind` obligatorio, resto con default; `extra="forbid"` →
campo desconocido se rechaza con `ValueError`; **`name:` NO es un campo** — anota con comentario `#`):

| Campo | Valores / tipo | Default |
|---|---|---|
| `kind` | `bibliographic_coupling` · `cocitation` · `author_collab` · `institution_collab` · `keyword_cooccurrence` | **(obligatorio)** |
| `min_weight` | `int` | `1` |
| `min_year` / `max_year` | `int` | `null` |
| `scope` | `full` · `seeds_only` | `full` |
| `clustering` | `louvain` · `label_prop` · `greedy_modularity` · `null` | `louvain` |
| `resolution` | `float` (solo Louvain) | `1.0` |
| `assortativity_attribute` | `str` (p. ej. `region`) | `null` |
| `layout` | `spring` · `kamada_kawai` · `circular` · `null` | `null` |
| `keyword_filter` | `list[str]` (ANY substring sobre `keywords_raw`) | `null` |

```yaml
networks:
  - kind: bibliographic_coupling
    min_weight: 2
    resolution: 1.5
  - kind: keyword_cooccurrence
    keyword_filter: ["complex", "ecolog"]
```

---

## 11. Deduplicación fuzzy — AUTOMÁTICA en la ingesta (`rapidfuzz` núcleo)

**Dedup fuzzy determinista** con `rapidfuzz` (núcleo desde #88): el complemento aproximado de la
normalización conservadora del `Preprocessor` (§6). Las funciones siguen exportadas desde
`bib2graph.preprocessors`, pero **se invocan automáticamente** desde el helper canónico
`preprocessors.pipeline::normalize_and_dedup`, no a mano. Operan sobre la columna `_id`
(`authors_id`/`keywords_id`), **nunca** sobre `_raw`.

```python
# Helper canónico — punto único de la ingesta (preprocessors/pipeline.py;
# re-exportado por compat desde cli/_ingest.py → el import viejo
# `from bib2graph.cli._ingest import normalize_and_dedup` sigue vivo, no es breaking)
def normalize_and_dedup(corpus: Corpus, *, applied_at: datetime | None = None) -> Corpus:
    """normalize → deduplicate_authors(0.92) → deduplicate_keywords(0.90), en ese orden, sobre el
    corpus COMPLETO YA MERGEADO (existing + incoming) ⇒ dedup CROSS-BIBLIOTECA. NO aplica thesaurus
    (eso es el flag explícito `b2g build --thesaurus`, #164). `applied_at` se inyecta desde la frontera (R2)."""

# Funciones de librería (ADR 0026, intactas; ahora invocadas por el helper, no a mano)
def deduplicate_authors(corpus: Corpus, *, threshold: float = 0.92) -> Corpus:
    """Colapsa variantes de `authors_id` por similitud de nombres (fuzzy DETERMINISTA). Lo trivial
    ya lo hizo el Preprocessor (§6); esto es el complemento aproximado."""

def deduplicate_keywords(corpus: Corpus, *, threshold: float = 0.90) -> Corpus:
    """Colapsa variantes de `keywords_id` fuera del thesaurus por similitud de cadenas."""
```

**Notas de contrato** (ADR [0026](decisiones/0026-dedup-fuzzy-determinista.md) /
[0031](decisiones/0031-preprocesamiento-automatico-en-ingesta.md)):

- **Automático en la ingesta, cross-biblioteca:** las cuatro rutas
  (`seed`/`seed_from_bib`/`chain`/`restore`) hacen `existing.merge(incoming)` →
  `normalize_and_dedup(corpus_completo)` → `store.persist_replace(...)`. Corre sobre el corpus
  **completo** (no el lote) para deduplicar contra toda la biblioteca acumulada; se persiste con
  **`persist_replace`** (§4.1) porque el upsert-concat D3 reintroduciría las variantes colapsadas.
  `build` sigue **puro** (el corpus ya entra deduplicado).
- **`threshold` por-campo** (autores `0.92` / keywords `0.90`): `rapidfuzz.fuzz.token_sort_ratio` (0–100)
  contra `threshold * 100`. Umbrales fijos como **constantes públicas** `THRESHOLD_AUTHORS` /
  `THRESHOLD_KEYWORDS` de `bib2graph.preprocessors` (fuente única en `preprocessors.pipeline`, issue
  #175): el umbral compartido por la ingesta y el `restore` es **uno solo**, sin copias que diverjan.
- **Determinista e idempotente:** los pares ≥ umbral forman **componentes conexas** vía Union-Find; el
  **canónico** del cluster es la variante más frecuente (desempate por `id` ascendente); se preserva el
  **orden de primera aparición** y **nunca se toca `_raw`**. Mismo corpus + threshold + versión de
  `rapidfuzz` → mismo resultado (verificado cross-`PYTHONHASHSEED`); converge en una pasada. **NO usa
  IA** (similitud de cadenas, no semántica/LLM; ADR 0022). Registra un `PreprocRef` en el `Manifest`
  (`{library, rapidfuzz_version, scorer, threshold, n_clusters_collapsed}`).
- **`rapidfuzz` en el núcleo:** `rapidfuzz>=3,<4` en `[project.dependencies]` (ya no hay extra `[dedup]`).
- **Campos en V1:** autores + keywords. **Instituciones diferidas**; `splink` (record-linkage
  probabilístico) diferido a post-V1 (ADR 0026). **Deuda conocida:** el dedup por ingesta es O(n²) sobre
  el corpus completo (optimización futura). La **revisión asistida de clusters ambiguos** (sugerir N
  canónicos determinista vía scores, sin IA → el humano elige) requiere superficie interactiva y no está;
  hoy el dedup aplica el canónico determinista sin confirmar.
- **Versiones del mismo trabajo (papers, no autores/keywords)** — NO automático en la ingesta: lo
  dispara el usuario con `curate dedup` (ADR [0070](decisiones/0070-dedup-versiones-del-mismo-trabajo.md)).
  Función pura de librería, reutilizable sobre cualquier lista de dicts (p. ej. el canon de refs, #435):

  ```python
  from bib2graph.preprocessors.dedup import VersionGroup, group_work_versions, is_preprint

  def group_work_versions(records: Iterable[Mapping[str, Any]], *, threshold: float = 0.90,
                          year_window: int = 1) -> list[VersionGroup]:
      """Claves: id, title, year, authors_raw (+ doi, abstract, source, curation_status para el
      canónico). Devuelve grupos de >= 2 ids ordenados por `canonical`; determinista."""

  @dataclass(frozen=True)
  class VersionGroup:
      canonical: str
      duplicates: tuple[str, ...]   # ordenados; `.members` = todos, ordenados
  ```

---

## 12. Ejemplo de uso (ecuación → biblioteca viva → redes)

### 12.1 Por CLI agente-native (el camino canónico)

Se **inicia el workspace una vez** y, trabajando **dentro** de su carpeta, los comandos se resuelven por
ambiente. Con `B2G_JSON=1`, una línea JSON por comando (un agente corre el ciclo sin repetir `--json`):

```bash
b2g init ied                                     # crea ./ied/ (workspace.json + library.duckdb + …)
cd ied                                            # a partir de aquí el workspace se resuelve por cwd
export B2G_JSON=1
b2g seed --equation '"unequal ecological exchange"' --preview   # calibrar: universo, ventanas y top 10 (no escribe)
b2g seed --equation '"unequal ecological exchange"' --max-results 50 \
         --exclude "blockchain" --email tu@correo.org  # --exclude (repetible): negaciones en el translation_report
b2g status                                        # estado del lazo + panel de salud (data.health)
b2g chain --direction both --max-candidates 300   # → FORAGED (+ pasada refs→DOI automática; con --budget se reanuda)
b2g hydrate --preview                             # cuánto falta completar (abstract, referencias…) y cuántas requests
b2g curate dedup                                  # preview de versiones del mismo trabajo (--apply las rechaza)
b2g curate dump                                   # vuelca candidatos a exports/curacion.csv (revisar offline)
b2g curate apply exports/curacion.csv             # aplica accepted/rejected (y tags) en lote
b2g build --max-citing 50 --email tu@correo.org   # → BUILT; co-citación (cited_by) sobre las aceptadas
b2g read top --kind bibliographic_coupling        # salida de investigación (nodos centrales + co-citación)
b2g read top --by-community --k 5                 # top 5 de cada comunidad (por intra_community_pagerank)
b2g read refs --top 20                            # base intelectual: referencias más citadas aún no incorporadas
b2g export --format graphml                        # serializa networks/ a exports/
b2g export --format arrow --scope accepted         # corpus.arrow (Feather autoverificable, p/ consumidor programático)
b2g export --format bibtex                          # corpus.bib (BibTeX, entry-type inferido)
b2g snapshot create                                # foto reproducible (parquet + manifest.json)
b2g status                                         # CycleState + round + curation_available + workspace
```

Migración de un `.duckdb` legacy: ejecuta **`b2g init .`** en su carpeta para adoptarlo como workspace.
El **modo declarativo** se invoca con **`b2g build --spec redes.yaml`** (carga `load_specs` → `Networks.build`
por red, escribe `networks/<kind>/`, transiciona a `BUILT` y sella `.corpus_hash`).

### 12.2 Como librería Python

El mismo dominio sin CLI (el núcleo es puro y testeable; el forrajeo y el store hacen I/O):

```python
from pathlib import Path
from bib2graph import (
    OpenAlexSource, Forager, Preprocessor, DuckDBStore, Networks, GraphMLExporter,
    FilterCriterion, apply_filters,
)

# 1) Sembrar (query ejecutada + reporte de traducción visibles)
seed = OpenAlexSource(email="tu@correo.org").seed(
    '"unequal ecological exchange" OR "intercambio ecológico desigual"')
print(seed.executed_query, "\n".join(seed.translation_report))

# 2) Forrajear (depth=1; backward observa sin materializar, forward materializa filas reales)
forager = Forager(OpenAlexSource(email="tu@correo.org"), depth=1, max_candidates=300)
ranked = forager.chain(seed.corpus)

# 3) Curar + normalizar + thesaurus determinista
corpus = seed.corpus.merge(ranked.corpus).accept(ids=[...]).reject(ids=[...])
corpus = Preprocessor().normalize(corpus)
corpus = Preprocessor().apply_thesaurus(corpus, Path("thesaurus_ied.json"))

# 4) Filtrar (PRISMA: marca rejected, no borra) + persistir + snapshot + redes
corpus, steps = apply_filters(corpus, [
    FilterCriterion(field="year", op="gte", value=2010),
    FilterCriterion(field="language", op="in", value=["en", "es", "pt"]),
])
store = DuckDBStore(Path("ied/library.duckdb")); store.persist(corpus)
snap = store.load().snapshot(Path("ied/snapshots/ied"))
for art in Networks.quick(snap.corpus):
    GraphMLExporter().export(art.graph, art.metrics, out_dir=Path(f"ied/networks/{art.spec.kind}"))
```

`DuckDBStore` se importa desde `bib2graph` (re-export **perezoso** vía PEP 562, §4.1): `import bib2graph`
no arrastra duckdb.
