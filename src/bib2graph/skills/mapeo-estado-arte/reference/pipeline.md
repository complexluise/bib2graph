# Detalle metodológico de los artefactos A–E

Todos los parámetros viven en `config/metodo.yaml` (los scripts lo leen y registran su
sha256). La frontera con bib2graph es siempre un **archivo** exportado por la CLI (los
comandos se ejecutan desde la carpeta de la investigación):

| Archivo | Comando | Lo usan |
|---|---|---|
| `exports/<red>/{nodos,aristas}.csv` | `b2g build --scope … --min-weight … [--tag …]` + `b2g export --format csv --fields label,title,year,n_references,cited_by_count,doi,is_seed,curation_status,community,degree_centrality,intra_community_pagerank` | A (comunidad Louvain, título completo, nº refs para Salton, citas), E |
| `analisis/_b2g/corpus.arrow` | `b2g export --format arrow --scope active --no-network --out-dir analisis/_b2g` | B (dirigido), C (abstract, autores, venue, idioma); A solo si `nodos.csv` no trae `title`/`n_references` |
| `analisis/_b2g/tag-<etiqueta>/corpus.arrow` | `b2g curate tag --tag <etiqueta> --ids …` + `b2g export --format arrow --scope active --tag <etiqueta> --no-network --out-dir analisis/_b2g/tag-<etiqueta>` | B (estrato dirigido por etiqueta) |
| `analisis/_b2g/status.json` | `b2g status --json > analisis/_b2g/status.json` | E (ecuaciones, total, proveedores, bloque `health`: cobertura, idiomas, duplicados probables) |
| `snapshots/<label>/manifest.json` | `b2g snapshot create --label …` | E (precondición; nunca pisa uno anterior) |

Nunca se abre `library.duckdb`. `_comun.py` centraliza: UTF-8 en stdout, lectura de
`metodo.yaml` (con defaults), lectura de `nodos.csv`/arrow/status y llamada a la CLI (`B2G_CMD`
permite apuntar a otro ejecutable, p. ej. `uv run --project env b2g`).

Dependencias: cada script las declara en un bloque PEP 723 (`uv run scripts/x.py .` las
resuelve solo). Son las mismas del extra `bib2graph[mapeo]`; un test del repo exige que ambas
listas coincidan.

## Artefacto A — `a_clustering.py`

1. **Curación**: descarta `curation_status == rejected`; con `corpus.scope: accepted` se queda
   con semillas + aceptados. Se registra cuántos se descartaron.
2. **Red**: aristas con peso ≥ `corpus.min_weight`. Normalización opcional:
   - `salton`: w / √(refs_i · refs_j) (`n_references` de `nodos.csv`);
   - `asociacion`: w · 2W / (s_i · s_j) (fuerza nodal).
3. **Barrido multisemilla pre-registrado**: para cada γ en `resoluciones`, `n_semillas` corridas
   de Leiden `RBConfigurationVertexPartition`. Por γ: Q ponderada mediana, ARI mediano/mínimo
   entre pares de semillas, nº de comunidades ≥ `min_tamano_cluster`, fracción del cluster mayor.
   Se elige el γ de **máxima Q mediana entre los que tienen ARI mediano ≥ `ari_min_mediano`**;
   la partición canónica es la **medoide** (mayor ARI medio con las demás semillas). Si ningún γ
   es estable, la partición es inválida. Un γ **degenerado** (todas las semillas dan una sola
   comunidad, típico de γ bajos con acople normalizado) queda marcado `degenerada: true` en el
   barrido y no es candidato ni cuenta para el "máximo observado" (entre dos particiones
   triviales el ARI es 0/0: se toma 1 si son idénticas, como scikit-learn, nunca `nan`).
   Con `particion: b2g_louvain` se usa la columna `community` del build de b2g.
4. **Q ponderada** siempre con `igraph.Graph.modularity(membership, weights="weight")` (γ = 1),
   comparable entre γ y entre particiones.
5. **Nulo**: 100 grafos con `rewire(10·|E|)` (preserva grados) y pesos permutados; Leiden con el
   mismo γ; z y p empírico (una cola).
6. **Gate** (`clustering.umbrales`): Q ≥ q_min, p < p_max, ARI ≥ ari_min, cluster mayor ≤
   max_frac_cluster_mayor, k ≥ min_comunidades. Si falla → `veredicto.valida = false`, se
   calcula un **diagnóstico de remedios** (min-weight +1/+2, otras normalizaciones, solo
   aceptados; sin nulo, para orientar) y exit 3.
7. **Centralidad intra-comunidad**: PageRank (ponderado) + betweenness (distancia = 1/peso),
   normalizadas [0,1] por comunidad; compuesta = promedio. Micro-clusters → −1.

Salidas: `clusters.csv` (incluye `community_b2g`, `curation_status`, `cited_by_count` si el
export lo trae, título completo), `clustering_evidencia.json`, `particion_canonica.json`,
`comunidades_resumen.json` (top-8 por centralidad, insumo para nombrar corrientes).

## Artefacto B — `b_muestreo.py`

- Gate: si `veredicto.valida` es false, exit 3 salvo `--aceptar-particion-debil "<motivo>"`.
- Estrato primario comunidad (proporcional con piso), secundario terciles de centralidad.
- Dedup por título normalizado + año (red de seguridad; el dedup de fondo es
  `b2g curate dedup --apply` antes del build). Nunca rechazados.
- Estrato **dirigido**: `muestreo.dirigido.etiqueta` (papers con esa etiqueta de `b2g curate
  tag`), `ids_csv` (columna `id` o `doi`, opcional `motivo`) y/o `patron_titulo` (regex) sobre
  el corpus arrow — incluye papers fuera de la red (comunidad −1). Tope `max`; prioridad a las
  listas explícitas (etiqueta, CSV).
