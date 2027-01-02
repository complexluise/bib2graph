# 0063 — Pulido del CLI: envelope ante errores inesperados, exports por carril y UTF-8 en la ingesta

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2026-12-31
- **Decidido por:** IA (síntesis sobre #433 y la lista T2 del inventario de investigaciones); valida el PO.
- **Milestone:** 0.18.0.
- **Precisa:** [0021](0021-cli-agente-native-contrato.md) (envelope y exit codes, enmienda #283),
  [0045](0045-cerrar-tres-grietas-agent-native.md) (`b2g schema`), [0050](0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D4
  (export del corpus), [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) (carriles),
  [0016](0016-maquina-estados-lazo.md) (transiciones) y [0031](0031-preprocesamiento-automatico-en-ingesta.md)
  (normalización en la ingesta).
- **Origen:** [#433](https://github.com/complexluise/bib2graph/issues/433) (E2E de 0.17.0) y el
  inventario de investigaciones pasadas (hallazgos G1-3, G2-12, G2-23, G3-5, G3-7, G3-9, G3-18, G3-21).

## Contexto

La E2E de 0.17.0 y el inventario de 15 investigaciones reales dejaron fricciones chicas que tocan
contratos públicos: un agente que parsea el envelope se queda sin JSON ante un bug; `b2g schema` no dice
que los errores de parseo de Click salen con exit 2; exportar otro carril pisa `corpus.bib`;
`status.transitions_available` nombra verbos que no existen (`reseed`, `filter`, `inspect`, `monitor`);
el manifest del snapshot sella `chaining: null` aunque se haya encadenado; y en Windows un `.bib` o un
CSV de curación en cp1252 (o un abstract con mojibake cp1252) revienta la lectura.

## Decisión

- **D1 — Envelope siempre.** Una excepción no prevista que llega a `main()` sale, con `--json`, como
  envelope `ok:false` con `error.code="INTERNAL_ERROR"` y exit 1; el traceback va a stderr en ambos
  modos. Los `handle_errors` por comando no cambian (un bug sigue sin disfrazarse de "dependencia", R5).
  Un `BrokenPipeError` (el lector cerró el stdout) ya no se reporta como `STORE_ERROR`: sale con exit 1,
  sin volver a escribir en el pipe y sin traceback.
- **D2 — `b2g schema` documenta las excepciones del mapa código↔exit.** La entrada del exit 1 suma
  `also_exit_codes: [2]` (errores de parseo de Click con `USAGE_ERROR`, enmienda #283) y
  `also_error_codes: ["INTERNAL_ERROR"]`. Aditivo; se mantiene el exit 2 de Click para no romper a quien
  ya lo consume. Un agente rutea por `error.code`.
- **D3 — Export del corpus con nombre por carril.** `openalex` conserva `corpus.arrow`/`corpus.bib`;
  otro carril escribe `corpus.<carril>.<ext>` (`corpus.doaj.bib`). `--out-dir` relativo se devuelve
  absoluto (también en `snapshot create`).
- **D4 — `transitions_available` solo nombra verbos reales** (`cycle.CLI_VERBS`): re-sembrar = `seed`,
  curar = `curate`, leer = `read`; `monitor` se cubre con `chain`. Las acciones internas del FSM
  (`apply_transition("reseed"|"filter"|"monitor")`) no cambian. Cambio de valores: quien buscaba
  `"reseed"` ahora encuentra `"seed"`.
- **D5 — `status` no sugiere leer redes que no hay.** En `BUILT` sin redes en `networks/` (p. ej. tras
  `snapshot restore`) `next_best_action = "build"` con un `warning`. El texto humano muestra la versión
  del store.
- **D6 — `build` sin papers distingue los dos casos** y suma `data.fix_command`: carril vacío → sembrar
  (`b2g seed --equation '<ecuación>'`); scope que filtró todo → otro scope (`--scope active` para
  `accepted`/`seeds`, `--scope all` si todo está rechazado).
- **D7 — `seed --from-bib --resolve` nombra lo que no resolvió:** `data.resolve.unresolved` (total) y
  `unresolved_dois` (hasta 50, canónicos) más un `warning`.
- **D8 — El manifest del snapshot deriva `chaining`** de la procedencia (eventos `chaining_forward`/
  `chaining_backward`, refs backward observadas, `chaining_hop` máximo); `max_candidates` no es
  recuperable y queda `null`. Las `equations` ya salían de la tabla lateral (QA 0.14.0); se agrega test.
- **D9 — UTF-8 en la ingesta.** `normalize_row` repara a UTF-8 válido los textos libres (control C1 →
  carácter cp1252, sustituto suelto → byte cp1252 o U+FFFD; idempotente, búsqueda por regex para no
  pesar en corpus grandes). `.bib` y CSV de `curate apply` que no son UTF-8 se leen como cp1252 con un
  `warning`. `curate apply` resuelve la columna `id` como `curate accept` (id, DOI en cualquier forma o
  `source_id`), cerrando la normalización de DOI en toda ingesta (G1-3).

## Alternativas descartadas

- **Exit 1 para los errores de parseo de Click.** Más coherente con el nombre, pero rompe a quien ya
  consume el exit 2 (enmienda #283 y tests); documentarlo en `schema` alcanza.
- **Capturar toda excepción en `handle_errors`.** Cambiaba el contrato Python de las funciones decoradas
  (R5 pide que un bug se propague); el borde correcto es `main()`.
- **Nombrar todos los exports con el carril (incluido `openalex`).** Rompía el nombre histórico que
  consumen scripts y la skill.
- **Persistir `ChainingParams` en el store.** Pide una tabla o clave nueva y tocar `chain`; la
  procedencia ya tiene la información que importa.

## Consecuencias

- Envelope `schema="1"` intacto; todos los campos nuevos son aditivos. Cambian valores visibles:
  `transitions_available` (D4), nombre del export de carriles no-OpenAlex (D3), mensajes de `build`/
  `export` (ahora en español y sin backticks RST).
- La reparación de textos puede cambiar el `corpus_hash` de filas que tenían mojibake (una sola vez:
  es idempotente).
- El costo de `seed` sobre stores grandes (G3-4) queda medido por un benchmark `slow` y fuera de este
  ADR: cada `seed` reescribe el carril entero (`persist_replace`), y el arreglo (append incremental)
  toca el merge del backend y el dedup, que están en otra tarea.
