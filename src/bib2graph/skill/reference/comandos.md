# Referencia de comandos

`--source {openalex,s2,doaj}` y `--json` valen en los verbos de trabajo. Para
cualquier flag, **`b2g <verbo> --help` es la fuente autoritativa**: si algo de
esta lista no coincide con el `--help` instalado, manda el `--help`.

- `init [TARGET]` — `--name` · `--source` (proveedor por defecto)
- `seed` — `--equation` | `--spec equation.yaml` | `--from-bib` |
  `--from-list refs.txt|.csv` | `--authors roster.csv` / `--institution <ROR>` ·
  `--preview` · `--native` · `--exclude` · `--min-year/--max-year` · `--type` ·
  `--language` · `--label` · `--max-results` (default 200) · `--resolve` (con
  `--from-bib`: también trae abstract y referencias) · `--min-confidence` (con
  `--from-list`, default 0.85) · `--email`
- `hydrate` — completa lo vacío desde OpenAlex: `--missing abstract,references,…`
  (default todo) · `--scope` (default `active`) · `--preview` (cuenta sin red) ·
  `--email`
- `chain` — `--direction backward|forward|both` (default `both`) · `--depth 1` ·
  `--max-candidates` · `--max-citing` (default 50) · `--preview` · `--since` ·
  origen acotado (excluyentes): `--ids` | `--top N` | `--scope` · `--budget N`
- `curate dump` (`--scope candidates|seeds|all`, `--out`) · `curate apply <csv>`
  (`--by`) · `curate accept|reject` (`--ids`, `--query`, `--year-gte/--year-lte`,
  `--language`, `--type`, `--min-citations`, `--by`) · `curate filter` (mismos
  selectores sin `--ids`/`--query`; rechaza lo que NO cumple)
- `build` — `--scope active|all|accepted|seeds` (default `active`) · `--spec` ·
  `--min-weight` · `--max-citing` · `--thesaurus` · `--out-dir` · `--email`
- `read list` (`--query`, `--status`, `--seeds|--candidates`, `--year`) ·
  `read stats --group-by status|year|is_seed|language|provider` ·
  `read show --id` (id interno, DOI o W…) · `read top` (`--top N`, `--kind`, `--scope`)
- `export` — `--format graphml|csv|arrow|bibtex` · `--scope` (arrow/bibtex) ·
  `--network-type` · `--no-network` · `--out-dir`
- `snapshot create` (`--out-dir`) · `snapshot restore --from-corpus` · `status` ·
  `validate` · `schema` · `skill add` (`--user|--project`, `--force`,
  `--provider`) · `skill providers`

## Lo que todavía no existe (y el camino honesto hoy)

Pedidos frecuentes del uso real que **no** son comandos ni flags de esta
versión. No los inventes; usá el camino disponible y decíselo al usuario.

| Necesidad | No existe | Camino actual |
|---|---|---|
| Ver cuántos resultados tiene una ecuación | conteo en `seed --preview` | `scripts/contar.py` con el filtro del preview (`ecuaciones.md` §Medir) |
| Ver las referencias más citadas con título | un verbo de lectura de referencias | ranking en `chain --direction backward --json` + conteo sobre `exports/corpus.arrow`; traerlas con `seed --native` (`forrajeo.md`) |
| Incorporar las referencias del backward al corpus | materializar desde `chain` | escribí los `W…` en un `.txt` y `seed --from-list refs.txt --label backward` (entran como semillas) |
| Filtrar por tipo o idioma al sembrar | campos `type`/`language` en `--spec` | `seed --native` con `type:` y `language:` |
| Etiquetas o capas (núcleo / contraste) | etiquetas de curación | prefijo en la `note` del CSV de curación y una tabla propia |
| Deduplicar versiones del mismo trabajo | dedup por título | marcarlas en la curación (rechazar la versión no publicada) |
| Comunidad por paper en una tabla | columna de comunidad en `read list` | `export --format arrow --network-type bibliographic_coupling` (`community_id`) |
| Abstracts en el CSV de curación | abstract en `curate dump` | unir por `id` con `exports/corpus.arrow` |
| Fusionar dos workspaces | un verbo de fusión | `snapshot create` en uno + `snapshot restore --from-corpus` en el otro |
