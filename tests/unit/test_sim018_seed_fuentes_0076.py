"""Tests — ADR 0076: hallazgos de siembra, hidratación y fuentes previos a 0.18.

- ``hydrate`` completa ``authors_id`` de papers que solo traían nombres (.bib).
- ``hydrate --budget`` y la estimación de requests antes de correr.
- ORCID partido en varios perfiles de OpenAlex → se siembran todos y se avisa.
- ``--institution`` inexistente falla con un mensaje claro.
- Preview anclado sin texto de "términos en AND" y ventanas dentro del rango.
- ``--from-list`` señala las líneas que son el mismo trabajo.
- Workspace vacío sugiere sembrar (no ``seed --resolve``).
- Aviso de una sola vez cuando OpenAlex corre sin API key.

Marcador: ``unit`` (``httpx.MockTransport``, sin red).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlparse

import httpx
import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.constants import Col

pytestmark = pytest.mark.unit

_HEADERS = {"x-openalex-api-version": "2026-05-01"}


def _params(request: httpx.Request) -> dict[str, str]:
    return dict(parse_qsl(urlparse(str(request.url)).query))


def _page(results: list[dict[str, Any]]) -> httpx.Response:
    return httpx.Response(
        200,
        json={"results": results, "meta": {"count": len(results), "next_cursor": None}},
        headers=_HEADERS,
    )


def _work(short: str, *, doi: str | None = None) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{short}",
        "doi": f"https://doi.org/{doi}" if doi else None,
        "title": f"Obra {short}",
        "display_name": f"Obra {short}",
        "publication_year": 2020,
        "language": "en",
        "type": "article",
        "cited_by_count": 3,
        "abstract_inverted_index": {"Un": [0], "resumen": [1]},
        "authorships": [
            {
                "author": {
                    "id": "https://openalex.org/A0000000001",
                    "display_name": "Ana Ejemplo",
                },
                "institutions": [],
            },
            {
                "author": {
                    "id": "https://openalex.org/A0000000002",
                    "display_name": "Beto Muestra",
                },
                "institutions": [],
            },
        ],
        "keywords": [],
        "referenced_works": [],
        "primary_location": None,
    }


def _persist(db: Path, rows: list[dict[str, Any]]) -> None:
    from bib2graph.corpus import Corpus
    from bib2graph.schemas import CORPUS_SCHEMA
    from bib2graph.stores.duckdb import DuckDBStore

    base = dict.fromkeys(CORPUS_SCHEMA.names)
    full = [
        {
            **base,
            Col.PROVIDER: "openalex",
            Col.IS_SEED: True,
            Col.CURATION_STATUS: "candidate",
            Col.PROVENANCE: "[]",
            Col.CITED_BY_ID: [],
            **r,
        }
        for r in rows
    ]
    store = DuckDBStore(db)
    try:
        store.persist_replace(
            Corpus.from_arrow(pa.Table.from_pylist(full, schema=CORPUS_SCHEMA))
        )
    finally:
        store.close()


def _rows(db: Path) -> dict[str, dict[str, Any]]:
    from bib2graph.stores.duckdb import DuckDBStore

    store = DuckDBStore(db)
    try:
        return {r[Col.ID]: r for r in store.load().to_arrow().to_pylist()}
    finally:
        store.close()


def _works_transport(
    works: list[dict[str, Any]], calls: list[str]
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        flt = _params(request).get("filter", "")
        calls.append(flt)
        if flt.startswith("openalex_id:"):
            wanted = set(flt.removeprefix("openalex_id:").split("|"))
            return _page([w for w in works if w["id"].rsplit("/", 1)[-1] in wanted])
        if flt.startswith("doi:"):
            wanted = set(flt.removeprefix("doi:").split("|"))
            return _page(
                [
                    w
                    for w in works
                    if (w["doi"] or "").removeprefix("https://doi.org/") in wanted
                ]
            )
        return _page([])

    return httpx.MockTransport(handler)


# ---------------------------------------------------------------------------
# S-9: hydrate completa authors_id
# ---------------------------------------------------------------------------


def test_hydrate_completa_authors_id_de_un_bib(tmp_path: Path) -> None:
    from bib2graph.cli.commands.hydrate import run_hydrate

    db = tmp_path / "s.duckdb"
    _persist(
        db,
        [
            {
                Col.ID: "doi:10.1234/ejemplo.1",
                Col.DOI: "10.1234/ejemplo.1",
                Col.TITLE: "Obra local",
                Col.AUTHORS_RAW: ["Ejemplo, Ana", "Muestra, Beto"],
            }
        ],
    )
    data = run_hydrate(
        db,
        missing="authors",
        transport=_works_transport([_work("W1", doi="10.1234/ejemplo.1")], []),
    )
    assert data["filled"] == {"authors": 1}
    (row,) = _rows(db).values()
    assert row[Col.AUTHORS_ID] == ["A0000000001", "A0000000002"]
    assert row[Col.SOURCE_ID] == "W1"


def test_status_sugiere_hydrate_para_coautoria(tmp_path: Path) -> None:
    from bib2graph.corpus import Corpus
    from bib2graph.networks.facade import predict_build_preview
    from bib2graph.schemas import CORPUS_SCHEMA

    rows = [
        {
            **dict.fromkeys(CORPUS_SCHEMA.names),
            Col.ID: f"doi:10.1/{i}",
            Col.DOI: f"10.1/{i}",
            Col.AUTHORS_RAW: ["Ejemplo, Ana", "Muestra, Beto"],
            Col.IS_SEED: True,
            Col.PROVIDER: "openalex",
            Col.CURATION_STATUS: "candidate",
            Col.TITLE: f"T{i}",
            Col.PROVENANCE: "[]",
        }
        for i in range(2)
    ]
    corpus = Corpus.from_arrow(pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA))
    by_kind = {e["kind"]: e for e in predict_build_preview(corpus)}
    assert by_kind["author_collab"]["fix_command"] == "b2g hydrate --missing authors"
    assert all("seed --resolve" not in str(e["fix_command"]) for e in by_kind.values())


# ---------------------------------------------------------------------------
# S-8 / S-24: hydrate --budget, estimación y preview
# ---------------------------------------------------------------------------


def _many(db: Path, n: int) -> None:
    _persist(
        db,
        [
            {Col.ID: f"src:W{i}", Col.SOURCE_ID: f"W{i}", Col.TITLE: f"T{i}"}
            for i in range(n)
        ],
    )


def test_hydrate_preview_estima_requests(tmp_path: Path) -> None:
    from bib2graph.cli.commands.hydrate import run_hydrate

    db = tmp_path / "s.duckdb"
    _many(db, 250)
    data = run_hydrate(db, missing="abstract", preview=True)
    assert data["requests_estimated"] == 3
    assert data["requests_planned"] == 3
    data = run_hydrate(db, missing="abstract", preview=True, budget=2)
    assert data["requests_planned"] == 2
    assert data["deferred"] == 50
    assert data["budget_stopped"] is True


def test_hydrate_budget_topa_y_la_siguiente_corrida_avanza(tmp_path: Path) -> None:
    from bib2graph.cli.commands.hydrate import run_hydrate

    db = tmp_path / "s.duckdb"
    _many(db, 150)
    # OpenAlex no tiene nada de estos works: sin la marca de "ya intentados",
    # la segunda corrida volvería a pedir los mismos 100.
    calls1: list[str] = []
    d1 = run_hydrate(
        db, missing="abstract", budget=1, transport=_works_transport([], calls1)
    )
    assert len(calls1) == 1 and d1["deferred"] == 50
    calls2: list[str] = []
    run_hydrate(
        db, missing="abstract", budget=1, transport=_works_transport([], calls2)
    )
    first = set(calls1[0].removeprefix("openalex_id:").split("|"))
    second = set(calls2[0].removeprefix("openalex_id:").split("|"))
    assert len(second - first) == 50, "la 2.ª corrida debe empezar por lo no intentado"


def test_hydrate_budget_invalido(tmp_path: Path) -> None:
    from bib2graph.cli._errors import UsageError
    from bib2graph.cli.commands.hydrate import run_hydrate

    with pytest.raises(UsageError):
        run_hydrate(tmp_path / "s.duckdb", budget=0)


def test_cli_hydrate_preview_humano_sin_columna_ahora(tmp_path: Path) -> None:
    ws = tmp_path / "inv"
    res = CliRunner().invoke(b2g, ["init", str(ws)])
    assert res.exit_code == 0, res.output
    _many(ws / "library.duckdb", 4)
    res = CliRunner().invoke(
        b2g, ["--workspace", str(ws), "hydrate", "--missing", "abstract", "--preview"]
    )
    assert res.exit_code == 0, res.output
    assert "ahora" not in res.output
    assert "request(s)" in res.output


# ---------------------------------------------------------------------------
# S-3: ORCID con perfiles partidos
# ---------------------------------------------------------------------------


def test_orcid_partido_siembra_todos_los_perfiles() -> None:
    from bib2graph.cli.commands._seed_lists import (
        authors_warnings,
        compile_author_roster,
    )
    from bib2graph.sources.openalex import OpenAlexSource
    from bib2graph.sources.roster import RosterEntry

    orcid = "0000-0000-0000-0001"

    def handler(request: httpx.Request) -> httpx.Response:
        assert urlparse(str(request.url)).path == "/authors"
        return _page(
            [
                {
                    "id": "https://openalex.org/A0000000010",
                    "orcid": f"https://orcid.org/{orcid}",
                    "works_count": 14,
                },
                {
                    "id": "https://openalex.org/A0000000020",
                    "orcid": f"https://orcid.org/{orcid}",
                    "works_count": 230,
                },
            ]
        )

    src = OpenAlexSource(transport=httpx.MockTransport(handler))
    block = compile_author_roster(
        [RosterEntry(line=2, name="Ana Ejemplo", orcid=orcid)], src
    )
    assert block["ids"] == ["A0000000020", "A0000000010"]  # el de más obras primero
    assert block["split_profiles"][0]["ids"] == ["A0000000020", "A0000000010"]
    (warning,) = authors_warnings(block)
    assert "2 perfiles" in warning and orcid in warning


# ---------------------------------------------------------------------------
# S-18: institución inexistente, textos del preview anclado, ventanas
# ---------------------------------------------------------------------------


def test_institucion_inexistente_falla_claro() -> None:
    from bib2graph.cli._errors import DataError
    from bib2graph.cli.commands._seed_lists import anchored_query
    from bib2graph.sources.openalex import OpenAlexSource

    def handler(request: httpx.Request) -> httpx.Response:
        assert urlparse(str(request.url)).path == "/institutions"
        flt = _params(request)["filter"]
        assert flt == "ror:https://ror.org/0aaaaaa11|https://ror.org/0zzzzzz99"
        return _page(
            [{"id": "https://openalex.org/I1", "ror": "https://ror.org/0aaaaaa11"}]
        )

    src = OpenAlexSource(transport=httpx.MockTransport(handler))
    with pytest.raises(DataError, match="0zzzzzz99"):
        anchored_query(None, ("0aaaaaa11,0zzzzzz99",), src)


def test_institucion_existente_compila_el_filtro() -> None:
    from bib2graph.cli.commands._seed_lists import anchored_query
    from bib2graph.sources.openalex import OpenAlexSource

    def handler(request: httpx.Request) -> httpx.Response:
        return _page(
            [{"id": "https://openalex.org/I1", "ror": "https://ror.org/0aaaaaa11"}]
        )

    src = OpenAlexSource(transport=httpx.MockTransport(handler))
    query, block = anchored_query(None, ("https://ror.org/0aaaaaa11",), src)
    assert query == "authorships.institutions.ror:https://ror.org/0aaaaaa11"
    assert block is None


def test_ventanas_fuera_del_rango_de_anios_se_omiten() -> None:
    from bib2graph.cli.commands._seed_preview import windows_in_range

    assert windows_in_range([2017, 2022], 2008, 2012) == []
    assert windows_in_range([2005, 2010, 2022], 2008, 2012) == [2010]
    assert windows_in_range([2017, 2022], None, None) == [2017, 2022]


def test_preview_anclado_no_explica_terminos_en_and(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from bib2graph.cli.commands._seed_preview import render_preview_human

    data = {"executed_query": "authorships.author.id:A1", "counted": False}
    render_preview_human(data, equation=False)
    out = capsys.readouterr().out
    assert "AND" not in out and "No se sembró nada" in out
    render_preview_human(data)
    assert "AND" in capsys.readouterr().out


def test_institution_con_equation_explica_como_combinarlas() -> None:
    res = CliRunner().invoke(
        b2g,
        [
            "seed",
            "--institution",
            "0aaaaaa11",
            "--equation",
            "x",
            "--preview",
            "--json",
        ],
    )
    assert res.exit_code == 1
    env = json.loads(res.stdout)
    assert "--native" in env["error"]["message"]


# ---------------------------------------------------------------------------
# S-24: --from-list con líneas repetidas
# ---------------------------------------------------------------------------


def test_lista_marca_lineas_que_son_el_mismo_trabajo() -> None:
    from bib2graph.cli.commands._seed_lists import list_warnings, mark_duplicates

    resolved: list[dict[str, Any]] = [
        {"line": 1, "openalex_id": "W1"},
        {"line": 2, "openalex_id": "W2"},
        {"line": 5, "openalex_id": "W1"},
    ]
    assert mark_duplicates(resolved) == 1
    assert resolved[2]["duplicate_of_line"] == 1
    (warning,) = list_warnings({"resolved": resolved})
    assert "L5=L1" in warning


# ---------------------------------------------------------------------------
# S-17: workspace vacío
# ---------------------------------------------------------------------------


def test_workspace_vacio_sugiere_sembrar(tmp_path: Path) -> None:
    ws = tmp_path / "inv"
    assert CliRunner().invoke(b2g, ["init", str(ws)]).exit_code == 0
    res = CliRunner().invoke(b2g, ["--workspace", str(ws), "status", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)["data"]
    fixes = {e["fix_command"] for e in data["build_preview"]}
    assert fixes == {"b2g seed --equation '<ecuación>' --preview"}


# ---------------------------------------------------------------------------
# S-19: aviso de una sola vez sin OPENALEX_API_KEY
# ---------------------------------------------------------------------------


def test_aviso_sin_api_key_una_vez_por_corrida(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bib2graph.service import notices

    monkeypatch.setattr(notices, "ENABLED", True)
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    ws = tmp_path / "inv"
    assert CliRunner().invoke(b2g, ["init", str(ws)]).exit_code == 0
    _many(ws / "library.duckdb", 150)

    import bib2graph.sources.openalex as oa_mod

    original = oa_mod.OpenAlexSource

    class _Patched(original):  # type: ignore[misc,valid-type]
        def __init__(self, *a: Any, **kw: Any) -> None:
            kw["transport"] = _works_transport([], [])
            super().__init__(*a, **kw)

    monkeypatch.setattr(oa_mod, "OpenAlexSource", _Patched)
    res = CliRunner().invoke(
        b2g, ["--workspace", str(ws), "hydrate", "--missing", "abstract", "--json"]
    )
    assert res.exit_code == 0, res.output
    warnings = json.loads(res.stdout)["warnings"]
    hits = [w for w in warnings if "OPENALEX_API_KEY" in w]
    assert len(hits) == 1  # 2 requests, un solo aviso


def test_con_api_key_no_hay_aviso(monkeypatch: pytest.MonkeyPatch) -> None:
    from bib2graph.service import notices
    from bib2graph.sources.openalex import OpenAlexSource

    monkeypatch.setattr(notices, "ENABLED", True)
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    notices.reset_notices()
    with OpenAlexSource(api_key="clave-de-prueba")._client():
        pass
    assert notices.drain_notices() == []
    with OpenAlexSource()._client(), OpenAlexSource()._client():
        pass
    (notice,) = notices.drain_notices()
    assert "clave-de-prueba" not in notice
