"""Tests de #438 (+ punto de #437): calibrar antes de sembrar (ADR 0067).

- ``seed --preview`` mide el universo (``meta.count``), el histograma por año,
  las ventanas "desde AÑO" y el top 10 sin escribir (D1).
- ``seed --preview --batch ecuaciones.tsv`` compara varias ecuaciones (D1).
- ``--type``/``--language`` y ``types:``/``languages:`` en el spec → ``type:``/
  ``language:`` de OpenAlex; S2/DOAJ fallan claro (D2).
- ``equation_id`` con microsegundos (D3).
- ``seed`` avisa al llegar a ``--max-results`` y reporta el universo (D4, #437).
- ``seed --label`` + ``read stats --group-by label`` (D5).

Marcador: ``unit`` (MockTransport, sin red real).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g

pytestmark = pytest.mark.unit

SAMPLE_WORKS: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "sample_works.json").read_text(
        encoding="utf-8"
    )
)

_BY_YEAR = [
    {"key": "2010", "key_display_name": "2010", "count": 5},
    {"key": "2018", "key_display_name": "2018", "count": 7},
    {"key": "2023", "key_display_name": "2023", "count": 11},
    {"key": "unknown", "key_display_name": "unknown", "count": 2},
]


def _params(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(str(request.url)).query).items()}


def _transport(
    *,
    universe: int = 23,
    works: list[dict[str, Any]] | None = None,
    seen: list[dict[str, str]] | None = None,
) -> httpx.MockTransport:
    """OpenAlex simulado: ``group_by`` → histograma; si no, 1 página + ``meta.count``."""
    page = SAMPLE_WORKS if works is None else works

    def handler(request: httpx.Request) -> httpx.Response:
        params = _params(request)
        if seen is not None:
            seen.append(params)
        if "group_by" in params:
            return httpx.Response(200, json={"meta": {}, "group_by": _BY_YEAR})
        first = params.get("page", "1") == "1"
        body = {
            "results": page if first else [],
            "meta": {"count": universe, "next_cursor": None},
        }
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def _sin_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)


def _patch_openalex(
    monkeypatch: pytest.MonkeyPatch, transport: httpx.BaseTransport
) -> None:
    """Inyecta ``transport`` en todo ``OpenAlexSource`` que arme el registro."""
    import bib2graph.sources.openalex as oa_mod

    original = oa_mod.OpenAlexSource

    class _Mocked(original):  # type: ignore[valid-type,misc]
        def __init__(self, **kwargs: Any) -> None:
            kwargs["transport"] = transport
            super().__init__(**kwargs)

    monkeypatch.setattr(oa_mod, "OpenAlexSource", _Mocked)


def _envelope(stdout: str) -> dict[str, Any]:
    lines = [ln for ln in stdout.splitlines() if ln.strip()]
    assert len(lines) == 1, stdout
    return json.loads(lines[0])


# ---------------------------------------------------------------------------
# D2 — tipo e idioma
# ---------------------------------------------------------------------------


def test_translate_agrega_type_y_language() -> None:
    from bib2graph.sources.openalex import _translate

    q, report = _translate(
        "policy mix", types=["Article", "preprint"], languages=["es,pt"]
    )
    assert q.endswith(",type:article|preprint,language:es|pt")
    assert any("type:article|preprint" in r for r in report)


def test_translate_nativo_tambien_agrega_type_y_language() -> None:
    from bib2graph.sources.openalex import _translate

    q, _ = _translate("title.search:x", native=True, languages=["es"])
    assert q == "title.search:x,language:es"


def test_run_seed_native_aplica_anios_tipo_idioma(tmp_path: Path) -> None:
    """--native ya no ignora en silencio años/tipo/idioma: van al filtro enviado."""
    from bib2graph.cli.commands.seed import run_seed

    seen: list[dict[str, str]] = []
    run_seed(
        tmp_path / "s.duckdb",
        "title.search:x",
        native=True,
        min_year=2016,
        max_year=2020,
        types=["article"],
        languages=["es"],
        transport=_transport(seen=seen),
    )
    assert seen[0]["filter"] == (
        "title.search:x,from_publication_date:2016-01-01,"
        "to_publication_date:2020-12-31,type:article,language:es"
    )


def test_cli_native_con_exclude_es_usage_error_sin_red(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no debe tocar la red")

    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "ws")
    _patch_openalex(monkeypatch, httpx.MockTransport(boom))
    runner = CliRunner()
    for extra in (["--preview"], []):
        result = runner.invoke(
            b2g,
            [
                "--workspace",
                str(ws.root),
                "seed",
                "--equation",
                "title.search:x",
                "--native",
                "--exclude",
                "y",
                *extra,
                "--json",
            ],
        )
        assert result.exit_code == 1, result.output
        assert "--native" in _envelope(result.stdout)["error"]["message"]


@pytest.mark.parametrize(
    ("fn", "bad"),
    [("normalize_types", "art icle"), ("normalize_languages", "spa")],
)
def test_valores_invalidos_fallan(fn: str, bad: str) -> None:
    import bib2graph.sources.equation as eq

    with pytest.raises(ValueError, match="inválido"):
        getattr(eq, fn)([bad])


def test_spec_acepta_types_languages_label(tmp_path: Path) -> None:
    """G4-8: antes 'Extra inputs are not permitted'."""
    from bib2graph.sources.equation import load_equation_spec

    p = tmp_path / "equation.yaml"
    p.write_text(
        "equation:\n  query: x\n  types: [article]\n  languages: [ES]\n"
        "  label: pilar-a\n",
        encoding="utf-8",
    )
    spec = load_equation_spec(p)
    assert spec.types == ["article"]
    assert spec.languages == ["es"]
    assert spec.label == "pilar-a"


def test_run_seed_traduce_type_language_al_filtro(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import run_seed

    seen: list[dict[str, str]] = []
    data = run_seed(
        tmp_path / "s.duckdb",
        "policy mix",
        transport=_transport(seen=seen),
        types=["article"],
        languages=["es", "pt"],
    )
    assert "type:article" in seen[0]["filter"]
    assert "language:es|pt" in seen[0]["filter"]
    assert data["executed_query"] == seen[0]["filter"]


@pytest.mark.parametrize("provider", ["s2", "doaj"])
def test_type_language_con_otro_proveedor_exit_3(provider: str) -> None:
    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(
            b2g,
            [
                "seed",
                "--equation",
                "x",
                "--preview",
                "--source",
                provider,
                "--language",
                "es",
                "--json",
            ],
        )
    assert result.exit_code == 3, result.output
    assert "seed_filters" in _envelope(result.stdout)["error"]["message"]


# ---------------------------------------------------------------------------
# D1 — preview con universo, ventanas y top
# ---------------------------------------------------------------------------


def test_openalex_preview_mide_universo_histograma_y_top() -> None:
    from bib2graph.sources.openalex import OpenAlexSource

    seen: list[dict[str, str]] = []
    src = OpenAlexSource(transport=_transport(universe=23, seen=seen))
    out = src.preview("policy mix", min_year=2000)

    assert out["universe"] == 23
    assert out["by_year"] == [
        {"year": 2010, "count": 5},
        {"year": 2018, "count": 7},
        {"year": 2023, "count": 11},
    ]
    assert len(out["top"]) == len(SAMPLE_WORKS)
    assert out["top"][0]["id"].startswith("W")
    head = seen[0]
    assert head["per_page"] == "10"
    assert head["sort"] == "cited_by_count:desc"
    assert "from_publication_date:2000-01-01" in head["filter"]
    assert seen[1]["group_by"] == "publication_year"


def test_window_counts_desde_anio() -> None:
    from bib2graph.cli.commands._seed_preview import window_counts

    by_year = [{"year": 2010, "count": 5}, {"year": 2018, "count": 7}]
    assert window_counts(by_year, [2016, 2019]) == [
        {"since": 2016, "count": 7},
        {"since": 2019, "count": 0},
    ]


def test_cli_preview_json_reporta_universo_ventanas_top(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_openalex(monkeypatch, _transport(universe=500))
    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(
            b2g,
            [
                "seed",
                "--equation",
                "policy mix",
                "--preview",
                "--windows",
                "2016,2020",
                "--label",
                "A",
                "--json",
            ],
            catch_exceptions=False,
        )
        assert not Path("library.duckdb").exists()
    assert result.exit_code == 0, result.output
    env = _envelope(result.stdout)
    data = env["data"]
    assert data["preview"] is True and data["counted"] is True
    assert data["universe"] == 500
    assert data["windows"] == [
        {"since": 2016, "count": 18},
        {"since": 2020, "count": 11},
    ]
    assert data["max_results"] == 200 and data["would_truncate"] is True
    assert data["label"] == "A"
    assert "warnings" not in data
    assert any("supera --max-results" in w for w in env["warnings"])


def test_cli_preview_humano_muestra_universo_y_top(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_openalex(monkeypatch, _transport(universe=3))
    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(
            b2g, ["seed", "--equation", "x", "--preview"], catch_exceptions=False
        )
    assert result.exit_code == 0, result.output
    assert "Universo (meta.count): 3" in result.stdout
    assert "Top 3 por citas" in result.stdout


def test_cli_preview_offline_no_toca_la_red(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise AssertionError("--offline no debe hacer requests")

    _patch_openalex(monkeypatch, httpx.MockTransport(boom))
    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(
            b2g,
            ["seed", "--equation", "x", "--preview", "--offline", "--json"],
            catch_exceptions=False,
        )
    assert result.exit_code == 0, result.output
    data = _envelope(result.stdout)["data"]
    assert data["counted"] is False and data["universe"] is None


@pytest.mark.parametrize("flag", [["--offline"], ["--windows", "2016"]])
def test_flags_de_preview_sin_preview_son_usage_error(flag: list[str]) -> None:
    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(b2g, ["seed", "--equation", "x", *flag, "--json"])
    assert result.exit_code == 1, result.output


# ---------------------------------------------------------------------------
# D1 — lote de ecuaciones
# ---------------------------------------------------------------------------


_TSV = (
    "# ecuaciones de prueba\n"
    "label\tquery\tlanguages\tmin_year\n"
    'A1\t"policy mix"\t-\t-\n'
    'ES1\t"instrumentos de política"\tes|pt\t2016\n'
)


def test_load_equation_batch_con_defaults(tmp_path: Path) -> None:
    from bib2graph.sources.equation import load_equation_batch

    p = tmp_path / "e.tsv"
    p.write_text(_TSV, encoding="utf-8")
    specs = load_equation_batch(p, defaults={"types": ["article"]})
    assert [s.label for s in specs] == ["A1", "ES1"]
    assert specs[0].languages == [] and specs[0].min_year is None
    assert specs[1].languages == ["es", "pt"] and specs[1].min_year == 2016
    assert all(s.types == ["article"] for s in specs)


def test_load_equation_batch_sin_label_usa_linea(tmp_path: Path) -> None:
    from bib2graph.sources.equation import load_equation_batch

    p = tmp_path / "e.tsv"
    p.write_text("query\nfoo\nbar\n", encoding="utf-8")
    assert [s.label for s in load_equation_batch(p)] == ["L2", "L3"]


@pytest.mark.parametrize(
    ("content", "match"),
    [
        ("label\tecuacion\nA\tx\n", "desconocida"),
        ("label\nA\n", "query"),
        ("query\tlanguages\nx\tspa\n", "línea 2"),
        ("# nada\n", "encabezado"),
    ],
)
def test_load_equation_batch_errores(tmp_path: Path, content: str, match: str) -> None:
    from bib2graph.sources.equation import load_equation_batch

    p = tmp_path / "e.tsv"
    p.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        load_equation_batch(p)


def test_cli_preview_batch_compara_ecuaciones(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, str]] = []
    _patch_openalex(monkeypatch, _transport(universe=40, seen=seen))
    runner = CliRunner()
    with runner.isolated_filesystem():
        Path("e.tsv").write_text(_TSV, encoding="utf-8")
        result = runner.invoke(
            b2g,
            ["seed", "--preview", "--batch", "e.tsv", "--windows", "2016", "--json"],
            catch_exceptions=False,
        )
    assert result.exit_code == 0, result.output
    data = _envelope(result.stdout)["data"]
    assert data["count"] == 2
    assert [it["label"] for it in data["batch"]] == ["A1", "ES1"]
    assert all(it["universe"] == 40 for it in data["batch"])
    assert data["batch"][0]["windows"] == [{"since": 2016, "count": 18}]
    assert "language:es|pt" in data["batch"][1]["executed_query"]
    assert len(seen) == 4  # 2 requests por ecuación


def test_cli_preview_batch_humano(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_openalex(monkeypatch, _transport(universe=40))
    runner = CliRunner()
    with runner.isolated_filesystem():
        Path("e.tsv").write_text(_TSV, encoding="utf-8")
        result = runner.invoke(
            b2g, ["seed", "--preview", "--batch", "e.tsv"], catch_exceptions=False
        )
    assert result.exit_code == 0, result.output
    assert "A1" in result.stdout and "T=40" in result.stdout


def test_batch_sin_preview_es_usage_error() -> None:
    runner = CliRunner()
    with runner.isolated_filesystem():
        Path("e.tsv").write_text(_TSV, encoding="utf-8")
        result = runner.invoke(b2g, ["seed", "--batch", "e.tsv", "--json"])
    assert result.exit_code == 1, result.output


# ---------------------------------------------------------------------------
# D3/D4 — equation_id único y aviso de tope (#437)
# ---------------------------------------------------------------------------


def test_equation_id_tiene_microsegundos() -> None:
    from bib2graph.sources.base import new_equation_id

    eid = new_equation_id()
    assert eid.startswith("eq-") and len(eid) == len("eq-20261231T120000123456")


def test_run_seed_reporta_universo_y_truncado(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import _seed_warnings, run_seed

    data = run_seed(
        tmp_path / "s.duckdb",
        "x",
        transport=_transport(universe=9000),
        max_results=len(SAMPLE_WORKS),
    )
    assert data["universe"] == 9000
    assert data["max_results"] == len(SAMPLE_WORKS)
    assert data["truncated"] is True
    assert any("9000" in w and "--max-results" in w for w in _seed_warnings(data))


def test_run_seed_sin_truncar_no_avisa(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import _seed_warnings, run_seed

    data = run_seed(
        tmp_path / "s.duckdb", "x", transport=_transport(universe=len(SAMPLE_WORKS))
    )
    assert data["truncated"] is False
    assert not any("--max-results" in w for w in _seed_warnings(data))


# ---------------------------------------------------------------------------
# D5 — etiquetas y read stats --group-by label
# ---------------------------------------------------------------------------


def _labeled_workspace(tmp_path: Path) -> Any:
    from bib2graph.cli.commands.seed import run_seed
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "ws")
    run_seed(
        ws.library_path, "a", transport=_transport(works=SAMPLE_WORKS[:2]), label="A"
    )
    run_seed(
        ws.library_path, "b", transport=_transport(works=SAMPLE_WORKS[1:]), label="B"
    )
    return ws


def test_run_seed_guarda_label_en_equations(tmp_path: Path) -> None:
    from bib2graph.stores.duckdb import DuckDBStore

    ws = _labeled_workspace(tmp_path)
    store = DuckDBStore(ws.library_path)
    try:
        labels = [eq["label"] for eq in store.backend.load_equations()]
    finally:
        store.close()
    assert labels == ["A", "B"]


def test_corpus_stats_group_by_label(tmp_path: Path) -> None:
    from bib2graph.service.reads import corpus_stats

    ws = _labeled_workspace(tmp_path)
    data = corpus_stats(ws, group_by="label")
    assert data["total"] == len(SAMPLE_WORKS)
    assert data["groups"] == [{"key": "A", "count": 2}, {"key": "B", "count": 2}]
    assert data["papers_in_multiple_labels"] == 1
    assert data["multi_valued"] is True and data["n_groups"] == 2
    limited = corpus_stats(ws, group_by="label", limit=1)
    assert limited["groups"] == [{"key": "A", "count": 2}]
    assert limited["n_groups"] == 2


def test_cli_read_stats_group_by_label(tmp_path: Path) -> None:
    ws = _labeled_workspace(tmp_path)
    result = CliRunner().invoke(
        b2g,
        ["--workspace", str(ws.root), "read", "stats", "--group-by", "label", "--json"],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    data = _envelope(result.stdout)["data"]
    assert data["group_by"] == "label"
    assert {g["key"] for g in data["groups"]} == {"A", "B"}


def test_cli_seed_label_con_from_bib_es_usage_error() -> None:
    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(
            b2g, ["seed", "--from-bib", "x.bib", "--label", "A", "--json"]
        )
    assert result.exit_code == 1, result.output


def test_labels_sobreviven_snapshot_y_restore(tmp_path: Path) -> None:
    """S-6 (ADR 0077): la etiqueta de la ecuación viaja en el manifest."""
    from datetime import UTC, datetime

    from bib2graph.service.reads import corpus_stats
    from bib2graph.service.snapshot import run_restore, run_snapshot
    from bib2graph.workspace import Workspace

    ws = _labeled_workspace(tmp_path)
    before = corpus_stats(ws, group_by="label")["groups"]
    snap = run_snapshot(ws.library_path, snapshots_dir=ws.snapshots_dir, label="r1")
    manifest = json.loads(
        (Path(snap["snapshot_dir"]) / "manifest.json").read_text(encoding="utf-8")
    )
    assert [eq["label"] for eq in manifest["equations"]] == ["A", "B"]

    ws2 = Workspace.init(tmp_path / "ws2", "ws2")
    run_restore(
        ws2.library_path,
        Path(snap["snapshot_dir"]) / "corpus.parquet",
        decided_at=datetime(2026, 12, 31, tzinfo=UTC),
    )
    after = corpus_stats(ws2, group_by="label")["groups"]
    assert after == before
    assert all(g["key"] is not None for g in after)
