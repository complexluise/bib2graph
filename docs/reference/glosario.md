---
title: Glosario
---

# Glosario

Términos y conceptos clave que aparecen en bib2graph, la metodología bibliométrica y la investigación del estado del arte.

---

## A

### Acoplamiento bibliográfico

Medida de similitud entre dos papers basada en las referencias que comparten. Dos papers están acoplados si citan las mismas fuentes. Cuantas más referencias compartan, más fuerte es el acoplamiento.

**En bib2graph:** La red de **acoplamiento bibliográfico** es la proyección principal — agrupa papers en comunidades basadas en sus referencias compartidas. Es útil para identificar sub-temas y tendencias.

**Ejemplo:** Paper A cita [Ref1, Ref2, Ref3]. Paper B cita [Ref2, Ref3, Ref4]. Acoplamiento: comparten 2 referencias, acoplamiento fuerte → aparecen cerca en la red.

---

### Asistente de IA

Un chat de IA con ejecución de código (Claude, ChatGPT, MiniMax, o similar) al que le pides que instale y opere bib2graph por ti. No es parte del motor de bib2graph —que no usa IA generativa, ver [IA en el desarrollo](../ai-disclosure.md)— sino la interfaz conversacional que usa un humano no técnico para dirigir el CLI, sin escribir código ni abrir una terminal.

**En bib2graph:** el asistente ejecuta los mismos comandos `b2g` que correrías a mano; la diferencia es que los corre dentro de su propio entorno de ejecución (no en tu máquina), a tu pedido. Ver [Tutorial: Tu primer mapa de investigación](../tutoriales/primer-mapa.md).

---

## B

### Backward chaining

Ver **forrajeo**.

---

### Base intelectual

Las referencias que el corpus cita pero que **no** están en él: los trabajos sobre los que se apoya el campo. Se ordenan por cuántos papers del corpus las citan (la misma señal que el scent backward).

**En bib2graph:** `b2g read refs --top 20` la lista (resuelve título, año y DOI por lotes; con `--no-network` usa solo lo que hay en la biblioteca). Es una lectura: no modifica nada. Para incorporarlas como candidatas: `b2g chain --direction backward --materialize --min-scent 2`. Ver [ADR 0064](../decisiones/0064-base-intelectual-read-refs-y-backward-materialize.md).

---

### Benchmark

Conjunto de datos estándar usado para evaluar y comparar algoritmos. Un benchmark típicamente incluye inputs, outputs esperados y métricas de evaluación.

**En bib2graph:** No usamos benchmarks para construir redes (nuestro ranking es determinista), pero sí los papers usan benchmarks para validar retrieval, clustering, etc.

---

## C

### Calibrar (antes de sembrar)

Medir una ecuación de búsqueda **antes** de traer papers: cuántos resultados hay en total (el **universo**), cómo se reparten por año y si los clásicos aparecen en el top por citas.

**En bib2graph:** `b2g seed --equation '"policy mix"' --preview` no escribe nada: muestra la query traducida, el universo, conteos por ventana de años (`--windows 2016,2022`) y el top 10 por citas. Con `--preview --batch ecuaciones.tsv` compara varias ecuaciones en una corrida; con `--offline` solo traduce, sin red. Ver [ADR 0067](../decisiones/0067-calibrar-antes-de-sembrar.md).

---

### Candidate

Estado de curación por defecto (`candidate`) de un paper que todavía nadie decidió. Los tres estados son `candidate`, `accepted` y `rejected`.

**En bib2graph:** lo que trae el forrajeo entra como `candidate` (`is_seed=False`). `b2g curate dump` exporta los candidatos a CSV para revisarlos; `curate apply`, `curate accept` y `curate reject` los deciden. Un candidato sin decidir **sí** entra a las redes con el scope por defecto (`active` = todo menos los rechazados).

---

### Carril

