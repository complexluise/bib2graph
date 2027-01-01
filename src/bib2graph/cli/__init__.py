"""cli — CLI agente-native ``b2g`` (Hito 6 + ADR 0029 workspace + #155 + ADR 0038).

Arma el grupo Click principal, registra los subcomandos planos y los grupos
noun-verb, y expone ``main()`` como entry point del paquete.

Entry point en ``pyproject.toml``:
    b2g = "bib2graph.cli:main"

Superficie (ADR 0037/0038/0040/0045/0068, retiro #207): **11 verbos del ciclo +
``skill``/``schema`` (meta) = 13 registros exactos.** Los 9 aliases deprecados,
el entry-point legado ``bib2graph`` y el flag ``build --corpus-scope`` se
retiraron en 0.12.0 (ADR 0038 P1, ejecutado tarde — la ventana cerraba
nominalmente en 0.11.0).

Verbos del ciclo (11) — planos: init, seed, chain, hydrate, build, export,
    status, validate; grupos (abajo): read, curate, snapshot.
Meta (2): skill — distribución de la skill de Claude Code (ADR 0039); schema
    — introspección versionada del contrato (envelope/exit codes, ADR 0045
    #260). Ninguno de los dos transiciona la FSM ni cuenta como verbo del ciclo.

RETIRADO en 0.12.0 (#207, ADR 0038): los 9 verbos planos deprecados
    (accept, reject, filter, enrich, monitor, inspect, networks, resolve,
    restore) ya no se registran; invocarlos da el error estándar de Click
    ("No such command"). Sus formas canónicas: curate accept/reject/filter,
    chain/build (enrich), chain --since (monitor), read show / status
    (inspect), build --spec (networks), seed --resolve (resolve), snapshot
    restore (restore). (``gui`` fue RETIRADO de la librería por el ADR 0040;
    ya no se registra.)

Grupos noun-verb (3):
    read     [list|stats|show|top] — lecturas read-only del corpus (#156/#157).
    curate   [dump|apply|accept|reject|filter] — curación en lote (#155).
    snapshot [create|restore] — fotos selladas y rehidratación (#163, ADR 0038).

Meta grupo (1):
    skill    [add] — instala la skill de bib2graph para Claude (Epic #188).

Cada subcomando lleva:
  - ``--json``: salida JSON estructurada (envelope versionado, §API.md).
  - Exit codes 0-5 (ADR 0010).
  - Sin estado entre invocaciones: el estado vive en el workspace.

ADR 0029 — resolución ambiente:
  La opción global ``--workspace`` es OPCIONAL.
  Si no se pasa, los comandos resuelven el workspace activo vía
  ``Workspace.resolve(...)`` (B2G_WORKSPACE env o cwd walk).
  La opción ``--store`` fue eliminada (#75): pasarla produce el error estándar
  de Click ("No such option"). El modo degenerado (.duckdb suelto) ya no existe.

ADR 0038 — snapshot como grupo noun-verb:
  ``snapshot`` es ahora un grupo ``{create, restore}`` (BREAKING desde 0.10.x).
  El verbo suelto ``b2g restore`` se retiró en 0.12.0 (#207).

R5 — UTF-8 en la frontera:
  ``main()`` fuerza ``sys.stdout``/``sys.stderr`` a UTF-8 antes de que Click
  lea cualquier argumento.  Esto corrige la corrupción de acentos en Windows
  (consola cp1252) cuando el envelope ``--json`` usa ``ensure_ascii=False``
  (ADR 0010/0021 — bug verificado en Nota 06 RAÍZ 3).
"""

from __future__ import annotations

import contextlib
import sys

import click

