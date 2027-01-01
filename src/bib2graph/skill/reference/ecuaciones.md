# Ecuaciones de búsqueda: calibrar antes de sembrar

En uso real, la calidad del corpus se jugó más en la ecuación que en cualquier
otro paso: frases sin comillas, términos polisémicos y cuatro bloques en AND
dieron corpus ruidosos o vacíos. Calibrar es un paso explícito, no un detalle.

## Cómo traduce bib2graph

`b2g seed --equation "<ecuación>"` traduce a un único filtro de OpenAlex:
`title_and_abstract.search:(<ecuación>)`, más `AND NOT "<término>"` por cada
`--exclude`, `from_publication_date`/`to_publication_date` por
`--min-year/--max-year`, y `type:`/`language:` por `--type`/`--language`
(predicados aparte, fuera del `.search`). Verlo siempre con `--preview`:

```
b2g seed --preview --equation '("minimum wage" OR "salario mínimo") AND (employment OR informality)' --min-year 2000 --exclude health --type article
# → title_and_abstract.search:(("minimum wage" OR "salario mínimo") AND (employment OR informality)) AND NOT "health",from_publication_date:2000-01-01,type:article
```

El mismo preview avisa cuando la ecuación trae sintaxis que OpenAlex no
soporta igual (`NEAR/n`, comodín `*`, tags de campo tipo `TS=`).

## Reglas de calibración

1. **Frases entre comillas.** `minimum wage` sin comillas busca "minimum" y
   "wage" sueltos; `"minimum wage"` busca la frase.
2. **Sinónimos con OR dentro del bloque, bloques con AND entre sí.**
   `("unequal exchange" OR "ecological debt") AND (trade OR commerce)`.
3. **≤ 2–3 bloques en AND.** Cada bloque más reduce el universo. Un caso real
   con `"minimum wage" large increase bunching` devolvió 4 resultados. El
   tercer o cuarto concepto (región, método, población) suele rendir más como
   **lente de lectura**: filtrarlo después con `curate` o leerlo en las
   comunidades, en vez de exigirlo en el título/abstract.
4. **Polisemia.** Términos como "GUI", "menu", "latency", "notification",
   "proximity", "exchange" traen cardiología, redes 5G o finanzas. Ánclalos en
   una frase ("menu navigation") o agrega un bloque de dominio.
5. **Términos que también son unidades o muletillas.** "Salario mínimo" se usa
   como unidad de ingreso ("hasta 2 salarios mínimos") en cientos de estudios
   de salud brasileños; lo mismo pasa con "dosis", "escala", "índice". Usa
   `--exclude` con el término del dominio ruidoso o prepárate para rechazarlos
   en la curación.
6. **Años:** `--min-year/--max-year` (o `from_publication_date` en `--native`).
7. **No uses `*` ni `NEAR/n`.** OpenAlex no los interpreta como Scopus/WoS;
   escribe las variantes con OR (`"labor market" OR "labour market"`).

## Medir el universo y el top 10 (antes de sembrar)

`--max-results` (default 200) trae solo los primeros N: si el universo es de
20 000, estás mirando el 1 %. El preview lo mide **sin sembrar ni escribir**
(dos requests a OpenAlex, ~20 créditos de la cuota diaria; `--offline` solo
traduce, sin red ni créditos):

```
b2g seed --preview --equation '"minimum wage" AND informality' --min-year 2000
b2g seed --preview --equation '"minimum wage" AND informality' --windows 2010,2020 --json
```

- `data.universe`: cuántos papers hay; `data.would_truncate` y un warning si
  supera `--max-results`.
- `data.by_year` y `data.windows`: histograma y conteos "desde AÑO" (default:
  hace 10 y hace 5 años; `--windows` elige los cortes).
- `data.top`: el **top 10 por citas** (¿están los clásicos?).

Lee el top 10 con el usuario: si la mitad es de otro campo, la ecuación no está
lista. Anota cada versión (ecuación, universo, juicio) en la bitácora y guarda
la ecuación final en `ecuaciones/` dentro de la investigación.

### Comparar variantes en una corrida: `--batch`

