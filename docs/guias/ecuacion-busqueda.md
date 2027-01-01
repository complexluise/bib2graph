---
title: Cómo armar una ecuación de búsqueda que NO trae basura
---

# Cómo armar una ecuación de búsqueda que NO trae basura

Una **ecuación de búsqueda** es cómo le dices a OpenAlex exactamente qué buscar.
Si la haces mal, traes 50.000 papers. Si la haces bien, traes 200 relevantes.

Esta guía es una receta para llegar a una ecuación acotada, calibrada y sin ruido.

!!! info "Alcance"
    - Para alguien que tiene una pregunta de investigación clara
    - Toma: 30 minutos de escritura + calibración
    - Herramienta: lápiz y papel, bib2graph (`b2g seed --preview`), un agente opcional

!!! tip "Antes de sembrar: API key de OpenAlex"
    Cuando pases de calibrar la ecuación a sembrar con `b2g seed`, conviene tener configurada tu
    **API key de OpenAlex** (`OPENALEX_API_KEY`) y pasar `--email` para el polite pool: sin eso, el
    tier gratis se agota y aparecen errores `429` o `401` (`AUTH_OR_QUOTA`). Sin key, bib2graph lo
    avisa una vez por comando. Cómo configurarla:
    [Quickstart → consigue tu API key](../getting-started/quickstart.md#antes-de-empezar-consigue-tu-api-key-de-openalex).

!!! note "Esta guía asume OpenAlex (el proveedor por defecto)"
    Si tu investigación usa Semantic Scholar (`b2g init <nombre> --source s2`), la ecuación se manda
    **tal cual, sin traducción**, con la sintaxis de búsqueda de S2. Ahí no aplican `--exclude`,
    `--type`/`--language`, `--min-year`/`--max-year` ni `--native`: si los pasas, el comando falla con
    un error que lo explica, no los ignora. `b2g seed --preview --source s2 --equation "…"` muestra la
    query exacta sin gastar red (sin universo: medirlo es solo de OpenAlex). Para sembrar en S2
    necesitas `S2_API_KEY` en el entorno. También puedes sembrar S2 **junto** a OpenAlex en la misma
    investigación (`b2g seed --source s2 …`): cada proveedor tiene su carril. Ver
    [Comparar proveedores](leer-redes.md#comparar-proveedores). Detalle en
    [Contratos detallados](../API.md).

!!! note "DOAJ: otra sintaxis, y los filtros WoS no aplican"
    DOAJ (`--source doaj`) indexa revistas de acceso abierto y es fuerte en español y portugués.
    No pide key. Su búsqueda usa sintaxis **Elasticsearch/Lucene**, no la de WoS que enseña esta
    guía: los campos se nombran (`bibjson.title:"pensamiento complejo"`) y los operadores van en
    mayúscula (`AND`, `OR`, `NOT`). bib2graph manda la ecuación **tal cual,
    sin traducir**. Por eso no aplican `--exclude`, `--type`/`--language`, `--min-year`/`--max-year` ni `--native`
    (fallan con un error que lo explica). Las exclusiones se escriben dentro de la query con `NOT`.
    Si la sintaxis es inválida, DOAJ la rechaza y `b2g seed` termina con exit 2. `--preview` muestra
    la query pero no la valida.

    DOAJ **solo siembra**: no tiene citas, así que `b2g chain --source doaj` falla. Los carriles no
    se mezclan: lo que sembraste en DOAJ no se forrajea desde `openalex`. Si quieres el grafo de
    citas, siembra la misma pregunta también en `openalex` o `s2`. Muchos artículos de DOAJ no traen
    DOI, y esos no se cruzan con los de otro proveedor. Ver
    [Comparar proveedores](leer-redes.md#comparar-proveedores).

---

## Antes de empezar: afina tu pregunta

Una ecuación acotada sale de una **pregunta acotada**. Si partes de un tema
genérico, la ecuación va a ser genérica también.

❌ *"Inteligencia artificial"*: demasiado genérico. ¿Qué aspecto? ¿Qué dominio?

✅ *"¿Cómo se aborda el problema de alineación de valores en modelos de
lenguaje grandes, y cuáles son las tensiones entre eficiencia computacional
y robustez ética entre 2020 y hoy?"*

**Checklist de tu pregunta:**

- [ ] **¿Específica?** ¿Puedes reducirla a 4–6 palabras clave?
- [ ] **¿Temporal?** ¿Hay un rango de años relevante? (5–10 años suele ser ideal).
- [ ] **¿Acotada?** ¿Esperas 50 papers, 500, 5000?
- [ ] **¿Contestable?** ¿Puedes responderla buscando en artículos científicos?

### Ejemplo: de tema a pregunta

**Tema inicial:** "Métodos de recuperación de información."

**Pregunta después del refinamiento:**
> ¿Cuáles son los enfoques dominantes para recuperación de información en
> contextos multilingües, cuáles son sus tensiones (vocabulario vs. semántica,
> eficiencia vs. precisión), y cuáles son los huecos sin explorar entre 2015
> y 2024?

Eso es buscable, acotado y con una tensión clara: ya está lista para el Paso 1.

---

## La estructura de una ecuación

```
(concepto_A1 OR concepto_A2 OR concepto_A3)
AND (concepto_B1 OR concepto_B2)
AND (concepto_C1 OR concepto_C2)
```

**Cada paréntesis = un concepto central de tu pregunta.**
**Dentro del paréntesis = sinónimos unidos por OR.**
**Entre paréntesis = AND (todos deben estar presentes).**

bib2graph envía la ecuación a OpenAlex dentro de `title_and_abstract.search:(…)`: busca en título y
resumen, y los términos sueltos se combinan en AND, así que **más términos = menos resultados**.
Escribe las frases de varias palabras **entre comillas** (`"information retrieval"`); sin comillas,
cada palabra cuenta por separado.

### Ejemplo real

**Tu pregunta:** "¿Cómo se abordan los problemas de recuperación de información
en contextos multilingües?"

**Desglose en 3 conceptos:**

1. **Concepto A (la tarea):** recuperación de información, IR, search, retrieval
2. **Concepto B (la restricción):** multilingual, cross-lingual, polyglot, language-independent
3. **Concepto C (el tipo de artefacto):** method, approach, framework, system, architecture

**Tu ecuación:**

```
("information retrieval" OR IR OR search OR retrieval)
AND (multilingual OR cross-lingual OR language-independent OR polyglot)
AND (method OR approach OR framework OR system)
```

---

## Paso 1 — Identifica 3 conceptos clave

Desde tu pregunta de investigación, extrae **3 dimensiones**:

| Pregunta | Concepto A | Concepto B | Concepto C |
|----------|-----------|-----------|-----------|
| ¿Cómo se abordan problemas de IR en contextos multilingües? | IR/recuperación | Multilingüe | Métodos/enfoques |
| ¿Cuál es el estado del arte en alineación de valores en LLMs? | Alineación/alignment | LLM/lenguaje grande | Enfoques/métodos |
| ¿Qué métodos existen para detección de fake news en redes sociales? | Fake news/desinformación | Redes sociales/social media | Detección/identificación |

**Checklist:**

- [ ] ¿Cada concepto es una dimensión clara de mi pregunta?
- [ ] ¿Están en orden de especificidad (A = más genérico, C = más acotado)?
- [ ] ¿Me falta un cuarto concepto que quite mucho ruido?

---

## Paso 2 — Genera sinónimos para cada concepto

Para cada concepto, escribe **2–4 sinónimos** que un paper podría usar.

### Truco: búsqueda rápida

Haz un `b2g seed --equation '<un término>' --preview` por concepto (o búscalo en Google Scholar).
Mira los títulos del top 10: ¿qué palabras ves repetidas?

### Ejemplo

**Concepto A (IR):**
- information retrieval ✓
- information seeking ✓
- search ✓
- retrieval ✗ (demasiado genérico, traería biología)

**Concepto B (Multilingüe):**
- multilingual ✓
- cross-lingual ✓
- language-agnostic ✓
- polyglot ✓

**Concepto C (Métodos):**
- method ✓
- approach ✓
- framework ✓
- system ✓
- algorithm ✗ (muy específico, traería solo papers de algoritmos)

---

## Paso 3 — Arma la ecuación

Copia el template:

```
(concepto_A1 OR concepto_A2 OR concepto_A3)
AND (concepto_B1 OR concepto_B2)
AND (concepto_C1 OR concepto_C2)
```

Reemplaza con tus sinónimos:

```
("information retrieval" OR "information seeking" OR search)
AND (multilingual OR cross-lingual)
AND (method OR approach OR framework)
```

---

## Paso 4 — Calibra antes de sembrar (esto es crítico)

**Nunca** siembres una ecuación sin calibrarla. Primero mide el universo **sin sembrar**; después
trae una muestra pequeña y revisa los títulos.

### Medir el universo con `--preview`

`b2g seed --preview` no escribe nada (ni siquiera necesita un workspace): muestra la query
traducida, el **universo** (`meta.count`, cuántos papers hay en OpenAlex para esa ecuación), los
conteos **desde** cada año de corte y el **top 10 por citas**.

```bash
b2g seed --equation '"information retrieval" AND (multilingual OR cross-lingual)' \
  --preview --windows 2015,2020
```

Salida de ejemplo (los números dependen del día en que consultes OpenAlex):

```text
[preview] Query que se ejecutaría: title_and_abstract.search:("information retrieval" AND (multilingual OR cross-lingual))
[preview] Los términos van en AND: agregar términos reduce los resultados. No se sembró nada ni se tocó el corpus.
[preview] Universo (meta.count): 3184 · --max-results: 200
[preview] Por ventana: desde 2015: 1902 · desde 2020: 1107
[preview] Top 10 por citas:
   1. (2019, 1520 citas, en) Cross-lingual Language Model Pretraining — W2970000001
   2. (2018, 640 citas, en) … — W2800000002
   …
Advertencia: El universo (3184) supera --max-results (200): sembrar traería una muestra de 200. …
```

- **`--windows 2015,2020`**: años de corte para los conteos "desde AÑO" (por defecto, hace 10 y hace
  5 años).
- **`--type`** y **`--language`** (repetibles o separados por coma) acotan por **tipo de obra** y
  **idioma** (ISO 639-1): `--type article,preprint --language es,pt`. Valen igual al sembrar.
- **`--min-year`/`--max-year`** fijan el rango de publicación; **`--exclude "<término>"`** (repetible)
  agrega `AND NOT` dentro de la búsqueda.
- **`--offline`**: solo traduce la ecuación, sin consultar el universo (útil sin red).

Si el universo supera `--max-results` (200 por defecto), la siembra es una **muestra** (los primeros
que devuelve OpenAlex) y `seed` lo avisa: acota la ecuación o sube `--max-results`.

### Comparar variantes con `--batch`

Con `--batch` mides varias ecuaciones de una vez. El archivo es un TSV con encabezado cuyas columnas
son campos de `equation.yaml`: `query` es obligatoria; `label`, `types`, `languages`, `min_year`,
`max_year`, `exclude`, `native` y `max_results` son opcionales. Las listas van separadas por `|`, y
una celda vacía o `-` toma el valor del flag del CLI (o el default). `#` comenta una línea.

```text
label	query	languages
A1	"information retrieval" AND multilingual	-
A2	("information retrieval" OR "information seeking") AND (multilingual OR cross-lingual)	-
ES1	"recuperación de información" AND multilingüe	es|pt
```

```bash
b2g seed --preview --batch ecuaciones.tsv --windows 2015,2020
```

```text
[preview] 3 ecuaciones (no se sembró nada).
  A1   T=1204  2015+=702  2020+=388  (> --max-results)
  A2   T=3310  2015+=1985  2020+=1150  (> --max-results)
  ES1  T=41  2015+=27  2020+=15
```

`T` es el universo de cada ecuación. `--batch` solo existe con `--preview`: sembrar en lote no existe,
se siembra una ecuación a la vez.

### Etiquetar cada bloque con `--label`

Si tu pregunta tiene varios bloques (pilares, idiomas, subtemas), siembra cada ecuación con
`--label <bloque>`. La etiqueta se guarda con la ecuación y luego ves qué bloque trajo cada paper:

```bash
b2g seed --equation '"information retrieval" AND multilingual' --label A1
b2g seed --equation '"recuperación de información" AND multilingüe' --label ES1 --language es,pt
b2g read stats --group-by label
```

Con `--native` escribes el filtro completo de OpenAlex tal cual; los años, `--type` y `--language` se
agregan igual, y `--exclude` no se combina (escribe el `AND NOT` dentro de tu `.search`).

### Revisar una muestra

Cuando el universo tiene un tamaño razonable, trae una muestra pequeña en un workspace de prueba:

```bash
b2g init test-ecuacion
cd test-ecuacion
b2g seed --equation '<tu ecuación>' --max-results 50
b2g read list --sort cited_by_count --limit 20
```

### Con agente

```text
Calibra esta ecuación en bib2graph con b2g seed --preview (sin sembrar):
[TU ECUACIÓN]
Dime el universo, los conteos por ventana y el top 10. ¿Todos tienen relación directa con [TU TEMA]?
```

### Revisa los títulos

```
✓ "Multilingual Information Retrieval: A Cross-lingual Approach"
✓ "Polyglot Search Methods for Heterogeneous Document Collections"
✓ "Language-agnostic Retrieval in Multilingual Corpora"

✗ "Semantic Retrieval Algorithms" (no menciona multilingüe)
✗ "Social Media Search Optimization" (no es recuperación de info)
```

---

## Paso 5 — Ajusta según el ruido

### Si trae MUY POCO (<50 papers)

**Abre la ecuación:**

- Quita un `AND` o reemplázalo por `OR`.
- Agrega más sinónimos a cada concepto.
- Usa palabras más genéricas.

```
Antes:   ("information retrieval") AND (multilingual) AND (method)
Después: ("information retrieval" OR search) AND (multilingual OR cross-lingual)
         [quitamos el tercer AND]
```

### Si trae MUCHO (>1000 papers)

**Cierra la ecuación:**

- Agrega un cuarto concepto o un `AND NOT` que excluya ruido (`--exclude`).
- Usa sinónimos más específicos.
- Agrega delimitadores temporales (`--min-year`/`--max-year`), de tipo (`--type`) o de idioma
  (`--language`).

```
Antes:   ("information retrieval") AND (multilingual)
Después: ("information retrieval") AND (multilingual)
         AND (method OR framework) AND NOT ("machine translation")
         [añadimos Concepto C + exclusión]
```

### Si trae RUIDO sistemático

Si ves que muchos papers son sobre "X" pero no te importan, exclúyelos:

```
AND NOT ("machine translation" OR "neural machine translation")
AND NOT ("social media" OR "sentiment analysis")
```

o, desde el CLI, `--exclude "machine translation" --exclude "sentiment analysis"`.

Vuelve al Paso 4 y compara el universo antes y después de cada ajuste.

---

## Paso 6 — Documenta tu decisión

**Importante:** guarda tu ecuación final CON comentarios. Lo más reproducible es un
`equation.yaml` versionado junto a tu investigación (`b2g seed --spec equation.yaml`), con tus notas
como comentarios:

```yaml
# Pregunta: ¿Cómo se abordan problemas de IR en contextos multilingües?
# Rango: 2015–2024 (últimos 10 años)
# Objetivo: ~250 papers, sensibilidad alta
# Concepto A: IR (recuperación, búsqueda)
# Concepto B: Multilingüe (cross-lingual, polyglot)
# Concepto C: Métodos/enfoques (no solo algoritmos teóricos)
# Exclusión: machine translation (tema relacionado pero diferente)
equation:
  label: A2
  query: >-
    ("information retrieval" OR "information seeking" OR search)
    AND (multilingual OR cross-lingual OR language-agnostic OR polyglot)
    AND (method OR approach OR framework OR system)
  exclude: ["machine translation", "neural translation"]
  min_year: 2015
  max_year: 2024
```

La ecuación queda registrada también en el store: cada siembra guarda la ecuación cruda y sus
parámetros con los papers que trajo.

---

## Otras formas de sembrar

No todo empieza con una ecuación. Si ya tienes papers o autores de referencia, `seed` tiene modos
para eso (solo OpenAlex, salvo `--from-bib`). Todos aceptan `--preview` para ver qué pasaría sin
escribir.

- **Una lista de referencias** (`--from-list`): un `.txt` con una referencia por línea (DOI, arXiv,
  id de OpenAlex o una cita libre) o un `.csv`/`.tsv` con columnas `doi`, `arxiv`, `openalex_id`,
  `title`, `year`, `author` o `citation`. Cada entrada se resuelve por identificador o, si es una
  cita libre, por título y año con una confianza mínima (`--min-confidence`, default 0.85). Lo que no
  se resuelve se reporta y no se siembra.

    ```bash
    b2g seed --from-list referencias-clave.txt --preview
    b2g seed --from-list referencias-clave.txt --label canon
    ```

- **Las obras de un grupo de autores** (`--authors`): un roster `.csv`/`.tsv` con columnas
  `openalex_id`, `orcid` y `name` (o un `.txt` con uno por línea). Los ORCID se resuelven solos; un
  nombre sin id **no** se siembra: bib2graph lista candidatos (ORCID, afiliación, número de obras)
  para que escribas el id correcto en el roster.
- **Las obras de una institución** (`--institution`): un ROR (`0abcdef12` o
  `https://ror.org/0abcdef12`) o un id `I…` de OpenAlex, repetible. Combinado con `--authors`, se
  intersectan.

    ```bash
    b2g seed --authors roster.csv --min-year 2010 --preview
    b2g seed --institution 0abcdef12 --type article --min-year 2018
    ```

- **Un archivo BibTeX** (`--from-bib`, requiere el extra `[bibtex]`): sin red deja un corpus de
  solo metadatos; con `--resolve` busca cada DOI en OpenAlex para poder forrajear y construir redes.

## Completar lo que falta: `b2g hydrate`

Algunos papers llegan incompletos (sin resumen, sin referencias, sin tipo de obra), por ejemplo tras
un `--from-bib` o en un corpus creado con una versión anterior. `hydrate` busca cada paper en OpenAlex
por su `source_id` (o por DOI) y **solo rellena lo vacío**: nunca pisa un valor ni cambia la curación.

```bash
b2g hydrate --preview                      # qué falta, qué se puede buscar y cuántas requests costaría
b2g hydrate --missing abstract,references  # solo esos campos
b2g hydrate --missing type,cited_by_count  # tipo de obra y citas globales
b2g hydrate --budget 20                    # como máximo 20 requests (100 papers cada una)
```

Con `--budget`, lo que no entra queda para la próxima corrida: vuelve a ejecutar el mismo comando
para seguir. `--scope` elige qué papers hidratar (`active` por defecto: todo menos los rechazados).

---

## Checklist final

- [ ] Mi ecuación tiene 3–4 conceptos, cada uno con 2–4 sinónimos, y las frases van entre comillas
- [ ] Medí el universo con `b2g seed --preview` (y comparé variantes con `--batch`)
- [ ] El universo cabe en `--max-results` o decidí conscientemente sembrar una muestra
- [ ] Revisé el top 10 y una muestra de títulos
- [ ] Documenté mis decisiones (`equation.yaml` con comentarios, `--label` por bloque)
- [ ] ¿Todos los papers traídos son relevantes? (sin ruido sistemático)

---

## Tip: Interactuar con un agente

Si usas Claude, ChatGPT o similar:

```text
Mi pregunta de investigación es:
[TU PREGUNTA]

Propón una ecuación de búsqueda en OpenAlex/bib2graph:
1. Con 3 conceptos claros (sintaxis: (A1 OR A2) AND (B1 OR B2) AND (C1 OR C2)),
   con las frases de varias palabras entre comillas
2. Con sinónimos relevantes
3. Con exclusiones si hay ruido conocido

Luego, dame el comando exacto para calibrarla sin sembrar:
b2g seed --equation '[tu_ecuacion]' --preview
```

El agente propone, tú calibras. Esto es más rápido que hacerlo solo. La skill `bib2graph`
(`b2g skill add`) ya sigue este flujo de calibrar antes de sembrar.

---

## Siguiente

Cuando tu ecuación traiga papers relevantes sin ruido:
- [Guía: ¿Expando el corpus? (Forrajeo)](forrajeo.md)
- [Guía: Curación PRISMA paso a paso](curacion-prisma.md)
