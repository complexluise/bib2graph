# Forrajeo: backward, forward, costos y deriva

## Backward vs forward: qué hace cada uno

| | `chain --direction backward` | `chain --direction forward` |
|---|---|---|
| Qué mira | las **referencias** de los papers-origen (lo que citan) | los **citantes** de los papers-origen (quién los cita) |
| Qué agrega al corpus | **nada**: rankea las referencias por scent (cuántos papers del corpus las citan) y las registra como "referenciados sin materializar" (`b2g status`) | **sí**: materializa hasta `--max-citing` citantes por origen como candidatos |
| Costo | bajo (las referencias ya vienen con la siembra; solo la pasada refs→DOI, 1 llamada por cada 100 referencias) | alto (al menos una llamada por paper-origen) |
| Para qué sirve | ver qué clásicos comparte el corpus; resolver referencias a DOI | ampliar hacia lo reciente; poblar `cited_by_id` para la co-citación |
| Riesgo | esperar que crezca el corpus y ver `new_candidates: 0` | **deriva** hacia otros campos (abajo) |

El `chain` por defecto es `both`. Que el backward no crezca el corpus **es por
diseño**, no un error: explicáselo al usuario antes de que lo vea.

### Ver y traer las referencias más citadas (sin abrir la base)

- `b2g chain --direction backward --json` → `data.ranking_preview` trae las 10
  referencias con más scent (ids `W…`), y `data.candidates_found` el total.
- Para el ranking completo sobre todo el corpus, exportá y contá sobre el
  archivo exportado (no sobre `library.duckdb`):

```
b2g export --format arrow --no-network
```

```python
# scripts/refs_top.py — referencias más citadas por el corpus activo
import collections, sys
import pyarrow.feather as feather
sys.stdout.reconfigure(encoding="utf-8")
t = feather.read_table("exports/corpus.arrow").to_pylist()
c = collections.Counter(r for row in t if row["curation_status"] != "rejected"
                        for r in (row["references_id"] or []))
for ref, n in c.most_common(int(sys.argv[1]) if len(sys.argv) > 1 else 30):
    print(n, ref)
```

(Corrélo con `uv run --with pyarrow python scripts/refs_top.py 30` para no
depender del Python del sistema.)

- Para **traerlas al corpus** con título, abstract y referencias propias,
  escribí los `W…` en un `.txt` (uno por línea) y sembralos con
  `b2g seed --from-list refs.txt --label backward`. Entran como **semillas**
  (no como candidatos del backward): anotá en la bitácora el umbral usado
  (p. ej. "citadas por ≥ 4 aceptados") para no perder la procedencia.

## Qué red necesita qué pasada

| Red (`build`) | Necesita | De dónde sale |
|---|---|---|
| `bibliographic_coupling` (acoplamiento) | `references_id` | la siembra de OpenAlex (o `--from-bib --resolve`); no requiere `chain` |
| `cocitation` (co-citación) | `cited_by_id` | `chain --direction forward`, o la pasada `cited_by` que `build` hace **con red** cuando hay semillas aceptadas |
| `author_collab`, `institution_collab` | autores / afiliaciones | metadatos de la siembra |
| `keyword_cooccurrence` | keywords | metadatos de la siembra |

- Si la co-citación sale vacía, `build` lo dice en `data.empty_networks` con su
  `fix_command`. Con el carril `doaj` las redes de citas quedan vacías siempre.
- `build` **usa la red** en el caso de semillas aceptadas: con corpus grandes
  acotalo con `--max-citing` y tené la key puesta.
- `read top` recomputa en lectura y no necesita `build` previo.

## Costos, `--preview` y `--budget`

Referencias de uso real (varían con la red y la cuota):

| Operación | Tiempo observado |
|---|---|
| `seed` de 200–300 papers | segundos a 1 min |
| `chain` forward desde ~200 semillas, `--max-citing 50` | > 5 min (cortó un timeout de 300 s) |
| `chain` forward desde ~236 aceptados, `--max-citing 30` | > 10 min |
| `curate apply` de ~600 filas | 2–3 min sin progreso visible |

Antes de un forward:

1. `b2g chain --preview --direction forward` (exacto si ya hay `cited_by_id`).
2. Acotá el origen: `--scope accepted`, `--top N` (las N semillas con más
   referencias) o `--ids ID1 --ids ID2`.
3. Bajá `--max-citing` (25 suele alcanzar) y poné tope de llamadas con
   `--budget N`: al agotarse **para limpio** y reporta lo parcial; la pasada
   refs→DOI retoma en la próxima corrida.

**Procesos largos en segundo plano.** Si el forward puede pasar del timeout de
tu herramienta (p. ej. 5–10 min), lanzalo en segundo plano con la opción de
ejecución en background de tu entorno y redirigí la salida a un log dentro de
la investigación (`logs/chain-forward-01.log`). No lances otro `b2g` mientras
corre: **un proceso a la vez** (cupo compartido y archivo del store).
Avisale al usuario que está corriendo y cuánto puede tardar.

## Deriva del forward

Desde semillas chicas o muy específicas, el forward trae todo lo que las cita,
y los citantes suelen ser de otros campos. Caso real: 65 semillas sobre
complejidad en educación → 540 papers, de los cuales solo ~4,5 % trataba
complejidad.

Control después de cada forward (✋ checkpoint):

- `b2g read stats --group-by status` y `b2g read top --top 20`: ¿los centrales
  siguen siendo del tema?
- Muestreá títulos de los candidatos nuevos: `b2g read list --candidates`.
- Si derivó: rechazá por selector (`b2g curate reject --query "<término ajeno>"`),
  curá con el usuario y construí solo con lo aceptado (`build --scope accepted`).
- Subí el umbral de aristas: `b2g build --min-weight 2` (o 3) descarta
  acoplamientos débiles; en el caso real la modularidad pasó de 0,46 a 0,57.
- Para la próxima vuelta, forrajeá desde el núcleo curado
  (`chain --scope accepted`), no desde todo el corpus.

## Monitoreo

`b2g chain --since 6m` trae solo citantes publicados desde esa fecha (fuerza
forward y deja el lazo en `MONITORED`). Sirve para actualizar un corpus ya
curado sin rehacer todo.
