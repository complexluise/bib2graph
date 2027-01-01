"""Tests de #436 (ADR 0065): comunidad y metadatos por nodo en los exports,
``export --fields``, ``read top --by-community`` y más ``read stats --group-by``.

Marcador: ``unit`` (DuckDB en tmp_path, sin red real).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import networkx as nx
import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.schemas import CORPUS_SCHEMA

pytestmark = pytest.mark.unit

_LONG_TITLE = (
    "Un título deliberadamente largo que supera los sesenta caracteres del label "
    "truncado de decorate"
)


def _row(
    pid: str,
    *,
    title: str,
    refs: list[str],
    abstract: str | None = None,
    authors: list[str] | None = None,
    authors_id: list[str] | None = None,
    institutions: list[str] | None = None,
    institutions_id: list[str] | None = None,
    keywords: list[str] | None = None,
    venue: str | None = None,
    year: int = 2020,
) -> dict[str, Any]:
    return {
        "id": pid,
        "source_id": None,
        "doi": None,
        "title": title,
        "year": year,
        "abstract": abstract,
        "source": venue,
        "language": "en",
        "publisher": None,
        "research_areas": None,
        "provider": "openalex",
        "is_seed": True,
        "curation_status": "accepted",
        "provenance": None,
        "authors_raw": authors,
        "authors_id": authors_id,
        "authors_affiliations": None,
        "keywords_raw": None,
        "keywords_id": keywords,
        "institutions_raw": institutions,
        "institutions_id": institutions_id,
        "references_id": refs,
        "references_doi": None,
        "cited_by_id": None,
    }


def _rows() -> list[dict[str, Any]]:
    """Dos grupos de acoplamiento: {P1,P2,P3} y {P4,P5,P6}."""
    return [
        _row(
            "P1",
            title=_LONG_TITLE,
            refs=["R1", "R2", "R3"],
            abstract="Resumen uno\x0b con control",
            authors=["Ana", "Beto"],
            authors_id=["A1", "A2"],
            institutions=["UNAL"],
            institutions_id=["I1"],
            keywords=["redes", "ciencia"],
            venue="Revista X",
        ),
        _row(
            "P2",
            title="Paper dos",
            refs=["R1", "R2"],
            authors=["Ana"],
            authors_id=["A1"],
            institutions=["UNAL"],
            institutions_id=["I1"],
            keywords=["redes"],
            venue="Revista X",
        ),
        _row(
            "P3",
            title="Paper tres",
            refs=["R2", "R3"],
            authors=["Ana", "Ana"],
            authors_id=["A1", "A1"],
            keywords=["redes"],
            venue="Revista Y",
        ),
        _row("P4", title="Paper cuatro", refs=["R7", "R8", "R9"]),
        _row("P5", title="Paper cinco", refs=["R7", "R8"]),
        _row("P6", title="Paper seis", refs=["R8", "R9"]),
    ]


def _workspace(tmp_path: Path, *, build: bool = True) -> Any:
    from bib2graph.cli.commands.build import run_build
    from bib2graph.corpus import Corpus
    from bib2graph.stores.duckdb import DuckDBStore
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "ws")
    store = DuckDBStore(ws.library_path)
    store.persist(
        Corpus.from_arrow(pa.Table.from_pylist(_rows(), schema=CORPUS_SCHEMA))
    )
    store.close()
    if build:
        run_build(ws.library_path, out_dir=ws.networks_dir)
    return ws


def _invoke(ws: Any, *args: str) -> Any:
    return CliRunner().invoke(
        b2g, ["--workspace", str(ws.root), *args, "--json"], catch_exceptions=False
    )


def _nodos(
    data: dict[str, Any], kind: str = "bibliographic_coupling"
) -> list[dict[str, str]]:
    path = next(
        p for p in data["files_written"] if kind in p and p.endswith("nodos.csv")
    )
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------------------
# parse_fields
# ---------------------------------------------------------------------------


class TestParseFields:
    def test_orden_espacios_duplicados_e_id(self) -> None:
        from bib2graph.exporters.node_fields import parse_fields

        assert parse_fields(" title , id,community,title") == ["title", "community"]

    def test_campo_desconocido(self) -> None:
        from bib2graph.exporters.node_fields import parse_fields

        with pytest.raises(ValueError, match="desconocido"):
            parse_fields("title,foo")

    def test_vacio(self) -> None:
        from bib2graph.exporters.node_fields import parse_fields

        with pytest.raises(ValueError, match="vacío"):
            parse_fields("id, ,")


# ---------------------------------------------------------------------------
# export csv/graphml — metadatos por nodo
# ---------------------------------------------------------------------------


class TestExportMetadatosPorNodo:
    def test_csv_default_trae_title_completo_refs_comunidad_y_pagerank(
        self, tmp_path: Path
    ) -> None:
        ws = _workspace(tmp_path)
        res = _invoke(ws, "export", "--format", "csv")
        assert res.exit_code == 0, res.output
        data = json.loads(res.output)["data"]
        assert data["fields"] is None
        rows = {r["id"]: r for r in _nodos(data)}
        p1 = rows["P1"]
        assert p1["title"] == _LONG_TITLE
        assert p1["n_references"] == "3"
        assert p1["community"] != ""
        assert float(p1["intra_community_pagerank"]) > 0
        assert "abstract" not in p1  # opt-in
        for col in ("year", "authors", "keywords", "venue"):
            assert col in p1
        # Los dos grupos quedan en comunidades distintas.
        assert rows["P1"]["community"] != rows["P4"]["community"]

    def test_csv_fields_fija_columnas_y_orden(self, tmp_path: Path) -> None:
        ws = _workspace(tmp_path)
        res = _invoke(
            ws,
            "export",
            "--format",
            "csv",
            "--fields",
            "title,abstract,n_references,community,intra_community_pagerank",
        )
        assert res.exit_code == 0, res.output
        data = json.loads(res.output)["data"]
        assert data["fields"] == [
            "title",
            "abstract",
            "n_references",
            "community",
            "intra_community_pagerank",
        ]
        rows = _nodos(data)
        assert list(rows[0].keys()) == ["id", *data["fields"]]
        p1 = next(r for r in rows if r["id"] == "P1")
        assert p1["abstract"] == "Resumen uno con control"  # control char saneado
        p2 = next(r for r in rows if r["id"] == "P2")
        assert p2["abstract"] == ""

    def test_graphml_fields_filtra_atributos_y_conserva_label(
        self, tmp_path: Path
    ) -> None:
        ws = _workspace(tmp_path)
        res = _invoke(ws, "export", "--format", "graphml", "--fields", "title,abstract")
        assert res.exit_code == 0, res.output
        data = json.loads(res.output)["data"]
        path = next(p for p in data["files_written"] if "bibliographic_coupling" in p)
        g = nx.read_graphml(path)  # XML válido pese al \x0b del abstract
        attrs = g.nodes["P1"]
        assert set(attrs) == {"label", "title", "abstract"}
        assert attrs["abstract"] == "Resumen uno con control"

    def test_graphml_default_trae_comunidad_y_metadatos(self, tmp_path: Path) -> None:
        ws = _workspace(tmp_path)
        res = _invoke(ws, "export", "--format", "graphml")
        data = json.loads(res.output)["data"]
        path = next(p for p in data["files_written"] if "bibliographic_coupling" in p)
        attrs = nx.read_graphml(path).nodes["P1"]
        for key in ("title", "n_references", "community", "intra_community_pagerank"):
            assert key in attrs
        assert "abstract" not in attrs

    def test_fields_con_formato_de_corpus_es_error_de_uso(self, tmp_path: Path) -> None:
        ws = _workspace(tmp_path)
        res = _invoke(ws, "export", "--format", "arrow", "--fields", "title")
        assert res.exit_code == 1
        assert "--fields" in res.output

    def test_fields_desconocido_es_error_de_uso(self, tmp_path: Path) -> None:
        ws = _workspace(tmp_path)
        res = _invoke(ws, "export", "--format", "csv", "--fields", "titulo")
        assert res.exit_code == 1
        assert "titulo" in res.output

    def test_sin_store_sale_igual_con_warning(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.export import run_export

        ws = _workspace(tmp_path)
        data = run_export(
            tmp_path / "no-existe.duckdb",
            format="csv",
            out_dir=tmp_path / "out",
            networks_dir=ws.networks_dir,
        )
        assert any("sin metadatos del corpus" in w for w in data["warnings"])
        assert (tmp_path / "out" / "bibliographic_coupling" / "nodos.csv").exists()


# ---------------------------------------------------------------------------
# read top --by-community
# ---------------------------------------------------------------------------


class TestReadTopByCommunity:
    def test_con_build_usa_la_particion_del_build(self, tmp_path: Path) -> None:
        ws = _workspace(tmp_path)
        res = _invoke(ws, "read", "top", "--by-community", "--k", "2")
        assert res.exit_code == 0, res.output
        data = json.loads(res.output)["data"]
        assert data["partition"]["source"] == "build"
        assert data["partition"]["algo"] == "louvain"
        blocks = data["by_community"]
        assert len(blocks) == 2
        assert all(b["size"] == 3 and len(b["top"]) == 2 for b in blocks)
        top = blocks[0]["top"]
        prs = [n["intra_community_pagerank"] for n in top]
        assert prs == sorted(prs, reverse=True)
        assert {"id", "title", "intra_community_pagerank", "degree_centrality"} <= set(
            top[0]
        )
        # La comunidad coincide con la del export.
        exp = json.loads(_invoke(ws, "export", "--format", "csv").output)["data"]
        comm = {r["id"]: int(r["community"]) for r in _nodos(exp)}
        for block in blocks:
            for node in block["top"]:
                assert comm[node["id"]] == block["community"]

    def test_sin_build_recomputa(self, tmp_path: Path) -> None:
        from bib2graph.service.reads import get_top

        ws = _workspace(tmp_path, build=False)
        data = get_top(ws, by_community=True, k=5)
        assert data["partition"]["source"] == "recomputed"
        assert sum(b["size"] for b in data["by_community"]) == 6
        p1 = next(n for b in data["by_community"] for n in b["top"] if n["id"] == "P1")
        assert p1["title"] == _LONG_TITLE

    def test_sin_flag_no_cambia_la_salida(self, tmp_path: Path) -> None:
        from bib2graph.service.reads import get_top

        ws = _workspace(tmp_path, build=False)
        data = get_top(ws)
        assert "by_community" not in data and "partition" not in data

    def test_k_invalido(self, tmp_path: Path) -> None:
        from bib2graph.service.errors import DataError
        from bib2graph.service.reads import get_top

        ws = _workspace(tmp_path, build=False)
        with pytest.raises(DataError):
            get_top(ws, by_community=True, k=0)
        res = _invoke(ws, "read", "top", "--by-community", "--k", "0")
        # IntRange de Click: exit 2 bajo CliRunner; ``main()`` lo remapea a 1.
        assert res.exit_code != 0


# ---------------------------------------------------------------------------
# read stats --group-by author|institution|keyword|venue + --limit
# ---------------------------------------------------------------------------


class TestReadStatsGroupBy:
    def test_author_cuenta_papers_por_autor_con_label(self, tmp_path: Path) -> None:
        from bib2graph.service.reads import corpus_stats

        ws = _workspace(tmp_path, build=False)
        data = corpus_stats(ws, group_by="author")
        assert data["total"] == 6
        assert data["multi_valued"] is True
        assert data["groups"][0] == {"key": "A1", "count": 3, "label": "Ana"}
        assert data["groups"][1] == {"key": "A2", "count": 1, "label": "Beto"}
        assert data["groups"][-1] == {"key": None, "count": 3}  # P4 a P6 sin autor

    def test_institution_y_keyword(self, tmp_path: Path) -> None:
        from bib2graph.service.reads import corpus_stats

        ws = _workspace(tmp_path, build=False)
        inst = corpus_stats(ws, group_by="institution")
        assert inst["groups"][0] == {"key": "I1", "count": 2, "label": "UNAL"}
        kw = corpus_stats(ws, group_by="keyword")
        assert kw["groups"][:2] == [
            {"key": "redes", "count": 3},
            {"key": "ciencia", "count": 1},
        ]

    def test_venue_por_conteo_desc_con_null_al_final(self, tmp_path: Path) -> None:
        from bib2graph.service.reads import corpus_stats

        ws = _workspace(tmp_path, build=False)
        data = corpus_stats(ws, group_by="venue")
        assert data["multi_valued"] is False
        assert data["groups"] == [
            {"key": "Revista X", "count": 2},
            {"key": "Revista Y", "count": 1},
            {"key": None, "count": 3},
        ]
        assert data["total"] == 6

    def test_limit_y_n_groups(self, tmp_path: Path) -> None:
        ws = _workspace(tmp_path, build=False)
        res = _invoke(ws, "read", "stats", "--group-by", "author", "--limit", "1")
        assert res.exit_code == 0, res.output
        data = json.loads(res.output)["data"]
        assert len(data["groups"]) == 1
        assert data["n_groups"] == 3

    def test_humano_muestra_label(self, tmp_path: Path) -> None:
        ws = _workspace(tmp_path, build=False)
        res = CliRunner().invoke(
            b2g,
            ["--workspace", str(ws.root), "read", "stats", "--group-by", "author"],
            catch_exceptions=False,
        )
        assert "Ana (A1): 3" in res.output
