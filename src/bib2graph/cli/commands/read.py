"""cli.commands.read — Grupo noun-verb ``b2g read`` (#156/#157, superficie CLI 0.10.0).

Primer grupo noun-verb del repo.  Agrupa lecturas read-only del corpus bajo
el verbo ``read``, con estos subcomandos:

  ``read list``   — lista papers con filtros opcionales (query/status/seeds/year).
  ``read stats``  — estadísticas del corpus agrupadas por status, year o is_seed.
  ``read show``   — fila completa de un paper, resolviendo por id, doi o source_id.
  ``read top``    — nodos más centrales + pares de co-citación con título (#157).
  ``read refs``   — la base intelectual: referencias no incorporadas más citadas (ADR 0064).

Cada subcomando delega la lógica en ``service.reads`` (capa neutral, ADR 0028):
  - ``list_papers``  → ``read list``
  - ``corpus_stats`` → ``read stats``
  - ``get_paper``    → ``read show``
  - ``get_top``      → ``read top``
  - ``get_refs``     → ``read refs``

Decisiones de esta implementación (#156/#157):
  - ``read`` sin subcomando → imprime ayuda y sale con exit 0
    (``invoke_without_command=True`` + check en el body; Click 8.4 usa exit 2
    con ``no_args_is_help=True`` en grupos — workaround deliberado).
  - ``--json`` y ``B2G_JSON`` funcionan en los cuatro subcomandos (ADR 0021 #151).
  - El ``command`` del envelope es la ruta completa (``"read list"``,
    ``"read stats"``, ``"read show"``, ``"read top"``), no solo ``"read"``.
  - ``--seeds`` y ``--candidates`` son mutuamente excluyentes (UsageError exit 1).
  - ``inspect`` permanece intacto; su absorción es del sub-issue #165.
  - ``read top``: red vacía → exit 0 + bloque vacío + reason/fix_command
    (honest-empty).  ``--kind`` inválido → exit 1 (UsageError de Click.Choice,
    remapeado por ``main()``).

Exit codes: 0 éxito, 1 uso (incl. ``--kind`` inválido), 2 datos (paper
inexistente; ``get_top`` con kind inválido llamado directo desde el servicio), 5 store.
"""

from __future__ import annotations

from typing import Any

import click

from bib2graph.cli._envelope import build_envelope, emit, emit_human
from bib2graph.cli._errors import UsageError, handle_errors
from bib2graph.cli._options import (
    json_mode,
    json_option,
    provider_echo,
    reject_email_for,
    resolve_provider,
    source_option,
)
from bib2graph.cli._scope import map_scope
from bib2graph.cli._store import (
    resolve_workspace,
    workspace_echo,
    workspace_walkup_warning,
)
from bib2graph.constants import NetworkKind, Provider

# Grupo raíz


@click.group("read", invoke_without_command=True)
@click.pass_context
def read_grp(ctx: click.Context) -> None:
    """Lee papers del corpus (read-only).

    Subcomandos: list, stats, show, top, refs.

    Ejemplos:
        b2g read list --query "unequal exchange"
        b2g read list --status accepted --json
        b2g read stats --group-by year
        b2g read show --id W2741809807
        b2g read show --id 10.1016/j.ecolecon.2019.01.001
        b2g read top --top 5 --json
        b2g read top --kind cocitation --json
        b2g read refs --top 20
    """
    ctx.ensure_object(dict)
    # Click 8.4: no_args_is_help=True en grupos termina con exit 2 (Missing command).
    # Usamos invoke_without_command=True + check manual para exit 0 correcto.
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


# read list


