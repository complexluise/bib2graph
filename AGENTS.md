# AGENTS.md — bib2graph

> Guía para agentes que operen en este repositorio. El proyecto es una **reescritura
> clean-room** construida de adentro hacia afuera (docs → núcleo puro y tests → costuras).
> **Estado: línea 0.18.0** (ver "Estado actual" abajo; la evolución versión a versión vive en
> [`CHANGELOG.md`](CHANGELOG.md) y el porqué en los ADR de [`docs/decisiones/`](docs/decisiones/)).
> El diseño objetivo vive en `docs/ARCHITECTURE.md`; los contratos públicos en `docs/API.md`; el
> producto en `docs/PRD.md`; las reglas que motivan este código en `docs/Notas/01-lecciones-v0.md`.
> El producto **no usa IA generativa** (ADR [0022](docs/decisiones/0022-producto-sin-ia-generativa.md));
> el desarrollo sí es asistido por IA. Decisiones fundacionales: ADR
> [0006](docs/decisiones/0006-tabla-canonica-y-networkspec.md) (tabla canónica Arrow),
> [0008](docs/decisiones/0008-wedge-forrajeo.md) (wedge = forrajeo),
> [0009](docs/decisiones/0009-biblioteca-viva-duckdb.md) (biblioteca viva en DuckDB),
> [0010](docs/decisiones/0010-agente-native-columna.md) (agente-native),
> [0029](docs/decisiones/0029-workspace-por-investigacion.md) (workspace por investigación),
> [0037](docs/decisiones/0037-superficie-cli-10-verbos-ciclo.md) (superficie CLI) y
> [0053](docs/decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md) (multiproveedor).

## Estado actual

- **Qué es hoy (0.18.0):** de una ecuación de búsqueda (o un `.bib`, una lista de DOI/arXiv/citas,
  un roster de autores o una institución) a redes bibliométricas
  reproducibles, desde Python **o** desde el CLI `b2g`, sobre una biblioteca viva en DuckDB dentro
  de un **workspace** (carpeta con `workspace.json`, ADR 0029; `--store` y el modo `.duckdb` suelto
  no existen, un `.duckdb` legacy se adopta con `b2g init .`).
- **Superficie CLI (verificable con `b2g --help`):** verbos del ciclo `init`, `seed`, `chain`,
  `hydrate`, `build`, `export`, `status`, `validate` + grupos noun-verb `read {list,stats,show,top,refs}`,
  `curate {dump,apply,accept,reject,tag,filter,dedup}`, `snapshot {create,restore}` + meta
  `skill {add,providers}` (ADR 0039/0046/0073; `skill add --skill bib2graph|mapeo-estado-arte|all`) y `schema` (contrato del envelope, ADR 0045). **No quedan aliases deprecados**:
  los verbos sueltos (`accept`/`reject`/`filter`/`inspect`/`monitor`/`networks`/`enrich`/`restore`/
  `resolve`) y `--corpus-scope` se retiraron en 0.11.0. Flags: `docs/API.md` §Convenciones CLI.
- **Multiproveedor con carriles** (ADR [0042](docs/decisiones/0042-semantic-scholar-segundo-motor.md)/
  [0053](docs/decisiones/0053-multiproveedor-seleccion-coexistencia-identidad.md)): `--source
  {openalex,s2,doaj}` (default `openalex`; `b2g init --source` fija el de la investigación). Cada
  proveedor escribe en **su carril** del mismo store; `build`/`export` operan sobre un carril;
  `snapshot create` lleva todos los carriles salvo `--source` (ADR
  [0059](docs/decisiones/0059-snapshot-de-workspace-estado-y-fusion-v4.md)).
  `doaj` es solo siembra (sin citas). Proveedores y capacidades en `sources/registry.py`.
- **Identidad y store** (ADR 0036/0053/[0054](docs/decisiones/0054-normalizador-unico-doi-migracion-v4.md)):
  precedencia `doi:` > `src:` > `tt:` (clave título+año normalizada fuerte); **un solo
  normalizador de DOI** (`constants.normalize_doi`); **store `schema_version` 5** con migración
  automática al abrir un store `"1"`–`"4"` (BREAKING para stores viejos), **precedida de un
  respaldo** `<store>.schema-v<N>.pre-v5.bak` (sin respaldo no migra; ADR
  [0078](docs/decisiones/0078-respaldo-antes-de-migrar-el-store.md)); un snapshot `< "4"` se
  normaliza al leerlo. DuckDB `>=1.4.1,<3`: funciona con 1.x y 2.x (ADR
  [0061](docs/decisiones/0061-compatibilidad-duckdb-1x-2x.md)). El v5 suma `work_type` y `cited_by_count` (citas globales del proveedor) al
  schema (ADR [0072](docs/decisiones/0072-tipo-de-obra-y-citas-globales-en-el-corpus.md)).
- **Equivalencias sin DOI entre carriles** (ADR
  [0055](docs/decisiones/0055-equivalencias-papers-sin-doi-entre-carriles.md)): tabla lateral
  derivada `paper_equivalences` (núcleo puro `equivalence.py`, evidencia título+año+primer autor);
  la curación se propaga por clase de equivalencia; `read show` muestra los equivalentes.
- **Scope `active`** (ADR [0056](docs/decisiones/0056-build-excluye-rechazados-scope-active.md)):
  `build` y `read top` usan por default `--scope active` (todo el carril menos los rechazados);
  `all` incluye rechazados, `accepted` = semillas + aceptados, `seeds` = cohorte de partida. El build
  sella su scope y la staleness de `status` compara contra él.
- **Errores de red tipados** (ADR 0045): el envelope de error suma `error.subcode` opcional
  (`RATE_LIMITED`, `UPSTREAM_TIMEOUT`, `AUTH_OR_QUOTA`, `FORBIDDEN`); un 401/403 ya no se reporta como error de
  conexión.
