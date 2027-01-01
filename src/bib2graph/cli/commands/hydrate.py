"""cli.commands.hydrate — Subcomando ``b2g hydrate`` (ADR 0068).

Completa los campos vacíos del corpus (abstract, referencias, autores…) con el
registro completo de OpenAlex. Solo rellena lo que falta; no transiciona la FSM.
La lógica vive en ``service/hydrate.py``.
"""

from __future__ import annotations

from pathlib import Path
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
    open_store,
    resolve_workspace,
    workspace_echo,
    workspace_walkup_warning,
)
from bib2graph.constants import DEFAULT_PROVIDER, Provider
from bib2graph.service.hydrate import HYDRATE_FIELDS, hydrate_on_store, parse_fields
from bib2graph.sources.registry import Capability, require

__all__ = ["hydrate_cmd", "run_hydrate"]


def run_hydrate(
    store_path: str | Path,
    *,
    missing: str | None = None,
    scope: str = "active",
    preview: bool = False,
    email: str | None = None,
    transport: Any = None,
    provider: Provider = DEFAULT_PROVIDER,
    workspace_provider: Provider | None = None,
) -> dict[str, Any]:
    """Hidrata el carril ``provider`` del store (ver ``service.hydrate``).

    Raises:
        UsageError: Campo de ``--missing`` desconocido.
        DependencyError: El proveedor no declara ``hydrate`` (antes de abrir el store).
        NetworkError: Falla la red contra OpenAlex.
    """
    try:
        fields = parse_fields(missing)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    require(provider, Capability.HYDRATE)
    store = open_store(store_path, provider, workspace_provider or provider)
    try:
        data = hydrate_on_store(
            store,
            fields=fields,
            scope=map_scope(scope),
            email=email,
            transport=transport,
            dry_run=preview,
        )
    finally:
        store.close()
    data["scope"] = scope
    return data


def _warnings(data: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if data["without_identifier"]:
        out.append(
            f"{data['without_identifier']} paper(s) con campos faltantes no tienen "
            "source_id ni DOI: no se pueden buscar en OpenAlex. Si vinieron de un "
            ".bib, agregales el DOI o traelos con `b2g seed --from-list` (resuelve "
            "por título y año)."
        )
    if data["not_found"]:
        out.append(
            f"{data['not_found']} paper(s) no se encontraron en OpenAlex por su "
            "source_id o DOI; quedan como estaban."
        )
    if data.get("unavailable_upstream"):
        out.append(
            f"{data['unavailable_upstream']} paper(s) están en OpenAlex pero sin alguno "
            "de los campos pedidos (p. ej. editoriales que no ceden el abstract): "
            "bib2graph no los inventa; quedan vacíos."
        )
    return out


def _render_human(data: dict[str, Any]) -> None:
    verb = "Faltan (preview, sin red)" if data["dry_run"] else "Hidratados"
    if data["dry_run"]:
        emit_human(
            f"{verb}: {data['candidates']} de {data['papers_in_scope']} papers del "
            f"scope {data['scope']} tienen campos vacíos; {data['requested']} se "
            "pueden buscar en OpenAlex."
        )
    else:
        emit_human(
            f"{verb} {data['hydrated']} de {data['candidates']} papers con campos "
            f"vacíos (scope {data['scope']})."
        )
    for field in data["fields"]:
        before = data["missing_before"][field]
        after = data["missing_after"][field]
        emit_human(f"  {field:<14} faltaban {before:>5}  ahora {after:>5}")
    for w in _warnings(data):
        emit_human(f"Advertencia: {w}")


@click.command("hydrate")
@click.option(
    "--missing",
    "missing",
    default=None,
    help=(
        "Campos a completar, separados por coma (default: todos): "
        + ", ".join(HYDRATE_FIELDS)
        + ". Solo se rellena lo vacío."
    ),
)
@click.option(
    "--scope",
    "scope",
    type=click.Choice(["active", "all", "accepted", "seeds"]),
    default="active",
    show_default=True,
    help="Qué papers se hidratan ('active' = todo el carril menos los rechazados).",
)
@click.option(
    "--preview",
    is_flag=True,
    default=False,
    help="Cuenta lo que falta y lo que se puede buscar, sin red ni escritura.",
)
@click.option("--email", default=None, help="Email para el polite pool de OpenAlex.")
@source_option
@json_option
@click.pass_context
@handle_errors("hydrate")
def hydrate_cmd(
    ctx: click.Context,
    missing: str | None,
    scope: str,
    preview: bool,
    email: str | None,
    source: str | None,
    json_output: bool,
) -> None:
    """Completa abstract, referencias, autores y demás campos vacíos desde OpenAlex.

    \b
    Busca cada paper por su source_id (o por DOI, y entonces también le pone
    source_id). Nunca pisa un valor presente ni cambia la curación.

    \b
    Ejemplos:
      b2g hydrate --preview
      b2g hydrate --missing abstract,references
      b2g hydrate --missing abstract --scope seeds
      b2g hydrate --missing type,cited_by_count
    """
    ws = resolve_workspace(ctx.obj)
    provider, origin = resolve_provider(source, ws)
    reject_email_for(provider, email)
    data = run_hydrate(
        ws.library_path,
        missing=missing,
        scope=scope,
        preview=preview,
        email=email,
        provider=provider,
        workspace_provider=ws.provider,
    )
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)
    warnings = _warnings(data) + workspace_walkup_warning(ws)
    if json_mode(json_output):
        emit(
            build_envelope(
                command="hydrate",
                ok=True,
                data=data,
                exit_code=0,
                warnings=warnings or None,
            )
        )
    else:
        _render_human(data)