@read_grp.command("list")
@click.option(
    "--query",
    default=None,
    help="Texto a buscar en el título (substring, sin distinguir mayúsculas ni acentos).",
)
@click.option(
    "--status",
    default=None,
    type=click.Choice(["candidate", "accepted", "rejected"]),
    help="Filtrar por curation_status exacto.",
)
@click.option(
    "--seeds",
    is_flag=True,
    default=False,
    help="Mostrar solo semillas (is_seed=True). Excluyente con --candidates.",
)
@click.option(
    "--candidates",
    is_flag=True,
    default=False,
    help="Mostrar solo no-semillas (is_seed=False). Excluyente con --seeds.",
)
@click.option(
    "--year",
    default=None,
    type=int,
    help="Filtrar por año exacto de publicación.",
)
@click.option(
    "--tag",
    "tags",
    multiple=True,
    help="Solo papers con esta etiqueta de curación (repetible = cualquiera).",
)
@click.option(
    "--type",
    "work_types",
    multiple=True,
    help=(
        "Solo papers de este tipo de obra (work_type: article, preprint, book…; "
        "repetible = cualquiera). Ver 'b2g read stats --group-by type'."
    ),
)
@click.option(
    "--sort",
    "sort",
    default="order",
    show_default=True,
    type=click.Choice(["order", "cited_by_count", "year"]),
    help=(
        "Orden: 'order' = primera aparición; 'cited_by_count' = citas globales "
        "del proveedor desc (sin dato al final); 'year' = más recientes primero."
    ),
)
@click.option(
    "--limit",
    "limit",
    default=None,
    type=click.IntRange(min=1),
    help="Máximo de papers a mostrar (tras ordenar). data.count dice cuántos hay.",
)
@source_option
@json_option
@click.pass_context
@handle_errors("read list")
def list_cmd(
    ctx: click.Context,
    query: str | None,
    status: str | None,
    seeds: bool,
    candidates: bool,
    year: int | None,
    tags: tuple[str, ...],
    work_types: tuple[str, ...],
    sort: str,
    limit: int | None,
    source: str | None,
    json_output: bool,
) -> None:
    """Lista papers del corpus con filtros opcionales.

    Los filtros se combinan con AND lógico.
    Sin filtros devuelve todos los papers.

    Campos devueltos por paper: id, title, year, curation_status, is_seed,
    work_type, cited_by_count, tags.

    \b
    Ejemplos:
      b2g read list --sort cited_by_count --limit 20
      b2g read list --type preprint --json
    """
    if seeds and candidates:
        raise UsageError("--seeds y --candidates son mutuamente excluyentes.")

    is_seed: bool | None = None
    if seeds:
        is_seed = True
    elif candidates:
        is_seed = False

    from bib2graph.service.reads import list_papers

    ws = resolve_workspace(ctx.obj)
    provider, origin = resolve_provider(source, ws)
    data = list_papers(
        ws,
        query=query,
        status=status,
        is_seed=is_seed,
        year=year,
        provider=provider,
        tags=list(tags) if tags else None,
        work_types=list(work_types) if work_types else None,
        sort=sort,
        limit=limit,
    )
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="read list",
            ok=True,
            data=data,
            exit_code=0,
            warnings=workspace_walkup_warning(ws) or None,
        )
        emit(envelope)
    else:
        count = data["count"]
        emit_human(f"Papers encontrados: {count}")
        for paper in data["papers"]:
            seed_marker = " [seed]" if paper.get("is_seed") else ""
            tag_marker = f" {{{', '.join(paper['tags'])}}}" if paper.get("tags") else ""
            cites = paper.get("cited_by_count")
            cite_marker = f"  ({cites} citas)" if cites is not None else ""
            emit_human(
                f"  {paper['id']}  {paper.get('year') or '----'}"
                f"  [{paper.get('curation_status')}]{seed_marker}{tag_marker}"
                f"  {paper.get('title') or ''}{cite_marker}"
            )
        if len(data["papers"]) < count:
            emit_human(f"  … {count - len(data['papers'])} papers más (--limit)")


# read stats

#: Cómo se nombra en modo humano el grupo ``key = null`` de cada dimensión.
_STATS_MISSING_KEY: dict[str, str] = {
    "label": "(sin etiqueta de ecuación)",
    "language": "(sin idioma)",
    "type": "(sin tipo: b2g hydrate --missing type)",
}


