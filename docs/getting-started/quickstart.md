---
title: Quickstart
---

# Quickstart

De una ecuación de búsqueda a un GraphML, sin escribir código.

## El hilo: 5 pasos para no repetir tu related work de memoria

Cuando escribes el *related work* de memoria, repites los papers que ya conoces y
dejas por fuera —sin querer— los que no. bib2graph existe para romper ese sesgo:
convierte tu búsqueda en un corpus, redes de citación y un **orden de lectura**
con procedencia. Te lleva **hasta la lectura** y se detiene ahí; la interpretación
y la escritura quedan en tus manos.

El ciclo de comandos que ves abajo es este hilo, paso a paso:

1. **Lista ingenua → barrido.** Calibras tu ecuación de búsqueda (`seed --preview`: cuánto
   trae y qué trae, sin sembrar) y siembras un primer corpus (`seed`). Después lo expandes
   siguiendo las citaciones, para que entren los papers que tu búsqueda inicial no vio (`chain`).
2. **Puntos ciegos.** El barrido trae candidatos que *no* estaban en tu lista
   mental. Esos son, justamente, los que tendías a olvidar. `status` te muestra la salud del
   corpus (qué le falta para que cada red salga bien).
3. **Curas tú.** Aceptas o rechazas cada candidato con criterios explícitos
   (`curate`). Tú decides qué entra; bib2graph solo te da la estructura.
4. **Lectura dirigida.** Construyes las redes (`build`) y pides el orden de lectura:
   los papers más centrales primero, por comunidad (`read top`). No lees al azar ni de
   memoria: lees por estructura.
5. **Escritura narrativa.** Con el corpus, las redes y el orden de lectura en la
   mano, escribes tu revisión. Ese paso es **tuyo** — bib2graph no interpreta ni
   redacta por ti.

Las [Guías](../guias/index.md) desarrollan cada paso en detalle. Lo que sigue es la
versión mínima para verlo funcionar de punta a punta.

## Antes de empezar: consigue tu API key de OpenAlex

