---
name: bib2graph
description: >-
  Guía a un investigador para explorar literatura con bib2graph. Hace una
  entrevista breve para elegir entre un barrido one-shot (rápido, ya útil) y un
  refinamiento profundo (preciso, defendible), ayuda a elaborar la ecuación de
  búsqueda, y corre el ciclo de forrajeo seed→chain→build→read. Usala cuando
  alguien quiera hacer una revisión bibliográfica, mapear un campo o construir
  redes de citación. Requiere bib2graph >= 0.10.0 (b2g).
---

# bib2graph — exploración bibliográfica con forrajeo asistido

## Principio rector (leé esto primero)

bib2graph asiste UN cuello de botella del ciclo de investigación: el
**forrajeo/chaining**, usando la **estructura bibliométrica como information
scent** (acoplamiento, co-citación, centralidad) — determinista, **sin IA
generativa**. El juicio sigue siendo del investigador: formular la pregunta,
dejar que la query mute, curar, interpretar las redes.

Dos cosas que no se negocian en cómo asistís:

1. **El one-shot es un entregable real.** Una sola pasada (seed→chain→build→read)
   ya entrega valor: para un estudiante con una tarea, es más que suficiente y
   mejor que nada. Ofrecelo de entrada y corrélo hasta un resultado.
2. **Mostrá que es el trabajo a la mitad.** Al terminar el one-shot, mostrá dónde
   queda en el ciclo y que **profundizar con criterio humano eleva la calidad**
   (curar, refinar la ecuación, leer las tensiones). No impongas: invitá.

El eje teórico (el ciclo humano de exploración bibliográfica y dónde asiste la
herramienta) está en `reference/ciclo.md`.

## Paso 0 — Asegurá la última versión (antes de trabajar)

Antes de la entrevista, verificá que `b2g` sea la última publicada; las versiones
nuevas corrigen bugs y suman comandos que esta skill enseña.

1. Versión instalada: `b2g --version` (anotala como `<v_antes>`).
2. Última en PyPI, multiplataforma (sin `curl`/`jq`; con `python` o `uv run python`):
   `python -c "import json,urllib.request as u;print(json.load(u.urlopen('https://pypi.org/pypi/bib2graph/json',timeout=10))['info']['version'])"`
