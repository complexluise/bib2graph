# Entrega, cierre y bitácora

## Estructura de la carpeta de la investigación

Todo vive dentro de la carpeta creada con `b2g init <nombre>` (o `b2g init .`).
Lo que crea bib2graph y lo que agregás vos:

```
<investigación>/
  workspace.json          # lo crea init; no lo edites a mano
  library.duckdb          # el store: NO abrir; solo vía b2g
  networks/               # build
  exports/                # export, curate dump
  snapshots/              # snapshot create
  ecuaciones/             # ecuación final (texto, --spec YAML) y variantes.tsv del --batch
  scripts/                # tus scripts (lectura del Arrow, figuras)
  logs/                   # salidas de procesos largos
  lecturas/               # tablas de abstracts por comunidad, fichas
  informes/               # entregables .md / .html
  bitacora_bib2graph.md   # bitácora viva
```

No crees archivos en temporales, en el home ni en otra investigación. Si te
equivocaste de carpeta al hacer `b2g init`, avisá y borrá el workspace vacío
(no dejes `_vacio/`, `nul` ni copias sueltas).

## Bibliografía para escribir: BibTeX → Zotero / Pandoc

```
b2g export --format bibtex --scope accepted
```

- Escribe `exports/corpus.bib` (otro carril: `corpus.<carril>.bib`) con
  `title`, `author`, `year`, `doi`, `journal` y `url` (sin abstract ni
  keywords). El `@tipo` sale del tipo de obra (`@incollection`, `@phdthesis`,
  `@techreport`, `@misc`; sin dato, `@article`) y las llaves quedan siempre
  balanceadas. Una capa: `--tag nucleo`. Necesita el extra `[bibtex]`
  (`uv tool install --force "bib2graph[bibtex]"`); si falta, el error exit 3
  trae el comando.
- La citekey es el id interno (`doi:10.…`, `src:…`, `tt:…`).
- **Zotero:** Archivo › Importar… › `corpus.bib` (crea una colección nueva).
  Si usa Better BibTeX, Zotero regenera sus propias citekeys.
- **Pandoc:** `pandoc informe.md --citeproc --bibliography exports/corpus.bib -o informe.docx`,
  citando `[@doi:10.1257/aer.20131045]`.
- `--scope accepted` = semillas + aceptados (sin rechazados). Para todo menos
  los rechazados, `--scope active`.

## Snapshot al cerrar (y por ronda)

```
b2g snapshot create --label ronda-01
```

- Congela el corpus (todos los carriles) en parquet + `manifest.json` con hash.
- Nunca pisa uno anterior: con `--label` queda en `snapshots/<label>/` (un label
  repetido es error); sin él, en una carpeta con fecha y hash. Un label por ronda
  da la trazabilidad tipo PRISMA. Las etiquetas de curación viajan en `tags.parquet`.
- Anotá el hash y la ruta en la bitácora. Si el informe cita scripts o
  figuras, tienen que estar en `scripts/` e `informes/` al momento del snapshot.
- Para retomar en otra máquina o consolidar: `b2g snapshot restore --from-corpus snapshots/ronda-01/corpus.parquet`.

## Tablas para el informe, Gephi o una planilla

```
b2g export --format csv --fields label,title,year,work_type,cited_by_count,community,intra_community_pagerank
b2g export --format graphml                 # Gephi: community y metadatos por nodo
b2g export --format arrow --scope accepted  # corpus completo con abstract y red embebida
```

- `--fields` elige y ordena las columnas de `nodos.csv` (el `id` va siempre
  primero; en GraphML se conserva `label`). Sin `--fields` salen todas menos
  `abstract`, que hay que pedir explícitamente.
- `community` coincide con la de `read top --by-community` y la del Arrow si el
  build está al día. Si el export avisa que la red está desactualizada, rehacé
  `b2g build` antes de entregar.

## Entregables

- Markdown o HTML autónomo (que abra con doble clic) en `informes/`.
- Figuras como PNG/SVG en `informes/figuras/`, generadas por scripts en `scripts/`.
- No publiques en servicios externos salvo pedido explícito del usuario.
- Incluí siempre una sección de **método y limitaciones**: versión de
  bib2graph, ecuaciones, fechas, tamaño del corpus por etapa, cobertura (idioma,
  tipos de fuente ausentes), modularidad de la partición y decisiones de curación.

## Bitácora viva

Abrila al empezar (`bitacora_bib2graph.md` en la raíz de la investigación) y
anotá mientras trabajás, no al final. Sirve para el método del informe y como
insumo del feedback.

```markdown
# Bitácora de bib2graph — <tema>

**Versión:** bib2graph <b2g --version> · <SO y shell> · API key: sí/no
**Pregunta:** <una línea> · **Estrategia:** one-shot | profundización
**Convención:** ✅ funcionó · ⚠️ fricción · ❌ falla o bug · 💡 idea

## Sesión 1 — <fecha>

| Acción | Resultado |
|---|---|
| `b2g seed --preview --equation '…'` | ⚠️ universo 20 400, top 10 con ruido de salud → ajustar |
| `b2g seed --preview --batch ecuaciones/variantes.tsv` | ✅ variante "estrecha": universo 850 |
| `b2g seed --equation '…' --label estrecha --max-results 900` | ✅ 850 traídos, sin truncar |
| `b2g status` | ⚠️ 71 % con referencias, 6 grupos de duplicados probables |
| `b2g curate dedup --apply` | ✅ 7 versiones rechazadas (OK del usuario) |
| `b2g chain --direction forward --budget 200` | ✅ +345 candidatos · 💡 … |

### Decisiones del usuario
- …

### Hallazgos para reportar
1. …
```

## Feedback

Si el usuario aceptó contar cómo le fue, rellená este bloque (sin datos
personales) y mostralo en un fence para copiar y pegar en
https://github.com/complexluise/bib2graph/issues/new :

```
Título: feedback(skill): <una línea>
Label sugerida: enhancement (idea) | bug (algo falló)

## Contexto
- Género: <tarea | mapear | revisión | monitoreo>
- Estrategia: one-shot | profundización
- Versión: <salida de `b2g --version`> · SO/shell: <…> · API key: sí | no

## Qué funcionó


## Fricción / qué costó


## Qué faltó / ideas


## (opcional) Pasos corridos
seed ... / chain ... / build / read ...
```

Si el cuerpo es corto, ofrecé además el link prellenado:
`https://github.com/complexluise/bib2graph/issues/new?title=feedback(skill):%20<...>&labels=enhancement&body=<cuerpo-url-encoded>`
