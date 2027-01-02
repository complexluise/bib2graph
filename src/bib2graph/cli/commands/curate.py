"""cli.commands.curate — Grupo noun-verb ``b2g curate`` (#155, superficie CLI 0.10.0).

Convierte ``curate`` de comando plano con flags en un **grupo noun-verb** con
cinco subcomandos:

  ``curate dump``    — exporta papers a CSV para revisión offline.
  ``curate apply``   — reimporta decisiones desde el CSV editado.
  ``curate accept``  — acepta papers por id (transversal, sin FSM).
  ``curate reject``  — rechaza papers por id (transversal, sin FSM).
  ``curate tag``     — etiqueta papers con capas propias (ADR 0069, sin FSM).
  ``curate filter``  — aplica filtros PRISMA y transiciona a FILTERED.

Molde: ``read.py`` (#156/#157) — grupo noun-verb con ``invoke_without_command=True``
y check manual para exit 0 sin subcomando (Click 8.4 usa exit 2 con
``no_args_is_help=True`` en grupos).

BREAKING (#155):
  - ``curate --dump`` y ``curate --from-csv`` eliminados (sin alias).
  - ``curate --all`` eliminado; usar ``curate dump --scope all``.

TRANSVERSAL (ADR 0016 enmendado, R3):
  ``dump``, ``apply``, ``accept`` y ``reject`` son transversales: no transicionan
  el CycleState.  ``filter`` SÍ transiciona a FILTERED (el verbo define la
  transición, precedente D1 de #159).

Curación masiva declarativa (#308):
  ``accept`` y ``reject`` aceptan, además de ``--ids`` enumerados, un
  SELECTOR declarativo: ``--query`` (substring de título, mismo criterio
  que ``read list --query``) y/o metadata ``--year-gte/lte``,
  ``--language``, ``--type``, ``--min-citations`` (misma semántica que
  ``filter``). El conjunto afectado es la UNIÓN de ``--ids`` y lo que
  matchea el selector — se pueden combinar libremente. Sin ``--ids`` ni
  selector → error de uso (exit 1).

Capa de servicios (#155):
  Toda la lógica vive en ``service.curate``; este módulo son shims delgados
  que inyectan el reloj (frontera CLI, R2/ADR 0017) y emiten el envelope.

Backward compat con tests existentes:
  ``CSV_COLUMNS``, ``CURATE_CSV_FILENAME``, ``CSV_REQUIRED_COLUMNS``,
  ``VALID_DECISIONS``, ``VALID_SCOPES``, ``run_curate_dump``,
  ``run_curate_from_csv`` se re-exportan desde ``service.curate`` para que los
  tests que importan de ``bib2graph.cli.commands.curate`` sigan funcionando.

Flujo canónico:
    b2g curate dump                          # exporta candidatos a curacion.csv
    b2g curate dump --scope all              # exporta todo el corpus
    b2g curate dump --out mi.csv             # override de ruta
    b2g curate apply curacion.csv            # aplica decisiones
    b2g curate apply curacion.csv --by maria # con identificador de curador
    b2g curate accept --ids W1 --ids W2      # acepta por id
    b2g curate reject --ids W3               # rechaza por id
    b2g curate accept --year-gte 2015        # acepta por selector (masivo)
    b2g curate reject --query "erratum"      # rechaza por selector (masivo)
    b2g curate filter --year-gte 2018        # filtra y transiciona a FILTERED
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

import click

from bib2graph.cli._envelope import build_envelope, emit, emit_human
from bib2graph.cli._errors import handle_errors
from bib2graph.cli._options import (
    json_mode,
    json_option,
    provider_echo,
    resolve_provider,
    source_option,
)
from bib2graph.cli._store import (
    resolve_workspace,
    workspace_echo,
    workspace_walkup_warning,
)
from bib2graph.service.curate import (
    CSV_COLUMNS,
    CSV_REQUIRED_COLUMNS,
    CURATE_CSV_FILENAME,
    VALID_DECISIONS,
    VALID_SCOPES,
    run_curate_dump,
    run_curate_from_csv,
)

__all__ = [
    "CSV_COLUMNS",
    "CSV_REQUIRED_COLUMNS",
    "CURATE_CSV_FILENAME",
    "VALID_DECISIONS",
    "VALID_SCOPES",
    "curate_grp",
    "run_curate_dump",
    "run_curate_from_csv",
]


#: Tipos de obra (``work_type``, vocabulario de OpenAlex).  En ``curate``,
#: ``--topic``/``--type`` filtra por tópico/área; un valor de esta lista casi
#: seguro buscaba el tipo de obra (simulaciones pre-release 0.18).
_WORK_TYPE_VALUES: frozenset[str] = frozenset(
    {
        "article",
        "book",
        "book-chapter",
        "dataset",
        "dissertation",
        "editorial",
        "erratum",
        "letter",
        "other",
        "paratext",
        "peer-review",
        "preprint",
        "reference-entry",
        "report",
        "retraction",
        "review",
        "standard",
    }
)


def _topic_selector_warnings(
    type_in: tuple[str, ...], exclude_type: tuple[str, ...]
) -> list[str]:
    """Aviso si ``--topic``/``--type`` recibe un tipo de obra en vez de un tópico."""
    suspicious = sorted(
        {v for v in (*type_in, *exclude_type) if v.strip().lower() in _WORK_TYPE_VALUES}
    )
    if not suspicious:
        return []
    shown = ", ".join(f"'{v}'" for v in suspicious)
    return [
        f"en 'b2g curate', --topic/--type filtra por tópico o área, no por tipo de "
        f"obra: {shown} es un tipo de obra (work_type) y no va a coincidir con "
        "ningún tópico. Para ver los papers por tipo de obra usa 'b2g read list "
        "--type <tipo>' o 'b2g read stats --group-by type'."
    ]


# Grupo raíz
@click.group("curate", invoke_without_command=True)
@click.pass_context
def curate_grp(ctx: click.Context) -> None:
    """Curación del corpus: dump, apply, accept, reject, tag, filter, dedup.

    Subcomandos: dump, apply, accept, reject, tag, filter, dedup.

    Ejemplos:
        b2g curate dump
        b2g curate dump --scope all
        b2g curate apply curacion.csv
        b2g curate accept --ids W1 --ids W2
        b2g curate reject --ids W3
        b2g curate accept --year-gte 2015
        b2g curate reject --query "erratum"
        b2g curate tag --tag nucleo --ids W1 --ids W2
        b2g curate filter --year-gte 2018 --year-lte 2024
        b2g curate filter --exclude-type "Political Science and International Relations"
    """
    ctx.ensure_object(dict)
    # Click 8.4: no_args_is_help=True en grupos termina con exit 2.
    # Usamos invoke_without_command=True + check manual para exit 0 correcto.
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


# curate dump
@curate_grp.command("dump")
@click.option(
    "--out",
    "out_override",
    default=None,
    type=click.Path(),
    help=(
        "Ruta de salida del CSV. Override del default <workspace>/exports/curacion.csv."
    ),
)
@click.option(
    "--scope",
    default="candidates",
    type=click.Choice(["candidates", "seeds", "all"]),
    show_default=True,
    help=(
        "Qué papers exportar. "
        "'candidates' (default) = forrajeados a revisar (is_seed=False, status=candidate). "
        "'seeds' = semillas originales. "
        "'all' = todo el corpus."
    ),
)
@source_option
@json_option
@click.pass_context
@handle_errors("curate dump")
def dump_cmd(
    ctx: click.Context,
    out_override: str | None,
    scope: str,
    source: str | None,
    json_output: bool,
) -> None:
    """Exporta papers a CSV para revisión offline.

    Por defecto exporta solo los candidatos forrajeados (is_seed=False,
    status=candidate).  Edita las columnas 'decision', 'tags' y 'note'
    en Excel/Calc y luego reimporta con 'b2g curate apply'.  Incluye
    'abstract', 'topics', 'work_type', 'cited_by_count' (citas
    globales del proveedor) y 'cited_by_in_corpus'.  Re-dumpear sobre el mismo
    archivo conserva por id la 'note' y las columnas que agregaste.

    Curación TRANSVERSAL: no transiciona el CycleState.
    """
    from pathlib import Path

    ws = resolve_workspace(ctx.obj)
    provider, origin = resolve_provider(source, ws)
    store_path = ws.library_path

    if out_override is not None:
        out_path = Path(out_override)
    else:
        out_path = ws.exports_dir / CURATE_CSV_FILENAME

    data = run_curate_dump(
        store_path,
        out_path=out_path,
        scope=scope,
        provider=provider,
        legacy_provider=ws.provider,
    )

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="curate dump",
            ok=True,
            data=data,
            exit_code=0,
            warnings=workspace_walkup_warning(ws) or None,
        )
        emit(envelope)
    else:
        emit_human(f"Exportados {data['papers_exported']} papers a: {data['csv_path']}")


# curate apply
@curate_grp.command("apply")
@click.argument("csv_file", type=click.Path())
@click.option(
    "--by",
    default="cli",
    show_default=True,
    help="Identificador de quien decide (curador).",
)
@source_option
@json_option
@click.pass_context
@handle_errors("curate apply")
def apply_cmd(
    ctx: click.Context,
    csv_file: str,
    by: str,
    source: str | None,
    json_output: bool,
) -> None:
    """Reimporta decisiones de curación desde CSV al corpus.

    CSV_FILE es el archivo CSV editado producido por 'b2g curate dump'.
    Solo las columnas 'id' y 'decision' son requeridas; el resto se ignora
    (garantiza round-trip dump→apply aunque el CSV tenga columnas extra).
    Si trae 'tags', las etiquetas de cada paper quedan como dice su celda
    ('nucleo | contraste'; vacía = sin etiquetas).

    Decisiones aceptadas: accepted, rejected, undecided (no-op).  Se aplican
    en lote (una transacción); el progreso va a stderr.

    Idempotente: reimportar el mismo CSV produce el mismo estado final.

    Curación TRANSVERSAL: no transiciona el CycleState.
    """
    ws = resolve_workspace(ctx.obj)
    provider, origin = resolve_provider(source, ws)
    store_path = ws.library_path

    # R2: el reloj se inyecta en la frontera CLI (ADR 0017 enmendado).
    now = datetime.now(UTC)
    # ADR 0069 D4: progreso por fase a stderr solo en modo humano (el stdout
    # JSON queda limpio para agentes).
    json_out = json_mode(json_output)
    data = run_curate_from_csv(
        store_path,
        csv_file,
        by=by,
        decided_at=now,
        provider=provider,
        legacy_provider=ws.provider,
        progress=None if json_out else _progress_to_stderr,
    )

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)
    # G3-18: aviso de lectura en cp1252 (CSV guardado por Excel en Windows).
    apply_warnings: list[str] = list(data.pop("warnings", None) or [])

    if json_out:
        envelope = build_envelope(
            command="curate apply",
            ok=True,
            data=data,
            exit_code=0,
            warnings=(apply_warnings + workspace_walkup_warning(ws)) or None,
        )
        emit(envelope)
    else:
        for w in apply_warnings:
            emit_human(f"Advertencia: {w}")
        emit_human(
            f"Importados: {data['accepted_count']} aceptados, "
            f"{data['rejected_count']} rechazados, "
            f"{data['skipped_count']} sin cambio (undecided)."
        )
        if data.get("tags_updated_count"):
            emit_human(
                f"Etiquetas actualizadas en {data['tags_updated_count']} papers."
            )
        if data["not_found_count"] > 0:
            emit_human(
                f"Advertencia: {data['not_found_count']} IDs del CSV no se "
                "encontraron en el corpus (posibles typos). "
                "Verifica con 'b2g read list' o 'b2g status'."
            )


# curate accept
@curate_grp.command("accept")
@click.option(
    "--ids",
    multiple=True,
    help="IDs de papers a aceptar (repetible: --ids ID1 --ids ID2).",
)
@click.option(
    "--query",
    default=None,
    help=(
        "Selector: texto a buscar en el título (substring, sin distinguir mayúsculas ni acentos; "
        "mismo criterio que 'read list --query')."
    ),
)
@click.option(
    "--year-gte", type=int, default=None, help="Selector: incluir años >= este valor."
)
@click.option(
    "--year-lte", type=int, default=None, help="Selector: incluir años <= este valor."
)
@click.option(
    "--language",
    multiple=True,
    help="Selector: códigos ISO 639-1 a incluir (repetible).",
)
@click.option(
    "--topic",
    "--type",
    "type_in",
    multiple=True,
    help=(
        "Selector: tópico/área de investigación a incluir (repetible; en "
        "OpenAlex: tópico primario, subfield, field o dominio). NO es el tipo de "
        "obra (article, book…): para eso, 'b2g read list --type'. --type es el "
        "nombre histórico de --topic."
    ),
)
@click.option(
    "--exclude-topic",
    "--exclude-type",
    "exclude_type",
    multiple=True,
    help=(
        "Selector: excluir papers con este tópico/área (repetible; en OpenAlex: "
        "tópico primario, subfield, field o dominio). Los papers sin tópico no "
        "se excluyen. --exclude-type es el nombre histórico de --exclude-topic."
    ),
)
@click.option(
    "--min-citations",
    type=int,
    default=None,
    help="Selector: mínimo de citantes en cited_by_id.",
)
@click.option(
    "--by",
    default="cli",
    show_default=True,
    help="Identificador de quien decide.",
)
@source_option
@json_option
@click.pass_context
@handle_errors("curate accept")
def curate_accept_cmd(
    ctx: click.Context,
    ids: tuple[str, ...],
    query: str | None,
    year_gte: int | None,
    year_lte: int | None,
    language: tuple[str, ...],
    type_in: tuple[str, ...],
    exclude_type: tuple[str, ...],
    min_citations: int | None,
    by: str,
    source: str | None,
    json_output: bool,
) -> None:
    """Marca papers como accepted en el corpus.

    Acepta ``--ids`` enumerados y/o un SELECTOR declarativo (``--query``,
    ``--year-gte/lte``, ``--language``, ``--type``, ``--min-citations`` —
    misma semántica que ``curate filter``). El conjunto afectado es la
    UNIÓN de ambos: si das solo ``--ids``, se comporta como antes; si das
    solo selector, acepta todo lo que matchea; si das ambos, acepta la
    unión (no hace falta que se solapen).

    Curación TRANSVERSAL: no transiciona el CycleState.  Disponible en
    cualquier estado del lazo (Nota 05 §4, ADR 0016 enmendado R3).
    """
    from bib2graph.service.curate import accept_papers

    ws = resolve_workspace(ctx.obj)
    topic_warns = _topic_selector_warnings(type_in, exclude_type)
    provider, origin = resolve_provider(source, ws)
    now = datetime.now(UTC)
    data = accept_papers(
        ws.library_path,
        list(ids),
        provider=provider,
        legacy_provider=ws.provider,
        by=by,
        decided_at=now,
        query=query,
        year_gte=year_gte,
        year_lte=year_lte,
        language=list(language) if language else None,
        type_in=list(type_in) if type_in else None,
        exclude_type=list(exclude_type) if exclude_type else None,
        min_citations=min_citations,
    )

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="curate accept",
            ok=True,
            data=data,
            exit_code=0,
            warnings=(topic_warns + workspace_walkup_warning(ws)) or None,
        )
        emit(envelope)
    else:
        for w in topic_warns:
            print(f"AVISO: {w}", file=sys.stderr)
        emit_human(f"Aceptados {data['accepted_count']} papers.")


# curate reject
@curate_grp.command("reject")
@click.option(
    "--ids",
    multiple=True,
    help="IDs de papers a rechazar (repetible: --ids ID1 --ids ID2).",
)
@click.option(
    "--query",
    default=None,
    help=(
        "Selector: texto a buscar en el título (substring, sin distinguir mayúsculas ni acentos; "
        "mismo criterio que 'read list --query')."
    ),
)
@click.option(
    "--year-gte", type=int, default=None, help="Selector: incluir años >= este valor."
)
@click.option(
    "--year-lte", type=int, default=None, help="Selector: incluir años <= este valor."
)
@click.option(
    "--language",
    multiple=True,
    help="Selector: códigos ISO 639-1 a incluir (repetible).",
)
@click.option(
    "--topic",
    "--type",
    "type_in",
    multiple=True,
    help=(
        "Selector: tópico/área de investigación a incluir (repetible; en "
        "OpenAlex: tópico primario, subfield, field o dominio). NO es el tipo de "
        "obra (article, book…): para eso, 'b2g read list --type'. --type es el "
        "nombre histórico de --topic."
    ),
)
@click.option(
    "--exclude-topic",
    "--exclude-type",
    "exclude_type",
    multiple=True,
    help=(
        "Selector: excluir papers con este tópico/área (repetible; en OpenAlex: "
        "tópico primario, subfield, field o dominio). Los papers sin tópico no "
        "se excluyen. --exclude-type es el nombre histórico de --exclude-topic."
    ),
)
@click.option(
    "--min-citations",
    type=int,
    default=None,
    help="Selector: mínimo de citantes en cited_by_id.",
)
@click.option(
    "--by",
    default="cli",
    show_default=True,
    help="Identificador de quien decide.",
)
@source_option
@json_option
@click.pass_context
@handle_errors("curate reject")
def curate_reject_cmd(
    ctx: click.Context,
    ids: tuple[str, ...],
    query: str | None,
    year_gte: int | None,
    year_lte: int | None,
    language: tuple[str, ...],
    type_in: tuple[str, ...],
    exclude_type: tuple[str, ...],
    min_citations: int | None,
    by: str,
    source: str | None,
    json_output: bool,
) -> None:
    """Marca papers como rejected en el corpus.

    Acepta ``--ids`` enumerados y/o un SELECTOR declarativo (``--query``,
    ``--year-gte/lte``, ``--language``, ``--type``, ``--min-citations`` —
    misma semántica que ``curate filter``). El conjunto afectado es la
    UNIÓN de ambos: si das solo ``--ids``, se comporta como antes; si das
    solo selector, rechaza todo lo que matchea; si das ambos, rechaza la
    unión (no hace falta que se solapen).

    A diferencia de ``curate filter``, este comando rechaza EXACTAMENTE lo
    que matchea el selector/ids (sin excepción para ``accepted``) y NO
    transiciona el CycleState (curación transversal, Nota 05 §4).

    Curación TRANSVERSAL: no transiciona el CycleState.  Disponible en
    cualquier estado del lazo (Nota 05 §4, ADR 0016 enmendado R3).
    """
    from bib2graph.service.curate import reject_papers

    ws = resolve_workspace(ctx.obj)
    topic_warns = _topic_selector_warnings(type_in, exclude_type)
    provider, origin = resolve_provider(source, ws)
    now = datetime.now(UTC)
    data = reject_papers(
        ws.library_path,
        list(ids),
        provider=provider,
        legacy_provider=ws.provider,
        by=by,
        decided_at=now,
        query=query,
        year_gte=year_gte,
        year_lte=year_lte,
        language=list(language) if language else None,
        type_in=list(type_in) if type_in else None,
        exclude_type=list(exclude_type) if exclude_type else None,
        min_citations=min_citations,
    )

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="curate reject",
            ok=True,
            data=data,
            exit_code=0,
            warnings=(topic_warns + workspace_walkup_warning(ws)) or None,
        )
        emit(envelope)
    else:
        for w in topic_warns:
            print(f"AVISO: {w}", file=sys.stderr)
        emit_human(f"Rechazados {data['rejected_count']} papers.")


def _progress_to_stderr(msg: str) -> None:
    """Callback de progreso de ``curate apply`` (stderr, modo humano)."""
    click.echo(msg, err=True)


# curate tag
@curate_grp.command("tag")
@click.option(
    "--tag",
    "tags",
    multiple=True,
    required=True,
    help="Etiqueta (capa) a aplicar, p. ej. nucleo o contraste (repetible).",
)
@click.option(
    "--remove",
    is_flag=True,
    default=False,
    help="Quita las etiquetas en vez de agregarlas.",
)
@click.option(
    "--ids",
    multiple=True,
    help="IDs de papers a etiquetar (repetible: --ids ID1 --ids ID2).",
)
@click.option(
    "--query",
    default=None,
    help="Selector: texto a buscar en el título (substring, sin distinguir mayúsculas ni acentos).",
)
@click.option(
    "--year-gte", type=int, default=None, help="Selector: incluir años >= este valor."
)
@click.option(
    "--year-lte", type=int, default=None, help="Selector: incluir años <= este valor."
)
@click.option(
    "--language",
    multiple=True,
    help="Selector: códigos ISO 639-1 a incluir (repetible).",
)
@click.option(
    "--topic",
    "--type",
    "type_in",
    multiple=True,
    help=(
        "Selector: tópico/área de investigación a incluir (repetible; en "
        "OpenAlex: tópico primario, subfield, field o dominio). NO es el tipo de "
        "obra (article, book…): para eso, 'b2g read list --type'. --type es el "
        "nombre histórico de --topic."
    ),
)
@click.option(
    "--exclude-topic",
    "--exclude-type",
    "exclude_type",
    multiple=True,
    help=(
        "Selector: excluir papers con este tópico/área (repetible; en OpenAlex: "
        "tópico primario, subfield, field o dominio). Los papers sin tópico no "
        "se excluyen. --exclude-type es el nombre histórico de --exclude-topic."
    ),
)
@click.option(
    "--min-citations",
    type=int,
    default=None,
    help="Selector: mínimo de citantes en cited_by_id.",
)
@click.option(
    "--by",
    default="cli",
    show_default=True,
    help="Identificador de quien etiqueta.",
)
@source_option
@json_option
@click.pass_context
@handle_errors("curate tag")
def curate_tag_cmd(
    ctx: click.Context,
    tags: tuple[str, ...],
    remove: bool,
    ids: tuple[str, ...],
    query: str | None,
    year_gte: int | None,
    year_lte: int | None,
    language: tuple[str, ...],
    type_in: tuple[str, ...],
    exclude_type: tuple[str, ...],
    min_citations: int | None,
    by: str,
    source: str | None,
    json_output: bool,
) -> None:
    """Etiqueta papers con capas propias (núcleo, contraste, …).

    Las etiquetas son ortogonales a accepted/rejected: un paper puede tener
    varias. Se direcciona igual que ``curate accept``: ``--ids`` y/o selector
    (unión). Con ``--remove`` se quitan. Después se filtra con ``--tag`` en
    ``build``, ``read list`` y ``export --format arrow|bibtex``.

    Curación TRANSVERSAL: no transiciona el CycleState.
    """
    from bib2graph.service.curate import tag_papers

    ws = resolve_workspace(ctx.obj)
    topic_warns = _topic_selector_warnings(type_in, exclude_type)
    provider, origin = resolve_provider(source, ws)
    now = datetime.now(UTC)
    data = tag_papers(
        ws.library_path,
        list(ids),
        tags=list(tags),
        remove=remove,
        provider=provider,
        legacy_provider=ws.provider,
        by=by,
        tagged_at=now,
        query=query,
        year_gte=year_gte,
        year_lte=year_lte,
        language=list(language) if language else None,
        type_in=list(type_in) if type_in else None,
        exclude_type=list(exclude_type) if exclude_type else None,
        min_citations=min_citations,
    )

    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="curate tag",
            ok=True,
            data=data,
            exit_code=0,
            warnings=(topic_warns + workspace_walkup_warning(ws)) or None,
        )
        emit(envelope)
    else:
        for w in topic_warns:
            print(f"AVISO: {w}", file=sys.stderr)
        verb = "Quitadas" if remove else "Aplicadas"
        emit_human(
            f"{verb} etiquetas {', '.join(data['tags'])} en {data['papers_count']} "
            f"papers ({data['changed_count']} cambios)."
        )


# curate filter
@curate_grp.command("filter")
@click.option("--year-gte", type=int, default=None, help="Incluir años >= este valor.")
@click.option("--year-lte", type=int, default=None, help="Incluir años <= este valor.")
@click.option(
    "--language",
    multiple=True,
    help="Códigos ISO 639-1 a incluir (repetible: --language en --language es).",
)
@click.option(
    "--topic",
    "--type",
    "type_in",
    multiple=True,
    help=(
        "Selector: tópico/área de investigación a incluir (repetible; en "
        "OpenAlex: tópico primario, subfield, field o dominio). NO es el tipo de "
        "obra (article, book…): para eso, 'b2g read list --type'. --type es el "
        "nombre histórico de --topic."
    ),
)
@click.option(
    "--exclude-topic",
    "--exclude-type",
    "exclude_type",
    multiple=True,
    help=(
        "Excluir papers con este tópico/área (repetible; en OpenAlex: tópico "
        "primario, subfield, field o dominio). Los papers sin tópico se conservan. "
        "--exclude-type es el nombre histórico de --exclude-topic."
    ),
)
@click.option(
    "--min-citations",
    type=int,
    default=None,
    help="Mínimo de citantes en cited_by_id.",
)
@source_option
@json_option
@click.pass_context
@handle_errors("curate filter")
def curate_filter_cmd(
    ctx: click.Context,
    year_gte: int | None,
    year_lte: int | None,
    language: tuple[str, ...],
    type_in: tuple[str, ...],
    exclude_type: tuple[str, ...],
    min_citations: int | None,
    source: str | None,
    json_output: bool,
) -> None:
    """Aplica filtros PRISMA al corpus (marca rejected, no borra).

    Tras el filtro, el estado del lazo transiciona a FILTERED.

    Este es el único subcomando de ``curate`` que transiciona el CycleState
    (el verbo define la transición — precedente D1 de #159).
    """
    from bib2graph.service.curate import filter_corpus

    ws = resolve_workspace(ctx.obj)
    topic_warns = _topic_selector_warnings(type_in, exclude_type)
    provider, origin = resolve_provider(source, ws)
    # R2: el reloj se inyecta en la frontera CLI (ADR 0017 enmendado).
    now = datetime.now(UTC)
    data = filter_corpus(
        ws.library_path,
        provider=provider,
        legacy_provider=ws.provider,
        year_gte=year_gte,
        year_lte=year_lte,
        language=list(language) if language else None,
        type_in=list(type_in) if type_in else None,
        exclude_type=list(exclude_type) if exclude_type else None,
        min_citations=min_citations,
        decided_at=now,
    )

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="curate filter",
            ok=True,
            data=data,
            exit_code=0,
            warnings=(topic_warns + workspace_walkup_warning(ws)) or None,
        )
        emit(envelope)
    else:
        for w in topic_warns:
            print(f"AVISO: {w}", file=sys.stderr)
        emit_human(f"Filtros aplicados: {data['criteria_applied']}")
        for step in data["steps"]:
            emit_human(
                f"  {step['name']}: {step['count_before']} → {step['count_after']} "
                f"(-{step['excluded']})"
            )
        emit_human(f"Total en corpus: {data['total_papers']}")


# curate dedup (#441, ADR 0070)
@curate_grp.command("dedup")
@click.option(
    "--apply/--preview",
    "apply_",
    default=False,
    show_default=True,
    help=(
        "--preview (default) solo lista los grupos; --apply rechaza las versiones "
        "no canónicas con la nota duplicado_de:<id>."
    ),
)
@click.option(
    "--threshold",
    type=float,
    default=0.90,
    show_default=True,
    help="Similitud mínima de títulos (0-1, rapidfuzz token_sort_ratio).",
)
@click.option(
    "--year-window",
    type=int,
    default=1,
    show_default=True,
    help="Diferencia máxima de años entre versiones del mismo trabajo.",
)
@click.option(
    "--by",
    default="cli",
    show_default=True,
    help="Identificador de quien decide (solo con --apply).",
)
@source_option
@json_option
@click.pass_context
@handle_errors("curate dedup")
def curate_dedup_cmd(
    ctx: click.Context,
    apply_: bool,
    threshold: float,
    year_window: int,
    by: str,
    source: str | None,
    json_output: bool,
) -> None:
    """Detecta versiones del mismo trabajo (preprint vs publicado, arXiv v1/v2).

    Agrupa los papers no rechazados por título difuso + apellido del primer
    autor + año ±--year-window.  En cada grupo conserva la versión publicada
    con DOI y abstract.  Por defecto es un preview (no escribe); con
    ``--apply`` rechaza el resto con la nota ``duplicado_de:<id>``.

    Curación TRANSVERSAL: no transiciona el CycleState.
    """
    from bib2graph.service.dedup import dedup_versions

    ws = resolve_workspace(ctx.obj)
    provider, origin = resolve_provider(source, ws)
    now = datetime.now(UTC)
    data = dedup_versions(
        ws.library_path,
        provider=provider,
        legacy_provider=ws.provider,
        threshold=threshold,
        year_window=year_window,
        apply=apply_,
        by=by,
        decided_at=now,
    )

    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="curate dedup",
            ok=True,
            data=data,
            exit_code=0,
            warnings=workspace_walkup_warning(ws) or None,
        )
        emit(envelope)
        return

    for g in data["groups"]:
        c = g["canonical"]
        emit_human(f"[conserva] {c['id']} ({c['year']}) {c['title']}")
        for d in g["duplicates"]:
            emit_human(f"    duplicado {d['id']} ({d['year']}) {d['title']}")
    if data["mode"] == "apply":
        emit_human(
            f"{data['groups_count']} grupos; rechazados {data['rejected_count']} "
            "duplicados (nota duplicado_de)."
        )
    else:
        emit_human(
            f"{data['groups_count']} grupos, {data['duplicates_count']} duplicados. "
            "Preview: nada cambió. Usa --apply para rechazarlos."
        )


# Alias curate_cmd → curate_grp (compat con registros existentes)
curate_cmd = curate_grp
