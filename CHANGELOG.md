# Changelog

Todos los cambios notables de `bib2graph` se documentan acá. El formato sigue
[Keep a Changelog](https://keepachangelog.com/es/1.1.0/), y este proyecto
adopta [Semantic Versioning](https://semver.org/lang/es/) (ver
[`VERSIONING.md`](./VERSIONING.md)).

Este changelog lo **gestiona `release-please`** (ya conectado; ver
[`VERSIONING.md`](./VERSIONING.md) y ADR 0006): su PR de release actualiza esta sección
desde los Conventional Commits y bumpea `pyproject.toml`. Al mergear ese PR se crea el tag
`vX.Y.Z` y el GitHub Release. Las secciones por debajo de `[0.3.0]` son el historial previo a
la conexión del tooling (se mantuvieron a mano); de acá en adelante las gestiona el bot.

## [0.18.0](https://github.com/complexluise/bib2graph/compare/v0.17.1...v0.18.0) (2027-01-01)


### Actualizar desde 0.17.x

* Al abrir un workspace, bib2graph guarda primero un respaldo `<store>.schema-vN.pre-v5.bak` y después migra el store a schema v5. Si el respaldo falla, no migra. bib2graph 0.17.x no abre un store v5, pero sí el respaldo.
* `work_type` y `cited_by_count` quedan vacíos en los stores existentes hasta re-hidratar (`b2g hydrate`) o volver a sembrar.
* `curate dump` escribe el CSV con BOM UTF-8 para Excel: los scripts que lo lean deben usar `utf-8-sig`.

### ⚠ BREAKING CHANGES

* **corpus:** los stores se migran a schema_version "5" al abrirse y una bib2graph anterior ya no los abre. El Arrow del corpus y curate dump suman columnas, y cited_by_count en curate dump y en los nodos de red pasa a ser el conteo global del proveedor (el anterior es cited_by_in_corpus).

### Features

* **corpus:** guardar work_type y cited_by_count en el corpus canónico (schema v5) ([#460](https://github.com/complexluise/bib2graph/issues/460)) ([8f92350](https://github.com/complexluise/bib2graph/commit/8f923500f42a2754860d0a88d3e26e6ce2f56681))
* **curate:** dedup de versiones del mismo trabajo ([#441](https://github.com/complexluise/bib2graph/issues/441)) ([#448](https://github.com/complexluise/bib2graph/issues/448)) ([75f3437](https://github.com/complexluise/bib2graph/commit/75f343711aa306fb466d8e6fef3b68b4399eda83))
* **curate:** etiquetas/capas, filtro por tópico, apply en lote y snapshot sin pisar ([#450](https://github.com/complexluise/bib2graph/issues/450)) ([d1a89f9](https://github.com/complexluise/bib2graph/commit/d1a89f9f931f10ced818f85fe3d03c1421f3786b)), refs [#440](https://github.com/complexluise/bib2graph/issues/440)
* **export,read:** comunidad y metadatos por nodo, read top --by-community, export --fields y más --group-by ([#445](https://github.com/complexluise/bib2graph/issues/445)) ([be0bb95](https://github.com/complexluise/bib2graph/commit/be0bb953f67edf6d4be848957caaf4528bf4faa1)), refs [#436](https://github.com/complexluise/bib2graph/issues/436)
* **read:** leer e incorporar la base intelectual (read refs y chain --materialize) ([#449](https://github.com/complexluise/bib2graph/issues/449)) ([6195044](https://github.com/complexluise/bib2graph/commit/61950441ae0aef8cdcb30d077e50995deba75b9a)), refs [#435](https://github.com/complexluise/bib2graph/issues/435)
* **seed:** calibrar antes de sembrar — preview con universo, lote, tipo/idioma y etiquetas ([#446](https://github.com/complexluise/bib2graph/issues/446)) ([874f050](https://github.com/complexluise/bib2graph/commit/874f050729fc60e93a43ffca1879445b4b5295a2)), refs [#438](https://github.com/complexluise/bib2graph/issues/438)
* **seed:** sembrar desde listas, autores o institución e hidratar faltantes ([#452](https://github.com/complexluise/bib2graph/issues/452)) ([9138782](https://github.com/complexluise/bib2graph/commit/9138782eca64231af0ff98f215675e7daaad6538))
* **skill:** vender mapeo-estado-arte en el wheel e instalarla con skill add --skill ([#459](https://github.com/complexluise/bib2graph/issues/459)) ([9b9bd98](https://github.com/complexluise/bib2graph/commit/9b9bd987d6f30c8c9467f7cd113f8cdaa605ec8b)), refs [#454](https://github.com/complexluise/bib2graph/issues/454)
* **status:** panel de salud y cobertura del corpus (bloque health) ([#443](https://github.com/complexluise/bib2graph/issues/443)) ([7f6b7dd](https://github.com/complexluise/bib2graph/commit/7f6b7dd5d9d48b965adab660af635364ee25e2e0)), refs [#437](https://github.com/complexluise/bib2graph/issues/437)


### Bug Fixes

* carril vacío no deja la cache stale (C-7) y export arrow más rápido en redes densas (C-8) ([#470](https://github.com/complexluise/bib2graph/issues/470)) ([f71cc8d](https://github.com/complexluise/bib2graph/commit/f71cc8dd9d2bc965a1d8b365586e7b16de07d7c8))
* **cli:** pulido de mensajes y salidas, envelope ante errores inesperados y UTF-8 en la ingesta ([#447](https://github.com/complexluise/bib2graph/issues/447)) ([706aac0](https://github.com/complexluise/bib2graph/commit/706aac00a91d1d6452c4bbb24a0d34d8b63e3ee9)), refs [#433](https://github.com/complexluise/bib2graph/issues/433)
* **curate:** selector sin acentos, duplicados coherentes, CSV de Excel y etiquetas en exports ([#467](https://github.com/complexluise/bib2graph/issues/467)) ([5498f31](https://github.com/complexluise/bib2graph/commit/5498f31ee69daff41f73cda0608b509e5cca5cd0))
* export con red desactualizada, cache falsa tras migrar, .bib con llaves rotas y mensajes de store y validate ([#456](https://github.com/complexluise/bib2graph/issues/456)) ([#457](https://github.com/complexluise/bib2graph/issues/457)) ([f0d11d4](https://github.com/complexluise/bib2graph/commit/f0d11d455883aafc429f4e1085d29aa677a67504))
* hallazgos de la verificación pre-release 0.18 (BibTeX, seed --authors, aviso de migración) ([#471](https://github.com/complexluise/bib2graph/issues/471)) ([67c0091](https://github.com/complexluise/bib2graph/commit/67c00913bfef638ad9bd0bc41cbda2af2f23b797))
* **merge:** conserva references_doi alineado a references_id y avisa el corte del forward por --budget ([#442](https://github.com/complexluise/bib2graph/issues/442)) ([2646cbf](https://github.com/complexluise/bib2graph/commit/2646cbf02d10f5e2c72dd150be3c1002f25e76c0)), refs [#431](https://github.com/complexluise/bib2graph/issues/431) [#432](https://github.com/complexluise/bib2graph/issues/432)
* respaldo antes de migrar, export con redes desactualizadas, BibTeX, schema y mensajes (simulaciones 0.18) ([#468](https://github.com/complexluise/bib2graph/issues/468)) ([4815f3b](https://github.com/complexluise/bib2graph/commit/4815f3b8361c41e199dcb011f01c97f8a8682fe0))
* **seed,chain,hydrate:** reanudar forward con --budget, hydrate --budget y avisos de siembra (ADR 0076) ([#469](https://github.com/complexluise/bib2graph/issues/469)) ([9787f5e](https://github.com/complexluise/bib2graph/commit/9787f5e7bdf01cfe9b6de336222ed18431453329))
* **skill:** scripts de mapeo-estado-arte sin tracebacks, esquema de pidt.json y preview con costo ([#466](https://github.com/complexluise/bib2graph/issues/466)) ([9cda368](https://github.com/complexluise/bib2graph/commit/9cda36820b0990bbd742227f39060da9fce2cc70))


### Performance Improvements

* **networks:** build y read top terminan en redes densas ([#455](https://github.com/complexluise/bib2graph/issues/455)) ([#461](https://github.com/complexluise/bib2graph/issues/461)) ([d6012d9](https://github.com/complexluise/bib2graph/commit/d6012d9d27c77150a108fa2d697928fe3794b08b))
* **seed:** ingesta incremental sin reescribir el carril ([#451](https://github.com/complexluise/bib2graph/issues/451)) ([#458](https://github.com/complexluise/bib2graph/issues/458)) ([554f1ec](https://github.com/complexluise/bib2graph/commit/554f1ecab23d111756ca5d354a059824fb53ba88))


### Documentation

* **skill:** actualiza la skill bib2graph con lo aprendido en el uso real ([#444](https://github.com/complexluise/bib2graph/issues/444)) ([da0d70d](https://github.com/complexluise/bib2graph/commit/da0d70df9c0f469a854acae2d2ba0a131d165960))
* **skill:** cubrir en las skills todas las funciones de 0.18 ([#465](https://github.com/complexluise/bib2graph/issues/465)) ([6ca1a71](https://github.com/complexluise/bib2graph/commit/6ca1a71529d03f680b44fd6a26aa49f450f1fe5c))

## [0.17.1](https://github.com/complexluise/bib2graph/compare/v0.17.0...v0.17.1) (2027-01-01)


### Bug Fixes

* **chain:** el forward ya no se cae tras una pasada refs→DOI ([#430](https://github.com/complexluise/bib2graph/issues/430)) ([94e6f26](https://github.com/complexluise/bib2graph/commit/94e6f2681edd5346a2b5ee3e181413002e6783b7))

## [0.17.0](https://github.com/complexluise/bib2graph/compare/v0.16.0...v0.17.0) (2027-01-01)


### Features

* cocitación vacía coherente en build, scope del build en el Arrow y read stats por idioma/proveedor ([#421](https://github.com/complexluise/bib2graph/issues/421)) ([bbb9189](https://github.com/complexluise/bib2graph/commit/bbb91892f34e16c4d9c1e951ca1bfaa0f5458acf)), refs [#385](https://github.com/complexluise/bib2graph/issues/385)


### Bug Fixes

* **chain:** ranking forward vacío tras corrida abortada ([#399](https://github.com/complexluise/bib2graph/issues/399)) y caché del mapeo parcial ref→DOI ([#396](https://github.com/complexluise/bib2graph/issues/396)) ([#422](https://github.com/complexluise/bib2graph/issues/422)) ([eec8aba](https://github.com/complexluise/bib2graph/commit/eec8aba39b5b1b835a431d88664cfeb318687d88))
* **cli:** avisos accionables para el flujo --from-bib sin red ([#266](https://github.com/complexluise/bib2graph/issues/266)) ([#410](https://github.com/complexluise/bib2graph/issues/410)) ([ffeed05](https://github.com/complexluise/bib2graph/commit/ffeed05437d4d64c9c924ae3f3e2b0797bce74a5))
* **deps:** pyarrow&gt;=26.0.1 (alerta crítica Brotli), tipado con pyarrow-stubs y dependabot ([#409](https://github.com/complexluise/bib2graph/issues/409)) ([b0f9b3f](https://github.com/complexluise/bib2graph/commit/b0f9b3f8ba03885bc1c395b2ca26dba0e2cdb209)), refs [#406](https://github.com/complexluise/bib2graph/issues/406)
* snapshot de todos los carriles, estado del lazo al restaurar y fusión determinista en la migración v4 ([#423](https://github.com/complexluise/bib2graph/issues/423)) ([6884f2d](https://github.com/complexluise/bib2graph/commit/6884f2dcf95c9c3db3af834b2cbd066cc4a3ddab)), refs [#394](https://github.com/complexluise/bib2graph/issues/394)

## [0.16.0](https://github.com/complexluise/bib2graph/compare/v0.15.3...v0.16.0) (2026-12-31)


### ⚠ BREAKING CHANGES

* **store:** el store DuckDB pasa a v4 (v1→v2 carriles por proveedor con PK (id, provider); v2→v3 clave tt: normalizada; v3→v4 normalizador único de DOI). Abrir un store viejo lo migra una sola vez y sin downgrade: la 0.15 ya no lo abre. Corré `b2g snapshot create` antes de actualizar.
* **corpus:** cambian los ids `tt:` de papers sin DOI ni source_id, y los ids `doi:` de papers cuyo DOI traía prefijos no canónicos (`doi:`, `dx.doi.org/...`).
* **build:** `b2g build` y `b2g read top` excluyen por defecto a los papers rechazados (scope `active`). Para el comportamiento anterior, `--scope all`.
* **seed:** re-ingerir una semilla ya no le quita `is_seed`.

### Features

* **store:** curación de papers sin DOI entre carriles por equivalencias ([#351](https://github.com/complexluise/bib2graph/issues/351)) ([#377](https://github.com/complexluise/bib2graph/issues/377)) ([98e44cd](https://github.com/complexluise/bib2graph/commit/98e44cd3ace1d047e519bd2f1a89f3879245af01))
* **identity:** un solo normalizador de DOI y migración del store v3→v4 ([#353](https://github.com/complexluise/bib2graph/issues/353)) ([#376](https://github.com/complexluise/bib2graph/issues/376)) ([a93bbb6](https://github.com/complexluise/bib2graph/commit/a93bbb630a109d5163b0cb59c7d28735d874e141))
* **build:** build y read top excluyen a los rechazados por defecto con el scope active ([#360](https://github.com/complexluise/bib2graph/issues/360)) ([#375](https://github.com/complexluise/bib2graph/issues/375)) ([03548c8](https://github.com/complexluise/bib2graph/commit/03548c8b9825653d66bd8da63bfca0d71cebb3c5))
* **skill:** la skill asegura la última versión de bib2graph antes de trabajar ([#335](https://github.com/complexluise/bib2graph/issues/335)) ([#370](https://github.com/complexluise/bib2graph/issues/370)) ([f489264](https://github.com/complexluise/bib2graph/commit/f489264a11afef209c62d9abb7cf6f7ee4285f64))
* **sources:** DoajSource — DOAJ como primera fuente Sur-global ([#252](https://github.com/complexluise/bib2graph/issues/252)) ([#354](https://github.com/complexluise/bib2graph/issues/354)) ([d1e014a](https://github.com/complexluise/bib2graph/commit/d1e014a6d2e60b16923048d3d58c5e3d10bb0640))
* **corpus:** clave tt normalizada fuerte para papers sin DOI ([#254](https://github.com/complexluise/bib2graph/issues/254)) ([#350](https://github.com/complexluise/bib2graph/issues/350)) ([4e9ea8f](https://github.com/complexluise/bib2graph/commit/4e9ea8fbb8d7e33d870400bcdcf71f0bd2b38797))
* **cli:** carriles por proveedor en la superficie CLI — --source en lectura, retiro del guard R1 (#253, corte 3b) ([#349](https://github.com/complexluise/bib2graph/issues/349)) ([037b0f0](https://github.com/complexluise/bib2graph/commit/037b0f07be760bafa3f33a613d6fc2e3ac266a52))
* **store:** carriles por proveedor — PK (id, provider), migración v1→v2 y curación por id (#253, corte 3a) ([#347](https://github.com/complexluise/bib2graph/issues/347)) ([f94de4e](https://github.com/complexluise/bib2graph/commit/f94de4e961e40ac1af3b74894c8a35d1164e7c10))
* **sources:** poblar external_ids por engine en cada ingesta (#255, #120) ([#346](https://github.com/complexluise/bib2graph/issues/346)) ([2e12445](https://github.com/complexluise/bib2graph/commit/2e12445aa8ed45787663ee24698a90ef2a17bacc))
* **cli:** selector de proveedor --source + wiring de Semantic Scholar al Forager ([#251](https://github.com/complexluise/bib2graph/issues/251)) ([#345](https://github.com/complexluise/bib2graph/issues/345)) ([548ae86](https://github.com/complexluise/bib2graph/commit/548ae865696fca7b00e4d92f573e4ab9159233e7))
* **sources:** Semantic Scholar como segundo motor (ADR 0042) ([#250](https://github.com/complexluise/bib2graph/issues/250)) ([bdaffc2](https://github.com/complexluise/bib2graph/commit/bdaffc283004a3b98b85086e705af62ceeb04202))

### Bug Fixes

* corte limpio de 0.16 — techo duckdb<2, CI con dependencias nuevas, ruta completa en errores y walk-up real ([#398](https://github.com/complexluise/bib2graph/issues/398)) ([b644306](https://github.com/complexluise/bib2graph/commit/b64430642ee6b45d5b452a5b41b3eed32cf8bb0c))
* **chain:** la pasada refs→DOI avanza bajo --budget, warnings según la causa y budget_used completo ([#395](https://github.com/complexluise/bib2graph/issues/395)) ([70c01b7](https://github.com/complexluise/bib2graph/commit/70c01b791823e7ae69e9bd0770fec1b54ece0a78))
* **cli:** textos de ayuda de chain sin backticks RST ni referencias a docstrings internos ([#391](https://github.com/complexluise/bib2graph/issues/391)) ([bc9f1bd](https://github.com/complexluise/bib2graph/commit/bc9f1bd76cc7aadfb6d5659637097f6e7c90a377))
* reintento ante desconexiones, mensaje de 429, cocitación vacía y texto de terceros ([#389](https://github.com/complexluise/bib2graph/issues/389)) ([4bb299f](https://github.com/complexluise/bib2graph/commit/4bb299f27a5353c2d82e99d4691109efe6405e17))
* **chain:** estado consistente ante fallos y pasada refs→DOI incremental ([#388](https://github.com/complexluise/bib2graph/issues/388)) ([5385fb9](https://github.com/complexluise/bib2graph/commit/5385fb96bf9b06c157f74487c4313b696e154a94))
* conteos reales de chain y seed, .bib sin título visibles y DOI normalizado en restore ([#387](https://github.com/complexluise/bib2graph/issues/387)) ([d05d17b](https://github.com/complexluise/bib2graph/commit/d05d17b7002a0e9cdefcfbc096938b670e73cb2e))
* **sources:** paginación sin key, timeouts con reintento y build que no aborta por la red ([#386](https://github.com/complexluise/bib2graph/issues/386)) ([9dd22be](https://github.com/complexluise/bib2graph/commit/9dd22be8e2a7ced05694d1858585b649122a52dd))
* hallazgos de la auditoría pre-release de 0.16.0 ([#380](https://github.com/complexluise/bib2graph/issues/380)) ([73d8440](https://github.com/complexluise/bib2graph/commit/73d844098f21348018b8c6b6c1166700c375673f))
* **sources:** 401/403 de OpenAlex ya no se reportan como error de conexión ([#356](https://github.com/complexluise/bib2graph/issues/356)) ([#373](https://github.com/complexluise/bib2graph/issues/373)) ([ced2cb4](https://github.com/complexluise/bib2graph/commit/ced2cb4a67e4de902bd22a66597acadffe9f2c9c))
* **seed,validate:** conteo real de papers nuevos y rechazados sin bloquear validate (#359, #337) ([#372](https://github.com/complexluise/bib2graph/issues/372)) ([2afb0c6](https://github.com/complexluise/bib2graph/commit/2afb0c6244ce114522937cf9ea64b2510dd05dcd))
* **cli:** una sola sugerencia para poblar la co-citación ([#357](https://github.com/complexluise/bib2graph/issues/357)) ([#371](https://github.com/complexluise/bib2graph/issues/371)) ([6865022](https://github.com/complexluise/bib2graph/commit/6865022b7ea84355efdf891304b3fd037f42f378))
* **sources:** DoajSource mapea el idioma a ISO 639-1 ([#361](https://github.com/complexluise/bib2graph/issues/361)) ([#368](https://github.com/complexluise/bib2graph/issues/368)) ([62ba912](https://github.com/complexluise/bib2graph/commit/62ba912abc15d35e10e548347fd7b91373ec72f8))
* **resolve:** resolve_dois rechaza proveedores sin resolve_doi antes de abrir el store ([#348](https://github.com/complexluise/bib2graph/issues/348)) ([#367](https://github.com/complexluise/bib2graph/issues/367)) ([7d306e7](https://github.com/complexluise/bib2graph/commit/7d306e792854b45ec424c4dd4452aec791be2492))
* **enrich:** el EnricherRef de cited_by refleja el proveedor activo ([#344](https://github.com/complexluise/bib2graph/issues/344)) ([#366](https://github.com/complexluise/bib2graph/issues/366)) ([be75a3b](https://github.com/complexluise/bib2graph/commit/be75a3b36d09a8f235e09118e2faa498ce128ff4))
* **compat:** la migración on-read deriva seed_equation para seeds eq- ([#327](https://github.com/complexluise/bib2graph/issues/327)) ([#365](https://github.com/complexluise/bib2graph/issues/365)) ([82e6595](https://github.com/complexluise/bib2graph/commit/82e65959f8d3259415074704579432266be1cc2a))
* **read:** read top usa el carril pedido con --source ([#355](https://github.com/complexluise/bib2graph/issues/355)) ([#364](https://github.com/complexluise/bib2graph/issues/364)) ([980a0db](https://github.com/complexluise/bib2graph/commit/980a0db07715069444c6e92b1b688fb2d35c4311))
* cerrar la deuda de cumplimiento de 0.15.0 (envelope --json, corpus_hash con red, --no-network) ([#330](https://github.com/complexluise/bib2graph/issues/330)) ([618cfaa](https://github.com/complexluise/bib2graph/commit/618cfaa5c8439111a661ecf0f9807709a6e19e66))

### Dependencias

* techos `duckdb<2` y `bibtexparser<2` (ya publicados en 0.15.2/0.15.3); migración prevista en 0.18 ([#397](https://github.com/complexluise/bib2graph/issues/397), [#402](https://github.com/complexluise/bib2graph/issues/402))
* uv.lock con los paquetes marcados por Dependabot al día ([#405](https://github.com/complexluise/bib2graph/issues/405))

## [0.15.3](https://github.com/complexluise/bib2graph/compare/v0.15.2...v0.15.3) (2026-12-31)

> Hotfix publicado desde la rama `release/0.15.x`; entrada escrita a mano (ver 0.15.2).

### Bug Fixes

* **deps:** fijar `bibtexparser<2`. bibtexparser 2 reescribió su API (ya no existe `bibtexparser.bparser`), y en instalaciones nuevas con el extra `[bibtex]` fallaban `seed --from-bib` y `export --format bibtex`. La compatibilidad con bibtexparser 2 llega en 0.18 (#402).

## [0.15.2](https://github.com/complexluise/bib2graph/compare/v0.15.1...v0.15.2) (2026-12-31)

> Hotfix publicado desde la rama `release/0.15.x` (no desde `main`, que ya tiene el contenido de
> 0.16). Esta entrada se escribió a mano porque release-please solo corre sobre `main`.

### Bug Fixes

* **deps:** fijar `duckdb<2`. DuckDB 2.0 rechaza operar sobre una conexión con un resultado sin consumir (`ResourceInUseException`), y bib2graph fallaba al sembrar o encadenar en instalaciones nuevas, que recibían DuckDB 2. La compatibilidad con DuckDB 2 llega en 0.18.

## [0.15.1](https://github.com/complexluise/bib2graph/compare/v0.15.0...v0.15.1) (2026-10-11)


### Bug Fixes

* cerrar la deuda de cumplimiento de 0.15.0 (envelope --json, corpus_hash con red, --no-network) ([#332](https://github.com/complexluise/bib2graph/issues/332)) ([e2d1ded](https://github.com/complexluise/bib2graph/commit/e2d1ded6ff6075666f89041e7f3e45052558c88f))

## [0.15.0](https://github.com/complexluise/bib2graph/compare/v0.14.0...v0.15.0) (2026-10-11)


### Features

* **cli:** errores de Click en modo --json/B2G_JSON salen como envelope (enmienda 0021, [#283](https://github.com/complexluise/bib2graph/issues/283)) ([#324](https://github.com/complexluise/bib2graph/issues/324)) ([dc8f05d](https://github.com/complexluise/bib2graph/commit/dc8f05de7c2068652891c0cdc91352282e88265d))
* **corpus:** source_kind en ProvenanceEvent + migración on-read de chaining:* (D2 del ADR 0050, [#320](https://github.com/complexluise/bib2graph/issues/320)) ([#323](https://github.com/complexluise/bib2graph/issues/323)) ([2eea8f7](https://github.com/complexluise/bib2graph/commit/2eea8f7f15f1e97e1f382604c91a3f03dc5d4f9f))
* **export:** implementar ADR 0052 — red tipada en el Arrow del corpus ([#321](https://github.com/complexluise/bib2graph/issues/321)) ([#325](https://github.com/complexluise/bib2graph/issues/325)) ([7c0f370](https://github.com/complexluise/bib2graph/commit/7c0f370990c877e26066d0c202f776604d0bd1e6))


### Documentation

* **adr:** 0052 — red tipada en el Arrow del corpus (secuela de 0050, cierra [#316](https://github.com/complexluise/bib2graph/issues/316)) ([#319](https://github.com/complexluise/bib2graph/issues/319)) ([a0e381c](https://github.com/complexluise/bib2graph/commit/a0e381c17e7b2af540cabdcabd87a3a62d9d6a15))
* **api,arch:** sincronizar con 0.15.0 (Pieza 1+2+3, closes [#320](https://github.com/complexluise/bib2graph/issues/320)/[#321](https://github.com/complexluise/bib2graph/issues/321)/[#283](https://github.com/complexluise/bib2graph/issues/283)) ([#326](https://github.com/complexluise/bib2graph/issues/326)) ([ccbeca1](https://github.com/complexluise/bib2graph/commit/ccbeca19db20436ccd28fc1896dd1f980823a229))
* **examples:** e2e de 0.15.0 — D2 + red tipada + envelope de Click ([110968c](https://github.com/complexluise/bib2graph/commit/110968c24d1a658d1eb4fde785c93d1966fa6e41))
* **notas:** sincronizar Nota 33 con la realidad de 0.15.0 ([#322](https://github.com/complexluise/bib2graph/issues/322)) ([a0488c8](https://github.com/complexluise/bib2graph/commit/a0488c872fa8aa59d680a1d079728d415a4594bc))

## [0.14.0](https://github.com/complexluise/bib2graph/compare/v0.13.0...v0.14.0) (2026-10-11)


### Features

* **0.14.0:** pulido de superficie — 429 accionable, scope accepted, curación masiva, chain acotado ([#306](https://github.com/complexluise/bib2graph/issues/306)/[#307](https://github.com/complexluise/bib2graph/issues/307)/[#308](https://github.com/complexluise/bib2graph/issues/308)/[#309](https://github.com/complexluise/bib2graph/issues/309)) ([ea90b61](https://github.com/complexluise/bib2graph/commit/ea90b61f37882c4bbb12611503df51dbc5ad2813))
* **chain:** forrajeo acotado — scoping (--ids/--top/--scope) + --preview + --budget ([#309](https://github.com/complexluise/bib2graph/issues/309)) ([b9a3231](https://github.com/complexluise/bib2graph/commit/b9a3231596aa2c8f139f970def6c5d2eb9a5b25a))
* **corpus:** scope accepted excluye rejected ([#307](https://github.com/complexluise/bib2graph/issues/307)) ([e6d60f2](https://github.com/complexluise/bib2graph/commit/e6d60f2186c33b7b0a0f8c846f1dec5950b9ad0d))
* **curate:** curación masiva declarativa por selector (accept/reject)  ([#308](https://github.com/complexluise/bib2graph/issues/308)) ([0a93989](https://github.com/complexluise/bib2graph/commit/0a939893fa2bb5049bc9edb4f45e7ef3bf25397a))
* **equations:** tabla equations de 1ª clase + equation_hash en metadata Arrow ([#291](https://github.com/complexluise/bib2graph/issues/291), [#292](https://github.com/complexluise/bib2graph/issues/292)) ([#300](https://github.com/complexluise/bib2graph/issues/300)) ([68af4b2](https://github.com/complexluise/bib2graph/commit/68af4b29e3c36237d21b9c2f63bb514939e06900))
* **export:** export del corpus a Arrow/Feather y BibTeX ([#293](https://github.com/complexluise/bib2graph/issues/293)) ([#299](https://github.com/complexluise/bib2graph/issues/299)) ([d3cb3df](https://github.com/complexluise/bib2graph/commit/d3cb3df149bd59ce239d2a66d4fbdfc9386a1488))


### Bug Fixes

* **0.14.0:** consolida QA + hallazgos arquitectónicos (equations round-trip completo, canal único de warnings) ([5956c6c](https://github.com/complexluise/bib2graph/commit/5956c6cb596b15af109eb049f8440c5044bc0a23))
* **build:** warning en canal único (top-level), no duplicado en data (QA 0.14.0) ([4f37e76](https://github.com/complexluise/bib2graph/commit/4f37e76c8c0c7872b260ba11902d4953123d5cec))
* **equations:** reconstruye manifest.equations al cargar + expone equations en status + desduplica warning (QA 0.14.0) ([87ea10f](https://github.com/complexluise/bib2graph/commit/87ea10fbe6d86d6312832771319d94b404c91b61))
* **export:** propaga warning de equation_hash omitido + DRY de map_scope (hallazgos arquitectónicos 0.14.0) ([af847c5](https://github.com/complexluise/bib2graph/commit/af847c5088b32759ab5d9812c8016eeaf35ddacb))
* **release:** sincroniza uv.lock en el PR de release ([#294](https://github.com/complexluise/bib2graph/issues/294)) ([#295](https://github.com/complexluise/bib2graph/issues/295)) ([bcfd038](https://github.com/complexluise/bib2graph/commit/bcfd038b77348e480252f4973109db7063222e91))
* **snapshot:** restore reconstruye equations desde el manifest hermano (cierra D1) ([e64fbff](https://github.com/complexluise/bib2graph/commit/e64fbff3978d242ab1e6ea640f39277a52df6c0a))
* **sources:** 429 de OpenAlex se reporta como rate-limit, no error de conexión ([#306](https://github.com/complexluise/bib2graph/issues/306)) ([9da2c0f](https://github.com/complexluise/bib2graph/commit/9da2c0f2b94528e342b8bff2d44166339487f199))


### Documentation

* **adr:** 0050 — contrato de export del corpus (Arrow/Feather + BibTeX + ecuación) ([#297](https://github.com/complexluise/bib2graph/issues/297)) ([bc01058](https://github.com/complexluise/bib2graph/commit/bc010584da8c915cd6ad3da1146f626724a1ff0c))
* **api:** sincroniza API.md con el contrato de export del corpus (ADR 0050) ([#301](https://github.com/complexluise/bib2graph/issues/301)) ([6672c48](https://github.com/complexluise/bib2graph/commit/6672c48105b8011257c9bd5df67fa281d0d98698))
* **api:** snapshot restore reconstruye equations desde el manifest hermano (D1) ([aa061df](https://github.com/complexluise/bib2graph/commit/aa061df0365b2e391a7ea5cfcca1480fa53b1f0f))
* contrato de los 4 fixes de superficie 0.14.0 ([#306](https://github.com/complexluise/bib2graph/issues/306)/[#307](https://github.com/complexluise/bib2graph/issues/307)/[#308](https://github.com/complexluise/bib2graph/issues/308)/[#309](https://github.com/complexluise/bib2graph/issues/309)) + ADR 0051 ([bc881ec](https://github.com/complexluise/bib2graph/commit/bc881ec4b6ad52fe01b87043abca729ec22ed5d3))
* sincroniza API.md + ADR 0021 con los fixes de QA de equations (0.14.0) ([ef0fed3](https://github.com/complexluise/bib2graph/commit/ef0fed3b69779036d19120d16feda7eded6725cb))

## [0.13.0](https://github.com/complexluise/bib2graph/compare/v0.12.0...v0.13.0) (2026-07-19)


### Features

* **287:** fricciones agente-native — curate multi-id, seed --preview, seed retry, build cocitation hint (0.13.0) ([#288](https://github.com/complexluise/bib2graph/issues/288)) ([#289](https://github.com/complexluise/bib2graph/issues/289)) ([ab46301](https://github.com/complexluise/bib2graph/commit/ab46301e2eef52a492e60f1998c80310d91f76ea))

## [0.12.0](https://github.com/complexluise/bib2graph/compare/v0.11.0...v0.12.0) (2026-07-18)


### ⚠ BREAKING CHANGES

* **cli:** se eliminan los 9 aliases deprecados, el entry-point `bib2graph` y el flag `build --corpus-scope`. Usá las formas canónicas (curate/chain --since/build --spec/read show/seed --resolve/snapshot restore) y el entry-point `b2g`.

### Features

* **cli:** 3 grietas agent-native — error.subcode, eco workspace, b2g schema ([#275](https://github.com/complexluise/bib2graph/issues/275)) ([9b4c82b](https://github.com/complexluise/bib2graph/commit/9b4c82bfc1a7e566a40271f6017f7d7cbebf6b52)), closes [#258](https://github.com/complexluise/bib2graph/issues/258) [#259](https://github.com/complexluise/bib2graph/issues/259) [#260](https://github.com/complexluise/bib2graph/issues/260)
* **cli:** poda de la superficie CLI — 10 verbos + skill + schema (BREAKING, [#207](https://github.com/complexluise/bib2graph/issues/207)) ([#279](https://github.com/complexluise/bib2graph/issues/279)) ([84fb7a4](https://github.com/complexluise/bib2graph/commit/84fb7a4c3d15339eaf82a21c2659c563fba8c679))
* **export,skill:** CSV URL/i18n ([#203](https://github.com/complexluise/bib2graph/issues/203)) + skill --provider ([#193](https://github.com/complexluise/bib2graph/issues/193)) ([#281](https://github.com/complexluise/bib2graph/issues/281)) ([2854402](https://github.com/complexluise/bib2graph/commit/2854402c1a801686d62a172fa28c1c40579ddaa0))


### Bug Fixes

* **chain:** cerrar el lazo — backward count real + forward puebla cited_by_id (ADR 0048) ([#277](https://github.com/complexluise/bib2graph/issues/277)) ([682dcea](https://github.com/complexluise/bib2graph/commit/682dceaa18cd338fb8fa31269945c26a3f3d0ee4))
* **curate:** filter no rechaza papers accepted (ADR 0044, [#233](https://github.com/complexluise/bib2graph/issues/233)) ([f208609](https://github.com/complexluise/bib2graph/commit/f208609eb23c46a27dd793c6f5db9840119dabf2))


### Documentation

* **adr:** 0045 — paraguas de las 3 grietas agent-native del 0043 ([#272](https://github.com/complexluise/bib2graph/issues/272)) ([6c99f04](https://github.com/complexluise/bib2graph/commit/6c99f040892e85eea8c65f5f2ff4f8c768f5d055))
* **adr:** 0046 — distribución de la skill agnóstica del proveedor (enmienda 0039) ([#276](https://github.com/complexluise/bib2graph/issues/276)) ([c079eb3](https://github.com/complexluise/bib2graph/commit/c079eb361828917c2dbaa22fc01cde08d383df8f))
* **adr:** 0047 — frontera de alcance bib2graph vs producto (gradúa Nota 22) ([#273](https://github.com/complexluise/bib2graph/issues/273)) ([377a874](https://github.com/complexluise/bib2graph/commit/377a8743215d1be5e6ce1500bd69bacd785aed32))
* **adr:** 0048 — camino único de co-citación (chain forward puebla cited_by_id) ([#274](https://github.com/complexluise/bib2graph/issues/274)) ([486cb03](https://github.com/complexluise/bib2graph/commit/486cb032fad1968e3984aaac690a34f8ae59a857))
* **cli:** corrige help stale que citaba 'b2g enrich' (retirado por [#207](https://github.com/complexluise/bib2graph/issues/207)) ([#284](https://github.com/complexluise/bib2graph/issues/284)) ([8536773](https://github.com/complexluise/bib2graph/commit/8536773ed15fd7dc3cb3608a1b62e754112ae02e))
* **mkdocs:** API navegable por temas + navegación y UX enriquecidas ([#267](https://github.com/complexluise/bib2graph/issues/267)) ([82e451b](https://github.com/complexluise/bib2graph/commit/82e451be70a9205eae6e637b592c38f5bad0a3e4))
* **mkdocs:** limpiar enlaces rotos del sitio (87→10 warnings) ([b5cc25e](https://github.com/complexluise/bib2graph/commit/b5cc25e0703a48fd24cc1b16c3b635642da6a488))
* **notas:** 29 — backlog, sinergias y plan 0.12.0 ([7226b49](https://github.com/complexluise/bib2graph/commit/7226b49206c333a70bb7ebc8c1e6e050efd3123b))
* **notas:** publicar notas 29 (jubilar debate a Discussions), 30 (paper JOSS) y 31 (feedback bib2graph) ([aeddf1f](https://github.com/complexluise/bib2graph/commit/aeddf1fd9f5475fbbaa1ce0dd4002ce8ff69be7a))
* **openalex:** documentar el paso de la API key de OpenAlex ([#124](https://github.com/complexluise/bib2graph/issues/124)) ([#278](https://github.com/complexluise/bib2graph/issues/278)) ([7c6f50e](https://github.com/complexluise/bib2graph/commit/7c6f50e6a8acbbfea29e487ff2decfa679c26056))
* quickstart "5 pasos" + posicionamiento antídoto-sesgo + limpieza de internals ([#280](https://github.com/complexluise/bib2graph/issues/280)) ([cc99dea](https://github.com/complexluise/bib2graph/commit/cc99dea5c2fbc124c2575c34d2d3a3b6070da630)), closes [#187](https://github.com/complexluise/bib2graph/issues/187) [#264](https://github.com/complexluise/bib2graph/issues/264)
* reestructurar tutoriales (claude-code -&gt; primer-mapa) y guías (5 acotadas) ([36ca98c](https://github.com/complexluise/bib2graph/commit/36ca98c4e6b61a07d9bf1c77d14bd4c5291eb722))

## [0.11.0](https://github.com/complexluise/bib2graph/compare/v0.10.2...v0.11.0) (2026-07-01)


### Features

* **service:** resolver público id→DOI/URL (resolve_doi/resolve_url) ([#212](https://github.com/complexluise/bib2graph/issues/212)) ([#236](https://github.com/complexluise/bib2graph/issues/236)) ([91ff6b2](https://github.com/complexluise/bib2graph/commit/91ff6b238d441ad0356f620fcf584d7c9a560093))


### Bug Fixes

* **curate:** apply tolera CSV con BOM UTF-8 (Excel-Windows) ([#238](https://github.com/complexluise/bib2graph/issues/238)) ([#239](https://github.com/complexluise/bib2graph/issues/239)) ([81d96c7](https://github.com/complexluise/bib2graph/commit/81d96c76c760190479048e9b8ebf2567629f3002))


### Documentation

* add glossary to close issue [#208](https://github.com/complexluise/bib2graph/issues/208) completely ([219d52d](https://github.com/complexluise/bib2graph/commit/219d52d7a9a0a5f7e6d308342fe9285d361c87f5))
* add glossary to close issue [#208](https://github.com/complexluise/bib2graph/issues/208) completely ([10452f8](https://github.com/complexluise/bib2graph/commit/10452f820df9e23fc538b6e935037134a2c2121e))
* add tutorial and guide for documentation improvements ([cb1bdfb](https://github.com/complexluise/bib2graph/commit/cb1bdfb1b682f81473a290d5520165ca2910d9b8))
* add tutorial and guide for documentation improvements ([cef4168](https://github.com/complexluise/bib2graph/commit/cef4168d8769c84dfa2a9ef79dd2b2b21e0f12b7))
* add tutorial and guide for documentation improvements ([bc6ee77](https://github.com/complexluise/bib2graph/commit/bc6ee777a087ebc878407a71bcfed5462fd2842f))
* **adr:** 0043 posiciona el contrato agent-native del CLI ([a25333b](https://github.com/complexluise/bib2graph/commit/a25333bfb4337bbf3458acbd7967e348bd9ccc53))
* **adr:** 0043 posiciona el contrato agent-native del CLI ([7a12a98](https://github.com/complexluise/bib2graph/commit/7a12a9803ac1d4774a904b69da4dfe4dc228d13c))
* exponer tutoriales y guías en el nav + arreglar enlace roto ([4cd2291](https://github.com/complexluise/bib2graph/commit/4cd22912d903bf7cedb193fa8da7d0250a43bb3e))
* exponer tutoriales y guías en el nav + arreglar enlace roto ([d363182](https://github.com/complexluise/bib2graph/commit/d36318276e429055ea4f4c3f945e492b7e3faa74))
* fix language and add CLI foundation, remove vendor locking ([9619b51](https://github.com/complexluise/bib2graph/commit/9619b51f68a5743b6e3dc20b6b110d7361e1e795))
* fix language and add CLI foundation, remove vendor locking ([cf9d64c](https://github.com/complexluise/bib2graph/commit/cf9d64cb439ae4125d0b579bcbbe6dddae567633))
* **notas:** publicar notas 20, 23-28 (renumera recibo a 27, marco a 28) ([de87de1](https://github.com/complexluise/bib2graph/commit/de87de1779db7c956e11b9b778a63fd3fb86ff26))
* **notas:** publicar notas 20, 23-28 (renumera recibo a 27, marco a 28) ([ebe1069](https://github.com/complexluise/bib2graph/commit/ebe10694ee1b6f15a935533082a69c876dc00424))
* restructure guides — 5 acotadas vs. 1 monolítica ([0add9e6](https://github.com/complexluise/bib2graph/commit/0add9e6266ec7fd4a03b765a0843a0fff7848fc0))
* restructure guides — 5 acotadas vs. 1 monolítica ([1f55e94](https://github.com/complexluise/bib2graph/commit/1f55e94e69e2ecab1d93c0c67a6a1a31cc0beeab))
* restructure tutorials — quick start (5min) + complete (3-4h) ([bfa7850](https://github.com/complexluise/bib2graph/commit/bfa7850412de4d865b4df5ca8adef775c98aa86a))
* restructure tutorials — quick start (5min) + complete (3-4h) ([e80bec1](https://github.com/complexluise/bib2graph/commit/e80bec1ee42107345b9dd113e2958a5530a8d891))

## [0.10.2](https://github.com/complexluise/bib2graph/compare/v0.10.1...v0.10.2) (2026-06-30)


### Bug Fixes

* **sources:** error accionable ante 429 de OpenAlex en seed y chaining ([#210](https://github.com/complexluise/bib2graph/issues/210)) ([a2a8106](https://github.com/complexluise/bib2graph/commit/a2a810623702a2696e01ef6266144fdb66e168a4))
* **sources:** error accionable ante 429 de OpenAlex en seed y chaining ([#210](https://github.com/complexluise/bib2graph/issues/210)) ([c05090f](https://github.com/complexluise/bib2graph/commit/c05090f1f8437e9e448dddf15c6ec6500be8fb6f))
* **test:** idempotencia bit-a-bit pegaba a OpenAlex en vivo (flake en CI) ([#219](https://github.com/complexluise/bib2graph/issues/219)) ([de14401](https://github.com/complexluise/bib2graph/commit/de1440102378d10d6ec50568d6adbe6867fe09be))


### Performance Improvements

* **stores:** upsert masivo Arrow en DuckDBStore.persist ([#211](https://github.com/complexluise/bib2graph/issues/211)) ([#226](https://github.com/complexluise/bib2graph/issues/226)) ([08258ee](https://github.com/complexluise/bib2graph/commit/08258eec4dafd6e2469b14f68958303ee4fc7cad))

## [0.10.1](https://github.com/complexluise/bib2graph/compare/v0.10.0...v0.10.1) (2026-06-30)


### Bug Fixes

* **export:** escribir CSV en utf-8-sig (BOM) para Excel-Windows ([#216](https://github.com/complexluise/bib2graph/issues/216)) ([66339a7](https://github.com/complexluise/bib2graph/commit/66339a787debb04e88413147cfc8d7e22916ae2f))

## [0.10.0](https://github.com/complexluise/bib2graph/compare/v0.9.0...v0.10.0) (2026-06-28)


### ⚠ BREAKING CHANGES

* **cli:** se elimina el subcomando b2g gui y el extra [gui]; el wheel ya no vendorea frontend.

### Features

* **build:** absorber networks via --spec + --scope/--min-weight + diagnóstico red-vacía ([#159](https://github.com/complexluise/bib2graph/issues/159)) ([#169](https://github.com/complexluise/bib2graph/issues/169)) ([c4aee24](https://github.com/complexluise/bib2graph/commit/c4aee240bc6c3b95650bf2f0015025ff60e2b970))
* **chain:** absorber monitor como chain --since (forrajeo incremental) ([#158](https://github.com/complexluise/bib2graph/issues/158)) ([#176](https://github.com/complexluise/bib2graph/issues/176)) ([6541663](https://github.com/complexluise/bib2graph/commit/6541663a29eaf41f3427f9dd1370dda7a994c5dd))
* **cli:** --json unificado por decorador + B2G_JSON env + stdout puro enforced ([#151](https://github.com/complexluise/bib2graph/issues/151)) ([#168](https://github.com/complexluise/bib2graph/issues/168)) ([214d230](https://github.com/complexluise/bib2graph/commit/214d2308029a492ddc8b892eda5fc281482d8a75))
* **cli:** absorber enrich en chain/build ([#162](https://github.com/complexluise/bib2graph/issues/162)) ([#178](https://github.com/complexluise/bib2graph/issues/178)) ([df9fea2](https://github.com/complexluise/bib2graph/commit/df9fea29c1176e88f31f8fc2a0d2c7d5cf2a2d88))
* **cli:** aliases de retrocompat con aviso de deprecación + entry-point bib2graph ([#165](https://github.com/complexluise/bib2graph/issues/165)) ([#180](https://github.com/complexluise/bib2graph/issues/180)) ([d4cdf0b](https://github.com/complexluise/bib2graph/commit/d4cdf0b53aa9f5d5c8e2a784917001d436bccb7e))
* **cli:** grupo noun-verb read {list,stats,show} absorbiendo inspect ([#156](https://github.com/complexluise/bib2graph/issues/156)) ([#170](https://github.com/complexluise/bib2graph/issues/170)) ([d00fe8c](https://github.com/complexluise/bib2graph/commit/d00fe8cad323a95dff8236672be8b061de2b9829))
* **cli:** maturity-stamp en artefactos one-shot (build/snapshot/read top) ([#160](https://github.com/complexluise/bib2graph/issues/160)) ([#173](https://github.com/complexluise/bib2graph/issues/173)) ([8697144](https://github.com/complexluise/bib2graph/commit/8697144e9b15f99767bcaf8d2ab2541956f64832))
* **cli:** retirar la GUI local (api/SPA/b2g gui) — fuera del foco de la librería ([#197](https://github.com/complexluise/bib2graph/issues/197)) ([fa19291](https://github.com/complexluise/bib2graph/commit/fa1929154a9972f65dbecd722b6cbd03d5ced805))
* **cli:** status como mapa — next_best_action, readiness y preview por-red (ADR 0037 §e) ([#153](https://github.com/complexluise/bib2graph/issues/153)) ([726272b](https://github.com/complexluise/bib2graph/commit/726272b82bfd4e99d408f7e8e480711caac523cb))
* **read:** read top — centrales + co-citación con título (salida de investigación) ([#157](https://github.com/complexluise/bib2graph/issues/157)) ([#171](https://github.com/complexluise/bib2graph/issues/171)) ([b66ac4a](https://github.com/complexluise/bib2graph/commit/b66ac4a69ff6b885bc7e93aa273a6016eace386d))
* **skill:** distribuir skill de Claude Code end-user vía `b2g skill add` ([#188](https://github.com/complexluise/bib2graph/issues/188)) ([#192](https://github.com/complexluise/bib2graph/issues/192)) ([29b3f13](https://github.com/complexluise/bib2graph/commit/29b3f139051be90ce20471dc6d434641f59e5752))
* **skill:** salida agéntica explícita en `skill add` (ruta + cómo opera + leelo) ([#194](https://github.com/complexluise/bib2graph/issues/194)) ([9c81be8](https://github.com/complexluise/bib2graph/commit/9c81be8f0c32e0d65a0ce8d98c2d271a8199d073))


### Bug Fixes

* **provenance:** persistir manifest.enrichers vía enricher_log ([#141](https://github.com/complexluise/bib2graph/issues/141)) ([#198](https://github.com/complexluise/bib2graph/issues/198)) ([c489064](https://github.com/complexluise/bib2graph/commit/c48906466d6a8ff638faf16e9576901c12eb0765))


### Performance Improvements

* **test:** eliminar build redundante en idempotencia de comunidades (~-24%) ([#189](https://github.com/complexluise/bib2graph/issues/189)) ([50a9f68](https://github.com/complexluise/bib2graph/commit/50a9f68afe64760d4c65761a88876a21e0871790))


### Documentation

* **adr:** 0037 — superficie CLI 0.10.0 (10 verbos agents-first que mapean el ciclo) ([#150](https://github.com/complexluise/bib2graph/issues/150)) ([35099b1](https://github.com/complexluise/bib2graph/commit/35099b14702f7f6c26f0d5135bb8d05fd5158f24))
* **adr:** 0038 — destino de los 5 verbos huérfanos del 0037 (10 verbos verificable) ([#154](https://github.com/complexluise/bib2graph/issues/154)) ([a8af1e5](https://github.com/complexluise/bib2graph/commit/a8af1e5731d8fa7146a370cf2d4dab72a170fe94))
* alinear docs vivos al presente de v0.10.0 ([#191](https://github.com/complexluise/bib2graph/issues/191)) ([#199](https://github.com/complexluise/bib2graph/issues/199)) ([bc36b2c](https://github.com/complexluise/bib2graph/commit/bc36b2c26a970865ab33d128fea328cde3e05cfa))
* **api:** consolidar superficie CLI 0.10.0 + enmiendas ADR 0025/0031/0038 ([#166](https://github.com/complexluise/bib2graph/issues/166)) ([#181](https://github.com/complexluise/bib2graph/issues/181)) ([fc7c9b6](https://github.com/complexluise/bib2graph/commit/fc7c9b6c96ce6c9c68afdb3e52dd688e368d7415))
* **notas:** Nota 21 — descomposición de la suite de tests para poda ([#184](https://github.com/complexluise/bib2graph/issues/184)) ([#185](https://github.com/complexluise/bib2graph/issues/185)) ([272d87c](https://github.com/complexluise/bib2graph/commit/272d87c0e5eeb4b0b0ad84670809c9d87cfcb7b1))

## [0.9.0](https://github.com/complexluise/bib2graph/compare/v0.8.0...v0.9.0) (2026-06-25)


### Features

* **cli:** preview del crecimiento del chaining antes del fetch ([#89](https://github.com/complexluise/bib2graph/issues/89)) ([#144](https://github.com/complexluise/bib2graph/issues/144)) ([e89e1ec](https://github.com/complexluise/bib2graph/commit/e89e1ec42157417093c265f6574b71daac09adaf))
* **networks:** cablear assortativity_attribute + composición ([#90](https://github.com/complexluise/bib2graph/issues/90)) ([#143](https://github.com/complexluise/bib2graph/issues/143)) ([27fce62](https://github.com/complexluise/bib2graph/commit/27fce6235caf49348c3737c7f359dd3db02ed9d9))


### Bug Fixes

* **provenance:** b2g filter registra el filtro (manifest + procedencia) ([#126](https://github.com/complexluise/bib2graph/issues/126)) ([#140](https://github.com/complexluise/bib2graph/issues/140)) ([3eb20da](https://github.com/complexluise/bib2graph/commit/3eb20dae27b6976709cc93587821cc1571bcfbea))
* **seed:** cerrar el backend clonado correcto en reseed ([#93](https://github.com/complexluise/bib2graph/issues/93)) ([#142](https://github.com/complexluise/bib2graph/issues/142)) ([d0a3239](https://github.com/complexluise/bib2graph/commit/d0a32393035084ab0d699d4418fb83825f5d7576))


### Documentation

* README install (uv recomendado) + limpieza de AI_DISCLOSURE ([#133](https://github.com/complexluise/bib2graph/issues/133)) ([5bb99f9](https://github.com/complexluise/bib2graph/commit/5bb99f97b93507ff83030fca2cf5ee1f8c8ae8fa))
* sincronizar PRD/ARCHITECTURE con el 0.8 (Tier 1 — hechos) ([#135](https://github.com/complexluise/bib2graph/issues/135)) ([49ecdbe](https://github.com/complexluise/bib2graph/commit/49ecdbe25afdf485c46d1298f160d2e73ee217df))

## [0.8.0](https://github.com/complexluise/bib2graph/compare/v0.7.0...v0.8.0) (2026-06-22)


### ⚠ BREAKING CHANGES

* **core:** la columna openalex_id del corpus se renombra a source_id y el id canónico cambia de prefijo oa: a doi:/src:. service/reads.get_paper devuelve source_id (rompe la GUI a propósito, #117). Workspaces legacy necesitan re-key.

### Features

* **backends:** tabla lateral external_ids (ADR 0036, infra opción C) ([#118](https://github.com/complexluise/bib2graph/issues/118)) ([ec55c77](https://github.com/complexluise/bib2graph/commit/ec55c77920a505d1aed5a4df1e712655956e1c88))
* **cli:** b2g resolve + seed --from-bib --resolve — flujo BibTeX e2e ([#110](https://github.com/complexluise/bib2graph/issues/110), [#112](https://github.com/complexluise/bib2graph/issues/112)) ([#123](https://github.com/complexluise/bib2graph/issues/123)) ([aeda285](https://github.com/complexluise/bib2graph/commit/aeda285d844165c862912ed91daff645b59293ba))
* **core:** identidad source-agnóstica — source_id + DOI ancla (ADR 0036) ([#119](https://github.com/complexluise/bib2graph/issues/119)) ([4a5d982](https://github.com/complexluise/bib2graph/commit/4a5d982871518f16e5ae18c6430859d5c4136cee))
* **networks:** keyword_filter en NetworkSpec para sub-redes temáticas ([#116](https://github.com/complexluise/bib2graph/issues/116)) ([b58d200](https://github.com/complexluise/bib2graph/commit/b58d2004771e232713b2bc22e48b0a9d847d347f)), closes [#113](https://github.com/complexluise/bib2graph/issues/113)


### Documentation

* **adr:** 0036 identidad source-agnóstica (DOI ancla, source_id genérico) ([#114](https://github.com/complexluise/bib2graph/issues/114)) ([3777e33](https://github.com/complexluise/bib2graph/commit/3777e33051e1a96a1575ec43d27cb0e863ecabbe))
* **adr:** graduar 0035 a Aceptada (ingesta doble puerta + resolución DOI) ([#122](https://github.com/complexluise/bib2graph/issues/122)) ([8bd5257](https://github.com/complexluise/bib2graph/commit/8bd5257b0aa480bd182f674e2a94e5608eedf431))
* **api:** sincronizar API.md/ARCHITECTURE con source_id (ADR 0036) ([#121](https://github.com/complexluise/bib2graph/issues/121)) ([9d35628](https://github.com/complexluise/bib2graph/commit/9d35628b38aff81f80416d13e3326ac017942004))
* encuadre flujo biblioteca + ADRs 0032-0035 (Propuesta) ([#106](https://github.com/complexluise/bib2graph/issues/106)) ([814bd45](https://github.com/complexluise/bib2graph/commit/814bd45f87ea6b3a922e8b3b62db65e57f97b91f))
* **notas:** 19 — QA del CLI, límites y análisis de superficie (sesión 0.8) ([#128](https://github.com/complexluise/bib2graph/issues/128)) ([1fc6d91](https://github.com/complexluise/bib2graph/commit/1fc6d9190140726c2c5c90a7a622762c3c4f404d))
* **notas:** sesiones e2e — anomalías ML (14) + hueco capa lectura/análisis (15) ([#107](https://github.com/complexluise/bib2graph/issues/107)) ([39dd14d](https://github.com/complexluise/bib2graph/commit/39dd14d10c5d9f3a4489ac45656b60c2c09a3b61))

## [0.7.0](https://github.com/complexluise/bib2graph/compare/v0.6.0...v0.7.0) (2026-06-18)


### Features

* **api:** API local FastAPI + b2g gui + service/curate (G3) ([6cca1e0](https://github.com/complexluise/bib2graph/commit/6cca1e099925023511402cb5f1e0f57e7f6f9529))
* **build:** wheel incluye el frontend (force-include) + job CI frontend (G5) ([f90a0f6](https://github.com/complexluise/bib2graph/commit/f90a0f6d3b5ea3147c35ccf7cec5e54a52c46e02))
* **gui:** MVP de la GUI local (G1–G5) — capa de servicios + API + frontend + empaquetado ([feed3e4](https://github.com/complexluise/bib2graph/commit/feed3e4da2f97d2c8a22ed1359c255112b464d6a))
* **gui:** SPA frontend D-2 "Observatorio" + wiring del token (G4) ([c40c81d](https://github.com/complexluise/bib2graph/commit/c40c81db7c22f35d07564bb2961e175ca1fd538d))
* **service:** capa de servicios neutral; CLI como adaptador (G1) ([e9ea4b7](https://github.com/complexluise/bib2graph/commit/e9ea4b7f7e9c97d400a99e774b4a0b574c5bb496))
* **service:** lecturas read-only para la GUI (G2) ([fc80c5d](https://github.com/complexluise/bib2graph/commit/fc80c5dfcd5f2c71e8f84140be8efab0a9c651d0))


### Bug Fixes

* **build:** force-include rompía el editable install sin frontend (.gitkeep) ([0ac9c77](https://github.com/complexluise/bib2graph/commit/0ac9c77104813f42f98d9fa3e06baecb9f4a442a))
* **gui:** GET / devolvía 422 en vez de servir la SPA ([9ed70b1](https://github.com/complexluise/bib2graph/commit/9ed70b1d27f688aad711f68a06628a30159d9325))


### Documentation

* **api:** documentar capa service/ (API.md §0 + AGENTS estructura) ([4c57f45](https://github.com/complexluise/bib2graph/commit/4c57f454360d53ea08b5653983a54d19f42562ff))
* documentar API local (G3 AS-BUILT) ([87f3fca](https://github.com/complexluise/bib2graph/commit/87f3fca566b08b58836bcc3cf79a990ebe7704f3))
* documentar frontend G4 (AS-BUILT) ([5d1913e](https://github.com/complexluise/bib2graph/commit/5d1913ef104ff128e1320cfac82e0f26296e0ec9))
* documentar lecturas service/ (G2 AS-BUILT) ([7b57f6a](https://github.com/complexluise/bib2graph/commit/7b57f6a28c25af44464ea5eb46778f0b2c5f09ea))
* G5 AS-BUILT + MVP GUI completo (G1–G5) ([460d398](https://github.com/complexluise/bib2graph/commit/460d398f9f7c67bdf20de435f297f9a3d5793d81))
* **gui:** preparar terreno GUI — capa de servicios + ADR 0027/0028 + TARGET ([#98](https://github.com/complexluise/bib2graph/issues/98)) ([6ff6d20](https://github.com/complexluise/bib2graph/commit/6ff6d201afca0aef6ece8a72e49a4edaf51d5278))
* **roadmap:** roadmap del MVP GUI (tramo 05, hitos G1–G5) ([d73d472](https://github.com/complexluise/bib2graph/commit/d73d47218e772dc45f38899665e5a536ccda4564))

## [0.6.0](https://github.com/complexluise/bib2graph/compare/v0.5.0...v0.6.0) (2026-06-18)


### ⚠ BREAKING CHANGES

* **cli:** la opción global --store se elimina por completo del CLI. Pasarla produce el error estándar de Click ("No such option: --store"). El modo degenerado (.duckdb suelto sin workspace.json) deja de resolverse: la única unidad de persistencia es la carpeta con workspace.json. Un .duckdb legacy se adopta con `b2g init .`.

### Features

* **cli:** eliminar --store y el modo degenerado; workspace única forma canónica ([#75](https://github.com/complexluise/bib2graph/issues/75)) ([#85](https://github.com/complexluise/bib2graph/issues/85)) ([a5e46a2](https://github.com/complexluise/bib2graph/commit/a5e46a262081a20ba4841cfebd99fb2c4800211e))
* **networks:** b2g build --corpus-scope (filtrar redes por curación) ([#56](https://github.com/complexluise/bib2graph/issues/56)) ([#82](https://github.com/complexluise/bib2graph/issues/82)) ([cb3df4b](https://github.com/complexluise/bib2graph/commit/cb3df4baf3c6366272a98984146d2e28a81a8021))
* **preprocess:** auto normalize+dedup en ingesta, rapidfuzz core, b2g thesaurus ([#88](https://github.com/complexluise/bib2graph/issues/88)) ([#94](https://github.com/complexluise/bib2graph/issues/94)) ([d09aeae](https://github.com/complexluise/bib2graph/commit/d09aeaeac351401ba26df723cc4afa053f61ceff))


### Bug Fixes

* **curate:** --dump excluye semillas; agrega --scope y columnas de revisión ([#72](https://github.com/complexluise/bib2graph/issues/72), [#58](https://github.com/complexluise/bib2graph/issues/58), [#59](https://github.com/complexluise/bib2graph/issues/59)) ([#81](https://github.com/complexluise/bib2graph/issues/81)) ([daf268c](https://github.com/complexluise/bib2graph/commit/daf268caa3914e6a77db23b3f700790d26a2004f))
* **foraging:** backward chaining deja de persistir placeholders fantasma ([#54](https://github.com/complexluise/bib2graph/issues/54)) ([#79](https://github.com/complexluise/bib2graph/issues/79)) ([e26ec2b](https://github.com/complexluise/bib2graph/commit/e26ec2bcbab69dd3d43a10784507b2e3ecbc36dc))
* **foraging:** forward chaining materializa metadata real ([#78](https://github.com/complexluise/bib2graph/issues/78)) ([#80](https://github.com/complexluise/bib2graph/issues/80)) ([ec640d9](https://github.com/complexluise/bib2graph/commit/ec640d953eb48f772ae7f40d59c21a61da37679e))


### Documentation

* ejemplo YAML, clusters.csv solo redes de paper, curación auto opt-in; versiona notas 11/13 ([#73](https://github.com/complexluise/bib2graph/issues/73), [#74](https://github.com/complexluise/bib2graph/issues/74), [#65](https://github.com/complexluise/bib2graph/issues/65)) ([#83](https://github.com/complexluise/bib2graph/issues/83)) ([3e3429e](https://github.com/complexluise/bib2graph/commit/3e3429e226d2f97eb4e762cfe59591625e6507bc))
* **features:** corregir B3 — el scent es bibliométrico (R4), no frecuencia de enlace ([#91](https://github.com/complexluise/bib2graph/issues/91)) ([8c8e81b](https://github.com/complexluise/bib2graph/commit/8c8e81b74826cb3b7e4b83d47ff3fc423d9c4701))
* **features:** escenarios BDD/Gherkin por historia de usuario (PRD §7) + freshness PRD ([#87](https://github.com/complexluise/bib2graph/issues/87)) ([cac4c5f](https://github.com/complexluise/bib2graph/commit/cac4c5ffdab2c21757bec7d1007432bdd44cdb0d))
* **roadmap:** B3 scent — R4 hecho, no pendiente (traza + banner) ([#92](https://github.com/complexluise/bib2graph/issues/92)) ([1a53115](https://github.com/complexluise/bib2graph/commit/1a531152aba3adcc1a329a4284b905172a647717))
* sanear coherencia de artefactos de entrada (README, conteos, residuos) ([#70](https://github.com/complexluise/bib2graph/issues/70)) ([984edc8](https://github.com/complexluise/bib2graph/commit/984edc83993e28cb70db7fd8dedef63b27ba85da))

## [0.5.0](https://github.com/complexluise/bib2graph/compare/v0.4.0...v0.5.0) (2026-06-17)


### Features

* **cli:** b2g curate — dump + import de curación por CSV ([#22](https://github.com/complexluise/bib2graph/issues/22), [#26](https://github.com/complexluise/bib2graph/issues/26)) ([#44](https://github.com/complexluise/bib2graph/issues/44)) ([04bce5a](https://github.com/complexluise/bib2graph/commit/04bce5adffda754f03d0fd96a7306208126e41ab))
* **cli:** equation.yaml cargable (seed --spec) + b2g restore offline (9a, [#33](https://github.com/complexluise/bib2graph/issues/33)) ([#51](https://github.com/complexluise/bib2graph/issues/51)) ([23436ef](https://github.com/complexluise/bib2graph/commit/23436efdd3deffc51679e2deb9e6b80091b06e80))
* **examples:** valoraciones reproducible 100% por CLI (Ciclo B) ([#67](https://github.com/complexluise/bib2graph/issues/67)) ([be75b4a](https://github.com/complexluise/bib2graph/commit/be75b4a71670e3d3c64cfa3a111808f9539c4efa))
* **examples:** workspace valoraciones + gate de reproducibilidad R2 (9b, cierra [#33](https://github.com/complexluise/bib2graph/issues/33)) ([#52](https://github.com/complexluise/bib2graph/issues/52)) ([c7dfba7](https://github.com/complexluise/bib2graph/commit/c7dfba710090195baed0d225f9dbf75c5412e797))
* **foraging:** forward chaining batcheado con cap por semilla ([#21](https://github.com/complexluise/bib2graph/issues/21)) ([#42](https://github.com/complexluise/bib2graph/issues/42)) ([58a394d](https://github.com/complexluise/bib2graph/commit/58a394d9f973ed244ffb3ec9d4a190897d4430cb))
* **networks:** capa declarativa NetworkSpec YAML + b2g networks (Hito 9) ([#47](https://github.com/complexluise/bib2graph/issues/47)) ([8d15c24](https://github.com/complexluise/bib2graph/commit/8d15c24a185ae51d794c20b8bc98b28bb600acdb))
* **networks:** capa decorate — labels + atributos legibles en nodos ([#25](https://github.com/complexluise/bib2graph/issues/25)) ([#43](https://github.com/complexluise/bib2graph/issues/43)) ([9c4597c](https://github.com/complexluise/bib2graph/commit/9c4597c95102acbf3c9ecf410c45d8cfce976b44))
* **networks:** tabla de clusters a CSV ([#31](https://github.com/complexluise/bib2graph/issues/31)) ([#46](https://github.com/complexluise/bib2graph/issues/46)) ([49cf28b](https://github.com/complexluise/bib2graph/commit/49cf28b4cf7d8f05416e60ae4ac4f53e0fd58984))
* **seed:** b2g seed --from-bib + filtro de año real ([#50](https://github.com/complexluise/bib2graph/issues/50), Ciclo 10) ([#53](https://github.com/complexluise/bib2graph/issues/53)) ([f4d3b8a](https://github.com/complexluise/bib2graph/commit/f4d3b8a70a60dd4d47e0c0b422dd268e54bf4186))
* **sources/cli:** seed --max-results + negaciones --exclude ([#14](https://github.com/complexluise/bib2graph/issues/14), [#30](https://github.com/complexluise/bib2graph/issues/30)) ([#45](https://github.com/complexluise/bib2graph/issues/45)) ([882e7fa](https://github.com/complexluise/bib2graph/commit/882e7fa3f8dcef0fdbf81050419445dfc4453b83))
* **workspace:** snapshot/export por ambiente + aviso de staleness ([#32](https://github.com/complexluise/bib2graph/issues/32)) ([#49](https://github.com/complexluise/bib2graph/issues/49)) ([861daa9](https://github.com/complexluise/bib2graph/commit/861daa96b6706c7ed64f474e3ecece709911119f))
* **workspace:** workspace por investigación — b2g init + resolución ambiente (ADR 0029) ([#41](https://github.com/complexluise/bib2graph/issues/41)) ([23bf94e](https://github.com/complexluise/bib2graph/commit/23bf94e93a96cb388faf55cefbf093a398460dd3))


### Bug Fixes

* **sources:** filtro --exclude mal-formado en OpenAlex ([#30](https://github.com/complexluise/bib2graph/issues/30)) ([#66](https://github.com/complexluise/bib2graph/issues/66)) ([8c9ea88](https://github.com/complexluise/bib2graph/commit/8c9ea88c9eada832b45796d4fc002a56e8614df2))


### Documentation

* API.md §7.1, ADR 0014 nota AS-BUILT, AGENTS (437), ROADMAP. Cierra [#25](https://github.com/complexluise/bib2graph/issues/25). ([9c4597c](https://github.com/complexluise/bib2graph/commit/9c4597c95102acbf3c9ecf410c45d8cfce976b44))
* **arch:** ADR 0029 workspace por investigación (Propuesta) + propagación ([#40](https://github.com/complexluise/bib2graph/issues/40)) ([37cce84](https://github.com/complexluise/bib2graph/commit/37cce84d19d3b2aace0dd8c77ea2cacb88731538))
* mover notas de referencia a docs/Notas/ + gitignore datos de usuario ([#27](https://github.com/complexluise/bib2graph/issues/27)) ([87e66a6](https://github.com/complexluise/bib2graph/commit/87e66a69cbfd49704dd275707215a9c335c8c339))
* **notas:** commitear Nota 09 (sesión QA — ecología de valoraciones) ([#36](https://github.com/complexluise/bib2graph/issues/36)) ([ca43163](https://github.com/complexluise/bib2graph/commit/ca43163d2df85730d48aedfedfef6c510b932d46))
* **notas:** explorar frontend tool-for-thought + revisión de referentes ([#24](https://github.com/complexluise/bib2graph/issues/24)) ([4f50b95](https://github.com/complexluise/bib2graph/commit/4f50b95339c08cdab6393e6fc13a77437332c0b3))
* **notas:** Nota 10 — tensiones RESUELTAS + mapeo a issues ([#35](https://github.com/complexluise/bib2graph/issues/35)) ([0a2cbe8](https://github.com/complexluise/bib2graph/commit/0a2cbe86bb4801b4ef1e875ec81cb9e0f1be9ed2))
* **notas:** Nota 12 — encuadre de arquitectura GUI (decisiones A-G propuestas) ([#37](https://github.com/complexluise/bib2graph/issues/37)) ([dcee48d](https://github.com/complexluise/bib2graph/commit/dcee48dce2498ea8a99ffb06e334d152057f8e0e))
* **notas:** síntesis de contextualización GUI (descomposición 07/08/09) ([#28](https://github.com/complexluise/bib2graph/issues/28)) ([e4de811](https://github.com/complexluise/bib2graph/commit/e4de811b9ea92cbc4cdf42aa2e3341160ae025bb))
* **roadmap:** reevaluación pre-GUI — Hitos 1–9 hechos, 10 a la GUI, 11 descartado ([#48](https://github.com/complexluise/bib2graph/issues/48)) ([af34a82](https://github.com/complexluise/bib2graph/commit/af34a82a8fcd6c212c9d25c48bc8168ad6daadf4))

## [0.4.0](https://github.com/complexluise/bib2graph/compare/v0.3.2...v0.4.0) (2026-06-16)


### Features

* **enrichers:** costura Enricher + resolución references→DOI (Hito 8a) ([#10](https://github.com/complexluise/bib2graph/issues/10))
* **enrichers:** co-citación end-to-end poblando cited_by_id (Hito 8b — completa el Hito 8) ([#11](https://github.com/complexluise/bib2graph/issues/11))
* **preprocessors:** dedup fuzzy determinista con rapidfuzz (Hito 7) ([#12](https://github.com/complexluise/bib2graph/issues/12))


### Bug Fixes

* **ci:** fijar release-please target-branch a main ([#16](https://github.com/complexluise/bib2graph/issues/16)) ([314774f](https://github.com/complexluise/bib2graph/commit/314774fd2bd534cece9a39cc24d4a46de0334f78))

## [0.3.2](https://github.com/complexluise/bib2graph/compare/v0.3.1...v0.3.2) (2026-06-16)


### Documentation

* **agents:** documentar el flujo GitFlow-lite en AGENTS.md + crear CLAUDE.md ([#8](https://github.com/complexluise/bib2graph/issues/8)) ([76254a7](https://github.com/complexluise/bib2graph/commit/76254a7bdd2678edb7f1e35e1e0a050622d3f811))
* **arch:** ADR 0024 (orden D3 vía _seq) + saneamiento de coherencia ([e6f0e51](https://github.com/complexluise/bib2graph/commit/e6f0e5124bf3da8f1e900ed75128e06198e839d0))
* **contributing:** documentar el flujo GitFlow-lite (dev/main) + CI en dev ([665988c](https://github.com/complexluise/bib2graph/commit/665988cd6e84fd6523779c280d3245e5156ca43d))
* **contributing:** flujo GitFlow-lite (dev/main) + CI en dev ([1e17869](https://github.com/complexluise/bib2graph/commit/1e17869e81e9d2ddf932d4baacdd542fe5051155))

## [0.3.1](https://github.com/complexluise/bib2graph/compare/v0.3.0...v0.3.1) (2026-06-16)


### Documentation

* ROADMAP a carpeta + saneamiento de coherencia y enlaces ([82e69c3](https://github.com/complexluise/bib2graph/commit/82e69c3206e8dfc0cd3cb724d9a709e0864d17d9))
* ROADMAP a carpeta + saneamiento de coherencia y enlaces ([7aa0a4e](https://github.com/complexluise/bib2graph/commit/7aa0a4e15d253cb583f2ab213a3ed00f3e408721))

## [Unreleased]

## [0.3.0] - 2026-06-16

> **Remediación R1–R5 + cleanup.** Cierra la brecha AS-BUILT↔TARGET del red-team (Nota 06):
> identidad≠procedencia (hash determinista), ciclo de dominio `cycle.py`, scent bibliométrico
> sin IA generativa, robustez/hardening, comando `monitor`. El `corpus_hash` cambia a propósito
> (breaking interno) — de ahí el corte v0.3.

> **Modelo nuevo bloqueado por el PO (2026-06-15)** tras el red-team del AS-BUILT v0.2
> ([Nota 06](docs/Notas/06-critica-as-built-v0.2.md)): el **producto no usa IA generativa** (ADR
> 0022); **capa base** `constants`/`models`/`schemas` única (ADR 0023); enmiendas a
> 0008/0011/0016/0017/0020/0021. La **tanda de remediación R1–R5** del [roadmap](docs/ROADMAP/README.md) lo
> implementa **antes** de los Hitos 7–11. Esta sección documenta el diseño nuevo; el código se
> entrega por hito R.

### Added (cleanup pre-v0.3 — **2026-06-16**)
- **Comando `b2g monitor`** (12° subcomando): re-chequea OpenAlex por **citantes nuevos** del corpus
  (forward chaining), mergea los candidatos nuevos a la biblioteca viva y **transiciona a `MONITORED`**
  (paso 8 del ciclo, Ellis). `data = {new_candidates, total_papers, loop_state, round}`, envelope
  `schema="1"`; `--email` para el polite pool; sin corpus/estado previo → `DataError` (exit 2). Con esto
  **`MONITORED` deja de ser inalcanzable** (cierra el seguimiento de R3/R5). ADR 0021 (enmienda) / 0016.

### Changed (cleanup pre-v0.3 — **2026-06-16**)
- **Alias `LoopState = CycleState` RETIRADO**: el código usa **solo `CycleState`** (de
  `bib2graph.cycle`); se eliminó de `backends/duckdb.py` y `stores/duckdb.py` (cierra la recomendación
  "a retirar pre-1.0" de R3). Una sola clase para el concepto del ciclo.

### Fixed (cleanup pre-v0.3 — **2026-06-16**)
- **`merge` de `DuckDBBackend` ya NO interpola ids crudos en el SQL** (footgun de la Nota 06,
  `backends/duckdb.py:417,423`): se reemplazó el `... id IN ('<id>',...) ORDER BY CASE id WHEN ...` por
  leer las filas y **ordenar en Python** por orden de aparición antes de reinsertar. Orden determinista
  D3 preservado; sin SQL construido con datos. (La alternativa CTE quedó descartada.) ADR 0013 (AS-BUILT).

### Changed (modelo / docs — diseño objetivo)
- **El producto NO usa IA generativa** (ADR 0022, **Hito R4 ✅ 2026-06-16**): el *information scent*
  del forrajeo deja de ser una heurística de frecuencia de enlace y pasa a **scent bibliométrico
  determinista** que consume el primitivo `collect_item_to_papers` de los proyectores, **sin LLM ni
  embeddings**. As-built: backward = **fuerza de co-citación con el corpus**; forward = **fuerza de
  citación directa al corpus** (señal primaria; el AS-BUILT inicial midió acoplamiento puro y degeneraba
  a 0 con referencias ralas → corregido a citación directa **dentro de R4**:
  `forward_score(Y) = |{ref ∈ Y.references_id : ref ∈ corpus_ids}|`); **centralidad diferida**.
  Un solo sentido de "AI-in-the-loop": el desarrollo es asistido por IA; el producto no.
- **Identidad ≠ procedencia** (ADR 0017 enmendado, **Hito R2 ✅ 2026-06-16**): el `corpus_hash` se
  computa **solo sobre contenido bibliográfico** (excluye `provenance`/timestamps; incluye
  `curation_status`); el reloj se inyecta desde la **frontera CLI** (`accept`/`reject`/`filter` pasan
  `decided_at`), con un **fallback `datetime.now(UTC)`** para uso como librería (no afecta la
  identidad); Louvain corre con `random_state` derivado del content-hash → **snapshot reproducible
  bit a bit**. (`resolution` de Louvain **diferido a Hito 9**, NetworkSpec.)
- **Ciclo = FSM cíclico de dominio** (`cycle.py`, ADR 0016 enmendado, **Hito R3 ✅ 2026-06-16**):
  `SEEDED→FORAGED→FILTERED→BUILT→MONITORED` con **`reseed`** (loop-back a `SEEDED` + contador de
  **ronda**, acumula) de primera clase. El enum de estados **sale del backend** a `bib2graph.cycle`
  (dominio puro; el backend solo persiste — columna `round` en `loop_state_log`; alias transicional
  `LoopState = CycleState`, a retirar pre-1.0); `seed` con estado previo se trata como `reseed`;
  `chain`/`filter`/`build` derivan su destino de `apply_transition` (fuente única). **Curación
  transversal** visible en `b2g status`: campos `curation_available`/`round` **aditivos** que mantienen
  `schema="1"` (ADR 0021 enmendado). `MONITORED` está en el modelo, sin comando que lo dispare aún.
- **Capa base de vocabulario + modelos** (ADR 0023): `constants.py` (`Col`/`CurationStatus`/
  `NetworkKind`) como fuente única de literales; `ProvenanceEvent(BaseModel)` con parseo que **falla
  ruidoso**; `PaperRow` ⇄ `CORPUS_SCHEMA` de una sola fuente (Hito R1).

### Removed (diseño objetivo)
- **`explain_candidate`, `foraging/explain.py` y el extra `[llm]`** **eliminados** (ADR 0022,
  **Hito R4 ✅ 2026-06-16**): el producto no usa IA generativa (verificable: el import falla, el extra
  no está en `pyproject.toml`).
- **La "máquina de tensiones"** (antigua "inserción de IA nº2") se **retira del producto** —no se
  difiere a v2, se borra (ADR 0008 enmendado). El **fallback semántico/LLM del thesaurus** también se
  retira (ADR 0011 enmendado): el thesaurus es curado y determinista.

### Fixed (**Hito R5 ✅ 2026-06-16**)
- **UTF-8 en la frontera CLI** (`cli/__init__.py:main` → `_force_utf8()`): el envelope `--json`
  (`ensure_ascii=False`) y `--help` dejan de corromper acentos en Windows cp1252 (Nota 06 RAÍZ 3).
- **Fin del O(n²) en carga**: los cuatro loaders (seed/load OpenAlex, BibTeX, Forager) usan el bulk
  `Corpus.from_arrow` (+ helper `_rows_with_ids`) en vez del loop `add_paper`/`_clone` que re-upserteaba
  la tabla entera por fila.
- **`fetch_citing` con retry/backoff** ante 429/5xx (exponential backoff, 3 intentos). *(El **batching
  por OR** queda diferido —mejora de performance, el N+1 persiste pero ahora es resiliente al
  rate-limit—; ver ROADMAP Hito R5.)*
- **Footguns de la Nota 06** colapsados/eliminados: rama muerta de `OSError` en `_errors.py`;
  `except Exception` de `detect_communities` (`facade.py`) que enmascaraba fallos; param muerto `g` de
  `cocitation_quality_report`; `Literal` duplicado de `NetworkSpec.kind` → `NetworkKind` (fuente única).

### Changed (cambios de comportamiento — **Hito R5 ✅ 2026-06-16**)
> Endurecen el contrato (la Nota 06 los pidió: "sin no-ops silenciosos"). No tocan `schema="1"` ni los
> exit codes externos; sí cambian qué pasa ante entradas inválidas.
- **Filtros PRISMA LANZAN ante campo/operador desconocido** (`ValueError` accionable). Antes era un
  no-op silencioso (`return True` → no filtraba, escondiendo el error).
- **`status`/`validate` ya NO auto-crean el store** ante un typo en `--store` (`open_store_readonly` →
  `StoreError` si el archivo no existe). Antes creaban un `.duckdb` vacío en silencio.
- **`.bib` con error de parseo grave LANZA** `ValueError`; un `.bib` vacío / con entradas sin título
  → `UserWarning`. Antes se tragaba en silencio.
- **`AttributeError` ya no se mapea a exit 3 en `@handle_errors`**: la capacidad-de-source-faltante se
  convierte en `DependencyError` (exit 3) con un pre-check `hasattr` en el comando `chain`; un
  `AttributeError` genuino se propaga limpio (no se disfraza de "capacidad no disponible").
- **`Manifest.lib_version` desconocida = `"unknown"`** (antes `"0.0.0"`): no se inventa una versión
  falsa que mienta sobre la reproducibilidad.

> **Tanda de remediación R1–R5 COMPLETA** (2026-06-16). Próximo: **Hito 7** (deduplicación fuzzy,
> extra `[dedup]`).

## [0.2.0] - 2026-06-15

> **Hitos 5 y 6.** Forrajeo + CLI agente-native: el flujo `seed → chain → filter →
> build → export` corre de una **ecuación** a un **GraphML** **sin escribir código**,
> sobre la biblioteca viva. v0.2 con capacidades completas **del flujo** (no del producto:
> co-citación end-to-end y `explain_candidate`/`[llm]` quedan como stubs/futuros). Tag local
> anotado `v0.2.0` (publicación pendiente).

### Added
- **Forrajeo** (`Forager`: chaining backward/forward, ranking por *information
  scent* = **frecuencia de enlace** —heurística determinista, no IA/LLM—, `preview`
  sin red, filtros PRISMA que marcan `rejected`, `Preprocessor` + thesaurus
  multilingüe). `explain_candidate` (extra `[llm]`) es **stub**. ADR 0008/0011/0020.
- **CLI agente-native `b2g`** (`cli/`): 11 subcomandos (`seed`/`chain`/`filter`/
  `accept`/`reject`/`build`/`export`/`snapshot`/`status`/`inspect`/`validate`),
  envelope `--json` versionado, exit codes 0–5, `--store` global sin estado,
  transiciones `LoopState` automáticas. ADR 0021.

## [0.1.0] - 2026-06-15

> **Hitos 1–4 (+ rework 1.5).** Pipeline mínimo end-to-end: de una **ecuación de
> búsqueda a las redes bibliométricas desde código Python**, sobre una biblioteca
> viva en DuckDB. Tag local anotado `v0.1.0` (publicación pendiente).

### Added
- **Núcleo `Corpus`** (tabla canónica Arrow + Pydantic v2): identidad estable
  (`id`), `merge` idempotente, `accept`/`reject` con `provenance` (log de
  eventos), `snapshot`/`CorpusSnapshot` con `corpus_hash` reproducible. ADR 0013.
- **`TabularBackend` (Protocol) + `InMemoryBackend`** (núcleo puro) y
  **`DuckDBBackend`** (biblioteca viva por defecto: mutación por SQL, `LoopState`,
  single-writer); `DuckDBStore` como fachada de costura. El núcleo no importa
  `duckdb` (carga perezosa). ADR 0015/0016/0019.
- **Redes** (`networks/`): proyectores (acoplamiento, co-citación, co-autoría,
  instituciones, co-word), analizadores (métricas, centralidad, comunidades,
  asortatividad, calidad), exportadores GraphML/CSV, `Networks.quick`. ADR 0014.
- **Costuras `Source`** (`OpenAlexSource` con traducción de ecuación + reporte de
  límites; `BibtexSource`, extra `[bibtex]`). ADR 0007/0012/0017/0018.
- **2º giro** (ADR 0015–0019): `Corpus` sobre `TabularBackend`, máquina de estados
  del lazo (`LoopState`), reproducibilidad por snapshot sellado, `Source`
  agnóstico (mínimo universal vs enriquecimiento), concurrencia single-writer.
- **Migración a uv** como gestor del proyecto (lockfile, `.python-version`,
  dev-dependencies); `docs/decisiones/registro-ia.md` (decisiones tomadas por la
  IA); ADR 0012–0020; reescritura de PRD/ARCHITECTURE/API/ROADMAP/README.

### Changed
- **OpenAlex** es el backbone de datos (ADR 0007); BibTeX pasa a `Source`
  secundaria. **Persistencia por defecto: biblioteca viva DuckDB** como backend
  del `Corpus` (ADR 0009/0015); el snapshot es un export sellado, no el modelo.

### Deprecated
- **Snapshot inmutable / `InMemoryStore` / `ParquetStore` como persistencia por
  defecto** (premisa de ADR 0003 y de la versión previa de 0006): superados por
  la biblioteca viva en DuckDB. `ParquetStore` queda declarado, no implementado.
