# Forrajeo: backward, forward, costos y deriva

## Backward vs forward: qué hace cada uno

| | `chain --direction backward` | `chain --direction forward` |
|---|---|---|
| Qué mira | las **referencias** de los papers-origen (lo que citan) | los **citantes** de los papers-origen (quién los cita) |
| Qué agrega al corpus | **nada** por defecto: rankea las referencias por scent (cuántos papers del corpus las citan) y las registra como "referenciados sin materializar" (`b2g status`); con `--materialize` las incorpora como candidatas | **sí**: materializa hasta `--max-citing` citantes por origen como candidatos |
| Costo | bajo (las referencias ya vienen con la siembra; solo la pasada refs→DOI, 1 llamada por cada 100 referencias) | alto (al menos una llamada por paper-origen) |
| Para qué sirve | ver qué clásicos comparte el corpus; resolver referencias a DOI | ampliar hacia lo reciente; poblar `cited_by_id` para la co-citación |
| Riesgo | esperar que crezca el corpus y ver `new_candidates: 0` | **deriva** hacia otros campos (abajo) |

El `chain` por defecto es `both`. Que el backward sin `--materialize` no crezca
el corpus **es por diseño**, no un error: explícaselo al usuario antes de que lo vea.

La salida del backward dice cuántas referencias quedaron registradas
(`registered_refs_total`) y trae en `next_commands` cómo verlas e incorporarlas.

### Ver y traer las referencias más citadas

- **Verlas:** `b2g read refs --top 30` lista las referencias que el corpus cita
  y todavía no incorporó, ordenadas por cuántos papers del scope las citan, con
  título, año y DOI (un request por cada 100 listadas; `--budget N` lo topa,
  `--no-network` muestra solo ids y DOIs conocidos). `--scope accepted` cuenta
  solo semillas + aceptados; `--min-count N` corta las poco citadas. Los ids del
  motor con el mismo DOI y las versiones de la misma obra (preprint y publicada)
  salen como una sola entrada (`aliases`).
- **Traerlas:** `b2g chain --direction backward --materialize --min-scent N`
  (o `--max-candidates N` para las N más citadas) las incorpora como
  **candidatas** con procedencia `chaining:backward` (no como semillas).
  Prueba antes con `--preview` (`materialize_estimate`, `materialize_calls`) y
  usa el mismo `--scope` que en `read refs`; `read refs` da el comando exacto en
  `fix_command`. Anota en la bitácora el umbral usado.
- **Como semillas** (cuando el usuario decide que son parte del núcleo, no
  candidatas): escribe los `W…` en un `.txt` y `b2g seed --from-list refs.txt
  --label base-intelectual`.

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
  acótalo con `--max-citing` y ten la key puesta.
- `read top` recomputa en lectura y no necesita `build` previo.

## Costos, `--preview` y `--budget`

Referencias de uso real (varían con la red y la cuota):

| Operación | Tiempo observado |
|---|---|
| `seed` de 200–300 papers | segundos a 1 min |
| `chain` forward desde ~200 semillas, `--max-citing 50` | > 5 min (cortó un timeout de 300 s) |
| `chain` forward desde ~236 aceptados, `--max-citing 30` | > 10 min |
| `curate apply` de ~600 filas | segundos (desde 0.18; muestra el progreso) |
| `seed` sucesivas sobre un store de ~15 000 papers | ~1 s cada una (ingesta incremental) |

Antes de un forward:

1. `b2g chain --preview --direction forward` (exacto si ya hay `cited_by_id`).
2. Acota el origen: `--scope accepted`, `--top N` (las N semillas con más
   referencias) o `--ids ID1 --ids ID2`.
3. Baja `--max-citing` (25 suele alcanzar) y pon tope de llamadas con
   `--budget N`: al agotarse **para limpio** y reporta lo parcial; la pasada
   refs→DOI retoma en la próxima corrida. Si el corte pasó en el forward, los
   `warnings` dicen la dirección, las llamadas usadas, cuántos candidatos llegó
   a traer y cómo retomar (más `--budget`, o acotar con `--ids/--top/--scope`):
   cuéntaselo al usuario, el corpus quedó parcial.
4. Una pasada forward no vuelve a pedir los DOIs de referencias que ya
   resolvió un backward anterior: alternar direcciones no duplica el costo.

**Procesos largos en segundo plano.** Si el forward puede pasar del timeout de
tu herramienta (p. ej. 5–10 min), lánzalo en segundo plano con la opción de
ejecución en background de tu entorno y redirige la salida a un log dentro de
la investigación (`logs/chain-forward-01.log`). No lances otro `b2g` mientras
corre: **un proceso a la vez** (cupo compartido y archivo del store).
Avísale al usuario que está corriendo y cuánto puede tardar.

## Deriva del forward

Desde semillas pequeñas o muy específicas, el forward trae todo lo que las cita,
y los citantes suelen ser de otros campos. Caso real: 65 semillas sobre
complejidad en educación → 540 papers, de los cuales solo ~4,5 % trataba
complejidad.

Control después de cada forward (✋ checkpoint):

- `b2g read stats --group-by status` y `b2g read top --top 20`: ¿los centrales
  siguen siendo del tema?
- Muestrea títulos de los candidatos nuevos: `b2g read list --candidates`.
- Si derivó: rechaza por selector (`b2g curate reject --query "<término ajeno>"`
  o por tópico: `b2g curate filter --exclude-type "<tópico ajeno>"`, ver
  `curacion.md`), cura con el usuario y construye solo con lo aceptado
  (`build --scope accepted`).
- Sube el umbral de aristas: `b2g build --min-weight 2` (o 3) descarta
  acoplamientos débiles; en el caso real la modularidad pasó de 0,46 a 0,57.
- Para la próxima vuelta, forrajea desde el núcleo curado
  (`chain --scope accepted`), no desde todo el corpus.

## Monitoreo

`b2g chain --since 6m` trae solo citantes publicados desde esa fecha (fuerza
forward y deja el lazo en `MONITORED`). Sirve para actualizar un corpus ya
curado sin rehacer todo.
