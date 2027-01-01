---
title: "¿Expando el corpus? — Guía sobre forrajeo"
---

# ¿Expando el corpus? — Cuándo y cómo hacer forrajeo

El **forrajeo** (*chaining*) busca papers que no aparecieron en tu búsqueda inicial siguiendo las
citas de los que sí encontraste. Tiene dos direcciones:

- **Backward** (hacia atrás): las **referencias** que citan tus papers. Es la *base intelectual* del
  campo: los trabajos sobre los que se apoya.
- **Forward** (hacia adelante): los papers que **citan** a tus semillas. Es lo que vino después, y es
  lo que alimenta la red de co-citación.

Esta guía: ¿CUÁNDO hacerlo? ¿CUÁNDO NO? ¿CÓMO sin perderse?

!!! info "Alcance"
    - Para alguien que ya tiene un corpus de siembra (~100–300 papers)
    - Toma: 15 minutos de decisión + 30 min de ejecución
    - Herramienta: bib2graph CLI o agente

---

## Qué es el forrajeo

```
Corpus inicial (semillas):
├─ Paper A
├─ Paper B (cita a X, Y, Z)      ← backward: X, Y, Z
└─ Paper C (citado por P, Q)     ← forward: P, Q

Forrajeo (1 capa):
├─ forward: trae P, Q al corpus como candidatos
└─ backward: registra X, Y, Z (y, si lo pides, los incorpora)
```

**Ventaja:** aumenta la sensibilidad sin ruido (lo nuevo está conectado por citas con lo relevante).
Los candidatos se ordenan por *information scent*: cuántos de tus papers los citan o son citados por
ellos. Es estructura bibliométrica, sin IA.

**Riesgo:** trae papers muy antiguos, de dominios tangenciales o que no aplican. Por eso todo lo
forrajeado entra como **candidato** (`candidate`), nunca como semilla: lo decides tú en la curación.

### Qué hace cada dirección en bib2graph

| | Forward | Backward |
|---|---|---|
| Qué trae | Papers que citan a tus semillas | Referencias de tus papers |
| ¿Entran al corpus? | Sí, como candidatos | No por defecto: se **registran**; con `--materialize` entran como candidatos |
| Para qué sirve | Lo reciente, co-citación | La base intelectual (`b2g read refs`) |
| Costo | Alto (una tanda de requests por cada 50 semillas) | Bajo para registrar; un request por cada 100 referencias al incorporar |

---

## Paso 1 — Decide si forrajear

### Forrajea SÍ si:

✅ Tu tema es **muy específico** (no "machine learning", sino "alineación de valores en LLMs").  
✅ Tu corpus inicial es **pequeño** (<100 papers) y quieres más densidad.  
✅ Buscas **máxima cobertura**: no quieres perderte trabajos clave aunque sean antiguos.  
✅ Quieres la **red de co-citación** (necesita el forward).

### No forrajees si:

❌ Tu tema es **genérico**: el forrajeo podría traer decenas de miles de papers.  
❌ Tu corpus inicial ya es **grande** (>500 papers): probablemente alcanza.  
❌ Necesitas un estado del arte **rápido**: la prueba de concepto sin forrajeo es suficiente.  
❌ El tiempo es crítico: prioriza la curación sobre la expansión.

### Tu decisión

Responde:

1. **¿Es mi tema altamente específico?** Sí/No
2. **¿Mi corpus inicial es < 100 papers?** Sí/No
3. **¿Tengo 1–2 horas extra?** Sí/No

**Si respondiste SÍ a 2+ preguntas → forrajea.**  
**Si respondiste NO a la mayoría → pasa directo a la curación.**

---

## Paso 2 — Estima antes de forrajear

`--preview` estima el crecimiento **sin** traer nada ni tocar el corpus:

```bash
b2g chain --preview
b2g chain --direction backward --preview --materialize --min-scent 2
```

```text
[preview] Dirección: both
[preview] Papers-origen: 180
[preview] Candidatos potenciales: 2450
  backward: 2450
  forward: 0
```

El backward es exacto (sale de las referencias que ya tienes). El forward solo es exacto si un
forward previo ya pobló los citantes; si no, el preview avisa que hace falta pedirlos a la red.

---

## Paso 3 — Ejecuta el forrajeo

### Con CLI

```bash
cd tu-investigacion
b2g chain --direction both --max-candidates 300 --budget 200 --email tu@correo.org
```

