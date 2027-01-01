---
name: mapeo-estado-arte
description: >-
  Produce un mapeo del estado del arte RIGUROSO, reproducible y defendible sobre
  un tema o un nodo curricular, construido encima de bib2graph. Va más allá del
  forrajeo: ecuación iterada → OpenAlex → red de acople → partición canónica
  (barrido multisemilla pre-registrado, Q ponderada, nulo, gate que frena si el
  clustering es malo) → centralidad intra-comunidad → muestreo estratificado (+ estrato
  dirigido) → extracción "bibliotecaria" de abstracts → síntesis PID+T
  (Redundancia/Unicidad/Sinergia/Tensiones) → reporte local md/html con figuras.
  Úsala cuando alguien quiera un estado del arte defendible, mapear un campo por
  comunidades y tensiones, o repetir el mismo protocolo sobre varios nodos/temas.
  Requiere bib2graph >= 0.18.0 (b2g) y uv.
---

# mapeo-estado-arte — estado del arte riguroso por comunidades y tensiones

## Principio rector (lee esto primero)

**bib2graph forrajea; el LLM interpreta; el usuario decide.** bib2graph trae el corpus,
construye la red y exporta archivos. Esta skill agrega la capa analítica (scripts A–E) y
deja al LLM lo que no se automatiza: **formular la ecuación, interpretar las comunidades,
leer los abstracts y escribir el PID+T**. Nada de eso se hace por regex ni plantilla. Y en
cada fase hay un **checkpoint con el usuario** (tabla abajo): no encadenes fases sin mostrar
el resultado.

Tres compromisos (= qué hace a esto "riguroso"):

1. **Trazabilidad** — cada afirmación se rastrea a un paper, una comunidad y una decisión
   de muestreo; `b2g snapshot create --label …` congela el corpus ANTES del informe.
2. **Reproducibilidad** — `config/metodo.yaml` es la única fuente de verdad: los scripts lo
   leen (no hay parámetros sueltos en flags) y registran su hash, el algoritmo, γ y semilla.
3. **Evidencia del método** — el clustering no se asume bueno, se mide contra criterios
   **pre-registrados**; si no pasa, **no se muestrea** (protocolo abajo).

## Reglas no negociables

- **Todo dentro de la investigación** (el workspace de b2g): `config/`, `scripts/`,
  `analisis/`, `reporte/`, `snapshots/`, bitácora. Nada en `/tmp`, en el home ni en otra
  carpeta. Se trabaja **desde la carpeta de la investigación** (`cd <investigación>`): bib2graph resuelve el
  workspace solo y los scripts reciben `.` como argumento.
- **Nunca abrir `library.duckdb`.** Todo dato sale de la CLI: `b2g export --format csv
  --fields …` (red con comunidad y metadatos por nodo), `b2g export --format arrow` (corpus
  completo con abstract, autores, referencias, curación, idioma), `b2g status --json`
  (ecuaciones, conteos, salud del corpus), `b2g read …`. Los scripts de la skill no tocan la
  base. Si alguna vez falta un dato que solo está en la base, anótalo como limitación en la
  bitácora y pídelo como mejora de b2g.
- **Entregas locales** en Markdown y HTML autónomo dentro de `reporte/`. **Nunca** publicar
  como Artifact, Claude Docs ni servicio externo.
- **No inventar**: ni autoría (el reporte solo lleva `proyecto.autoria` si el usuario la
  declaró), ni evidencia en fichas sin abstract, ni papers que no estén en `fichas.jsonl`.
- **Verifica cada comando con `--help` antes de proponerlo.** No inventes flags (tabla de
  comandos al final; un test del repo de bib2graph exige que cada `b2g … --flag` citado aquí
  exista en la CLI). El viejo verbo `enrich` **no existe**: es `b2g chain --direction forward`.
