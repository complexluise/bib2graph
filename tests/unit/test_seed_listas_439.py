"""Tests de #439 (ADR 0068): sembrar desde listas, autores o institución e hidratar.

- ``sources.reflist``: parseo de listas (txt/csv) y puntaje determinista de citas.
- ``sources.roster``: roster de autores, filtros de autor e institución.
- ``seed --from-list``: DOI, arXiv, id de OpenAlex y cita libre con confianza;
  lo no resuelto se reporta y no se siembra.
- ``seed --authors`` / ``--institution``: filtro nativo; nombres sin id quedan
  pendientes con candidatos (nunca se eligen solos).
- ``b2g hydrate`` y ``seed --from-bib --resolve``: completan lo vacío sin pisar.

Marcador: ``unit`` (MockTransport, sin red real).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pyarrow as pa
import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.constants import Col
from bib2graph.sources.reflist import (
    RefEntry,
    load_reference_list,
    parse_citation,
    parse_reference_csv,
    parse_reference_text,
    score_candidate,
)
from bib2graph.sources.roster import (
    authors_filter,
    institution_filter,
    parse_roster_csv,
    parse_roster_text,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _sin_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.setattr("time.sleep", lambda *_: None)


def _params(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(str(request.url)).query).items()}


def _work(
    wid: str,
    title: str,
    year: int,
    *,
    doi: str | None = None,
    authors: tuple[str, ...] = ("Ana Pérez",),
    abstract: bool = True,
    cites: int = 0,
) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{wid}",
        "doi": f"https://doi.org/{doi}" if doi else None,
        "title": title,
        "display_name": title,
        "publication_year": year,
        "language": "en",
        "cited_by_count": cites,
        "abstract_inverted_index": {"Un": [0], "resumen": [1]} if abstract else None,
        "authorships": [
            {
                "author": {"id": f"https://openalex.org/A{i}", "display_name": a},
                "institutions": [
                    {
                        "id": "https://openalex.org/I1",
                        "display_name": "Universidad X",
                        "country_code": "CO",
                    }
                ],
            }
            for i, a in enumerate(authors, start=1)
        ],
        "keywords": [{"id": "https://openalex.org/K1", "display_name": "info"}],
        "referenced_works": ["https://openalex.org/W900", "https://openalex.org/W901"],
        "primary_location": {"source": {"display_name": "Entropy"}},
        "type": "article",
    }


class _FakeOpenAlex:
    """OpenAlex simulado por filtro: ``doi:``, ``openalex_id:``, ``title.search:``,
    ``authorships…`` y ``/authors``. Registra cada request en ``seen``."""

    def __init__(
        self,
        works: list[dict[str, Any]],
        *,
        title_hits: dict[str, list[dict[str, Any]]] | None = None,
        authors: dict[str, list[dict[str, Any]]] | None = None,
        orcids: dict[str, str] | None = None,
    ) -> None:
        self.works = works
        self.title_hits = title_hits or {}
        self.authors = authors or {}
        self.orcids = orcids or {}
        self.seen: list[tuple[str, dict[str, str]]] = []

    def _page(self, results: list[dict[str, Any]]) -> httpx.Response:
        return httpx.Response(
            200, json={"results": results, "meta": {"count": len(results)}}
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = _params(request)
        path = urlparse(str(request.url)).path
        self.seen.append((path, params))
        if path == "/authors":
            if "search" in params:
                return self._page(self.authors.get(params["search"], []))
            wanted = params["filter"].removeprefix("orcid:").split("|")
            return self._page(
                [
                    {
                        "id": f"https://openalex.org/{aid}",
                        "orcid": f"https://orcid.org/{o}",
                    }
                    for o, aid in self.orcids.items()
                    if o in wanted
                ]
            )
        flt = params.get("filter", "")
        if flt.startswith("doi:"):
            wanted = set(flt.removeprefix("doi:").split("|"))
            hits = [
                w
                for w in self.works
                if (w["doi"] or "").removeprefix("https://doi.org/") in wanted
            ]
            return self._page(hits)
        if flt.startswith("openalex_id:"):
            wanted = set(flt.removeprefix("openalex_id:").split("|"))
            return self._page(
                [w for w in self.works if w["id"].rsplit("/", 1)[-1] in wanted]
            )
        if flt.startswith("title.search:"):
            return self._page(
                self.title_hits.get(flt.removeprefix("title.search:"), [])
            )
        if "group_by" in params:
            return httpx.Response(200, json={"meta": {}, "group_by": []})
        first = params.get("page", "1") == "1"
        return httpx.Response(
            200,
            json={
                "results": self.works if first else [],
                "meta": {"count": len(self.works), "next_cursor": None},
            },
        )

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


def _patch_openalex(
    monkeypatch: pytest.MonkeyPatch, transport: httpx.BaseTransport
) -> None:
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


def _workspace(tmp_path: Path) -> Path:
    runner = CliRunner()
    res = runner.invoke(b2g, ["init", str(tmp_path / "ws"), "--json"])
    assert res.exit_code == 0, res.output
    return tmp_path / "ws"


# ---------------------------------------------------------------------------
# sources.reflist — parseo
# ---------------------------------------------------------------------------


def test_parse_citation_estilo_apa_con_arxiv() -> None:
    e = parse_citation(
        "1. Williams, P.L. & Beer, R.D. (2010). *Nonnegative Decomposition of "
        "Multivariate Information*. arXiv:1004.2515v1 — el paper fundador.",
        line=3,
    )
    assert (e.line, e.kind, e.arxiv, e.year, e.author) == (
        3,
        "arxiv",
        "1004.2515",
        2010,
        "Williams",
    )
    assert e.title == "Nonnegative Decomposition of Multivariate Information"


def test_parse_citation_titulo_tras_el_anio_sin_marcas() -> None:
    e = parse_citation(
        "Harder, M., Salge, C. & Polani, D. (2013). Bivariate measure of redundant "
        "information. Phys. Rev. E 87:012130."
    )
    assert e.title == "Bivariate measure of redundant information"
    assert (e.year, e.author, e.kind) == (2013, "Harder", "citation")


def test_parse_citation_doi_y_openalex() -> None:
    assert (
        parse_citation("https://doi.org/10.3390/E16042161.").doi == "10.3390/e16042161"
    )
    assert (
        parse_citation("https://openalex.org/W2081988641").openalex_id == "W2081988641"
    )
    arxiv_doi = parse_citation("10.48550/arXiv.1004.2515")
    assert arxiv_doi.kind == "doi" and arxiv_doi.arxiv == "1004.2515"


def test_parse_reference_text_salta_comentarios_y_separadores() -> None:
    entries = parse_reference_text("# Núcleo\n\n10.1234/a\n---\nW123456789\nxx\n")
    assert [(e.line, e.kind) for e in entries] == [
        (3, "doi"),
        (5, "openalex_id"),
        (6, "unparsed"),
    ]


def test_parse_reference_csv_columnas_explicitas_ganan() -> None:
    entries = parse_reference_csv(
        "Title;Year;DOI;Author\n"
        "Quantifying Unique Information;2014;;Bertschinger, N.\n"
        ";;10.1234/x;\n"
    )
    assert entries[0] == RefEntry(
        line=2,
        raw="Quantifying Unique Information | 2014 | Bertschinger, N.",
        title="Quantifying Unique Information",
        year=2014,
        author="Bertschinger",
    )
    assert entries[1].doi == "10.1234/x"


def test_parse_reference_csv_sin_columnas_reconocidas_falla() -> None:
    with pytest.raises(ValueError, match="columna reconocida"):
        parse_reference_csv("foo,bar\n1,2\n")


def test_load_reference_list_vacia_falla(tmp_path: Path) -> None:
    p = tmp_path / "refs.txt"
    p.write_text("# nada\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no tiene referencias"):
        load_reference_list(p)


# ---------------------------------------------------------------------------
# sources.reflist — puntaje
# ---------------------------------------------------------------------------


def _entry(
    title: str, year: int | None = 2014, author: str | None = "Pérez"
) -> RefEntry:
    return RefEntry(line=1, raw=title, title=title, year=year, author=author)


def test_score_titulo_anio_y_autor_exactos_es_1() -> None:
    w = _work("W1", "Quantifying Unique Information", 2014, authors=("Ana Pérez",))
    assert score_candidate(_entry("Quantifying unique information."), w) == 1.0


def test_score_penaliza_anio_lejano_y_autor_ausente() -> None:
    w = _work("W1", "Quantifying Unique Information", 2019, authors=("Otro Nombre",))
    assert score_candidate(
        _entry("Quantifying Unique Information"), w
    ) == pytest.approx(0.6 * 0.85)


def test_score_subtitulo_omitido_en_la_cita() -> None:
    w = _work(
        "W1", "IDTxl: The Information Dynamics Toolkit xl: a Python package", 2019
    )
    e = _entry("IDTxl: The Information Dynamics Toolkit xl", year=2019)
    assert score_candidate(e, w) == pytest.approx(0.95)


def test_score_titulo_corto_sin_anio_ni_autor_no_alcanza() -> None:
    w = _work("W1", "Sams-Ø-information", 1990)
    assert score_candidate(_entry("O-information", year=None, author=None), w) < 0.85


# ---------------------------------------------------------------------------
# sources.roster
# ---------------------------------------------------------------------------


def test_roster_csv_formato_cider() -> None:
    entries = parse_roster_csv(
        "persona,openalex_id,orcid,display_name_oa,estado\n"
        "Gonzalo Vargas Forero,A5051670340,,Gonzalo Vargas Forero,planta\n"
        "Adriana Hurtado,https://openalex.org/A5054996294,0000-0002-8050-2830,,planta\n"
        "Jairo Santander,,https://orcid.org/0000-0002-5822-648x,,planta\n"
        "Matthieu de Castelbajac,,,,planta\n"
    )
    assert [(e.name, e.openalex_id, e.orcid) for e in entries] == [
        ("Gonzalo Vargas Forero", "A5051670340", None),
        ("Adriana Hurtado", "A5054996294", "0000-0002-8050-2830"),
        ("Jairo Santander", None, "0000-0002-5822-648X"),
        ("Matthieu de Castelbajac", None, None),
    ]


def test_roster_txt_id_orcid_o_nombre() -> None:
    entries = parse_roster_text("A123456\n0000-0002-5822-6489\n# c\nAna Pérez\n")
    assert [(e.line, e.openalex_id, e.orcid, e.name) for e in entries] == [
        (1, "A123456", None, None),
        (2, None, "0000-0002-5822-6489", None),
        (4, None, None, "Ana Pérez"),
    ]


def test_filtros_de_autor_e_institucion() -> None:
    assert authors_filter(["A1", "A2", "A1"]) == "authorships.author.id:A1|A2"
    assert institution_filter(["02mhbdp94", "https://ror.org/059yx9a68"]) == (
        "authorships.institutions.ror:https://ror.org/02mhbdp94|https://ror.org/059yx9a68"
    )
    assert (
        institution_filter(["I162096671"]) == "authorships.institutions.id:I162096671"
    )
    with pytest.raises(ValueError, match="mezcla"):
        institution_filter(["02mhbdp94", "I162096671"])
    with pytest.raises(ValueError, match="no es un ROR"):
        institution_filter(["uniandes"])
    with pytest.raises(ValueError, match="máximo de 100"):
        authors_filter([f"A{i}" for i in range(101)])


# ---------------------------------------------------------------------------
# seed --from-list
# ---------------------------------------------------------------------------

_LIST = """# semillas
10.3390/e16042161
Williams, P.L. & Beer, R.D. (2010). *Nonnegative Decomposition of Multivariate Information*. arXiv:1004.2515
Harder, M. (2013). *Bivariate measure of redundant information*. Phys. Rev. E.
Rosas, F.E. et al. — trabajo sobre *O-information*.
10.9999/no-existe
"""

_WORKS = [
    _work("W10", "Quantifying Unique Information", 2014, doi="10.3390/e16042161"),
    _work(
        "W20",
        "Nonnegative Decomposition of Multivariate Information",
        2010,
        doi="10.48550/arxiv.1004.2515",
    ),
    _work(
        "W30",
        "Bivariate measure of redundant information",
        2013,
        authors=("M. Harder",),
    ),
]
_TITLE_HITS = {
    "Bivariate measure of redundant information": [
        _work("W31", "Bivariate measures of redundancy", 2020),
        _work(
            "W30",
            "Bivariate measure of redundant information",
            2013,
            authors=("M. Harder",),
        ),
    ],
    "O-information": [_work("W40", "Sams-Ø-information", 1990)],
}


def _fake() -> _FakeOpenAlex:
    return _FakeOpenAlex(_WORKS, title_hits=_TITLE_HITS)


def test_run_seed_from_list_resuelve_siembra_y_reporta(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import run_seed_from_list
    from bib2graph.stores.duckdb import DuckDBStore

    refs = tmp_path / "refs.txt"
    refs.write_text(_LIST, encoding="utf-8")
    fake = _fake()
    data = run_seed_from_list(
        tmp_path / "s.duckdb", refs, label="semillas", transport=fake.transport
    )

    assert data["seeded"] is True
    assert data["list"]["entries"] == 5
    assert data["list"]["by_method"] == {"arxiv": 1, "doi": 1, "title": 1}
    by_line = {r["line"]: r for r in data["resolved"]}
    assert by_line[2]["openalex_id"] == "W10" and by_line[2]["confidence"] == 1.0
    assert by_line[3]["method"] == "arxiv" and by_line[3]["openalex_id"] == "W20"
    assert by_line[4]["method"] == "title" and by_line[4]["openalex_id"] == "W30"
    unresolved = {u["line"]: u for u in data["unresolved"]}
    assert set(unresolved) == {5, 6}
    assert unresolved[5]["best_candidate"]["openalex_id"] == "W40"
    assert "no está en OpenAlex" in unresolved[6]["reason"]
    assert data["papers_added"] == 3
    assert data["papers_fetched"] == (
        data["papers_added"]
        + data["papers_existing"]
        + data["papers_duplicated_in_batch"]
    )

    store = DuckDBStore(tmp_path / "s.duckdb")
    try:
        rows = store.load().to_arrow().to_pylist()
        eqs = store.backend.load_equations()
    finally:
        store.close()
    assert {r[Col.SOURCE_ID] for r in rows} == {"W10", "W20", "W30"}
    assert all(r[Col.IS_SEED] for r in rows)
    assert all(r[Col.ABSTRACT] for r in rows)
    assert data["equation_id"] in {
        json.loads(r[Col.PROVENANCE])[0]["equation_id"] for r in rows
    }
    (eq,) = eqs
    assert eq["raw_query"] == "list:refs.txt" and eq["label"] == "semillas"


def test_run_seed_from_list_sin_resueltos_no_toca_el_store(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import run_seed_from_list

    refs = tmp_path / "refs.txt"
    refs.write_text("10.9999/no-existe\n", encoding="utf-8")
    data = run_seed_from_list(tmp_path / "s.duckdb", refs, transport=_fake().transport)
    assert data["seeded"] is False and data["papers_added"] == 0
    assert not (tmp_path / "s.duckdb").exists()


def test_min_confidence_mas_bajo_acepta_el_candidato(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import run_seed_from_list

    refs = tmp_path / "refs.txt"
    refs.write_text("Rosas, F.E. — *O-information*.\n", encoding="utf-8")
    fake = _FakeOpenAlex(
        [*_WORKS, _work("W40", "Sams-Ø-information", 1990)], title_hits=_TITLE_HITS
    )
    data = run_seed_from_list(
        tmp_path / "s.duckdb", refs, min_confidence=0.5, transport=fake.transport
    )
    assert [r["openalex_id"] for r in data["resolved"]] == ["W40"]


def test_cli_from_list_preview_offline_sin_workspace(tmp_path: Path) -> None:
    refs = tmp_path / "refs.txt"
    refs.write_text(_LIST, encoding="utf-8")
    res = CliRunner().invoke(
        b2g, ["seed", "--from-list", str(refs), "--preview", "--offline", "--json"]
    )
    assert res.exit_code == 0, res.output
    data = _envelope(res.stdout)["data"]
    assert data["resolved_online"] is False
    assert [e["kind"] for e in data["entries"]] == [
        "doi",
        "arxiv",
        "citation",
        "citation",
        "doi",
    ]


def test_cli_from_list_preview_resuelve_sin_escribir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refs = tmp_path / "refs.txt"
    refs.write_text(_LIST, encoding="utf-8")
    _patch_openalex(monkeypatch, _fake().transport)
    monkeypatch.chdir(tmp_path)
    res = CliRunner().invoke(
        b2g, ["seed", "--from-list", str(refs), "--preview", "--json"]
    )
    assert res.exit_code == 0, res.output
    env = _envelope(res.stdout)
    assert env["data"]["list"]["resolved"] == 3
    assert any("no se resolvieron" in w for w in env["warnings"])
    assert not list(tmp_path.glob("*.duckdb"))


@pytest.mark.parametrize(
    ("extra", "msg"),
    [
        (["--min-year", "2010"], "no aplica"),
        (["--max-results", "5"], "no aplica"),
        (["--resolve"], "--resolve solo"),
    ],
)
def test_cli_from_list_rechaza_flags_de_ecuacion(
    tmp_path: Path, extra: list[str], msg: str
) -> None:
    ws = _workspace(tmp_path)
    refs = tmp_path / "refs.txt"
    refs.write_text("10.1234/x\n", encoding="utf-8")
    res = CliRunner().invoke(
        b2g,
        ["--workspace", str(ws), "seed", "--from-list", str(refs), *extra, "--json"],
    )
    assert res.exit_code == 1
    assert msg in _envelope(res.stdout)["error"]["message"]


def test_cli_min_confidence_sin_from_list_falla() -> None:
    res = CliRunner().invoke(
        b2g, ["seed", "--equation", "x", "--min-confidence", "0.5", "--json"]
    )
    assert res.exit_code == 1


def test_cli_from_list_con_s2_exit_3(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    refs = tmp_path / "refs.txt"
    refs.write_text("10.1234/x\n", encoding="utf-8")
    res = CliRunner().invoke(
        b2g,
        [
            "--workspace",
            str(ws),
            "seed",
            "--from-list",
            str(refs),
            "--source",
            "s2",
            "--json",
        ],
    )
    assert res.exit_code == 3
    assert "seed_list" in _envelope(res.stdout)["error"]["message"]


def test_cli_from_list_y_equation_son_excluyentes(tmp_path: Path) -> None:
    refs = tmp_path / "refs.txt"
    refs.write_text("10.1234/x\n", encoding="utf-8")
    res = CliRunner().invoke(
        b2g, ["seed", "--from-list", str(refs), "--equation", "x", "--json"]
    )
    assert res.exit_code == 1
    assert "mutuamente excluyentes" in _envelope(res.stdout)["error"]["message"]


# ---------------------------------------------------------------------------
# seed --authors / --institution
# ---------------------------------------------------------------------------

_CANDIDATES = {
    "Matthieu de Castelbajac": [
        {
            "id": "https://openalex.org/A5064246153",
            "display_name": "Matthieu de Castelbajac",
            "orcid": "https://orcid.org/0000-0002-6463-450X",
            "works_count": 19,
            "cited_by_count": 40,
            "last_known_institutions": [{"display_name": "Universidad de los Andes"}],
        }
    ]
}


def _roster(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "roster.csv"
    p.write_text("persona,openalex_id,orcid\n" + body, encoding="utf-8")
    return p


def test_cli_authors_siembra_ids_y_deja_nombres_pendientes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _workspace(tmp_path)
    roster = _roster(
        tmp_path,
        "Adriana,A5054996294,\nJairo,,0000-0002-5822-6489\nMatthieu de Castelbajac,,\n",
    )
    fake = _FakeOpenAlex(
        _WORKS,
        authors=_CANDIDATES,
        orcids={"0000-0002-5822-6489": "A5043332489"},
    )
    _patch_openalex(monkeypatch, fake.transport)
    res = CliRunner().invoke(
        b2g,
        [
            "--workspace",
            str(ws),
            "seed",
            "--authors",
            str(roster),
            "--min-year",
            "2010",
            "--label",
            "cider",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    env = _envelope(res.stdout)
    data = env["data"]
    assert data["executed_query"].startswith(
        "authorships.author.id:A5054996294|A5043332489,from_publication_date:2010-01-01"
    )
    assert data["authors"]["by_orcid"] == 1
    (pending,) = data["authors"]["pending"]
    assert pending["name"] == "Matthieu de Castelbajac"
    assert pending["candidates"][0]["id"] == "A5064246153"
    assert pending["candidates"][0]["institutions"] == ["Universidad de los Andes"]
    assert any("sin id de OpenAlex no se sembraron" in w for w in env["warnings"])
    assert data["label"] == "cider" and data["papers_added"] == 3


def test_cli_authors_todo_pendiente_no_siembra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _workspace(tmp_path)
    roster = _roster(tmp_path, "Matthieu de Castelbajac,,\n")
    _patch_openalex(monkeypatch, _FakeOpenAlex([], authors=_CANDIDATES).transport)
    res = CliRunner().invoke(
        b2g, ["--workspace", str(ws), "seed", "--authors", str(roster), "--json"]
    )
    assert res.exit_code == 0, res.output
    data = _envelope(res.stdout)["data"]
    assert data["seeded"] is False
    assert data["authors"]["pending"][0]["candidates"]
    assert not (ws / "library.duckdb").exists() or "papers_added" not in data


def test_cli_authors_preview_offline_solo_ids(tmp_path: Path) -> None:
    roster = _roster(tmp_path, "Ana,A111111,\nBeto,,\n")
    res = CliRunner().invoke(
        b2g,
        [
            "seed",
            "--authors",
            str(roster),
            "--institution",
            "02mhbdp94",
            "--preview",
            "--offline",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    data = _envelope(res.stdout)["data"]
    assert data["executed_query"] == (
        "authorships.author.id:A111111,"
        "authorships.institutions.ror:https://ror.org/02mhbdp94"
    )
    assert data["authors"]["pending"][0]["candidates"] == []


def test_cli_institution_invalida_exit_1() -> None:
    res = CliRunner().invoke(
        b2g, ["seed", "--institution", "uniandes", "--preview", "--offline", "--json"]
    )
    assert res.exit_code == 1


def test_cli_institution_con_doaj_exit_3() -> None:
    res = CliRunner().invoke(
        b2g,
        [
            "seed",
            "--institution",
            "02mhbdp94",
            "--source",
            "doaj",
            "--preview",
            "--json",
        ],
    )
    assert res.exit_code == 3


# ---------------------------------------------------------------------------
# hydrate y seed --from-bib --resolve
# ---------------------------------------------------------------------------


def _persist_rows(db: Path, rows: list[dict[str, Any]]) -> None:
    from bib2graph.corpus import Corpus
    from bib2graph.schemas import CORPUS_SCHEMA
    from bib2graph.stores.duckdb import DuckDBStore

    base = {c: None for c in CORPUS_SCHEMA.names}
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


def _hydrate_fixture(db: Path) -> None:
    _persist_rows(
        db,
        [
            {Col.ID: "src:W10", Col.SOURCE_ID: "W10", Col.TITLE: "Mi título local"},
            {
                Col.ID: "doi:10.48550/arxiv.1004.2515",
                Col.DOI: "10.48550/arxiv.1004.2515",
                Col.TITLE: "NDMI",
                Col.ABSTRACT: "ya tenía abstract",
            },
            {Col.ID: "tt:sin-id", Col.TITLE: "Sin identificadores"},
            {Col.ID: "src:W99", Col.SOURCE_ID: "W99", Col.TITLE: "No está"},
        ],
    )


def test_run_hydrate_completa_lo_vacio_sin_pisar(tmp_path: Path) -> None:
    from bib2graph.cli.commands.hydrate import run_hydrate

    db = tmp_path / "s.duckdb"
    _hydrate_fixture(db)
    data = run_hydrate(db, missing="abstract,references", transport=_fake().transport)

    assert data["candidates"] == 4
    assert data["without_identifier"] == 1
    assert data["not_found"] == 1
    assert data["hydrated"] == 2
    assert data["source_id_filled"] == 1
    assert data["filled"] == {"abstract": 1, "references": 2}
    rows = _rows(db)
    w10 = rows["src:W10"]
    assert w10[Col.ABSTRACT] == "Un resumen"
    assert w10[Col.REFERENCES_ID] == ["W900", "W901"]
    assert w10[Col.TITLE] == "Mi título local"  # nunca se pisa lo presente
    assert w10[Col.AUTHORS_RAW] is None  # no se pidió 'authors'
    assert json.loads(w10[Col.PROVENANCE])[-1]["action"] == "hydrated"
    arxiv = rows["doi:10.48550/arxiv.1004.2515"]
    assert arxiv[Col.SOURCE_ID] == "W20"
    assert arxiv[Col.ABSTRACT] == "ya tenía abstract"


def test_run_hydrate_preview_no_usa_red(tmp_path: Path) -> None:
    from bib2graph.cli.commands.hydrate import run_hydrate

    db = tmp_path / "s.duckdb"
    _hydrate_fixture(db)

    def _boom(request: httpx.Request) -> httpx.Response:
        raise AssertionError("el preview no debe tocar la red")

    data = run_hydrate(db, preview=True, transport=httpx.MockTransport(_boom))
    assert data["dry_run"] is True and data["requested"] == 3
    assert data["missing_before"] == data["missing_after"]
    assert _rows(db)["src:W10"][Col.ABSTRACT] is None


def test_cli_hydrate_campo_invalido_y_s2(tmp_path: Path) -> None:
    ws = _workspace(tmp_path)
    runner = CliRunner()
    res = runner.invoke(
        b2g, ["--workspace", str(ws), "hydrate", "--missing", "foo", "--json"]
    )
    assert res.exit_code == 1
    assert "foo" in _envelope(res.stdout)["error"]["message"]
    res = runner.invoke(
        b2g, ["--workspace", str(ws), "hydrate", "--source", "s2", "--json"]
    )
    assert res.exit_code == 3


def test_cli_hydrate_envelope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _workspace(tmp_path)
    _hydrate_fixture(ws / "library.duckdb")
    _patch_openalex(monkeypatch, _fake().transport)
    res = CliRunner().invoke(
        b2g, ["--workspace", str(ws), "hydrate", "--missing", "abstract", "--json"]
    )
    assert res.exit_code == 0, res.output
    env = _envelope(res.stdout)
    assert env["command"] == "hydrate"
    assert env["data"]["filled"] == {"abstract": 1}
    assert env["data"]["missing_after"] == {"abstract": 2}
    assert len(env["warnings"]) == 2  # sin identificador + no encontrado


def test_from_bib_resolve_trae_el_registro_completo(tmp_path: Path) -> None:
    pytest.importorskip("bibtexparser")
    from bib2graph.cli.commands.seed import run_seed_from_bib

    bib = tmp_path / "refs.bib"
    bib.write_text(
        "@article{b2014,\n  title = {Quantifying Unique Information},\n"
        "  author = {Bertschinger, Nils},\n  year = {2014},\n"
        "  doi = {10.3390/e16042161}\n}\n",
        encoding="utf-8",
    )
    db = tmp_path / "s.duckdb"
    data = run_seed_from_bib(db, bib, resolve=True, transport=_fake().transport)
    assert data["resolve"]["resolved"] == 1
    assert data["hydrate"]["filled"]["abstract"] == 1
    assert data["hydrate"]["filled"]["references"] == 1
    (row,) = _rows(db).values()
    assert row[Col.SOURCE_ID] == "W10"
    assert row[Col.ABSTRACT] == "Un resumen"
    assert row[Col.REFERENCES_ID] == ["W900", "W901"]
