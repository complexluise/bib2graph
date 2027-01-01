# 0059 — Snapshot de todo el workspace, estado del lazo al restaurar y fusión determinista en la migración v4

- **Estado:** Propuesta
- **Fecha:** 2026-12-31
- **Decidido por:** IA (coder), a partir de los hallazgos de la e2e de 0.16.0; pendiente de
  validación del PO.
- **Milestone:** 0.17.0.
- **Enmienda a:** [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) D2.3 (un snapshot
  fotografiaba un solo carril) y [0054](0054-normalizador-unico-doi-migracion-v4.md) D2 (regla de
  fusión de colisiones); precisa [0038](0038-destino-verbos-huerfanos-0037.md) (`snapshot restore` →
  `FILTERED`) y [0029](0029-workspace-por-investigacion.md) (`workspace.json.schema_version`).
- **Origen:** [#393](https://github.com/complexluise/bib2graph/issues/393),
  [#394](https://github.com/complexluise/bib2graph/issues/394) y
  [#383](https://github.com/complexluise/bib2graph/issues/383).

## Contexto

- **#393.** ADR 0053 D2.3 decidió que un snapshot fotografía **un** carril (default
  `workspace.json.source`). En un workspace con OpenAlex (53) y DOAJ (30), `snapshot create` y
  `snapshot restore` llevaban solo los 53 de OpenAlex sin avisar. El snapshot es el respaldo que la
  documentación recomienda antes de actualizar (ADR 0017): un respaldo que deja afuera carriles sin
  decirlo no sirve como respaldo. `restore` además rechazaba un parquet con más de un proveedor.
- **#394.** `snapshot restore` transiciona siempre con `filter` → `FILTERED`. En un workspace recién
  creado (sin estado) eso inventa un estado: un snapshot tomado en `SEEDED` vuelve como `FILTERED`, y
  `status` sugiere `build` aunque nadie filtró. El snapshot no guardaba el estado del lazo, así que
  `restore` no tenía de dónde sacarlo. Además, tras migrar el store a v4, `workspace.json` sigue con
  `"schema_version": "1"` y parece que la migración no ocurrió: ese campo versiona el formato del
  manifest del workspace, no el store, pero nada lo decía y ningún comando mostraba la versión del
  store.
- **#383.** La migración v3→v4 (ADR 0054) fusiona las filas de un carril que caen en el mismo DOI
  con `_merge_rows` en orden de `_seq`. Esa regla resuelve cada campo por separado: los escalares
  toman el de la fila más nueva, el `curation_status` toma el de la decisión humana más reciente.
  La fila resultante puede quedar con el título de una fila y el estado de otra, y la `provenance`
  queda concatenada (eventos de la primera fila, después los de la segunda), no en orden
  cronológico.

## Decisión

### D1 — El snapshot es del workspace; `--source` lo acota a un carril

- **`snapshot create` sin `--source`** fotografía **todos** los carriles: el parquet lleva cada fila
  con su `provider` y la identidad es `(id, provider)`, la misma PK del store.
  `manifest.equations`/`filters`/`enrichers` unen los de todos los carriles (cada `EquationRef` trae su
  `engine`).
- **`snapshot create --source <p>`** fotografía solo ese carril, como antes. El flag pasa de "elegir
  el carril" a "acotar".
- **`corpus_hash`** ordena por `(id, provider)` en vez de `id`, para que un parquet de varios carriles
  (que repite `id`) dé un hash que no depende del orden de filas. En un carril el orden es el mismo:
  **ningún hash existente cambia**.
- **`snapshot restore`** restaura cada fila en el carril que declara; cada carril se mergea, deduplica
  y persiste por separado, con sus `external_ids`. Un proveedor desconocido sigue siendo `DataError`
  exit 2, sin escribir.
- **Envelope (aditivo, `schema="1"` intacto):** `snapshot create` y `snapshot restore` suman
  `data.providers = {<carril>: <papers>}`. `data.provider` aparece solo cuando hay un carril único
  (`--source` en `create`, parquet de un carril en `restore`).
- **Compatibilidad:** un snapshot viejo (de un carril, o sin columna `provider`) se restaura igual que
  antes. Un bib2graph anterior no puede restaurar un snapshot nuevo de varios carriles (da el
  `DataError` de "más de un proveedor"); con `--source` se sigue produciendo uno que sí puede.

### D2 — El snapshot sella el estado del lazo; `workspace.json` no versiona el store

- **`Manifest` suma `loop_state: str | None` y `loop_round: int | None`** (aditivos, default `None`).
  `snapshot create` los llena con el estado y la ronda del workspace (`loop_state_log` es por
  workspace, no por carril).
- **`snapshot restore` en un store sin estado** (workspace nuevo) retoma el estado y la ronda sellados.
- **En los demás casos transiciona a `FILTERED`, como antes:** un snapshot sin estado sellado (anterior
  a este ADR, o un parquet externo sin `manifest.json`) o un store que ya tiene estado. Restaurar sobre
  una investigación en curso es una ingesta de papers ya curados: el estado de la investigación
  destino manda, no el de la foto.
- **`workspace.json.schema_version` versiona el formato del manifest del workspace** y se queda en
  `"1"`: migrar el store no lo toca. La versión del store vive en `store_meta` del `library.duckdb`;
  `b2g status` la informa como `data.store_schema_version` (aditivo). Queda dicho en el docstring de
  `WorkspaceManifest` y en API.md.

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

- `b2g snapshot create` sin flags es ahora un respaldo completo del workspace.
- Los scripts que leían `data.provider` de `snapshot create` sin `--source` tienen que leer
  `data.providers` (o pasar `--source`).
- Restaurar un snapshot en un workspace nuevo reproduce el punto del lazo donde estaba la
  investigación (p. ej. `BUILT` ronda 2), no un `FILTERED` inventado.
- Un store que ya migró a v4 en 0.16.0 no se re-migra: la regla D3 aplica a los stores que migran
  desde ahora.

## Alternativas descartadas

- **Snapshot por carril con aviso** (la otra opción de #393): obliga a correr `snapshot create` una
  vez por carril y a restaurar N parquets para recuperar un workspace. El store ya guarda todos los
  carriles en una tabla con PK `(id, provider)`; el snapshot puede hacer lo mismo.
- **Subir `workspace.json.schema_version` con cada migración del store** (#394): acopla dos versiones
  independientes (el `Workspace` no importa `duckdb`, ADR 0029) y obliga a reescribir
  `workspace.json` desde el backend.
- **Restaurar siempre en `SEEDED`**: pierde el punto del lazo cuando el snapshot sí lo conoce.
- **Seguir resolviendo campo por campo y solo ordenar la provenance** (#383). Deja el problema
  principal (título de una fila, estado de otra).
