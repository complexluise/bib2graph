"""Tests del agrupado de versiones del mismo trabajo (#441, ADR 0070).

``group_work_versions`` es la función pura del núcleo: recibe registros
(dicts con las columnas del corpus) y devuelve grupos de versiones del mismo
trabajo con su canónico.  Casos reales del uso (inventario local, G4-6 / G2-8):

- preprint SSRN/NBER vs artículo publicado (año ±1, título casi igual);
- arXiv v1/v2 (dos preprints del mismo trabajo);
- título en español y en inglés del mismo autor y año (límite documentado:
  NO se agrupa, no hay traducción determinista);
- falsos positivos: títulos genéricos de autores distintos, partes I/II,
  años alejados, dos DOIs publicados distintos.
"""

from __future__ import annotations

import random
from typing import Any

import pytest

from bib2graph.preprocessors.dedup import (
    VersionGroup,
    group_work_versions,
    is_preprint,
)

pytestmark = pytest.mark.unit


def _rec(
    id: str,
    title: str,
    year: int | None,
    author: str | None,
    *,
    doi: str | None = None,
    abstract: str | None = None,
    source: str | None = None,
    status: str = "candidate",
) -> dict[str, Any]:
    return {
        "id": id,
        "title": title,
        "year": year,
        "authors_raw": [author] if author else None,
        "doi": doi,
        "abstract": abstract,
        "source": source,
        "curation_status": status,
    }


# --- preprint vs publicado --------------------------------------------------


def test_ssrn_preprint_y_articulo_publicado_se_agrupan_y_gana_el_publicado() -> None:
    recs = [
        _rec(
            "doi:10.2139/ssrn.3456789",
            "Minimum Wages and Employment: Evidence from Colombia",
            2019,
            "Arango, Carlos",
            doi="10.2139/ssrn.3456789",
            source="SSRN Electronic Journal",
        ),
        _rec(
            "doi:10.1016/j.labeco.2020.101234",
            "Minimum wages and employment: evidence from Colombia",
            2020,
            "Carlos Arango",
            doi="10.1016/j.labeco.2020.101234",
            abstract="We study...",
            source="Labour Economics",
        ),
    ]
    groups = group_work_versions(recs)
    assert groups == [
        VersionGroup(
            canonical="doi:10.1016/j.labeco.2020.101234",
            duplicates=("doi:10.2139/ssrn.3456789",),
        )
    ]


def test_nber_working_paper_vs_revista_con_leve_diferencia_de_titulo() -> None:
    recs = [
        _rec(
            "doi:10.3386/w25434",
            "The Effect of Minimum Wages on Low-Wage Jobs",
            2019,
            "Cengiz, Doruk",
            doi="10.3386/w25434",
            abstract="NBER abstract",
            source="National Bureau of Economic Research",
        ),
        _rec(
            "doi:10.1093/qje/qjz014",
            "The Effect of Minimum Wages on Low-Wage Jobs*",
            2019,
            "Doruk Cengiz",
            doi="10.1093/qje/qjz014",
            source="The Quarterly Journal of Economics",
        ),
    ]
    groups = group_work_versions(recs)
    # Gana el publicado aunque el preprint tenga abstract.
    assert [g.canonical for g in groups] == ["doi:10.1093/qje/qjz014"]
    assert groups[0].duplicates == ("doi:10.3386/w25434",)


def test_sin_doi_prefiere_el_que_tiene_abstract() -> None:
    recs = [
        _rec("tt:a", "Complexity thinking in education research", 2015, "Davis, B."),
        _rec(
            "tt:b",
            "Complexity Thinking in Education Research",
            2015,
            "Brent Davis",
            abstract="x",
        ),
    ]
    groups = group_work_versions(recs)
    assert groups == [VersionGroup(canonical="tt:b", duplicates=("tt:a",))]


# --- arXiv v1/v2 ------------------------------------------------------------


def test_arxiv_v1_v2_se_agrupan_y_gana_la_version_mas_reciente() -> None:
    recs = [
        _rec(
            "src:arxiv-1",
            "Sociotechnical systems of scientific knowledge production",
            2021,
            "Pérez, Ana",
            source="arXiv (Cornell University)",
        ),
        _rec(
            "src:arxiv-2",
            "Sociotechnical systems of scientific knowledge production",
            2022,
            "Ana Pérez",
            source="arXiv (Cornell University)",
        ),
    ]
    groups = group_work_versions(recs)
    assert groups == [
        VersionGroup(canonical="src:arxiv-2", duplicates=("src:arxiv-1",))
    ]


# --- límite documentado: traducción ----------------------------------------


def test_titulo_es_en_mismo_autor_y_anio_no_se_agrupa() -> None:
    recs = [
        _rec(
            "tt:es",
            "Territorios de diferencia: lugar, movimientos, vida, redes",
            2008,
            "Escobar, Arturo",
        ),
        _rec(
            "tt:en",
            "Territories of difference: place, movements, life, networks",
            2008,
            "Arturo Escobar",
        ),
    ]
    assert group_work_versions(recs) == []


# --- falsos positivos -------------------------------------------------------


