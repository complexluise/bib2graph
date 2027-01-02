# 0073 — Vender la skill `mapeo-estado-arte` en el wheel y distribuirla con `b2g skill add --skill`

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2027-01-01
- **Decidido por:** el **PO** abrió [#454](https://github.com/complexluise/bib2graph/issues/454) con el
  DoD (skill versionada en el repo, `skill add` la instala con un flag, dependencias fuera del núcleo,
  CI que corre A–E sin red, ADR 0073). La forma concreta (ubicación, `--skill`, PEP 723 + extra
  `[mapeo]`, qué se reescribió de los scripts) es **síntesis de la IA**, pendiente de validación del PO
  (`registro-ia.md`, 0073.x).
- **Milestone:** 0.18.0. Aditivo: `skill add` sin `--skill` hace lo mismo que antes; envelope
  `schema="1"` con campos nuevos (`skill`, `skills`).
- **Enmienda a:** [0039](0039-skill-comando-meta-distribucion.md) y
  [0046](0046-skill-distribucion-agnostica-proveedor.md) (una sola skill, "solo markdown").
- **Relacionada con:** [0022](0022-producto-sin-ia-generativa.md) (el motor no usa IA),
  [0047](0047-frontera-de-alcance-bib2graph-vs-producto.md) (frontera del motor),
  [0005](0005-dependencias-extras.md) (matriz de extras), y los contratos que la skill consume:
  [0050](0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) (arrow),
  [0065](0065-comunidad-y-metadatos-por-nodo-en-exports-y-lecturas.md) (`export --fields`),
  [0066](0066-panel-de-salud-del-corpus-en-status.md) (`status → health`),
  [0069](0069-curacion-rica-etiquetas-topicos-lote-snapshot.md) (`curate tag`, `build --tag`,
  `snapshot --label`) y [0070](0070-dedup-versiones-del-mismo-trabajo.md) (`curate dedup`).

## Contexto

La skill `mapeo-estado-arte` (estado del arte por comunidades y tensiones: partición canónica con
gate, muestreo estratificado, extracción, PID+T y reporte) vivía solo en la carpeta de skills de un
usuario, sin git. El QA de la skill (local) la encontró rota por desajuste con la
CLI (`b2g enrich`, `build --scope all`) y recomendó versionarla en el repo: depende de contratos
públicos de bib2graph (arrow, `nodos.csv`, `status --json`, flags) que cambian entre versiones, y el
repo ya tiene el mecanismo que evita ese drift para la skill `bib2graph` (vendida en el wheel +
test que exige que todo `b2g … --flag` citado exista).

Dos diferencias con la skill `bib2graph`: trae **scripts Python** (A–E) y esos scripts necesitan
dependencias pesadas que el núcleo no tiene (igraph, leidenalg, pandas, matplotlib, markdown).

## Decisión

### D1 — Ubicación y tabla de skills

- La skill vive en `src/bib2graph/skills/mapeo-estado-arte/` (`SKILL.md`, `reference/`, `assets/`,
  `scripts/`) y viaja en el wheel por el `packages = ["src/bib2graph"]` existente.
- La skill `bib2graph` **se queda** en `src/bib2graph/skill/`: moverla cambiaría la ruta que
  documentan 0039/0046 y el `skill --help` sin ganar nada. Unificar en `skills/` queda para otro PR.
- `cli/commands/skill.py` modela la skill como dato (`_Skill`: nombre, carpeta en el paquete,
  descripción, `how_to`), igual que el provider en 0046. El provider pasa a guardar la **raíz** de
  skills; el destino es `<raíz>/<nombre de la skill>`.

### D2 — `b2g skill add --skill bib2graph|mapeo-estado-arte|all`

- Default `bib2graph`: sin el flag, el comportamiento y las rutas son los de antes.
- `all` instala ambas. **Se valida todo antes de copiar**: si un destino difiere y no hay `--force`,
  falla sin escribir nada.
- Idempotencia igual que 0039; la comparación ignora `__pycache__`/`*.pyc` (correr los scripts los
  genera y no es una edición del usuario). La copia tampoco los lleva.
- `data` conserva los campos de primer nivel (de la primera skill) y suma `skill` y `skills` (lista
  por skill). `skill providers` suma `skills`, `default_skill` y `skills_root_project/_user`;
  `project_root`/`user_root` siguen apuntando a la skill default.
- `skill --help` dice que `bib2graph` es solo markdown y que `mapeo-estado-arte` trae scripts que
  `add` **no ejecuta**.

### D3 — Dependencias: PEP 723 en cada script + extra `[mapeo]` (no al núcleo)

- Cada script declara sus dependencias en un bloque PEP 723; el investigador los corre con
  `uv run scripts/x.py .` y uv arma un entorno efímero. Reemplaza las listas `--with …` que había que
  copiar a mano (eran parte de lo que se rompía).
- El extra `bib2graph[mapeo]` declara las mismas dependencias que no están en el núcleo (igraph,
  leidenalg, numpy, pandas, matplotlib, markdown). Sirve al CI (`uv sync --all-extras`, sin tocar los
  workflows) y a quien prefiera un entorno único.
- Un test exige que ambas listas coincidan: cada dependencia PEP 723 está en el extra o en el núcleo,
  y el extra no tiene nada que ningún script use.
- **Por qué no solo `uv run --with`:** una lista que hay que tipear en cada llamada (`D_A`, `D_B`,
  `D_E` en la versión anterior) se desincroniza de lo que el script importa. **Por qué no solo el
  extra:** los scripts se corren en la investigación, fuera del entorno de la herramienta
  (`uv tool install bib2graph` lo aísla), así que el extra solo no alcanza al investigador.
  **Por qué no al núcleo:** leidenalg/igraph/matplotlib son pesados y solo los usa esta skill (0005).

### D4 — Los scripts no son parte del paquete importable

- No se importan desde `bib2graph` y la carpeta tiene guion (no es nombre de módulo). Quedan
  **fuera de mypy strict** (`exclude` en `[tool.mypy]`): corren en otro entorno y usan librerías
  sin stubs. Sí pasan **ruff** (lint + format), con `RUF001-003` ignorados en esa carpeta por la
  prosa en español con γ, ×, –.
- La frontera de 0047 se mantiene: el motor no importa nada de la skill y la skill solo lee lo que
  exporta la CLI (nunca `library.duckdb`). Los scripts son análisis deterministas; el LLM del
  usuario hace la interpretación (0022 intacto).

### D5 — Scripts actualizados a las salidas nuevas de la CLI

- **A**: título completo y `n_references` (normalización Salton) salen de `nodos.csv`
  (`export --format csv --fields …`, 0065). El arrow queda como fallback para exports sin `--fields`.
  Los remedios del gate imprimen comandos con `--fields`, `--tag` y `curate dedup`.
- **B**: estrato dirigido por **etiqueta** (`muestreo.dirigido.etiqueta` → papers de
  `b2g curate tag`, exportados con `export --format arrow --tag`), además de CSV y regex.
- **E**: idiomas, cobertura de abstract/DOI/referencias y duplicados probables salen de
  `status --json → health` (0066); el proveedor sale de `status.providers`. El snapshot se pide con
  `--label` (0069) y el reporte cita su carpeta.
- `SKILL.md`: se trabaja parado en la investigación (sin `--workspace`), `curate dedup` antes del
  build, `build --tag` para capas, `read top --by-community` y `read refs --top` como lecturas de
  apoyo. Se quitaron las referencias a investigaciones concretas y la clave vieja
  `relevancia_unal`.

### D6 — CI

- `tests/unit/test_skill_add.py`: los tests anti-drift (verbos, `--flag` citados, índice de
  `reference/`) se parametrizan por skill; en `mapeo-estado-arte` también escanean `scripts/*.py`
  (imprimen comandos b2g). Más: instalación con `--skill`, atomicidad de `all`, `__pycache__`,
  `providers`, PEP 723 = extra, sin rutas absolutas ni emails.
- `tests/integration/test_skill_mapeo_pipeline.py`: arma una investigación sintética sin red (4
  grupos de acople), instala la skill con `run_skill_add`, exporta con la CLI y corre A→E como
  subprocesos (~30 s). Comprueba el gate (B sale con 3 sobre una partición inválida) y que E se niega
  sin snapshot. Sin el extra instalado se salta con `importorskip`.

## Consecuencias

- La skill y la CLI van en la misma versión: un cambio de flag que rompa la skill rompe el CI del PR
  que lo introduce.
- El wheel suma ~100 KB de texto y scripts; el núcleo no suma dependencias.
- `uv.lock` suma las dependencias del extra (solo se instalan con `--extra mapeo`/`--all-extras`).
- Riesgo: el test de integración depende de que haya wheels de leidenalg/igraph para las Python del
  CI (3.11/3.12 en Linux: las hay).
