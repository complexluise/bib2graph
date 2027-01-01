# CLAUDE.md

Guía para agentes (Claude Code y otros). La **fuente canónica** —estado del proyecto,
comandos, convenciones de código, estructura de paquetes, tests— es **[`AGENTS.md`](AGENTS.md)**:
léela antes de tocar nada. Este archivo solo fija lo mínimo imprescindible para no duplicar
(evitar drift); el detalle vive en `AGENTS.md` y `CONTRIBUTING.md`.

## Flujo de trabajo básico (NO te lo saltes)

Modelo **GitFlow-lite** — detalle en [`AGENTS.md`](AGENTS.md) §Flujo de trabajo y
[`CONTRIBUTING.md`](CONTRIBUTING.md):

- **`dev`** = rama de integración y default del repo (aquí se acumula el trabajo).
  **`main`** = estable/release (recibe `dev` al liberar y los hotfixes). **Ambas protegidas**: PR + CI verde obligatorios, nunca pushear directo.
- **Un cambio:** crear la rama desde `dev` → commits Conventional Commits → `gh pr create --base dev`
  → CI verde → `gh pr merge --squash`.
- **Liberar** (cuando hay varias cosas en `dev`): PR `dev → main` con **merge commit** →
  `release-please` abre el PR de release → mergearlo crea tag + GitHub Release. **No** bumpees
  versión ni edites `CHANGELOG.md` a mano.
- **Hotfix** (un `fix` sobre la versión publicada; `dev` puede tener trabajo de la próxima release):
  crear la rama `hotfix/...` desde **`main`** → solo `fix:` → `gh pr create --base main` → squash → PR de
  release patch. El sync `main → dev` lo hace solo el job `back-merge`. No mandar el fix también a `dev`.
- **Tres tipos de PR:** el de trabajo (manual, a `dev`), el hotfix (manual, a `main`) y el de release
  (lo crea release-please solo).

## Reglas que no se negocian

- **uv** para todo (`uv sync`, `uv run …`); no `pip`, no editar `[project.dependencies]` a mano.
- **Workspace por investigación** (ADR 0029): una investigación = una carpeta con `workspace.json`,
  **única** unidad canónica. Se arranca con `b2g init <name>` (o `b2g init .`) y, trabajando
  **dentro** de ella, los comandos se resuelven por ambiente. La opción global `--workspace` es
  opcional; **`--store` y el modo degenerado del `.duckdb` suelto fueron eliminados (#75, BREAKING)** —
  un `.duckdb` legacy se adopta con `b2g init .`.
- **Conventional Commits** estricto. Un PR = una idea, con sus tests.
- **Idioma:** la documentación, los mensajes y los comentarios se escriben en español neutro
  (Colombia) con trato de tú; sin voseo.
- Gate antes de PR: `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest`.
- **Leer `docs/ROADMAP/` antes de empezar un hito** (historias del PRD §7, DoD, tests TDD).
- Cambios a contratos públicos (`docs/API.md`) → ADR nuevo en `docs/decisiones/` antes de mergear.
