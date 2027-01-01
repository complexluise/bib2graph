"""bibtex — exportador del corpus a un archivo ``.bib`` (BibTeX).

Implementa ``BibtexExporter`` según ADR 0050 D4 (defaults congelados por el
PO, resolución 2026-07-25, punto 6):

- **entry-type** desde ``work_type`` (ADR 0072), con ``@article`` como
  default cuando no hay señal para inferir otro tipo.
- **citekey = el ``id`` interno del paper** (``doi:…``/``src:…``/``tt:…``,
  D1 de ADR 0013): estable y sin colisiones. El DOI va como campo, no como
  citekey.
- **campos mínimos universales:** ``title``, ``author``, ``year``, ``doi``,
  venue, ``url``. El venue va en el campo que pide el ``@tipo``
  (``journal`` en ``@article``, ``booktitle`` en ``@incollection``…; ver
  ``VENUE_FIELD``). Los autores corporativos van entre llaves dobles.
  ``keywords``/``abstract`` quedan fuera del MVP.
- **scope = el corpus tal como llega** (ya scopeado por el caller vía
  ``Corpus.scoped``): las entradas con metadata incompleta se emiten con los
  campos que haya, sin filtrar.

Import de ``bibtexparser`` PEREZOSO (mismo patrón que ``sources/bibtex.py``):
se hace dentro de ``export()`` para no acoplar el núcleo al extra
``[bibtex]``; error claro si falta.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pyarrow as pa

from bib2graph.constants import Col

#: ADR 0072: ``work_type`` -> ``@tipo`` BibTeX.  Sin ``work_type`` o con uno que
#: no está aquí, ``@article`` (default congelado de ADR 0050 D4).
WORK_TYPE_TO_BIBTEX: dict[str, str] = {
    "article": "article",
    "review": "article",
    "letter": "article",
    "editorial": "article",
    "book": "book",
    "book-chapter": "incollection",
    "dissertation": "phdthesis",
    "report": "techreport",
    "preprint": "misc",
    "dataset": "misc",
    "other": "misc",
}


#: Campo BibTeX donde va el venue (``source``) según el ``@tipo``: el de un
#: capítulo es el libro (``booktitle``), no una revista.  Tipos no listados →
#: ``journal``.
VENUE_FIELD: dict[str, str] = {
    "article": "journal",
    "incollection": "booktitle",
    "inproceedings": "booktitle",
    "book": "publisher",
    "phdthesis": "school",
    "techreport": "institution",
    "misc": "howpublished",
}

#: Palabras que delatan un autor corporativo (institución, comité, panel…).
_CORPORATE_WORDS: frozenset[str] = frozenset(
    {
        "agency",
        "agencia",
        "association",
        "asociación",
        "associação",
        "bank",
        "banco",
        "board",
        "centre",
        "center",
        "centro",
        "collaboration",
        "commission",
        "comisión",
        "comissão",
        "committee",
        "comité",
        "consortium",
        "consorcio",
        "council",
        "consejo",
        "department",
        "departamento",
        "foundation",
        "fundación",
        "fundação",
        "group",
        "grupo",
        "institute",
        "instituto",
        "institut",
        "ministry",
        "ministerio",
        "ministério",
        "network",
        "office",
        "organization",
        "organisation",
        "organización",
        "organização",
        "panel",
        "programme",
        "program",
        "programa",
        "secretariat",
        "secretaría",
        "society",
        "sociedad",
        "team",
        "union",
        "unión",
        "university",
        "universidad",
        "universidade",
        "working",
    }
)


def _is_corporate_author(name: str) -> bool:
    """``True`` si ``name`` parece un autor corporativo, no una persona.

    Heurística: paréntesis, ``&``, dígitos, una palabra institucional
    (``Panel``, ``Organization``, ``Instituto``…).  Un nombre con coma
    (``Apellido, Nombre``) se trata como persona.  El largo **no** es señal:
    los nombres personales ibéricos con varias partículas (``de los``,
    ``dos``, ``da``…) suelen pasar de seis palabras y deben seguir citándose
    con iniciales.
    """
    if "," in name:
        return False
    if any(ch in name for ch in "()&") or any(ch.isdigit() for ch in name):
        return True
    words = [w.strip(".-").lower() for w in name.split()]
    return any(w in _CORPORATE_WORDS for w in words)


def _format_author(name: str) -> str:
    """Nombre de autor para el campo ``author`` de BibTeX.

    Un autor corporativo va entre llaves (``{World Health Organization}``):
    así BibTeX no lo parte en nombre y apellido ni corta en un ``and`` interno.
    Si ya viene entre llaves, se deja como está.
    """
    stripped = name.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        return stripped
    if _is_corporate_author(stripped):
        return "{" + stripped + "}"
    return stripped


def _infer_entry_type(row: dict[str, Any]) -> str:
    """Infiere el ``ENTRYTYPE`` BibTeX de una fila del corpus.

    ADR 0072: sale de ``work_type`` (``WORK_TYPE_TO_BIBTEX``).  Sin
    ``work_type`` (store previo a v5 sin hidratar, fuente que no lo da) o con
    un tipo sin equivalente, el default congelado de ADR 0050 D4: ``article``.

    Args:
        row: Fila del corpus (dict, una entrada de ``table.to_pylist()``).

    Returns:
        El ``ENTRYTYPE`` (``"article"`` si no hay señal).
    """
    work_type = row.get(Col.WORK_TYPE)
    return WORK_TYPE_TO_BIBTEX.get(str(work_type or ""), "article")


def _balance_braces(value: str) -> str:
    """Quita las llaves sin pareja de ``value`` (#456 C-3, ADR 0075 D2).

    BibTeX delimita el valor con ``{...}`` y cuenta toda llave (también las
    escapadas con barra invertida): una ``}`` sin su ``{`` cierra el campo antes de
    tiempo y deja el ``.bib`` inválido (p. ej. el autor
    ``Ana [INST} Ejemplo``).  Las llaves balanceadas (``{DNA}``,
    protección de mayúsculas) se conservan; las huérfanas se eliminan.

    Args:
        value: Valor de un campo.

    Returns:
        El valor con todas sus llaves emparejadas.
    """
    if "{" not in value and "}" not in value:
        return value
    keep = [True] * len(value)
    opened: list[int] = []
    for i, ch in enumerate(value):
        if ch == "{":
            opened.append(i)
        elif ch == "}":
            if opened:
                opened.pop()
            else:
                keep[i] = False
    for i in opened:
        keep[i] = False
    return "".join(ch for ch, k in zip(value, keep, strict=True) if k)


def _row_to_entry(row: dict[str, Any]) -> dict[str, str]:
    """Mapea una fila del corpus canónico a una entrada bibtexparser.

    Campos mínimos universales (ADR 0050 D4 punto 6c): ``title``, ``author``,
    ``year``, ``doi``, ``journal`` (venue = ``source``), ``url`` (derivado
    del DOI si está presente). Entradas con metadata incompleta emiten solo
    los campos presentes (no se rellenan placeholders).

    Args:
        row: Fila del corpus (dict de ``table.to_pylist()``).

    Returns:
        Dict de campos bibtexparser (incluye ``ENTRYTYPE``/``ID``).
    """
    entry: dict[str, str] = {
        "ENTRYTYPE": _infer_entry_type(row),
        "ID": str(row[Col.ID]),
    }

    title = row.get(Col.TITLE)
    if title:
        entry["title"] = str(title)

    authors_raw = row.get(Col.AUTHORS_RAW)
    if authors_raw:
        entry["author"] = " and ".join(_format_author(str(a)) for a in authors_raw)

    year = row.get(Col.YEAR)
    if year is not None:
        entry["year"] = str(year)

    doi = row.get(Col.DOI)
    if doi:
        entry["doi"] = str(doi)
        entry["url"] = f"https://doi.org/{doi}"

    venue = row.get(Col.SOURCE)
    if venue:
        entry[VENUE_FIELD.get(entry["ENTRYTYPE"], "journal")] = str(venue)

    return entry


class BibtexExporter:
    """Exporta la tabla Arrow de un corpus (scopeado) a un archivo ``.bib``."""

    def export(self, table: pa.Table, out_path: str | Path) -> Path:
        """Escribe ``table`` a ``out_path`` como ``.bib`` parseable.

        Args:
            table: Tabla Arrow del corpus (típicamente
                ``corpus.scoped(scope).to_arrow()``).
            out_path: Ruta del archivo de salida (p. ej.
                ``<exports_dir>/corpus.bib``). El directorio padre se crea
                si no existe.

        Returns:
            La ``Path`` del archivo escrito.

        Raises:
            ImportError: Si ``bibtexparser`` no está instalado (extra
                ``[bibtex]``).
        """
        try:
            from bibtexparser.entrypoint import write_string
            from bibtexparser.library import Library
            from bibtexparser.model import Entry, Field
        except ImportError as exc:
            raise ImportError(
                "bibtexparser no está instalado. "
                'Instala el extra: pip install "bib2graph[bibtex]" '
                "o uv sync --extra bibtex"
            ) from exc

        # API 2.x (ADR 0060): Library de Entry en el orden del corpus (sin
        # reordenar), campos en el orden de ``_row_to_entry``.
        library = Library()
        for row in table.to_pylist():
            entry = _row_to_entry(row)
            entry_type = entry.pop("ENTRYTYPE")
            key = entry.pop("ID")
            fields = [
                Field(name, _balance_braces(value)) for name, value in entry.items()
            ]
            library.add(Entry(entry_type, key, fields))

        resolved = Path(out_path)
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved.write_text(write_string(library), encoding="utf-8")
        return resolved