La parte del corpus que aporta cada proveedor (`openalex`, `s2`, `doaj`) dentro del mismo store. Cada proveedor escribe en su carril; `build`, `read` y `export` operan sobre uno (`--source` elige cuál; por defecto, el de la investigación).

---

### Citas globales y citas en el corpus

Dos conteos distintos de "cuánto se cita un paper":

- **`cited_by_count`:** citas **globales** que informa el proveedor (p. ej. OpenAlex) al traer el registro. Sirve para ordenar (`b2g read list --sort cited_by_count`).
- **`cited_by_in_corpus`:** cuántos citantes de ese paper hay **dentro** del corpus (`len(cited_by_id)`). Se puebla con `chain --direction forward` o con la pasada `cited_by` de `build`.

Ambos salen en `curate dump` y en los exports de red (`--fields`). En un store migrado a schema v5, `cited_by_count` queda vacío hasta `b2g hydrate --missing cited_by_count`.

---

### Clustering

Proceso de agrupar elementos similares sin etiquetar. En bib2graph, usamos **Louvain clustering** para detectar comunidades en redes.

**En bib2graph:** Después de construir una red (acoplamiento, co-citación, etc.), ejecutamos Louvain para encontrar comunidades — grupos de papers/autores densamente conectados.

**Parámetro importante:** `resolution` (default 1.0). Resolución más alta = más comunidades, más finas. Resolución más baja = menos comunidades, más grandes.

---

### Co-autoría

Red que conecta autores que escriben papers juntos. Un edge existe si dos autores co-autorizan un paper.

**En bib2graph:** `b2g build` crea una red de co-autoría. Útil para identificar equipos, laboratorios y colaboraciones persistentes.

---

### Co-citación

Dos papers están co-citados cuando un tercer paper los cita a ambos. Cuantos más papers los citen juntos, más fuerte es su co-citación.

**En bib2graph:** La red de **co-citación** proyecta las semillas que son frecuentemente citadas juntas. Identifica papers influyentes y trabajos canónicos (clásicos del campo). Requiere saber quién cita a las semillas (`cited_by_id`): se puebla con `b2g chain --direction forward` o con la pasada `cited_by` automática de `b2g build`; si no, la red sale vacía y el CLI dice cómo poblarla.

**Diferencia vs. Acoplamiento:**
- **Acoplamiento:** dos papers citan las mismas referencias (mira hacia atrás, a lo que citan).
- **Co-citación:** otros papers citan a los dos juntos (mira hacia adelante, a quién los cita).

---

### Corpus

Colección de papers (o documentos) que forman la base del análisis. En bib2graph, el corpus es persistente — crece con `b2g seed` y `b2g chain`, se filtra con `b2g curate`.

**En bib2graph:** El corpus vive en el `library.duckdb` del workspace (DuckDB, base de datos local). Cada corpus tiene un `corpus_hash` (hash de contenido) que permite reproducibilidad.

---

### Curación PRISMA

Metodología de 4 fases para decidir qué papers incluir en una síntesis de literatura. Las fases son: Identificación, Cribado, Elegibilidad, Inclusión.

**En bib2graph:** `b2g curate` implementa el flujo PRISMA. Ver [Guía: Curación PRISMA paso a paso](../guias/curacion-prisma.md).

---

## D

### DuckDB

Base de datos SQL incrustada (embedded), sin servidor. bib2graph usa DuckDB para almacenar el corpus persistentemente.

**En bib2graph:** Cada workspace tiene un archivo `library.duckdb` que contiene todas las tablas del corpus (papers, procedencia, decisiones de curación, etiquetas, etc.). Funciona con DuckDB 1.x y 2.x (`duckdb>=1.4.1,<3`); los stores nuevos se crean en un formato que ambas versiones leen. Ver [ADR 0061](../decisiones/0061-compatibilidad-duckdb-1x-2x.md).

---

### Duplicado (versiones del mismo trabajo)

Dos registros que son el mismo trabajo publicado más de una vez: preprint y versión publicada, arXiv v1 y v2. La ingesta ya funde los duplicados fuertes (mismo DOI o misma clave título+año); las versiones quedan como papers distintos.

