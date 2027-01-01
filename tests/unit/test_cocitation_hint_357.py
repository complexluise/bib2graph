"""#357 — una sola sugerencia para poblar la co-citación en todos los caminos.

status/read top (fix_command de ``predict_build_preview``), ``build`` (warning) y
``chain --preview`` (warning) deben apuntar al MISMO comando, definido en
``constants.COCITATION_FIX_COMMAND``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_chain_preview import _make_corpus, _row, _seed_store_with_rows

from bib2graph.cli.commands.build import run_build
from bib2graph.cli.commands.chain import run_chain
from bib2graph.constants import COCITATION_FIX_COMMAND, NetworkKind
from bib2graph.networks.facade import predict_build_preview

pytestmark = pytest.mark.unit


def test_tres_caminos_sugieren_el_mismo_comando(tmp_path: Path) -> None:
    rows = [_row("P1", source_id="W1", references_id=["R1"], cited_by_id=None)]

    # 1) fix_command (status / read top / envelope --json)
    preview = predict_build_preview(_make_corpus(*rows))
    coc = next(e for e in preview if e["kind"] == str(NetworkKind.COCITATION))
    assert (
        coc["fix_command"] == COCITATION_FIX_COMMAND == "b2g chain --direction forward"
    )

    # 2) chain --preview
    store_path = tmp_path / "lib.duckdb"
    _seed_store_with_rows(store_path, rows)
    chain = run_chain(store_path, direction="forward", preview=True)
    chain_text = " ".join(chain["warnings"])
    assert COCITATION_FIX_COMMAND in chain_text
    assert "Ejecuta ``b2g build`` primero" not in chain_text

    # 3) build (semillas sin aceptar → no corre la pasada cited_by)
    build = run_build(store_path)
    assert any(COCITATION_FIX_COMMAND in w for w in build["warnings"])


def _assert_invocable(command: str) -> None:
    """Resuelve ``b2g <args>`` contra el grupo Click real (falla si no existe)."""
    import shlex

    import click

    from bib2graph.cli import b2g as cli

    parts = shlex.split(command)
    assert parts[0] == "b2g"
    ctx = click.Context(cli, info_name="b2g")
    # Resolver subcomando y parsear sus opciones/argumentos sin ejecutarlo.
    cmd_name, cmd, rest = cli.resolve_command(ctx, parts[1:])
    assert cmd is not None
    sub_ctx = cmd.make_context(
        cmd_name, list(rest), parent=ctx, resilient_parsing=False
    )
    del sub_ctx


def test_fix_command_es_invocable_contra_el_grupo_click_real() -> None:
    _assert_invocable(COCITATION_FIX_COMMAND)


def test_fix_commands_del_preview_son_invocables() -> None:
    rows = [_row("P1", source_id="W1", references_id=["R1"], cited_by_id=None)]
    preview = predict_build_preview(_make_corpus(*rows))
    cmds = [e["fix_command"] for e in preview if e["fix_command"]]
    assert cmds
    for cmd in cmds:
        _assert_invocable(str(cmd))
