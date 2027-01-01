"""graphml — exportador de redes al formato GraphML (Gephi / VOSviewer / Cytoscape).

Implementa ``GraphMLExporter`` según API.md §9 y la decisión D5.

#455: la escritura va por streaming (``_write_graphml_stream``) y produce el
**mismo archivo, byte a byte,** que ``nx.write_graphml``.  El escritor de
networkx arma el árbol XML completo en memoria (86 s y varios GB para 3 M
aristas); el de streaming escribe línea a línea sin copiar el grafo.  Los casos
que no cubre (multigrafos, atributos de grafo, tipos que GraphML no admite)
vuelven a ``nx.write_graphml``, que conserva su comportamiento y sus errores.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.etree.ElementTree import (  # type: ignore[attr-defined]
    _escape_attrib,
    _escape_cdata,
)

import networkx as nx
from networkx.readwrite.graphml import GraphML, GraphMLWriter

if TYPE_CHECKING:
    # nx.Graph es genérico solo en los stubs de types-networkx, no en runtime.
    _Graph = nx.Graph[Any, Any, Any]
else:
    _Graph = nx.Graph


class _UnsupportedType(Exception):
    """Un valor de atributo no tiene tipo GraphML: se delega en networkx."""


def _clean(data: dict[Any, Any], wanted: set[str] | None) -> dict[Any, Any]:
    """Atributos sin ``None`` (y, si ``wanted``, solo esas claves)."""
    if wanted is None:
        if None not in data.values():
            return data
        return {k: v for k, v in data.items() if v is not None}
    return {k: v for k, v in data.items() if v is not None and k in wanted}


def _write_graphml_stream(
    g: _Graph,
    nodes: list[tuple[Any, dict[Any, Any]]],
    path: Path,
) -> bool:
    """Escribe ``g`` en GraphML por streaming, idéntico a ``nx.write_graphml``.

    Replica el formato de ``networkx.readwrite.graphml.GraphMLWriter`` con
    ``prettyprint=True``: ids de ``<key>`` en orden de primera aparición
    (nodos, después aristas), ``<key>`` en orden inverso de creación, el
    mismo escape de ``xml.etree`` y la misma indentación.

    Args:
        g: Grafo (simple, no multigrafo, sin atributos de grafo).
        nodes: ``(nodo, atributos)`` ya limpios, en el orden de ``g``.
        path: Archivo de salida.

    Returns:
        ``False`` si el grafo cae fuera del caso cubierto (el llamador usa
        ``nx.write_graphml``); ``True`` si lo escribió.
    """
    if g.is_multigraph() or g.graph:
        return False
    xml_type: dict[Any, str] = GraphMLWriter().xml_type
    keys: dict[tuple[str, str, str], str] = {}

    def key_id(name: Any, value: Any, scope: str) -> str:
        try:
            attr_type = xml_type[type(value)]
        except KeyError:
            raise _UnsupportedType from None
        kk = (str(name), attr_type, scope)
        kid = keys.get(kk)
        if kid is None:
            kid = keys[kk] = f"d{len(keys)}"
        return kid

    def edges() -> Iterable[tuple[Any, Any, dict[Any, Any]]]:
        for u, v, data in g.edges(data=True):
            yield u, v, _clean(data, None)

    # Pasada 1: tabla de keys (el escritor de networkx la emite antes del grafo).
    try:
        for _, data in nodes:
            for k, v in data.items():
                key_id(k, v, "node")
        last_sig: tuple[tuple[Any, type], ...] | None = None
        for _, _, data in edges():
            sig = tuple((k, type(v)) for k, v in data.items())
            if sig == last_sig:
                continue  # misma firma que la arista anterior: keys ya creadas
            last_sig = sig
            for k, v in data.items():
                key_id(k, v, "edge")
    except _UnsupportedType:
        return False

    ids = {node: _escape_attrib(str(node)) for node, _ in nodes}

    def data_lines(data: dict[Any, Any], scope: str) -> str:
        return "".join(
            f'      <data key="{key_id(k, v, scope)}">{_escape_cdata(str(v))}</data>\n'
            for k, v in data.items()
        )

    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("<?xml version='1.0' encoding='utf-8'?>\n")
        fh.write(
            f'<graphml xmlns="{_escape_attrib(GraphML.NS_GRAPHML)}" '
            f'xmlns:xsi="{_escape_attrib(GraphML.NS_XSI)}" '
            f'xsi:schemaLocation="{_escape_attrib(GraphML.SCHEMALOCATION)}">\n'
        )
        for (name, attr_type, scope), kid in reversed(list(keys.items())):
            fh.write(
                f'  <key id="{kid}" for="{scope}" '
                f'attr.name="{_escape_attrib(name)}" '
                f'attr.type="{attr_type}" />\n'
            )
        edgedefault = "directed" if g.is_directed() else "undirected"
        if not nodes:
            fh.write(f'  <graph edgedefault="{edgedefault}" />\n</graphml>\n')
            return True
        fh.write(f'  <graph edgedefault="{edgedefault}">\n')
        for node, data in nodes:
            if data:
                fh.write(
                    f'    <node id="{ids[node]}">\n'
                    f"{data_lines(data, 'node')}    </node>\n"
                )
            else:
                fh.write(f'    <node id="{ids[node]}" />\n')
        for u, v, data in edges():
            if data:
                fh.write(
                    f'    <edge source="{ids[u]}" target="{ids[v]}">\n'
                    f"{data_lines(data, 'edge')}    </edge>\n"
                )
            else:
                fh.write(f'    <edge source="{ids[u]}" target="{ids[v]}" />\n')
        fh.write("  </graph>\n</graphml>\n")
    return True


class GraphMLExporter:
    """Exporta un grafo NetworkX a GraphML con atributos de nodo y métricas.

    Según la decisión D5, los atributos de nodo ya presentes en el grafo y las
    métricas del dict ``results`` se escriben como node attributes.  Gephi los
    lee como columnas.  El archivo es el mismo que escribiría
    ``nx.write_graphml`` (ver docstring del módulo, #455).
    """

    def export(
        self,
        g: _Graph,
        results: dict[str, object],
        out_dir: str | Path,
        *,
        fields: Sequence[str] | None = None,
    ) -> None:
        """Exporta el grafo a ``<out_dir>/network.graphml``.

        Fusiona los valores del dict ``results`` como atributos de nodo. Si
        ``results`` contiene un dict anidado (p. ej. ``{"degree": {nodo: val}}``),
        cada valor se asigna al nodo correspondiente.  No muta ``g``.

        Args:
            g: Grafo NetworkX a exportar.
            results: Dict de métricas/análisis. Los valores pueden ser dicts
                ``{nodo: valor}`` (p. ej. salida de ``centrality``).
            out_dir: Directorio de salida. Se crea si no existe.
            fields: Si se pasa (ADR 0065, ``--fields``), solo quedan esos
                atributos de nodo, más ``label`` (Gephi lo usa de etiqueta).
        """
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        target = out_path / "network.graphml"

        per_node = {
            name: value for name, value in results.items() if isinstance(value, dict)
        }
        wanted = {*fields, "label"} if fields is not None else None

        # nx.write_graphml lanza NetworkXError si algún atributo de nodo o
        # arista es None (Gephi tampoco los admite). Omitimos las claves None
        # en vez de convertirlas a "" para no contaminar tipos en Gephi.
        nodes: list[tuple[Any, dict[Any, Any]]] = []
        for node, data in g.nodes(data=True):
            merged = dict(data)
            for name, values in per_node.items():
                if node in values:
                    merged[name] = values[node]
            nodes.append((node, _clean(merged, wanted)))

        if _write_graphml_stream(g, nodes, target):
            return

        # Fallback: copia + escritor de networkx (casos no cubiertos).
        export_g: _Graph = g.copy()
        for node, data in nodes:
            export_g.nodes[node].clear()
            export_g.nodes[node].update(data)
        for _, _, data in export_g.edges(data=True):
            for k in [k for k, v in data.items() if v is None]:
                del data[k]
        nx.write_graphml(export_g, str(target))
