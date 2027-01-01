# Versionado — SemVer estricto

> `bib2graph` adopta [Semantic Versioning 2.0.0](https://semver.org/lang/es/)
> estricto. Este doc explica cómo se aplica y cómo se automatiza el proceso.

## La regla

Dado un versionado `MAJOR.MINOR.PATCH` (ej. `0.3.2`):

- **MAJOR** se incrementa cuando hay **cambios incompatibles** en la API
  pública (lo declarado en `docs/API.md`).
- **MINOR** se incrementa cuando hay **funcionalidad nueva compatible hacia
  atrás**.
- **PATCH** se incrementa cuando hay **bugfixes compatibles hacia atrás**.

## Mientras estemos en `0.y.z`

Mientras la versión mayor sea `0` (es decir, hasta que se publique `1.0.0`),
la API se considera **inestable**: cualquier cambio `MINOR` puede traer
cambios incompatibles. La regla durante `0.y` es:

- `0.MINOR.PATCH` → `0.(MINOR+1).0` cuando hay **cualquier cambio visible al
  usuario** (feature, refactor que toca la API, o breaking change).
- `0.y.PATCH` → `0.y.(PATCH+1)` solo para bugfixes internos que no cambian
  la API.

Una entrada `BREAKING:` en el CHANGELOG corresponde a un bump de MINOR (no
de MAJOR) mientras estemos en `0.y`. Al llegar a `1.0.0`, los breaking
cambies sí bumpan MAJOR.

## Congelar la API: `1.0.0`

`1.0.0` se publica cuando:

- La API pública de `docs/API.md` se considera estable y revisada.
- Hay cobertura de tests razonable sobre el núcleo y las costuras por
  defecto (`BibtexSource`/`OpenAlexSource`, `InMemoryBackend`/`DuckDBBackend`
  + `DuckDBStore`, los proyectores).
- Hay al menos un caso real validado: el caso **IED** (intercambio ecológico
  desigual) reproducido end-to-end desde la ecuación con la lib (ver
  `docs/PRD.md` §10 y `docs/Notas/05-sandbox-ied.md`). El estudio de
  semiconductores queda como caso **documentado** adicional en metodología, no
  como el reproducido.
- Hay documentación de usuario completa (README + ejemplo end-to-end).

Hasta entonces, los breaking changes están permitidos y son **bienvenidos
si simplifican el diseño**, mientras estén justificados en un ADR y
documentados con `BREAKING:` en el commit.

## ¿Qué cuenta como "API pública"?

Lo declarado en `docs/API.md`:

- Clases, funciones y dataclasses exportadas desde `bib2graph` y sus
  submódulos.
- Los formatos de archivos de I/O: schema de la tabla Arrow, schema del
  `manifest.json`, formatos de export (GraphML, CSV).
- Los nombres de subcomandos del CLI y la forma del JSON de `--json`.
- Los nombres de extras de instalación (`[bibtex]`, `[mapeo]`; `[s2]`, `[neo4j]` y `[viz]`
  están declarados vacíos). Nota: `duckdb` **no** es un extra — es dependencia del núcleo
  (biblioteca viva, ADR 0009), compatible con DuckDB 1.x y 2.x (ADR 0061).

Lo que **no** cuenta: funciones y clases privadas (prefijo `_`), módulos
internos, mensajes de error exactos, orden de columnas en exportaciones
CSV no documentado.

## Automatización

Las releases las maneja [`release-please`](https://github.com/googleapis/release-please),
**ya conectado** en `.github/workflows/release-please.yml` (config en
`release-please-config.json` + `.release-please-manifest.json`):

1. Mergeas PRs a `main` (el `dev → main` de una release o un hotfix `fix:`, ver
   `CONTRIBUTING.md` §Hotfix) con Conventional Commits bien escritos (el gate de CI
   —`.github/workflows/ci.yml`: ruff + mypy + pytest— debe estar verde).
2. `release-please` abre/actualiza un PR de release con:
   - `CHANGELOG.md` actualizado (sección nueva con Added/Changed/Fixed/...).
   - Bump de versión en `pyproject.toml`.
   - `uv.lock` sincronizado con ese bump: como `release-please` no conoce el lockfile,
     el job `sync-lockfile` corre `uv lock` sobre la rama del PR de release y empuja el
     lockfile ahí (sin esto el campo de versión del lockfile driftaba un release por vez, #294).
3. Revisas el PR de release. Si está bien, lo mergeas.
4. Al mergear, se taggea `vX.Y.Z`, se crea el **GitHub Release** y el job `publish` publica el
   paquete en PyPI.

> **Sobre el token del PR de release.** El workflow usa
> `token: ${{ secrets.RELEASE_PLEASE_TOKEN || secrets.GITHUB_TOKEN }}`. Si se
> configura el secret **`RELEASE_PLEASE_TOKEN`** (un PAT), el PR de release lo
> crea ese token y **sí dispara el CI** sobre el PR — los commits hechos con el
> `GITHUB_TOKEN` por defecto **no** disparan workflows (límite de GitHub Actions
> contra recursión). Sin ese secret, el PR de release queda sin CI propio y se
> mergea con bypass de admin.

## Publicación a TestPyPI / PyPI (Trusted Publishing, OIDC)

La publicación usa **Trusted Publishing** (OIDC) — sin tokens ni secrets en el repo.

- **TestPyPI** (`.github/workflows/publish-testpypi.yml`, **disparo manual** `workflow_dispatch`):
  `uv build` + publish a `https://test.pypi.org/legacy/`. Sirve para probar el paquete
  (`pip install -i https://test.pypi.org/simple/ bib2graph`) antes de productivo.
  **Setup una sola vez** en https://test.pypi.org (Your account → Publishing → *pending publisher*):
  Project `bib2graph`, Owner `complexluise`, Repo `bib2graph`, Workflow `publish-testpypi.yml`,
  Environment `testpypi`.
- **PyPI productivo** (`.github/workflows/publish-pypi.yml`): lo invoca el job `publish` de
  `release-please.yml` al crearse el GitHub Release (también se puede disparar a mano como
  respaldo). Mismo mecanismo OIDC, con el *trusted publisher* configurado en https://pypi.org.

No te fíes de `cz bump --dry-run` para anticipar la versión: parte de
`[tool.commitizen].version`, que no sigue a release-please. La versión la decide
release-please (commitizen solo valida el formato de los commits).

## Versionado de snapshots y schemas

Independiente de la versión de la lib, el schema del corpus tiene su propio
`schema_version` (hoy `"5"`): lo llevan el store DuckDB y el `manifest.json` de cada
`CorpusSnapshot`. Si cambia el schema de la tabla (agregar o renombrar columnas), se sube
`schema_version`. La lib abre stores y snapshots anteriores con migración explícita: un store
`"1"`–`"4"` se respalda (`<store>.schema-v<N>.pre-v5.bak`) y se migra al abrirlo (ADR 0078); una
versión anterior de la lib ya no abre el store migrado. Si la migración es imposible, falla
ruidoso con un mensaje claro.

## Ejemplos

| Cambio | Bump | Entrada CHANGELOG |
|--------|------|-------------------|
| `feat(networks): añadir NetworkSpec con loader YAML` (estando en `0.2.3`) | `0.3.0` | Added |
| `fix(bibtex): defensa ante campos faltantes` (estando en `0.2.3`) | `0.2.4` | Fixed |
| `refactor(corpus): cambiar firma de `Corpus.merge`` con `BREAKING CHANGE:` (estando en `0.2.3`) | `0.3.0` | BREAKING (sección Changed, con header) |
| `feat(cli): añadir subcomando `b2g inspect`` (estando en `1.2.3`) | `1.3.0` | Added |
| `fix(cli): exit code incorrecto en `b2g build --json`` (estando en `1.2.3`) | `1.2.4` | Fixed |
| Cualquier cambio en `0.y` que no sea bugfix | bump de MINOR | según tipo |
