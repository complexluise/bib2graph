---
title: Cómo armar una ecuación de búsqueda que NO trae basura
---

# Cómo armar una ecuación de búsqueda que NO trae basura

Una **ecuación de búsqueda** es cómo le dices a OpenAlex exactamente qué buscar.
Si la haces mal, traes 50.000 papers. Si la haces bien, traes 200 relevantes.

Esta guía es una receta para llegar a una ecuación acotada, testeada, sin ruido.

!!! info "Alcance"
    - Para alguien que tiene una pregunta de investigación clara
    - Toma: 30 minutos de escritura + testing
    - Herramienta: lápiz/papel, OpenAlex (o bib2graph), un agente opcional

!!! tip "Antes de sembrar: API key de OpenAlex"
    Cuando pases de testear la ecuación a sembrar con `b2g seed`, conviene tener configurada tu
    **API key de OpenAlex** (`OPENALEX_API_KEY`) y pasar `--email` para el polite pool — sin eso, el
    tier gratis se agota y aparecen errores `429` o `401` (`AUTH_OR_QUOTA`). Cómo hacerlo:
    [Quickstart → conseguí tu API key](../getting-started/quickstart.md#antes-de-empezar-consegui-tu-api-key-de-openalex).

!!! note "Esta guía asume OpenAlex (el proveedor por defecto)"
    Si tu investigación usa Semantic Scholar (`b2g init <nombre> --source s2`), la ecuación se manda
    **tal cual, sin traducción**, con la sintaxis de búsqueda de S2. Ahí no aplican `--exclude`, `--type`/`--language`,
    `--min-year`/`--max-year` ni `--native`: si los pasás, el comando falla con un error que lo
    explica, no los ignora. `b2g seed --preview --source s2 --equation "…"` muestra la query exacta
    sin gastar red. Para sembrar en S2 necesitás `S2_API_KEY` en el entorno. También podés sembrar
    S2 **junto** a OpenAlex en la misma investigación (`b2g seed --source s2 …`): cada proveedor
    tiene su carril. Ver [Comparar proveedores](leer-redes.md#comparar-proveedores). Detalle en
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
    se mezclan: lo que sembraste en DOAJ no se forrajea desde `openalex`. Si querés el grafo de
    citas, sembrá la misma pregunta también en `openalex` o `s2`. Muchos artículos de DOAJ no traen
    DOI, y esos no se cruzan con los de otro proveedor. Ver
    [Comparar proveedores](leer-redes.md#comparar-proveedores).

---

## Antes de empezar: afina tu pregunta

Una ecuación acotada sale de una **pregunta acotada**. Si partes de un tema
genérico, la ecuación va a ser genérica también.

❌ *"Inteligencia artificial"* — demasiado genérico. ¿Qué aspecto? ¿Qué dominio?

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

Eso es buscable, acotado, y con una tensión clara — ya listo para el Paso 1.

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

### Ejemplo real

**Tu pregunta:** "¿Cómo se abordan los problemas de recuperación de información
en contextos multilingües?"

**Desglose en 3 conceptos:**

1. **Concepto A (la tarea):** recuperación de información, IR, search, retrieval
2. **Concepto B (la restricción):** multilingual, cross-lingual, polyglot, language-independent
3. **Concepto C (el tipo de artefacto):** method, approach, framework, system, architecture

**Tu ecuación:**

```
(information retrieval OR IR OR search OR retrieval)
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

Abre Google Scholar o bib2graph y busca directamente un término de cada concepto.
Mira los títulos de los primeros 10 papers: ¿qué palabras ves repetidas?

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
(information retrieval OR information seeking OR search)
AND (multilingual OR cross-lingual)
AND (method OR approach OR framework)
```

---

## Paso 4 — TESTEA (esto es crítico)

**Nunca** lances una ecuación sin testear. Primero medí el universo sin sembrar, después trae 50
papers y revisá los títulos.

### Medir antes de sembrar

`--preview` no escribe nada: da el universo (`meta.count`), los conteos desde cada año de corte y
el top 10 por citas. Con `--batch` comparás varias variantes de una vez.

```bash
b2g seed --equation '"policy mix" AND innovation' --preview --windows 2016,2022
b2g seed --equation '"policy mix"' --preview --type article,preprint --language es,pt
b2g seed --preview --batch ecuaciones.tsv
```

`ecuaciones.tsv` lleva encabezado con columnas de `equation.yaml` (`query` obligatoria; `label`,
`types`, `languages`, `min_year`… opcionales; listas con `|`; `-` = vacío):

```text
label	query	languages
A1	"policy mix" OR "instrument mix"	-
ES1	"instrumentos de política"	es|pt
```

Si el universo supera `--max-results`, la siembra es una muestra y `seed` lo avisa. Para ver qué
bloque trajo cada paper, sembrá cada ecuación con `--label <bloque>` y leé
`b2g read stats --group-by label`. Con `--native` escribís el filtro completo de OpenAlex; los
años, `--type` y `--language` se agregan igual, y `--exclude` no se combina (escribí el `AND NOT`
dentro de tu `.search`).

### Con bib2graph CLI

```bash
b2g init test-ecuacion
cd test-ecuacion
b2g seed --equation "tu_ecuacion_aqui" --max-results 50
b2g read list | head -20
```

### Con agente

```text
Ejecuta esta ecuación en bib2graph y trae 50 papers.
Muestra los títulos. ¿Todos tienen relación directa con [TU TEMA]?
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
Antes:  (information retrieval) AND (multilingual) AND (method)
Después: (information retrieval OR search) AND (multilingual OR cross-lingual)
         [sacamos el tercer AND]
```

### Si trae MUCHO (>1000 papers)

**Cierra la ecuación:**

- Agrega un cuarto concepto `AND NOT` que excluya ruido.
- Usa más sinónimos específicos.
- Agrega delimitadores temporales o de dominio.

```
Antes:  (information retrieval) AND (multilingual)
Después: (information retrieval) AND (multilingual)
         AND (method OR framework) AND NOT (machine translation)
         [añadimos Concepto C + exclusión]
```

### Si trae RUIDO sistemático

Si ves que muchos papers son sobre "X" pero no te importan, excluye:

```
AND NOT (machine translation OR neural machine translation)
AND NOT (social media OR sentiment analysis)
```

---

## Paso 6 — Documentá tu decisión

**Importante:** guarda tu ecuación final CON comentarios.

```
# Pregunta: ¿Cómo se abordan problemas de IR en contextos multilingües?
# Rango: 2015–2024 (últimos 10 años)
# Objetivo: ~250 papers, sensibilidad alta

# Concepto A: IR (recuperación, búsqueda)
# Concepto B: Multilingüe (cross-lingual, polyglot)
# Concepto C: Métodos/enfoques (no solo algoritmos teóricos)
# Exclusión: Machine translation (tema relacionado pero diferente)

(information retrieval OR information seeking OR search)
AND (multilingual OR cross-lingual OR language-agnostic OR polyglot)
AND (method OR approach OR framework OR system)
AND NOT (machine translation OR neural translation)
```

---

## Checklist final

- [ ] Mi ecuación tiene 3–4 conceptos, cada uno con 2–4 sinónimos
- [ ] Testeé con 50 papers y revisé títulos
- [ ] Entre 100–500 papers traídos (ajusté si estaba fuera de rango)
- [ ] Documenté mis decisiones (para reproducibilidad)
- [ ] ¿Todos los papers traídos son relevantes? (sin ruido sistemático)

---

## Tip: Interactuar con un agente

Si usas Claude, ChatGPT o similar:

```text
Mi pregunta de investigación es:
[TU PREGUNTA]

Propón una ecuación de búsqueda en OpenAlex/bib2graph:
1. Con 3 conceptos claros (sintaxis: (A1 OR A2) AND (B1 OR B2) AND (C1 OR C2))
2. Con sinónimos relevantes
3. Con exclusiones si hay ruido conocido

Luego, dame el comando exacto para testear:
b2g seed --equation "[tu_ecuacion]" --max-results 50
```

El agente genera, tú testeas. Esto es más rápido que hacerlo solo.

---

## Siguiente

Cuando tu ecuación traiga papers relevantes sin ruido:
- [Guía: ¿Expando el corpus? (Forrajeo)](forrajeo.md)
- [Guía: Curación PRISMA paso a paso](curacion-prisma.md)
