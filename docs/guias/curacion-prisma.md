---
title: Curación PRISMA paso a paso
---

# Curación PRISMA paso a paso

La **curación** es donde TÚ decides qué papers quedan. PRISMA es una estructura
que ordena esa decisión en 4 fases, sin arbitrariedad.

Esta guía: cómo aplicar PRISMA con bib2graph.

!!! info "Alcance"
    - Para alguien que tiene un corpus de siembra/forrajeo (~200–500 papers)
    - Toma: 2–3 horas (depende del corpus)
    - Herramienta: bib2graph CLI y una hoja de cálculo (Excel, LibreOffice Calc, Google Sheets)
    - Salida: corpus curado (100–300 papers aceptados)

---

## Las 4 fases PRISMA

```
IDENTIFICACIÓN
├─ ¿Duplicado?
├─ ¿Retractado?
└─ ¿Idioma?

CRIBADO (Screening)
├─ ¿Título relevante?
└─ ¿El resumen toca el tema?

ELEGIBILIDAD
├─ ¿Acceso al texto completo?
└─ ¿Métodos/resultados claros?

INCLUSIÓN (Decisión final)
├─ ¿Relevancia alta?
└─ ¿Contribuye al estado del arte?
```

Cada fase es un filtro. En bib2graph cada paper tiene un `curation_status`:
**`accepted`** (queda), **`rejected`** (se descarta; no se borra) o **`candidate`** (sin decidir
todavía). Las semillas y los candidatos forrajeados empiezan en `candidate`.

La curación es **transversal**: puedes aceptar, rechazar o etiquetar en cualquier momento del lazo,
sin cambiar su estado. Solo `curate filter` marca la transición a `FILTERED`.

---

## Paso 0 — Revisa la salud del corpus

Antes de curar, `b2g status` muestra un **panel de salud** del corpus (scope `active`: todo menos los
rechazados): cuántos papers tienen referencias, resumen y DOI, cuántos aportan a cada red, las
versiones probables del mismo trabajo y la cobertura por idioma.

```bash
b2g status
```

```text
Salud del corpus (scope active, 412 papers):
  con referencias 91.5% · con abstract 78.2% · con DOI 88.0%
  versiones probables del mismo trabajo: 14 papers en 7 grupos (7 sobrantes) → revísalas con `b2g curate dedup` y resuélvelas con `b2g curate dedup --apply`
  papers que aportan a cada red: bibliographic_coupling 89.1%, cocitation 40.0% de semillas, …
  por idioma: en 371 (refs 93.0%, acoplamiento 90.6%) · es 29 (refs 72.4%, acoplamiento 65.5%) · …
```

