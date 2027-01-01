"""Tests de la curación rica (#440, ADR 0069).

Etiquetas/capas (``curate tag``, columna ``tags`` en dump/apply, filtros
``--tag`` en build/read list/export), filtro por tópico OpenAlex
(``--exclude-type`` + ``research_areas`` desde ``primary_topic``), dump con
abstract/cited_by_count y columnas del usuario preservadas, apply en lote con
progreso y ``snapshot create --label`` sin pisar.

Marcador: ``unit`` (DuckDB en tmp_path; sin red).
"""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.corpus import Corpus
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.service.errors import DataError

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)


def _row(
    id: str,
    *,
    status: str = "candidate",
    is_seed: bool = False,
    title: str | None = None,
    areas: list[str] | None = None,
    abstract: str | None = None,
    cited_by: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "source_id": None,
        "doi": None,
        "title": title or f"T {id}",
        "year": 2020,
        "abstract": abstract,
        "source": None,
        "language": "en",
        "publisher": None,
        "research_areas": areas,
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
        "cited_by_id": cited_by,
    }


def _rows() -> list[dict[str, Any]]:
    return [
        _row("S1", is_seed=True, areas=["Labor economics", "Economics"]),
        _row("P1", areas=["Minimum wage", "Economics"], cited_by=["X", "Y", "Z"]),
        _row("P2", areas=["Soil science", "Agronomy"], abstract="Un resumen."),
        _row("P3"),
    ]


def _store(tmp_path: Path, rows: list[dict[str, Any]] | None = None) -> Path:
    from bib2graph.stores.duckdb import DuckDBStore

    path = tmp_path / "lib.duckdb"
    store = DuckDBStore(path)
    store.persist(
        Corpus.from_arrow(pa.Table.from_pylist(rows or _rows(), schema=CORPUS_SCHEMA))
    )
    store.close()
    return path


def _ws(tmp_path: Path, rows: list[dict[str, Any]] | None = None) -> Any:
    from bib2graph.stores.duckdb import DuckDBStore
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "t")
    store = DuckDBStore(ws.library_path)
    store.persist(
        Corpus.from_arrow(pa.Table.from_pylist(rows or _rows(), schema=CORPUS_SCHEMA))
    )
    store.close()
    return ws


def _tags(path: Path) -> dict[str, list[str]]:
    from bib2graph.stores.duckdb import DuckDBStore

    store = DuckDBStore(path)
    try:
        return store.backend.load_tags()
    finally:
        store.close()


def _statuses(path: Path) -> dict[str, str]:
    from bib2graph.stores.duckdb import DuckDBStore

    store = DuckDBStore(path)
    try:
        return {
            r["id"]: r["curation_status"] for r in store.load().to_arrow().to_pylist()
        }
    finally:
        store.close()


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        return list(reader.fieldnames or []), rows


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def _run(ws: Any, *args: str) -> dict[str, Any]:
    res = CliRunner().invoke(b2g, ["--workspace", str(ws.root), *args, "--json"])
    assert res.exit_code == 0, res.output
    env: dict[str, Any] = json.loads(res.output.strip().splitlines()[-1])
    return env


# Núcleo puro: tags.py


class TestTagsCore:
    def test_normalize(self) -> None:
        from bib2graph.tags import normalize_tag, normalize_tags

        assert normalize_tag("  Núcleo ") == "núcleo"
        assert normalize_tags(["b", "A", "a"]) == ["a", "b"]

    @pytest.mark.parametrize("bad", ["", "   ", "a|b", "x\ny"])
    def test_normalize_invalida(self, bad: str) -> None:
        from bib2graph.tags import normalize_tag

        with pytest.raises(ValueError):
            normalize_tag(bad)

    def test_celda_ida_y_vuelta(self) -> None:
        from bib2graph.tags import format_tags_cell, parse_tags_cell

        assert parse_tags_cell("contraste | NUCLEO ||") == ["contraste", "nucleo"]
        assert parse_tags_cell("") == []
        assert parse_tags_cell(None) == []
        cell = format_tags_cell(["nucleo", "contraste"])
        assert parse_tags_cell(cell) == ["contraste", "nucleo"]