- **Siembra y calibración** (ADR [0067](docs/decisiones/0067-calibrar-antes-de-sembrar.md)/
  [0068](docs/decisiones/0068-sembrar-desde-listas-autores-institucion-e-hidratar.md)/
  [0071](docs/decisiones/0071-ingesta-incremental-de-seed.md)): `seed --preview` calibra sin
  sembrar (universo `meta.count`, conteos por `--windows`, top 10 por citas; `--batch` compara un TSV
  de ecuaciones; `--offline` solo traduce); `--type`/`--language`/`--label` en la ecuación. Modos de
  siembra: `--equation`/`--spec`/`--from-bib`/`--from-list`/`--authors`/`--institution`; la ingesta
  es incremental. `hydrate` completa campos vacíos desde OpenAlex sin pisar nada (`--missing`,
  `--preview`, `--budget`).
- **Salud del corpus** (ADR [0066](docs/decisiones/0066-panel-de-salud-del-corpus-en-status.md)):
  `status` suma el bloque `health` (cobertura de referencias/abstract/DOI, versiones probables,
  aporte a cada red, desglose por idioma).
- **Lazo de forrajeo:** `chain` (backward/forward/both, `--since`, origen acotado con
  `--ids`/`--top`/`--scope`, `--budget`) materializa candidatos reales; un forward cortado por
  `--budget` se retoma en la corrida siguiente (`--restart` empieza de cero; ADR
  [0076](docs/decisiones/0076-reanudar-chain-hydrate-y-siembra-anclada.md)). La base intelectual se
  lee con `read refs` y se incorpora con `chain --direction backward --materialize` (ADR
  [0064](docs/decisiones/0064-base-intelectual-read-refs-y-backward-materialize.md)). La co-citación
  sale del forward o de la pasada `cited_by` de `build` (ADR 0048). Normalize + dedup fuzzy corren
  automáticos en la ingesta (ADR 0031); el thesaurus es `build --thesaurus`. Curación a escala por
  CSV (`curate dump` → `exports/curacion.csv` → `curate apply`) o por selector
  (`curate accept|reject --query/--year-gte/--topic/…`; `--topic` es el tópico, no el tipo de obra);
  `curate apply` en lote (CSV con `,`, `;` o tabulador; `dump` escribe con BOM UTF-8); etiquetas/capas
  con `curate tag` y `--tag` en `build`/`read list`/`export` (tabla lateral `paper_tags`, ADR
  [0069](docs/decisiones/0069-curacion-rica-etiquetas-topicos-lote-snapshot.md)/
  [0077](docs/decisiones/0077-curacion-coherente-selector-csv-etiquetas-en-exports.md)); versiones
  del mismo trabajo con `curate dedup` (ADR
  [0070](docs/decisiones/0070-dedup-versiones-del-mismo-trabajo.md)). Export de redes (GraphML/CSV,
  con comunidad, metadatos y etiquetas por nodo; `--fields`, ADR
  [0065](docs/decisiones/0065-comunidad-y-metadatos-por-nodo-en-exports-y-lecturas.md)) y del corpus
  (Arrow con red tipada, BibTeX; ADR 0050/0052); `read top --by-community` lee la misma partición.
  Las métricas escalan a redes densas (ADR
  [0074](docs/decisiones/0074-metricas-de-red-en-redes-densas.md)).
- **GUI local fuera de la librería** (ADR [0040](docs/decisiones/0040-retiro-gui-local.md)): no
  existen `b2g gui`, `api/`, `frontend/` ni el extra `[gui]`; la capa `service/` se conserva (la usa
  el CLI).
