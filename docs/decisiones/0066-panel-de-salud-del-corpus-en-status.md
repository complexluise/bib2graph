# 0066 — Panel de salud y cobertura del corpus en `status`

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2026-12-31
- **Decidido por:** IA (coder), a partir del DoD de #437; pendiente de validación del PO.
- **Milestone:** 0.18.0.
- **Relacionada:** [0037](0037-superficie-cli-10-verbos-ciclo.md) §(e) (`status` como mapa del
  lazo, sin verbo nuevo), [0056](0056-build-excluye-rechazados-scope-active.md) (scope `active`),
  [0057](0057-scope-del-build-en-arrow-y-stats-por-idioma-proveedor.md) (`read stats` por idioma),
  [0061](0061-compatibilidad-duckdb-1x-2x.md) (SQL válido en DuckDB 1.x y 2.x).
- **Origen:** [#437](https://github.com/complexluise/bib2graph/issues/437) (hallazgos G2-18,
  G3-10, G4-14 del inventario de investigaciones reales). El aviso de tope de `seed` del mismo
  issue va aparte ([#438](https://github.com/complexluise/bib2graph/issues/438)).

## Contexto

En el uso real, los investigadores sacaron conclusiones sobre redes a las que les faltaba buena
parte del corpus sin saberlo: un análisis se retractó porque el 24 % de los papers no tenía
referencias; en otro, el 58 % no tenía referencias y 993 de 1989 papers quedaban aislados en el
acoplamiento; en otro, los instrumentos en español entraban a la red en un 10 % contra un 53 % en
inglés. Cada equipo escribió su propio script de cobertura. `status` ya predecía si una red iba a
salir vacía (`build_preview`), pero no cuánto del corpus entra a cada una.

## Decisión

- **D1 — Bloque aditivo `data.health` en `status`** (no un verbo nuevo, ADR 0037: es estado). En
  modo humano, un resumen de cuatro o cinco líneas ("Salud del corpus …"). `schema="1"` intacto.
- **D2 — Alcance: scope `active`** (carril menos rechazados), el mismo que usa `build` por defecto
  (ADR 0056). Así "% que entra a cada red" habla de la red que el usuario va a construir. El bloque
  declara `scope: "active"`.
- **D3 — Contenido.** `total`; `with_references`, `with_abstract`, `with_doi` como `{n, pct}`
  (`pct` con un decimal; lista sin elementos no nulos, abstract o DOI en blanco = faltante);
  `probable_duplicates: {groups, papers}`; `networks: {<kind>: {n, pct}}` y `by_language: [{language,
  total, with_references, with_abstract, with_doi, in_bibliographic_coupling}]` (de mayor a menor,
  `language: null` = sin idioma). El modo humano muestra los 5 idiomas más grandes.
- **D4 — "Entra a una red" = aporta al menos una arista**, con los mismos predicados que
  `build_preview` (`networks/facade.py`): acoplamiento, el paper comparte al menos una referencia
  con otro paper del alcance; autoría/instituciones/keywords, el paper tiene al menos dos entidades
  distintas; co-citación, la semilla comparte un citante con otra semilla (base = semillas,
  `base: "seeds"`).
- **D5 — Duplicado probable = misma clave de título** (minúsculas, sin acentos, solo letras y
  dígitos) de al menos 20 caracteres, compartida por dos o más papers del alcance. La ingesta ya
  funde los duplicados fuertes (ADR 0031); lo que queda son versiones del mismo trabajo (preprint y
  publicada, con año o DOI distintos). El largo mínimo deja afuera títulos genéricos
  ("Introduction", "Editorial"). Es un aviso: no funde nada.
- **D6 — Todo en SQL agregado sobre `corpus_lane`**, sin cargar el corpus en Python
  (`service.reads.corpus_health(backend)`), para stores de 16k+ papers. Sin lambdas de DuckDB
  (su sintaxis cambia entre 1.x y 2.x, ADR 0061): `list_distinct` descarta los `NULL`.

## Alternativas descartadas

- **Verbo o subcomando nuevo (`read quality`, `b2g coverage`).** Suma superficie contra ADR 0037
  para algo que es estado del corpus.
- **Alcance `all`.** Mezclaría rechazados en la cobertura de una red que `build` no los incluye.
- **Avisos con umbrales ("menos del 50 % con referencias").** El umbral aceptable depende del
  campo y del uso; el panel da los números y el usuario decide. Se puede sumar después sin romper.
- **Duplicados por clave difusa (distancia de edición).** Cuadrático o caro en SQL; la clave exacta
  normalizada encuentra los casos observados (versiones con el mismo título) a costo lineal.
- **Ponerlo en `validate`.** `validate` decide si el store es consistente (exit 2 si no); la
  cobertura baja no es un error de datos.

## Consecuencias

- `status` corre siete consultas agregadas más; no depende del tamaño en memoria del corpus.
- Los porcentajes por red pueden diferir de los nodos del grafo final en autoría/instituciones/
  keywords (ahí los nodos son entidades, no papers): el panel cuenta papers que aportan aristas.
- Los duplicados probables solo se informan; fundirlos es otro trabajo (G4-6).
