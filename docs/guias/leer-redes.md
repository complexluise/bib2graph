---
title: Leer las 5 redes — Qué significan
---

# Leer las 5 redes — Qué significan

Después de construir las redes, empiezas a interpretarlas. Cada red responde una pregunta
diferente sobre tu campo. Esta guía: qué mirar en cada una.

!!! info "Alcance"
    - Para alguien que ejecutó `b2g build` y tiene las redes en `networks/`
    - Toma: 1–2 horas (explorando + anotando)
    - Herramienta: Gephi, Cytoscape, o `b2g read top`
    - Salida: entendimiento del campo + anotaciones para la redacción

---

## Las 5 redes que bib2graph construye

bib2graph crea 5 proyecciones del corpus. **No uses las 5: normalmente bastan 2–3.**

```
1. Acoplamiento bibliográfico (papers)
2. Co-citación (papers)
3. Co-autoría (autores)
4. Co-ocurrencia de keywords
5. Colaboración institucional
```

La **más importante es la 1** (Acoplamiento). Empieza ahí.

`b2g build` deja cada red en `networks/<red>/`:

- `network.graphml`: el grafo, con atributos por nodo (título, año, autores, `community`,
  `degree_centrality`…), listo para Gephi o networkx.
- `metrics.json`: métricas de la red (nodos, aristas, densidad, componentes, `avg_clustering`,
  comunidades y la resolución de Louvain).
- `clusters.csv` (solo acoplamiento y co-citación): una fila por comunidad con su tamaño, semillas,
  rango de años y autores más frecuentes.

Por defecto `build` usa el scope `active` (todo menos los rechazados); `--scope accepted` construye
solo con semillas + aceptados, y `--tag nucleo`, solo con una capa de tus etiquetas.

!!! note "Redes densas"
    Con corpus grandes (decenas de miles de papers, cientos de miles de aristas), `build` y
    `read top` terminan en tiempos razonables. Para no tardar horas, `avg_clustering` se **estima**
    por muestreo (determinista, error estándar ≤ 0,0023) cuando la red es muy densa; `metrics.json`
    lo declara en `avg_clustering_method` (`"exact"` o `"approx"`). El resto de métricas y la
    partición en comunidades son exactas.

---

## 1. RED DE ACOPLAMIENTO BIBLIOGRÁFICO

**Pregunta que responde:** ¿Cuáles son los sub-temas del campo?

### Qué es

Dos papers se **acoplan** si citan las mismas referencias.

```
Paper A cita: [Ref 1, Ref 2, Ref 3]
Paper B cita: [Ref 2, Ref 3, Ref 4]

Similitud: comparten 2 referencias
Acoplamiento: fuerte → aparecen cerca en la red
```

### Qué buscas

**Comunidades** (grupos de colores). Cada comunidad = un subtema.

### Cómo interpretarla

| Elemento | Significa |
|----------|-----------|
| **Nodo** | Un paper |
| **Tamaño del nodo** | Grado (con cuántos papers comparte referencias) |
| **Línea entre nodos** | Acoplamiento (comparten referencias) |
| **Color** | Comunidad (detectada por Louvain) |
| **Densidad local** | Subgrupo temático (si hay clusters densos) |

### Preguntas clave

1. **¿Cuántas comunidades ves?** (típicamente 3–8)
   - Pocas (1–2) → campo homogéneo, enfoque único
   - Muchas (10+) → campo fragmentado, múltiples escuelas

2. **¿Qué hace cada comunidad?**
   - Lee los 2–3 papers más centrales de cada comunidad
   - Escribe: "Comunidad 1: Enfoques neurales"

3. **¿Hay comunidades aisladas?**
   - Sí → campo fragmentado, sin diálogo
   - No → comunidades conectadas, debate activo

4. **¿Una comunidad domina?**
   - Sí → tendencia clara, escuela hegemónica
   - No → equilibrio de enfoques

### Tip: Extrae los papers clave de cada comunidad

Con CLI:

```bash
b2g read top --kind bibliographic_coupling --top 20
```