- **uv** para todo (`uv tool install`, `uv run`). No uses el instalador de pip.
- **OpenAlex**: configura `OPENALEX_API_KEY` (sin key la cuota se agota y los seeds se
  truncan); no lances seeds/chains en paralelo (429 de cuenta con `Retry-After` de horas).
  Solo `seed` (**también `--preview`**, salvo con `--offline`), `chain`, `hydrate` (salvo
  `--preview`), `read refs` (sin `--no-network`) y la pasada cited_by de `build` (si hay
  semillas aceptadas) tocan la red; todo lo demás corre offline del store. **El preview no es
  gratis**: cada `seed --preview` gasta ~20 créditos de la cuota diaria de OpenAlex (2
  requests de búsqueda) y un `--batch` de N filas, N veces eso (3 variantes ≈ 60).

## Cuándo esta skill y cuándo solo bib2graph

- Solo la skill **bib2graph** → forrajeo rápido, one-shot, explorar.
- **Esta skill** → estado del arte defendible por comunidades/tensiones, o el mismo
  protocolo sobre varios nodos/temas. La ecuación y el forrajeo siguen la guía de la skill
  `bib2graph` (instala ambas con `b2g skill add --skill all`).

## Setup

```
<investigación>/               # = workspace de b2g (b2g init <nombre> o b2g init .)
├── workspace.json, library.duckdb   # de b2g (no tocar la base)
├── config/metodo.yaml         # copia de assets/metodo.yaml, ajustada con el usuario
├── config/esquema-extraccion.yaml
├── config/dirigidos.csv       # (opc.) estrato dirigido: columna id o doi (+ motivo)
├── scripts/                   # COPIA de scripts/*.py de la skill (auditable)
├── bitacora.md                # decisiones, iteraciones de ecuación, remedios probados
├── exports/ networks/ snapshots/     # de b2g
├── analisis/  (analisis/_b2g/ = archivos exportados por bib2graph para los scripts)
└── reporte/
```

Varios nodos: un workspace por nodo en `nodos/<n>/` y un `config/metodo.yaml` común en la
raíz (los scripts lo buscan en `<ws>/config/`, `<ws>/`, `<ws>/../config/` y
`<ws>/../../config/`; o `--metodo <ruta>`). Mantén `config/nodos.yaml` con el estado de
cada nodo (`pendiente | sembrado | particion-valida | muestreado | reportado`).

**Paso 0 (siempre):**
1. `b2g --version` contra la última de PyPI; si hay versión nueva, `uv tool upgrade
   bib2graph` y refresca la skill con `b2g skill add --skill mapeo-estado-arte --force`
   (la skill viaja en el wheel: skill y CLI van siempre en la misma versión). Registra la
   versión en `metodo.yaml → bib2graph_version`. Si `b2g --version` reporta una versión
   **menor** que la que pide esta skill (>= 0.18.0), la CLI es vieja: actualízala. Única
   excepción: una instalación desde el repositorio (rama de desarrollo, antes del release)
   reporta la última versión publicada aunque ya traiga lo nuevo; ahí skill y CLI salen del
   mismo checkout y no hay desajuste (registra además el commit).
   Una investigación de una versión anterior se migra sola al abrir el store (schema v5, sin
   tocar la curación); completa las columnas nuevas que usan C y E con
   `b2g hydrate --missing type,cited_by_count` y ejecuta `b2g validate`.
2. Verifica que `OPENALEX_API_KEY` esté definida (no la imprimas).
3. Copia `assets/metodo.yaml` y `assets/esquema-extraccion.yaml` a `config/` y **`scripts/*.py`
   a `<investigación>/scripts/`** (los scripts se corren desde ahí; el reporte registra su hash
   y avisa si se corrieron desde fuera). `b2g skill add --skill mapeo-estado-arte --json`
   devuelve en `install_path` dónde está la skill instalada.
4. Dependencias: cada script declara las suyas en un bloque PEP 723 y `uv run scripts/x.py`
   las resuelve en un entorno efímero (igraph, leidenalg, pandas, numpy, matplotlib,
   markdown, pyyaml, pyarrow). No hace falta instalarlas a mano ni tocar el entorno de b2g.
   Alternativa con un entorno único: el extra `bib2graph[mapeo]`.
5. Windows: los scripts fuerzan UTF-8 en stdout; para la CLI usa `PYTHONIOENCODING=utf-8`.
   En Git Bash, nada de `> nul` (crea un archivo `nul`); usa `> /dev/null`.