Si falta mucho resumen o muchas referencias, complétalas antes de curar con
`b2g hydrate --missing abstract,references` (ver
[la guía de ecuación](ecuacion-busqueda.md#completar-lo-que-falta-b2g-hydrate)).

### Versiones del mismo trabajo: `curate dedup`

Un preprint y su versión publicada, o las versiones v1/v2 de arXiv, son el mismo trabajo. `curate
dedup` los agrupa por título difuso + apellido del primer autor + año (±1) y, en cada grupo, conserva
la versión publicada con DOI y resumen. Por defecto solo muestra los grupos:

```bash
b2g curate dedup
```

```text
[conserva] W2900000001 (2020) Cross-lingual dense retrieval for low-resource languages
    duplicado W3100000002 (2019) Cross-lingual dense retrieval for low-resource languages
7 grupos, 7 duplicados. Preview: nada cambió. …
```

Cuando estés de acuerdo, `b2g curate dedup --apply` rechaza las versiones no canónicas con la nota
`duplicado_de:<id>`. `--threshold` (similitud de títulos, default 0.9) y `--year-window` (default 1)
ajustan la detección.

---

## Paso 1 — Extrae el corpus a CSV

### Con CLI

```bash
b2g curate dump                 # candidatos forrajeados por revisar (default)
b2g curate dump --scope all     # todo el corpus, incluidas las semillas
```

Escribe `exports/curacion.csv` (o la ruta de `--out`). El archivo lleva **BOM UTF-8**, así que Excel
lo abre con tildes correctas. Si lo lees desde un script, usa la codificación `utf-8-sig` (en pandas,
`encoding="utf-8-sig"`).

Ábrelo en tu hoja de cálculo. Las columnas que más te interesan:

| id | title | year | authors | work_type | cited_by_count | topics | tags | decision | note | abstract |
|----|-------|------|---------|-----------|----------------|--------|------|----------|------|----------|
| W2900000001 | "Multilingual…" | 2020 | A. Ejemplo; … | article | 152 | … | | undecided | | "This paper…" |

Además trae `source_id`, `venue`, `doi`, `keywords`, `cited_by_in_corpus`, `references_count`,
`is_seed`, `openalex_url` y `scent_score`. `cited_by_count` son las citas globales que informa el
proveedor; `cited_by_in_corpus`, cuántos papers de tu corpus lo citan. `topics` es el tópico/área de
OpenAlex (no el tipo de obra: ese es `work_type`).

Solo editas tres columnas:

- **`decision`**: `accepted`, `rejected` o `undecided` (no cambia nada).
- **`tags`**: etiquetas propias separadas por `|` (`nucleo | contraste`); vacía = sin etiquetas.
- **`note`**: tus notas. Si vuelves a hacer `curate dump` sobre el mismo archivo, se conservan por
  `id` la `note` y las columnas que hayas agregado.

### Con agente

```text
Exporta mi corpus a CSV con b2g curate dump --scope all y dime cuántos papers hay por revisar.
```

---

## Paso 2 — Criterios explícitos por fase

Antes de curar, **documenta tus criterios**. Esto es clave para la reproducibilidad.

### IDENTIFICACIÓN

| Criterio | Acción |
|----------|--------|
| ¿Es otra versión del mismo trabajo? | `rejected` (duplicado; `curate dedup --apply` lo hace solo) |
| ¿DOI retractado según Retraction Watch? | `rejected` (retractado) |
| ¿Idioma fuera de tu alcance? | `rejected` (p. ej., `curate filter --language en --language es`) |

### CRIBADO

| Criterio | Acción |
|----------|--------|
| El título no menciona ningún término clave de tu pregunta | `rejected` |
| El resumen sugiere que toca el tema solo tangencialmente | `rejected` |
| Título + resumen = claramente relevante | pasa a elegibilidad |

### ELEGIBILIDAD

| Criterio | Acción |
|----------|--------|
| Texto completo no disponible (paywall, el PDF no existe) | `undecided` (lo revisas después) |
| Métodos o resultados vagos/especulativos | `undecided` (quizá sirva) |
| Métodos/resultados claros y reproducibles | pasa a inclusión |

### INCLUSIÓN

| Criterio | Acción |
|----------|--------|
| Relevancia alta + aporta al estado del arte | `accepted` |
| Relevancia media, pero aporta una perspectiva diferente | `accepted` (etiqueta `contraste`) |
| Baja relevancia + poco aporte | `rejected` |

---

## Paso 3 — Cura (en el CSV o con selectores)

### Estrategia: **dos pasadas**

**Pasada 1 (rápida):** título + resumen, sin pensarlo mucho: `rejected` o `accepted`.  
**Pasada 2 (lenta):** los que quedaron `undecided`. Aquí piensas y decides.

### Proceso manual en el CSV

Para cada fila:

1. Lee el **título**.
2. Lee el **resumen** (`abstract`, si hay).
3. Aplica los **criterios de tu fase actual** (IDENTIFICACIÓN → CRIBADO → ELEGIBILIDAD → INCLUSIÓN).
4. Escribe en `decision`: `accepted`, `rejected` o `undecided`. Si quieres, una capa en `tags`.

Puedes guardar el CSV separado por coma, por punto y coma (lo que usa Excel con configuración
regional en español) o por tabulador: `curate apply` detecta el separador solo.

### Reglas en bloque desde el CLI

Para criterios mecánicos no hace falta tocar el CSV. `accept`, `reject` y `tag` aceptan `--ids` y/o
un **selector** (el conjunto afectado es la unión):

```bash
b2g curate reject --query "erratum"                    # título contiene "erratum" (sin distinguir mayúsculas ni tildes)
b2g curate reject --year-lte 1990
b2g curate accept --ids W2900000001 --ids W2900000002
b2g curate reject --exclude-topic "Political Science and International Relations"
b2g curate filter --year-gte 2015 --language en --language es   # filtro PRISMA; marca FILTERED
```

- **`--topic` / `--exclude-topic`** filtran por **tópico o área** de OpenAlex (tópico primario,
  subfield, field o dominio; `--type`/`--exclude-type` son sus nombres históricos). No es el **tipo
  de obra** (article, preprint, book…): para eso, `b2g read list --type preprint` o
  `b2g read stats --group-by type`.
- `curate filter` **no** rechaza lo que ya aceptaste; `curate reject` rechaza exactamente lo que
  coincide, sin excepciones.
- `--by <nombre>` registra quién decide (queda en la procedencia).

### Capas propias con etiquetas

Las etiquetas son independientes de aceptar/rechazar: un paper puede tener varias (`nucleo`,
`contraste`, `metodo`…). Luego filtras por ellas al leer, construir y exportar.

```bash
b2g curate tag --tag nucleo --ids W2900000001 --ids W2900000002
b2g curate tag --tag contraste --query "critique"
b2g curate tag --tag nucleo --remove --ids W2900000002
b2g read list --tag nucleo
b2g build --tag nucleo                                  # redes solo con esa capa
```

### Con agente (semiautomático)

```text
Ayúdame a curar este corpus. Para cada paper, dame una recomendación:

Criterios:
- rejected si: título fuera de [TU TEMA], no hay métodos claros, es un duplicado
- undecided si: texto completo no disponible, relevancia media
- accepted si: relevancia alta, aporta al estado del arte

Paper 1:
- Título: "Multilingual Search in Social Networks"
- Año: 2015
- Resumen: "We propose a method..."
- Tu recomendación: ?

[Y así con los demás...]
```

El agente propone; tú tomas la decisión final.

---

## Paso 4 — Aplica en bib2graph

Cuando termines el CSV con tus decisiones:

```bash
b2g curate apply exports/curacion.csv
```

Solo `id` y `decision` son obligatorias; el resto de columnas se ignora. Se aplica en lote (una sola
transacción) y es idempotente: reimportar el mismo CSV deja el mismo estado. Si trae la columna
`tags`, las etiquetas de cada paper quedan como dice su celda.

### Verificación

```bash
b2g read stats
```

```text
Total papers: 412
Agrupado por: status
  accepted: 245
  rejected: 137
  candidate: 30
```

---

## Paso 5 — Revisa casos atípicos

Después de curar, revisa:

### Papers aceptados más antiguos

```bash
b2g read list --status accepted --sort year    # de más reciente a más antiguo: mira el final
```

¿Son fundacionales o ruido? Si son ruido, recházalos.

### Papers sin resumen

```bash
b2g hydrate --missing abstract --scope accepted --preview
```

Sin resumen hay más riesgo: intenta completarlo con `hydrate` antes de decidir.

### Distribución temporal y por tipo de obra

```bash
b2g read stats --group-by year
b2g read stats --group-by type
```

¿El corpus está concentrado en 3 años o distribuido? (Distribuido = más robusto.) ¿Cuántos
preprints quedaron?

---

## Paso 6 — Documenta y congela la curación

Guarda un archivo `CURATION_NOTES.md`:

```markdown
# Curación PRISMA — [Tu tema]

## Decisión tomada: 2024-06-30

### Criterios de Identificación
- Duplicados: b2g curate dedup --apply
- Idioma: inglés y español
- Retractados: 0 encontrados

### Criterios de Cribado
- El título debe mencionar "recuperación de información" O "multilingual"
- El resumen debe proponer un método/enfoque (no solo una reseña)

### Criterios de Elegibilidad
- Texto completo disponible = más peso
- Métodos reproducibles = accepted

### Criterios de Inclusión
- Relevancia media + aporta perspectiva nueva = accepted (etiqueta contraste)
- Relevancia baja = rejected (sin excepciones)

### Resultado
- Comenzamos con: 412 papers
- Rechazados: 137
- Sin decidir (para revisar después): 30
- Aceptados (corpus final): 245

### Nota
Si después encontramos papers clave entre los sin decidir,
los movemos a accepted. La curación es iterativa.
```

Y congela el estado con un **snapshot** (parquet + `manifest.json`, con las etiquetas en
`tags.parquet`):

```bash
b2g snapshot create --label ronda-1-curada
```

Cada snapshot va a su propia subcarpeta de `snapshots/` y **nunca pisa uno anterior**: si la
etiqueta ya existe, el comando falla. Sin `--label`, el nombre es `<AAAAMMDD-HHMMSS>-<hash8>`.

---

## Checklist

- [ ] Revisé el panel de salud (`b2g status`) y resolví duplicados (`b2g curate dedup`)
- [ ] Extraje el corpus a CSV (`b2g curate dump`)
- [ ] Documenté los criterios PRISMA de cada fase
- [ ] Curé: cada paper tiene `decision` (en el CSV o con selectores)
- [ ] Apliqué los cambios: `b2g curate apply exports/curacion.csv`
- [ ] Verifiqué con `b2g read stats`: el corpus final tiene 100–300 papers
- [ ] Documenté las notas de curación y congelé con `b2g snapshot create --label …`

---

## Errores comunes

❌ **"Voy a curar rápido, sin criterios."**  
→ Resultado: decisiones inconsistentes, imposibles de reproducir.

✅ **Documenta los criterios primero; cura después.**

---

❌ **"Si un paper parece remotamente relevante, lo acepto."**  
→ Resultado: corpus con ruido, análisis de redes confuso.

✅ **Sé estricto. Está bien rechazar.**

---

❌ **"La curación es para perfeccionistas."**  
→ La curación define la calidad del análisis que sigue. No es opcional.

✅ **Invierte 2–3 horas aquí y ahorra 10 después.**

---

## Siguiente

Cuando tengas un corpus aceptado y limpio:
- [Guía: Leer las 5 redes](leer-redes.md)
