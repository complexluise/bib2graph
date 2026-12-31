"""ADR 0054 D1: ``normalize_doi`` es la única regla de DOI canónico."""

from __future__ import annotations

import pytest

from bib2graph.constants import normalize_doi

pytestmark = pytest.mark.unit

_VALIDOS = [
    "https://doi.org/10.1/X",
    "http://dx.doi.org/10.1/x",
    "https://www.doi.org/10.1/x",
    "doi:10.1/x",
    "DOI: 10.1/x",
    "  10.1/x  ",
    "doi:https://doi.org/10.1/x",
    "doi.org/10.1/x",
    "dx.doi.org/10.1/X",
]
_BASURA = ["n/a", "-", "10.1234", "", None, "doi:", "s/d", "https://doi.org/"]


@pytest.mark.parametrize("raw", _VALIDOS)
def test_variantes_validas_dan_canonico(raw: str) -> None:
    assert normalize_doi(raw) == "10.1/x"


@pytest.mark.parametrize("raw", _BASURA)
def test_basura_da_none(raw: str | None) -> None:
    assert normalize_doi(raw) is None


@pytest.mark.parametrize("raw", _VALIDOS + _BASURA)
def test_idempotente(raw: str | None) -> None:
    once = normalize_doi(raw)
    assert normalize_doi(once) == once


def test_no_decodifica_ni_recorta_puntuacion() -> None:
    assert normalize_doi("10.1/a%2Fb.") == "10.1/a%2fb."
