# 0054 — Un solo normalizador de DOI y migración del store v3→v4

- **Estado:** Aceptada
- **Fecha:** 2026-12-30
- **Decidido por:** el **PO** decidió unificar los normalizadores de DOI con migración en 0.16.0
  ([#353](https://github.com/complexluise/bib2graph/issues/353)). La regla exacta, el lugar de la
  función, la validación `10.…/…`, la política de colisiones y el reporte de conflictos son
  **síntesis de la IA (architect)** contra `dev` (base `06fff3b`); van en `registro-ia.md` (0054.x)
  para que el PO los valide.
- **Milestone:** 0.16.0 (sin release; ya trae las migraciones v1→v2 y v2→v3 de ADR 0053).
- **Enmienda a:** [0036](0036-identidad-source-id-agnostica-doi-ancla.md) D1' (el `valor` de la rama
  `doi` pasa a ser el DOI canónico de este ADR) y, por la migración, a
  [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) D2.4/D3 (la cadena suma un paso).
- **Relacionada con:** [0013](0013-identidad-hash-merge-corpus.md) D2/D3 (`corpus_hash`, merge),
  [0035](0035-ingesta-multipuerta-resolucion-doi.md) (`--resolve`),
  [0049](0049-fricciones-agente-native-287.md) (resolución id/doi/source_id en `curate`/`read show`),
  [0055](0055-equivalencias-papers-sin-doi-entre-carriles.md) (va después de este ADR).

## Contexto

Hay **cuatro** reglas para normalizar un DOI y no coinciden:

| Lugar | Regla |
|---|---|
| `sources/openalex.py:265` `_normalize_doi` (la usan OpenAlex, S2 y DOAJ) | `strip` + minúsculas; quita `https?://doi.org/`, `https?://dx.doi.org/`, `doi.org/`, `dx.doi.org/`, `doi:` |
| `service/resolve.py:37` `_normalize_doi` | solo `https?://doi.org/` (sensible a mayúsculas en el prefijo), luego minúsculas |
| `sources/bibtex.py:111` (inline) | `strip`; solo `https?://doi.org/`; minúsculas |
| `corpus.py:210` rama `doi` de `_compute_id` | minúsculas; solo `https?://doi.org/` |

Como `_compute_id` hashea su propia versión del DOI, un `.bib` con `doi = {doi:10.1/x}` o
`{https://dx.doi.org/10.1/x}` produce un `doi:` **distinto** del que produce DOAJ u OpenAlex para el
mismo DOI. Con carriles (ADR 0053 D2.2) la curación viaja entre carriles **por `id`**, así que esa
diferencia corta la curación justo en el caso que D1' prometía resolver ("un paper con DOI tiene el
mismo `id` venga de donde venga"). Además, ninguna regla valida que el valor sea un DOI: un `.bib`
con `doi = {n/a}` en varias entradas les da a todas el mismo `doi:` y el upsert D3 las **fusiona**.

La enmienda del Corte 5 de 0053 (punto 9) dejó esto como seguimiento: unificar en `_compute_id`
cambia ids `doi:` existentes, así que necesita migración.

**Esquema actual del store:** `store_meta.schema_version = "3"` (`backends/duckdb.py:111`) y
`SCHEMA_VERSION = "3"` (`schemas.py:29`). `_setup()` llama a `_migrate(version)` para `"1"`/`"2"`,
que encadena v1→v2→v3 en **una** transacción y sella `"3"` al final (`duckdb.py:671-707`). El último
release publicado (0.15.1) escribe stores v1, así que 0.16.0 ya migra v1→v2→v3 al abrir.

## Decisión

### D1 — Una función: `bib2graph.constants.normalize_doi`

```python
_DOI_PREFIXES = (
    "https://doi.org/", "http://doi.org/",
    "https://dx.doi.org/", "http://dx.doi.org/",
    "https://www.doi.org/", "http://www.doi.org/",
    "doi.org/", "dx.doi.org/", "doi:",
)

def normalize_doi(raw: str | None) -> str | None:
    """DOI canónico: minúsculas, sin prefijo, o None si no es un DOI."""
    if not raw:
        return None
    s = raw.strip().lower()
    stripped = True
    while stripped:                      # "doi:https://doi.org/10.1/x" → "10.1/x"
        stripped = False
        for p in _DOI_PREFIXES:
            if s.startswith(p):
                s = s[len(p):].strip()
                stripped = True
                break
    if not s.startswith("10.") or "/" not in s:
        return None                      # "n/a", "-", "10.1234" → no es DOI
    return s
```

- **Dónde:** `constants.py`, al lado de `doi_to_url`, que ya es "fuente única" de la regla inversa
  (DOI → URL). Es capa base (ADR 0023): la importan `corpus`, `sources/*`, `service/*` sin ciclos, y
  no importa `duckdb`. No se crea un módulo nuevo para una función.
- **Idempotente:** `normalize_doi(normalize_doi(x)) == normalize_doi(x)`.
- **Validación mínima, no sintáctica completa.** Todo DOI empieza con el prefijo de directorio `10.`
  y tiene un `/` que separa el sufijo (DOI Handbook). No se valida el registrante ni el sufijo: el
  objetivo es descartar basura (`n/a`, `-`, `s/d`), no rechazar DOIs raros pero válidos.
- **Sin decodificar `%xx` ni recortar puntuación final.** Las dos cosas arreglarían algunos `.bib`
  sucios, pero también pueden alterar un DOI válido (hay sufijos que terminan en `.` o contienen
  `%`). Se descartan por conservadoras.

**Callers:** se borran las tres copias y la rama inline.

- `corpus.py::_compute_id`: `doi = normalize_doi(doi)` **al entrar**. Si queda `None`, la
  precedencia sigue a `src`/`tt` como si no hubiera DOI.
- `sources/openalex.py`, `sources/semanticscholar.py`, `sources/doaj.py`: importan `normalize_doi`.
- `sources/bibtex.py:110-117`: `doi = normalize_doi(entry.get("doi"))`.
- `service/resolve.py`: `normalize_doi` para el lookup y la comparación.
- `service/_identity.py:36` (`resolve_ident_to_row`, detrás de `read show --id` y `curate
  accept|reject --ids`): compara contra `normalize_doi(ident)`, así `--id https://doi.org/10.1/X`
  resuelve el mismo paper que `--id 10.1/x`.

**Invariante de escritura:** toda fila que sale de una `Source` cumple
`row.doi is None or normalize_doi(row.doi) == row.doi`. No se agrega un validador en `PaperRow`: la
garantía está en las fuentes y en `_compute_id`, y un test por fuente la fija.

### D2 — Migración del store v3 → v4 (patrón de #254)

`store_meta.schema_version` y `SCHEMA_VERSION` pasan de `"3"` a `"4"`. `_setup()` migra si la
versión es `"1"`, `"2"` o `"3"`; `_migrate(version)` encadena los pasos que falten en la **misma**
transacción y sella `"4"` al final. Si cualquier paso falla, `ROLLBACK` y el store queda en su
versión original.

| Versión al abrir | Pasos | Resultado |
|---|---|---|
| `"1"` (0.15.x) | aditivas → v1→v2 → v2→v3 → v3→v4 | `"4"` |
| `"2"` | v2→v3 → v3→v4 | `"4"` |
| `"3"` | v3→v4 | `"4"` |
| `"4"` | nada | `"4"` |
| `> "4"` | `StoreSchemaError` (exit 5) | sin tocar |

**Paso v3→v4 (`_migrate_v3_to_v4`):**

1. **Columna `doi`, todas las filas.** `doi = normalize_doi(doi)` en todo el `corpus` (cualquier
   prefijo de id). Las filas `src:`/`tt:` con DOI **no se re-anclan** a `doi:` (misma regla que
   v2→v3: re-anclar es otra decisión de identidad).
2. **Ids `doi:`.** Para cada fila cuyo `id` empieza con `doi:`, `new_id = _compute_id(doi_nuevo,
   source_id, title, year)`. Casi siempre es otro `doi:`; si el DOI era basura (D1 devuelve `None`)
   el id cae a `src:`/`tt:`. Es la **única** forma en que este paso cambia un prefijo, y es
   deliberada: un valor que no es DOI no puede ser ancla de identidad.
3. **Mapa en un paso Arrow, resto set-based** (como v2→v3, #336): se calcula
   `(old_id, provider) → new_id` y se reconstruye `corpus` (`corpus_v4`) con filas intactas, filas
   remapeadas sin colisión y filas fusionadas.
4. **Colisiones dentro de un carril.** Dos o más filas del mismo carril que caen en el mismo
   `(new_id, provider)` son el **mismo DOI**: se fusionan con `_merge_rows` (D3 de ADR 0013) en
   orden de `_seq`, conservando el **menor `_seq`**, con una excepción explícita:
   - **`is_seed` = OR** de las filas fusionadas. `_merge_scalar` hace "gana el entrante no-nulo", y
     con un booleano eso puede convertir una semilla en no-semilla (`False` no es nulo). Perder
     `is_seed` en una migración cambia el numerador PRISMA (ADR 0051 §Alcance) sin que nadie lo
     haya decidido.
   - **`curation_status`**: la regla vigente, `_merge_curation_status` (gana la decisión humana más
     reciente por `decided_at`; desempate `accepted` > `rejected` > `candidate`). Es la misma regla
     que ya resuelve un mismo `id` entre carriles (D2.2) y una colisión `tt:` en v2→v3; una regla
     distinta aquí crearía dos políticas para el mismo hecho. La `provenance` se fusiona append-only,
     así que **ningún evento de curación se pierde**: la decisión que no ganó sigue en el log.
   - Entre carriles no se fusiona nada (PK `(id, provider)`): el mismo `doi:` en dos carriles da dos
     registros, como cualquier otro `id`.
5. **`external_ids.paper_id` se remapea**, igual que en v2→v3; ante colisión del mismo `engine`
   queda `MIN(id)` (`registro-ia.md` 256.12). El siguiente `register_external_ids` del carril
   reescribe la entrada con el `source_id` de la fila sobreviviente.
6. **Curación entre carriles:** `_sync_curation_across_lanes` sobre todos los `new_id` tocados. Es el
   efecto buscado del ADR: un `doi:` que antes difería entre el carril de un `.bib` y el de DOAJ
   ahora coincide, y su curación se sincroniza por D2.2.
7. **Reporte.** La migración escribe en `store_meta` la clave `migration_v4` con
   `{"migrated_at": <ISO>, "ids_changed": n, "rows_merged": n, "curation_conflicts": [ids]}`.
   `curation_conflicts` son los `new_id` en los que se juntaron **dos o más decisiones humanas con
   estados distintos** (dentro de un carril por la fusión, o entre carriles por la sincronización).
   `b2g status` agrega un **warning** que lista hasta 10 de esos ids y sugiere
   `b2g read show --id <id>` para revisarlos, **mientras** la fila no tenga una decisión humana con
   `decided_at` posterior a `migrated_at`. Re-decidir el paper apaga el aviso; no hace falta otro
   comando.

**Compat de snapshot `< "4"`** (`corpus.py::read_corpus_parquet`): con la misma señal de versión que
#254 (metadata del parquet > manifest > columna `provider`), un parquet `< "4"` normaliza la columna
`doi` y recalcula los ids `doi:` con la regla de arriba (fusión por carril en la posición de la
primera, `is_seed` = OR). A diferencia de los `tt:`, recalcular un `doi:` es seguro aunque falte la
señal: el `doi:` es función pura de la columna `doi`, y esa columna solo cambia por normalización.
Por eso, si la señal es "columna `provider` presente, sin versión" (hoy tratada como v3), se
recalcula igual. La escritura del snapshot sella `bib2graph.schema_version = "4"`.

## Alternativas descartadas

- **Normalizar solo en las fuentes y dejar `_compute_id` como está.** Arregla las filas nuevas pero
  deja los ids viejos partidos y un `_compute_id` que confía en que nadie le pase un DOI sucio
  (`Corpus.add_paper`, librería Python). La identidad tiene que ser robusta en el punto donde se
  calcula.
- **Normalizar en `_compute_id` sin migrar.** Los ids `doi:` existentes dejan de coincidir con los
  que produce una ingesta nueva del mismo paper: el upsert los trata como papers distintos y
  duplica el corpus. Es el problema de #254 con otro prefijo.
- **Módulo nuevo `bib2graph/identity.py`** (con `normalize_doi`, `_title_key` y `_compute_id`).
  Ordena mejor la identidad, pero mueve funciones privadas que usan migraciones y tests en el mismo
  PR que cambia ids. Se puede hacer después como refactor sin cambio de contrato.
- **Fusionar colisiones con "la inclusión manual gana" (ADR 0044) o reseteando a `candidate`.** La
  primera crea una tercera regla de merge de curación; la segunda borra decisiones humanas. Con
  `_merge_curation_status` + log append-only + aviso en `status`, la decisión que no ganó queda
  visible y recuperable.
- **Sin validación `10.…/…`.** Mantiene el falso merge de basura (`n/a`) que hoy fusiona papers
  distintos sin aviso.

## Consecuencias

- **(+)** Un DOI da un solo `id` venga de OpenAlex, S2, DOAJ, un `.bib` o `--resolve`. La curación
  viaja entre carriles para todos los papers con DOI, como prometía D1'.
- **(+)** Un DOI basura deja de fusionar papers distintos.
- **(−) BREAKING para stores** (v4 sin vuelta atrás; una bib2graph anterior ve `"4"` y lanza
  `StoreSchemaError`). Como 0.16.0 ya rompe el formato (v1→v2→v3), el costo marginal para el
  usuario es cero: es la misma actualización. El respaldo sigue siendo `b2g snapshot create` antes
  de actualizar.
- **(−)** El `corpus_hash` cambia solo en carriles que tenían DOIs no canónicos o basura; `status`
  puede avisar *stale* una vez. `examples/valoraciones` viene de OpenAlex (prefijo
  `https://doi.org/`, ya cubierto por la regla vieja), así que **se espera** que su hash no cambie;
  el DoD lo verifica.
- **(−)** Papers que ya fueron fusionados por un DOI basura **no se separan**: la migración no puede
  reconstruir filas que dejaron de existir. Pierden el `doi:` y caen a `src:`/`tt:`.
- **(=)** `references_doi` no se migra: hoy solo la llena el enricher de OpenAlex, que ya usaba la
  regla larga. Desde este ADR también pasa por `normalize_doi`.
- **Drift detectado, fuera de este ADR:** `_merge_scalar` aplica "gana el entrante" a `is_seed` en el
  upsert D3 normal (`backends/duckdb.py:230`, `COALESCE(excluded.is_seed, corpus.is_seed)`), así que
  una re-ingesta como no-semilla de un paper que entró como semilla le quita la marca. Este ADR solo
  lo corrige dentro de la migración. Decidir si `is_seed` debe ser OR en todo merge es una pregunta
  para el PO (toca ADR 0013 D3).

## DoD

**Código** (`coder`):

- [ ] `constants.py`: `normalize_doi` + `_DOI_PREFIXES` (D1), docstring con la regla.
- [ ] Borrar `sources/openalex.py::_normalize_doi`, `service/resolve.py::_normalize_doi` y la rama
      inline de `sources/bibtex.py:110-117`; todos los callers usan `normalize_doi`
      (`openalex.py:353,828,862,884`, `semanticscholar.py:194,232`, `doaj.py:74`, `resolve.py:133,170`).
- [ ] `corpus.py::_compute_id`: normaliza `doi` al entrar; docstring actualizado.
- [ ] `service/_identity.py::resolve_ident_to_row`: compara el DOI contra `normalize_doi(ident)`.
- [ ] `schemas.py`: `SCHEMA_VERSION = "4"`. `backends/duckdb.py`: `_STORE_SCHEMA_VERSION = "4"`;
      `_setup()` migra `"1"|"2"|"3"`; `_migrate` encadena hasta `_migrate_v3_to_v4` (D2, pasos 1-7).
- [ ] `corpus.py::read_corpus_parquet`: compat `< "4"` (D2, último párrafo); el snapshot sella `"4"`.
- [ ] `cli/commands/status.py`: warning de `curation_conflicts` (D2 paso 7).
- [ ] `docs/API.md` ya describe el contrato (§1.1, §1.2, §4.0); el PR que lo implementa quita la
      marca "en implementación".

**Tests TDD mínimos:**

- `tests/unit/test_normalize_doi.py`: tabla de casos
  `https://doi.org/10.1/X`, `http://dx.doi.org/10.1/x`, `https://www.doi.org/10.1/x`, `doi:10.1/x`,
  `DOI: 10.1/x`, `  10.1/x  `, `doi:https://doi.org/10.1/x` → `10.1/x`; `n/a`, `-`, `10.1234`, `""`,
  `None`, `doi:` → `None`; idempotencia (property sobre los casos).
- `test_compute_id.py`: `_compute_id("https://dx.doi.org/10.1/X", …) == _compute_id("10.1/x", …)`;
  DOI basura → mismo id que sin DOI; **valores dorados** de `doi:`/`src:`/`tt:` para DOIs ya
  canónicos, sin cambios.
- `test_sources_doi_canonico` (parametrizado OpenAlex/S2/DOAJ/BibTeX, fixtures existentes): toda fila
  cumple el invariante de D1.
- `test_read_show_resuelve_doi_con_prefijo` / `test_curate_accept_doi_con_prefijo`.
- Migración (`tests/integration/test_migracion_v4.py`, fixture `.duckdb` v3):
  - `.bib` con `doi:10.1/x` en carril `openalex` y DOAJ con `10.1/x` en carril `doaj` → mismo id
    tras migrar; aceptar en uno se ve en el otro.
  - dos filas del mismo carril (`https://dx.doi.org/10.1/x` y `10.1/x`) → una fila, menor `_seq`,
    `is_seed = True` si alguna lo era, provenance con los eventos de ambas.
  - conflicto `accepted` (humano, más viejo) vs `rejected` (humano, más nuevo) → `rejected`, el id
    aparece en `store_meta.migration_v4.curation_conflicts` y `status` lo avisa; tras un
    `curate accept` nuevo, el aviso desaparece.
  - DOI basura en fila `doi:` → id `src:`/`tt:`, `doi = NULL`.
  - filas `src:`/`tt:` con DOI sucio → `doi` normalizado, id intacto.
  - `external_ids` remapeado; cadena completa desde v1 (fixture existente) llega a `"4"`; segunda
    apertura no-op; fallo inyectado en v3→v4 → `ROLLBACK` y versión original.
- `test_snapshot_v3_compat_doi` (parquet v3 con DOI sucio → ids recalculados al leer; `restore` no
  duplica contra un store v4).
- Gate R2: `examples/valoraciones` con el mismo `corpus_hash` (`9141a8c6…ae84844`); si cambia, el PR
  explica por qué.

## Enmienda — `is_seed` es OR en todo merge (decisión del PO, 2026-12-30)

Resuelve el "drift detectado" de *Consecuencias*: **`is_seed` es OR en TODO merge, no solo en la
migración** — una vez semilla, siempre semilla. Aplica al upsert D3 de DuckDB (`is_seed = excluded.is_seed
OR corpus.is_seed`, en el UPDATE de conflictos y en el `ON CONFLICT`), al merge en memoria
(`_merge_rows`, usado por `Corpus.merge`, la dedup de lote y las migraciones) y a la compat de
snapshot. Re-ingerir una semilla como no-semilla (p. ej. al aparecer por chaining) ya no le quita la
marca. Nota append-only en [0013](0013-identidad-hash-merge-corpus.md).

## Notas de implementación (2026-12-30)

- **`doi:` con columna `doi` nula conserva su id.** Recalcular todo id `doi:` mandaría a `src:`/`tt:`
  filas sin base para recalcular. Solo se recalcula si la columna `doi` tiene valor; un DOI basura no
  nulo sí baja a `src:`/`tt:`. Mismo criterio en la compat de snapshot.
- **Aviso de conflictos en `status`:** el envelope suma `data.migration_v4_conflicts` (aditivo; ids con
  conflicto de curación aún no re-decididos, hasta 10) además del `warning` humano.
- La migración escribe `store_meta.migration_v4` siempre, aun sin cambios.
- **Ingesta canónica de DOI (e2e de 0.16.0, H6):** toda ingesta pasa `doi` por `normalize_doi`, no
  solo la migración. `read_corpus_parquet` (restore) normaliza la columna también en parquets v4 y
  re-ancla el id `doi:` solo de las filas cuyo DOI cambió; `Corpus.from_arrow` sin backend normaliza la
  columna (no los ids) y `PaperRow` valida `doi` (cubre `add_paper`).
