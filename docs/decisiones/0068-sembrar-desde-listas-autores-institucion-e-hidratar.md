# 0068 — Sembrar desde listas, autores o institución, e hidratar lo faltante

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2026-12-31
- **Decidido por:** IA (coder), a partir del DoD de #439; pendiente de validación del PO.
- **Milestone:** 0.18.0.
- **Enmienda:** [0035](0035-ingesta-multipuerta-resolucion-doi.md) (`seed --from-bib --resolve` trae el registro
  completo, no solo el `source_id`) y [0037](0037-superficie-cli-10-verbos-ciclo.md)/[0038](0038-destino-verbos-huerfanos-0037.md)
  (un verbo nuevo, `hydrate`). Se apoya en [0067](0067-calibrar-antes-de-sembrar.md) (`EquationSpec`,
  `--preview`, `--label`) y en [0050](0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D1 (tabla
  `equations`).
- **Origen:** [#439](https://github.com/complexluise/bib2graph/issues/439) (hallazgos G1-1, G2-7,
  G4-4, G3-20 del inventario de investigaciones).

## Contexto

En el uso real las semillas llegaban de tres formas que `seed` no cubría:

- **Una lista** (PID: 19 semillas en texto libre con estilo APA, algunas con arXiv; una planilla con
  columna DOI). El camino era escribir a mano `seed --native --equation 'doi:…|…'`, y las citas sin
  DOI quedaban afuera o se buscaban una por una en la web.
- **Un roster** (un uso real con roster de ~40 autores). Un script aparte buscaba candidatos por nombre en
  `/authors`, alguien elegía el id correcto entre homónimos y perfiles partidos, y después se armaba
  `authorships.author.id:A…|A…` a mano.
- **Un `.bib` de clásicos** (otro uso real) que entraba sin abstract ni referencias: `--resolve` ponía el
  `source_id` y nada más, así que un `patchabs.py` pegaba contra `/works/doi:` para traer abstracts.

## Decisión

- **D1 — `seed --from-list refs.txt|.csv|.tsv`.** Un modo más de `seed` (excluyente con los otros).
  `.txt`: una referencia por línea (`#` comenta; separadores `---` y numeración `1.` se ignoran).
  `.csv`/`.tsv`: encabezado con alguna de `doi`, `arxiv`, `openalex_id`/`id`, `title`, `year`,
  `author`, `citation`/`reference`; las columnas explícitas ganan sobre lo que se extraiga de la cita.
  Cada entrada se resuelve, en este orden, por **DOI** (lote `doi:a|b`), **id de OpenAlex**,
  **arXiv** (vía el DOI de DataCite `10.48550/arxiv.<id>`) o **título**. Si un identificador no está
  en OpenAlex y la entrada trae título, se intenta por título antes de darla por perdida.
- **D2 — Cita libre determinista, con confianza y sin inventar.** Parseo por reglas (sin IA, ADR
  0022): título entre `*…*`/`_…_`/comillas o el segmento tras `(AÑO).`; año entre paréntesis o el
  primero plausible; primer autor = primera palabra antes de una coma. Candidatos:
  `title.search:<título>` (5). Confianza = `token_sort_ratio` de títulos normalizados (o contra las
  primeras N palabras del candidato, −5 %, cuando la cita omite el subtítulo) × año (igual 1; ±1
  0.95; otro 0.6) × autor (ausente entre los autores del candidato 0.85) × 0.9 si la cita no trae ni
  año ni autor. Se acepta con **`--min-confidence`** (default **0.85**). Lo que no llega queda en
  `data.unresolved` con su motivo y el **mejor candidato** (id, título, año, confianza); **no se
  siembra**. Si dos candidatos superan el umbral (preprint y publicado) gana el de mayor confianza y
  citas, y el otro va en `alternatives` con un `warning`.
- **D3 — La lista es una ecuación.** Lo resuelto entra como semilla con su registro completo
  (`is_seed=True`, `source_kind="seed_equation"`) y la lista se guarda en `equations`
  (`raw_query = "list:<archivo>"`, `params_json` con cada resolución, su vía y su confianza). Así
  `--label` y `read stats --group-by label` funcionan igual que con `--equation`, sin tocar el
  contrato de `source_kind`. Los flags de filtro (`--min-year`, `--type`, `--max-results`…) no
  aplican (exit 1): la lista fija qué se siembra. `--from-list --preview` resuelve sin escribir;
  con `--offline`, solo parsea. Nada resuelto → `seeded=false` y el store no se toca.
- **D4 — `seed --authors roster.csv` y `--institution <ROR|I…>`** compilan el filtro nativo que ya
  existía (`authorships.author.id:A1|A2`, `authorships.institutions.ror:https://ror.org/<ror>` o
  `authorships.institutions.id:I…`) y siguen el camino único de `EquationSpec` (ADR 0067):
  `--preview`, `--min-year`, `--type`, `--language`, `--max-results`, `--label` y el aviso de tope
  valen igual. Juntos se intersectan (autores del roster en esa institución). Más de 100 valores →
  exit 1 (límite de OpenAlex por filtro; se siembra en lotes).
- **D5 — Desambiguación asistida, nunca automática.** El roster admite `openalex_id`, `orcid` y
  `name`/`persona`. Los ids `A…` se usan tal cual; los ORCID se resuelven a `A…` en lote
  (`/authors?filter=orcid:`); **un nombre sin id no se siembra**: queda en `data.authors.pending`
  con hasta 5 candidatos de `/authors?search=` (id, ORCID, obras, citas, últimas instituciones) para
  que el usuario escriba el id correcto en el roster. Homónimos y perfiles partidos hacen que elegir
  solo sea inventar.
- **D6 — `b2g hydrate [--missing abstract,references,…] [--scope] [--preview]`.** Verbo nuevo que
  completa los campos **vacíos** de las filas del scope con el registro de OpenAlex, por
  `source_id` o, si falta, por DOI (y entonces también puebla `source_id` y `external_ids`). Campos:
  `abstract`, `references`, `authors`, `institutions`, `keywords`, `language`, `venue`, `year`; un
  grupo (p. ej. autores = nombres + ids + afiliaciones) se escribe entero cuando su columna testigo
  está vacía, para no mezclar dos fuentes en una fila. Nunca pisa un valor presente ni toca `id`,
  DOI, curación o `is_seed`; suma un evento `hydrated` a la procedencia. Reporta lo que faltaba y
  falta, lo que no tiene identificador, lo no encontrado y lo que OpenAlex tampoco tiene.
  `--preview` cuenta sin red. No transiciona la FSM.
- **D7 — `seed --from-bib --resolve` trae el registro completo:** tras resolver DOI→`source_id`
  hidrata todos los campos de las filas del `.bib` (`data.hydrate`). `--resolve` sigue siendo solo
  de `--from-bib`; para un corpus existente el camino es `hydrate`.
- **D8 — Capacidades.** `seed_list` (`--from-list` y `--authors`) e `hydrate`, solo OpenAlex
  (S2/DOAJ → exit 3 antes de tocar la red). `--institution` exige `seed_filters`.

## Consecuencias

- Aditivo sobre el envelope (`schema="1"` intacto): campos nuevos en `data` de `seed`
  (`list`, `resolved`, `unresolved`, `seeded`, `equation_id`, `authors`, `hydrate`) y un comando
  nuevo, `hydrate`. Sin bump de `schema_version` del store.
- La superficie pasa de 10 a 11 verbos del ciclo. `hydrate` no es un alias: es una operación de
  mantenimiento del corpus que antes no existía (el ex `b2g resolve` quedó absorbido por
  `seed --from-bib --resolve`, que ahora la usa).
- `--from-bib --resolve` hace más requests (lotes de 100 por `source_id`) y su `data` suma `hydrate`.
- Los scripts `f_roster_candidatos.py` y `patchabs.py`, y el armado a mano de `doi:…|…`, quedan
  reemplazados.
- Límite conocido: la cita libre depende de que el título se pueda aislar; una mención sin título
  ("trabajo sobre O-information") queda sin resolver, que es lo correcto.

## Alternativas descartadas

- **Elegir automáticamente el autor más probable** (más obras, afiliación esperada). Con homónimos
  reales y perfiles partidos el error es silencioso y contamina el corpus entero; se prefirió
  mostrar candidatos y exigir el id.
- **`search=` (título + abstract + texto completo) para las citas.** Da candidatos con más ruido que
  `title.search`; el puntaje igual filtra, pero el top 5 sale peor.
- **Un verbo `b2g resolve` revivido o `seed --hydrate`.** Hidratar no es sembrar: aplica también a
  lo traído por `chain` o a un corpus viejo, por eso es un verbo propio.
- **Un `source_kind` nuevo (`seed_list`).** Cambiaba un `Literal` de contrato y la migración de
  procedencia; guardar la lista como ecuación da lo mismo sin tocarlo.
