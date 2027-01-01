"""Tests de #266 — fricción de un agente en sandbox sin acceso a OpenAlex.

1. ``seed --from-bib`` sin ``--resolve`` avisa desde el inicio que el corpus no
   tendrá redes útiles (warning humano y en ``--json``).
2. ``seed --from-bib --resolve`` con 0 papers con DOI explica la causa y el
   siguiente paso.
3. Sin ``bibtexparser``, el error da el comando exacto de instalación del extra.
4. ``seed --help`` aclara el alcance de ``--from-bib``; ``skill --help`` aclara
   que la skill es solo markdown.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from bib2graph.cli import b2g
from bib2graph.cli.commands.seed import _bib_network_warnings
from bib2graph.workspace import Workspace

pytestmark = pytest.mark.unit

BIB_SIN_DOI = """@article{nodoi2024,
  title = {Sin DOI},
  author = {Doe, Jane},
  year = {2024},
  journal = {Test Journal}
}
"""


def _setup(tmp_path: Path) -> tuple[Path, Path]:
    ws_dir = tmp_path / "ws"
    Workspace.init(ws_dir, "test")
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB_SIN_DOI, encoding="utf-8")
    return ws_dir, bib


def _seed(ws_dir: Path, bib: Path, *extra: str) -> Result:
    runner = CliRunner()
    return runner.invoke(
        b2g,
        ["--workspace", str(ws_dir), "seed", "--from-bib", str(bib), *extra],
    )


def test_from_bib_sin_resolve_avisa_en_json(tmp_path: Path) -> None:
    pytest.importorskip("bibtexparser")
    ws_dir, bib = _setup(tmp_path)
    result = _seed(ws_dir, bib, "--json")
    assert result.exit_code == 0, result.output
    env = json.loads(result.stdout)
    warnings = " ".join(env["warnings"] or [])
    assert "sin --resolve" in warnings
    assert "--resolve" in warnings and str(bib) in warnings


def test_from_bib_sin_resolve_avisa_en_salida_humana(tmp_path: Path) -> None:
    pytest.importorskip("bibtexparser")
    ws_dir, bib = _setup(tmp_path)
    result = _seed(ws_dir, bib)
    assert result.exit_code == 0, result.output
    assert "sin --resolve" in result.output


def test_from_bib_resolve_con_cero_dois_explica_causa(tmp_path: Path) -> None:
    """Sin DOIs no hay nada que resolver → no toca la red y explica el 0."""
    pytest.importorskip("bibtexparser")
    ws_dir, bib = _setup(tmp_path)
    result = _seed(ws_dir, bib, "--resolve", "--json")
    assert result.exit_code == 0, result.output
    env = json.loads(result.stdout)
    warnings = " ".join(env["warnings"] or [])
    assert "0 papers con DOI" in warnings
    assert "doi" in warnings and "seed --equation" in warnings
    # Con --resolve no se emite el aviso de "sin --resolve".
    assert "sin --resolve" not in warnings


def test_resolve_dois_no_reconocidos_avisa() -> None:
    data = {"resolve": {"resolved": 0, "total_with_doi": 3, "already_resolved": 0}}
    out = _bib_network_warnings(data, "refs.bib", resolved=True)
    assert len(out) == 1 and "3 DOI(s)" in out[0]


def test_resolve_ok_no_avisa() -> None:
    data = {"resolve": {"resolved": 2, "total_with_doi": 2, "already_resolved": 0}}
    assert _bib_network_warnings(data, "refs.bib", resolved=True) == []


def test_from_bib_sin_resolve_bib_vacio_no_avisa() -> None:
    assert _bib_network_warnings({"papers_fetched": 0}, "x.bib", resolved=False) == []


def test_sin_bibtexparser_da_comando_de_instalacion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_dir, bib = _setup(tmp_path)
    for mod in ("bibtexparser", "bibtexparser.bparser", "bibtexparser.customization"):
        monkeypatch.setitem(sys.modules, mod, None)  # type: ignore[call-overload]
    result = _seed(ws_dir, bib, "--json")
    assert result.exit_code == 3, result.output
    msg = json.loads(result.stdout)["error"]["message"]
    assert 'uv tool install "bib2graph[bibtex]"' in msg
    assert 'uv add "bib2graph[bibtex]"' in msg
    assert 'pip install "bib2graph[bibtex]"' in msg


def test_seed_help_aclara_from_bib_sin_resolve() -> None:
    result = CliRunner().invoke(b2g, ["seed", "--help"])
    assert result.exit_code == 0
    assert "solo" in result.output and "metadata" in result.output
    assert "--resolve" in result.output


def test_skill_help_aclara_que_es_solo_markdown() -> None:
    result = CliRunner().invoke(b2g, ["skill", "--help"])
    assert result.exit_code == 0
    assert "markdown" in result.output
    assert "No hay código ejecutable" in result.output