Esto te da los 20 papers más centrales de toda la red (mayor `degree_centrality`). Son buenas
"referencias canónicas". `read top` no necesita un `build` previo: recomputa la red al leer.

Para leer **por comunidad**, `--by-community` agrega el top `--k` de cada comunidad (de 2 nodos o
más), ordenado por `intra_community_pagerank` (la centralidad **dentro** de su comunidad):

```bash
b2g read top --by-community --k 3
```

```text
Por comunidad (bibliographic_coupling, partición: build) — top 3 por intra_community_pagerank:
  Comunidad 0 (142 nodos):
    W2900000001  pr=0.0412  Cross-lingual dense retrieval for low-resource languages
    W2800000002  pr=0.0371  Multilingual query expansion with word embeddings
    W2700000003  pr=0.0299  …
  Comunidad 1 (87 nodos):
    …
  (12 comunidades de un solo nodo omitidas)
```

Si el último `b2g build` está al día, usa **su** partición (`partición: build`), la misma que sale en
los exports; si no, la recomputa (`partición: recomputed`). Así el número de comunidad coincide con
el de `nodos.csv`, el GraphML y el Arrow.

Con Gephi:

1. Abre `networks/bibliographic_coupling/network.graphml` en Gephi
2. Colorea por el atributo `community`
3. Ordena los nodos por `degree_centrality` o `intra_community_pagerank`
4. Anota los 3 primeros de cada comunidad

---

## 2. RED DE CO-CITACIÓN

**Pregunta que responde:** ¿Qué trabajos lee el campo en conjunto? ¿Cuáles son los más influyentes?

### Qué es

Dos papers se **co-citan** si otros papers los citan juntos.

```
Citante X cita a: [Semilla1, Semilla2, Semilla5]
Citante Y cita a: [Semilla1, Semilla2]

Semilla1 y Semilla2 se co-citan 2 veces
→ el campo las lee como parte de la misma conversación
```

En bib2graph los nodos son **tus semillas**, y el peso de cada arista es cuántos citantes comparten.
Necesita los citantes de cada semilla (`cited_by_id`), que llegan con un
`b2g chain --direction forward` (o `both`) o con la pasada `cited_by` de `b2g build` cuando hay papers
aceptados. Si no están, `read top` devuelve el bloque de co-citación vacío con el comando que lo
arregla.

### Qué buscas

**Papers que actúan como "hubs" de la red.** Estos son influyentes.

### Cómo interpretarla

| Elemento | Significa |
|----------|-----------|
| **Nodo** | Un paper |
| **Tamaño del nodo** | Grado (con cuántas otras semillas se co-cita) |
| **Línea fuerte** | Frecuentemente citados juntos |
| **Hub central** | Paper/autor/trabajo canónico |

### Preguntas clave

1. **¿Hay un hub central claro?**
   - Sí → hay un "clásico" que todos citan
   - No → múltiples referencias, no hay consenso

2. **¿Qué papers están en el hub?**
   - Anota: estos son obligatorios para tu estado del arte
   - Léelos: dan el contexto de la escuela

3. **¿Hay papers recientes en el hub?**
   - Sí → el campo evoluciona, hay nuevas referencias
   - No → campo estancado, solo cita clásicos antiguos

4. **¿Qué autores o labs aparecen repetidamente?**
   - Estos son actores clave del campo

### Comparación Acoplamiento vs. Co-citación

| Aspecto | Acoplamiento | Co-citación |
|--------|---|---|
| **Responde** | ¿Sub-temas (presente)? | ¿Influentes (pasado)? |
| **Densidad** | Más densa | Más dispersa |
| **Utilidad** | Entender estructura actual | Entender genealogía intelectual |
| **Nodos** | Papers de tu corpus | Tus semillas |
| **Insumo** | Referencias (`references_id`) | Citantes (`cited_by_id`, forward) |

