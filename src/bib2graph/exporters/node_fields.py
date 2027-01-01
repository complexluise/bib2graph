"""node_fields — metadatos por nodo para los exports de red (ADR 0065, #436).

Los exports de red (``graphml``/``csv``) releen el ``network.graphml`` de
``b2g build``: ahí cada nodo-paper trae los atributos de ``decorate`` (label
truncado, año, autores, keywords, venue, doi, url, comunidad…). Lo que el uso
real pidió y faltaba (inventario 03, G2-5/G3-17/G4-10) se completa **al
exportar**, desde la tabla del corpus:

  - ``title``: título completo (el ``label`` va truncado a 60 caracteres).
  - ``n_references``: nº de referencias del paper (``len(references_id)``).
  - ``work_type``, ``cited_by_count`` (citas globales del proveedor) y
    ``cited_by_in_corpus`` (``len(cited_by_id)``): se releen del corpus al
    exportar (ADR 0072), así un ``hydrate`` posterior al build se ve sin
    reconstruir la red y un GraphML de una versión anterior (donde
    ``cited_by_count`` era ``len(cited_by_id)``) no filtra la semántica vieja.
  - ``tags``: etiquetas de curación del paper (``"nucleo | contraste"``,
    ADR 0077), si la tabla trae la columna ``tags``.
  - ``abstract``: **opt-in** (``--fields``): pesado, fuera del default.
  - ``intra_community_pagerank``: PageRank dentro del subgrafo de la
    comunidad del nodo (la misma métrica del Arrow, ADR 0052 D3).

``--fields`` elige y ordena las columnas de ``nodos.csv`` (y filtra los
atributos del GraphML). ``NODE_FIELDS`` es el catálogo cerrado.

Funciones puras sobre el grafo (mutan la copia que les pasa el exportador);
sin I/O ni DuckDB.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import networkx as nx
import pyarrow as pa

from bib2graph.constants import Col
from bib2graph.tags import TAGS_COLUMN, format_tags_cell

if TYPE_CHECKING:
    _Graph = nx.Graph[Any, Any, Any]
else:
    _Graph = nx.Graph

#: Catálogo cerrado de campos por nodo que ``b2g export --fields`` acepta.
#: ``id`` no figura: siempre es la primera columna de ``nodos.csv``.
NODE_FIELDS: tuple[str, ...] = (
    "label",
    "title",
    "year",
    "authors",
    "keywords",
    "abstract",
    "n_references",
    "work_type",
    "cited_by_count",
    "cited_by_in_corpus",
    "venue",
    "doi",
    "url",
    "is_seed",
    "curation_status",
    "tags",
    "community",
    "degree_centrality",
    "intra_community_pagerank",
)

#: Campos que solo salen si se piden con ``--fields`` (pesados).
OPT_IN_FIELDS: frozenset[str] = frozenset({"abstract"})

# Caracteres de control que XML 1.0 no admite (rompen el GraphML al releerlo).
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def parse_fields(spec: str) -> list[str]:
    """Parsea ``--fields a,b,c`` contra el catálogo ``NODE_FIELDS``.

    Acepta espacios alrededor de las comas; ignora duplicados conservando el
    primer orden; ``id`` se acepta y se descarta (siempre va primero).

    Raises:
        ValueError: Si la lista queda vacía o trae un campo desconocido.
    """
    fields: list[str] = []
    for raw in spec.split(","):
        name = raw.strip()
        if not name or name == "id" or name in fields:
            continue
        fields.append(name)
    unknown = [f for f in fields if f not in NODE_FIELDS]
    if unknown:
        raise ValueError(
            f"campo(s) desconocido(s) en --fields: {', '.join(unknown)}. "
            f"Válidos: id, {', '.join(NODE_FIELDS)}."
        )
    if not fields:
        raise ValueError(f"--fields vacío. Válidos: id, {', '.join(NODE_FIELDS)}.")
    return fields


def _clean(text: str) -> str:
    return _XML_INVALID.sub("", text)


def enrich_paper_nodes(
    g: _Graph, table: pa.Table, *, include_abstract: bool = False
) -> int:
    """Agrega ``title``, ``n_references``, ADR 0072, ``tags`` y (opt-in) ``abstract``.

    Cruza por ``Col.ID`` (el id de nodo de las redes de paper). Los nodos sin
    fila en la tabla quedan como estaban. Valores vacíos = atributo ausente
    (mismo criterio que ``decorate``).

    Args:
        g: Grafo de una red de paper (se muta in-place).
        table: Tabla Arrow del corpus (carril de la red).
        include_abstract: Si ``True``, agrega ``abstract``.

    Returns:
        Nº de nodos del grafo que matchearon una fila del corpus.
    """
    ids = table.column(Col.ID).to_pylist()
    titles = table.column(Col.TITLE).to_pylist()
    refs = table.column(Col.REFERENCES_ID).to_pylist()
    work_types = table.column(Col.WORK_TYPE).to_pylist()
    counts = table.column(Col.CITED_BY_COUNT).to_pylist()
    citers = table.column(Col.CITED_BY_ID).to_pylist()
    abstracts = (
        table.column(Col.ABSTRACT).to_pylist()
        if include_abstract
        else [None] * len(ids)
    )
    tags = (
        table.column(TAGS_COLUMN).to_pylist()
        if TAGS_COLUMN in table.schema.names
        else None
    )
    tags_of = (
        {str(pid): t for pid, t in zip(ids, tags, strict=True)}
        if tags is not None
        else {}
    )
    index = {
        str(pid): (title, ref, abstract, wtype, count, cit)
        for pid, title, ref, abstract, wtype, count, cit in zip(
            ids, titles, refs, abstracts, work_types, counts, citers, strict=True
        )
        if pid is not None
    }
    matched = 0
    for node in g.nodes():
        info = index.get(str(node))
        if info is None:
            continue
        matched += 1
        title, ref, abstract, wtype, count, cit = info
        attrs = g.nodes[node]
        if title:
            attrs["title"] = _clean(str(title))
        attrs["n_references"] = len(ref) if isinstance(ref, list) else 0
        # ADR 0072: el corpus manda sobre lo que traiga el GraphML del build.
        for attr, value in (
            ("work_type", _clean(str(wtype)) if wtype else None),
            ("cited_by_count", int(count) if count is not None else None),
            ("cited_by_in_corpus", len(cit) if isinstance(cit, list) and cit else None),
        ):
            if value is None:
                attrs.pop(attr, None)
            else:
                attrs[attr] = value
        if tags is not None:
            # ADR 0077: la tabla manda; sin etiquetas = atributo ausente.
            paper_tags = tags_of.get(str(node)) or []
            if paper_tags:
                attrs[TAGS_COLUMN] = _clean(format_tags_cell(paper_tags))
            else:
                attrs.pop(TAGS_COLUMN, None)
        if include_abstract and abstract:
            attrs["abstract"] = _clean(str(abstract))
    return matched


def add_intra_community_pagerank(g: _Graph) -> None:
    """Escribe ``intra_community_pagerank`` en los nodos con atributo ``community``.

    Reusa ``networks.intra_community_pagerank`` (ADR 0052 D3) sobre la
    partición que ya trae el GraphML del build. Sin comunidades, no hace nada.
    """
    from bib2graph.networks.intra_community_pagerank import intra_community_pagerank

    communities: dict[Any, int] = {}
    for node, data in g.nodes(data=True):
        comm = data.get("community")
        if comm is None:
            continue
        try:
            communities[node] = int(comm)
        except (TypeError, ValueError):
            continue
    if not communities:
        return
    for node, pr in intra_community_pagerank(g, communities).items():
        g.nodes[node]["intra_community_pagerank"] = float(pr)