!!! tip "API key de OpenAlex"
    El forrajeo hace **muchas** peticiones a OpenAlex (el forward pide los citantes por tandas de
    semillas), así que es donde más rápido chocas con el rate limit. Configura tu **API key**
    (`OPENALEX_API_KEY`) y pasa `--email` para el polite pool antes de forrajear un corpus grande.
    Cómo conseguirla y configurarla:
    [Quickstart → consigue tu API key](../getting-started/quickstart.md#antes-de-empezar-consigue-tu-api-key-de-openalex).

**Opciones principales:**

- `--direction backward|forward|both` (default `both`).
- `--max-candidates N`: tope de candidatos del ranking (sin límite por defecto).
- `--max-citing N`: citantes por semilla en el forward (default 50).
- `--budget N`: tope de llamadas HTTP a OpenAlex. Al agotarse, **para limpio** y reporta lo que hizo.
- `--ids ID1 --ids ID2`, `--top N` o `--scope active|all|accepted|seeds`: forrajea solo desde esos
  papers-origen (mutuamente excluyentes). Sin ninguno, parte de todas las semillas.
- `--since 6m` (o una fecha ISO): forrajeo incremental, solo citantes nuevos desde esa fecha.

Salida de ejemplo:

```text
Candidatos encontrados: 300
Total en corpus: 412
Top candidatos por scent:
  W3000000001: 0.412
  W3000000002: 0.389
  …
Referencias registradas sin incorporar: 2134 (nuevas: 2134)
  Ver las más citadas:  b2g read refs --top 20
  Incorporarlas:        b2g chain --direction backward --materialize --min-scent 2
```

### Si el `--budget` cortó el forward: retomar

Con `--budget`, el forward puede quedar a medias. bib2graph recuerda qué semillas ya quedaron
completas, y **la próxima corrida con los mismos parámetros sigue por las que faltaban**:

```text
Semillas forward: 100 completadas en esta corrida, 0 de corridas anteriores, 80 pendientes
```

```bash
b2g chain --direction forward --budget 200   # retoma por las 80 pendientes
b2g chain --direction forward --restart      # descarta el avance y empieza de cero
```

Cuando todas las semillas quedan completas, la siguiente pasada vuelve a empezar (y refresca los
citantes).

### Con agente

```text
Expande mi corpus con bib2graph:
- Primero estima con b2g chain --preview y dime cuánto crecería.
- Luego forrajea en ambas direcciones con --max-candidates 300 y --budget 200.
- Si el budget corta el forward, retoma en otra corrida.

Muéstrame:
- Cuántos papers nuevos se agregaron
- Rango de años (¿muy antiguos?)
- Las 20 referencias más citadas que no están en el corpus (b2g read refs --top 20)
```

---

## Paso 4 — Mira la base intelectual (backward)

El backward registra las referencias que tu corpus cita pero que **no** están en él. `read refs` las
lista ordenadas por cuántos de tus papers las citan (la misma señal que el *scent* backward) y
resuelve título, año y DOI. Es una lectura: no modifica la biblioteca.

```bash
b2g read refs --top 20
b2g read refs --top 50 --min-count 3 --scope accepted
b2g read refs --no-network     # sin red: ids y los DOI que ya tienes
```

```text
Referencias sin incorporar (scope active): 2134 — top 20
  [ 41]  W1900000001  2003  Cross-language information retrieval
  [ 35]  W1900000002  1999  A language modeling approach to information retrieval
  …

Incorporarlas como candidatas: b2g chain --direction backward --materialize --scope active --min-scent 12
```

Las que aparecen citadas por muchos de tus papers suelen ser clásicos del campo. Para traerlas al
corpus como **candidatas** (no semillas), usa `--materialize` con un tope explícito:

```bash
b2g chain --direction backward --materialize --min-scent 3           # citadas por ≥ 3 papers
b2g chain --direction backward --materialize --max-candidates 100    # las 100 más citadas
```

`--materialize` exige `--min-scent` y/o `--max-candidates` (para no traer miles por accidente) y
cuenta contra `--budget` (un request por cada 100 referencias).

---

## Paso 5 — Revisa lo que trajo

Después de `b2g chain`, **revisa lo nuevo antes de seguir**.

```bash
b2g status                                    # estado del lazo + panel de salud del corpus
b2g read list --candidates --sort cited_by_count --limit 20
b2g read stats --group-by year
```

### Preguntas clave

1. **¿Hay papers muy antiguos (anteriores a 2000)?**
   - Sí → probablemente fundacionales; mantenlos.
   - No → bien, son contemporáneos.

2. **¿Hay grupos temáticos que NO esperabas?**
   - Sí → revisa si son tangenciales (y recházalos luego en la curación).
   - No → buena señal.

3. **¿El tamaño es manejable?**
   - Corpus total < 1000 papers → adelante.
   - Corpus total > 2000 papers → considera acotar (abajo).

---

## Paso 6 — Ajusta si hace falta

### Si trajo MUY POCO (<20 papers nuevos)

Probablemente tu búsqueda inicial fue muy acotada. Está bien: no fuerces el forrajeo.
Pasa a la curación con lo que tienes, o incorpora la base intelectual con `--materialize`.

### Si trajo MUCHO (>500 papers nuevos)

Probablemente tu búsqueda inicial fue genérica. Opciones:

1. **Rechaza papers fuera de rango:** `b2g curate filter --year-gte 2010`
2. **Rechaza por título:** `b2g curate reject --query "erratum"`
3. **Mira un subconjunto:** `b2g read list --query "tu_keyword"`
4. **Forrajea desde menos papers la próxima vez:** `--top 20` o `--scope accepted`.

### Si trajo papers fuera de alcance

Recházalos en la curación siguiente. No son un problema, solo ruido.

---

## Paso 7 — Documenta tu decisión

Antes de pasar a la curación, documenta:

```
# DECISIÓN DE FORRAJEO
Fecha: 2024-06-30
Corpus antes: 250 papers
Forrajeo: b2g chain --direction both --max-candidates 300 --budget 200
Base intelectual: b2g chain --direction backward --materialize --min-scent 3 (+40)
Corpus después: 315 papers (+65 nuevos)
Observación: papers nuevos relevantes, años 2008–2023
Decisión: mantener todos para la curación (PRISMA filtrará)
```

---

## Checklist

- [ ] Decidí conscientemente si forrajear (no por defecto)
- [ ] Estimé con `b2g chain --preview`
- [ ] Ejecuté `b2g chain` con tope (`--max-candidates`, `--budget`) y retomé si quedó cortado
- [ ] Revisé la base intelectual con `b2g read refs --top 20`
- [ ] Revisé los papers nuevos (años, temas)
- [ ] El corpus final es manejable (< 2000 papers)
- [ ] Documenté la decisión

---

## Siguiente

Después del forrajeo (o de decidir no forrajear):
- [Guía: Curación PRISMA paso a paso](curacion-prisma.md)