from bib2graph.cli._click_error_handler import (
    emit_click_usage_error_envelope,
    extract_command_from_usage_error,
)
from bib2graph.cli._errors import emit_internal_error
from bib2graph.cli._options import json_mode as _resolve_json_mode
from bib2graph.cli.commands.build import build_cmd
from bib2graph.cli.commands.chain import chain_cmd
from bib2graph.cli.commands.curate import curate_grp
from bib2graph.cli.commands.export import export_cmd
from bib2graph.cli.commands.hydrate import hydrate_cmd
from bib2graph.cli.commands.init import init_cmd
from bib2graph.cli.commands.read import read_grp
from bib2graph.cli.commands.schema import schema_cmd
from bib2graph.cli.commands.seed import seed_cmd
from bib2graph.cli.commands.skill import skill_grp
from bib2graph.cli.commands.snapshot import snapshot_grp
from bib2graph.cli.commands.status import status_cmd
from bib2graph.cli.commands.validate import validate_cmd


def _force_utf8() -> None:
    """Fuerza stdout/stderr a UTF-8 si la stream lo soporta.

    Usa ``reconfigure(encoding='utf-8')`` (Python 3.7+) con guarda por si
    la stream no es reconfigurable (p. ej. redirección a archivo binario o
    entorno sin ``reconfigure``).  Sin esto, ``json.dumps(ensure_ascii=False)``
    corrompe acentos en Windows cuando la consola usa cp1252.

    R5 (Nota 06, RAÍZ 3): arreglo de mayor impacto/menor costo.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            with contextlib.suppress(Exception):
                stream.reconfigure(encoding="utf-8")


@click.group()
@click.version_option(package_name="bib2graph")
@click.option(
    "--workspace",
    default=None,
    type=click.Path(),
    help=(
        "Carpeta del workspace activo. "
        "Si no se pasa, se resuelve vía B2G_WORKSPACE o buscando workspace.json "
        "hacia arriba desde el directorio actual (ADR 0029)."
    ),
)
@click.pass_context
def b2g(ctx: click.Context, workspace: str | None) -> None:
    """b2g — bib2graph CLI agente-native.

    Transforma corpus bibliográficos en redes bibliométricas reproducibles.

    El workspace activo se resuelve en este orden (ADR 0029):
      1. --workspace <carpeta>  (forma canónica)
      2. Variable de entorno B2G_WORKSPACE
      3. workspace.json encontrado subiendo desde el directorio actual

    Si no hay ninguno, los comandos que necesitan la biblioteca emiten un
    error accionable (exit 1) que sugiere 'b2g init' o '--workspace'.

    Verbos del ciclo (ADR 0037): init, seed, chain, hydrate, build, export, status,
    validate, read [list|stats|show|top], curate [dump|apply|accept|reject|filter],
    snapshot [create|restore]. Meta: skill [add] (Epic #188), schema (ADR 0045 #260).

    Ejemplo:
        b2g init mi-investigacion
        cd mi-investigacion
        b2g seed --equation "unequal exchange"
        b2g status --json
    """
    ctx.ensure_object(dict)
    ctx.obj["workspace"] = workspace


# Superficie (#207, ADR 0038; hydrate por ADR 0068): 11 verbos del ciclo + skill + schema.
b2g.add_command(init_cmd)
b2g.add_command(seed_cmd)
b2g.add_command(chain_cmd)
b2g.add_command(hydrate_cmd)
b2g.add_command(build_cmd)
b2g.add_command(export_cmd)
b2g.add_command(snapshot_grp)
b2g.add_command(status_cmd)
b2g.add_command(validate_cmd)
b2g.add_command(curate_grp)
b2g.add_command(read_grp)
b2g.add_command(skill_grp)
b2g.add_command(schema_cmd)


def _argv_requests_json(argv: list[str]) -> bool:
    """Detecta ``--json`` en el argv crudo, antes de que Click lo parsee.

    Los errores de parseo de Click (verbo inexistente, opción inexistente,
    valor inválido de un ``Choice``) abortan **antes** de que el ``--json``
    del subcomando llegue a parsearse, así que el flag no se puede leer del
    contexto de Click. Lo buscamos en los tokens crudos (best-effort, hasta
    el separador ``--``) para que ``b2g <verbo-malo> --json`` también reciba
    el envelope (Nota 05 de Atalaya, B1 post-0.15.0).

    Args:
        argv: Argumentos de la línea de comandos sin el nombre del programa.

    Returns:
        True si ``--json`` aparece como token antes de ``--``.
    """
    for token in argv:
        if token == "--":
            return False
        if token == "--json":
            return True
    return False


#: Grupos noun-verb: el nombre del comando suma el subcomando (``read show``).
_GROUPS = frozenset({"read", "curate", "snapshot", "skill"})


def _command_from_argv(argv: list[str]) -> str:
    """Nombre best-effort del comando invocado, para el envelope de un error.

    Salta la opción global ``--workspace <dir>`` y las opciones; si el primer
    token es un grupo, suma el subcomando (``curate apply``).

    Args:
        argv: Argumentos sin el nombre del programa.

    Returns:
        ``"seed"``, ``"read show"``… o ``""`` si no se puede determinar.
    """
    words: list[str] = []
    skip_next = False
    for token in argv:
        if skip_next:
            skip_next = False
            continue
        if token == "--workspace":
            skip_next = True
            continue
        if token.startswith("-"):
            continue
        words.append(token)
        if words[0] not in _GROUPS or len(words) == 2:
            break
    return " ".join(words)


def _silence_stdout() -> None:
    """Redirige el stdout a ``os.devnull`` tras un ``BrokenPipeError``.

    Receta de la documentación de Python (``signal`` §Note on SIGPIPE): sin
    esto, el flush final del intérprete vuelve a fallar sobre el pipe cerrado.
    """
    import os

    with contextlib.suppress(Exception):
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        return
    with contextlib.suppress(Exception):
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def main() -> int:
    """Entry point del CLI agente-native b2g.

    R5: fuerza stdout/stderr a UTF-8 antes de cualquier salida para que el
    envelope ``--json`` (``ensure_ascii=False``) no corrompa acentos en
    Windows (consola cp1252).  Ver ``_force_utf8``.

    Invoca el grupo Click principal y devuelve el exit code.
    Los errores ya están manejados por el decorador ``@handle_errors``
    en cada subcomando.

    #283 (enmienda al ADR 0021): los errores de parseo de Click
    (``click.exceptions.UsageError`` y subclases — ``NoSuchCommand``,
    ``NoSuchOption``, ``BadParameter``) **escapan** al cuerpo del comando
    y no pasan por ``@handle_errors``. Antes salían como texto plano a
    stderr; ahora, si el modo JSON está activo (``--json`` o env
    ``B2G_JSON``; el ``--json`` se detecta en el argv crudo porque Click
    aborta antes de parsearlo), se re-canalizan como envelope ``schema="1"`` con
    ``error.code='USAGE_ERROR'`` para preservar el contrato de stdout
    puro / agente-native. En modo humano el comportamiento previo
    (texto a stderr + exit 2) queda intacto.

    Returns:
        Exit code del proceso (0 éxito, 1-5 error según ADR 0010;
        2 para errores de parseo de Click, según el ADR 0021 §D).
    """
    _force_utf8()
    json_active = _resolve_json_mode(_argv_requests_json(sys.argv[1:]))
    try:
        b2g(standalone_mode=False)
        return 0
    except click.exceptions.Exit as exc:
        return int(exc.exit_code)
    except click.exceptions.Abort:
        return 1
    except click.exceptions.UsageError as exc:
        command = extract_command_from_usage_error(exc)
        return emit_click_usage_error_envelope(
            exc, command=command, json_mode=json_active
        )
    except SystemExit as exc:
        return int(exc.code) if exc.code is not None else 0
    except BrokenPipeError:
        # #433: el lector cerró el stdout (``b2g … --json | head``). No se
        # vuelve a escribir en el pipe (eso daba un segundo traceback).
        _silence_stdout()
        return 1
    except Exception as exc:
        # G3-9: un bug no puede dejar a un agente sin envelope en stdout.
        emit_internal_error(_command_from_argv(sys.argv[1:]), exc, json_active)
        return 1