# Backend: tabla lateral paper_tags


class TestBackendTags:
    def test_sin_bump_de_schema_version(self, tmp_path: Path) -> None:
        from bib2graph.stores.duckdb import DuckDBStore

        path = _store(tmp_path)
        store = DuckDBStore(path)
        try:
            assert store.backend.store_schema_version() == "5"
        finally:
            store.close()

    def test_add_remove_set_e_ids(self, tmp_path: Path) -> None:
        from bib2graph.stores.duckdb import DuckDBStore

        path = _store(tmp_path)
        store = DuckDBStore(path)
        try:
            b = store.backend
            assert b.add_tags(["P1", "P2"], ["nucleo"], by="t") == 2
            assert b.add_tags(["P1"], ["nucleo"], by="t") == 0  # idempotente
            assert b.ids_with_tags(["nucleo"]) == {"P1", "P2"}
            assert b.remove_tags(["P2"], ["nucleo"]) == 1
            assert b.set_tags({"P1": ["contraste"], "P3": []}) == 1
            assert b.load_tags() == {"P1": ["contraste"]}
            assert len(b.tags_table()) == 1
        finally:
            store.close()

    def test_persisten_entre_aperturas(self, tmp_path: Path) -> None:
        from bib2graph.stores.duckdb import DuckDBStore

        path = _store(tmp_path)
        store = DuckDBStore(path)
        store.backend.add_tags(["P1"], ["nucleo"])
        store.close()
        assert _tags(path) == {"P1": ["nucleo"]}


# curate tag (servicio + CLI)


