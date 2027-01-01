"""BibTeX: venue en el campo del ``@tipo`` y autores corporativos entre llaves.

Simulaciones pre-release 0.18: un capítulo salía ``@incollection`` con
``journal = {…}`` (debe ser ``booktitle``) y un autor institucional salía sin
llaves, así que BibTeX lo partía en nombre y apellido.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

from bib2graph.constants import Col
from bib2graph.exporters.bibtex import (
    BibtexExporter,
    _format_author,
    _is_corporate_author,
    _row_to_entry,
)
from bib2graph.schemas import CORPUS_SCHEMA


def _row(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict.fromkeys(CORPUS_SCHEMA.names)
    base.update(
        {
            Col.ID: "doi:10.1/x",
            Col.PROVIDER: "openalex",
            Col.TITLE: "Un título",
            Col.YEAR: 2021,
            Col.SOURCE: "Libro Colectivo de Ejemplo",
            Col.AUTHORS_RAW: ["Ana Ejemplo"],
        }
    )
    base.update(kw)
    return base


@pytest.mark.parametrize(
    ("work_type", "entry_type", "field"),
    [
        ("article", "article", "journal"),
        ("book-chapter", "incollection", "booktitle"),
        ("book", "book", "publisher"),
        ("dissertation", "phdthesis", "school"),
        ("report", "techreport", "institution"),
        ("preprint", "misc", "howpublished"),
        (None, "article", "journal"),
    ],
)
def test_venue_va_en_el_campo_del_tipo(
    work_type: str | None, entry_type: str, field: str
) -> None:
    entry = _row_to_entry(_row(work_type=work_type))
    assert entry["ENTRYTYPE"] == entry_type
    assert entry[field] == "Libro Colectivo de Ejemplo"
    if field != "journal":
        assert "journal" not in entry


@pytest.mark.parametrize(
    "name",
    [
        "Intergovernmental Panel on Climate Change (IPCC)",
        "World Health Organization",
        "Food and Agriculture Organization of the United Nations",
        "Ministerio de Ejemplo",
        "Comité Técnico 7",
    ],
)
def test_autor_corporativo_va_entre_llaves(name: str) -> None:
    assert _is_corporate_author(name)
    assert _format_author(name) == "{" + name + "}"


@pytest.mark.parametrize(
    "name", ["Ana Ejemplo", "Ana María Ejemplo Prueba", "Ejemplo, Ana", "Aristóteles"]
)
def test_persona_no_se_envuelve(name: str) -> None:
    assert _format_author(name) == name


@pytest.mark.parametrize(
    "name",
    [
        # Nombres ibéricos ficticios con partículas: 6+ palabras y siguen siendo
        # personas (verificación pre-release 0.18, V-1).
        "Ana María de los Ángeles Ejemplo de la Prueba",
        "Joana Maria dos Santos da Silva Exemplo",
        "José Luis del Ejemplo y Prueba Ficticio",
        "Maria Teresa e Exemplo de Souza Teste",
    ],
)
def test_nombre_iberico_largo_es_persona(name: str) -> None:
    assert len(name.split()) >= 6
    assert not _is_corporate_author(name)
    assert _format_author(name) == name


@pytest.mark.parametrize(
    "name",
    [
        "Asociación de Ejemplo para la Investigación de Prueba",
        "Centro de Estudios de Ejemplo",
        "Ejemplo & Prueba",
        "Grupo 3 de Trabajo",
        "Red Ficticia (REF)",
    ],
)
def test_corporativo_sigue_entre_llaves_sin_criterio_de_largo(name: str) -> None:
    assert _is_corporate_author(name)


def test_autor_ya_protegido_no_se_duplica() -> None:
    assert _format_author("{Grupo de Ejemplo}") == "{Grupo de Ejemplo}"


def test_bib_escrito_trae_booktitle_y_llaves_dobles(tmp_path: Path) -> None:
    pytest.importorskip("bibtexparser")
    table = pa.Table.from_pylist(
        [
            _row(
                work_type="book-chapter",
                **{
                    Col.AUTHORS_RAW: [
                        "Intergovernmental Panel on Climate Change (IPCC)",
                        "Ana Ejemplo",
                    ]
                },
            )
        ],
        schema=CORPUS_SCHEMA,
    )
    out = BibtexExporter().export(table, tmp_path / "corpus.bib")
    text = out.read_text(encoding="utf-8")
    assert "@incollection{" in text
    assert "booktitle = {Libro Colectivo de Ejemplo}" in text
    assert "journal" not in text
    assert (
        "author = {{Intergovernmental Panel on Climate Change (IPCC)} and Ana Ejemplo}"
        in text
    )

    import bibtexparser

    lib = bibtexparser.parse_string(text)
    assert not lib.failed_blocks
    assert len(lib.entries) == 1