@read_grp.command("stats")
@click.option(
    "--group-by",
    "group_by",
    default="status",
    type=click.Choice(
        [
            "status",
            "year",
            "is_seed",
            "language",
            "provider",
            "venue",
            "author",
            "institution",
            "keyword",
            "label",
            "type",
        ]
    ),
    show_default=True,
    help=(
        "Dimensión de agrupación. 'language' agrupa por idioma, de más a menos "
        "papers (key null = sin idioma). 'provider' cuenta todos los carriles del store e ignora --source. "
        "'venue' (revista/fuente), 'author', 'institution' y 'keyword' se ordenan "
        "por conteo desc; las tres últimas son multivaluadas (un paper cuenta una "
        "vez por cada autor/institución/keyword). 'label' agrupa por la etiqueta "
        "de la ecuación que trajo cada paper (seed --label; un paper puede sumar "
        "en varias). 'type' agrupa por tipo de obra (article, preprint, book…; "
        "key null = sin dato: complétalo con 'b2g hydrate --missing type')."
    ),
)
@click.option(
    "--limit",
    "limit",
    default=None,
    type=click.IntRange(min=1),
    help="Máximo de grupos a mostrar (tras ordenar). data.n_groups dice cuántos hay.",
)
@source_option
@json_option
@click.pass_context
@handle_errors("read stats")
def stats_cmd(
    ctx: click.Context,
    group_by: str,
    limit: int | None,
    source: str | None,
    json_output: bool,
) -> None:
    """Estadísticas del corpus agrupadas por una dimensión.

    Dimensiones válidas: status (default), year, is_seed, language, provider,
    venue, author, institution, keyword, label, type.
    """
    from bib2graph.service.reads import corpus_stats

    ws = resolve_workspace(ctx.obj)
    provider, origin = resolve_provider(source, ws)
    data = corpus_stats(ws, group_by=group_by, provider=provider, limit=limit)
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="read stats",
            ok=True,
            data=data,
            exit_code=0,
            warnings=workspace_walkup_warning(ws) or None,
        )
        emit(envelope)
    else:
        emit_human(f"Total papers: {data['total']}")
        emit_human(f"Agrupado por: {data['group_by']}")
        # S-15: el grupo ``key = null`` se nombra, no se imprime "None".
        missing = _STATS_MISSING_KEY.get(data["group_by"], "(sin dato)")
        for group in data["groups"]:
            label = group.get("label")
            if group["key"] is None:
                key = missing
            elif label and label != group["key"]:
                key = f"{label} ({group['key']})"
            else:
                key = group["key"]
            emit_human(f"  {key}: {group['count']}")
        if len(data["groups"]) < data["n_groups"]:
            emit_human(
                f"  … {data['n_groups'] - len(data['groups'])} grupos más (--limit)"
            )
        if data.get("papers_in_multiple_labels"):
            emit_human(
                f"Papers en más de una etiqueta: {data['papers_in_multiple_labels']}"
            )


# read show


@read_grp.command("show")
@click.option(
    "--id",
    "ident",
    required=True,
    help=(
        "Identificador del paper: id interno, DOI o source_id. "
        "Se prueba en ese orden (ADR 0036)."
    ),
)
@source_option
@json_option
@click.pass_context
@handle_errors("read show")
def show_cmd(
    ctx: click.Context,
    ident: str,
    source: str | None,
    json_output: bool,
) -> None:
    """Muestra la fila completa de un paper.

    Resuelve --id contra id, doi y source_id (en ese orden de prioridad).
    Devuelve ~14 campos: id, source_id, doi, title, year, abstract, is_seed,
    curation_status, authors_raw, authors_id, keywords_id, references_id,
    cited_by_id, provenance.
    """
    from bib2graph.service.reads import get_paper

    ws = resolve_workspace(ctx.obj)
    provider, origin = resolve_provider(source, ws)
    data = get_paper(ws, ident, provider=provider)
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="read show",
            ok=True,
            data=data,
            exit_code=0,
            warnings=workspace_walkup_warning(ws) or None,
        )
        emit(envelope)
    else:
        emit_human(f"id:               {data.get('id')}")
        emit_human(f"title:            {data.get('title')}")
        emit_human(f"year:             {data.get('year')}")
        emit_human(f"doi:              {data.get('doi')}")
        emit_human(f"source_id:        {data.get('source_id')}")
        emit_human(f"curation_status:  {data.get('curation_status')}")
        emit_human(f"is_seed:          {data.get('is_seed')}")
        equivalents = data.get("equivalents") or []
        if equivalents:
            listed = ", ".join(
                f"{e['id']} ({', '.join(e['providers'])})" for e in equivalents
            )
            emit_human(f"Equivalentes:     {listed}")
        abstract = data.get("abstract") or ""
        emit_human(
            f"abstract:         {abstract[:120]}{'…' if len(abstract) > 120 else ''}"
        )