`b2g read top --kind cocitation` lista los pares más co-citados con su título. Para la base intelectual
que tu corpus cita pero no incorporó, usa `b2g read refs --top 20` (ver
[la guía de forrajeo](forrajeo.md#paso-4-mira-la-base-intelectual-backward)).

---

## 3. RED DE CO-AUTORÍA

**Pregunta que responde:** ¿Quiénes trabajan juntos? ¿Dónde están los equipos?

### Qué es

Dos autores están conectados si **firman juntos** al menos un paper.

### Qué buscas

**Clusters de autores que colaboran persistentemente.**

### Cómo interpretarla

| Elemento | Significa |
|----------|-----------|
| **Nodo** | Un autor |
| **Línea** | Colaboración (escribieron juntos) |
| **Cluster** | Equipo o laboratorio |
| **Tamaño del nodo** | Productividad (cuántos papers) |

### Preguntas clave

1. **¿Hay equipos cohesivos (clusters densos)?**
   - Sí → campos maduros, labs establecidos
   - No → trabajo más individual o colaboraciones puntuales

2. **¿Qué autores aparecen en múltiples equipos (hubs)?**
   - Estos son "conectores" entre grupos

3. **¿Hay colaboración internacional?**
   - Sí → campo globalizado
   - No → investigación regional/aislada

### Tip: Menos importante que Acoplamiento

La co-autoría es útil, pero secundaria. Si tienes poco tiempo, **prioriza Acoplamiento + Co-citación.**

---

## 4. RED DE CO-OCURRENCIA DE KEYWORDS

**Pregunta que responde:** ¿Qué términos se usan juntos? ¿Cuál es el vocabulario del campo?

### Qué es

Dos keywords **co-ocurren** si aparecen en el mismo paper (sus `keywords_id`; con
`b2g build --thesaurus`, ya unificadas entre idiomas).

### Qué buscas

**Clusters de vocabulario.**

### Preguntas clave

1. **¿Qué keywords son centrales?** (muchas conexiones)
   - Definen el núcleo del campo

2. **¿Qué keywords son periféricas?** (pocas conexiones)
   - Definen subespecialidades

3. **¿Hay vocabulario que esperabas pero no aparece?**
   - Eso es un hueco de investigación

---

## 5. RED DE COLABORACIÓN INSTITUCIONAL

**Pregunta que responde:** ¿Qué universidades/labs colaboran?

### Qué es

Dos instituciones **colaboran** si sus investigadores firman papers juntos.

### Preguntas clave

1. **¿Hay universidades dominantes?** (muchos papers)
2. **¿Hay colaboración: local, regional, global?**
3. **¿Qué instituciones lideran?** (grado más alto)

---

## Flujo recomendado de lectura

1. **Acoplamiento primero** (20 min)
   - Entiende sub-temas
   - Anota comunidades

2. **Co-citación después** (20 min)
   - Identifica papers canónicos
   - Anótalos como "obligatorios"

3. **Co-autoría opcional** (10 min si tienes tiempo)
   - Entiende quién trabaja con quién

4. **Keywords + Instituciones (sáltalas si no tienes tiempo)**

---

## Qué documentar

Mientras lees, crea una tabla:

```markdown
# Lectura de Redes

## Acoplamiento Bibliográfico

| Comunidad | Keywords | Top Papers | Tensión |
|-----------|----------|-----------|---------|
| Enfoque A | [kw1, kw2] | [Paper1, Paper2] | vs. Enfoque B: diferencia en [aspecto] |
| Enfoque B | [kw3, kw4] | [Paper3, Paper4] | vs. Enfoque A: diferencia en [aspecto] |

## Co-citación

| Paper Canónico | Autores | Año | Por qué influyente |
|---|---|---|---|
| "Seminal Work..." | Ejemplo et al. | 2005 | Define el paradigma |

## Notas

- Comunidad 1 y 2 no se conectan → hay un debate abierto
- Keyword "X" está ausente → hueco de investigación
```

---

## Comparar proveedores

¿El mapa cambia si los datos vienen de Semantic Scholar en vez de OpenAlex? Una misma investigación
guarda un **carril por proveedor**. Sembrar con `--source s2` llena el carril `s2` y no toca lo que
ya tienes de `openalex`. No hay una vista que mezcle los dos: se compara con **dos builds**.

```bash
# 0. Partes de una investigación openalex con su red ya construida en networks/
#    (b2g build). Para sembrar en S2 necesitas S2_API_KEY en el entorno.

# 1. Siembra el carril s2 con la misma pregunta. En S2 la ecuación va tal cual, sin traducir
#    (ver la nota en la guía de ecuación). Forrajear también es opcional.
b2g seed --source s2 --equation "…"
b2g chain --source s2

# 2. Construye la red de s2 en OTRO directorio: sin --out-dir pisaría networks/.
b2g build --source s2 --out-dir networks-s2

# 3. Compara.
b2g status --json                 # data.providers = {"openalex": N, "s2": M}
b2g read top --source openalex    # centrales de cada carril (recomputa, no necesita build)
b2g read top --source s2
```

Después abre `networks/<red>/network.graphml` y `networks-s2/<red>/network.graphml` en Gephi, o
compara los `metrics.json`. `b2g read stats --group-by provider` cuenta los papers de todos los
carriles. Preguntas que vale la pena hacerse: ¿aparecen las mismas comunidades?,
¿qué papers centrales están en un carril y no en el otro?, ¿cuántos papers trae cada proveedor?

Qué tienes que saber:

- **La curación viaja entre carriles solo si el paper tiene DOI.** Lo que aceptaste o rechazaste en
  `openalex` vale también en `s2` para el mismo DOI. Los papers sin DOI tienen un id distinto en cada
  proveedor y no heredan tu decisión: hay que curarlos en el carril `s2`
  (`b2g curate dump --source s2`).
- **`status` y `export` solo miran `networks/`.** La red de `networks-s2/` no se revisa por staleness
  y `export --format arrow --source s2` no la puede embeber. Si exportas el carril `s2` con la red de
  `openalex` en `networks/`, el comando falla (exit 2). En ese caso usa `--no-network`, o construye `s2`
  sobre `networks/` (eso reemplaza la red de `openalex` hasta tu próximo `b2g build`).
- **Un Arrow del carril `s2` no trae ids OpenAlex** (`W…`): `export` lo avisa. Coordina con quien lo
  vaya a consumir.
- **El ciclo es de la investigación.** Sembrar `s2` después de un `build` cuenta como una ronda nueva
  en `status`.
- **DOAJ solo da redes sin citas.** El carril `doaj` se siembra igual (`b2g seed --source doaj …`,
  query en sintaxis Lucene) pero no se forrajea: `b2g chain --source doaj` falla. En
  `b2g build --source doaj --out-dir networks-doaj`, acoplamiento y co-citación quedan vacías, y el
  build lo avisa con un solo warning. Las de coautoría y keywords salen con aristas. Las keywords son
  las que cargó cada revista, normalizadas a minúsculas, y no conceptos de un vocabulario controlado
  como en OpenAlex, así que espera más variantes del mismo término (un thesaurus con `--thesaurus`
  ayuda a unirlas). La de instituciones sale vacía. `b2g status --source doaj` ya no ofrece `chain`
  y recomienda `build`. Con DOAJ comparas **quién escribe y sobre qué**, no quién cita a quién.

Detalle del contrato: [Contratos detallados · `--source`](../API.md).

---

## Checklist

- [ ] Abrí Acoplamiento en Gephi o la leí con `b2g read top`
- [ ] Identifiqué 3–5 comunidades y las nombré
- [ ] Extraje los 2–3 papers clave de cada comunidad (`b2g read top --by-community --k 3`)
- [ ] Abrí Co-citación, identifiqué papers canónicos
- [ ] Documenté en una tabla: comunidades + papers clave
- [ ] Identifiqué 2–3 tensiones entre comunidades

---

## Siguiente

Con las redes entendidas, estás listo para redactar:
- [Guía: Del corpus al reporte](reporte.md)