Un TSV con encabezado; columnas de `equation.yaml` (`query` obligatoria;
`label`, `types`, `languages`, `min_year`, `max_year`, `exclude`, `native`,
`max_results` opcionales; listas con `|`; `#` comenta; celda vacía o `-` = usar
el flag). Guárdalo en `ecuaciones/variantes.tsv`:

```
label	query	types	min_year
estrecha	"minimum wage" AND informality	article	2000
amplia	("minimum wage" OR "salario mínimo") AND (employment OR informality)	article|review	2000
```

```
b2g seed --preview --batch ecuaciones/variantes.tsv --json   # data.batch = [un preview por fila]
```

`--batch` solo compara: para sembrar, ejecuta cada ecuación elegida con su
`--label` (en serie).

Orientación: un one-shot rinde bien con universos de cientos a pocos miles.
Con decenas de miles, acota (frase más precisa, años, `--type`) o asume que
`--max-results` es una muestra y dilo. Si la siembra llega al tope, el
envelope trae `data.truncated: true` y un warning: no lo calles.

## `--native`: el filtro completo de OpenAlex

Tipo e idioma ya no necesitan `--native`: `--type article,preprint` y
`--language en,es,pt` (repetibles o con coma; también `types:`/`languages:` en
el `--spec` YAML). Solo OpenAlex: con `s2`/`doaj` salen con exit 3.

`--native` pasa la ecuación **cruda** como filtro de OpenAlex, para lo que la
traducción no cubre (buscar solo en título, filtrar por autor, tópico u obras
puntuales):

```
b2g seed --native --max-results 1000 --min-year 1995 --type article,preprint --equation 'title.search:("minimum wage"),primary_topic.subfield.id:2002'
```

- Filtros separados por coma = AND; valores separados por `|` = OR; `!` niega
  (`type:!dataset`).
- Con `--native`, `--type`, `--language`, `--min-year` y `--max-year` se
  **agregan** al filtro como predicados aparte. `--exclude` es **error**
  (exit 1): las exclusiones van dentro del `.search` que escribes
  (`title_and_abstract.search:(… AND NOT "health")`).
- Otros filtros útiles: `openalex:W…|W…` (obras puntuales), `doi:10.…|10.…`,
  `authorships.author.id:A…|A…`, `authorships.institutions.ror:https://ror.org/…`,
  `primary_topic.subfield.id:…`.

## Traducir una ecuación de Scopus o WoS

| Scopus / WoS | OpenAlex vía bib2graph |
|---|---|
| `TITLE-ABS-KEY(...)`, `TS=(...)` | la ecuación sola en `--equation` (busca en título + abstract; sin keywords de autor) |
| `TITLE(...)`, `TI=` | `--native --equation 'title.search:(...)'` |
| `W/n`, `PRE/n`, `NEAR/n` | no hay proximidad: frase exacta o AND |
| `econom*` | variantes con OR (OpenAlex aplica stemming a los plurales comunes) |
| `PUBYEAR > 2010` | `--min-year 2011` |
| `DOCTYPE(ar)` / `DT=Article` | `--type article` |
| `LANGUAGE(spanish)` / `LA=Spanish` | `--language es` |
| `SUBJAREA`, `WC=` | sin equivalente directo; usa un bloque de dominio o cura después |

Avísale al usuario que los conteos no van a coincidir con Scopus/WoS (bases
distintas) y que conviene comparar por el top 10, no por el total.

## Idioma y región (ES/PT)

Sin intervención, los corpus salieron 95–97 % en inglés aun en temas
latinoamericanos. "Ausencia en el mapeo ≠ ausencia en el mundo."

- Escribe la ecuación también en español y portugués (bloques OR trilingües o
  ecuaciones separadas en el mismo workspace).
- Mide el sesgo: `b2g read stats --group-by language`.
- Carril DOAJ (revistas de acceso abierto, fuerte en ES/PT, sin key):
  `b2g seed --source doaj --equation 'bibjson.title:"salario mínimo"'`. Es
  **solo siembra**: sin citas (`chain --source doaj` falla con exit 3 y las
  redes de acoplamiento y co-citación quedan vacías), y muchos artículos sin
  DOI no se unen con el carril `openalex`. Sirve como estrato de lectura
  aparte, no para el grafo de citas.