**En bib2graph:** `b2g curate dedup` las agrupa (título difuso + apellido del primer autor + año ±1) y, por defecto, solo las muestra. Con `--apply` rechaza las versiones no canónicas con la nota `duplicado_de:<id>` y conserva la publicada, con DOI y abstract. El panel de salud de `b2g status` avisa cuántos duplicados probables hay. Ver [ADR 0070](../decisiones/0070-dedup-versiones-del-mismo-trabajo.md).

---

## E

### Ecuación de búsqueda

Consulta booleana que especifica qué papers traer desde OpenAlex. Usa estructura `(concepto_A) AND (concepto_B) AND (concepto_C)`.

**En bib2graph:** `b2g seed --equation "<ecuación>"` trae papers desde OpenAlex usando tu ecuación. Antes de sembrar, calíbrala con `--preview` (ver **Calibrar**).

**Ejemplo:**
```
(information retrieval OR IR OR search)
AND (multilingual OR cross-lingual)
AND (method OR approach OR framework)
```

Ver [Guía: Cómo armar una ecuación de búsqueda](../guias/ecuacion-busqueda.md).

---

### Embedding

Representación numérica densa (vector) de una palabra, documento o concepto. Embeddings capturan significado semántico — palabras con significado similar tienen embeddings cercanos en el espacio vectorial.

**En bib2graph:** No usamos embeddings para ranking (nuestro scent es bibliométrico puro). Pero muchos papers en el corpus usan embeddings para retrieval.

---

### Etiqueta (capa)

Marca propia que le pones a un paper para agruparlo a tu manera (`nucleo`, `contraste`, `metodo`…). Es ortogonal a la decisión de curación: un paper puede tener varias etiquetas o ninguna, y etiquetar no lo acepta ni lo rechaza.

**En bib2graph:** `b2g curate tag --tag nucleo --ids W1 --ids W2` (o con un selector como `--query`). Después filtras con `--tag` en `build`, `read list` y `export --format arrow|bibtex`; las etiquetas salen también en `curate dump` (columna `tags`) y en los exports de red. No confundir con la **etiqueta de la ecuación** (`seed --label`), que agrupa `read stats --group-by label`. Ver [ADR 0069](../decisiones/0069-curacion-rica-etiquetas-topicos-lote-snapshot.md).

---

## F

### Forrajeo

Expansión del corpus siguiendo citas: **backward** (las referencias que citan tus papers) y **forward** (los papers que los citan). Encuentra trabajos que no aparecieron en la búsqueda inicial.

**En bib2graph:** `b2g chain` ejecuta el forrajeo (`--direction backward|forward|both`) y rankea los candidatos por scent. `--preview` estima el crecimiento sin traer nada; `--budget` topa las llamadas, y una corrida cortada por el tope se **reanuda** en la siguiente (`--restart` empieza de cero). El backward registra las referencias; `--materialize` las trae al corpus como candidatas.

**Cuándo hacer forrajeo:** Tema muy específico, corpus inicial pequeño, búsqueda máxima cobertura.

Ver [Guía: ¿Expando el corpus?](../guias/forrajeo.md).

---

## G

### Grado

En una red, el número de conexiones que tiene un nodo. Un paper con grado alto está altamente acoplado (acoplamiento) o frecuentemente co-citado (co-citación).

**En bib2graph:** Papers de mayor grado son centrales en la red — son buenos candidatos para "papers seminales" de una comunidad.

---

## H

### Hidratar

Completar los campos vacíos de papers que ya están en el corpus (abstract, referencias, autores, instituciones, keywords, idioma, venue, año, tipo de obra, citas globales) con el registro del proveedor.

