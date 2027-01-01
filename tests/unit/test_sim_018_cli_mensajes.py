"""Hallazgos de las simulaciones pre-release 0.18 (área CLI general / export).

- S-14: ``export --format csv|graphml`` avisa si las redes están
  desactualizadas (misma regla que arrow) y ``status`` avisa cuando
  ``networks/`` tiene las redes de otro carril.
- S-25: ``b2g schema`` nombra todos los verbos registrados (incluido hydrate).
- S-12: en ``curate``, ``--topic`` es alias explícito de ``--type`` y un tipo
  de obra pasado como tópico se avisa.
- S-23: mensajes sin backticks RST y sin avisos duplicados.

Sin red: DuckDB en ``tmp_path``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.constants import Col, NetworkKind, Provider
from bib2graph.corpus import Corpus
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.stores.duckdb import DuckDBStore
from bib2graph.workspace import Workspace

pytestmark = pytest.mark.unit


def _row(pid: str, provider: str = "openalex", **kw: Any) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(CORPUS_SCHEMA.names)
    row.update(
        {
            Col.ID: pid,
            Col.PROVIDER: provider,
            Col.TITLE: f"Paper {pid}",
            Col.YEAR: 2020,
            Col.IS_SEED: True,
            Col.CURATION_STATUS: "accepted",
        }
    )
    row.update(kw)
    return row


def _coupled(provider: str = "openalex") -> list[dict[str, Any]]:
    return [
        _row("doi:p1", provider, references_id=["R1", "R2"]),
        _row("doi:p2", provider, references_id=["R1", "R3"]),
        _row("doi:p3", provider, references_id=["R2", "R4"]),
    ]


def _persist(ws: Workspace, rows: list[dict[str, Any]], provider: Provider) -> None:
    store = DuckDBStore(ws.library_path, provider=provider)
    try:
        store.persist(
            Corpus.from_arrow(pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA))
        )
    finally:
        store.close()


def _ws(tmp_path: Path) -> Workspace:
    return Workspace.init(tmp_path / "ws", "ws", source=Provider.OPENALEX)


def _run(ws: Workspace, *args: str) -> Any:
    return CliRunner().invoke(b2g, ["--workspace", str(ws.root), *args])


def _json(result: Any) -> dict[str, Any]:
    assert result.exit_code == 0, result.output
    env: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    return env


# ---------------------------------------------------------------------------
# S-14 — redes desactualizadas en csv/graphml y carril pisado en status
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["csv", "graphml"])
def test_export_de_red_avisa_si_esta_desactualizada(tmp_path: Path, fmt: str) -> None:
    from bib2graph.cli.commands.build import run_build

    ws = _ws(tmp_path)
    _persist(ws, _coupled(), Provider.OPENALEX)
    run_build(ws.library_path, out_dir=ws.networks_dir)

    fresh = _json(_run(ws, "export", "--format", fmt, "--json"))
    assert not any("desactualizada" in w for w in fresh["warnings"])

    _persist(ws, [_row("doi:p4", references_id=["R1"])], Provider.OPENALEX)
    stale = _json(_run(ws, "export", "--format", fmt, "--json"))
    msg = [w for w in stale["warnings"] if "desactualizada" in w]
    assert len(msg) == 1
    assert "b2g build --source openalex" in msg[0]


def test_status_avisa_que_networks_es_de_otro_carril(tmp_path: Path) -> None:
    from bib2graph.cli.commands.build import run_build

    ws = _ws(tmp_path)
    _persist(ws, _coupled("openalex"), Provider.OPENALEX)
    _persist(ws, _coupled("doaj"), Provider.DOAJ)
    run_build(ws.library_path, out_dir=ws.networks_dir)

    same = _json(_run(ws, "status", "--json"))
    assert same["data"]["networks_provider"] == "openalex"
    assert not any(
        "networks/ tiene las redes del carril" in w for w in same["warnings"]
    )

    # El build del carril doaj pisa networks/: status del carril openalex avisa.
    run_build(ws.library_path, out_dir=ws.networks_dir, provider=Provider.DOAJ)
    other = _json(_run(ws, "status", "--json"))
    assert other["data"]["networks_provider"] == "doaj"
    msg = [w for w in other["warnings"] if "networks/ tiene las redes del carril" in w]
    assert len(msg) == 1
    assert "'doaj'" in msg[0]
    assert "b2g build --source openalex" in msg[0]


# ---------------------------------------------------------------------------
# S-25 — schema nombra todos los verbos
# ---------------------------------------------------------------------------


def test_schema_nombra_todos_los_comandos_registrados() -> None:
    summary = _json(CliRunner().invoke(b2g, ["schema", "--json"]))["data"][
        "surface_summary"
    ]
    assert "hydrate" in summary
    for name in b2g.commands:
        assert name in summary, name


# ---------------------------------------------------------------------------
# S-12 — --type en curate
# ---------------------------------------------------------------------------


def test_curate_topic_es_alias_de_type_y_la_ayuda_lo_aclara() -> None:
    result = CliRunner().invoke(b2g, ["curate", "tag", "--help"])
    assert result.exit_code == 0
    assert "--topic, --type" in result.output
    assert "--exclude-topic, --exclude-type" in result.output
    assert "NO es el tipo de" in " ".join(result.output.split())


def test_curate_con_tipo_de_obra_como_topico_avisa(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _persist(ws, _coupled(), Provider.OPENALEX)
    env = _json(_run(ws, "curate", "tag", "--tag", "x", "--type", "article", "--json"))
    assert env["data"]["papers_count"] == 0
    msg = [w for w in env["warnings"] if "tipo de obra" in w]
    assert len(msg) == 1
    assert "'article'" in msg[0]
    assert "read list --type" in msg[0]

    # El alias nuevo se comporta igual y un tópico real no avisa.
    env2 = _json(
        _run(ws, "curate", "tag", "--tag", "x", "--topic", "Ecología", "--json")
    )
    assert not any("tipo de obra" in w for w in env2.get("warnings") or [])


# ---------------------------------------------------------------------------
# S-23 — pulido de mensajes
# ---------------------------------------------------------------------------


def test_curate_apply_sin_csv_no_muestra_backticks(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _persist(ws, _coupled(), Provider.OPENALEX)
    result = _run(ws, "curate", "apply", str(tmp_path / "no-existe.csv"))
    assert result.exit_code != 0
    assert "``" not in result.output
    assert "'b2g curate dump'" in result.output


def test_cocitacion_vacia_se_avisa_una_sola_vez_en_modo_humano() -> None:
    from bib2graph.cli.commands.build import _already_warned

    coc = str(NetworkKind.COCITATION)
    warns = ["Red de cocitación vacía (sin cited_by_id): ejecuta chain forward."]
    assert _already_warned(coc, warns)
    assert not _already_warned(str(NetworkKind.BIBLIOGRAPHIC_COUPLING), warns)
    assert not _already_warned(coc, ["otro aviso"])