## La entrevista (antes de arrancar)

1. ¿Un tema o varios nodos? 2. Idiomas (en contexto latinoamericano sugiere ecuación ES/PT
además de EN; el corpus de OpenAlex sale mayormente en inglés). 3. Rango temporal.
4. ¿Chaining? (default no; si sí, `b2g chain --direction forward|backward`). 5. ¿Hay curación
previa, capas (`núcleo`, `contraste`…) o lista de obras clave (→ estrato dirigido)? 6. ¿Cómo
rotular la relevancia de las tensiones (`proyecto.etiqueta_relevancia`)? 7. ¿Autoría a
declarar en el reporte? (si no, ninguna).

Guarda las respuestas en `config/metodo.yaml` **antes** de ver resultados (pre-registro).

## Ecuación de búsqueda — la iteración es la norma

Sigue la guía de la skill `bib2graph`. Frases entre comillas, evita términos polisémicos,
≤ 2–3 bloques AND. Conceptos genéricos AND-eados inundan con el dominio que más produce la
palabra: usa **frases ancladas** o **anclas distintivas** del subcampo. Calibra **sin
sembrar**:

- `b2g seed --preview --equation "…" --min-year 2010 --type article,review --language en,es`
  → query traducida, **universo**, conteos por año y **top 10 por citas** (2 requests,
  ~20 créditos de OpenAlex; `--offline` solo traduce, sin red ni créditos).
- Variantes lado a lado: `b2g seed --preview --batch config/variantes.tsv --json` (TSV con
  `label`, `query`, `types`, `languages`, `min_year`…; listas con `|`). Cuesta lo mismo que
  un preview por fila: razona la query con `--offline` antes de gastar cuota.
- Juzgar → refinar (2–4 iteraciones, todas en la bitácora con su universo). Si el universo
  supera `--max-results`, la siembra va a ser una muestra: sube el tope o acota, y regístralo.

**Checkpoint 1**: la ecuación final (y su universo) la aprueba el usuario. Guárdala en
`config/` y registra tipos, idiomas y años en `metodo.yaml`.

## El pipeline (por nodo)

Todo se ejecuta **desde la carpeta de la investigación** (`cd <investigación>`).

```bash
# 1-4  corpus y red (bib2graph nativo)
b2g init <investigación> && cd <investigación>          # o, en una carpeta existente: b2g init .
b2g seed --equation "<v-final>" --label v-final --type article,review --email <email-del-usuario> --max-results 400
#   varias ecuaciones (ES/PT, pilares): una seed por ecuación, en serie, cada una con su --label
b2g status                                       # salud: % con refs/abstract/DOI, % en la red, idiomas, duplicados
#   (opc.) completar faltantes: b2g hydrate --preview → b2g hydrate --missing abstract,references
#   (opc.) versiones del mismo trabajo (preprint vs publicado): revisar y aplicar
b2g curate dedup --preview
b2g curate dedup --apply
#   (opc.) base intelectual que falta: b2g read refs --top 30 → candidatos al estrato dirigido
#   (opc.) curación: b2g curate dump (trae abstract, topics, tags) → editar → b2g curate apply
#          o por regla: b2g curate reject --query … | b2g curate filter --exclude-type "<tópico>"
#   (opc.) capas: b2g curate tag --tag nucleo --ids <id> … (o un selector: --query, --year-gte…)
#   (opc.) chaining: b2g chain --direction forward --budget 200
b2g build --scope active --min-weight 1          # scope/min-weight = metodo.yaml (corpus.*)
#   con capa: b2g build --scope active --tag nucleo --min-weight 1   (corpus.etiqueta: nucleo)
b2g export --format csv --fields label,title,year,n_references,cited_by_count,doi,is_seed,curation_status,community,degree_centrality,intra_community_pagerank
b2g export --format arrow --scope active --no-network --out-dir analisis/_b2g
b2g status --json > analisis/_b2g/status.json    # ecuaciones, total y bloque health

# 5-6  partición canónica + evidencia + gate + centralidad
uv run scripts/a_clustering.py .
#   exit 0 → válida.  exit 3 → INVÁLIDA: NO muestrear → protocolo (abajo).
#   CHECKPOINT 2: leer analisis/comunidades_resumen.json, nombrar cada corriente y validarlo.

# 7  muestreo estratificado (+ dirigido)
#   (opc.) dirigido por etiqueta (muestreo.dirigido.etiqueta: dirigido):
#   b2g curate tag --tag dirigido --ids <id> …
#   b2g export --format arrow --scope active --tag dirigido --no-network --out-dir analisis/_b2g/tag-dirigido
uv run scripts/b_muestreo.py .                   # se niega si la partición es inválida

# 8  extracción bibliotecaria
uv run scripts/c_fetch_abstracts.py .            # → muestra_datos.json (+ % abstract)
#   AUTORAR analisis/extracciones.json: el LLM LEE cada abstract (en lotes si hace falta,
#   subagentes en foreground) y escribe, por id, los campos de esquema-extraccion.yaml.
#   Sin abstract → ficha title-only, confianza ≤ 0.3, evidencia null.
uv run scripts/c_extraccion.py .                 # → fichas.jsonl (valida cobertura)
#   CHECKPOINT 3: mostrar cobertura y 3-4 fichas de ejemplo.

# 9  síntesis PID+T
#   AUTORAR analisis/pidt.json (ver abajo) referenciando paper_id de fichas.jsonl.
uv run scripts/d_pidt.py .                       # valida (sin papers fantasma)
#   CHECKPOINT 4: corrientes, tensiones y vacíos con el usuario.

# 10 snapshot y reporte
b2g snapshot create --label informe-v1           # OBLIGATORIO antes del informe; nunca pisa
uv run scripts/e_reporte.py .                    # → reporte/estado-del-arte.{md,html}
#   CHECKPOINT 5: el usuario revisa el reporte local. No se publica en ningún servicio.
```

