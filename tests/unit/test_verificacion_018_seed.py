"""Verificación pre-release 0.18: hallazgos menores de ``seed``.

- V-2: el resumen de ``--authors`` cuenta ids (no ORCIDs) y las cifras suman.
- V-3: ``--institution``/``--authors`` con ``--equation`` es ``USAGE_ERROR``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.cli.commands._seed_lists import (
    compile_author_roster,
    render_authors_human,
)
from bib2graph.sources.roster import RosterEntry


class _FakeSource:
    """Resuelve ORCIDs sin red; uno de ellos está partido en dos perfiles."""

    def authors_by_orcid(self, orcids: list[str]) -> dict[str, list[str]]:
        table = {
            "0000-0000-0000-0002": ["A0000000021", "A0000000022"],
            "0000-0000-0000-0003": ["A0000000031"],
        }
        return {o: table[o] for o in orcids if o in table}

    def search_authors(self, name: str, per_page: int = 5) -> list[dict[str, Any]]:
        return []


def _entries() -> list[RosterEntry]:
    return [
        RosterEntry(line=2, name="Ana Ejemplo", openalex_id="A0000000001"),
        RosterEntry(line=3, name="Beto Prueba", orcid="0000-0000-0000-0002"),
        RosterEntry(line=4, name="Carla Muestra", orcid="0000-0000-0000-0003"),
        RosterEntry(line=5, name="Dora Ficticia"),
    ]


def test_bloque_cuenta_ids_por_orcid() -> None:
    block = compile_author_roster(_entries(), _FakeSource())
    assert len(block["ids"]) == 4
    assert block["from_roster"] == 1
    assert block["by_orcid"] == 2
    assert block["ids_by_orcid"] == 3
    assert block["from_roster"] + block["ids_by_orcid"] == len(block["ids"])


def test_resumen_humano_suma_ids(capsys: pytest.CaptureFixture[str]) -> None:
    render_authors_human(compile_author_roster(_entries(), _FakeSource()))
    first = capsys.readouterr().out.splitlines()[0]
    assert "4 id(s) para sembrar" in first
    assert "1 id(s) escrito(s) en el roster + 3 id(s) de 2 ORCID" in first
    assert "1 autor(es) pendiente(s)" in first


def test_id_repetido_del_roster_no_se_cuenta_dos_veces() -> None:
    entries = [
        RosterEntry(line=2, name="Ana Ejemplo", openalex_id="A0000000031"),
        RosterEntry(line=3, name="Carla Muestra", orcid="0000-0000-0000-0003"),
    ]
    block = compile_author_roster(entries, _FakeSource())
    assert block["ids"] == ["A0000000031"]
    assert block["ids_by_orcid"] == 0


@pytest.mark.parametrize(
    "anchor",
    [["--institution", "0abcdef12"], ["--authors", "roster.csv"]],
)
def test_anclado_con_equation_es_usage_error(tmp_path: Path, anchor: list[str]) -> None:
    (tmp_path / "roster.csv").write_text(
        "persona,openalex_id\nAna,A0000000001\n", encoding="utf-8"
    )
    if anchor[0] == "--authors":
        anchor = ["--authors", str(tmp_path / "roster.csv")]
    res = CliRunner().invoke(
        b2g, ["seed", *anchor, "--equation", "x", "--preview", "--json"]
    )
    env = json.loads(res.stdout.strip().splitlines()[-1])
    assert env["error"]["code"] == "USAGE_ERROR"
    assert "filtro nativo" in env["error"]["message"]
    # Mismo exit que el resto de combinaciones de modos inválidas (ADR 0021).
    assert res.exit_code == 1