# read top

_NETWORK_KIND_CHOICES: list[str] = [nk.value for nk in NetworkKind]


@read_grp.command("top")
@click.option(
    "--top",
    "-n",
    "n",
    default=10,
    type=int,
    show_default=True,
    help="Número de nodos/pares a mostrar.",
)
@click.option(
    "--kind",
    default=NetworkKind.BIBLIOGRAPHIC_COUPLING.value,
    show_default=True,
    type=click.Choice(_NETWORK_KIND_CHOICES),
    help="Tipo de red para el bloque de nodos centrales.",
)
@click.option(
    "--scope",
    "scope",
    type=click.Choice(["active", "all", "accepted", "seeds"]),
    default="active",
    show_default=True,
    help=(
        "Subconjunto del corpus sobre el que se calcula la red (igual que "
        "'b2g build --scope'). 'active' (default) = todo menos los rechazados; "
        "'all' = incluye rechazados; 'accepted' = semillas + aceptados, sin "
        "rechazados; 'seeds' = solo semillas."
    ),
)
@click.option(
    "--by-community",
    "by_community",
    is_flag=True,
    default=False,
    help=(
        "Agrega el top --k de cada comunidad (≥2 nodos) de la red --kind, por "
        "intra_community_pagerank. Usa la partición del último 'b2g build' si "
        "está al día (misma que los exports); si no, la recomputa."
    ),
)
@click.option(
    "--k",
    "k",
    default=5,
    show_default=True,
    type=click.IntRange(min=1),
    help="Nodos por comunidad con --by-community.",
)
@source_option
@json_option
@click.pass_context
@handle_errors("read top")
def top_cmd(
    ctx: click.Context,
    n: int,
    kind: str,
    scope: str,
    by_community: bool,
    k: int,
    source: str | None,
    json_output: bool,
) -> None:
    """Muestra los nodos más centrales y los pares de co-citación con título.

    Dos bloques de salida:

    \b
      central    — top N nodos de la red --kind, ordenados por degree_centrality
                   descendente.  Default: bibliographic_coupling (robusto en
                   one-shot frío, no requiere enrich previo).
      cocitation — top N pares de co-citación por peso, SIEMPRE desde la red
                   cocitation (requiere cited_by_id poblado: por un
                   'b2g chain --direction forward' previo o la pasada cited_by
                   de 'b2g build').  Si la red está vacía → bloque vacío con
                   reason/fix_command (honest-empty, exit 0).

    No requiere 'b2g build' previo: recomputa en tiempo de lectura.
    """
    from bib2graph.service.reads import get_top

    ws = resolve_workspace(ctx.obj)
    provider, origin = resolve_provider(source, ws)
    data = get_top(
        ws,
        n=n,
        kind=kind,
        provider=provider,
        scope=map_scope(scope),
        by_community=by_community,
        k=k,
    )
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="read top",
            ok=True,
            data=data,
            exit_code=0,
            warnings=workspace_walkup_warning(ws) or None,
        )
        emit(envelope)
    else:
        emit_human(f"Nodos centrales ({kind}) — top {n}:")
        for node in data["central"]:
            dc = node["degree_centrality"]
            title_str = node.get("title") or node["id"]
            emit_human(f"  {node['id']}  dc={dc:.4f}  {title_str}")

        emit_human(f"\nPares de co-citación — top {n}:")
        for pair in data["cocitation"]:
            src = pair.get("source_title") or pair["source"]
            tgt = pair.get("target_title") or pair["target"]
            emit_human(f"  [{pair['weight']}]  {src}  ↔  {tgt}")

        if "reason" in data:
            emit_human(f"\nCo-citación vacía: {data['reason']}")
            if data.get("fix_command"):
                emit_human(f"Solución: {data['fix_command']}")
        if by_community:
            part = data["partition"]
            emit_human(
                f"\nPor comunidad ({kind}, partición: {part['source']}) — top {k} "
                "por intra_community_pagerank:"
            )
            for block in data["by_community"]:
                emit_human(f"  Comunidad {block['community']} ({block['size']} nodos):")
                for node in block["top"]:
                    pr = node["intra_community_pagerank"]
                    emit_human(
                        f"    {node['id']}  pr={pr:.4f}  {node.get('title') or ''}"
                    )
            if data["singletons"]:
                emit_human(
                    f"  ({data['singletons']} comunidades de un solo nodo omitidas)"
                )