def test_titulo_generico_de_autores_distintos_no_se_agrupa() -> None:
    recs = [
        _rec("tt:1", "Minimum wages and employment", 1992, "Card, David"),
        _rec("tt:2", "Minimum wages and employment", 1992, "Neumark, David"),
    ]
    assert group_work_versions(recs) == []


def test_titulo_corto_no_es_elegible() -> None:
    recs = [
        _rec("tt:1", "Editorial", 2020, "Smith, J."),
        _rec("tt:2", "Editorial", 2020, "Smith, J."),
    ]
    assert group_work_versions(recs) == []


def test_partes_i_y_ii_del_mismo_autor_no_se_agrupan() -> None:
    recs = [
        _rec("tt:1", "Complex systems in education part I", 2010, "Morin, Edgar"),
        _rec("tt:2", "Complex systems in education part II", 2010, "Morin, Edgar"),
    ]
    assert group_work_versions(recs) == []


def test_anios_fuera_de_la_ventana_no_se_agrupan() -> None:
    recs = [
        _rec("tt:1", "On the method of complex thought", 1990, "Morin, Edgar"),
        _rec("tt:2", "On the method of complex thought", 1995, "Morin, Edgar"),
    ]
    assert group_work_versions(recs) == []
    assert len(group_work_versions(recs, year_window=5)) == 1


def test_dos_dois_publicados_distintos_no_se_agrupan() -> None:
    recs = [
        _rec(
            "doi:10.1/a",
            "A theory of sociotechnical transitions",
            2012,
            "Geels, Frank",
            doi="10.1/a",
        ),
        _rec(
            "doi:10.2/b",
            "A theory of sociotechnical transitions",
            2012,
            "Geels, Frank",
            doi="10.2/b",
        ),
    ]
    assert group_work_versions(recs) == []


def test_sin_anio_o_sin_autor_no_es_elegible() -> None:
    recs = [
        _rec("tt:1", "Development as freedom revisited today", None, "Sen, Amartya"),
        _rec("tt:2", "Development as freedom revisited today", 1999, "Sen, Amartya"),
        _rec("tt:3", "Development as freedom revisited today", 1999, None),
    ]
    assert group_work_versions(recs) == []


def test_umbral_configurable() -> None:
    recs = [
        _rec("tt:1", "Complexity and education: vital simultaneities", 2008, "Davis"),
        _rec(
            "tt:2", "Complexity and education: vital simultaneities now", 2008, "Davis"
        ),
    ]
    assert len(group_work_versions(recs, threshold=0.9)) == 1
    assert group_work_versions(recs, threshold=0.99) == []


def test_umbral_invalido() -> None:
    with pytest.raises(ValueError):
        group_work_versions([], threshold=1.5)
    with pytest.raises(ValueError):
        group_work_versions([], year_window=-1)


# --- transitividad y determinismo -------------------------------------------


def test_tres_versiones_forman_un_grupo() -> None:
    recs = [
        _rec(
            "doi:10.2139/ssrn.1",
            "Learning ecologies in higher education",
            2018,
            "Barron, B.",
            doi="10.2139/ssrn.1",
        ),
        _rec("src:w2", "Learning ecologies in higher education", 2019, "Barron, B."),
        _rec(
            "doi:10.5/pub",
            "Learning ecologies in higher education.",
            2019,
            "Brigid Barron",
            doi="10.5/pub",
        ),
    ]
    groups = group_work_versions(recs)
    assert groups == [
        VersionGroup(
            canonical="doi:10.5/pub", duplicates=("doi:10.2139/ssrn.1", "src:w2")
        )
    ]
    assert groups[0].members == ("doi:10.2139/ssrn.1", "doi:10.5/pub", "src:w2")


def test_determinista_ante_el_orden_de_entrada() -> None:
    recs = [
        _rec("tt:a", "Complexity thinking in education research", 2015, "Davis, B."),
        _rec("tt:b", "Complexity thinking in education research", 2016, "Davis, B."),
        _rec("tt:c", "Minimum wage effects on informal employment", 2019, "Arango"),
        _rec("tt:d", "Minimum wage effects on informal employment", 2019, "Arango"),
    ]
    expected = group_work_versions(recs)
    assert len(expected) == 2
    for seed in range(5):
        shuffled = recs[:]
        random.Random(seed).shuffle(shuffled)
        assert group_work_versions(shuffled) == expected


def test_empate_total_gana_el_id_menor() -> None:
    recs = [
        _rec("tt:b", "Complexity thinking in education research", 2015, "Davis"),
        _rec("tt:a", "Complexity thinking in education research", 2015, "Davis"),
    ]
    assert group_work_versions(recs)[0].canonical == "tt:a"


# --- is_preprint ------------------------------------------------------------


@pytest.mark.parametrize(
    ("doi", "source", "expected"),
    [
        ("10.2139/ssrn.123", None, True),
        ("10.3386/w123", None, True),
        ("10.48550/arxiv.2101.00001", None, True),
        (None, "arXiv (Cornell University)", True),
        (None, "RePEc: Research Papers in Economics", True),
        (None, "Research Square", True),
        (None, "IZA Discussion Paper", True),
        ("10.1016/j.x", "Labour Economics", False),
        (None, None, False),
    ],
)
def test_is_preprint(doi: str | None, source: str | None, expected: bool) -> None:
    assert is_preprint({"doi": doi, "source": source}) is expected
