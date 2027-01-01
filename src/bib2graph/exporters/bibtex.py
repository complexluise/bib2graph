"""bibtex — exportador del corpus a un archivo ``.bib`` (BibTeX).

Implementa ``BibtexExporter`` según ADR 0050 D4 (defaults congelados por el
PO, resolución 2026-07-25, punto 6):

- **entry-type** desde ``work_type`` (ADR 0072), con ``@article`` como
  default cuando no hay señal para inferir otro tipo.
- **citekey = el ``id`` interno del paper** (``doi:…``/``src:…``/``tt:…``,
  D1 de ADR 0013): estable y sin colisiones. El DOI va como campo, no como
  citekey.
- **campos mínimos universales:** ``title``, ``author``, ``year``, ``doi``,
  ``journal`` (venue), ``url``. ``keywords``/``abstract`` quedan fuera del
  MVP.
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
#: no está acá, ``@article`` (default congelado de ADR 0050 D4).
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
        entry["author"] = " and ".join(str(a) for a in authors_raw)

    year = row.get(Col.YEAR)
    if year is not None:
        entry["year"] = str(year)

    doi = row.get(Col.DOI)
    if doi:
        entry["doi"] = str(doi)
        entry["url"] = f"https://doi.org/{doi}"

    venue = row.get(Col.SOURCE)
    if venue:
        entry["journal"] = str(venue)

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
                'Instalá el extra: pip install "bib2graph[bibtex]" '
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
