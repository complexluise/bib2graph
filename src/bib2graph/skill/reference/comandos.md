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
  (default todo; `--missing type,cited_by_count` completa tipo de obra y citas en
  un store que viene de una versión anterior) · `--scope` (default `active`) ·
  `--preview` (cuenta sin red) · `--email`
- `chain` — `--direction backward|forward|both` (default `both`) · `--depth 1` ·
  `--max-candidates` · `--max-citing` (default 50) · `--preview` · `--since` ·
  origen acotado (excluyentes): `--ids` | `--top N` | `--scope` · `--budget N` ·
  `--materialize` + `--min-scent N` y/o `--max-candidates N` (el backward
  incorpora sus referencias como candidatas; sin él solo las registra)
- `curate dump` (`--scope candidates|seeds|all`, `--out`; trae `abstract`,
  `topics`, `tags`, `work_type`, `cited_by_count` (citas globales del proveedor) y
  `cited_by_in_corpus`; re-dumpear conserva tus columnas y la `note`)
  · `curate apply <csv>` (`--by`; también aplica la columna `tags`) · `curate
  accept|reject` (`--ids`, `--query`, `--year-gte/--year-lte`, `--language`,
  `--type`, `--exclude-type`, `--min-citations`, `--by`) · `curate tag --tag X`
  (capas propias: núcleo, contraste…; mismo direccionamiento, `--remove` las
  quita) · `curate filter` (mismos selectores sin `--ids`/`--query`; rechaza lo
  que NO cumple; `--exclude-type` saca un tópico/subfield de OpenAlex)
- `build` — `--scope active|all|accepted|seeds` (default `active`) · `--tag` ·
  `--spec` · `--min-weight` · `--max-citing` · `--thesaurus` · `--out-dir` · `--email`
- `read list` (`--query`, `--status`, `--seeds|--candidates`, `--year`, `--tag`,
  `--type` (tipo de obra), `--sort order|cited_by_count|year`, `--limit`) ·
  `read stats --group-by status|year|is_seed|language|provider|venue|author|`
  `institution|keyword|label|type` ·
  `read show --id` (id interno, DOI o W…) · `read top` (`--top N`, `--kind`, `--scope`) ·
  `read refs` (referencias más citadas aún no incorporadas: `--top N`, `--scope`,
  `--min-count`, `--no-network`, `--budget`)
- `export` — `--format graphml|csv|arrow|bibtex` · `--scope`/`--tag` (arrow/bibtex) ·
  `--network-type` · `--no-network` · `--fields` (csv/graphml) · `--out-dir`
- `snapshot create` (`--label`, `--out-dir`; nunca pisa uno anterior) ·
  `snapshot restore --from-corpus` · `status` ·
  `validate` · `schema` · `skill add` (`--user|--project`, `--force`,
  `--provider`) · `skill providers`

## Lo que todavía no existe (y el camino honesto hoy)

Pedidos frecuentes del uso real que **no** son comandos ni flags de esta
versión. No los inventes; usá el camino disponible y decíselo al usuario.

| Necesidad | No existe | Camino actual |
|---|---|---|
| Ver cuántos resultados tiene una ecuación | conteo en `seed --preview` | `scripts/contar.py` con el filtro del preview (`ecuaciones.md` §Medir) |
| Filtrar por tipo o idioma al sembrar | campos `type`/`language` en `--spec` | `seed --native` con `type:` y `language:` |
| Deduplicar versiones del mismo trabajo | dedup por título | marcarlas en la curación (rechazar la versión no publicada) |
| Comunidad por paper en una tabla | columna de comunidad en `read list` | `export --format arrow --network-type bibliographic_coupling` (`community_id`) |
| Fusionar dos workspaces | un verbo de fusión | `snapshot create` en uno + `snapshot restore --from-corpus` en el otro |