Lecturas rápidas de bib2graph que ayudan a interpretar (no reemplazan a los scripts):

- `b2g read top --by-community --k 5` — top de cada comunidad Louvain del último build, por
  PageRank intra-comunidad. Útil antes de A para ver si hay corrientes reconocibles, y en el
  checkpoint 2 para contrastar con la partición canónica (`comparacion_b2g` en la evidencia).
- `b2g read refs --top 30` — **canon consolidado** (base intelectual): las referencias más
  citadas por el corpus que **no** están en él. Candidatas naturales al estrato dirigido:
  `b2g chain --direction backward --materialize --min-scent 5` las incorpora, y luego
  `b2g curate tag --tag dirigido --ids …` las marca (entran aunque queden fuera de la red).
- `b2g status --json` — el bloque `health` (cobertura de abstract/DOI/referencias, idiomas,
  duplicados probables) va al reporte como limitación; si hay muchos duplicados probables,
  `b2g curate dedup` antes del build.

| Checkpoint | Después de | Qué mostrar | Qué decide el usuario |
|---|---|---|---|
| 1 | ecuación | universo, top títulos, ruido | ecuación final |
| 2 | `a_clustering` | veredicto, Q/z/ARI, comunidades con nombres propuestos | nombres; remedio si es inválida |
| 3 | extracción | cobertura de abstract, fichas de ejemplo | si se amplía la muestra o el dirigido |
| 4 | `d_pidt` | corrientes, tensiones, vacíos | la síntesis |
| 5 | `e_reporte` | reporte md/html | cierre |

## Partición canónica (una sola)

`b2g build` ya trae una partición (Louvain, columna `community` de `nodos.csv`). La skill
**no deja dos particiones conviviendo**: `metodo.yaml → clustering.particion` decide cuál es
LA del informe.

- `leiden_barrido` (default) — **reemplaza** la de b2g. Barrido multisemilla: para cada γ en
  `resoluciones`, `n_semillas` corridas de Leiden. **Criterio pre-registrado: máxima Q
  ponderada mediana entre los γ con ARI mediano ≥ `ari_min_mediano` (0.9)**; la partición es la
  medoide (la más parecida a las demás). Se guarda algoritmo, γ, semilla y hashes en
  `analisis/particion_canonica.json`.