**En bib2graph:** `b2g hydrate` busca cada paper por `source_id` o DOI en OpenAlex y **solo rellena lo vacío**: nunca pisa un valor ni cambia la curación. `--preview` cuenta lo que falta y cuántas requests costaría; `--budget N` topa las requests y deja el resto para la próxima corrida; `--missing abstract,references` elige los campos. Útil tras `seed --from-bib`, `seed --from-list` o una migración de schema. Ver [ADR 0068](../decisiones/0068-sembrar-desde-listas-autores-institucion-e-hidratar.md).

---

### Hub

En una red, un nodo con grado muy alto — actúa como nexo central. En co-citación, un hub es un paper que la mayoría cita (un "clásico").

---

## I

### Identificación (fase PRISMA)

Primera fase de curación PRISMA. Aquí marcas duplicados, retracciones, papers en idioma incorrecto como REJECTED sin revisar más.

Ver [Guía: Curación PRISMA paso a paso](../guias/curacion-prisma.md).

---

## L

### Lote

Trabajo sobre muchos elementos en una sola corrida. En bib2graph aparece en tres lugares:

- **Calibración en lote:** `b2g seed --preview --batch ecuaciones.tsv` compara varias ecuaciones (una por fila; columnas de `equation.yaml`) sin sembrar.
- **Curación en lote:** `b2g curate apply curacion.csv` aplica todas las decisiones (y etiquetas) del CSV en una sola transacción. Acepta CSV separados por `,`, `;` o tabulador, como los que guarda Excel.
- **Requests por lote:** OpenAlex se consulta por lotes de hasta 100 ids; `--budget` cuenta requests (lotes), no papers.

---

### Louvain

Algoritmo de clustering que detecta comunidades en redes maximizando la modularidad. Es aleatorio por naturaleza: con otra semilla aleatoria puede dar particiones algo distintas.

**En bib2graph:** `b2g build` usa Louvain con `resolution=1.0` (default) y una semilla derivada del `corpus_hash`, así que el mismo corpus da siempre la misma partición. Puedes cambiar la resolución en la spec YAML (`build --spec`): `resolution: 0.5` → comunidades más grandes; `resolution: 2.0` → comunidades más pequeñas.

---

## M

### Materializar

Traer al corpus, como candidatas, referencias que el backward solo había registrado. `b2g chain --direction backward --materialize` exige un tope (`--min-scent N` y/o `--max-candidates N`) y cuenta contra `--budget`.

---

### Maturity (bloque JSON)

Bloque de la salida `--json` de `b2g build`, `b2g snapshot create` y `b2g read top` que declara qué tan maduro es el resultado, sin afirmar más de lo que se sabe.

**Campos:** `curated` (hay al menos una decisión de curación), `scope`, `saturated` (hoy siempre `false`) y `empty_networks` (las redes que salieron vacías).

---

## N

### NetworkSpec

Especificación YAML declarativa de cómo construir redes. Define qué red (acoplamiento, co-citación, etc.), qué clustering usar, y qué resolución.

**En bib2graph:**
```yaml
networks:
  - kind: bibliographic_coupling
    clustering: louvain
    resolution: 1.0
```

`b2g build --spec networks.yaml` carga la spec y construye.

---

## O

### OpenAlex

Base de datos abierta de papers, autores, revistas, instituciones y citas. La API es gratuita; la key es opcional, pero sin ella el cupo diario es menor.

**En bib2graph:** es el proveedor por defecto: `b2g seed`, `chain` y `hydrate` trabajan contra su API. Se recomienda `--email` (polite pool); si aparece un 429 (cuota agotada), el remedio es definir la variable de entorno `OPENALEX_API_KEY` con una key válida. Semantic Scholar (`--source s2`) y DOAJ (`--source doaj`) son proveedores alternativos.

---

## P

### Panel de salud

Resumen de la cobertura del corpus que muestra `b2g status` (bloque `data.health` en `--json`), sobre el scope `active`: cuántos papers tienen referencias, abstract y DOI; qué porcentaje entra a cada red; cobertura por idioma, y cuántos duplicados probables hay (con el comando para revisarlos). Te dice, antes de construir, si las redes van a salir ralas y qué completar (p. ej. con `b2g hydrate`). Ver [ADR 0066](../decisiones/0066-panel-de-salud-del-corpus-en-status.md).

