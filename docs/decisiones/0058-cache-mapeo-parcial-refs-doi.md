# 0058 — Caché del mapeo parcial ref→DOI en una tabla lateral del store

- **Estado:** Propuesta
- **Fecha:** 2026-12-31
- **Decidido por:** el **PO** pidió en [#396](https://github.com/complexluise/bib2graph/issues/396)
  persistir el mapeo parcial ref→DOI ("tabla o caché, cambio de esquema"). La forma (tabla lateral
  derivada, sin subir `schema_version`, poda a filas incompletas) es **síntesis de la IA**; va en
  `registro-ia.md` (0058.x) para que el PO la valide.
- **Milestone:** 0.17.0 (tanda «Rendimiento honesto»). Aditivo: envelope `schema="1"`, exit codes y
  FSM intactos.
- **Enmienda a:** [0038](0038-destino-verbos-huerfanos-0037.md) (enmienda N2 y nota F1: la pasada
  refs→DOI solo persistía filas completas; "un paper con más refs que las que cubre el budget no se
  completa").
- **Relacionada con:** [0055](0055-equivalencias-papers-sin-doi-entre-carriles.md) (precedente de
  tabla lateral derivada sin bump de `schema_version`), [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md)
  (tablas hermanas por carril), [0017](0017-reproducibilidad-historia-snapshot.md) (qué viaja en el
  snapshot).

## Contexto

La pasada refs→DOI de `chain` es incremental (ADR 0038 N2): una fila con `references_doi` no nulo ya
está procesada, y esa columna **es** el mapeo persistido. Pero `references_doi` está alineada a
`references_id`, así que solo se puede escribir cuando **todas** las refs de la fila se intentaron.
Con `--budget` chico, un paper con más refs que las cubribles en una corrida (p. ej. 250 refs con
`--budget 1` = 100 refs por corrida) nunca se completa: cada corrida vuelve a pedir sus primeras 100
y tira el resultado. `refs_pending` no baja nunca.

## Decisión

### D1 — Tabla lateral `ref_doi_cache` por carril

```
ref_doi_cache(provider VARCHAR NOT NULL, ref_id VARCHAR NOT NULL, doi VARCHAR,
              PRIMARY KEY (provider, ref_id))
```

- `doi` nulo = ref intentada sin DOI en el proveedor (misma semántica que un `null` interno de
  `references_doi`).
- Se crea con `CREATE TABLE IF NOT EXISTS` al abrir el store, como las demás hermanas. **No sube
  `schema_version`** (sigue `"4"`): es derivada, un store sin ella es válido, y una bib2graph anterior
  la ignora.
- **No viaja en el snapshot ni entra en el `corpus_hash`.** Perderla (o restaurar un snapshot) solo
  cuesta volver a pedir esas refs.
- `DuckDBBackend.load_ref_doi_cache()` / `replace_ref_doi_cache(mapping)` leen y reemplazan el carril
  (reemplazo en una transacción).

### D2 — Qué guarda: solo lo de filas incompletas

- La pasada suma el caché al mapeo conocido (solo refs presentes en el carril) y no vuelve a pedir
  esas refs.
- Al terminar, el caché queda **exactamente** con el mapeo de las refs de filas que siguen
  incompletas. Lo de las filas completas ya vive en `references_doi` y se poda, así que el caché está
  acotado por el trabajo pendiente y se vacía solo cuando `refs_pending` llega a 0.
- `enrichment.refs_reused` cuenta también lo que vino del caché.

### D3 — Quién lo escribe

- `chain` lo carga antes de la pasada y lo persiste junto con el carril (tras `persist_replace`),
  solo si cambió. El `OpenAlexEnricher` no toca el store: recibe el dict y lo deja actualizado en el
  lugar (`enrich_corpus(..., ref_doi_cache=...)`).
- Si la pasada falla por red (degradación N1 de 0038), el caché **no** se toca.

## Alternativas descartadas

- **Lista parcial en `references_doi` con un centinela** para "no intentada": rompe el contrato de
  la columna (alineada y completa) que leen `build` y el export Arrow.
- **Reusar `store_meta` o `enricher_log` con un JSON**: `enricher_log` viaja al manifest y al
  snapshot; `store_meta` es metadatos del store, no datos por ref.
- **Subir `schema_version` a `"5"`**: forzaría una migración (y BREAKING para stores) por una tabla
  que no tiene datos que migrar.

## Consecuencias

- Corridas sucesivas con `--budget` chico siempre avanzan: `refs_pending` baja en cada corrida y
  ninguna ref se pide dos veces mientras el caché exista.
- Una tabla más en el `.duckdb`, pequeña y autolimpiante.
- Si en el futuro otra pasada necesita un mapeo parcial, puede seguir el mismo patrón por carril.

## DoD

- `tests/unit/test_chain_atomico_incremental.py`: un paper de 250 refs con `--budget 1` llega a
  `refs_pending = 0` en 3 corridas sin repetir refs y deja el caché vacío; un fallo de red no toca el
  caché; el caché es por carril y guarda `null`; el reintento tras un corte de budget solo pide lo
  que faltaba.
