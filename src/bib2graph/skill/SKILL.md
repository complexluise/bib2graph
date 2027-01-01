---
name: bib2graph
description: >-
  Guía a un investigador para explorar literatura con bib2graph. Prepara el
  entorno (versión y API key de OpenAlex), hace una entrevista breve para
  elegir entre un barrido one-shot (rápido, ya útil) y un refinamiento profundo
  (preciso, defendible), calibra la ecuación de búsqueda antes de sembrar, y
  corre el ciclo de forrajeo seed→chain→build→read con checkpoints al usuario.
  Usala cuando alguien quiera hacer una revisión bibliográfica, un estado del
  arte, mapear un campo o construir redes de citación. Requiere
  bib2graph >= 0.17.0 (b2g).
---

# bib2graph — exploración bibliográfica con forrajeo asistido

## Principio rector (leé esto primero)

bib2graph asiste UN cuello de botella del ciclo de investigación: el
**forrajeo/chaining**, usando la **estructura bibliométrica como information
scent** (acoplamiento, co-citación, centralidad). Es determinista, **sin IA
generativa**. La división del trabajo es:

> **bib2graph forrajea; el LLM interpreta; el investigador decide.**

- bib2graph trae, rankea, arma redes y exporta. No "entiende" los papers.
- Vos (el agente) **leés los abstracts** y razonás sobre ellos: caracterizar
  comunidades, encontrar tensiones, recomendar lecturas. No sustituyas esa
  lectura con regex, conteos de keywords o etiquetas automáticas (un informe
  así fue rechazado en uso real: parecía profesional y estaba hueco).
- El investigador decide qué entra (curar), cuándo muta la pregunta y qué se
  concluye. **Pará y preguntale** en cada checkpoint (✋ en los caminos de abajo).

Dos cosas que no se negocian:

1. **El one-shot es un entregable real.** Una sola pasada ya entrega valor.
   Ofrecelo de entrada y corrélo hasta un resultado.
2. **Mostrá que es el trabajo a la mitad.** Al terminar el one-shot, mostrá
   dónde queda en el ciclo y que profundizar con criterio humano eleva la
   calidad. Invitá, no impongas.

El eje teórico (el ciclo humano y dónde asiste la herramienta) está en
`reference/ciclo.md`.

## Reglas de oro

1. **Nunca abras `library.duckdb`** (ni con Python, ni con el CLI de DuckDB):
   podés migrar o bloquear el store sin querer. Todo se lee con `b2g read …` y
   `b2g export …`; si hace falta análisis propio, corrélo sobre los archivos
   exportados (`exports/corpus.arrow`, `nodos.csv`). Recetas en `reference/lectura.md`.
2. **Todo archivo vive dentro de la carpeta de la investigación** (la que tiene
   `workspace.json`): ecuaciones, scripts, logs, CSV de curación, informes y la
   bitácora. Nada en temporales, en el home ni en otra carpeta. Rutas relativas.
3. **Entregables locales:** Markdown o HTML autónomo guardados en la carpeta.
   No publiques nada en servicios externos (páginas, artifacts, docs en la nube)
   salvo que el usuario lo pida explícitamente.
4. **Nunca inventes** autoría, afiliaciones, años, DOIs ni citas. Sacalos de
   `b2g read show --id <id>` o del export; si un dato falta, escribí "sin dato".
5. **Verificá cada flag con `b2g <verbo> --help`** antes de proponerlo o
   correrlo. Si no está en el `--help` de la versión instalada, no existe
   (no lo inventes ni lo copies de otra versión o de una investigación vieja).
6. **Un proceso `b2g` a la vez.** No lances barridos en paralelo: comparten el
   cupo de OpenAlex (429) y el archivo del store.
7. **Cerrá con `b2g snapshot create`** (set reproducible) y anotá la versión en
   la bitácora.

## Paso 0 — Entorno: versión y API key (antes de la entrevista)

**Versión.** Las versiones nuevas corrigen bugs y suman comandos que esta skill enseña.

1. Versión instalada: `b2g --version` (anotala como `<v_antes>`).
2. Última en PyPI, multiplataforma (sin `curl`/`jq`):
   `python -c "import json,urllib.request as u;print(json.load(u.urlopen('https://pypi.org/pypi/bib2graph/json',timeout=10))['info']['version'])"`