- `b2g_louvain` — **reutiliza** la de b2g (y se evalúa igual contra el gate).

En ambos casos `clusters.csv` conserva `community_b2g` como referencia y la evidencia reporta
el ARI entre ambas. Q siempre **ponderada** (la `.modularity` de leidenalg subestima: 0.49 vs
0.70 en un corpus real).

## Protocolo cuando el clustering es malo (gate)

`a_clustering.py` declara la partición **inválida** si falla cualquiera de los umbrales de
`clustering.umbrales`: Q ponderada < 0.3, p vs nulo ≥ 0.05, ARI < 0.9, cluster mayor > 50 % de
los nodos, o < 2 comunidades. Entonces sale con código 3, imprime un **diagnóstico
cuantitativo de remedios** (con el comando exacto de cada uno) y `b_muestreo.py` se niega a
muestrear. No muestrees "de todos modos":

1. **Subir `--min-weight`** (2 o 3) en `b2g build` y registrar `corpus.min_weight`.
2. **Normalizar el acople** (`red.normalizacion: salton | asociacion`): neutraliza libros y
   handbooks con cientos de referencias que pegan todo con todo (Salton usa `n_references`
   de `nodos.csv`).
3. **Restringir a lo curado**: rechazar ruido (`b2g curate reject …`, `b2g curate dedup
   --apply`), `b2g build --scope accepted` (`corpus.scope: accepted`) o construir solo una capa
   (`b2g build --tag nucleo`, `corpus.etiqueta: nucleo`).
4. **Cambiar de red** (co-citación: `b2g chain --direction forward` + build, `red.tipo:
   cocitation`) o **revisar la ecuación**.
5. Si nada alcanza: el corpus **no tiene** estructura de comunidades. Reporta descriptivos sin
   muestreo estratificado; es un resultado.

Cada intento va a la bitácora (qué remedio, qué métricas). Pasar "al límite" queda marcado en
el reporte. Solo si el usuario lo decide explícitamente: `uv run scripts/b_muestreo.py .
--aceptar-particion-debil "<justificación>"` (queda escrito en el reporte como advertencia).

## Curación y muestreo

- Los rechazados **nunca** entran: `build --scope active` los saca de la red y los scripts los
  filtran igual por `curation_status` (aunque el build se haya hecho con otro scope).
- Versiones del mismo trabajo: `b2g curate dedup --apply` antes del build (rechaza las no
  canónicas con la nota `duplicado_de:<id>`); el muestreo además deduplica por título+año.
- Muestreo = comunidad × terciles de centralidad, proporcional con piso (parámetros en
  `muestreo.*`).
- **Estrato dirigido** (`muestreo.dirigido`): lecturas deliberadas fuera del azar —clásicos,
  metaanálisis, revisiones, obras fuera de la red— por `etiqueta` (`b2g curate tag`, el camino
  preferido: queda en el store y viaja en el snapshot), `ids_csv` y/o `patron_titulo`. Quedan
  como estrato propio con su motivo. Si el usuario quiere leer algo más, va **aquí**, no
  agregado a mano a las extracciones (c_extraccion avisa extracciones fuera de la muestra).

## Los pasos autorados (dónde se juega la calidad)

- **`extracciones.json`** — `{paper_id: {problema, claim, metodo, evidencia, constructos,
  limitaciones, postura_valores, se_relaciona_con, confianza_extraccion}}`. Lee de verdad cada
  abstract; confianza honesta; ruido de dominio se extrae igual y se anota en `limitaciones`.
- **`pidt.json`** — forma exacta (copia y edita `assets/pidt.ejemplo.json`; tabla de claves
  en `reference/pipeline.md` §Esquema de pidt.json):
  - `corrientes {"k": nombre}` (**obligatoria**; `k` = nº de comunidad como texto), opcional
    `corrientes_cortas {"k": rótulo corto}` (leyendas);
  - `redundancia [{tema, descripcion, corrientes, papers}]`;
  - `unicidad {"k": {aporte, papers}}` (un **objeto** por corriente, no una lista);
  - `sinergia [{tema, descripcion, corrientes, papers}]`;
  - `tensiones [{tension, polo_a {tesis, corrientes, papers}, polo_b {…}, relevancia}]`;
  - `vacios [str]`, `narrativa`, y opcionales `nodo`, `pregunta`, `mapa_campo`,
    `etiqueta_relevancia`.

  `papers` = `paper_id` de `fichas.jsonl`. `d_pidt.py` valida la forma y lista todos los
  errores juntos. **Las tensiones son el entregable**: exhíbelas, no las cierres.