- **Historia:** los hitos, ciclos y remediaciones anteriores (Hitos 0–9, R1–R5, #33, #54, #78, #88…)
  están cerrados; su registro vive en `CHANGELOG.md`, los ADR y `docs/ROADMAP/`, no aquí.
- Toda la información del producto, la arquitectura, los contratos y la secuencia de
  construcción está en `docs/`. **Leer `docs/ROADMAP/` antes de tocar nada**: cada hito declara
  qué historias del PRD §7 cumple, sus criterios de aceptación (DoD) y los tests TDD que se
  escriben. El orden es deliberado (núcleo puro → costura local DuckDB → costura red OpenAlex →
  forrajeo → CLI → opcionales).
- **No hay Cursor rules** (`.cursor/`, `.cursorrules`) ni Copilot rules
  (`.github/copilot-instructions.md`).
- **El modelo de dominio es una tabla Arrow** (no 4 dicts + dataclasses). Las "entidades"
  son vistas derivadas. Validación con Pydantic v2. Detalle en `docs/API.md` §1.
- **La persistencia por defecto es `DuckDBStore` stateful** — la **biblioteca viva** (ADR 0009):
  acumula entre corridas, con tablas de procedencia/curación. Es **núcleo**, no extra. El
  **snapshot** (`CorpusSnapshot`: parquet + `manifest.json`) es un **export sellado** derivable
  del estado vivo, no la persistencia en sí; `ParquetStore` es solo formato de export.
- **OpenAlex es el proveedor por defecto** (ADR 0007): trae refs + citantes + afiliaciones
  per-autor. Semantic Scholar (`s2`) y DOAJ (`doaj`) son proveedores alternativos con su propio
  carril (ADR 0042/0053); BibTeX es `Source` secundaria (`seed --from-bib`).
- **El CLI es la API para LLM/agentes** (Hito 6). Subprocess + JSON stdout, exit codes
  claros, sin estado entre invocaciones (el estado vive en DuckDB).

## Documentación viva (docs vivos)

- **Los docs vivos describen el PRESENTE, no el camino.** `docs/ARCHITECTURE.md`, `docs/API.md` y
  `docs/PRD.md` describen lo que el sistema **ES**. Cuando una decisión cuaja, el doc vivo se
  **reescribe** para reflejar el presente; **el debate y el "porqué" viven en el ADR**
  (`docs/decisiones/`, historia inmutable), no en el doc vivo. **El changelog lo gestiona
  release-please** — no se narra la evolución en los docs vivos. Quita la dualidad
  descripción/realidad: nada de marcadores `AS-BUILT`/`TARGET`/`SUPERADO`/`HISTÓRICO` ni banners de
  "antes era X, ahora Y" en el cuerpo.
- **Idioma.** La documentación, los mensajes y los comentarios se escriben en español neutro
  (Colombia) con trato de tú; sin voseo.
- **Regla de prosa.** Prefiere **la idea en una línea y al punto**. Sin banners redundantes, sin
  repetir lo que ya dice el código o un ADR (enlázalo). Gasta palabras en el drift real, no en
  re-narrar lo construido. Si está bien, dilo corto.
- **Sincronía tras un cambio de código:** actualiza `docs/API.md`/`ARCHITECTURE.md`/`PRD.md` al nuevo
  presente y, si se tomó una decisión, redacta el ADR. El índice (README/AGENTS) tiene que seguir
  siendo verdad.

## Privacidad — el repo es PÚBLICO (no negociable)

Nada de lo que se commitea, ni lo que va en issues, PRs, comentarios o releases, puede llevar datos del
dueño ni de terceros:

- **Prohibido:** rutas locales (`C:\Users\…`, `/home/…`), emails reales, API keys o tokens, nombres de
  personas reales que no sean autores públicos citados como tales, y nombres, rutas o citas de las
  investigaciones privadas del dueño (aunque sirvan de "evidencia de uso real").
- **En su lugar:** datos ficticios (`investigador@example.org`, `A0000000001`, "Ana Ejemplo") y
  descripciones genéricas ("un store real de ~16 k papers").
- **Tres barreras lo hacen cumplir:**
  1. el guardarraíl de Claude Code (`.claude/hooks/guard.py`) bloquea commits, PRs, issues,
     comentarios y escrituras en el repo;
  2. el hook `privacy-check` de pre-commit;
  3. el paso "Privacidad" del CI, sobre los archivos versionados y la descripción del PR.

  Las tres usan `scripts/privacy_check.py`; en la máquina del dueño suman su lista privada
  (`~/.config/b2g-privacy/denylist.txt`), que **nunca** se versiona.
- Los scripts que publican por su cuenta (p. ej. un `subprocess` que llama a `gh api`) quedan
  fuera del guardarraíl: pasa el texto por `scripts/privacy_check.py -` antes de publicarlo.

## Flujo de trabajo (ramas dev/main) — LEER ANTES DE TOCAR GIT

Modelo **GitFlow-lite** con dos ramas protegidas (PR + CI verde obligatorios; nunca
pushear directo). Detalle en [`CONTRIBUTING.md`](CONTRIBUTING.md) §Modelo de ramas.

- **`dev`** — rama de **integración** y **default del repo**. Aquí se **acumula** el trabajo.
  Protección no-estricta.
- **`main`** — rama **estable / de release**. Solo recibe `dev` al liberar, los **hotfixes** y el
  PR de release.
  Protección **estricta** (la rama del PR debe estar actualizada con `main` antes de mergear).

Flujo de un cambio (agente o humano):

```
git checkout dev && git pull
git checkout -b feat/lo-que-sea        # crear la rama SIEMPRE desde dev
# ...commits Conventional Commits...
git push -u origin feat/lo-que-sea
gh pr create --base dev                # PR a dev (NO a main)
# CI verde (lint + test 3.11/3.12) → es el gate
gh pr merge --squash --delete-branch   # 1 commit conventional limpio por idea
```

**Dos tipos de PR, no confundir:**
1. **PR de trabajo** (`feat/...` → `dev`): lo abres tú o el agente a mano. Squash al mergear.
2. **PR de release** (`chore(main): release X.Y.Z`): lo crea **`release-please` solo**; no se
   crea a mano. Ver §Comandos de release.

**Liberar** (cuando hay varias cosas en `dev`, no por cada cambio): PR `dev → main` con
**merge commit** (NO squash, para que release-please vea los `feat`/`fix`) → release-please
abre su PR de release → mergearlo crea el tag + GitHub Release.

**Hotfix** (un `fix` sobre la versión publicada, sin arrastrar el trabajo de la próxima release que
haya en `dev`): crear la rama `hotfix/...` **desde `main`** → solo commits `fix:` → `gh pr create --base
main` con título `fix: ...` → **squash** (el título decide el bump patch) → release-please abre el PR
de release X.Y.Z+1 → mergearlo. El **sync `main → dev` es automático** (job `back-merge` de
`release-please.yml`); si choca, se resuelve con un PR a `dev` con merge commit. **No** mandar el
mismo fix también a `dev`. Detalle en `CONTRIBUTING.md` §Hotfix.

**Reglas para agentes:** crear la rama desde `dev` (salvo hotfix: desde `main`); nunca commitear directo a `dev`/`main`; un PR =
una idea; el commit/PR sigue Conventional Commits (abajo); no bumpear versión ni editar
`CHANGELOG.md` a mano (lo hace release-please).

**Milestones de GitHub = la versión que un issue va a liberar.** Un milestone de GitHub representa
**la versión que un issue va a cortar** (p. ej. `0.10.0`, `0.11.0`). Al **encuadrar** un issue se lo
**asigna a su milestone destino** (la versión donde debe entrar). Un **release = cerrar su milestone**:
el milestone es el **espejo de lo que falta** para liberar esa versión. Si un issue no tiene milestone,
todavía no está encuadrado; si un milestone tiene issues abiertos, esa versión no está lista para
cortarse.

## Tooling de agentes Claude Code (`.claude/`)

El repo versiona su propia config de Claude Code para que **el equipo herede los roles y los
guardarraíles** al clonar (project-level **gana** sobre la config de usuario). Se versiona
`.claude/settings.json` + `.claude/agents/` + `.claude/hooks/` + `.claude/commands/`; queda ignorado
el estado local (`settings.local.json`, `worktrees/`, `System_prompt.md`).

**Comandos de proyecto** (`.claude/commands/*.md`, slash commands del equipo): `/retro-ciclo` —
retrospectiva metacognitiva de fin de ciclo que mide dónde se fue el tiempo y **baka las lecciones**
en el proceso (ver §"Ejecución concurrente y testing").

**Subagentes** (`.claude/agents/*.md`), afinados a bib2graph y con **una frontera dura por rol**
("cada uno es responsable de sus artefactos"):

| Agente | Dueño de | Frontera (mecánica) |
|---|---|---|
| `architect` | `docs/` (+ docs raíz) | hook le niega escribir `src/`/`tests/` |
| `coder` | `src/` + `tests/` | hook le niega escribir `docs/`/README/AGENTS/CONTRIBUTING |
| `verifier` | nada (read-only) | sin `Write`/`Edit` en `tools` |

Los orquesta `feature-cycle` (PO → architect → coder → verifier → architect).

**Hooks `PreToolUse`** — hacen cumplir las reglas de forma **mecánica** (corren **incluso en modo
bypass**, son más fuertes que los permisos). Se invocan con `uv run --no-sync --quiet python`
(no `python` pelado: garantiza el intérprete vía uv y silencia el warning de deprecación):

- **`hooks/guard.py`** (global, en `settings.json`): bloquea `npm` (usar pnpm), `pip install`
  (usar uv), `git push` a `main`/`dev`, `git commit` estando parado en `main`/`dev`, y editar
  `CHANGELOG.md` a mano. Son las reglas duras de §Flujo de trabajo, vueltas imposibles de violar.
- **`hooks/fence.py`** (por agente, en el frontmatter de `coder`/`architect`): aplica la frontera
  de la tabla de arriba según los directorios/archivos que recibe como argumento.

**Caveat operativo:** los **agentes cargan al iniciar la sesión** (un agente nuevo o un cambio a
su frontmatter no toma efecto hasta reiniciar). Los **hooks de `settings.json` sí recargan en
caliente**. Si un guardarraíl bloquea algo legítimo, se afloja editando el script en
`.claude/hooks/`.

### Ejecución concurrente y testing — lecciones del epic 0.10.0 (#167)

Destiladas del giro de superficie 0.10.0 (medición forense: **~50% del tiempo de cada `coder` se
fue esperando el suite completo de tests**). Las captura y actualiza el comando **`/retro-ciclo`**
(`.claude/commands/`) al cerrar cada ciclo.

- **Testing por capas.** El `coder` itera con **tests pertinentes** (`pytest test_X.py::test_Y`,
  7-60 s) y auto-formatea (`ruff format` + `ruff check --fix`) antes de gatear; el **gate completo
  (`pytest` entero, ~6 min) lo corren el `verifier` y el CI**, no el coder en loop. Elimina una de
  las 3 corridas redundantes del suite por sub-issue.
- **Paralelizar con prudencia (archivos disjuntos).** Fan-out de varios sub-issues a la vez **solo
  si tocan archivos disjuntos**. Ramas que comparten un archivo caliente (`build.py`,
  `cli/__init__.py`) → **serializar** (mergear una, rebasar la siguiente) para no pagar el baile de
  conflictos. Batchear los encuadres y resolver las decisiones del PO en **una sola ronda** es
  ganancia neta sin riesgo.
- **Confiabilidad de worktrees.** Los `Edit`/`Write` de un subagente se aíslan al worktree de la
  **sesión**, no a la ruta que se le pase en el prompt. Para trabajo sobre una rama: tenerla
  **checked out en el worktree de la sesión** (o recuperar el trabajo vía `git diff`/patch). No
  asumir que el agente escribe en la ruta del prompt.
- **Windows:** evitar rutas con acentos en Git Bash (rompe el quoting); preferir PowerShell para
  operaciones de filesystem. Reservar Bash para comandos POSIX simples.

## Comandos de build / lint / test

El proyecto se gestiona con **uv** (entorno + lockfile + versión de Python). **No** uses
`pip install` ni edites `[project.dependencies]` a mano: uv mantiene `pyproject.toml` y
`uv.lock` sincronizados. Comandos canónicos (siempre `uv run`, sin activar el venv):

- **Setup dev completo:** `uv sync --all-extras` (crea `.venv`, instala núcleo + extras + dev-deps
  desde `uv.lock`; es lo que necesita el gate local)
  y `uv run pre-commit install`.
- **Con una capacidad opcional:** `uv sync --extra bibtex` (siembra BibTeX) o `uv sync --extra mapeo`
  (dependencias de los scripts A–E de la skill `mapeo-estado-arte`, ADR 0073) — los **dos extras
  poblados hoy** (`s2`, `neo4j` y `viz` están declarados vacíos). Sin dev-deps: `uv sync --no-dev`. *(No hay extra `[gui]`: **se eliminó** al retirar la GUI
  local —`fastapi`/`uvicorn`/`b2g gui`/API— ADR 0040, #190. Tampoco hay extra `[llm]`: **se eliminó** en
  la remediación R4 — el producto no usa IA generativa, ADR 0022. Tampoco hay extra `[dedup]`:
  `rapidfuzz` pasó al núcleo en #88 porque el dedup es automático en la ingesta, ADR 0031.)*
- **Agregar dependencias:** `uv add <pkg>` (núcleo) · `uv add --dev <pkg>` (desarrollo) ·
  `uv add --optional <extra> <pkg>` (capacidad opcional).
- **Tests (toda la suite):** `uv run pytest`
- **Un solo archivo:** `uv run pytest tests/unit/test_corpus.py -x`
- **Un solo test:** `uv run pytest tests/unit/test_corpus.py::test_merge_idempotente -xvs`
- **Por marcador:** `uv run pytest -m unit` / `uv run pytest -m integration` (los tests que
  toquen red o Neo4j se marcan `integration` y usan Testcontainers o mocks; el núcleo va en
  `unit`). El marcador **`network`** es aparte: tests que pegan a la **API real de OpenAlex**
  (no mock) — **fuera del gate por defecto** (`addopts -m "not network"`); se corren explícitos con
  `uv run pytest -m network`. Los `integration` de DuckDB/store **sí** quedan en el gate.
- **Lint:** `uv run ruff check .` y `uv run ruff format --check .` (así lo corre el CI; `exploracion/` excluido)
- **Tipos:** `uv run mypy src`
- **Todo en uno (gate de CI):** `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest`
- **Gate local — prerequisitos:** sincroniza con **`uv sync --all-extras`** antes de gatear: sin el
  extra `bibtex` fallan ~30 tests (los de `seed --from-bib`/`BibtexSource`). En **Windows**, si la
  ruta del repo tiene caracteres no ASCII (p. ej. `Investigación`), `uv run mypy src` puede fallar
  por el lanzador; usa **`uv run python -m mypy src`**.

Regla de Hito 0: el **tooling LOCAL** —uv, linter (`ruff`), tipos (`mypy`), tests
(`pytest`), hooks (`pre-commit`) y **commitizen** (linter de Conventional Commits)— quedó configurado desde el día uno
(ADR 0006/0010). El mismo gate (`ruff` + `mypy` + `pytest`) corre **en CI** en cada push
a `main`/`dev` y en cada PR (`.github/workflows/ci.yml`). La **automatización de releases
(`release-please`) YA está conectada** (`.github/workflows/release-please.yml`), incluida la
publicación a PyPI (ver §Comandos de release). La versión de Python la fija
`.python-version` (3.12; `requires-python >=3.11`).

## Comandos de release

`release-please` **YA está conectado** (`.github/workflows/release-please.yml`): vigila
`main` y, cuando llegan commits liberables (vía el merge `dev → main`), abre/actualiza
**un** PR `chore(main): release X.Y.Z` con el `CHANGELOG.md` + bump de `pyproject.toml`;
al mergearlo crea el tag `vX.Y.Z` y el **GitHub Release**. Pre-1.0: `feat`→minor,
`fix`→patch, breaking→minor. Cuando se crea el Release, el job `publish` de ese mismo
workflow publica a **PyPI** vía Trusted Publishing (`publish-pypi.yml`, OIDC, sin tokens;
también disparable a mano como fallback). `commitizen` **no** es el publicador: es el linter
de Conventional Commits (hook `commit-msg` de `pre-commit`).

- **Hacer un commit conventional:** `uv run cz commit` (interactivo, recomendado).
- **Previsualizar qué versión saldría:** no te fíes de `uv run cz bump --dry-run`: parte de
  `[tool.commitizen].version` en `pyproject.toml`, que no sigue a release-please. La versión
  la decide release-please.
- **No bumpear/taggear a mano:** lo hace release-please al mergear su PR de release.
- **Tags publicados:** uno `vX.Y.Z` por release (GitHub Releases); la lista viva es
  `git tag -l` / la página de Releases, no este archivo.
- **Caveat:** el PR de release **no dispara CI** (los commits del `GITHUB_TOKEN` no disparan
  workflows); se mergea con **bypass de admin** hasta que exista el secret `RELEASE_PLEASE_TOKEN`.

Detalle en [`CONTRIBUTING.md`](CONTRIBUTING.md) y [`VERSIONING.md`](VERSIONING.md).

## Convenciones de código (Python)

### Estilo y formato

- **PEP 8 + `ruff format`** (ancho 88). Sin debates de estilo: el formatter decide.
- **Docstrings** en español neutro (Colombia) con trato de tú, sin voseo, igual que la doc, los
  mensajes del CLI y los comentarios (mantener el idioma del proyecto). Una línea para funciones triviales, multilínea con secciones
  `Args:` / `Returns:` / `Raises:` para lo demás.
- **Comentarios: escasos, actuales, solo el *por qué* no obvio.** Un comentario se justifica solo
  si da contexto o una decisión que el código no muestra, **está vigente** y es **escaso** (si hay
  muchos, dejan de ser relevantes — para eso están los docs/ADRs). Los **docstrings** son el lugar
  del *qué*; los comentarios, del *por qué*.
  **Cortar:** los que parafrasean el *qué* (lo dice el código); los **desactualizados** (migraciones
  o compat de datos "pre-X"/legacy que ya no existen, narraciones de código borrado); los **banners
  separadores** (`# ----`, `# ====`, enumeraciones `# 1.`/`# 2.` — a lo sumo **un** título de
  sección de una línea, y solo en archivos largos); y las **referencias ADR/issue peladas**
  (`# ADR 0024`, `# #126` sin explicación).
  **Conservar:** el *por qué* que justifica un orden, un workaround o una decisión no evidente —
  **incluida** la referencia ADR/issue cuando viene **con** esa explicación
  (`# ADR 0024: _seq es interna, no parte de CORPUS_SCHEMA`).
- `from __future__ import annotations` en todos los módulos del paquete.

### Imports

- **No hay efectos de import** (lección 6 de v0). Importar un módulo nunca debe tocar config,
  red, disco ni estado global.
- Dependencias opcionales (extras) se importan de forma **perezosa** dentro de la función que
  las usa, con un mensaje de error claro que apunte al extra faltante.
- Orden: stdlib → third-party → local, separados por línea en blanco. `ruff` lo enforce.

### Tipos

- **Tipado estático en todas las firmas públicas** (`docs/API.md` §Convenciones). El núcleo
  y las costuras son `Protocol` o ABC; las implementaciones concretas los cumplen.
- **Modelos de datos serializables** (`Manifest`, `NetworkSpec`, configs) son **Pydantic
  v2** (`BaseModel`), no dataclasses. Esto da validación, serialización JSON nativa y
  compatibilidad con el CLI/JSON-schema.
- Para entidades internas efímeras (ej. dataclasses para vistas materializadas en tests),
  usar `dataclass(frozen=True)`. **No** son parte del contrato público.
- Para campos opcionales: `str | None`, nunca `Optional[str]` (mypy + ruff lo prefieren).
- Colecciones mutables en dataclasses: `field(default_factory=list)` o `dict`.

### Naming

- **snake_case** para funciones, métodos, variables, módulos.
- **PascalCase** para clases (`Corpus`, `BibtexSource`, `CoCitationProjector`).
- **UPPER_SNAKE** solo para constantes reales (`MIN_WEIGHT_DEFAULT = 1`).
- Costuras terminan con su rol: `XxxSource`, `XxxEnricher`, `XxxStore`, `XxxProjector`,
  `XxxExporter`, `XxxPreprocessor`. Esto las hace localizables con grep y respeta el
  vocabulario del `docs/API.md`.
- **No nombrar cosas como v0** (`enriquecimiento.py`, `analisis/`, scripts ad-hoc). El
  producto es genérico; los nombres deben reflejar el dominio, no el estudio que valida.

### Estructura de paquetes (fijada en ADR 0006)

```
src/bib2graph/
  __init__.py
  constants.py         # CAPA BASE (ADR 0023, Hito R1): Col/CurationStatus/NetworkKind (StrEnum),
                       # fuente única de literales. Todo lo demás depende de esta capa.
  corpus.py            # Corpus, Manifest, CorpusSnapshot (wrapper sobre tabla Arrow)
  schemas.py           # CAPA BASE (ADR 0023): PaperRow (Pydantic) ÚNICA fuente; CORPUS_SCHEMA (Arrow)
                       # derivado/verificado; ProvenanceEvent(BaseModel) consolidado aquí (NO hay
                       # models.py separado), parseo que falla ruidoso
  cycle.py             # FSM CÍCLICO de dominio puro (ADR 0016 enmendado, Hito R3): SEEDED→…→
                       # MONITORED + reseed/ronda. Sale del backend; el backend solo lo persiste.
  sources/             # OpenAlexSource (núcleo, backbone); SemanticScholarSource (--source s2, ADR 0042);
                       # DoajSource (--source doaj, solo siembra, ADR 0053 Corte 5); registry.py
                       # (PROVIDERS: proveedor -> fábrica + capacidades); BibtexSource (secundaria, cableada al CLI
                       # como seed --from-bib, 3er modo sin red —ADR 0030 Ciclo 10, #50);
                       # equation.py (EquationSpec + load_equation_spec, capa declarativa de la
                       # ecuación —seed --spec, 9a); RIS, CSV (futuro, no publicar)
  backends/            # TabularBackend (Protocol) + InMemoryBackend (núcleo puro) +
                       # DuckDBBackend (biblioteca viva, carga perezosa de duckdb; persiste cycle).
                       # #54: tabla hermana referenced_but_not_fetched (IDs observados por el backward
                       # sin materializar) → add_referenced_refs/referenced_refs_count/referenced_refs,
                       # fuera del corpus_hash
  foraging/            # Forager (chaining + ranking por scent BIBLIOMÉTRICO vía proyectores, Hito R4).
                       # SIN explain.py / explain_candidate / [llm] (eliminados, ADR 0022)
  preprocessors/       # normalize + dedup fuzzy DETERMINISTA (rapidfuzz NÚCLEO, automáticos en la
                       # ingesta, ADR 0031) + thesaurus multilingüe DETERMINISTA explícito, sin
                       # fallback LLM
  filters/             # filtros de inclusión/exclusión con conteo PRISMA (núcleo)
  enrichers/           # OpenAlexEnricher opt-in, NÚCLEO (Hito 8 ✅: refs→DOI 8a + co-citación 8b → pobla cited_by_id);
                       # Enricher Protocol (S2 entra como Source/carril, no como Enricher: ADR 0042/0053)
  equivalence.py       # equivalencias de papers sin DOI entre carriles → paper_equivalences (núcleo puro, ADR 0055)
  networks/            # Projector, Analyzer, NetworkSpec (resolution + extra="forbid"), load_specs (YAML, Hito 9),
                       # NetworkArtifact, Networks, cluster_table (#31)
  exporters/           # GraphML, CSV
  service/             # CAPA DE SERVICIOS NEUTRAL (ADR 0028, AS-BUILT G1+G2+G3 del MVP GUI): contrato
                       # compartido por CLI/API, agnóstico de transporte (sin print/sys.exit/Click/
                       # FastAPI). envelope.py = build_envelope + ENVELOPE_SCHEMA_VERSION; errors.py =
                       # jerarquía B2GError (+ Usage/Data/Dependency/Network/StoreError) + code_for
                       # (mapeo puro error→exit code 0–5). reads.py (G2 ✅) = lecturas read-only del corpus. SE CONSERVA tras
                       # retirar la GUI (ADR 0040): el grupo CLI read la usa (list_papers/corpus_stats/get_paper/
                       # get_top). Las ex-API-only (get_workspace/list_rounds/get_scent/get_network/compare_rounds)
                       # quedan inertes, poda opcional → #191. Sin red/mutación/transición; API.md §0.1.
                       # curate.py = orquestación de curación (fuente única CLI): accept_papers/
                       # reject_papers/curate_paper/filter_corpus (toma store_path; decided_at inyectado en la
                       # frontera); los verbos del CLI delegan. cli/ re-exporta el contrato (envelope·errores).
  # api/  ⛔ RETIRADO (ADR 0040, #190): la API local FastAPI, la SPA frontend/ y el extra [gui] se
  #       eliminaron de la librería (GUI fuera del foco; el core es CLI/agente-native). La capa
  #       service/ que la alimentaba se conserva (la usa el CLI). Limpieza profunda: #191.
  stores/              # DuckDBStore (núcleo, por defecto: biblioteca viva);
                       # ParquetStore (export); ZoteroStore ([zotero], V1.1);
                       # Neo4jStore ([neo4j], post-V1)
  cli/                 # paquete de 3 capas (Click → run_<cmd>() núcleo → envelope/errores);
                       # _ingest.py = helper normalize_and_dedup (auto-preproc en la ingesta, ADR 0031);
                       # _scope.py = scopes active/all/accepted/seeds (ADR 0056); _options.py = --source/--json;
                       # cli/commands/ = un módulo por verbo/grupo (ADR 0037/0038): init, seed, chain, hydrate,
                       # build, export, status, validate + grupos read/curate/snapshot + meta skill (ADR 0039/0046)
                       # y schema (ADR 0045). Sin aliases deprecados (retirados en 0.11.0).
                       # CLI = API para LLM y agentes (ARCHITECTURE.md §6.3). No es un cli.py plano.
  workspace.py         # Workspace (init/open/resolve; snapshots_dir/exports_dir/networks_dir;
                       # read_networks_corpus_hash/is_networks_cache_stale —staleness #32) +
                       # WorkspaceManifest (ADR 0029): la carpeta es la unidad de persistencia;
                       # resolución ambiente; import perezoso de DuckDBStore
  skill/               # skill `bib2graph` vendida en el wheel (solo markdown; `b2g skill add`, ADR 0039/0046)
  skills/              # otras skills vendidas (`b2g skill add --skill …`, ADR 0073): mapeo-estado-arte =
                       # markdown + assets + scripts A–E con deps PEP 723 (= extra [mapeo]); NO son
                       # paquete: fuera de mypy strict, dentro de ruff; test A→E en tests/integration/
tests/
  unit/                # tests puros, sin red ni I/O (default)
  integration/         # red / APIs externas / Neo4j; @pytest.mark.integration
```

La estructura es orientativa (ADR 0006): un módulo plano (`corpus.py`) o un paquete
(`sources/`) es decisión del implementador según crezca. Lo fijo son los **nombres del
dominio** y los **contratos de `docs/API.md`**.

### `frontend/` — ⛔ RETIRADO (la SPA se eliminó con la GUI local, ADR 0040, #190)

El subárbol JS `frontend/` (SPA "Observatorio") y el prototipo `app/` **se retiraron de la librería**
junto con la GUI local (ADR [0040](docs/decisiones/0040-retiro-gui-local.md),
[#190](https://github.com/complexluise/bib2graph/issues/190); supersede 0027/0028). El repo vuelve a
ser **100% Python con uv**, sin Node/`pnpm`. El wheel es **Python puro** (sin `force-include` del
frontend, sin job `frontend` en CI ni build de Node en los workflows de publish). El historial de la
SPA vive en `git log` y en `docs/ROADMAP/05-gui.md` (deprecado).

### Manejo de errores

- **Fallar fuerte, no en silencio** (lección 7 de v0). Si falta una dependencia requerida
  (p. ej. `python-louvain` para `detect_communities(method="louvain")`), lanzar un error
  **explícito y temprano** con un mensaje que diga qué instalar. Nunca degradar a otra
  estrategia en silencio.
- **Nada de `try/except` que oculte incompatibilidades de contrato** (lección 3 de v0). Si
  una función recibe una firma distinta, la llamada debe fallar ruidosamente, no
  enmascararse.
- **Acceso defensivo a campos de entrada** (lección de v0 con `research-areas`): usar
  `entry.get("author")` o `entry.get("author", [])`, no acceso directo. En BibTeX con
  `bibtexparser`, los campos opcionales faltan seguido.
- **Idempotencia.** `Corpus.merge` y los `Enricher.enrich` deben ser idempotentes:
  re-ejecutarlos sobre el mismo corpus no debe duplicar datos.
- **Exit codes del CLI** (Hito 6): `0` éxito, `1` error de uso, `2` error de datos, `3`
  dependencia faltante, `4` red no disponible, `5` store/snapshot corrupto. Sin estado entre
  invocaciones.

### Configuración y secretos

- **Una sola fuente de configuración**, construida explícitamente y pasada a quien la use.
  **Ningún secreto embebido como literal** (lección 1 de v0). API keys de S2, credenciales de
  Neo4j, etc., se inyectan por config / CLI / entorno; **nunca** un default secreto en
  código.
- **Sin contraseñas por defecto.** Si falta una credencial requerida, error claro.
- Sin `os.environ.get("X", "default_literal")` para secretos. Para lo no-secreto, defaults
  explícitos y documentados.

### Modelado de dominio (tabla canónica)

- El `Corpus` se documenta **una sola vez** (`docs/API.md` §1): el schema de columnas de la
  tabla Arrow + la API del wrapper + el `Manifest` + el `CorpusSnapshot`. Los docstrings
  del código deben coincidir con esa sección. Nada de columnas divergentes con campos
  inexistentes (lección 4 de v0: `Institution.address`, `Paper(note=...)`, `CITED_BY`).
- Las "entidades" (`Paper`, `Author`, `Keyword`, `Institution`) **no son tipos del
  modelo**. Si el código define dataclasses con esos nombres, son **vistas temporales**
  para tests/debugging vía `Corpus.materialize(...)`, no contrato público.
- **Relaciones derivadas** (`CO_CITED_WITH`, `COLLABORATED_WITH`, `CO_OCCURS_WITH`) **no
  viven en el corpus**: son salida de un `Projector`. Si aparecen como columna de la
  tabla, está mal.
- `is_seed` distingue el corpus original (ecuación/semillas) del traído por el **forrajeo/
  chaining**. El **acoplamiento bibliográfico** se proyecta sobre el **corpus completo** (no solo
  semillas; ciudadano de primera, crítica #2); la **co-citación** usa `scope="seeds_only"` y
  requiere el 2º nivel de fetch (el más caro). Ver `docs/API.md` §7.

### Funciones puras en el núcleo

- Proyectores, analizadores y la lógica de deduplicación son **funciones puras** sobre
  `pa.Table` o `nx.Graph`. Sin I/O, sin red, sin estado global, sin servidor. Esto es lo
  que permite tests rápidos y reproducibles (la victoria de v0 que faltaba en v0).
- Los `Store`, `Source`, `Enricher` y `Preprocessor` **sí** pueden tener I/O y red; ese es
  su trabajo. Pero las interfaces se inyectan, no se construyen dentro del núcleo.
- `Networks.build(corpus, spec)` y `Networks.quick(corpus)` son funciones puras: mismo
  corpus + mismo spec → mismo `NetworkArtifact`.

### CLI como API para LLM y agentes

- Cada subcomando expone `--json` (por-comando, post-verbo) con salida estructurada
  (un objeto por corrida, estable y versionado). **Alternativa por entorno:** `export
  B2G_JSON=1` (truthy: `1`/`true`/`yes`) activa el modo JSON en **todos** los comandos
  sin repetir el flag; precedencia `--json` > `B2G_JSON`, sin `--no-json` (#151).
- **stdout puro** en modo JSON: stdout = una línea-envelope `schema="1"` (incl. el
  camino de error); el texto humano va a stderr.
- Exit codes claros (ver §Manejo de errores).
- Sin estado entre invocaciones: cada llamada es independiente. El agente orquesta
  orquestando subprocess.
- `b2g schema` describe el contrato del envelope (JSON-schema, exit codes, subcodes; ADR
  0045). Un servidor MCP es trabajo futuro; el CLI ya alcanza como frontera programática.

### Publicar solo lo que existe

- Las costuras futuras (`RisSource`, `CsvSource`, `CrossRefEnricher`, `ScopusEnricher`,
  tool schemas JSON, MCP) **no se mencionan en el README ni en `__init__.py` hasta que
  existan** (lección 5 de v0). Documentarlas en `docs/API.md` con estado "futuro — no
  implementado" es válido; importarlas o listarlas en extras sin código real, no.
- Si un cliente de una API externa se inicializa, debe usarse. No cablear imports muertos.

## Tests

> **TDD selectivo.** En el núcleo, el test va **antes** del código. Pero **no se testea cada
> cosa**: se testea donde hay lógica, un contrato o riesgo de regresión; no wrappers finos,
> plumbing de Click, ni el cliente HTTP de terceros. La disciplina completa (qué SÍ / qué NO) y
> los tests concretos por hito están en `docs/ROADMAP/` (§"Disciplina de tests" + cada hito).

- **El núcleo se testea primero, sin red ni servidores** (Hitos 1 y 2). Tests sobre
  `Corpus`, proyectores y analizadores con datos sintéticos pequeños y **resultados
  conocidos** calculados a mano.
- **Tests para `Source`**: `OpenAlexSource` contra respuestas **mockeadas**
  (`httpx.MockTransport`), incluyendo el parser defensivo del `abstract_inverted_index`;
  `BibtexSource` sobre `.bib` con campos opcionales ausentes (regresión del bug T1 / `KeyError`).
- **Tests para `Forager`**: orden del ranking por *information scent*, preview/tope sin mutar el
  corpus.
- **Tests para `DuckDBStore`**: persistir → releer en instancia nueva (acumulación entre
  corridas), idempotencia de `persist`, procedencia/curación recuperables — DuckDB en proceso.
- **Tests para `Enricher`** con respuestas de la API **mockeadas**. **Sin red en CI.**
- **Tests para `Neo4jStore`** contra una Neo4j efímera (Testcontainers) o mockeando el
  driver. Marcados como `integration`.
- **Tests para `CorpusSnapshot`**: sellar, recargar, comparar `corpus_hash` estable,
  detectar `schema_version` incompatible.
- **Tests de contrato `--json` del CLI** (Hito 6): la forma de la salida no driftea; mapeo de
  errores a exit codes.
- Cada test debe poder correr en aislamiento: nada de orden implícito, nada de
  fixtures que compartan estado mutable entre tests.

## Estructura de un commit / PR (Conventional Commits)

Mensajes en español, imperativo, formato
[Conventional Commits](https://www.conventionalcommits.org/) estricto:

```
<tipo>(<alcance>): <descripción corta en imperativo, español, sin punto final>

<cuerpo opcional: por qué, no qué>

<footer opcional: BREAKING CHANGE: ... o referencia a issue>
```

Tipos: `feat` (Added), `fix` (Fixed), `refactor` (Changed), `perf` (Changed),
`docs` (no release), `test` (no release), `chore` (no release), `build` (no
release), `ci` (no release), `style` (no release). Alcance sugerido:
`corpus`, `sources`, `foraging`, `preprocessors`, `filters`, `enrichers`,
`networks`, `exporters`, `stores`, `cli`. Detalle completo en
[`CONTRIBUTING.md`](CONTRIBUTING.md).

- Cambios de código van con su test en el mismo commit/PR.
- Cambios a contratos públicos (`docs/API.md`) se discuten en un ADR nuevo en
  `docs/decisiones/` antes de mergear.
- Breaking changes: `BREAKING CHANGE:` en el footer del commit. Bumpea MINOR
  (o MAJOR si estamos en `1.x+`). Ver [`VERSIONING.md`](VERSIONING.md).

## Versionado

**SemVer estricto** (`MAJOR.MINOR.PATCH`). Mientras la mayor sea `0`, la API
se considera inestable: cualquier cambio visible al usuario (no bugfix) bumpa
MINOR. El congelamiento en `1.0.0` requiere API pública estable, cobertura de
tests razonable y un caso real validado (el caso **IED** reproducido; ver PRD §10).
Detalle y tabla de ejemplos en [`VERSIONING.md`](VERSIONING.md).

## Changelog

**Keep a Changelog**. El `CHANGELOG.md` lo **gestiona `release-please`** (ya conectado): su
PR de release agrega la sección nueva desde los Conventional Commits que llegan a `main`. Las
secciones por debajo de `[0.3.0]` son el historial previo a la conexión (mantenido a mano); de
ahí en adelante las gestiona el bot.
Plantilla en [`docs/RELEASE_TEMPLATE.md`](docs/RELEASE_TEMPLATE.md).

## Dónde mirar primero según la tarea

- Empezar cualquier hito → `docs/ROADMAP/`: historias (PRD §7), criterios de
  aceptación (DoD) y los tests TDD a escribir.
- Tocar el modelo de datos → `docs/API.md` §1, `docs/ARCHITECTURE.md` §3,
  [ADR 0006](docs/decisiones/0006-tabla-canonica-y-networkspec.md).
- Añadir una red nueva → `docs/ARCHITECTURE.md` §3.2, tabla de proyectores en
  `docs/API.md` §7.
- Sembrar / forrajear → `docs/API.md` §2 (`Source`/OpenAlex) y §5 (`Forager`),
  [ADR 0007](docs/decisiones/0007-openalex-backbone.md),
  [ADR 0008](docs/decisiones/0008-wedge-forrajeo.md).
- Persistencia / biblioteca viva → `docs/API.md` §4,
  [ADR 0009](docs/decisiones/0009-biblioteca-viva-duckdb.md).
- Normalización / thesaurus → `docs/API.md` §6,
  [ADR 0011](docs/decisiones/0011-thesaurus-multilingue.md).
- Añadir una costura (`Source` / `Enricher` / `Store`) → `docs/API.md` §2-4, ADR
  correspondiente, `docs/Notas/01-lecciones-v0.md` (reglas 1, 3, 5, 6, 7).
- CLI agente-native → `docs/API.md` §convenciones, `docs/ARCHITECTURE.md` §6.3,
  [ADR 0010](docs/decisiones/0010-agente-native-columna.md) (Hito 6).
- Capa D / `NetworkSpec` (`build --spec`) → `docs/API.md` §10.
- Proveedores / carriles / identidad → `docs/API.md` §2 y §4.0, ADR 0053/0054/0055.
- Decisiones de dependencias / extras → `docs/decisiones/0005-...`.
- Cambios al método bibliométrico (qué cuenta como co-citación, umbrales) →
  `docs/Notas/metodología.md`.