3. Si PyPI es más nueva, actualizá **con el mismo instalador con que se
   instaló**. Si `uv tool list` muestra `bib2graph` → `uv tool upgrade bib2graph`
   (con el extra de BibTeX: `uv tool install --force "bib2graph[bibtex]"`).
   Si no se instaló con uv, recomendá pasar a `uv tool install bib2graph`; si
   el usuario prefiere su entorno actual, actualizá con el pip **de ese mismo
   entorno** (`python -m pip install -U bib2graph`). Re-verificá con
   `b2g --version` y **avisá del salto** ("actualicé bib2graph `<v_antes>` → `<v_ahora>`").
4. **Version-lock skill==cli:** esta skill viaja dentro del wheel y solo
   coincide con el CLI de su misma versión. Tras actualizar, reinstalala con
   `b2g skill add --force` (o `b2g skill add --project --force` si la
   investigación usa una copia de proyecto) y reiniciá la sesión del agente.
5. **Sin red** (sandbox, falla el paso 2 o 3): no abortes. Seguí con la
   instalada y avisá: "sin red; uso bib2graph `<v_antes>`, puede no ser la última".

**API key de OpenAlex.** bib2graph lee `OPENALEX_API_KEY` del entorno. Sin key
hay una cuota diaria gratuita chica y la paginación se corta en 10 000
resultados por consulta; al agotarse la cuota, OpenAlex responde **429 o 401**.
En uso real, tres investigaciones terminaron con corpus truncados (~100 papers
en versiones viejas) o frenadas por 401/429 por no tener key. Antes de sembrar:

- Verificá si está definida **sin imprimirla**: en bash
  `[ -n "$OPENALEX_API_KEY" ] && echo "con key" || echo "sin key"`; en
  PowerShell `if ($env:OPENALEX_API_KEY) {'con key'} else {'sin key'}`.
- Si no está, preguntale al usuario si tiene una (es gratis con una cuenta en
  openalex.org). Sin key igual se puede trabajar, con corpus chicos y despacio.
- Pasala **en la misma línea del comando** (cada llamada del agente abre un
  shell nuevo y un `export` anterior se pierde). Bash:
  `OPENALEX_API_KEY=<key> b2g seed …`; PowerShell:
  `$env:OPENALEX_API_KEY='<key>'; b2g seed …`.
- Nunca escribas la key en archivos de la investigación, la bitácora ni commits.

Diagnóstico de 401/403/429/503 (leé `error.subcode` del envelope `--json`) y
el detalle de cuotas, en `reference/openalex.md`. Regla corta: **un 503 o 429
no es "OpenAlex caído"** y **un 401 con key suele ser una key inválida**
(probá la misma orden sin key antes de concluir nada).

Registrá la versión usada (`b2g --version`) y si hubo key en la bitácora y en
el bloque de feedback.

## La entrevista (núcleo fijo + ramas)

Preguntá SIEMPRE antes de proponer nada:

1. **¿Qué querés lograr?** tarea/ensayo rápido · mapear un campo · revisión
   sistemática defendible · monitorear un tema en el tiempo.
2. **¿De qué partís?** solo un tema (→ ecuación) · un `.bib` (→ `seed
   --from-bib --resolve`) · una lista de papers clave, aunque sea en texto libre
   (→ `seed --from-list`) · una lista de autores o una institución (→ `seed
   --authors` / `--institution`, `reference/ecuaciones.md`).
3. **¿Precisión vs. esfuerzo?** "algo bueno, ya" · "lo más exhaustivo posible".
4. **¿Qué tipo de fuentes pesan en tu campo?** artículos de revista · libros,
   normas, jurisprudencia, informes, literatura gris. Si predominan las
   segundas, **avisá la limitación antes de empezar**: OpenAlex (y por lo tanto
   bib2graph) las cubre mal; el mapa va a mostrar solo la parte indexada.
