# 0076 — `chain` y `hydrate` que avanzan con `--budget`, ORCID partido, institución verificada y avisos de siembra

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2027-01-01
- **Decidido por:** IA (coder), a partir de las simulaciones pre-release de 0.18; pendiente de
  validación del PO.
- **Milestone:** 0.18.0.
- **Precisa:** [0068](0068-sembrar-desde-listas-autores-institucion-e-hidratar.md) (listas, autores,
  institución, `hydrate`), [0067](0067-calibrar-antes-de-sembrar.md) D1 (ventanas del preview),
  [0037](0037-superficie-cli-10-verbos-ciclo.md) §(e) (`fix_command` del diagnóstico de redes) y el
  `--budget` de `chain` (#309, #432).
- **Sigue la línea de:** [0071](0071-ingesta-incremental-de-seed.md) (trabajo incremental: cada
  corrida avanza sobre lo que falta).

## Contexto

Las simulaciones pre-release de 0.18 (corridas reales de punta a punta) dejaron hallazgos en siembra,
forrajeo e hidratación:

- **`chain --budget` no avanzaba.** Con 2000 semillas y `--budget 25`, la segunda corrida gastaba las
  25 llamadas en las mismas primeras semillas: 0 candidatos nuevos, y el aviso decía "corré de nuevo".
  La barra de progreso mostraba "0/1 lote" durante minutos.
- **`hydrate` no tenía tope ni estimación.** Sobre un store migrado de 16 k papers pedía todo sin
  decir cuánto iba a costar.
- **Un `.bib` nunca llegaba a la red de coautoría.** El grupo `authors` de `hydrate` se decidía por
  `authors_raw`, que el `.bib` ya trae: `authors_id` quedaba vacío. Y el diagnóstico sugería
  `b2g seed --resolve`, que solo existe con `--from-bib` (en un workspace vacío, además, no tenía
  sentido).
- **ORCID partido.** OpenAlex a veces tiene a una persona en varios perfiles con el mismo ORCID;
  `authors_by_orcid` se quedaba con el último (en la prueba, el de 14 obras en vez del de 230).
- **Siembra anclada.** Un ROR inexistente daba universo 0 sin explicación; el preview de
  `--authors`/`--institution` explicaba "los términos van en AND" (no hay términos) y mostraba
  ventanas "desde 2017/2022" con `--max-year 2012`; `--institution` con `--equation` solo decía
  "mutuamente excluyentes".
- **Sin `OPENALEX_API_KEY`** no había aviso: se corría en modo anónimo (cuota baja, paginación
  básica que trunca) sin enterarse.
- **Previews confusos:** `hydrate --preview` mostraba "faltaban 4 ahora 4"; `--from-list` decía
  "10 resueltas" y sembraba 9 (una línea repetida) sin decirlo.

## Decisión

- **D1 — El forward de `chain` se reanuda.** El `Forager` pide citantes lote a lote
  (`FORWARD_CHUNK` = 50 semillas, el mismo corte que ya usaba el source) y registra qué semillas
  quedaron **completas**: las de un lote cuya paginación terminó y, en un lote cortado por el tope,
  las que ya juntaron `--max-citing` citantes. Para distinguir "cortado" de "justo llegó al tope al
  terminar", el source marca `CallBudget.stopped` cuando deja páginas sin pedir.
  Si la pasada queda cortada, `chain` guarda el cursor en `store_meta["forward_resume:<carril>"]`
  (`{params: {max_citing, since}, done: [source_id…]}`); la próxima corrida con los mismos
  parámetros **saltea** esas semillas y lo avisa. Cuando todas las semillas del carril quedan hechas,
  el cursor se limpia y la siguiente pasada empieza de cero (refresca citantes). Una pasada acotada
  (`--ids`/`--top`/`--scope`) suma al cursor existente sin borrarlo. **`--restart`** lo descarta.
  `RankedCandidates` suma `forward_done_ids`, `forward_pending_ids` y `forward_skipped`; `chain`
  suma `data.forward_resume = {skipped, done, pending}` en forward/both.
- **D2 — Progreso por semilla.** La barra del forward cuenta semillas (`total` = semillas a pedir,
  avanza por lote), no "1 lote".
- **D3 — `hydrate --budget N` y estimación.** `hydrate` estima las requests (lotes de 100 por
  `source_id` y por DOI) y lo dice **antes** de tocar la red (stderr) y en `--preview`. Con
  `--budget N` pide solo lo que entra en N requests; el resto queda diferido. Mientras algo quede
  diferido, los ids ya intentados se guardan en `store_meta["hydrate_attempted:<carril>"]` y la
  corrida siguiente los deja **al final** (lo que OpenAlex no tiene no bloquea el avance). `data`
  suma `requests_estimated`, `requests_planned`, `budget`, `deferred` y `budget_stopped`.
- **D4 — El grupo `authors` de `hydrate` se decide por `authors_id`.** Un paper con nombres pero sin
  ids (típico de un `.bib`) recibe el grupo entero de OpenAlex (`authors_raw`, `authors_id`,
  `authors_affiliations` alineados). Es la única excepción a "no pisar": los nombres del `.bib` se
  reemplazan por los del proveedor para no mezclar dos fuentes en la misma fila. Con esto
  `seed --from-bib --resolve` y `hydrate` dejan la coautoría lista.
- **D5 — `fix_command` accionable.** El diagnóstico de redes vacías (`status`/`build`/`read top`)
  sugiere `b2g hydrate --missing <campo>` (references, authors, institutions, keywords) cuando
  faltan datos que OpenAlex puede traer, nada si todos los papers ya tienen el campo, y
  `b2g seed --equation '<ecuación>' --preview` con el carril vacío. La `readiness` de `chain` sin
  `source_id` sugiere `b2g hydrate`.
- **D6 — ORCID partido.** `authors_by_orcid(orcids) -> {orcid: [A…, …]}` devuelve **todos** los
  perfiles, del de más obras al de menos. `seed --authors` siembra todos, lista
  `authors.split_profiles = [{line, name, orcid, ids}]` y avisa para que el usuario deje solo el
  correcto si alguno no es de esa persona.
- **D7 — Siembra anclada.** `--institution` verifica los ROR/`I…` contra `/institutions` (una
  request por lote de 100; `--offline` no verifica) y falla con exit 2 nombrando los que OpenAlex no
  conoce. El preview anclado no explica la semántica AND, y las ventanas del preview se limitan a
  las que informan dentro de `--min-year`/`--max-year`. `--authors`/`--institution` con
  `--equation`/`--spec` explica cómo escribir el filtro nativo combinado.
- **D8 — Aviso de una vez sin API key.** Al abrir la primera conexión sin `OPENALEX_API_KEY`, la
  source registra un aviso en `service.notices`; el CLI lo publica **una vez por invocación**: en
  `warnings` del envelope (`--json`) o por stderr. Nunca incluye el valor de una key.
- **D9 — Previews claros.** `hydrate --preview` muestra solo lo que falta (sin columna "ahora") y las
  requests estimadas; la corrida real muestra "antes → después". `--from-list` marca
  `duplicate_of_line` en las líneas que resuelven al mismo trabajo, suma `list.distinct` y avisa.

## Consecuencias

- `chain --budget N` repetido recorre todo el carril en `ceil(semillas/ritmo)` corridas sin repetir
  trabajo. El cursor es estado nuevo en `store_meta` (no viaja en el snapshot, que no lo necesita:
  restaurar y correr `chain` sin cursor solo repite trabajo).
- `authors_by_orcid` cambia de forma (`str` → `list[str]`): contrato de §Source de `docs/API.md`.
- Un `.bib` hidratado pierde la grafía local de los autores en favor de la de OpenAlex.
- La verificación de `--institution` cuesta una request.
- Los tests desactivan el aviso de API key con un fixture autouse (`tests/conftest.py`) porque la
  suite corre sin key y compara `warnings` exactos; los tests del aviso lo reactivan.

## Verificación

- `tests/unit/test_chain_reanudacion_0076.py`: tres corridas con `--budget 1` piden W1, W2, W3 (sin
  repetir); al completar, el cursor se limpia; `--restart` y otro `--max-citing` empiezan de cero; un
  lote cortado a mitad queda pendiente salvo las semillas que llegaron al tope; 120 semillas → 3
  pedidos (50/50/20) con barra de 120.
- `tests/unit/test_sim018_seed_fuentes_0076.py`: `hydrate` llena `authors_id` de un paper con solo
  nombres; `fix_command` de coautoría = `hydrate --missing authors`; estimación y `--budget` de
  `hydrate` (la segunda corrida empieza por lo no intentado); ORCID con dos perfiles; ROR
  inexistente; ventanas en rango; preview anclado sin AND; duplicados de la lista; workspace vacío;
  aviso único sin key y ausente con key.