class TestCurateTag:
    def test_tag_por_ids_y_selector(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import tag_papers

        path = _store(tmp_path)
        data = tag_papers(
            path, ["P1"], tags=["Nucleo"], query="T P2", tagged_at=NOW, by="maria"
        )
        assert data["ids"] == ["P1", "P2"]
        assert data["tags"] == ["nucleo"]
        assert data["changed_count"] == 2
        assert data["selector_matched_count"] == 1
        assert _tags(path) == {"P1": ["nucleo"], "P2": ["nucleo"]}
        # No toca la decisión de curación.
        assert _statuses(path)["P1"] == "candidate"

    def test_tag_remove(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import tag_papers

        path = _store(tmp_path)
        tag_papers(path, ["P1", "P2"], tags=["nucleo", "contraste"])
        data = tag_papers(path, ["P1"], tags=["nucleo"], remove=True)
        assert data["action"] == "remove"
        assert data["changed_count"] == 1
        assert _tags(path) == {"P1": ["contraste"], "P2": ["contraste", "nucleo"]}

    def test_tag_id_inexistente(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import tag_papers

        path = _store(tmp_path)
        with pytest.raises(DataError, match="no encontrados"):
            tag_papers(path, ["NOPE"], tags=["x"])

    def test_tag_sin_objetivo(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import tag_papers

        path = _store(tmp_path)
        with pytest.raises(DataError, match="--ids"):
            tag_papers(path, [], tags=["x"])

    def test_tag_invalida(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import tag_papers

        path = _store(tmp_path)
        with pytest.raises(DataError, match="Etiqueta inválida"):
            tag_papers(path, ["P1"], tags=["a|b"])

    def test_cli_envelope(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        env = _run(ws, "curate", "tag", "--tag", "nucleo", "--ids", "P1")
        assert env["command"] == "curate tag"
        assert env["data"]["ids"] == ["P1"]
        assert env["data"]["action"] == "add"
        assert _tags(ws.library_path) == {"P1": ["nucleo"]}


# Filtro por tópico (research_areas) y mapeo OpenAlex primary_topic


class TestTopicos:
    def test_primary_topic_a_research_areas(self) -> None:
        from bib2graph.sources.openalex import _FIELDS, _primary_topic_areas

        assert "primary_topic" in _FIELDS.split(",")
        topic = {
            "display_name": "Minimum wage effects",
            "subfield": {"display_name": "Economics and Econometrics"},
            "field": {"display_name": "Economics, Econometrics and Finance"},
            "domain": {"display_name": "Social Sciences"},
        }
        assert _primary_topic_areas(topic) == [
            "Minimum wage effects",
            "Economics and Econometrics",
            "Economics, Econometrics and Finance",
            "Social Sciences",
        ]
        assert _primary_topic_areas(None) is None
        assert _primary_topic_areas({}) is None

    def test_work_to_row_puebla_research_areas(self) -> None:
        from bib2graph.sources.openalex import _work_to_row

        work = {
            "id": "https://openalex.org/W1",
            "title": "X",
            "primary_topic": {
                "display_name": "T",
                "subfield": {"display_name": "S"},
            },
        }
        row = _work_to_row(
            work, equation_id=None, fetched_at="2026-01-01T00:00:00+00:00"
        )
        assert row["research_areas"] == ["T", "S"]

    def test_filter_exclude_type_conserva_sin_topico(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import filter_corpus

        path = _store(tmp_path)
        data = filter_corpus(path, exclude_type=["Agronomy"], decided_at=NOW)
        assert data["criteria_applied"] == 1
        st = _statuses(path)
        assert st["P2"] == "rejected"
        assert st["P3"] == "candidate"  # sin tópico: no se excluye
        assert st["P1"] == "candidate"

    def test_reject_por_selector_exclude_type(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import select_ids_by_predicate

        rows = _rows()
        assert select_ids_by_predicate(rows, exclude_type=["Economics"]) == [
            "P2",
            "P3",
        ]
        assert select_ids_by_predicate(rows, type_in=["Economics"]) == ["S1", "P1"]

    def test_cli_filter_exclude_type(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        env = _run(ws, "curate", "filter", "--exclude-type", "Agronomy")
        assert env["data"]["criteria_applied"] == 1
        assert _statuses(ws.library_path)["P2"] == "rejected"


# curate dump: abstract, cited_by_count, tags y columnas del usuario


class TestDump:
    def test_columnas_nuevas_y_valores(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import run_curate_dump, tag_papers

        path = _store(tmp_path)
        tag_papers(path, ["P1"], tags=["nucleo", "contraste"])
        out = tmp_path / "c.csv"
        run_curate_dump(path, out_path=out, scope="all")
        fields, rows = _read_csv(out)
        for col in (
            "abstract",
            "tags",
            "topics",
            "cited_by_count",
            "cited_by_in_corpus",
        ):
            assert col in fields
        by_id = {r["id"]: r for r in rows}
        # ADR 0072: len(cited_by_id) es cited_by_in_corpus; cited_by_count = columna.
        assert by_id["P1"]["cited_by_in_corpus"] == "3"
        assert by_id["P1"]["cited_by_count"] == ""
        assert by_id["P1"]["references_count"] == "2"
        assert by_id["P3"]["cited_by_in_corpus"] == ""
        assert by_id["P2"]["abstract"] == "Un resumen."
        assert by_id["P1"]["tags"] == "contraste | nucleo"
        assert by_id["P1"]["topics"] == "Minimum wage | Economics"

    def test_redump_conserva_columnas_del_usuario(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import run_curate_dump

        path = _store(tmp_path)
        out = tmp_path / "c.csv"
        run_curate_dump(path, out_path=out, scope="all")
        fields, rows = _read_csv(out)
        for r in rows:
            r["posicion"] = f"pos-{r['id']}"
            r["note"] = f"nota {r['id']}"
        _write_csv(out, [*fields, "posicion"], rows)

        data = run_curate_dump(path, out_path=out, scope="all")
        assert data["user_columns_kept"] == ["posicion"]
        fields2, rows2 = _read_csv(out)
        assert fields2[-1] == "posicion"
        by_id = {r["id"]: r for r in rows2}
        assert by_id["P2"]["posicion"] == "pos-P2"
        assert by_id["P2"]["note"] == "nota P2"


# curate apply: tags, lote y progreso


class TestApply:
    def test_apply_tags_reemplaza_y_decide(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import (
            run_curate_dump,
            run_curate_from_csv,
            tag_papers,
        )

        path = _store(tmp_path)
        tag_papers(path, ["P2"], tags=["viejo"])
        out = tmp_path / "c.csv"
        run_curate_dump(path, out_path=out, scope="all")
        fields, rows = _read_csv(out)
        for r in rows:
            if r["id"] == "P1":
                r["tags"] = "Nucleo | contraste"
                r["decision"] = "accepted"
            if r["id"] == "P2":
                r["tags"] = ""
                r["decision"] = "rejected"
        _write_csv(out, fields, rows)

        msgs: list[str] = []
        data = run_curate_from_csv(path, out, decided_at=NOW, progress=msgs.append)
        assert data["accepted_count"] == 1
        assert data["rejected_count"] == 1
        assert data["tags_updated_count"] == 2
        assert _tags(path) == {"P1": ["contraste", "nucleo"]}
        st = _statuses(path)
        assert (st["P1"], st["P2"]) == ("accepted", "rejected")
        assert msgs and msgs[0].startswith("CSV leído")
        assert any("en lote" in m for m in msgs)

    def test_apply_sin_columna_tags_no_las_toca(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import run_curate_from_csv, tag_papers

        path = _store(tmp_path)
        tag_papers(path, ["P1"], tags=["nucleo"])
        out = tmp_path / "c.csv"
        _write_csv(out, ["id", "decision"], [{"id": "P1", "decision": "accepted"}])
        data = run_curate_from_csv(path, out, decided_at=NOW)
        assert data["tags_updated_count"] == 0
        assert _tags(path) == {"P1": ["nucleo"]}

    def test_apply_tag_invalida_no_toca_el_store(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import run_curate_from_csv

        path = _store(tmp_path)
        out = tmp_path / "c.csv"
        # Forzar un salto de línea dentro de la celda → etiqueta inválida.
        _write_csv(
            out,
            ["id", "decision", "tags"],
            [{"id": "P1", "decision": "accepted", "tags": "a\nb|"}],
        )
        with pytest.raises(DataError, match="tags"):
            run_curate_from_csv(path, out, decided_at=NOW)
        assert _statuses(path)["P1"] == "candidate"

    def test_apply_en_lote_muchas_filas(self, tmp_path: Path) -> None:
        """300 decisiones: una sola transacción, provenance con 1 evento por fila."""
        from bib2graph.service.curate import run_curate_from_csv
        from bib2graph.stores.duckdb import DuckDBStore

        rows = [_row(f"P{i}") for i in range(300)]
        path = _store(tmp_path, rows)
        out = tmp_path / "c.csv"
        _write_csv(
            out,
            ["id", "decision"],
            [
                {"id": f"P{i}", "decision": "accepted" if i % 2 else "rejected"}
                for i in range(300)
            ],
        )
        data = run_curate_from_csv(path, out, decided_at=NOW, by="maria")
        assert data["accepted_count"] == 150
        assert data["rejected_count"] == 150
        store = DuckDBStore(path)
        try:
            table = store.load().to_arrow().to_pylist()
        finally:
            store.close()
        for r in table:
            i = int(r["id"][1:])
            assert r["curation_status"] == ("accepted" if i % 2 else "rejected")
            events = json.loads(r["provenance"])
            decided = [e for e in events if e.get("decided_by") == "maria"]
            assert len(decided) == 1

    def test_cli_apply_progreso_solo_en_modo_humano(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        out = tmp_path / "c.csv"
        _write_csv(out, ["id", "decision"], [{"id": "P1", "decision": "accepted"}])
        runner = CliRunner()
        res = runner.invoke(
            b2g, ["--workspace", str(ws.root), "curate", "apply", str(out)]
        )
        assert res.exit_code == 0, res.output
        assert "CSV leído" in res.stderr
        res_json = runner.invoke(
            b2g, ["--workspace", str(ws.root), "curate", "apply", str(out), "--json"]
        )
        assert res_json.exit_code == 0
        assert "CSV leído" not in res_json.stderr


# Filtros --tag en build / read list / export


class TestFiltrosTag:
    def test_build_tag_recorta_y_sella(self, tmp_path: Path) -> None:
        import networkx as nx

        from bib2graph.service.curate import tag_papers

        ws = _ws(tmp_path)
        tag_papers(ws.library_path, ["P1", "P2"], tags=["nucleo"])
        env = _run(ws, "build", "--tag", "Nucleo")
        assert env["data"]["tags"] == ["nucleo"]
        g = nx.read_graphml(
            ws.networks_dir / "bibliographic_coupling" / "network.graphml"
        )
        assert {str(n) for n in g.nodes()} == {"P1", "P2"}
        assert ws.read_networks_tags() == ["nucleo"]
        assert _run(ws, "status")["data"]["networks_cache_stale"] is False
        # Un build sin --tag borra el sello.
        _run(ws, "build")
        assert ws.read_networks_tags() == []

    def test_build_tag_staleness_al_cambiar_etiquetas(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import tag_papers

        ws = _ws(tmp_path)
        tag_papers(ws.library_path, ["P1", "P2"], tags=["nucleo"])
        _run(ws, "build", "--tag", "nucleo")
        tag_papers(ws.library_path, ["P3"], tags=["nucleo"])
        assert _run(ws, "status")["data"]["networks_cache_stale"] is True

    def test_read_list_tag(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import tag_papers

        ws = _ws(tmp_path)
        tag_papers(ws.library_path, ["P1"], tags=["nucleo"])
        env = _run(ws, "read", "list", "--tag", "nucleo")
        assert env["data"]["count"] == 1
        assert env["data"]["papers"][0]["tags"] == ["nucleo"]
        env_all = _run(ws, "read", "list")
        assert env_all["data"]["count"] == 4

    def test_export_arrow_tag(self, tmp_path: Path) -> None:
        import pyarrow.feather as feather

        from bib2graph.service.curate import tag_papers

        ws = _ws(tmp_path)
        tag_papers(ws.library_path, ["P2", "P3"], tags=["contraste"])
        env = _run(
            ws,
            "export",
            "--format",
            "arrow",
            "--no-network",
            "--tag",
            "contraste",
            "--out-dir",
            str(tmp_path / "out"),
        )
        assert env["data"]["rows_exported"] == 2
        arrow_file = next(Path(p) for p in env["data"]["files_written"])
        ids = set(feather.read_table(arrow_file).column("id").to_pylist())
        assert ids == {"P2", "P3"}

    def test_export_graphml_tag_avisa(self, tmp_path: Path) -> None:
        from bib2graph.cli.commands.export import run_export

        ws = _ws(tmp_path)
        _run(ws, "build")
        data = run_export(
            ws.library_path,
            format="graphml",
            out_dir=tmp_path / "out",
            networks_dir=ws.networks_dir,
            tags=["x"],
        )
        assert any("--tag se ignora" in w for w in data["warnings"])


# snapshot create --label / sin pisar + etiquetas en el snapshot


class TestSnapshot:
    def test_default_no_pisa(self, tmp_path: Path) -> None:
        from bib2graph.service.snapshot import run_snapshot

        ws = _ws(tmp_path)
        a = run_snapshot(
            ws.library_path, snapshots_dir=ws.snapshots_dir, created_at=NOW
        )
        b = run_snapshot(
            ws.library_path, snapshots_dir=ws.snapshots_dir, created_at=NOW
        )
        assert a["snapshot_dir"] != b["snapshot_dir"]
        assert Path(a["snapshot_dir"]).name.startswith("20261231-120000-")
        assert Path(b["snapshot_dir"]).name.endswith("-2")
        assert (Path(a["snapshot_dir"]) / "corpus.parquet").exists()
        assert len(ws.list_snapshots()) == 2

    def test_label_y_label_ocupado(self, tmp_path: Path) -> None:
        from bib2graph.service.snapshot import run_snapshot

        ws = _ws(tmp_path)
        d = run_snapshot(
            ws.library_path, snapshots_dir=ws.snapshots_dir, label="ronda-2"
        )
        assert Path(d["snapshot_dir"]) == ws.snapshots_dir / "ronda-2"
        assert d["label"] == "ronda-2"
        with pytest.raises(DataError, match="nunca pisa"):
            run_snapshot(
                ws.library_path, snapshots_dir=ws.snapshots_dir, label="ronda-2"
            )

    @pytest.mark.parametrize("bad", ["../x", "a/b", "", "..", "-x"])
    def test_label_invalido(self, tmp_path: Path, bad: str) -> None:
        from bib2graph.service.snapshot import run_snapshot

        ws = _ws(tmp_path)
        with pytest.raises(DataError, match="--label"):
            run_snapshot(ws.library_path, snapshots_dir=ws.snapshots_dir, label=bad)

    def test_out_dir_sin_label_es_exacto(self, tmp_path: Path) -> None:
        from bib2graph.service.snapshot import run_snapshot

        ws = _ws(tmp_path)
        d = run_snapshot(ws.library_path, out_dir=tmp_path / "exacto")
        assert Path(d["snapshot_dir"]) == tmp_path / "exacto"

    def test_cli_label(self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        env = _run(ws, "snapshot", "create", "--label", "curada")
        assert Path(env["data"]["snapshot_dir"]) == ws.snapshots_dir / "curada"
        res = CliRunner().invoke(
            b2g,
            ["--workspace", str(ws.root), "snapshot", "create", "--label", "curada"],
        )
        assert res.exit_code != 0

    def test_etiquetas_viajan_en_el_snapshot(self, tmp_path: Path) -> None:
        from bib2graph.service.curate import tag_papers
        from bib2graph.service.snapshot import TAGS_FILENAME, run_restore, run_snapshot
        from bib2graph.workspace import Workspace

        ws = _ws(tmp_path)
        tag_papers(ws.library_path, ["P1", "P2"], tags=["nucleo"], by="maria")
        d = run_snapshot(ws.library_path, snapshots_dir=ws.snapshots_dir, label="s")
        assert d["tags_count"] == 2
        assert (Path(d["snapshot_dir"]) / TAGS_FILENAME).exists()

        ws2 = Workspace.init(tmp_path / "ws2", "t2")
        data = run_restore(
            ws2.library_path, Path(d["snapshot_dir"]) / "corpus.parquet", decided_at=NOW
        )
        assert data["tags_restored"] == 2
        assert _tags(ws2.library_path) == {"P1": ["nucleo"], "P2": ["nucleo"]}

    def test_snapshot_sin_etiquetas_no_escribe_archivo(self, tmp_path: Path) -> None:
        from bib2graph.service.snapshot import TAGS_FILENAME, run_snapshot

        ws = _ws(tmp_path)
        d = run_snapshot(ws.library_path, snapshots_dir=ws.snapshots_dir, label="s")
        assert d["tags_count"] == 0
        assert not (Path(d["snapshot_dir"]) / TAGS_FILENAME).exists()