---

### PRISMA

Metodología de 4 fases para síntesis sistemática de literatura: **Identificación → Cribado → Elegibilidad → Inclusión**. Cada fase tiene criterios explícitos de aceptación/rechazo.

**En bib2graph:** `b2g curate` implementa el flujo PRISMA. Requiere que documentes criterios de decisión.

Ver [Guía: Curación PRISMA paso a paso](../guias/curacion-prisma.md).

---

## R

### Reproducibilidad

Capacidad de reproducir exactamente el mismo resultado (corpus, redes, comunidades) desde los mismos inputs, sin variabilidad.

**En bib2graph:** Reproducibilidad es un principio central. Mismo corpus → mismo `corpus_hash` → mismas redes → mismas comunidades (Louvain con seed determinístico).

---

### Resolución (Louvain)

Parámetro del algoritmo Louvain que controla el tamaño de las comunidades detectadas. Resolución alta → comunidades más pequeñas y numerosas. Resolución baja → comunidades más grandes y menos numerosas.

**Default en bib2graph:** `resolution: 1.0` (balance).

---

### Respaldo antes de migrar

Copia del store que bib2graph guarda junto a `library.duckdb` antes de migrarlo a un schema nuevo, con nombre `<store>.schema-vN.pre-v5.bak`. Si no puede hacer la copia, no migra. Sirve para volver a una versión anterior de bib2graph, que no abre un store ya migrado. Ver **Schema** y [ADR 0078](../decisiones/0078-respaldo-antes-de-migrar-el-store.md).

---

## S

### Scent bibliométrico

Ranking determinístico sin IA que usa estructura bibliométrica (acoplamiento, co-citación, centralidad) para rankear candidatos en forrajeo.

**En bib2graph:** Cuando haces `b2g chain`, los candidatos se rankean por scent (no por LLM ni embeddings). Es reproducible y explicable.

---

### Schema (versión del store)

Versión de la estructura de tablas de `library.duckdb`. Hoy es la **5**, que suma `work_type` y `cited_by_count` al corpus. Al abrir un store de una versión anterior (1 a 4), bib2graph guarda primero un **respaldo** y después lo migra una sola vez; una bib2graph anterior ya no abre el store migrado. `b2g schema` es otra cosa: describe el contrato del envelope `--json`.

---

### Scope

Subconjunto del corpus sobre el que opera un comando: `active` (todo el carril menos los rechazados; default de `build`, `read top`, `read refs` y `hydrate`), `all` (incluye rechazados), `accepted` (semillas + aceptados) y `seeds` (solo las semillas).

---

### Seed

Acción de sembrar el corpus inicial. `b2g seed --equation "<ecuación>"` trae papers desde OpenAlex; también se siembra desde un YAML (`--spec`), un `.bib` (`--from-bib`), una lista de DOI/arXiv/citas (`--from-list`), un roster de autores (`--authors`) o una institución por ROR (`--institution`).

**Estados del lazo:** SEEDED → FORAGED → FILTERED → BUILT → MONITORED, con vuelta a SEEDED al resembrar. `b2g status` muestra el estado actual y qué verbos siguen.

---

### Snapshot

Captura congelada del corpus en un momento (parquet + `manifest.json`, y `tags.parquet` si hay etiquetas). `b2g snapshot create` la guarda en su propia subcarpeta de `snapshots/` (nunca pisa una anterior; `--label` le da nombre); `b2g snapshot restore --from-corpus <parquet>` rehidrata el corpus desde ella sin red.

**En bib2graph:** Útil para reproducibilidad — si necesitas volver a un corpus anterior, restaura desde snapshot.

---

## T

### TF-IDF

**Term Frequency-Inverse Document Frequency.** Métrica de ranking que pondera términos raros en el corpus (raros = más informativos) vs. frecuentes (frecuentes = menos informativos).