bib2graph siembra el corpus desde [OpenAlex](https://openalex.org). Funciona **sin
credenciales**, pero para cualquier trabajo real conviene una **API key
gratuita**: OpenAlex usa un modelo de créditos, y sin key la cuota gratis se agota rápido y
empiezas a ver errores `429` o `401` (límite de uso) en pleno forrajeo. La key sube el límite y
evita esos cortes.

**1. Consigue la key (gratis).** Pídela en [openalex.org/pricing](https://openalex.org/pricing)
(o desde tu cuenta de OpenAlex). Es opcional pero recomendada.

**2. Configúrala como variable de entorno.** bib2graph la lee de `OPENALEX_API_KEY`:

=== "Linux / macOS"

    ```bash
    export OPENALEX_API_KEY="tu-key-aquí"
    ```

=== "Windows (PowerShell)"

    ```powershell
    $env:OPENALEX_API_KEY="tu-key-aquí"
    ```

**3. Declara tu email para el polite pool.** Independiente de la key, pasa `--email tu@correo.org`
a los comandos que consultan OpenAlex (`seed`, `chain`, `hydrate`, `build`, `read refs`): identifica
tus peticiones ante OpenAlex. No es un secreto (es un identificador de cortesía).

!!! tip "¿Sin key?"
    Puedes hacer el Quickstart sin key para probar. Si ves un error `429 (Too Many Requests)` o
    `401 (Unauthorized)`, es la señal de que necesitas configurar `OPENALEX_API_KEY` (y/o
    `--email`). Con `--budget` en `chain` y `hydrate` pones un tope a las llamadas: la corrida
    para limpio y la siguiente retoma donde quedó.

## Desde el CLI

<!-- termynal -->

```
$ b2g init mi-investigacion
Workspace creado en: ./mi-investigacion
$ cd mi-investigacion
$ b2g seed --equation '"circular economy" AND "supply chain"' --preview --email tu@correo.org
[preview] Query que se ejecutaría: title_and_abstract.search:("circular economy" AND "supply chain")
[preview] Universo (meta.count): 1843 · --max-results: 200
[preview] Por ventana: desde 2017: 1702 · desde 2022: 1015
[preview] Top 10 por citas:
   1. (2019, 612 citas, en) ...
$ b2g seed --equation '"circular economy" AND "supply chain"' --min-year 2017 --email tu@correo.org
Sembrando desde OpenAlex...        # paso 1: lista ingenua
---> 100%
200 papers en el corpus
$ b2g chain --direction both --max-candidates 300 --budget 200 --email tu@correo.org
Siguiendo citaciones...            # paso 1-2: barrido + puntos ciegos
---> 100%
+300 candidatos para revisar
$ b2g status                       # salud del corpus y próximo paso
Salud del corpus (scope active, 500 papers):
  con referencias 96.4% · con abstract 88.2% · con DOI 97.0%
  versiones probables del mismo trabajo: 7 papers en 3 grupos (4 sobrantes) → revísalas con `b2g curate dedup` …
$ b2g curate dump                  # paso 3: curas tú (revisas el CSV sin conexión)
Candidatos volcados a ./exports/curacion.csv
$ b2g curate apply exports/curacion.csv
Aplicadas tus decisiones: 210 aceptados · 90 rechazados
$ b2g build                        # paso 4: redes + orden de lectura
Construyendo las redes...
---> 100%
Listas: acoplamiento · co-citación · co-autoría · instituciones · co-keywords
$ b2g read top --by-community --k 3
Por comunidad (bibliographic_coupling) — top 3 por intra_community_pagerank:
  Comunidad 0 (84 nodos):
    ...
$ b2g export --format graphml
Exportadas a ./exports/*.graphml
```

Pasaste de una ecuación a un corpus curado, redes en GraphML y un orden de lectura,
sin escribir código. Lo que hagas con esa lectura —el **paso 5**, la escritura— es
tuyo. (Las salidas de arriba están abreviadas; los números dependen de tu búsqueda.)

Cada comando acepta `--json` para orquestarlo desde scripts o agentes. Para la
lista completa de comandos y opciones, ejecuta `b2g --help` o mira la
[referencia del CLI `b2g`](../reference/cli.md).

!!! tip "Una carpeta por investigación"
    `b2g init` crea una carpeta autocontenida con tu corpus, tus redes y tus
    exports adentro. Ejecuta el resto de los comandos **dentro de esa carpeta**
    (por eso el `cd` después de `init`): así cada investigación queda separada y
    todo lo que generas se guarda junto.

!!! tip "¿Ya tienes tus papers?"
    No hace falta partir de una ecuación: `b2g seed --from-list refs.txt` siembra una lista de
    DOI, arXiv o citas libres; `--authors roster.csv` las obras de un grupo de autores;
    `--institution <ROR>` las de una institución; y `--from-bib` un archivo BibTeX. Después,
    `b2g hydrate` completa abstract, referencias y demás campos vacíos. Detalle en la guía de
    [ecuación de búsqueda](../guias/ecuacion-busqueda.md).

## Desde Python

```python
from pathlib import Path
from bib2graph import OpenAlexSource, DuckDBStore, Networks, GraphMLExporter

# email = polite pool; api_key se toma de OPENALEX_API_KEY si no se pasa
corpus = OpenAlexSource(email="tu@correo.org").seed('"circular economy"').corpus
store = DuckDBStore(Path("biblioteca.duckdb"))
store.persist(corpus)

for red in Networks.quick(store.load()):
    GraphMLExporter().export(red.graph, red.metrics, out_dir=Path(f"redes/{red.spec.kind}"))
```

## Siguiente paso

- Profundiza en flujos concretos en las [Guías](../guias/index.md).
- Entiende el modelo por dentro en [Arquitectura](../ARCHITECTURE.md).
