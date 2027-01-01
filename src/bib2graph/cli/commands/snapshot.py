"""cli.commands.snapshot — Grupo noun-verb ``b2g snapshot`` (ADR 0038, #163).

Convierte ``snapshot`` de comando plano a **grupo noun-verb** con dos
subcomandos:

  ``snapshot create``  — exporta una foto sellada del corpus actual
                         (= comportamiento anterior del comando plano).
  ``snapshot restore`` — rehidrata el corpus desde un parquet curado sin red
                         (= lógica de ``b2g restore``, fuente única en service).

Molde: ``curate.py`` (#155) — grupo ``invoke_without_command=True`` + check
manual para exit 0 sin subcomando (Click 8.4 usa exit 2 con
``no_args_is_help=True`` en grupos).

BREAKING (ADR 0038):
  - ``b2g snapshot`` plano pasa a ``b2g snapshot create``.
  - ``b2g snapshot restore`` es el nuevo camino canónico para rehabilitar corpus.
  - ``b2g restore`` suelto queda intacto como shim; su retiro es #165.

Capa de servicios (ADR 0038):
  Toda la lógica vive en ``service.snapshot``; este módulo son shims delgados
  que inyectan el reloj en la frontera CLI (R2/ADR 0017) y emiten el envelope.

Backward compat con tests existentes:
  ``run_snapshot`` y ``run_restore`` se re-exportan desde ``service.snapshot``
  para que los tests que importan de ``bib2graph.cli.commands.snapshot`` sigan
  funcionando sin cambios.
  ``snapshot_cmd`` = ``snapshot_grp`` (alias para tests que usaban el nombre viejo).

Flujo canónico:
    b2g snapshot create                         # snapshots/<AAAAMMDD-HHMMSS>-<hash8>/
    b2g snapshot create --label ronda-2         # snapshots/ronda-2/ (no pisa)
    b2g snapshot create --out-dir mis_snaps/    # directorio exacto
    b2g snapshot restore --from-corpus snap/corpus.parquet   # rehidrata
    b2g snapshot                                # imprime ayuda y sale con exit 0
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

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
from bib2graph.constants import Provider
from bib2graph.service.snapshot import run_restore, run_snapshot

__all__ = [
    "run_restore",
    "run_snapshot",
    "snapshot_cmd",
    "snapshot_grp",
]


# Grupo raíz


@click.group("snapshot", invoke_without_command=True)
@click.pass_context
def snapshot_grp(ctx: click.Context) -> None:
    """Gestión de snapshots del corpus: create y restore.

    Subcomandos: create, restore.

    Ejemplos:
        b2g snapshot create
        b2g snapshot create --out-dir mis_snaps/
        b2g snapshot restore --from-corpus snaps/corpus.parquet
    """
    ctx.ensure_object(dict)
    # Click 8.4: no_args_is_help=True en grupos termina con exit 2.
    # Usamos invoke_without_command=True + check manual para exit 0 correcto.
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


# snapshot create


@snapshot_grp.command("create")
@click.option(
    "--out-dir",
    default=None,
    help=(
        "Carpeta exacta del snapshot; con --label, carpeta base donde crear "
        "la subcarpeta <label> (default: <workspace>/snapshots/)."
    ),
)
@click.option(
    "--label",
    default=None,
    help=(
        "Nombre del snapshot (subcarpeta de snapshots/), p. ej. 'ronda-2-curada'. "
        "Si ya existe, error: nunca pisa uno anterior. Sin --label: "
        "<AAAAMMDD-HHMMSS>-<hash8>."
    ),
)
@source_option
@json_option
@click.pass_context
@handle_errors("snapshot create")
def create_cmd(
    ctx: click.Context,
    out_dir: str | None,
    label: str | None,
    source: str | None,
    json_output: bool,
) -> None:
    """Exporta una foto sellada del workspace (parquet + manifest.json).

    \b
    Lleva todos los carriles (proveedores) del workspace; con --source,
    solo ese carril. No transiciona el CycleState.

    \b
    Cada snapshot va a su propia subcarpeta de <workspace>/snapshots/
    (--label o <AAAAMMDD-HHMMSS>-<hash8>) y nunca pisa uno anterior.
    --out-dir sin --label escribe en esa carpeta exacta. Si hay etiquetas
    de curación (curate tag), viajan en tags.parquet.
    """
    ws = resolve_workspace(ctx.obj)
    # ADR 0059 D1: sin --source, todos los carriles; con --source, solo ese.
    provider = resolve_provider(source, ws) if source is not None else None

    data = run_snapshot(
        ws.library_path,
        # #433: ruta absoluta en el envelope, como el resto de los comandos.
        out_dir=Path(out_dir).resolve() if out_dir is not None else None,
        snapshots_dir=ws.snapshots_dir,
        label=label,
        # R2/ADR 0017: el reloj se inyecta en la frontera CLI.
        created_at=datetime.now(UTC),
        provider=provider[0] if provider is not None else None,
        legacy_provider=ws.provider,
    )

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    if provider is not None:
        data["provider"] = provider_echo(*provider)

    if json_mode(json_output):
        envelope = build_envelope(
            command="snapshot create",
            ok=True,
            data=data,
            exit_code=0,
            warnings=workspace_walkup_warning(ws) or None,
        )
        emit(envelope)
    else:
        emit_human(f"Snapshot exportado en: {data['snapshot_dir']}")
        emit_human(f"corpus_hash: {data['corpus_hash']}")
        emit_human(f"Total papers: {data['total_papers']}")
        lanes = ", ".join(f"{k}={v}" for k, v in data["providers"].items())
        emit_human(f"Carriles: {lanes or '(vacío)'}")


# snapshot restore


@snapshot_grp.command("restore")
@click.option(
    "--from-corpus",
    "corpus_path",
    required=True,
    type=click.Path(),
    help=(
        "Ruta al parquet con el corpus curado a importar sin red "
        "(producido por b2g snapshot create)."
    ),
)
@json_option
@click.pass_context
@handle_errors("snapshot restore")
def restore_sub_cmd(
    ctx: click.Context,
    corpus_path: str,
    json_output: bool,
) -> None:
    """Rehidrata el corpus desde un parquet curado sin tocar la red.

    \b
    Carga el parquet con el schema canónico de bib2graph y hace merge con
    el corpus existente. En un workspace nuevo retoma el estado del lazo
    sellado en el snapshot; si no lo trae, o la investigación ya tiene
    estado, transiciona a FILTERED (el corpus ya fue curado).

    \b
    Preserva las columnas de curación del parquet (curation_status, is_seed).

    
    Cada fila vuelve al carril (proveedor) que declara el parquet; un parquet
    anterior a la columna ``provider`` se restaura como openalex.

    \b
    Ejemplos:
      b2g snapshot restore --from-corpus snapshots/corpus.parquet
      b2g snapshot restore --from-corpus corpus_curado.parquet --json
    """
    ws = resolve_workspace(ctx.obj)
    # R2/ADR 0017: el reloj se inyecta en la frontera CLI.
    decided_at = datetime.now(UTC)
    # Sin --source en restore: el carril lo declara el parquet (ADR 0053 D2.3).
    # ws.provider solo es el carril legacy ante una migración v1→v2.
    data = run_restore(
        ws.library_path, corpus_path, decided_at=decided_at, provider=ws.provider
    )

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    # El carril salió del parquet (no de --source): origin lo dice. Un parquet
    # de varios carriles no tiene carril único: solo data.providers.
    if "provider" in data:
        data["provider"] = provider_echo(Provider(data["provider"]), "snapshot")

    if json_mode(json_output):
        envelope = build_envelope(
            command="snapshot restore",
            ok=True,
            data=data,
            exit_code=0,
            warnings=workspace_walkup_warning(ws) or None,
        )
        emit(envelope)
    else:
        emit_human(f"Corpus restaurado: {data['papers_loaded']} papers importados.")
        emit_human(f"Total en corpus: {data['total_papers']}")
        emit_human(
            "Carriles: " + ", ".join(f"{k}={v}" for k, v in data["providers"].items())
        )
        emit_human(f"Estado del lazo: {data['state']}")


# Alias snapshot_cmd → snapshot_grp (compat con registros y tests existentes)
snapshot_cmd = snapshot_grp
