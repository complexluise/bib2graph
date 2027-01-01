# Salud y curación del corpus

Entre sembrar y construir redes van dos pasos que en uso real se saltearon y
costaron caro: **mirar la salud** del corpus (un análisis se retractó porque un
cuarto de los papers no tenía referencias) y **curar** con criterio humano.

## 1. Salud: `b2g status`

Tras cada `seed` o `chain`, `b2g status` imprime un bloque "Salud del corpus"
(`data.health` con `--json`), calculado sobre el scope `active` (lo que va a
usar `build`):

| Campo | Qué mirar |
|---|---|
| `with_references`, `with_abstract`, `with_doi` | `{n, pct}`. Sin referencias no hay acoplamiento; sin abstract no hay lectura |
| `networks.<red>` | % de papers que aportan al menos una arista a cada red (la co-citación se mide sobre semillas) |
| `by_language` | cobertura por idioma: si el español entra a la red mucho menos que el inglés, es una limitación del informe |
| `probable_duplicates` | versiones del mismo trabajo, con la misma definición que `curate dedup` (`groups`, `duplicates` = sobrantes); se resuelven con `b2g curate dedup --apply` |

No hay umbrales automáticos: lee los números con el usuario (✋) y anótalos en
la bitácora. Lo que falte se reporta como limitación, no se esconde.

## 2. Completar lo vacío: `b2g hydrate`

```
b2g hydrate --preview                                 # cuenta faltantes, sin red
b2g hydrate --missing abstract,references            # pide solo lo vacío
b2g hydrate --missing type,cited_by_count --scope all  # store migrado de una versión anterior
```

Solo rellena campos vacíos (un `0` es un valor) y no cambia decisiones de
curación. Es una corrida con red: respeta la regla de un `b2g` a la vez.

## 3. Versiones del mismo trabajo: `b2g curate dedup`

La ingesta ya funde duplicados fuertes (mismo DOI). Quedan las **versiones**:
preprint y publicada, v1 y v2, working paper y artículo.

```
b2g curate dedup                         # preview: grupos, canónico y estado de cada versión
b2g curate dedup --threshold 0.85        # más laxo si el preview se queda corto
b2g curate dedup --apply --by <curador>  # rechaza las no canónicas
```

- Agrupa por título difuso + apellido del primer autor + año ±`--year-window`;
  `Part I` y `Part II` no se mezclan, y dos DOIs publicados distintos nunca se
  agrupan.
- Canónico: la versión no preprint, con DOI, con abstract, ya aceptada, la más
  reciente.
- `--apply` rechaza las demás con la nota `duplicado_de:<id>` (también las que
  un humano había aceptado): muéstrale el preview al usuario antes (✋).

## 4. Curar: dump → decidir → apply

```
b2g curate dump --scope candidates             # exports/curacion.csv
b2g curate apply exports/curacion.csv --by <curador>
```

- El CSV trae `id`, título, año, `decision`, `note`, `topics` (tópico de
  OpenAlex: tópico, subfield, field, domain), `tags`, `work_type`,
  `cited_by_count` (citas globales del proveedor), `cited_by_in_corpus` y, al
  final, `abstract`: se puede decidir leyendo sin otro export.
- Re-dumpear sobre un CSV existente **conserva** por id la `note` y tus columnas
  extra; `decision` y `tags` salen del store.
- `curate apply` aplica `decision` (`accepted|rejected|undecided`) y, si la
  columna `tags` está, deja las etiquetas de cada id exactamente como dice su
  celda (`nucleo | contraste`; vacía = sin etiquetas). La columna `id` acepta id
  interno, DOI o `W…`. Cientos de filas tardan segundos y muestran el progreso.

### Selectores (decisiones por regla, tipo PRISMA)

`curate accept`, `curate reject` y `curate tag` aceptan `--ids` y/o un selector;
`curate filter` rechaza lo que **no** cumple el selector.

```
b2g curate reject --query "cardiac"                  # ruido por término
b2g curate filter --year-gte 2000 --language en --language es
b2g curate reject --type "Cardiology and Cardiovascular Medicine"   # por tópico
b2g curate filter --exclude-type "Oncology"          # saca un tópico, conserva los sin tópico
b2g curate accept --ids W1234567890 --ids 10.1234/abcd --by <curador>
```

`--type`/`--exclude-type` en `curate` (alias explícitos: `--topic`/`--exclude-topic`)
miran el **tópico** de OpenAlex (columna `topics`), no el tipo de obra; si les
pasas un tipo de obra (`article`, `book`…), el comando lo avisa. Para el tipo de obra: `b2g read list --type
preprint` para ver, y la decisión por `--ids` o en el CSV.

### Etiquetas y capas (núcleo, contraste, dirigido…)

Las etiquetas son del investigador, ortogonales a aceptar/rechazar:

```
b2g curate tag --tag nucleo --ids W1234567890 --ids W2345678901
b2g curate tag --tag contraste --query "critique"
b2g curate tag --tag nucleo --ids W2345678901 --remove
b2g read list --tag nucleo
b2g build --scope accepted --tag nucleo              # red solo de una capa
b2g export --format bibtex --scope accepted --tag nucleo
```

Viajan en el snapshot (`tags.parquet`) y `snapshot restore` las devuelve.

## 5. Consistencia: `b2g validate`

Si algo no cuadra (papers sin título, ids nulos), `b2g validate` sale con exit 2
y nombra los ids afectados; para papers sin título trae el `b2g curate reject
--ids …` listo para copiar. Propónselo al usuario, no lo corras sin OK.

## Quién decide

La skill **prepara** (status, dedup preview, dump, selectores propuestos) y el
investigador **decide** (criterios, `--apply`, `curate apply`). Con corpus
grandes, la lectura se reparte en subagentes (`delegacion.md`), pero el
`curate apply` es uno.
