# Lectura e interpretación: de la red al sentido

> **bib2graph forrajea; el LLM interpreta; el investigador decide.**

## Qué aporta el agente (y qué no)

Lo que más valor dio en uso real, en este orden:

1. **Caracterizar las comunidades desde el contenido** (leyendo abstracts), no
   desde el tamaño ni las keywords. En un caso, la lectura mostró que el campo
   se organizaba por aplicaciones disciplinares y no por la división filosófica
   que el usuario suponía.
2. **Tensiones reales**: posturas opuestas sobre el mismo punto, citadas a los
   papers que las sostienen.
3. **Recomendaciones de lectura**: 3–5 papers para empezar, con el porqué.

No lo reemplaces con etiquetado por regex, "ideas nucleares" inferidas del
título ni puntajes inventados: el primer informe de ese tipo fue rechazado por
el usuario. Python sirve para **extraer y graficar**; el razonamiento sobre el
contenido es tuyo, y cada afirmación tiene que poder rastrearse a un abstract.

Orden correcto: comunidades (bib2graph) → **leer abstracts** → caracterizar →
tensiones → síntesis. No caracterices antes de leer.

## Leer sin abrir `library.duckdb`

| Necesito | Comando |
|---|---|
| Centrales con título y comunidad | `b2g read top --top 20 --json` (`central[].community`) |
| Top de **cada comunidad** (para caracterizarlas) | `b2g read top --by-community --k 5 --json` (`by_community[]`, `partition`) |
| Base intelectual (clásicos citados que faltan) | `b2g read refs --top 30` (ver `forrajeo.md`) |
| Cobertura (referencias, abstract, idiomas, duplicados) | `b2g status --json` → `data.health` (ver `curacion.md`) |
| Un paper completo (abstract, autores, refs, procedencia) | `b2g read show --id <id interno, DOI o W…> --json` |
| Buscar por título / filtrar | `b2g read list --query "<texto>"`, `--status`, `--seeds`, `--year`, `--type`, `--tag` |
| Los más citados (citas globales del proveedor) | `b2g read list --sort cited_by_count --limit 20` |
| Distribuciones | `b2g read stats --group-by year` (también `status`, `is_seed`, `language`, `provider`, `type`, `label`) |
| Revistas, autores, instituciones, keywords más frecuentes | `b2g read stats --group-by venue --limit 15` (`author`, `institution`, `keyword`: un paper cuenta una vez por valor) |
| Abstracts, comunidad y métricas de **todos** los papers | `b2g export --format arrow --network-type bibliographic_coupling --json` → `exports/corpus.arrow` |
| Nodos y aristas por red | `b2g export --format csv` → `nodos.csv` / `aristas.csv` por red (`--fields` elige columnas; `abstract` solo si se pide) |
| Resumen por comunidad | `networks/<red>/clusters.csv` (tras `build`) |
| Algoritmo y resolución de la partición | `networks/<red>/metrics.json` |

El `corpus.arrow` trae por paper `title`, `abstract`, `year`, `authors_raw`,
`language`, `references_id`, `cited_by_id`, `work_type`, `cited_by_count`,
`curation_status` y, con red,
`community_id`, `degree_weighted` e `intra_community_pagerank`. El envelope
`--json` del export trae `network_modularity` y `network_communities`. Léelo
con un script guardado en `scripts/` (ver `forrajeo.md` para un ejemplo con
`pyarrow`).

Para leer abstracts en lote sin saturar el contexto:
`b2g export --format csv --fields title,year,community,intra_community_pagerank,abstract`
y, con un script en `scripts/`, parte `nodos.csv` por comunidad en `lecturas/`;
lee comunidad por comunidad, empezando por el top que da `read top --by-community`.

**Una sola partición:** `read top --by-community` usa la partición del último
`b2g build` si está al día (`partition.source: "build"`), la misma del
`nodos.csv`, el GraphML y el Arrow. Si dice `"recomputed"`, el build quedó
viejo o con otro `--scope`: rehaz `b2g build` antes de citar comunidades.

## Partición mala: qué hacer antes de interpretar

Una investigación real se abandonó al llegar a una partición con modularidad
Q = 0,048 y una comunidad con 265 de 310 nodos. No interpretes ni muestrees por
comunidad si la partición no es buena.

Señales de partición mala (en el export arrow de la red de acoplamiento):

- `network_modularity` baja (orientación: < 0,3);
- una comunidad con más de la mitad de los nodos;
- muchas comunidades de 1–2 nodos (aislados).

Protocolo (✋ con el usuario en cada paso):

1. **Saca el ruido:** funde versiones (`b2g curate dedup --apply`), cura y
   construye solo con lo aceptado (`b2g build --scope accepted`) o con una capa
   (`b2g build --scope accepted --tag nucleo`).
2. **Sube el umbral de aristas:** `b2g build --scope accepted --min-weight 2`
   (prueba 2 y 3) y vuelve a exportar para comparar `network_modularity`.
3. **Revisa la deriva** del forward (`forrajeo.md`): si el corpus mezcla
   campos, la partición lo refleja.
4. **Aislados:** papers sin referencias (p. ej. sembrados desde `.bib` sin
   resolver, o de DOAJ) quedan fuera de la red de acoplamiento. `b2g status`
   dice qué % entra a cada red y por idioma; completa con `b2g hydrate
   --missing references` si se puede, y si no, dilo: no los fuerces a una
   comunidad.
5. Si nada de eso alcanza, **dilo con honestidad**: el campo no tiene
   estructura modular con estos datos. Organiza la lectura por centralidad,
   por período (`read stats --group-by year`) o por faceta de la ecuación, y
   no presentes comunidades como si fueran corrientes.

Usa **una sola partición canónica**: la que exporta bib2graph (`community_id`
del Arrow, atributo `community` del GraphML), citando algoritmo y resolución de
`metrics.json`. Si recalculas otra (Leiden, otra semilla), reporta cuál usas y
no mezcles las dos en el mismo informe.

## Redes densas (miles de nodos, cientos de miles de aristas)

- `read top` no calcula métricas que no muestra y, con `--by-community`, reusa
  la partición del build: es la lectura barata. Prefiérela a re-exportar GraphML
  grandes solo para mirar el top.
- En `networks/<red>/metrics.json`, `avg_clustering_method` dice si el
  clustering promedio es `"exact"` o `"approx"` (estimado por muestreo con
  semilla fija, error estándar ≤ 0,0023; `avg_clustering_trials` dice cuántas muestras). Si es aproximado,
  repórtalo así. La partición (Louvain) y el PageRank son exactos.
- `build` de redes grandes puede tardar minutos: ejecútalo en segundo plano con
  log en `logs/` y no lances otro `b2g` mientras tanto.

## Checkpoints de interpretación (✋)

1. Tras `read top`: "¿estos centrales se parecen a tu campo?".
2. Tras revisar la partición: modularidad, tamaños y una etiqueta tentativa por
   comunidad, **antes** de leer a fondo.
3. Tras leer: caracterización de cada comunidad con 2–3 papers de evidencia.
4. Antes de escribir la síntesis: esquema (secciones, tensiones, recomendaciones).
5. Si la lectura sugiere un término mejor o un subcampo: propón mutar la
   ecuación y volver a `seed` (es buen forrajeo, no un error).

## No inventar

Autores, afiliaciones, años, venues y DOIs salen de `read show` o del export.
Si un campo falta, "sin dato". No completes de memoria ni "corrijas" nombres.
Si citas un paper en la síntesis, tiene que estar en el corpus y su `id` tiene
que poder buscarse con `read show`.