## Aprendizajes / gotchas

- Cobertura de abstract típica 66–85 %; trabaja con lo que hay (`status --json → health`).
- Q ponderada alta **no alcanza**: en un corpus real (Q_w 0.585) el 85 % de los nodos caía en
  un solo cluster y el nulo daba p = 1 (el 1 % de las aristas cargaba el 67 % del peso: libros
  con cientos de referencias). Por eso el gate mira también el tamaño del cluster mayor.
- Con `b2g build --min-weight 2` una red de acople rala puede pasar de inestable (ARI 0.85) a
  estable (ARI 0.97) perdiendo ~20 % de nodos periféricos: anota la pérdida.
- Español subrepresentado aun con es+en; para producción regional, sembrar además desde `.bib`
  en español (`b2g seed --from-bib x.bib --resolve`) o con `--source doaj`.
- Forward chaining y corpus grandes tardan: ejecútalos en segundo plano con `--budget`.
- Delegación en subagentes: oleadas pequeñas, en foreground, que paren y reporten ante un límite.

## Comandos usados (verificados con `--help`)

| Comando | Para qué |
|---|---|
| `b2g init <dir>` / `b2g init .` | crear/adoptar la investigación |
| `b2g seed --equation … [--preview] [--offline] [--native] [--email] [--max-results] [--min-year] [--max-year] [--exclude] [--type] [--language] [--label]` | sembrar / calibrar (universo y top 10) |
| `b2g seed --preview --batch variantes.tsv [--windows 2016,2022]` | comparar variantes de la ecuación |
| `b2g seed --from-bib x.bib --resolve` | sembrar desde BibTeX |
| `b2g chain --direction forward\|backward\|both [--preview] [--budget] [--scope]` | chaining (reemplaza al viejo `enrich`) |
| `b2g chain --direction backward --materialize --min-scent N` | incorporar el canon citado como candidatos |
| `b2g status` / `b2g validate` | salud del corpus (`health`) / consistencia del store |
| `b2g hydrate --missing abstract,references [--preview]` | completar faltantes (también `type,cited_by_count` en stores migrados) |
| `b2g curate dump\|apply\|accept\|reject\|filter` | curación (dump con abstract y tópicos; `--exclude-type` por tópico) |
| `b2g curate dedup --preview` / `b2g curate dedup --apply` | versiones del mismo trabajo |
| `b2g curate tag --tag X --ids … [--remove]` | capas y estrato dirigido |
| `b2g build --scope active\|accepted\|all\|seeds --min-weight N [--tag X]` | redes |
| `b2g export --format csv --fields …` | red con comunidad y metadatos por nodo → `exports/<red>/` |
| `b2g export --format arrow --scope active --no-network --out-dir … [--tag X]` | corpus completo para los scripts |
| `b2g status --json` | ecuaciones, conteos y bloque `health` |
| `b2g read top --by-community --k N`, `b2g read refs --top N`, `b2g read list\|show\|stats` | lectura (`read stats --group-by label\|type\|venue\|language`) |
| `b2g snapshot create --label <nombre>` | congelar el corpus antes del informe (nunca pisa) |
| `b2g skill add --skill mapeo-estado-arte [--force]` | instalar/refrescar esta skill |

## Referencia

- `assets/metodo.yaml` — parámetros (única fuente de verdad).
- `assets/esquema-extraccion.yaml` — esquema de la ficha.
- `assets/pidt.ejemplo.json` — `pidt.json` de ejemplo (forma válida para `d_pidt.py`).
- `reference/pipeline.md` — detalle de método de cada artefacto.
- `scripts/*.py` — artefactos A–E + `_comun.py`; `uv run scripts/<script> --help`.
