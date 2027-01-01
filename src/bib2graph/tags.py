"""tags — Etiquetas (capas) de curación: núcleo puro (ADR 0069, #440).

Una **etiqueta** es una marca libre del investigador sobre un paper
(``nucleo``, ``contraste``, ``metodo``…), ortogonal a la decisión
``accepted``/``rejected``: un paper puede tener varias o ninguna.  Viven en la
tabla lateral ``paper_tags`` del store (no en ``CORPUS_SCHEMA``: no entran en el
``corpus_hash``), indexadas por ``id`` de paper — son del paper, no del carril.

Este módulo es puro (sin DuckDB, sin reloj, sin I/O): normaliza, parsea la
celda ``tags`` del CSV de curación y recorta un ``Corpus`` a un conjunto de ids.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bib2graph.corpus import Corpus

#: Separador de etiquetas en la celda ``tags`` del CSV de curación.
TAGS_SEPARATOR = "|"


def normalize_tag(raw: str) -> str:
    """Normaliza una etiqueta: recorta espacios y pasa a minúsculas.

    Args:
        raw: Etiqueta tal como la escribió el usuario.

    Returns:
        La etiqueta normalizada (``" Núcleo "`` → ``"núcleo"``).

    Raises:
        ValueError: Si queda vacía o contiene el separador ``|`` o un salto de
            línea (rompería la celda del CSV).
    """
    tag = str(raw).strip().lower()
    if not tag:
        raise ValueError("La etiqueta no puede ser vacía.")
    if TAGS_SEPARATOR in tag or "\n" in tag or "\r" in tag:
        raise ValueError(
            f"La etiqueta {raw!r} no puede contener '{TAGS_SEPARATOR}' ni saltos "
            "de línea."
        )
    return tag


def normalize_tags(raw: Iterable[str]) -> list[str]:
    """Normaliza, deduplica y ordena una colección de etiquetas."""
    return sorted({normalize_tag(t) for t in raw})


def parse_tags_cell(cell: str | None) -> list[str]:
    """Parsea la celda ``tags`` del CSV (``"nucleo | contraste"``).

    Celda vacía o ``None`` → ``[]``.  Los fragmentos vacíos se ignoran.
    """
    if not cell:
        return []
    return normalize_tags(p for p in str(cell).split(TAGS_SEPARATOR) if p.strip())


def format_tags_cell(tags: Iterable[str]) -> str:
    """Serializa etiquetas para la celda ``tags`` del CSV (orden estable)."""
    return f" {TAGS_SEPARATOR} ".join(sorted(tags))


def restrict_to_ids(corpus: Corpus, ids: Iterable[str]) -> Corpus:
    """Devuelve un ``Corpus`` nuevo con solo las filas cuyo ``id`` está en ``ids``.

    Vista pura (no muta ``corpus``), mismo patrón que ``Corpus.scoped``.
    """
    import pyarrow as pa
    import pyarrow.compute as pc

    from bib2graph.backends import InMemoryBackend
    from bib2graph.constants import Col
    from bib2graph.corpus import Corpus as _Corpus

    table = corpus.to_arrow()
    mask = pc.is_in(
        table.column(Col.ID), value_set=pa.array(sorted(set(ids)), type=pa.string())
    )
    return _Corpus(InMemoryBackend(table.filter(mask)), corpus.manifest)
