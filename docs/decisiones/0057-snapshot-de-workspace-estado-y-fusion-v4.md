# 0057 — Fusión determinista en la migración v4

- **Estado:** Propuesta
- **Fecha:** 2026-12-31
- **Decidido por:** IA (coder), a partir de los hallazgos de la e2e de 0.16.0; pendiente de
  validación del PO.
- **Milestone:** 0.17.0.
- **Enmienda a:** [0054](0054-normalizador-unico-doi-migracion-v4.md) D2 (regla de fusión de
  colisiones).
- **Origen:** [#383](https://github.com/complexluise/bib2graph/issues/383).

## Contexto

- **#383.** La migración v3→v4 (ADR 0054) fusiona las filas de un carril que caen en el mismo DOI
  con `_merge_rows` en orden de `_seq`. Esa regla resuelve cada campo por separado: los escalares
  toman el de la fila más nueva, el `curation_status` toma el de la decisión humana más reciente.
  La fila resultante puede quedar con el título de una fila y el estado de otra, y la `provenance`
  queda concatenada (eventos de la primera fila, después los de la segunda), no en orden
  cronológico.

## Decisión

### D3 — Fusión de colisiones en la migración v4 con fila ancla

`_merge_collision_group` reemplaza a `_merge_rows` en las colisiones del paso v3→v4:

- **Ancla** = la fila cuya curación gana: la decisión humana más reciente por `decided_at` (una fila
  con decisión humana le gana a una sin ella); empate → `accepted > rejected > candidate`; empate →
  menor `_seq`. Es el mismo orden que la sincronización entre carriles (ADR 0053 D2.2), así que el
  `curation_status` resultante no cambia respecto de 0.16.0.
- **Escalares y `curation_status`** salen del ancla. Un nulo del ancla se completa con el primer
  valor no nulo de las otras filas, en orden de `_seq`.
- **Listas:** unión ordenada. **`is_seed`:** OR (ADR 0054). **`_seq`:** el menor.
- **`provenance`:** unión de eventos únicos, ordenada de forma estable por instante (`decided_at` o,
  si falta, `fetched_at`). Los eventos sin instante van primero, en su orden de aparición.

El paso v2→v3 sigue con `_merge_rows` (ADR 0053): este ADR no lo toca.

## Consecuencias

- Un store que ya migró a v4 en 0.16.0 no se re-migra: la regla aplica a los stores que migran
  desde ahora.

## Alternativas descartadas

- **Seguir resolviendo campo por campo y solo ordenar la provenance.** Deja el problema principal
  (título de una fila, estado de otra).
