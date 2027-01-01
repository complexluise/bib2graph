"""Tests — hallazgos de las simulaciones pre-release 0.18 (curación y lecturas).

- S-4: el selector ``--query`` no distingue mayúsculas ni acentos.
- S-7: ``curate apply`` acepta CSV con ``;``/tab/BOM; ``dump`` escribe con BOM.
- S-13: las etiquetas de curación salen en los exports (ADR 0077).
- S-15: el modo humano no imprime ``None``.
- S-22: ``read stats --group-by language`` ordena por conteo desc.

Marcador: ``unit`` (DuckDB en tmp_path, sin red).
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
from bib2graph.corpus import Corpus
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.service.errors import DataError

pytestmark = pytest.mark.unit


def _row(
    id: str,
    *,
    title: str | None = None,
    language: str | None = "en",
    work_type: str | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "source_id": None,
        "doi": None,
        "title": title or f"Paper {id}",
        "year": 2020,
        "abstract": None,
        "source": None,
        "language": language,
        "publisher": None,
        "research_areas": None,
        "provider": "openalex",
        "is_seed": False,
        "curation_status": "candidate",
        "provenance": None,
        "authors_raw": ["Ana Ejemplo"],
        "authors_id": None,
        "authors_affiliations": None,
        "keywords_raw": None,
        "keywords_id": None,
        "institutions_raw": None,
        "institutions_id": None,
        "references_id": ["R1"],
        "references_doi": None,
        "cited_by_id": None,
        "work_type": work_type,
    }


_ROWS = [
    _row("P1", title="Economía circular en ciudades", language="es"),
    _row("P2", title="ECONOMIA: una revisión", language="pt"),
    _row("P3", title="Economic outcomes", language="en"),
    _row("P4", title="Otra cosa distinta", language="es"),
    _row("P5", title="Economía política", language="pt"),
    _row("P6", title="Más sobre el tema", language="pt"),
]


def _ws(tmp_path: Path, rows: list[dict[str, Any]] | None = None) -> Any:
    from bib2graph.stores.duckdb import DuckDBStore
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "t")
    store = DuckDBStore(ws.library_path)
    try:
        store.persist(
            Corpus.from_arrow(pa.Table.from_pylist(rows or _ROWS, schema=CORPUS_SCHEMA))
        )
    finally:
        store.close()
    return ws


def _statuses(path: Path) -> dict[str, str]:
    from bib2graph.stores.duckdb import DuckDBStore

    store = DuckDBStore(path)
    try:
        return {
            r["id"]: r["curation_status"] for r in store.load().to_arrow().to_pylist()
        }
    finally:
        store.close()


# ---------------------------------------------------------------------------
# S-4 — selector --query insensible a acentos
# ---------------------------------------------------------------------------


class TestQueryAcentos:
    @pytest.mark.parametrize(
        ("needle", "haystack"),
        [
            ("economia", "Economía circular"),
            ("economía", "ECONOMIA"),
            ("EDUCACION", "educación"),
            ("ﬁnanzas", "Finanzas"),
        ],
    )
    def test_text_contains(self, needle: str, haystack: str) -> None:
        from bib2graph._text import text_contains

        assert text_contains(haystack, needle)

    def test_text_contains_no_matchea_otra_cosa(self) -> None:
        from bib2graph._text import fold_text, text_contains

        assert not text_contains("Economic", "economia")
        assert not text_contains(None, "x")
        assert fold_text(None) == ""

    def test_selector_igual_con_o_sin_acento(self) -> None:
        from bib2graph.service.curate import select_ids_by_predicate

        con = select_ids_by_predicate(_ROWS, query="economía")
        sin = select_ids_by_predicate(_ROWS, query="economia")
        assert con == sin == ["P1", "P2", "P5"]

    def test_read_list_y_reject_por_query(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import reject_papers
        from bib2graph.service.reads import list_papers

        ws = _ws(tmp_path)
        a = {p["id"] for p in list_papers(ws, query="economia")["papers"]}
        b = {p["id"] for p in list_papers(ws, query="ECONOMÍA")["papers"]}
        assert a == b == {"P1", "P2", "P5"}
        reject_papers(ws.library_path, [], query="ecónomia")
        st = _statuses(ws.library_path)
        assert {i for i, s in st.items() if s == "rejected"} == {"P1", "P2", "P5"}


# ---------------------------------------------------------------------------
# S-7 — CSV de curación: separador, BOM y mensaje de error
# ---------------------------------------------------------------------------


def _write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(text.encode(encoding))
    return path


class TestCsvCuracion:
    @pytest.mark.parametrize("delim", [";", "\t", ","])
    def test_apply_detecta_separador(self, tmp_path: Path, delim: str) -> None:
        from bib2graph.service.curate import run_curate_from_csv

        ws = _ws(tmp_path)
        text = (
            delim.join(["id", "title", "decision"])
            + "\r\n"
            + delim.join(["P1", "x", "accepted"])
            + "\r\n"
            + delim.join(["P4", "y", "rejected"])
            + "\r\n"
        )
        csv_path = _write(tmp_path / "cur.csv", text)
        data = run_curate_from_csv(ws.library_path, csv_path)
        assert data["accepted_count"] == 1 and data["rejected_count"] == 1
        st = _statuses(ws.library_path)
        assert st["P1"] == "accepted" and st["P4"] == "rejected"

    def test_apply_con_bom_y_punto_y_coma(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import run_curate_from_csv

        ws = _ws(tmp_path)
        csv_path = _write(
            tmp_path / "cur.csv", "id;decision\nP2;accepted\n", encoding="utf-8-sig"
        )
        data = run_curate_from_csv(ws.library_path, csv_path)
        assert data["accepted_count"] == 1

    def test_error_dice_que_columnas_encontro(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import run_curate_from_csv

        ws = _ws(tmp_path)
        csv_path = _write(tmp_path / "cur.csv", "ident;estado\nP1;accepted\n")
        with pytest.raises(DataError) as exc:
            run_curate_from_csv(ws.library_path, csv_path)
        msg = str(exc.value)
        assert "'ident'" in msg and "'estado'" in msg
        assert "';'" in msg and "punto y coma" in msg

    def test_dump_con_bom_y_apply_lo_relee(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import run_curate_dump, run_curate_from_csv

        ws = _ws(tmp_path)
        out = tmp_path / "curacion.csv"
        run_curate_dump(ws.library_path, out_path=out, scope="all")
        raw = out.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        with open(out, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            r["decision"] = "accepted" if r["id"] == "P3" else "undecided"
        with open(out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        data = run_curate_from_csv(ws.library_path, out)
        assert data["accepted_count"] == 1
        # Re-dump sobre el archivo con BOM: conserva el archivo legible.
        run_curate_dump(ws.library_path, out_path=out, scope="all")
        assert out.read_bytes().count(b"\xef\xbb\xbf") == 1


# ---------------------------------------------------------------------------
# S-13 — etiquetas en los exports
# ---------------------------------------------------------------------------


class TestTagsEnExports:
    def test_with_tags_column(self) -> None:
        from bib2graph.tags import with_tags_column

        table = pa.table(
            {"id": ["A", "B"]}, metadata={b"k": b"v"}
        )  # metadata se conserva
        out = with_tags_column(table, {"A": ["z", "nucleo"]})
        assert out.column("tags").to_pylist() == [["nucleo", "z"], []]
        assert out.schema.field("tags").type == pa.list_(pa.string())
        assert out.schema.metadata == {b"k": b"v"}
        # Idempotente: reemplaza la columna si ya estaba.
        again = with_tags_column(out, {"B": ["x"]})
        assert again.column("tags").to_pylist() == [[], ["x"]]

    def test_fields_acepta_tags(self) -> None:
        from bib2graph.exporters.node_fields import parse_fields

        assert parse_fields("title,tags") == ["title", "tags"]

    def test_enrich_paper_nodes_tags(self) -> None:
        from bib2graph.exporters.node_fields import enrich_paper_nodes
        from bib2graph.tags import with_tags_column

        table = with_tags_column(
            pa.Table.from_pylist([_row("P1"), _row("P2")], schema=CORPUS_SCHEMA),
            {"P1": ["nucleo", "contraste"]},
        )
        g: Any = nx.Graph()
        g.add_edge("P1", "P2")
        g.nodes["P2"]["tags"] = "viejo"
        enrich_paper_nodes(g, table)
        assert g.nodes["P1"]["tags"] == "contraste | nucleo"
        assert "tags" not in g.nodes["P2"]

    def test_export_arrow_lleva_tags(self, tmp_path: Path) -> None:
        import pyarrow.feather as feather

        from bib2graph.service.curate import tag_papers

        ws = _ws(tmp_path)
        tag_papers(ws.library_path, ["P1", "P2"], tags=["nucleo"])
        res = CliRunner().invoke(
            b2g,
            [
                "--workspace",
                str(ws.root),
                "export",
                "--format",
                "arrow",
                "--no-network",
                "--tag",
                "nucleo",
                "--out-dir",
                str(tmp_path / "out"),
                "--json",
            ],
        )
        assert res.exit_code == 0, res.output
        env = json.loads(res.output.strip().splitlines()[-1])
        table = feather.read_table(env["data"]["files_written"][0])
        tags = dict(
            zip(
                table.column("id").to_pylist(),
                table.column("tags").to_pylist(),
                strict=True,
            )
        )
        assert tags == {"P1": ["nucleo"], "P2": ["nucleo"]}


# ---------------------------------------------------------------------------
# S-15 / S-22 — lecturas: sin "None" y language por conteo
# ---------------------------------------------------------------------------


class TestLecturas:
    def test_stats_language_por_conteo_desc(self, tmp_path: Path) -> None:
        from bib2graph.service.reads import corpus_stats

        rows = [*_ROWS, _row("P7", language=None)]
        ws = _ws(tmp_path, rows)
        data = corpus_stats(ws, group_by="language", limit=2)
        assert [g["key"] for g in data["groups"]] == ["pt", "es"]
        full = corpus_stats(ws, group_by="language")
        assert [g["key"] for g in full["groups"]] == ["pt", "es", "en", None]

    def test_stats_humano_sin_none(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        for dim, text in (
            ("type", "(sin tipo"),
            ("label", "(sin etiqueta de ecuación)"),
        ):
            res = CliRunner().invoke(
                b2g, ["--workspace", str(ws.root), "read", "stats", "--group-by", dim]
            )
            assert res.exit_code == 0, res.output
            assert "None" not in res.output
            assert text in res.output

    def test_status_preview_sin_fix_no_imprime_none(self) -> None:
        from bib2graph.cli.commands.status import _preview_line

        entry: dict[str, Any] = {
            "kind": "cocitation",
            "would_be_empty": True,
            "reason": "0/3 seeds con cited_by_id",
            "fix_command": None,
        }
        line = _preview_line(entry)
        assert "None" not in line and "no trae ese dato" in line
        entry["fix_command"] = "b2g seed --resolve"
        assert _preview_line(entry).endswith("→ b2g seed --resolve")

    def test_status_humano_duplicados(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        res = CliRunner().invoke(b2g, ["--workspace", str(ws.root), "status"])
        assert res.exit_code == 0, res.output
        assert "versiones probables del mismo trabajo: ninguna" in res.output
        assert "None" not in res.output
