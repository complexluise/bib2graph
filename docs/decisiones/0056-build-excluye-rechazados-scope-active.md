# 0056 — `b2g build` excluye a los rechazados por defecto: scope `active`

- **Estado:** Aceptada
- **Fecha:** 2026-12-30
- **Decidido por:** el **PO** decidió en [#360](https://github.com/complexluise/bib2graph/issues/360)
  que el default de `b2g build` deje fuera a los `rejected`. El token `active`, que `all` siga como
  inclusión explícita, el sello `networks/.scope`, la alineación de `read top` y el texto de la ayuda
  son **síntesis de la IA (architect)** contra `dev` (base `06fff3b`); van en `registro-ia.md`
  (0056.x) para que el PO los valide.
- **Milestone:** 0.16.0. **BREAKING de comportamiento** (no de forma: `schema="1"` intacto).
- **Enmienda a:** [0038](0038-destino-verbos-huerfanos-0037.md) **P2** (el default de `build --scope`
  era `all`), [0021](0021-cli-agente-native-contrato.md) (semántica y vocabulario de `--scope`),
  [0037](0037-superficie-cli-10-verbos-ciclo.md) §(a)/(f) (fila de `build` y ejemplo de `maturity`
  con `scope:"all"`) y [0051](0051-scope-accepted-excluye-rejected.md) (reabre, acotada, su
  alternativa (b): un scope "todo menos rechazados").
- **Relacionada con:** [0029](0029-workspace-por-investigacion.md) (sello `.corpus_hash` y
  staleness), [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) D2.3/R5 (sello por
  carril), [0050](0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D4 (`export --scope`),
  [0052](0052-red-tipada-en-arrow-corpus.md) (red en el Arrow), [0044](0044-precedencia-inclusion-manual-en-curate.md).

## Contexto

`b2g build --scope` acepta `all | accepted | seeds` con default `all` (`cli/commands/build.py:636`,
fijado por ADR 0038 P2 para el camino one-shot "sin curar"). Con `all`, un paper que el usuario
**rechazó** (`curate reject`, `curate filter`) sigue entrando a las redes: aparece como nodo central,
aporta aristas de acoplamiento y co-citación y mueve las comunidades. El usuario descarta un paper y
la red se lo sigue mostrando. La alternativa, `--scope accepted`, es demasiado estrecha para el
uso normal: deja afuera a todos los candidatos del `chain` que todavía no se curaron.

#360 pide además que la ayuda aclare que `accepted` ya excluye a los rechazados (ADR 0051): hoy dice
"`accepted` = semillas (is_seed=True) + papers aceptados" y no lo menciona.

Dos hechos del código condicionan el diseño:

- **Staleness con scope ≠ `all` ya está rota.** `build` sella `networks/.corpus_hash` con el hash del
  corpus **filtrado** (`build.py:576-583`), pero `status` compara contra el hash del carril
  **completo** (`status.py:282-285`; lo mismo `service/reads.py:156`). Hoy solo se nota con
  `--scope accepted|seeds`. Si el default excluye a los rechazados, `status` avisaría *stale* para
  siempre en todo corpus con un rechazo.
- **`read top` recomputa las redes sobre el carril completo** (`service/reads.py:get_network`,
  `get_top`) y declara `maturity.scope = "all"`. Es la "salida de investigación" (API.md §`read`):
  si `build` deja afuera a los rechazados y `read top` no, las dos lecturas de la misma red
  discrepan.

## Decisión

### D1 — Un scope nuevo, `active`, y es el default de `build`

- **`Corpus.scoped('active')`** = `curation_status != 'rejected'`: semillas, candidatos y aceptados,
  sin rechazados. Pura y determinista, como los demás scopes.
- **`b2g build --scope [active|all|accepted|seeds]`, default `active`.** `all` queda como la forma
  **explícita** de incluir a los rechazados (reproduce el comportamiento anterior).
- **Vocabulario CLI = interno** para `active` (no hay alias como `seeds`→`seeds_only`):
  `cli/_scope.py::map_scope` no cambia.
- `accepted` (ADR 0051) y `seeds` (estructural, incluye rechazadas, 0051 §Alcance) **no cambian**.
- `--spec` usa el mismo `--scope` (el scope del corpus es previo a la `NetworkSpec`; no confundir con
  `NetworkSpec.scope`).

**Ayuda de `build --scope`** (texto exacto propuesto):

> Filtra el corpus antes de construir las redes. 'active' (default) = todo el carril menos los
> rechazados. 'all' = todo el carril, incluidos los rechazados. 'accepted' = semillas + aceptados,
> sin los rechazados (una semilla rechazada queda fuera). 'seeds' = solo las semillas, incluidas las
> rechazadas (la cohorte de partida). Si el scope deja 0 papers, termina con exit 0 y un warning
> accionable.

### D2 — El build sella su scope y la staleness compara contra él

- `build` escribe **`networks/.scope`** con el token interno (`active`, `all`, `accepted`,
  `seeds_only`) junto a `.corpus_hash` y `.provider`, también en `--out-dir` y en el camino de scope
  vacío.
- `status` (y `service/reads.py`, que repite el cálculo) calcula el hash vivo como
  `compute_corpus_hash(store.load().scoped(sealed_scope).to_arrow())` sobre el carril sellado.
- **Sin `.scope`** (cache construida antes de 0.16.0): se asume `all`, que es lo que producía el
  default anterior. Un build viejo con `--scope accepted` seguirá viéndose *stale* hasta el próximo
  `build` (que es lo que pasa hoy).
- `Workspace` gana `read_networks_scope() -> str` (default `"all"`).

### D3 — `maturity`, `corpus_hash` y envelope

- `data.scope` y `maturity.scope` de `build` valen `"active"` por default; `data.corpus_scope`
  también (vocabulario interno). Es un **valor nuevo** del enum: aditivo para `schema="1"`, pero un
  consumidor que valide `scope` contra `all|accepted|seeds` tiene que aceptarlo.
- `maturity.curated` **no cambia**: se calcula sobre el corpus completo, antes del scope
  (`build.py:602`), así que un corpus con solo rechazos sigue declarándose curado.
- El `.corpus_hash` sellado y la semilla de Louvain salen del corpus filtrado, como hoy. En un corpus
  **sin rechazados**, `active` y `all` dan el mismo subconjunto y **el mismo hash** (no cambia nada).
  Con rechazados, el primer `build` después de actualizar da otra red y otras comunidades: es el
  efecto buscado.

### D4 — Alineación de los otros `--scope`

| Comando | Decisión | Por qué |
|---|---|---|
| `read top` | **Se alinea:** gana `--scope [active\|all\|accepted\|seeds]`, default `active`; `get_top`/`get_network` reciben `scope`; `maturity.scope` refleja el valor | Lee la misma red que `build`: las dos tienen que coincidir por default |
| `chain --scope` | Acepta el token `active` (paridad de vocabulario). **El comportamiento sin flags no cambia** (forrajea desde todas las semillas) | El origen del chaining es otra unidad (semillas, ADR 0020: el chaining precede a la curación). Si una semilla rechazada debe dejar de forrajearse es otra decisión del PO |
| `export --scope` (`arrow`/`bibtex`) | Acepta `active`. **Default sigue `all`** | `export` serializa el corpus, con `curation_status`: un consumidor PRISMA necesita ver a los rechazados, y uno que no los quiere filtra o pide `--scope active` |
| `curate dump --scope` | Sin cambios | Otro vocabulario (`candidates\|seeds\|all`): qué filas se revisan, no qué entra a la red |
| `snapshot create` | Sin cambios (carril completo, `maturity.scope = "all"`) | Es la foto del estado, no una red |

## Alternativas descartadas

- **Cambiar la semántica de `all` para que excluya rechazados** (con un `--include-rejected`). `all`
  dejaría de significar "todo" en `build` pero no en `export`; el nombre mentiría.
- **Default `accepted`.** Descarta a todos los candidatos sin curar, y en el one-shot
  (`seed → chain → build` sin curar) deja solo las semillas. Es un cambio mucho más grande que el que
  decidió el PO.
- **Excluir rechazados dentro de `all` solo en `build`** (sin token nuevo). No habría forma de pedir
  el comportamiento anterior, y el `data.scope = "all"` del envelope sería falso.
- **Reusar el argumento de 0051 contra un scope nuevo.** 0051 descartó un scope "todo menos
  rechazados" porque **`accepted`** seguía incluyendo rechazados y el usuario tendría que descubrir
  otro token para lo que ya esperaba de `accepted`. Eso se arregló con su opción (a). Este ADR
  responde otra pregunta, el **default** de `build`, que necesita un nombre propio: ni `all` ni
  `accepted` lo describen. El usuario no tiene que descubrirlo porque es el default.
- **No sellar `.scope` y comparar siempre contra `all`.** Deja la staleness rota justo en el caso
  que pasa a ser el normal.

## Consecuencias

- **(+)** Rechazar un paper lo saca de las redes por default, sin flags.
- **(+)** Se arregla de paso la staleness de `status` con `--scope accepted|seeds`.
- **(−) BREAKING de comportamiento.** El mismo `b2g build` sobre un corpus con rechazados da menos
  nodos y otras comunidades. El commit lleva footer `BREAKING CHANGE:`; las release notes indican
  `--scope all` para volver al comportamiento anterior.
- **(−)** `scope` gana un valor (`active`) en `data.scope`, `data.corpus_scope` y `maturity.scope`.
- **(−)** `read top --scope` es un flag nuevo.
- **(=)** El Arrow exportado con el default `all` puede incluir a los rechazados con columnas de red
  nulas (no están en la red). Ya pasa hoy con `build --scope accepted`. La metadata Arrow no
  registra el scope del corpus del build (`network_scope` es el de la `NetworkSpec`); sumarlo queda
  fuera de este ADR.
- **Drift detectado (no bloquea):** `cli/commands/chain.py` tiene su propio mapa
  `_SCOPE_TO_INTERNAL` (`chain.py:53-55`, `:121`) en vez de usar `cli/_scope.py::map_scope`, que se
  extrajo para evitar copias. Al agregar `active` conviene unificarlo.

## DoD

**Código** (`coder`):

- [ ] `corpus.py::scoped`: rama `'active'`; docstring y mensaje de error con los cuatro valores.
- [ ] `cli/commands/build.py`: `Choice(["active", "all", "accepted", "seeds"])`, `default="active"`,
      ayuda de D1; sellar `networks/.scope` (también en `--out-dir` y en el camino de scope vacío).
- [ ] `workspace.py`: `read_networks_scope()` (default `"all"`).
- [ ] `cli/commands/status.py` y `service/reads.py` (cálculo de staleness): hash vivo de
      `scoped(sealed_scope)`.
- [ ] `cli/commands/read.py` (`top`) + `service/reads.py::get_top`/`get_network`: `--scope` con
      default `active`; `maturity.scope` = token.
- [ ] `cli/commands/chain.py`: `active` en el `Choice`; usar `map_scope` en vez de `_SCOPE_TO_INTERNAL`.
- [ ] `cli/commands/export.py`: `active` en el `Choice`; default sin cambios.
- [ ] Skill vendoreada (`src/bib2graph/skill/`): donde enseñe `build --scope`, el default nuevo.
- [ ] `docs/API.md` ya describe el contrato (§`build`, §`read top`, §1.2, Apéndice `maturity`,
      §`chain`, §`export`); el PR que lo implementa quita la marca "en implementación".

**Tests TDD mínimos:**

- `test_scoped_active_excluye_rejected` (semilla rechazada, candidato rechazado, aceptado, candidato
  → quedan los dos últimos y ninguna semilla rechazada) + determinismo del hash.
- `test_build_default_scope_active` (`data.scope == "active"`, rechazados fuera de los nodos del
  GraphML, `maturity.scope == "active"`, `maturity.curated` true con solo rechazos).
- `test_build_scope_all_incluye_rejected` (comportamiento anterior intacto).
- `test_build_help_scope_menciona_rechazados` (la ayuda nombra `active` como default y dice que
  `accepted` excluye rechazados).
- `test_build_sella_scope` (`networks/.scope` con el token interno; también con `--out-dir`).
- `test_status_no_stale_tras_build_active_con_rechazados` / `test_status_stale_tras_rechazar` /
  `test_status_cache_sin_scope_asume_all`.
- `test_read_top_default_active` / `test_read_top_scope_all`.
- `test_chain_scope_active` / `test_export_scope_active` / `test_export_default_sigue_all`.
- Gate R2 (`examples/valoraciones`, sin rechazados): `corpus_hash` y comunidades iguales a las
  actuales.
