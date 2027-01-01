"""tags — Etiquetas (capas) de curación: núcleo puro (ADR 0069, #440).

Una **etiqueta** es una marca libre del investigador sobre un paper
(``nucleo``, ``contraste``, ``metodo``…), ortogonal a la decisión
``accepted``/``rejected``: un paper puede tener varias o ninguna.  Viven en la
tabla lateral ``paper_tags`` del store (no en ``CORPUS_SCHEMA``: no entran en el
``corpus_hash``), indexadas por ``id`` de paper — son del paper, no del carril.

Este módulo es puro (sin DuckDB, sin reloj, sin I/O): normaliza, parsea la
celda ``tags`` del CSV de curación, recorta un ``Corpus`` a un conjunto de ids y
agrega la columna ``tags`` a las tablas que se exportan (ADR 0077).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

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


#: Nombre de la columna/atributo de etiquetas en los exports (ADR 0077).
TAGS_COLUMN = "tags"


def with_tags_column(table: Any, tags_by_id: Mapping[str, list[str]]) -> Any:
    """Agrega la columna ``tags`` (``list<string>``) a una tabla del corpus.

    Los exports (Arrow, y los metadatos por nodo de GraphML/CSV) llevan las
    etiquetas de curación de cada paper (ADR 0077): lista ordenada, vacía si
    el paper no tiene.  Si la tabla ya trae ``tags``, se reemplaza.  La
    metadata del schema se conserva.

    Args:
        table: Tabla Arrow con columna ``id``.
        tags_by_id: ``{id: [tag, …]}`` (``backend.load_tags()``).

    Returns:
        Tabla nueva con ``tags`` al final.
    """
    import pyarrow as pa

    from bib2graph.constants import Col

    values = [
        sorted(tags_by_id.get(str(pid), [])) for pid in table.column(Col.ID).to_pylist()
    ]
    if TAGS_COLUMN in table.schema.names:
        table = table.drop_columns([TAGS_COLUMN])
    metadata = table.schema.metadata
    field = pa.field(TAGS_COLUMN, pa.list_(pa.string()))
    out = table.append_column(field, pa.array(values, type=field.type))
    return out.replace_schema_metadata(metadata) if metadata else out
