"""ADR 0055 D2: ``compute_equivalences`` (núcleo puro, tablas Arrow a mano)."""

from __future__ import annotations

import json
from typing import Any

import pyarrow as pa
import pytest

from bib2graph.equivalence import compute_equivalences, surname_key

pytestmark = pytest.mark.unit

T = "Café y complejidad"


def _r(
    id_: str,
    provider: str,
    *,
    title: str | None = T,
    year: int | None = 2019,
    authors: list[str] | None = None,
    status: str = "candidate",
    human: str | None = None,
) -> dict[str, Any]:
    prov = None
    if human:
        prov = json.dumps(
            [
                {
                    "action": human,
                    "decided_by": "t",
                    "decided_at": "2026-01-01T00:00:00+00:00",
                }
            ]
        )
    return {
        "id": id_,
        "provider": provider,
        "title": title,
        "year": year,
        "authors_raw": ["Edgar Morin"] if authors is None else authors,
        "curation_status": status,
        "provenance": prov,
    }


def _eq(rows: list[dict[str, Any]]) -> dict[str, str]:
    t = compute_equivalences(pa.Table.from_pylist(rows))
    return dict(
        zip(t.column("id").to_pylist(), t.column("class_id").to_pylist(), strict=True)
    )


def test_surname_key() -> None:
    assert surname_key("Morin, Edgar") == "morin"
    assert surname_key("Edgar Morin") == "morin"
    assert surname_key("Higuera-Cárdenas, Luis") == "cardenas"
    assert surname_key("Luis Higuera Cárdenas") == "cardenas"
    assert surname_key("") == ""
    assert surname_key(None) == ""


def test_une_src_entre_carriles() -> None:
    rows = [
        _r("src:W1", "openalex"),
        _r("src:D1", "doaj", title="Cafe y Complejidad", authors=["Morin, Edgar"]),
    ]
    assert _eq(rows) == {"src:D1": "src:D1", "src:W1": "src:D1"}


def test_une_doi_con_src() -> None:
    rows = [_r("doi:10.1/x", "openalex"), _r("src:D1", "doaj")]
    assert _eq(rows) == {"doi:10.1/x": "doi:10.1/x", "src:D1": "doi:10.1/x"}


@pytest.mark.parametrize(
    "variation",
    [
        {"year": 2020},
        {"year": None},
        {"authors": []},
        {"authors": ["Otro Autor"]},
    ],
)
def test_no_une(variation: dict[str, Any]) -> None:
    assert _eq([_r("src:W1", "openalex"), _r("src:D1", "doaj", **variation)]) == {}


def test_sin_autores_en_ambos_no_une() -> None:
    rows = [_r("src:W1", "openalex", authors=[]), _r("src:D1", "doaj", authors=[])]
    assert _eq(rows) == {}


def test_titulo_corto_no_une_aunque_sea_igual() -> None:
    rows = [
        _r("src:W1", "openalex", title="Editorial"),
        _r("src:D1", "doaj", title="Editorial"),
    ]
    assert _eq(rows) == {}


def test_ambiguo_dentro_del_carril() -> None:
    rows = [_r("src:D1", "doaj"), _r("src:D2", "doaj"), _r("src:W1", "openalex")]
    assert _eq(rows) == {}


def test_dos_doi_distintos() -> None:
    rows = [_r("doi:10.1/a", "openalex"), _r("doi:10.1/b", "s2"), _r("src:D1", "doaj")]
    assert _eq(rows) == {}


def test_mismo_carril() -> None:
    assert _eq([_r("src:W1", "openalex"), _r("tt:x", "openalex")]) == {}


def test_dos_ids_del_mismo_carril_en_la_clase_la_descarta() -> None:
    # doi:A está en openalex y doaj; src:D1 también en doaj -> doaj tiene 2 ids.
    rows = [
        _r("doi:A", "openalex"),
        _r("doi:A", "doaj", title="otro título distinto aquí"),
        _r("src:D1", "doaj"),
    ]
    assert _eq(rows) == {}


def test_conflicto_humano_descarta() -> None:
    rows = [
        _r("src:W1", "openalex", status="accepted", human="accepted"),
        _r("src:D1", "doaj", status="rejected", human="rejected"),
    ]
    assert _eq(rows) == {}


def test_accepted_humano_y_candidate_forma_clase() -> None:
    rows = [
        _r("src:W1", "openalex", status="accepted", human="accepted"),
        _r("src:D1", "doaj"),
    ]
    assert set(_eq(rows)) == {"src:W1", "src:D1"}


def test_misma_decision_humana_no_es_conflicto() -> None:
    rows = [
        _r("src:W1", "openalex", status="accepted", human="accepted"),
        _r("src:D1", "doaj", status="accepted", human="accepted"),
    ]
    assert len(_eq(rows)) == 2


def test_cierre_transitivo_tres_carriles_class_id_min() -> None:
    rows = [_r("src:Z", "openalex"), _r("src:M", "s2"), _r("src:A", "doaj")]
    assert _eq(rows) == {"src:A": "src:A", "src:M": "src:A", "src:Z": "src:A"}


def test_determinismo_y_orden_de_entrada() -> None:
    rows = [
        _r("src:Z", "openalex"),
        _r("src:M", "s2"),
        _r("src:A", "doaj"),
        _r("src:Q", "doaj", title="Otro título bien largo", year=2001),
    ]
    a = compute_equivalences(pa.Table.from_pylist(rows))
    b = compute_equivalences(pa.Table.from_pylist(list(reversed(rows))))
    assert a.equals(b)
    assert a.column("evidence").to_pylist() == ["title_year_author"] * 3


def test_sin_pares_devuelve_tabla_vacia() -> None:
    assert len(compute_equivalences(pa.Table.from_pylist([_r("a", "openalex")]))) == 0
