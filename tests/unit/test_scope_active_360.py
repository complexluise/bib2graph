"""Tests del scope ``active`` (ADR 0056, #360).

``active`` = todo menos los rechazados; default de ``build`` y ``read top``.
Marcador: ``unit`` (DuckDB en tmp_path; sin red).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.backends.memory import compute_corpus_hash
from bib2graph.cli import b2g
from bib2graph.corpus import Corpus
from bib2graph.schemas import CORPUS_SCHEMA

pytestmark = pytest.mark.unit


def _row(id: str, status: str = "candidate", is_seed: bool = False) -> dict[str, Any]:
    return {
        "id": id,
        "source_id": None,
        "doi": None,
        "title": f"T {id}",
        "year": 2020,
        "abstract": None,
        "source": None,
        "language": "en",
        "publisher": None,
        "research_areas": None,
        "provider": "openalex",
        "is_seed": is_seed,
        "curation_status": status,
        "provenance": None,
        "authors_raw": ["A"],
        "authors_id": ["oa:a1"],
        "authors_affiliations": None,
        "keywords_raw": None,
        "keywords_id": None,
        "institutions_raw": None,
        "institutions_id": None,
        "references_id": ["R1", "R2"],
        "references_doi": None,
        "cited_by_id": None,
    }


def _rows() -> list[dict[str, Any]]:
    return [
        _row("SEED_R", "accepted", True),
        _row("SEED_REJ", "rejected", True),
        _row("CAND_REJ", "rejected"),
        _row("ACC", "accepted"),
        _row("CAND", "candidate"),
    ]


def _corpus() -> Corpus:
    return Corpus.from_arrow(pa.Table.from_pylist(_rows(), schema=CORPUS_SCHEMA))


def _ws(tmp_path: Path, rows: list[dict[str, Any]] | None = None) -> Any:
    from bib2graph.stores.duckdb import DuckDBStore
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "t")
    table = pa.Table.from_pylist(rows or _rows(), schema=CORPUS_SCHEMA)
    DuckDBStore(ws.library_path).persist(Corpus.from_arrow(table))
    return ws


def _run(ws: Any, *args: str) -> dict[str, Any]:
    res = CliRunner().invoke(b2g, ["--workspace", str(ws.root), *args, "--json"])
    assert res.exit_code == 0, res.output
    return json.loads(res.output.strip().splitlines()[-1])


def _graphml_nodes(ws: Any, kind: str = "bibliographic_coupling") -> set[str]:
    import networkx as nx

    g = nx.read_graphml(ws.networks_dir / kind / "network.graphml")
    return {str(n) for n in g.nodes()}


class TestScopedActive:
    def test_scoped_active_excluye_rejected(self) -> None:
        ids = set(_corpus().scoped("active").to_arrow().column("id").to_pylist())
        assert ids == {"SEED_R", "ACC", "CAND"}

    def test_scoped_active_determinista(self) -> None:
        c = _corpus()
        h1 = compute_corpus_hash(c.scoped("active").to_arrow())
        h2 = compute_corpus_hash(c.scoped("active").to_arrow())
        assert h1 == h2

    def test_scoped_invalido_menciona_active(self) -> None:
        with pytest.raises(ValueError, match="active"):
            _corpus().scoped("nope")


class TestBuild:
    def test_build_default_scope_active(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        env = _run(ws, "build")
        assert env["data"]["scope"] == "active"
        assert env["data"]["corpus_scope"] == "active"
        assert env["data"]["maturity"]["scope"] == "active"
        assert _graphml_nodes(ws) == {"SEED_R", "ACC", "CAND"}

    def test_build_maturity_curated_con_solo_rechazos(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path, [_row("A"), _row("B", "rejected"), _row("C")])
        env = _run(ws, "build")
        assert env["data"]["maturity"]["curated"] is True

    def test_build_scope_all_incluye_rejected(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        env = _run(ws, "build", "--scope", "all")
        assert env["data"]["scope"] == "all"
        assert {"SEED_REJ", "CAND_REJ"} <= _graphml_nodes(ws)

    def test_build_help_scope_menciona_rechazados(self) -> None:
        res = CliRunner().invoke(b2g, ["build", "--help"])
        text = " ".join(res.output.split())
        assert "'active' (default)" in text
        assert "'accepted' = semillas + aceptados, sin los rechazados" in text

    def test_build_sella_scope(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        _run(ws, "build")
        assert (ws.networks_dir / ".scope").read_text(encoding="utf-8") == "active"
        _run(ws, "build", "--scope", "seeds")
        assert ws.read_networks_scope() == "seeds_only"

    def test_build_sella_scope_con_out_dir(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        out = tmp_path / "out"
        _run(ws, "build", "--out-dir", str(out))
        assert (out / ".scope").read_text(encoding="utf-8") == "active"

    def test_build_sella_scope_en_scope_vacio(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path, [_row("A", "rejected"), _row("B", "rejected")])
        _run(ws, "build")
        assert (ws.networks_dir / ".scope").read_text(encoding="utf-8") == "active"

    def test_sin_rechazados_active_y_all_mismo_hash(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path, [_row("A"), _row("B", "accepted")])
        h_active = _run(ws, "build")["data"]["corpus_hash"]
        h_all = _run(ws, "build", "--scope", "all")["data"]["corpus_hash"]
        assert h_active == h_all


class TestStatus:
    def test_status_no_stale_tras_build_active_con_rechazados(
        self, tmp_path: Path
    ) -> None:
        ws = _ws(tmp_path)
        _run(ws, "build")
        assert _run(ws, "status")["data"]["networks_cache_stale"] is False

    def test_status_stale_tras_rechazar(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        _run(ws, "build")
        _run(ws, "curate", "reject", "--ids", "ACC")
        assert _run(ws, "status")["data"]["networks_cache_stale"] is True

    def test_status_cache_sin_scope_asume_all(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        _run(ws, "build", "--scope", "all")
        (ws.networks_dir / ".scope").unlink()
        assert ws.read_networks_scope() == "all"
        assert _run(ws, "status")["data"]["networks_cache_stale"] is False

    def test_status_no_stale_tras_build_accepted(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        _run(ws, "build", "--scope", "accepted")
        assert _run(ws, "status")["data"]["networks_cache_stale"] is False


class TestReadTop:
    def test_read_top_default_active(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        data = _run(ws, "read", "top", "--top", "20")["data"]
        ids = {n["id"] for n in data["central"]}
        assert ids == {"SEED_R", "ACC", "CAND"}
        assert data["maturity"]["scope"] == "active"

    def test_read_top_scope_all(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        data = _run(ws, "read", "top", "--top", "20", "--scope", "all")["data"]
        ids = {n["id"] for n in data["central"]}
        assert {"SEED_REJ", "CAND_REJ"} <= ids
        assert data["maturity"]["scope"] == "all"


class TestChainExport:
    def test_chain_scope_active_acepta_token(self) -> None:
        from bib2graph.cli.commands.chain import _resolve_origin_ids

        ids = _resolve_origin_ids(_corpus(), ids=None, top=None, scope="active")
        assert set(ids) == {"SEED_R", "ACC", "CAND"}

    def test_export_scope_active(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        data = _run(ws, "export", "--format", "arrow", "--scope", "active")["data"]
        assert data["rows_exported"] == 3

    def test_export_default_sigue_all(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        data = _run(ws, "export", "--format", "arrow")["data"]
        assert data["rows_exported"] == 5