- Reporta el sesgo de idioma como limitación en la entrega.

## Tipos de fuente con poca cobertura

Libros, normas, jurisprudencia, informes de organismos y literatura gris están
poco indexados (una tesis de Derecho con 46 referencias tenía 0 DOI). Si el
campo vive de eso:

- Avísalo en la entrevista; bib2graph va a mapear solo la parte indexada.
- Prueba `--type book,book-chapter,report` y mide con `--preview` cuánto suma.
- Si el usuario tiene una lista propia, expórtala de su gestor a `.bib` y
  siembra con `seed --from-bib refs.bib --resolve` (o pasa las citas por
  `seed --from-list`, que resuelve también por título): entra lo que tenga DOI; el
  resto queda como metadata sin red.

## Una investigación, varias ecuaciones (multi-ecuación vs multi-workspace)

- **Misma pregunta, varias facetas → un solo workspace con varias `seed`**, cada
  una con su `--label` (pilar, bloque, idioma). Los papers se deduplican por id,
  la procedencia queda registrada y `b2g read stats --group-by label` dice
  cuántos trajo cada bloque (y `papers_in_multiple_labels` cuántos comparten).
  Las siembras sucesivas son incrementales: no reescriben el carril, así que
  sumar la décima ecuación cuesta casi lo mismo que la primera.
- **Sondeos desechables** para calibrar → `seed --preview` (o `--batch`) en vez
  de crear workspaces. Si aun así quieres sembrar muestras pequeñas
  (`--max-results 40`), hazlo en `sondeos/<n>/` dentro de la investigación y
  bórrala al terminar.
- **Preguntas distintas → workspaces distintos** (cada uno con su
  `b2g init`). No hay fusión automática: para consolidar, `b2g snapshot create`
  en uno y `b2g snapshot restore --from-corpus <ruta>/corpus.parquet` en el
  otro (hace merge).
- Siembra las ecuaciones **en serie**, nunca en paralelo.

## Modo anclado en autores o institución

Cuando el corpus se define por quién publica (un grupo, un centro, una
facultad) y no por un tema:

```
b2g seed --authors roster.csv --preview            # ids, candidatos y universo
b2g seed --authors roster.csv --max-results 1000 --label grupo
b2g seed --institution 0abcdef12 --min-year 2010 --type article
b2g seed --authors roster.csv --institution 0abcdef12   # autores EN esa institución
```

- El roster es un CSV con columnas `openalex_id`, `orcid` y `name` (o un `.txt`
  con un id `A…`, ORCID o nombre por línea). Los ORCID se resuelven solos.
- **Un nombre sin id no se siembra**: aparece en `data.authors.pending` con
  candidatos (id, ORCID, obras, institución). Mostráselos al usuario, que elija
  (hay homónimos y perfiles partidos; un autor puede tener dos ids válidos) y
  escribe el id en el roster. Nunca elijas tú.
- Hasta 100 ids o instituciones por `seed`; con más, parte el roster y siembra en
  serie en el mismo workspace.
- Para combinar con tema, el filtro nativo sigue disponible:
  `b2g seed --native --equation 'authorships.institutions.ror:https://ror.org/<ror>,title_and_abstract.search:(…)'`.

## Sembrar obras puntuales

Para una lista de papers conocidos (p. ej. referencias que quieres traer al
corpus, ver `forrajeo.md`, o las semillas que propuso una búsqueda previa), una
por línea en un `.txt`: DOI, arXiv (`arXiv:1004.2515`), id `W…` o la cita en
texto libre. También sirve un CSV con columnas `doi`, `title`, `year`, `author`.

```
b2g seed --from-list semillas.txt --preview    # qué se resolvió y con qué confianza
b2g seed --from-list semillas.txt --label semillas
```

- Las citas libres se resuelven por título + año + primer autor con una
  confianza (default mínimo 0.85). Lo que no llega queda en `data.unresolved`
  con su motivo y el mejor candidato, y **no se siembra**.
- Entran como semillas con su registro completo; la etiqueta queda en
  `read stats --group-by label`.
