# 0029 — Workspace por investigación: carpeta autocontenida + resolución ambiente

- **Estado:** Aceptada — **AS-BUILT (2026-06-16)** (firmado por el PO e implementado) ·
  **enmienda BREAKING [#75](https://github.com/complexluise/bib2graph/issues/75) (2026-06-17)**:
  `--store` eliminado del CLI y fin del modo degenerado (ver §ENMIENDA al final)
- **Fecha:** 2026-06-16
- **Enmienda (de este ADR):** [0009](0009-biblioteca-viva-duckdb.md) y
  [0019](0019-concurrencia-diferida.md) — la **unidad de persistencia** pasa de "1 archivo
  `.duckdb`" a "**1 workspace = 1 carpeta**" (el single-writer sobre el `.duckdb` sigue válido);
  [0021](0021-cli-agente-native-contrato.md) §E — `--store` deja de ser opción global
  **obligatoria** y pasa a **opcional** vía resolución ambiente.
- **Relacionada con:** [0016](0016-maquina-estados-lazo.md) (una investigación = una unidad de
  persistencia; el `CycleState`/loop-state vive en el `.duckdb`),
  [0017](0017-reproducibilidad-historia-snapshot.md) (el **snapshot** sigue siendo lo reproducible;
  redes/exports = cache regenerable), [0010](0010-agente-native-columna.md) (CLI agente-native).
- **Prerequisito de:** epic GUI [#34](https://github.com/complexluise/bib2graph/issues/34) (la GUI
  necesita una unidad de proyecto portable y abrible).
- **Issues:** [#32](https://github.com/complexluise/bib2graph/issues/32) (modelo workspace),
  [#38](https://github.com/complexluise/bib2graph/issues/38) (`b2g init`),
  [#39](https://github.com/complexluise/bib2graph/issues/39) (resolución ambiente).

## Contexto

Hoy la unidad de persistencia es **un archivo `.duckdb`** suelto: "una investigación = un archivo"
(ADR [0009](0009-biblioteca-viva-duckdb.md) / [0019](0019-concurrencia-diferida.md) /
[0016](0016-maquina-estados-lazo.md)). El estado del lazo, el corpus, la procedencia y las
decisiones de curación viven dentro de ese archivo. El CLI lo recibe con la opción global
**obligatoria** `--store <archivo.duckdb>` (ADR [0021](0021-cli-agente-native-contrato.md) §E).

Ese modelo ya **derivó de hecho** hacia una carpeta: `b2g build` **no** escribe solo el `.duckdb`,
sino que materializa los artefactos de red en **`<store_dir>/networks/<kind>/network.graphml` +
`metrics.json`** (ADR 0021 §B). Es decir, alrededor del `.duckdb` ya nace una carpeta con
subproductos — una **convención emergente sin nombre ni contrato**. A esto se suman tres tensiones:

1. **Portabilidad / GUI.** El epic GUI ([#34](https://github.com/complexluise/bib2graph/issues/34))
   necesita "abrir una investigación" como una unidad: db + redes + snapshots + exports juntos y
   movibles. Un `.duckdb` suelto cuyos artefactos viven en un dir hermano implícito no es portable
   ni autodescriptivo.
2. **Ergonomía del `--store` obligatorio.** El error de uso **más común** es olvidar `--store` (ADR
   0021 §E, Consecuencias): sale **fuera del envelope** (exit 1, stderr de Click). Repetir
   `--store mi.duckdb` en cada invocación es fricción tanto para el humano como para el agente.
3. **Onboarding.** No hay un gesto de "empezar una investigación nueva": el `.duckdb` se
   auto-crea al primer `seed`, sin estructura ni manifest que diga qué es.

Las sub-decisiones (qué marcador usa el workspace, qué flag, qué estructura de dirs, qué pasa con
los `.duckdb` existentes) se refinaron en la conversación de
[#32](https://github.com/complexluise/bib2graph/issues/32) y derivados; este ADR las fija.

## Decisión

**Una investigación = un workspace = una carpeta autocontenida.** Se formaliza la convención
emergente: la carpeta es la unidad de persistencia, portabilidad y "proyecto" para la GUI.

```
mi-investigacion/
├── workspace.json        # manifest mínimo (marcador del workspace)
├── library.duckdb        # la biblioteca viva (corpus + procedencia + curación + loop-state)
├── networks/             # cache de redes (build) — regenerable
├── snapshots/            # snapshots sellados (parquet + manifest) — reproducible
└── exports/              # exports a formatos (graphml/csv) — regenerable
```

- **`b2g init <name>`** scaffolds la carpeta con su estructura y `workspace.json`. **`b2g init .`**
  inicializa el **cwd** como workspace.
- **Resolución ambiente (patrón git/cargo).** `b2g` **camina hacia arriba** desde el cwd buscando
  un `workspace.json`. Precedencia, de mayor a menor:
  1. `--workspace`/`--store` explícito en la invocación,
  2. variable de entorno `B2G_WORKSPACE`,
  3. el workspace del cwd (subiendo hasta encontrar `workspace.json`).
- **Sin migración forzada.** Un `.duckdb` suelto sigue funcionando como **workspace "degenerado"**:
  `--store ruta.duckdb` apunta al archivo y los artefactos caen en su dir hermano como hoy. No se
  exige convertir investigaciones existentes.
- **`b2g status`** muestra el **workspace resuelto** (de dónde salió). Si no hay ninguno (ni
  `workspace.json` hacia arriba, ni env, ni flag), se emite un **error accionable** que sugiere
  `b2g init .` o pasar `--workspace`.

### Sub-decisiones resueltas

- **Marcador = `workspace.json`** (manifest **mínimo**): `{name, created_at, bib2graph_version,
  schema_version}`. El corpus, la procedencia y el loop-state **NO** se duplican aquí: ya viven en
  `library.duckdb` (una pregunta = un doc; ADR 0009). El manifest es solo el marcador del límite del
  workspace (lo que `b2g` busca al caminar hacia arriba) + metadatos de versión.
- **Flag = `--workspace` primario, `--store` opcional/degenerado.** `--workspace <carpeta>` es la
  forma canónica; `--store <archivo.duckdb>` se conserva para apuntar a un `.duckdb` suelto (modo
  degenerado, retrocompatible). Ambos son **opcionales**: sin ellos, gana la resolución ambiente.
- **Estructura de directorios estándar y fija.** `networks/`, `snapshots/`, `exports/` son nombres
  convencionales (no configurables en V1): un workspace es reconocible y la GUI sabe dónde mirar.
- **Redes/exports = cache regenerable, sellada por `corpus_hash`.** Las redes de `networks/` y los
  `exports/` son **derivables** del estado vivo; se sellan con el `corpus_hash` del corpus que las
  produjo (ADR [0017](0017-reproducibilidad-historia-snapshot.md)). El artefacto **reproducible**
  sigue siendo el **snapshot** (parquet + manifest), no la cache. La **staleness** (cache cuyo
  `corpus_hash` ya no coincide con el del corpus) se maneja **avisando/regenerando**, **no** con un
  grafo de dependencias: es una invalidación por hash, no un build system.

## Consecuencias

- (+) **Portabilidad:** una investigación se mueve/comparte/respalda como una sola carpeta
  autocontenida y autodescriptiva (`workspace.json`).
- (+) **Prerequisito GUI ([#34](https://github.com/complexluise/bib2graph/issues/34)) cubierto:** la
  GUI abre una carpeta-proyecto con db + redes + snapshots + exports en su sitio.
- (+) **Onboarding:** `b2g init` es el gesto explícito de "empezar una investigación", con estructura
  y manifest desde el día cero (hoy el `.duckdb` nace implícito al primer `seed`).
- (+) **Ergonomía sin `--store`:** trabajar **dentro** de un workspace (o con `B2G_WORKSPACE`) elimina
  el `--store` repetido y el error de uso más común (ADR 0021 §E); el patrón git/cargo es familiar.
- (+) **Formaliza una convención emergente:** `b2g build` **ya** escribe `<store_dir>/networks/`; el
  workspace le da nombre, límite y manifest en vez de un dir hermano implícito.
- (+) **Retrocompatible:** sin migración forzada; el `.duckdb` suelto sigue siendo un workspace
  degenerado válido.
- (−) **Nueva capa `Workspace`** (resolución, scaffolding, lectura del manifest) a construir y testear;
  más superficie que un único archivo.
- (−) **Manejo de staleness por hash** en la cache (`networks/`/`exports/`): hay que sellar con
  `corpus_hash`, comparar y avisar/regenerar. Se acota deliberadamente a invalidación por hash (no un
  grafo de dependencias) para no convertir el producto en un build system.
- (−) **Cambio suave del contrato CLI** (ADR 0021 §E): `--store` deja de ser global obligatorio. Es
  aditivo/retrocompatible (la resolución ambiente solo **cubre** el caso en que falta el flag), pero
  toca el contrato público y exige sincronizar `docs/API.md`/`ARCHITECTURE.md` cuando se implemente.

## AS-BUILT (2026-06-16)

Implementado y verificado (gate verde, 416 tests). Lo construido en este corte:

- **`src/bib2graph/workspace.py`** — clase `Workspace` (factories `init`/`open`/`resolve`),
  `WorkspaceManifest` (`{name, created_at, bib2graph_version, schema_version}`) y las excepciones
  `WorkspaceNotFoundError` / `WorkspaceExistsError`. El **núcleo NO importa `duckdb`**: `DuckDBStore`
  se importa de forma **perezosa** dentro de `Workspace`.
- **`b2g init <name>`** (14º subcomando, `cli/commands/init.py`): scaffolds `<name>/` con
  `workspace.json` + `library.duckdb` + `networks/`/`snapshots/`/`exports/`. **`b2g init .`**
  inicializa el cwd. Si la carpeta ya es un workspace → error (`WorkspaceExistsError`).
- **`--store` global pasó a OPCIONAL** y se agregó **`--workspace`** (ambos opcionales). **Resolución
  ambiente** con precedencia: `--workspace`/`--store` explícito > `B2G_WORKSPACE` (env) > **walk-up**
  del cwd buscando `workspace.json`. **`--workspace` y `--store` son mutuamente excluyentes**
  (pasarlos juntos = error de uso). Sin ninguno y sin workspace resoluble → **error accionable** que
  sugiere `b2g init`.
- **Retrocompat (workspace degenerado):** `--store archivo.duckdb` suelto sigue válido; los
  artefactos caen en su dir hermano, como hoy. Sin migración forzada.
- **`b2g status`:** campo aditivo `workspace: {root, source}` (de dónde se resolvió). `schema="1"`
  intacto.
- **`b2g build`:** escribe las redes en `<workspace>/networks/` y **sella** `networks/.corpus_hash`
  (cache regenerable; el snapshot sigue siendo lo reproducible).

**Fuera de este corte (acotado deliberadamente):**

- **`snapshot`/`export` siguen usando `--out-dir` explícito** — no se redirigen automáticamente a
  `<workspace>/snapshots/`/`exports/`.
- **Staleness = solo se sella el hash.** `build` graba `networks/.corpus_hash`, pero **no** hay aún
  aviso de cache obsoleta ni regeneración automática cuando el `corpus_hash` deja de coincidir; se
  implementará cuando aparezca la necesidad (la invalidación por hash sigue siendo el modelo, no un
  build system — ver Consecuencias).

## ADDENDUM AS-BUILT (2026-06-17) — remanentes del corte cerrados ([#32](https://github.com/complexluise/bib2graph/issues/32))

Implementado y verificado (gate verde, 534 tests). Los **dos puntos** que el corte del 2026-06-16
dejó explícitamente "fuera" (sección arriba) pasan a **CONSTRUIDOS**:

- **`snapshot`/`export` redirigidos por ambiente.** `--out-dir` pasó de obligatorio a **override
  OPCIONAL** en ambos comandos. Sin él, `b2g snapshot` escribe en **`<workspace>/snapshots/`** y
  `b2g export` en **`<workspace>/exports/`** (resolución vía `resolve_workspace`, **el mismo path que
  `build`**). `export` además resuelve la **fuente** de redes con `ws.networks_dir` (mismo path que
  antes, en ambos modos). En **modo degenerado** (`--store` suelto) los artefactos caen en el dir
  hermano del `.duckdb`, **sin regresión**.
- **Aviso de staleness en `b2g status` por `corpus_hash`.** `status` suma el campo aditivo
  `data["networks_cache_stale"]: bool` (`schema="1"` intacto) y un `warnings` accionable ("ejecutá
  `b2g build`") cuando el `networks/.corpus_hash` **sellado** por el último `build` **no coincide** con
  el `corpus_hash` del corpus vivo. El hash vivo se computa con el **mismo**
  `compute_corpus_hash(corpus.to_arrow())` que `build` usa para sellar → **sin falsos positivos**. Si
  la cache no existe (nunca se corrió `build`), no es stale. **Es un AVISO, NO regenera:** se respeta
  la **invalidación por hash** decidida arriba — **no** un build-system, **no** un grafo de
  dependencias. El snapshot sigue siendo lo reproducible; `networks/` es cache regenerable.

**Capa `Workspace` (lo construido para esto):** se agregaron `read_networks_corpus_hash() -> str |
None` (lee `networks/.corpus_hash`; `None` si no existe) e `is_networks_cache_stale(live_hash) -> bool`
(`True` **solo** si el archivo existe Y difiere del hash vivo). Los accessors
`snapshots_dir`/`exports_dir`/`networks_dir` (`_library_path.parent / "..."`, también en modo
degenerado) **ya existían** desde el corte anterior. Con esto, la **fundación workspace queda
completa**: no quedan remanentes del modelo en el backlog.

## ENMIENDA (2026-06-17) — `--store` eliminado y fin del modo degenerado (BREAKING, [#75](https://github.com/complexluise/bib2graph/issues/75))

- **Estado:** Aceptada — breaking change [#75](https://github.com/complexluise/bib2graph/issues/75).
- **Fecha:** 2026-06-17.

Esta enmienda **supera** —sin reescribirlas, son historia AS-BUILT— las siguientes sub-decisiones y
consecuencias de este ADR:

- La **Decisión › "Sin migración forzada"** (donde dice que un `.duckdb` suelto sigue funcionando
  como "workspace degenerado" vía `--store`).
- La **Sub-decisión "Flag = `--workspace` primario, `--store` opcional/degenerado"** (donde `--store`
  se conservaba para apuntar a un `.duckdb` suelto).
- La **Consecuencia "(+) Retrocompatible"** (donde el `.duckdb` suelto seguía siendo un workspace
  degenerado válido) y los puntos del **AS-BUILT (2026-06-16)** / **ADDENDUM (2026-06-17)** que
  mencionan el modo degenerado (`--store archivo.duckdb` → dir hermano).
- La enmienda de [0021](0021-cli-agente-native-contrato.md) §E que dejaba `--store` "opcional".

**Decisión:**

- **`--store` se elimina por completo del CLI.** Ya no está registrada como opción global en Click;
  pasarla produce el **error estándar de Click** (`No such option: --store`), no un mensaje custom de
  migración ni un rechazo "amable". No es un cambio retrocompatible: es **BREAKING**.
- **La única unidad canónica de persistencia es la carpeta con `workspace.json`.** El modo
  degenerado se elimina entero: un `.duckdb` suelto **sin** `workspace.json` ya **no** se resuelve
  como persistencia.
- **Migración:** un `.duckdb` legacy se adopta ejecutando **`b2g init .`** en su carpeta (scaffolds
  `workspace.json` + estructura junto al `.duckdb` existente).
- La resolución ambiente sobrevive intacta salvo que **pierde la rama `--store`**: precedencia
  `--workspace` explícito > `B2G_WORKSPACE` (env) > walk-up del cwd buscando `workspace.json` > error
  accionable.

El resto del contrato (envelope `schema="1"`, exit codes, estructura del workspace, cache por
`corpus_hash`, snapshot reproducible) **no cambia**.
---

> **Nota append-only — `workspace.json.source` (2026-11-21, ADR [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) D1).**
> El manifest mínimo deja de ser solo marcador: gana el campo opcional `source` (default
> `openalex`), el proveedor de la investigación, que `--source` pisa por invocación. Es aditivo:
> `WORKSPACE_SCHEMA_VERSION` no cambia y un manifest sin el campo se lee como `openalex`. En Python se
> expone como `Workspace.provider`, porque `Workspace.source` ya nombra el origen de la resolución
> (`flag|env|cwd|init`).

> **Nota append-only — `b2g init .` migra el store a v2 (2026-11-22, ADR [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) Corte 3a, #253).**
> Adoptar un `.duckdb` legacy con `b2g init .` (enmienda #75) ahora además lo **migra** al esquema de
> store v2 (carriles, `store_meta`). Sus filas se etiquetan con el `--source` del `init` (default
> `openalex`), que pasa a ser `workspace.json.source`. Lo mismo pasa al abrir por primera vez cualquier
> workspace existente con una bib2graph nueva. La migración no tiene vuelta atrás: conviene hacer
> `b2g snapshot create` antes de actualizar.
