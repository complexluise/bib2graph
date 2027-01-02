# 0064 — Leer e incorporar la base intelectual: `read refs` y `chain --materialize`

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2026-12-31
- **Decidido por:** IA (coder), a partir del DoD de #435; pendiente de validación del PO.
- **Milestone:** 0.18.0.
- **Precisa:** la opción B de [#54](https://github.com/complexluise/bib2graph/issues/54) (el backward
  registra sin materializar) y [0050](0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D2
  (`source_kind="chaining_backward"`). Usa [0058](0058-cache-mapeo-parcial-refs-doi.md) y
  [0062](0062-merge-references-par-alineado.md) como fuente local de DOIs.
- **Origen:** [#435](https://github.com/complexluise/bib2graph/issues/435) (hallazgos G4-1, G4-2 y G3-6
  del inventario de investigaciones).

## Contexto

Desde #54 el backward solo deja las referencias observadas en `referenced_but_not_fetched`: no
fabrica filas-fantasma, pero tampoco trae nada al corpus. En tres investigaciones reales
(salario mínimo, UX/UI, historia de la IA) pasó lo mismo: `chain --direction backward` termina con
`new_candidates: 0`, y para ver "las referencias más citadas por las semillas" —la base intelectual
del campo— se escribieron scripts a mano que leen `library.duckdb`, cuentan `references_id` y piden
los títulos a OpenAlex por lotes (`refs_backward.py`, `refs.py`, `f_canon.py`). Uno de ellos además
consolidaba ids de motor duplicados del mismo trabajo.

## Decisión

- **D1 — `b2g read refs` es la lectura de la base intelectual.** Lista las referencias de
  `references_id` que **no** están en el carril, ordenadas por cuántos papers del scope las citan
  (la misma señal que el scent backward). "No está en el carril" se mide por `id`, por `source_id`
  **y por DOI**: una referencia cuyo DOI ya está en el corpus cuenta como incorporada aunque el
  corpus la tenga bajo otro id de motor. Flags: `--top N` (default 20), `--scope
  [active|all|accepted|seeds]` (qué papers cuentan como citantes; default `active`, como `read top`),
  `--min-count N`, `--no-network`, `--budget N`, `--email`, `--source`, `--json`. Es una lectura:
  **no escribe** en el store (ni siquiera los metadatos resueltos).
- **D2 — Metadatos por lote, con lo local como piso.** Sin red (`--no-network`) se usa lo que hay en
  la biblioteca: el DOI del par alineado `references_id`/`references_doi` (ADR 0062) y del caché
  `ref_doi_cache` (ADR 0058); título y año quedan `null`. Con red se resuelven título, año y DOI
  **solo de las N listadas**, por lotes de 100 ids (`fetch_works_by_ids`, un request por lote,
  contado contra `--budget`). Un fallo de red degrada a lo local con un warning; no es error.
- **D3 — Consolidación por DOI y por versiones de la misma obra.** `service.reads.consolidate_refs`
  une en una entrada las referencias que son el mismo trabajo; los citantes se **unen** (un paper que
  cita dos versiones cuenta una vez) y los demás ids van a `aliases`. Dos pasadas: (1) **mismo DOI**
  (ids de motor duplicados; principal = el de más citantes); (2) **versiones** con el agrupador de
  `curate dedup`, `preprocessors.dedup.group_work_versions` (ADR
  [0070](0070-dedup-versiones-del-mismo-trabajo.md): apellido del primer autor + año ±1 + título
  difuso; principal = el canónico que elige, que prefiere la versión publicada). La segunda pasada
  necesita título, año y autores, así que solo agrupa entre referencias ya resueltas por red (las N
  listadas); con `--no-network` solo actúa la primera. Corre antes del corte a N y otra vez después
  de resolver (lo resuelto puede revelar duplicados o una referencia ya incorporada).
- **D4 — `chain --materialize` incorpora sin sembrar.** Con `--direction backward` (o `both`), las
  referencias backward elegidas se traen por id y entran al corpus como **candidatas**
  (`is_seed=False`, `curation_status=candidate`) con provenance `action="fetched"`,
  `chaining_hop=1`, `source="chaining:backward"`, `source_kind="chaining_backward"`. Las
  materializadas salen de `referenced_but_not_fetched` (nuevo `discard_referenced_refs` en el
  Protocol del backend); las que no se trajeron siguen registradas. La pasada refs→DOI corre después
  y también cubre las filas nuevas.
- **D5 — `--materialize` exige un tope explícito.** `--min-scent N` (referencias citadas por al
  menos N papers-origen) y/o `--max-candidates N` (las N más citadas; el flag ya acotaba el ranking).
  Sin ninguno → `UsageError` exit 1 que sugiere `--min-scent 1` para traer todas. No se reusa
  `--top` porque en `chain` ya significa "las N semillas con más referencias" (unidad escopada,
  #309). `--min-scent` sin `--materialize` y `--materialize` con `--direction forward` → exit 1.
- **D6 — Presupuesto y fallos como el resto de `chain`.** Un request por lote de 100 ids, contado
  contra el mismo `--budget` que el forward y refs→DOI. Al agotarse, para limpio: lo no pedido sigue
  registrado, `budget_stopped=true` y un warning dice cómo completar. Un fallo de red durante
  `--materialize` no tira lo forrajeado (mismo criterio que N1 de refs→DOI). `chain --preview
  --materialize` suma `materialize_estimate` y `materialize_calls`.
- **D7 — El backward dice qué quedó y cómo seguir.** `chain` suma siempre `registered_refs` (nuevas
  en esta corrida), `registered_refs_total` y `materialized`; en backward/both con referencias
  registradas suma `next_commands` (`b2g read refs --top 20` y `b2g chain --direction backward
  --materialize --min-scent 2`, con el `--scope` de la corrida) y el modo humano los imprime.
  `read refs` devuelve `fix_command` con el `--min-scent` que trae al menos las listadas.

## Alternativas descartadas

- **Materializar por defecto en el backward.** Cambia el comportamiento de #54 y multiplica el corpus
  con referencias citadas una sola vez. Queda opt-in y acotado.
- **Cachear título/año resueltos en una tabla lateral** para que `--no-network` los muestre después.
  Haría escribir a una lectura y suma una tabla al schema; lo local (DOI) alcanza para identificar, y
  `chain --materialize` es el camino para tener la metadata completa en la biblioteca.
- **Un endpoint liviano (`select=id,title,year,doi`) solo para OpenAlex.** `fetch_works_by_ids` ya
  existe en OpenAlex y S2 y resuelve la misma pregunta; el costo extra de payload en N≤100 por
  request no lo justifica.

## Consecuencias

- La base intelectual se lee sin scripts: `b2g read refs --top 30` reemplaza `refs.py` y
  `refs_backward.py`; `chain --direction backward --materialize --min-scent 2 --scope accepted`
  reemplaza el conteo a mano + reseed.
- Los conteos de `read refs` (consolidados por DOI) y el scent de `chain` (por id de motor) pueden
  diferir en referencias duplicadas del motor; `fix_command` usa el umbral de la lista.
- Si el motor devuelve un work fusionado con otro id, la referencia pedida queda registrada (no se
  descarta) aunque su trabajo ya entró al corpus; `materialize.not_found` lo cuenta.
- `fetch_works_by_ids` de OpenAlex y S2 ganan el kwarg `source_kind` (aditivo; el default conserva
  `fetched_by_id`). El Protocol del backend gana `discard_referenced_refs`.
