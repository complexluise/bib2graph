# bib2graph

> De una búsqueda bibliográfica a **redes de citación reproducibles** — una biblioteca de literatura que curas tú, sin servidores ni hojas de cálculo.

**Un antídoto al sesgo del *related work* escrito de memoria.** Cuando armas la revisión
de literatura recordando papers, repites lo que ya conoces y dejas por fuera lo que no.
bib2graph convierte una búsqueda en un **corpus + redes de citación + un orden de lectura
priorizado** —deterministas, reproducibles y con procedencia—. **Te lleva hasta la lectura
y se detiene ahí:** no interpreta, no gestiona tu investigación ni usa IA; el juicio queda en tus manos.

[![PyPI](https://img.shields.io/pypi/v/bib2graph)](https://pypi.org/project/bib2graph/)
[![Python](https://img.shields.io/pypi/pyversions/bib2graph)](https://pypi.org/project/bib2graph/)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)](LICENSE)
[![CI](https://github.com/complexluise/bib2graph/actions/workflows/ci.yml/badge.svg)](https://github.com/complexluise/bib2graph/actions/workflows/ci.yml)

**bib2graph** toma una ecuación de búsqueda (o un archivo `.bib`, una lista de DOI, un grupo de
autores o una institución), arma un corpus de papers desde [OpenAlex](https://openalex.org), te deja
**curarlo** y lo proyecta a **redes bibliométricas** listas para analizar en Gephi, Python o donde
quieras: acoplamiento bibliográfico, co-citación, co-autoría, colaboración institucional y
co-ocurrencia de keywords.

El corpus **persiste y crece** entre sesiones, y el resultado es **reproducible**: mismo input,
mismas redes.

> ⚠️ **Alpha.** Mientras la versión sea `0.x`, la API puede cambiar entre releases menores.
> Úsalo para explorar y validar, no como dependencia estable de producción todavía.

📖 **Documentación completa:** <https://complexluise.github.io/bib2graph/>

## Instalación

Necesitas **Python ≥ 3.11**. Recomendamos [**uv**](https://docs.astral.sh/uv/) para gestionar el entorno:

```bash
uv tool install bib2graph   # solo el CLI `b2g`, disponible en todo el sistema
uv add bib2graph            # como librería, dentro de tu proyecto
```

También funciona con pip:

```bash
pip install bib2graph
```

Extras opcionales: `bib2graph[bibtex]` para sembrar desde archivos BibTeX y `bib2graph[mapeo]`
para los scripts de la skill `mapeo-estado-arte` (p. ej. `uv tool install "bib2graph[bibtex]"`).

**Actualizar:** `uv tool upgrade bib2graph` (o `pip install -U bib2graph`). Si la versión nueva
cambia el formato de la biblioteca, el primer comando que la abre **guarda un respaldo** junto al
archivo y luego la migra (detalle en la [guía de instalación](docs/getting-started/installation.md)).

> **Sin acceso a OpenAlex** (sandbox, allowlist de dominios): `b2g seed --from-bib refs.bib` funciona
> sin red, pero deja un corpus de **solo metadatos** (sin `source_id`): `chain` trae 0 y `build` da
> redes vacías. Para forrajear y graficar hay que resolver los DOI contra `api.openalex.org`
> (`b2g seed --from-bib refs.bib --resolve`), así que el `.bib` necesita el campo `doi`.

## Inicio rápido

De una ecuación de búsqueda hasta un orden de lectura, sin escribir código:

```bash
b2g init mi-investigacion
cd mi-investigacion

b2g seed --equation '"circular economy"' --preview                  # 0. calibra: universo y top 10, sin sembrar
b2g seed --equation '"circular economy"' --min-year 2015 --max-results 200   # 1. corpus desde OpenAlex
b2g chain --direction both --max-candidates 300 --budget 200        # 2. barrido siguiendo citaciones
b2g status                                                          #    salud del corpus y próximo paso
b2g curate dump                                                     # 3. curas tú: revisa exports/curacion.csv…
b2g curate apply exports/curacion.csv                               #    …y aplica tus decisiones
b2g build                                                           # 4. construye las redes
b2g read top --by-community                                         #    → orden de lectura por comunidad
b2g export --format graphml                                         #    → redes en GraphML para Gephi
```

Ese es el hilo completo: **calibrar → sembrar → barrer → curar → redes → lectura dirigida.**
La escritura de tu revisión narrativa queda de tu lado. Cada comando acepta `--json` para
orquestarlo desde scripts o agentes. Lista completa: `b2g --help` o la
[referencia del CLI](docs/reference/cli.md).

Sin API key, OpenAlex corta rápido las corridas largas: configura `OPENALEX_API_KEY` (gratis) y
pasa `--email` a los comandos que usan la red. Detalle en el
[quickstart](docs/getting-started/quickstart.md).

### Con un agente de código: pídele que lo use

La forma más simple de usar bib2graph es **pedirle a un agente (Claude Code, OpenCode) que lo use
por ti**. bib2graph trae **skills** que entrevistan tu pregunta de investigación y ejecutan el
ciclo completo (calibrar → sembrar → salud → curar → redes → leer → exportar) con puntos de control:

```bash
uv tool install bib2graph
b2g skill add                 # instala la skill bib2graph en ~/.claude/skills/bib2graph/
b2g skill add --skill all     # …o las dos skills (bib2graph + mapeo-estado-arte)
```

Después, en Claude Code: *"usa bib2graph para armar la red de citación de estos papers…"*. Las
skills viajan **dentro del mismo paquete** que el CLI, así que **siempre están al día con tu
versión** de bib2graph. Usa `--project` para instalarlas solo en el proyecto actual y
`--provider opencode` para OpenCode (`b2g skill providers` lista las opciones).

- La skill **`bib2graph`** es **solo texto markdown** (`SKILL.md` + `reference/*.md`): sin código
  ejecutable, scripts, hooks ni dependencias.
- La skill **`mapeo-estado-arte`**, para un **estado del arte defendible** (partición por
  comunidades con evidencia, muestreo estratificado, síntesis de tensiones y reporte local
  md/html), trae además scripts Python (A–E) que `skill add` **no ejecuta**: se copian a tu
  investigación y se ejecutan con `uv run scripts/<x>.py .` (cada script declara sus dependencias;
  también están en el extra `bib2graph[mapeo]`).

`b2g skill add` solo copia esos archivos desde el paquete instalado (sin descargas); puedes
auditarlos antes en `src/bib2graph/skill/` y `src/bib2graph/skills/`.

### Desde Python

```python
from pathlib import Path
from bib2graph import OpenAlexSource, DuckDBStore, Networks, GraphMLExporter

corpus = OpenAlexSource().seed('"circular economy"').corpus
store = DuckDBStore(Path("biblioteca.duckdb"))
store.persist(corpus)

for red in Networks.quick(store.load()):
    GraphMLExporter().export(red.graph, red.metrics, out_dir=Path(f"redes/{red.spec.kind}"))
```

## Qué hace

- **Calibra antes de sembrar:** `seed --preview` muestra la query traducida, el universo de
  resultados, conteos por ventana de años y el top 10 por citas, sin tocar el corpus; `--batch`
  compara varias ecuaciones de un TSV.
- **Siembra** desde una ecuación (OpenAlex por defecto; también Semantic Scholar y DOAJ con
  `--source`), un archivo BibTeX, una lista de DOI/arXiv/citas (`--from-list`), un grupo de
  autores (`--authors`) o una institución (`--institution`).
- **Completa lo que falta** con `b2g hydrate` (abstract, referencias, autores, tipo de obra,
  citas…), sin pisar lo que ya tienes, con tope de requests (`--budget`).
- **Expande** el corpus siguiendo citaciones, con candidatos rankeados por estructura — sin IA.
  `chain --budget` corta limpio y la siguiente corrida retoma el forward donde quedó; `read refs` muestra la
  base intelectual que el corpus cita y `chain --materialize` la incorpora.
- **Panel de salud** en `b2g status`: cobertura de referencias, abstract y DOI, versiones
  duplicadas probables y qué papers aportan a cada red.
- **Curas tú:** aceptar/rechazar papers por id o por selector, filtros PRISMA, detección de
  versiones del mismo trabajo (`curate dedup`), etiquetas o capas propias (`curate tag`) y
  decisiones en lote desde CSV (separado por `,`, `;` o tabulador).
- **5 redes bibliométricas:** acoplamiento, co-citación, co-autoría, instituciones, co-keywords,
  también sobre redes densas; lectura por comunidad con `read top --by-community`.
- **Biblioteca persistente** (DuckDB 1.x o 2.x) que crece entre sesiones, con respaldo automático
  antes de cada migración de formato.
- **Reproducible:** mismo corpus → mismas redes y comunidades (hash de contenido).
- **Dos interfaces:** CLI scriptable (`b2g`, salida `--json`) y librería de Python.
- **Exporta** redes a GraphML/CSV (con comunidad, metadatos y etiquetas por nodo; `--fields`
  elige las columnas) para Gephi, Cytoscape o networkx, y el corpus a Arrow o BibTeX.

## Cómo se construye (y la IA)

bib2graph se desarrolla **con la IA en el lazo**: una persona plantea el problema, decide y
**aprueba cada cambio**; modelos de IA implementan el código, los tests y la documentación bajo
esa dirección. **El producto en sí no usa IA generativa** — el ranking del forrajeo es estructura
bibliométrica determinista (acoplamiento, co-citación, centralidad), sin LLM ni embeddings, y la
curación es 100 % humana. El detalle está en [`AI_DISCLOSURE.md`](AI_DISCLOSURE.md).

## Documentación

- **[Sitio de documentación](https://complexluise.github.io/bib2graph/)** — instalación, quickstart,
  tutorial y guías paso a paso.
- **[Guías](docs/guias/index.md)** — ecuación de búsqueda, forrajeo, curación PRISMA, lectura de
  redes y reporte.
- **[Referencia de la API](docs/API.md)** — contratos públicos de la librería y el CLI.
- **[Arquitectura](docs/ARCHITECTURE.md)** — cómo está construido por dentro.
- **[Decisiones de diseño](docs/decisiones/README.md)** — los ADR, para quien quiera el porqué.
- **[Guía de contribución](CONTRIBUTING.md)** — entorno de desarrollo, convenciones, cómo aportar.
- **[Changelog](CHANGELOG.md)** — qué cambió en cada versión y cómo actualizar.

## Licencia

[GPL-3.0-or-later](LICENSE) — software libre con copyleft fuerte: cualquier derivado que se
distribuya debe seguir siendo libre y de código abierto. Es deliberado: esta herramienta queda
para la comunidad y no puede cerrarse en un producto propietario.

Copyright (C) 2026 Equipo bib2graph (complexluise).
