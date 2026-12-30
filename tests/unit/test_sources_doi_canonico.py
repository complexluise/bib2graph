"""ADR 0054 D1: toda fila que sale de una Source trae el DOI canónico."""

from __future__ import annotations

from typing import Any

import pytest

from bib2graph.constants import Col, normalize_doi
from bib2graph.corpus import _compute_id
from bib2graph.sources.bibtex import _entry_to_row
from bib2graph.sources.doaj import _article_to_row
from bib2graph.sources.openalex import _work_to_row
from bib2graph.sources.semanticscholar import _paper_to_row

pytestmark = pytest.mark.unit

_DIRTY = [
    "https://doi.org/10.1/X",
    "http://dx.doi.org/10.1/x",
    "doi:10.1/x",
    "DOI: 10.1/X",
    "  10.1/x ",
]
_KW: dict[str, Any] = {"equation_id": None, "fetched_at": "2026-01-01T00:00:00Z"}


def _openalex(d: str) -> dict[str, Any]:
    return _work_to_row(
        {"id": "https://openalex.org/W1", "doi": d, "title": "T"}, **_KW
    )


def _s2(d: str) -> dict[str, Any]:
    return _paper_to_row(
        {"paperId": "p1", "title": "T", "externalIds": {"DOI": d}}, **_KW
    )


def _doaj(d: str) -> dict[str, Any]:
    art = {
        "id": "a1",
        "bibjson": {"title": "T", "identifier": [{"type": "doi", "id": d}]},
    }
    return _article_to_row(art, **_KW)


def _bibtex(d: str) -> dict[str, Any]:
    entry = {"ID": "k", "ENTRYTYPE": "article", "title": "T", "doi": d}
    return _entry_to_row(entry, fetched_at=_KW["fetched_at"])


_FUENTES = [_openalex, _s2, _doaj, _bibtex]


@pytest.mark.parametrize("build", _FUENTES)
@pytest.mark.parametrize("dirty", _DIRTY)
def test_doi_sucio_sale_canonico(build: Any, dirty: str) -> None:
    row = build(dirty)
    assert row[Col.DOI] == "10.1/x"
    assert normalize_doi(row[Col.DOI]) == row[Col.DOI]


@pytest.mark.parametrize("dirty", _DIRTY)
def test_mismo_id_desde_las_cuatro_fuentes(dirty: str) -> None:
    ids = {_compute_id(b(dirty)[Col.DOI], None, "T", 2020) for b in _FUENTES}
    assert ids == {_compute_id("10.1/x", None, "T", 2020)}


@pytest.mark.parametrize("build", _FUENTES)
def test_doi_basura_sale_none(build: Any) -> None:
    assert build("n/a")[Col.DOI] is None