3. Si PyPI es más nueva, actualizá **con el mismo instalador con que se instaló**.
   Para saberlo: si `uv tool list` muestra `bib2graph`, fue con uv →
   `uv tool upgrade bib2graph`; si no (o no hay `uv`), fue con pip →
   `pip install -U bib2graph` (en el mismo entorno donde vive `b2g`). Re-verificá
   con `b2g --version` y **avisá al usuario del salto** ("actualicé bib2graph
   `<v_antes>` → `<v_ahora>`").
4. **Version-lock skill==cli:** esta skill viaja dentro del wheel y solo coincide
   con el CLI de su misma versión. Tras actualizar, **reinstalá la skill** con
   `b2g skill add --force` (y reiniciá la sesión del agente para que la recargue);
   la copia que estás leyendo puede ser de la versión vieja.
5. **Sin red** (sandbox, falla el paso 2 o 3): no abortes. Seguí con la instalada y
   avisá: "sin red; uso bib2graph `<v_antes>`, puede no ser la última".

Registrá la versión efectivamente usada (`b2g --version`) en el resumen/bitácora
final y en el bloque de feedback.

## La entrevista (híbrida: núcleo fijo + ramas)

Preguntá SIEMPRE estas tres antes de proponer nada:

1. **¿Qué querés lograr?** — una tarea/ensayo rápido · mapear un campo nuevo ·
   una revisión sistemática defendible · monitorear un tema en el tiempo.
2. **¿De qué partís?** — solo un tema (→ ecuación de búsqueda) · ya tenés papers
   clave o un `.bib` (→ semillas con `seed --from-bib`).
3. **¿Precisión vs. esfuerzo?** — "algo bueno, ya" · "lo más exhaustivo y preciso
   posible".

Según la respuesta 1, ramificá:

| Género | Estrategia por defecto |
|---|---|
| Tarea/ensayo rápido | **One-shot.** Una pasada amplia; mostrar el mapa al final. |
| Mapear un campo | **One-shot amplio** (`chain --depth 1`, `read top`). |
| Revisión sistemática | **Profundizar:** lazo seed→chain→curate→build→read + `snapshot`. |
| Monitoreo | One-shot ahora; más adelante `chain --since 6m` (solo citantes nuevos). |

**Regla de decisión:** si pidió "ya / algo bueno" o la pregunta todavía es difusa
→ **one-shot**. Si pidió exhaustividad/precisión y el tema está acotado →
**profundizar**. Ante la duda, hacé el one-shot primero y ofrecé profundizar.

## Camino A — One-shot (siempre disponible)

```
b2g init <nombre>
b2g seed --equation "<ecuación>"   # o: seed --from-bib refs.bib --resolve
b2g chain --depth 1
b2g build
b2g read top
```

**Partiendo de un `.bib`:** `seed --from-bib` necesita el extra `[bibtex]` (el
error exit 3 trae el comando exacto de instalación) y, **sin `--resolve`**, deja
un corpus de solo metadata: `chain` trae 0 y `build` da redes vacías (el seed
ya lo avisa en `warnings`). Usá `--resolve` (resuelve los DOIs contra OpenAlex;
requiere red y el campo `doi` en el `.bib`). Si `resolve` informa 0 con DOI,
pedile al usuario que agregue los DOIs o pasá a `seed --equation`. Un error de
red con `subcode` `FORBIDDEN` (HTTP 403) suele ser allowlist/proxy del sandbox,
no "sin internet": avisá al usuario que habilite `api.openalex.org`.

Qué entrega: un set de papers forrajeado por scent + las redes + los más
centrales. Al terminar, mostrá el **mapa "estás acá"** (sección abajo) y ofrecé
la retroalimentación.

## Camino B — Profundizar y refinar

El lazo no-lineal (la query muta al leer):

```
b2g seed --equation "..."                  # o --from-bib
b2g chain --depth N --direction backward   # y/o forward
b2g curate filter --year-gte 2015 --language en --min-citations 5
b2g curate reject --ids ...                # decisión HUMANA
b2g curate accept --ids ...                # decisión HUMANA
b2g build --scope accepted   # default: 'active' (todo menos rechazados); 'all' los incluye
b2g read top / read show
b2g read refs --top 20                     # la base intelectual (refs no incorporadas)
b2g chain --direction backward --materialize --min-scent 2   # incorporarlas
#   ↳ el humano lee, muta la ecuación, vuelve a seed   ⟲
b2g snapshot create                        # congela el set reproducible (PRISMA)
```

Acá la skill **ejecuta** seed/chain/build/read y **prepara** las opciones de
curate, pero la decisión de aceptar/rechazar y de mutar la ecuación es del
investigador. Presentá el material; no decidas por él.

## Elaborar la ecuación de búsqueda

De idea difusa → `seed --equation "..."`:

- **Conceptos núcleo** (2–4) + **sinónimos** por concepto.
- **Estructura booleana**: sinónimos con OR dentro del concepto, conceptos con
  AND entre sí. Ej:
  `("unequal exchange" OR "ecological debt") AND (trade OR commerce)`.
- **Scope**: `--min-year/--max-year`, `--exclude "<términos a sacar>"`.
- **Proveedor**: por defecto `openalex`. Se fija por investigación con
  `b2g init --source {openalex,s2,doaj}` y `--source` lo pisa por invocación
  (precedencia: `--source` > `workspace.json` > `openalex`). Hay **un carril por
  proveedor** y conviven en la misma investigación: `seed --source s2` escribe en
  el carril `s2` sin tocar `openalex`. Cada `build`/`export` opera sobre **un**
  carril (no hay vista unificada); para comparar proveedores, dos builds
  (`b2g build --source s2 --out-dir ...`; ojo: `export --format arrow` solo embebe la red de `networks/`). `status` muestra cuántos papers hay por
  carril en `data.providers`. `s2` (Semantic Scholar) necesita `S2_API_KEY` en el
  entorno para sembrar (el forrajeo anda sin key, más lento) y **no** acepta
  `--exclude`, `--min-year/--max-year` ni `--native` (la query va nativa, sin traducir).
  `doaj` (revistas OA, fuerte en **ES/PT**) es **solo siembra**: sin key, query nativa
  Elasticsearch/Lucene (`bibjson.title:"pensamiento complejo"`), mismos flags de ecuación
  rechazados que `s2`, y **sin citas**: `chain --source doaj` falla (exit 3) y `build` deja
  vacías las redes de acoplamiento y co-citación (coautoría y keywords se arman con lo que DOAJ trae: autores y `bibjson.keywords`). Muchos
  artículos no traen DOI y no se unifican con otros proveedores; para el grafo de citas
  forrajeá en `openalex`/`s2`.
- **Cuándo dejarla mutar (Bates):** tras `read top`, si los centrales revelan un
  término mejor o un subcampo, **refiná la ecuación y re-`seed`**. Eso es señal de
  buen forrajeo, no de error.

## El mapa "estás acá" (mostralo tras el one-shot)

Tras un one-shot, mostrá algo así:

```
Hiciste 1 de las ~3 vueltas del ciclo:
  [✓] semillas → forrajeo → redes → centrales        ← estás acá
  [ ] curar (aceptar/rechazar con criterio) ............ +precisión
  [ ] refinar la ecuación y volver a forrajear ......... +cobertura
  [ ] congelar un set reproducible (snapshot) ......... +defendible

Tenés un buen punto de partida. Si esto es para una tarea, ya alcanza.
Si necesitás algo defendible o más preciso, puedo ayudarte a profundizar.
```

## Retroalimentación (cerrá el lazo — hacelo fácil)

Dar feedback es muy importante: es lo que mejora la skill con uso real. Al
terminar (one-shot o profundización), dejá constancia de la versión usada
(`b2g --version`) en tu resumen final y preguntá:

> ¿Querés ayudar a mejorar bib2graph contando cómo te fue? (sí / no)

Si responde **sí**:

1. **Armá un resumen de la interacción sin datos personales.** Sacá nombre,
   email, institución y cualquier dato identificable; si el tema de investigación
   es sensible, generalizalo (p. ej. "un tema de economía ecológica" en vez de la
   pregunta exacta). **Dejá** la interacción del usuario: género elegido, la
   decisión one-shot vs profundizar, dónde dudó, qué funcionó, qué costó, qué faltó.
2. **Dejalo listo para copiar y pegar** en el bloque de abajo.
3. **Dale el link de una vez:** https://github.com/complexluise/bib2graph/issues/new
   Si el cuerpo es corto, ofrecé además un link prellenado (ver más abajo).

Bloque a entregar (rellenalo y mostralo en un fence para copiar):

```
Título: feedback(skill): <una línea>
Label sugerida: enhancement (idea) | bug (algo falló)

## Contexto
- Género: <tarea | mapear | revisión | monitoreo>
- Estrategia: one-shot | profundización
- Versión: <salida de `b2g --version`>

## Qué funcionó


## Fricción / qué costó


## Qué faltó / ideas


## (opcional) Pasos corridos
seed ... / chain ... / build / read ...
```

Link prellenado (solo si el cuerpo entra en la URL; si queda muy largo, usá el
bloque copy-paste de arriba):
`https://github.com/complexluise/bib2graph/issues/new?title=feedback(skill):%20<...>&labels=enhancement&body=<cuerpo-url-encoded>`

## Referencia de comandos

`--source {openalex,s2,doaj}` (carril de la invocación) y `--json` valen en todos
los verbos de trabajo: `seed`, `chain`, `curate`, `build`, `read`, `export`,
`snapshot create`, `status`, `validate`.

- `init` — `--name` · `--source` (fija el proveedor por defecto de la investigación)
- `seed` — `--equation` | `--spec equation.yaml` | `--from-bib` · `--preview`
  (muestra la query sin fetchear) · `--exclude` · `--min-year/--max-year` ·
  `--max-results` · `--native` · `--resolve` (con `--from-bib`)
- `chain` — `--direction backward|forward|both` (default `both`) · `--depth` ·
  `--max-candidates` · `--max-citing` · `--preview` · `--since 90d|6m|1y|AAAA-MM-DD`
  · origen acotado (excluyentes): `--ids` | `--top N` |
  `--scope active|all|accepted|seeds` · `--budget N` (tope de llamadas HTTP) ·
  `--materialize` + `--min-scent N` y/o `--max-candidates N` (el backward incorpora
  sus referencias como candidatas; sin él solo las registra)
- `curate dump` (`--scope candidates|seeds|all`, `--out`; escribe
  `exports/curacion.csv`) · `curate apply <csv>` · `curate accept|reject`
  (`--ids`, `--query`, `--year-gte/--year-lte`, `--language`, `--type`,
  `--min-citations`) · `curate filter` (los mismos filtros, sin `--ids`/`--query`)
- `build` — `--scope active|all|accepted|seeds` (default `active`) · `--spec` ·
  `--min-weight` · `--max-citing` · `--thesaurus` · `--out-dir`
- `read list` (`--query`, `--status`, `--seeds|--candidates`, `--year`) ·
  `read stats --group-by status|year|is_seed|language|provider` (`provider` cuenta
  todos los carriles) · `read show --id` · `read top` (`--top N`, `--kind`,
  `--scope`, default `active`) · `read refs` (base intelectual: referencias más
  citadas aún no incorporadas; `--top N`, `--scope`, `--min-count`, `--no-network`,
  `--budget`)
- `export` — `--format graphml|csv|arrow|bibtex` · `--scope` · `--network-type` ·
  `--no-network` · `--out-dir`
- `snapshot create` · `snapshot restore --from-corpus` · `status` · `validate` ·
  `schema` · `skill add`

Para cualquier flag, `b2g <verbo> --help` es la fuente autoritativa.