**En bib2graph:** No lo usamos en el core (nuestro ranking es bibliométrico). Pero muchos papers históricos en el corpus usan TF-IDF para retrieval.

---

### Tipo de obra

La clase de publicación según el proveedor (`article`, `preprint`, `book`, `book-chapter`, `review`, `dissertation`…), guardada en la columna `work_type`. Se filtra con `b2g read list --type preprint` y al sembrar con `b2g seed --type article`; se cuenta con `read stats --group-by type`.

---

### Tópico

Área de investigación de un paper según OpenAlex: tópico primario, subfield, field y dominio (columna `research_areas`). Se usa como selector de curación con `--topic`/`--exclude-topic` en `curate filter|accept|reject|tag` (`--type`/`--exclude-type` son sus nombres históricos). **No es el tipo de obra**: para eso, `read list --type`.

---

## U

### Universo

Cuántos resultados tiene una ecuación en el proveedor (`meta.count` en OpenAlex), independientemente de cuántos traigas. `seed --preview` lo mide; si supera `--max-results`, la siembra avisa que el corpus quedó truncado.

---

## W

### Workspace

Carpeta de investigación que contiene un corpus, sus redes, snapshots y exports. Un workspace = una investigación.

**En bib2graph:** `b2g init mi-sota` crea un workspace (`b2g init .` adopta la carpeta actual). Dentro vive:
- `workspace.json` (metadatos: nombre, proveedor por defecto)
- `library.duckdb` (la biblioteca: corpus, curación, procedencia)
- `networks/` (redes que escribe `b2g build`)
- `snapshots/` (una subcarpeta por snapshot)
- `exports/` (`curacion.csv`, GraphML, CSV, Arrow, BibTeX)

Si el store se migró de schema, junto a `library.duckdb` queda también su respaldo `.bak`.

---

## Y

### YAML (YAML Ain't Markup Language)

Formato de configuración legible. bib2graph usa YAML para specs de redes y ecuaciones.

**En bib2graph:**
```yaml
networks:
  - kind: bibliographic_coupling
    clustering: louvain
    resolution: 1.0
```

---

## Z

### Zotero

Gestor de referencias de código abierto. No está integrado en bib2graph hoy, pero es un candidato para futuras integraciones (flujo: Zotero → bib2graph).

---

## Siglas comunes

| Sigla | Significado | En bib2graph |
|-------|-----------|---|
| API | Application Programming Interface | `bib2graph` es una librería Python (API) + CLI |
| CLI | Command Line Interface | `b2g` — interfaz de línea de comandos |
| CSV | Comma-Separated Values | Formato de curación: `exports/curacion.csv` (`curate apply` acepta `,`, `;` o tabulador) |
| DOI | Digital Object Identifier | Identificador único de paper |
| FSM | Finite State Machine | El ciclo de bib2graph es una FSM (SEEDED → FORAGED → FILTERED → BUILT → MONITORED) |
| IR | Information Retrieval | Recuperación de información |
| JSON | JavaScript Object Notation | Formato de salida: `b2g --json` |
| PRISMA | Preferred Reporting Items for Systematic Reviews and Meta-Analyses | Metodología de curación |
| SOTA | State of The Art | Estado del arte — el objetivo de bib2graph |
| SQL | Structured Query Language | Consultas en DuckDB: las lecturas (`b2g read`, `b2g status`) usan SQL internamente |
| YAML | YAML Ain't Markup Language | Formato de specs: `networks.yaml`, `equation.yaml` |

---

## Cómo usar este glosario

- **Alfabéticamente:** Busca el término que no entiendas.
- **Desde las guías:** Cada guía enlaza a términos relevantes.
- **Desde el CLI:** `b2g --help` menciona términos; este glosario los define.

---

## ¿No encontraste el término?

Si hay un término en bib2graph que no está aquí, [abre un issue](https://github.com/complexluise/bib2graph/issues) o sugiere una adición.
