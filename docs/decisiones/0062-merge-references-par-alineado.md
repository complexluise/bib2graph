# 0062 — El merge trata `references_id`/`references_doi` como par alineado

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2026-12-31
- **Decidido por:** IA (coder), a partir del DoD de #431; pendiente de validación del PO.
- **Milestone:** 0.18.0.
- **Precisa:** [0013](0013-identidad-hash-merge-corpus.md) (D3, merge por campo) y
  [0059](0059-snapshot-de-workspace-estado-y-fusion-v4.md) (D3, fusión de grupos en la migración v4).
  Complementa [0058](0058-cache-mapeo-parcial-refs-doi.md).
- **Origen:** [#431](https://github.com/complexluise/bib2graph/issues/431).

## Contexto

`references_doi` está alineado posición a posición con `references_id`: `references_doi[i]` es el
DOI de `references_id[i]` y un `None` significa "ref ya intentada, sin DOI en el proveedor". La
pasada refs→DOI usa esa alineación como mapeo persistido (una fila con `references_doi` del mismo
largo que `references_id` ya está resuelta).

La regla D3 de ADR 0013 ("columnas de lista = unión deduplicada") se aplicaba a **cada** lista por
separado: `list_sort(list_distinct(...))` en `DuckDBBackend` y `_merge_list_field` en
`InMemoryBackend`. Sobre `references_doi` eso ordena los DOIs y descarta los `None`, así que tras
cualquier merge que toque una fila ya enriquecida (p. ej. el forward que actualiza `cited_by_id` de
las semillas) la lista queda de otro largo u orden. La pasada refs→DOI la considera sin resolver y
vuelve a pedirla (en la prueba de 0.17.1: 4946 refs, unos 50 requests). Si el largo coincide por
casualidad, el mapeo queda mal emparejado en silencio.

## Decisión

- **D1 — `references_id` sigue siendo la unión ordenada y sin nulos** (D3 sin cambios).
- **D2 — `references_doi` se reproyecta sobre esa unión.** Se arma el mapeo `ref_id → doi` de cada
  fila fusionada **que tenga un par válido** (las dos listas presentes y del mismo largo) y se
  devuelve `[mapeo[rid] for rid in references_id_fusionado]`. Un DOI no nulo le gana a un `None`;
  entre dos DOIs distintos gana la fila posterior (la entrante, como los escalares de D3).
- **D3 — Sin mapeo completo, `references_doi = NULL`.** Si alguna ref de la unión no aparece en
  ningún mapeo (el merge sumó refs nuevas a una fila resuelta, o un lado traía un par desalineado
  legado), la fila queda **pendiente** en vez de marcar esas refs como "sin DOI". La pasada refs→DOI
  reusa lo ya conocido del resto del corpus y del caché (ADR 0058) y pide solo lo que falta. Si
  ningún lado trae `references_doi`, el resultado sigue siendo `NULL`.
- **D4 — Misma función en los dos backends.** `backends.memory._aligned_refs_doi` es la única
  implementación: `InMemoryBackend._merge_rows` la llama directo, `DuckDBBackend` la registra como
  UDF `_merge_refs_doi_udf` (como `_merge_provenance_udf`) y le pasa la unión de `references_id`
  calculada por el mismo SQL de D3, y la fusión de grupos de la migración v4 (ADR 0059 D3) también
  la usa. Los tests de contrato de backends (`tests/unit/test_backends.py`) cubren la paridad.

## Consecuencias

- Un forward (o cualquier merge) ya no fuerza a repedir las refs resueltas de filas existentes
  (`refs_requested == 0` para ellas).
- Cambia el contenido visible de `references_doi` tras un merge: antes era la lista ordenada de DOIs
  sin `None`; ahora es la lista alineada a `references_id` con `None` donde no hay DOI, o `NULL` si
  la fila quedó pendiente. Los consumidores que leían `references_doi` como conjunto no cambian
  (mismos DOIs no nulos); los que dependían de la alineación ahora la tienen garantizada.
- Stores con filas ya desalineadas por versiones anteriores no se migran: la próxima pasada
  refs→DOI las reprocesa (como hasta ahora) y desde ahí el merge las conserva.
- Costo: una UDF Python por fila en conflicto dentro del upsert de DuckDB, igual que la de
  `provenance`; las filas nuevas no la invocan.