- Salidas: `muestra.csv`, `muestra_meta.json` (parámetros, asignación, semilla, dup descartados,
  justificación si se aceptó una partición débil).

## Artefacto C — extracción bibliotecaria

1. `c_fetch_abstracts.py`: toma abstract, título completo, autores, venue, idioma y nº de
   referencias del arrow (una sola exportación; antes eran N llamadas a `read show`, ~10× más
   lento). Fallback a `b2g read show` si no hay arrow. `citas_openalex` sale de la columna
   `cited_by_count` del arrow (citas globales del proveedor, no `len(cited_by_id)`) y, si falta, de
   `nodos.csv` (vía `clusters.csv`); `work_type` va a la ficha. En un store que viene de una versión
   anterior están vacías hasta `b2g hydrate --missing type,cited_by_count`.
2. **Autoría** (`extracciones.json`): el LLM lee cada abstract. Sin abstract → title-only.
3. `c_extraccion.py`: valida cobertura, confianza en [0,1], campos del esquema, avisa
   extracciones fuera de la muestra y fichas sin abstract con evidencia → `fichas.jsonl`.

## Artefacto D — PID+T

Marco analítico ADAPTADO (no la PID formal de Williams & Beer); declararlo. `d_pidt.py` valida
que todo `paper_id` citado (redundancia, unicidad, sinergia, tensiones) esté en `fichas.jsonl` y
que toda corriente citada tenga nombre; renderiza `pidt_narrativa.md`. El rótulo de la
relevancia sale de `pidt.json → etiqueta_relevancia` o `metodo.yaml → proyecto.etiqueta_relevancia`.
Si `pidt.json` no respeta el esquema, `d_pidt.py` lista **todos** los errores juntos (sin
traceback) y no escribe nada.

### Esquema de `pidt.json`

Lo autora el LLM/investigador en `analisis/pidt.json`. Ejemplo completo y válido:
`assets/pidt.ejemplo.json`. Las claves de corriente son los números de comunidad de
`clusters.csv` **como texto** (`"0"`, `"1"`…); todo `papers` cita `paper_id` de
`fichas.jsonl`.

| Clave | Tipo | Obligatoria | Contenido |
|---|---|---|---|
| `corrientes` | `{k: str}` | **sí** | nombre de cada corriente (una por comunidad) |
| `corrientes_cortas` | `{k: str}` | no | rótulo corto para leyendas de figuras |
| `redundancia` | `[{tema, descripcion, corrientes, papers}]` | no (lista) | consenso entre corrientes; `tema` obligatorio |
| `unicidad` | `{k: {aporte, papers}}` | no (objeto) | aporte distintivo de cada corriente; `aporte` obligatorio |
| `sinergia` | `[{tema, descripcion, corrientes, papers}]` | no (lista) | lo que emerge de cruzar corrientes |
| `tensiones` | `[{tension, polo_a, polo_b, relevancia}]` | no (lista) | `polo_a`/`polo_b` = `{tesis, corrientes, papers}`; `tension` y `tesis` obligatorias; `relevancia` opcional |
| `vacios` | `[str]` | no | vacíos detectados |
| `narrativa` | `str` | no | texto integrador |
| `nodo`, `pregunta`, `mapa_campo` | `str` | no | título, pregunta orientadora y párrafo del mapa (si faltan, salen de `metodo.yaml`) |
| `etiqueta_relevancia`, `advertencia_metodologica` | `str` | no | rótulos del reporte |

Tolerancias (se normalizan solas): `unicidad` como lista `[{corriente, aporte, papers}]`;
`idea` como sinónimo de `tema` (y de `aporte` en unicidad); `corrientes`/`papers` como un
solo valor en vez de lista; números de corriente como enteros.

## Artefacto E — `e_reporte.py`

Precondición: snapshot (si no, se niega; `--sin-snapshot` lo deja escrito) y los artefactos
A–D (`clusters.csv`, `clustering_evidencia.json`, `muestra.csv`, `fichas.jsonl`, `pidt.json`
y `pidt_narrativa.md` de `d_pidt.py`): si falta alguno, sale con un mensaje que dice qué
script lo produce. Todos los scripts hacen lo mismo con sus entradas. Figuras:
1. red por comunidad — paleta sin reciclar (tab10 ≤ 10, tab20 ≤ 20, HSV áureo > 20) y rótulo
   `Ck` sobre cada comunidad; leyenda con saltos de línea o `corrientes_cortas`;
2. tamaño y muestreo (estratificado vs dirigido); 3. centralidad con muestreados;
4. evolución temporal; 5. espectro de tensiones.

Todo el texto sale de los datos: idiomas y chaining (`metodo.yaml`), total y ecuaciones
(`status.json`), Q/z/ARI/cluster mayor (evidencia, con nota "al límite" si algún criterio pasa
por poco, o advertencia si no pasa), % de abstract (fichas), idiomas reales y salud del corpus
(`status.json → health`; si falta, idiomas del arrow), snapshot (manifest y su `--label`), hashes de `metodo.yaml` y de los scripts (avisa si se corrieron desde fuera
de la investigación). Autoría solo si `proyecto.autoria` está declarada. Salida:
`reporte/estado-del-arte.md` + `reporte/estado-del-arte.html` (autónomo, imágenes embebidas).

## Escalar a varios nodos

1. Fase 0: `config/metodo.yaml` común + scripts copiados. 2. Nodo piloto de punta a punta.
3. Reconciliar el protocolo (cambios a `metodo.yaml` → bitácora). 4. Escalar: mismo pipeline,
cambia la ecuación; `config/nodos.yaml` con el estado de cada nodo; seeds en serie.