# read refs


def _refs_source(provider: Provider, email: str | None) -> Any:
    """Source con la que ``read refs`` resuelve metadatos (punto de inyección en tests)."""
    from bib2graph.sources.registry import make_source

    return make_source(provider, email=email)


@read_grp.command("refs")
@click.option(
    "--top",
    "-n",
    "n",
    default=20,
    type=int,
    show_default=True,
    help="Cuántas referencias mostrar.",
)
@click.option(
    "--scope",
    "scope",
    type=click.Choice(["active", "all", "accepted", "seeds"]),
    default="active",
    show_default=True,
    help=(
        "Qué papers cuentan como citantes. 'active' (default) = todo menos los "
        "rechazados; 'accepted' = semillas + aceptados; 'seeds' = solo semillas; "
        "'all' = incluye rechazados."
    ),
)
@click.option(
    "--min-count",
    "min_count",
    default=1,
    type=int,
    show_default=True,
    help="Solo referencias citadas por al menos N papers del scope.",
)
@click.option(
    "--no-network",
    "no_network",
    is_flag=True,
    default=False,
    help=(
        "No resuelve títulos por red: muestra ids y los DOIs que ya hay en la "
        "biblioteca (references_doi y caché refs→DOI)."
    ),
)
@click.option(
    "--budget",
    "budget",
    type=int,
    default=None,
    help=(
        "Tope de requests para resolver títulos (un request por lote de 100 "
        "referencias). Sin límite por defecto."
    ),
)
@click.option(
    "--email",
    default=None,
    help="Email para el polite pool de OpenAlex.",
)
@source_option
@json_option
@click.pass_context
@handle_errors("read refs")
def refs_cmd(
    ctx: click.Context,
    n: int,
    scope: str,
    min_count: int,
    no_network: bool,
    budget: int | None,
    email: str | None,
    source: str | None,
    json_output: bool,
) -> None:
    """Muestra la base intelectual: las referencias que el corpus cita y NO incorporó.

    Ordena las referencias por cuántos papers del scope las citan (la misma
    señal que el scent backward de 'b2g chain') y resuelve título, año y DOI
    por lotes.  Consolida como una sola entrada los ids de motor con el
    mismo DOI.  Es una lectura: no modifica la biblioteca.

    Para incorporarlas al corpus como candidatas:
    'b2g chain --direction backward --materialize --min-scent N'.
    """
    from bib2graph.service.reads import get_refs

    ws = resolve_workspace(ctx.obj)
    provider, origin = resolve_provider(source, ws)
    reject_email_for(provider, email)
    if no_network and (budget is not None or email is not None):
        raise UsageError("--no-network no usa red: quita --budget/--email.")
    refs_source = None if no_network else _refs_source(provider, email)
    data = get_refs(
        ws,
        n=n,
        scope=map_scope(scope),
        min_count=min_count,
        provider=provider,
        source=refs_source,
        budget=budget,
    )
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)
    refs_warns: list[str] = list(data.pop("warnings", None) or [])

    if json_mode(json_output):
        envelope = build_envelope(
            command="read refs",
            ok=True,
            data=data,
            exit_code=0,
            warnings=(refs_warns + workspace_walkup_warning(ws)) or None,
        )
        emit(envelope)
        return

    emit_human(
        f"Referencias sin incorporar (scope {data['scope']}): {data['total']} "
        f"— top {len(data['refs'])}"
    )
    for ref in data["refs"]:
        label = ref.get("title") or ref.get("doi") or "(sin resolver)"
        year = ref.get("year") or "----"
        aliases = f"  (+{', '.join(ref['aliases'])})" if ref["aliases"] else ""
        emit_human(f"  [{ref['count']:>3}]  {ref['ref_id']}  {year}  {label}{aliases}")
    if data.get("reason"):
        emit_human(data["reason"])
    if data.get("fix_command"):
        emit_human(f"\nIncorporarlas como candidatas: {data['fix_command']}")
    for warning in refs_warns:
        emit_human(f"Aviso: {warning}")