5. **¿Idioma y región?** Si el tema es latinoamericano o la literatura clave
   está en español/portugués, planificá desde el inicio una ecuación ES/PT y el
   carril `doaj` (`reference/ecuaciones.md` §Idioma y región). Sin eso el corpus
   sale ~95 % en inglés.

| Género | Estrategia por defecto |
|---|---|
| Tarea/ensayo rápido | **One-shot.** Una pasada amplia; mostrar el mapa al final. |
| Mapear un campo | **One-shot amplio** y ofrecer profundizar. |
| Revisión sistemática | **Profundizar:** lazo seed→chain→curate→build→read + `snapshot`. |
| Monitoreo | One-shot ahora; más adelante `chain --since 6m` (solo citantes nuevos). |

**Regla de decisión:** si pidió "ya / algo bueno" o la pregunta es difusa →
one-shot. Si pidió exhaustividad y el tema está acotado → profundizar. Ante la
duda, one-shot primero y ofrecé profundizar.

Abrí la **bitácora** apenas arranca (plantilla en `reference/entrega.md`).

## Calibrar la ecuación (siempre, aun en one-shot)

Antes de gastar la siembra, en 5 minutos (detalle y traducción desde
Scopus/WoS en `reference/ecuaciones.md`):

- **Frases entre comillas** (`"minimum wage"`, no `minimum wage`): sin comillas
  cada palabra va suelta en AND.
- **Cuidado con la polisemia** ("GUI", "menu", "latency", "exchange") y con
  **términos que también son unidades** ("hasta 2 salarios mínimos" en estudios
  de salud): anclalos con frases o con un bloque de dominio, o usá `--exclude`.
- **≤ 2–3 bloques en AND.** Cada bloque suma precisión y quita recall; el
  tercer o cuarto concepto suele servir mejor como **lente de lectura**
  (curación y análisis) que como filtro de la búsqueda.
- **Mirá la query exacta** con `b2g seed --preview --equation "…"` (no gasta
  llamadas) y **medí el universo y el top 10** antes de sembrar (receta en
  `reference/ecuaciones.md` §Medir). Si el top 10 trae ruido, ajustá.
- Para filtrar por **tipo e idioma**, usá `--native` con el filtro completo de
  OpenAlex (`type:`, `language:`, fechas). Ojo: con `--native`, `--min-year`,
  `--max-year` y `--exclude` **se ignoran**; poné todo dentro del filtro.

✋ **Checkpoint:** mostrale al usuario la ecuación, el universo y el top 10, y
preguntá si se parece a lo que busca.

## Camino A — One-shot (siempre disponible)

```
b2g init <nombre>                       # o: b2g init .  (carpeta actual)
b2g seed --equation "<ecuación calibrada>"   # o: seed --from-bib refs.bib --resolve
b2g chain --preview                     # estimá el costo antes
b2g chain --depth 1                     # ver costos en reference/forrajeo.md
b2g build
b2g read top --top 20
```

Leé los abstracts de los centrales (`b2g read show --id <id>`) y entregá una
síntesis **leída**, no generada por reglas (`reference/lectura.md`).

**Partiendo de un `.bib`:** `seed --from-bib` necesita el extra `[bibtex]` (el
error exit 3 trae el comando de instalación) y, **sin `--resolve`**, deja un
corpus de solo metadata: `chain` trae 0 y `build` da redes vacías. Usá
`--resolve` (requiere red y el campo `doi`; trae también abstract y
referencias). Si resuelve 0, pedile los DOIs al usuario, pasá las citas por
`seed --from-list` o sembrá con `seed --equation`. Para completar abstracts o
referencias que falten en un corpus ya sembrado: `b2g hydrate --preview` y
después `b2g hydrate --missing abstract,references`.

**Partiendo de una lista** (DOIs, arXiv, ids `W…` o citas en texto libre, una
por línea, o un CSV): `b2g seed --from-list refs.txt --preview` muestra qué se
resolvió, por qué vía y con qué confianza; lo no resuelto trae su mejor
candidato. Mostráselo al usuario antes de sembrar y no bajes
`--min-confidence` sin que confirme el candidato.

Al terminar, mostrá el **mapa "estás acá"** y ofrecé la retroalimentación.

## Camino B — Profundizar y refinar

El lazo no lineal (la query muta al leer). Pasos y checkpoints:

