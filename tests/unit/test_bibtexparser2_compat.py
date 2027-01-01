"""Issue #402 / ADR 0060 — paridad de comportamiento con bibtexparser 2.

La migración de bibtexparser 1.x a 2.x debe conservar lo que hacía la carga
con ``BibTexParser(common_strings=True)`` + ``convert_to_unicode``:

1. LaTeX → Unicode en título/autores.
2. ``@string`` resueltos.
3. Nombres de campo en mayúscula se normalizan (``Title`` → ``title``).
4. Citekeys duplicados: ambas entradas se conservan (1.x las dejaba).
5. Bloques con sintaxis rota se omiten sin abortar la carga.
6. Round-trip: lo que escribe ``BibtexExporter`` lo relee ``BibtexSource``.

Sin red.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

pytest.importorskip("bibtexparser")

pytestmark = pytest.mark.unit


def _load(tmp_path: Path, content: str) -> list[dict[str, Any]]:
    from bib2graph.sources.bibtex import BibtexSource

    bib = tmp_path / "in.bib"
    bib.write_text(content, encoding="utf-8")
    rows: list[dict[str, Any]] = BibtexSource().load(str(bib)).to_arrow().to_pylist()
    return rows


def test_latex_se_decodifica_a_unicode(tmp_path: Path) -> None:
    rows = _load(
        tmp_path,
        "@article{k1, title={Caf{\\'e} y {\\\"o}kolog{\\'\\i}a}, "
        'author={M{\\"u}ller, J{\\"o}rg and Doe, A.}, year={2020}}\n',
    )
    assert rows[0]["title"] == "Café y ökología"
    assert rows[0]["authors_raw"] == ["Müller, Jörg", "Doe, A."]


def test_string_macros_se_resuelven(tmp_path: Path) -> None:
    rows = _load(
        tmp_path,
        '@string{ee = "Ecological Economics"}\n'
        "@article{k1, title={T}, journal=ee, publisher=ee, year=2021}\n",
    )
    assert rows[0]["source"] == "Ecological Economics"
    assert rows[0]["year"] == 2021


def test_campos_en_mayuscula_se_normalizan(tmp_path: Path) -> None:
    rows = _load(
        tmp_path,
        "@ARTICLE{k1, TITLE={Upper Case}, Year={2019}, DOI={https://doi.org/10.1/ABC}}\n",
    )
    assert rows[0]["title"] == "Upper Case"
    assert rows[0]["year"] == 2019
    assert rows[0]["doi"] == "10.1/abc"


def test_citekey_duplicado_conserva_ambas_entradas(tmp_path: Path) -> None:
    rows = _load(
        tmp_path,
        "@article{dup, title={Primera}, year={2019}}\n@article{dup, title={Segunda}, year={2020}}\n",
    )
    assert [r["title"] for r in rows] == ["Primera", "Segunda"]


def test_bloque_roto_no_aborta_la_carga(tmp_path: Path) -> None:
    rows = _load(
        tmp_path,
        "@article{ok, title={Sana}, year={2019}}\n@article{roto, title={sin cerrar\n",
    )
    assert [r["title"] for r in rows] == ["Sana"]


def test_round_trip_export_a_seed(tmp_path: Path) -> None:
    from bib2graph.exporters.bibtex import BibtexExporter

    original = _load(
        tmp_path,
        "@article{k1, title={Caf{\\'e} metabolism}, author={Smith, John and Doe, Jane}, "
        "journal={J A}, year={2019}, doi={10.1/P1}}\n",
    )
    out = BibtexExporter().export(pa.Table.from_pylist(original), tmp_path / "out.bib")
    reread = _load(tmp_path, out.read_text(encoding="utf-8"))
    for col in ("title", "authors_raw", "year", "doi", "source"):
        assert reread[0][col] == original[0][col]
