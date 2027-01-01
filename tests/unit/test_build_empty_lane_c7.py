"""C-7 (batería de compatibilidad pre-release 0.18): build sobre un carril vacío.

Antes, ``build`` sobre un carril con 0 papers sellaba ``networks/.corpus_hash``
vacío y ``status`` reportaba ``networks_cache_stale: true`` para siempre (con
``next_best_action=read``), y ``build --json`` duplicaba el aviso como
``UserWarning`` crudo en stderr.

Marcador: ``unit`` (DuckDB en tmp_path, sin red).
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.workspace import Workspace

pytestmark = pytest.mark.unit


def _build_then_status(
    tmp_path: Path,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    ws_dir = tmp_path / "c7"
    Workspace.init(ws_dir, "c7")
    runner = CliRunner()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        built = runner.invoke(b2g, ["--workspace", str(ws_dir), "build", "--json"])
    assert built.exit_code == 0, built.output
    status = runner.invoke(b2g, ["--workspace", str(ws_dir), "status", "--json"])
    assert status.exit_code == 0, status.output
    msgs = [str(w.message) for w in caught if issubclass(w.category, UserWarning)]
    return json.loads(built.stdout), json.loads(status.stdout), msgs


def test_build_carril_vacio_no_deja_cache_stale(tmp_path: Path) -> None:
    """Tras build en carril vacío, status no reporta la cache como stale."""
    built, status, _ = _build_then_status(tmp_path)

    assert built["data"]["networks_built"] == 0
    assert built["data"]["corpus_hash"] != ""
    sealed = (tmp_path / "c7" / "networks" / ".corpus_hash").read_text("utf-8")
    assert sealed.strip() == built["data"]["corpus_hash"]

    assert status["data"]["networks_cache_stale"] is False
    assert not any("desactualizada" in w for w in status["warnings"] or [])


def test_status_tras_build_vacio_sugiere_sembrar(tmp_path: Path) -> None:
    """BUILT sin papers: el próximo paso útil es sembrar, no leer."""
    _, status, _ = _build_then_status(tmp_path)

    assert status["data"]["loop_state"] == "BUILT"
    assert status["data"]["total_papers"] == 0
    assert status["data"]["next_best_action"] == "seed"


def test_build_json_carril_vacio_sin_userwarning_crudo(tmp_path: Path) -> None:
    """El aviso de carril vacío va solo en el envelope, sin UserWarning."""
    built, _, userwarnings = _build_then_status(tmp_path)

    assert any("no tiene papers" in w for w in built["warnings"])
    assert not any("no tiene papers" in m for m in userwarnings)