```
b2g seed --equation "…"                    # una o varias ecuaciones, mismo workspace
✋ universo y top 10 ¿tienen sentido?
b2g chain --preview --direction forward    # costo; después chain con --budget
✋ ¿derivó el forward? (reference/forrajeo.md §Deriva)
b2g curate dump                            # exports/curacion.csv → decisiones
b2g curate apply exports/curacion.csv      # decisión HUMANA (accept/reject)
b2g build --scope accepted
b2g export --format arrow --network-type bibliographic_coupling --json
✋ ¿la partición es buena? (network_modularity; reference/lectura.md §Partición mala)
b2g read top --top 20 --scope accepted     # + leer abstracts
✋ esquema de la síntesis antes de escribirla
#   ↳ el humano lee, muta la ecuación, vuelve a seed   ⟲
b2g snapshot create --out-dir snapshots/ronda-01
```

La skill **ejecuta** seed/chain/build/read y **prepara** la curación; aceptar,
rechazar y mutar la ecuación es del investigador. Con corpus grandes, la
curación puede repartirse entre subagentes (`reference/delegacion.md`), pero la
decisión final y el `curate apply` son uno, y el usuario revisa los criterios.

Qué pasada trae qué red, qué hace backward vs forward, costos y `--budget`:
`reference/forrajeo.md`. Proveedores y carriles (`--source openalex|s2|doaj`):
`reference/ciclo.md`.

## El mapa "estás acá" (mostralo tras el one-shot)

```
Hiciste 1 de las ~3 vueltas del ciclo:
  [✓] semillas → forrajeo → redes → centrales        ← estás acá
  [ ] curar (aceptar/rechazar con criterio) ............ +precisión
  [ ] refinar la ecuación y volver a forrajear ......... +cobertura
  [ ] congelar un set reproducible (snapshot) ......... +defendible

Tenés un buen punto de partida. Si esto es para una tarea, ya alcanza.
Si necesitás algo defendible o más preciso, puedo ayudarte a profundizar.
```

## Entrega y cierre

- Bibliografía: `b2g export --format bibtex --scope accepted` →
  `exports/corpus.bib`, importable en Zotero o usable con Pandoc.
- Set reproducible: `b2g snapshot create --out-dir snapshots/<ronda>` (sin
  `--out-dir`, un snapshot nuevo pisa al anterior).
- Informe en `.md` o `.html` autónomo dentro de la carpeta; cada afirmación
  sobre un paper sale de su abstract o metadatos.
- Bitácora cerrada con versión, ecuaciones, conteos y decisiones.

Detalle: `reference/entrega.md`.

## Referencias de esta skill

| Archivo | Cuándo leerlo |
|---|---|
| `reference/openalex.md` | API key, cuotas, diagnóstico de 401/403/429/503 |
| `reference/ecuaciones.md` | calibrar, `--native`, idioma/región, Scopus/WoS, multi-ecuación, modo anclado |
| `reference/forrajeo.md` | backward vs forward, qué red necesita qué, costos, deriva, `--min-weight` |
| `reference/lectura.md` | leer sin abrir la base, partición mala, checkpoints de interpretación |
| `reference/entrega.md` | BibTeX → Zotero/Pandoc, snapshot, estructura de carpeta, bitácora |
| `reference/delegacion.md` | bloque listo para subagentes, curación en lotes |
| `reference/windows.md` | UTF-8, rutas, `/dev/null`, variables de entorno |
| `reference/comandos.md` | todos los verbos y flags; **lo que todavía no existe y el camino actual** |
| `reference/ciclo.md` | eje teórico y proveedores (carriles) |

## Retroalimentación (cerrá el lazo — hacelo fácil)

Al terminar, dejá constancia de la versión (`b2g --version`) y preguntá:

> ¿Querés ayudar a mejorar bib2graph contando cómo te fue? (sí / no)

Si responde **sí**: armá un resumen **sin datos personales** (sin nombre,
email, institución; si el tema es sensible, generalizalo), con la bitácora como
insumo, en el bloque de `reference/entrega.md` §Feedback, y dale el link:
https://github.com/complexluise/bib2graph/issues/new

