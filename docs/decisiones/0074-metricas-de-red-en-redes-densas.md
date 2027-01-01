# 0074 — Métricas de red en redes densas: clustering aproximado declarado y lecturas sin métricas

- **Estado:** Propuesta
- **Fecha:** 2027-01-01
- **Decidido por:** IA (coder), a partir del DoD de #455; pendiente de validación del PO.
- **Milestone:** 0.18.0.
- **Precisa:** API.md §8 (`network_metrics`), §10 (`Networks.build`) y el contrato de
  `metrics.json` de `b2g build`; `get_network` (B-G2-3).
- **Origen:** [#455](https://github.com/complexluise/bib2graph/issues/455); hallazgo C-1 del QA de
  compatibilidad de stores reales (b2g-qa/04-compat-stores-reales).

## Contexto

En el store real el-niño-godzilla (6603 papers, 3 043 875 aristas de acople, 14 % de densidad),
`b2g build` y `b2g read top` pasaban más de 20 min sin terminar, en 0.17.1 y en `dev`. El perfil del
camino completo sobre una copia del store (sin red):

| Etapa (red de acople) | Antes | Después |
|---|---|---|
| Proyección (pares de papers que comparten refs) | 13–18 s | 8–11 s |
| `nx.average_clustering` | no termina (> 20 min) | 1,4 s (aproximado) |
| Louvain (`python-louvain`) | 64–67 s | sin cambio |
| PageRank intra-comunidad | 7–10 s | sin cambio |
| Escritura GraphML | 86 s | 14 s |

`average_clustering` cuenta triángulos en Python con un costo que crece como Σ grado² (≈ 6·10⁹ en
esa red). Además, `read top` lo calculaba **dos veces** por red (dentro de `Networks.build` y otra
vez en `get_network`) aunque solo usa `degree_centrality`, y con `--by-community` proyectaba la red
central una segunda vez.

La proyección de acople ya no era O(n²) sobre todos los pares (cuenta pares por ítem compartido),
pero lo hacía con un `dict` de tuplas en el intérprete. La escritura GraphML de networkx arma el
árbol XML completo en memoria.

## Decisión

- **D1 — `avg_clustering` exacto bajo un presupuesto; aproximado y declarado por encima.**
  `network_metrics(g, *, exact_clustering_max_work=EXACT_CLUSTERING_MAX_WORK)` calcula el valor
  exacto mientras Σ grado² (`clustering_work(g)`) no supere `10⁸` (~10–15 s). Por encima lo estima
  con `networkx.algorithms.approximation.average_clustering` con `trials = 50 000` y semilla fija
  `0`: determinista (mismo grafo, mismo valor), error estándar ≤ 0,0023. La salida suma
  **`avg_clustering_method`** (`"exact"` | `"approx"`) y, solo si es aproximado,
  **`avg_clustering_trials`**. Las dos claves llegan a `artifact.metrics`, a
  `networks/<kind>/metrics.json` y a `get_network(...)["metrics"]`. `density` y `num_components`
  siguen exactos. Es aditivo: las claves anteriores no cambian de nombre ni de tipo.
- **D2 — Las lecturas no calculan lo que no muestran.** `Networks.build(corpus, spec, *,
  metrics=True)`: con `metrics=False`, `artifact.metrics == {}`. `read top` construye sus redes con
  `metrics=False`, proyecta la red central **una vez** (con `--by-community`, si no hay partición de
  build al día, reusa ese mismo artefacto) y la red de co-citación del bloque `cocitation` se
  construye sin Louvain (solo se leen sus aristas). `get_network` toma las métricas del artefacto en
  vez de recalcularlas. La salida de `read top` no cambia.
- **D2b — `--by-community` no relee el GraphML si la red viva es la del build.** Con la cache al
  día (mismo carril, scope y `corpus_hash`, regla de ADR 0065 D3), si `metrics.json` coincide con la
  red recomputada en nodos, aristas, `clustering`, `resolution` y `scope`, y `clusters.csv` en el
  tamaño de cada comunidad, se usa la red recomputada y `partition.source` sigue siendo `"build"`:
  mismo corpus y misma spec dan el mismo grafo y la misma partición (Louvain sembrado por el
  `corpus_hash`). Si algo no coincide (otro `--min-weight`, otra spec, redes sin `clusters.csv`), se
  lee el GraphML como antes. `nx.read_graphml` tarda ~150 s con 350 MB.
- **D3 — Optimizaciones sin cambio de resultado.** (a) La proyección de acople/co-citación cuenta
  pares con el producto disperso `M·Mᵀ` de `scipy` (ya es dependencia del núcleo): mismas aristas,
  mismos pesos y el **mismo orden de inserción** (del que dependen el orden de nodos y Louvain).
  (b) `GraphMLExporter` escribe por streaming un archivo **idéntico byte a byte** al de
  `nx.write_graphml`; los casos que no cubre (multigrafo, atributos de grafo, tipos sin
  equivalente GraphML) usan `nx.write_graphml`, con su comportamiento y sus errores. Tests de
  equivalencia contra el algoritmo y el escritor anteriores.
- **D4 — Louvain y PageRank quedan como están.** Son la mayor parte del tiempo restante (~65 s y
  ~8 s en el-niño), pero cambiarlos (Leiden, `louvain_communities` de networkx, otra semilla)
  cambia la partición. Si hiciera falta, es otra decisión.

## Alternativas descartadas

- **Umbral por número de aristas.** Es más simple de explicar, pero el costo real es Σ grado²: la red
  de keywords de el-niño (112 K aristas) tarda 10 s y un grafo de 250 K aristas más homogéneo,
  12 s. El presupuesto por Σ grado² mide lo que cuesta.
- **Clustering exacto con álgebra matricial** (diag(A³) densa o dispersa). Exacto y rápido hasta
  ~8 000 nodos, pero necesita una matriz n×n (1 GB a 16 K nodos). El muestreo es O(trials).
- **Omitir `avg_clustering` en redes grandes.** Rompe a quien lee la clave; el aproximado con su
  método declarado conserva el contrato.

## Consecuencias

- En el-niño: `build` termina en 2–3 min y `read top` en ~1,5 min (~2 min con `--by-community`).
  Antes ninguno de los dos terminaba en 25 min.
- Una red que pasa el presupuesto reporta un `avg_clustering` distinto del exacto en el tercer
  decimal, declarado en `avg_clustering_method = "approx"`.
- Benchmark `slow` con una red sintética de ~2,9 M aristas
  (`tests/unit/test_bench_redes_densas_455.py`): ~66 s en la máquina de referencia.
- Pendiente (fuera de este ADR): `export` (y `--by-community` cuando no aplica D2b) sigue leyendo
  `network.graphml` con `nx.read_graphml`, que tarda ~150 s con 350 MB.
