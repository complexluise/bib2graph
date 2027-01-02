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


# ---------------------------------------------------------------------------
# Lectura (C-8): simétrica al escritor de streaming
# ---------------------------------------------------------------------------

_NS = f"{{{GraphML.NS_GRAPHML}}}"
_TAG_KEY = f"{_NS}key"
_TAG_GRAPH = f"{_NS}graph"
_TAG_NODE = f"{_NS}node"
_TAG_EDGE = f"{_NS}edge"
_TAG_DATA = f"{_NS}data"


def _read_graphml_fast(path: Path) -> _Graph:
    """Lee el GraphML que escribe ``GraphMLExporter`` sin el rodeo de networkx.

    ``nx.read_graphml`` arma un ``MultiGraph``, busca cada ``<data>`` con
    ``findall`` y al final copia todo a un ``Graph``: con millones de aristas
    eso domina ``export --format arrow`` (C-8).  Aquí se recorre el árbol una
    vez y se carga directo el ``Graph``/``DiGraph``.  El resultado es el mismo
    grafo que ``nx.read_graphml`` (nodos, aristas, atributos, tipos, orden de
    adyacencia y ``graph``).

    Raises:
        _UnsupportedType: El archivo usa algo fuera del caso cubierto (claves
            con ``<default>``, yFiles, ids o ``directed`` por arista, aristas
            paralelas, subgrafos, hiperaristas, puertos, varios grafos, nodos
            declarados después de aristas); el llamador delega en networkx.
    """
    from xml.etree.ElementTree import parse

    from networkx.readwrite.graphml import GraphMLReader

    python_type: dict[str, Any] = dict(GraphMLReader().python_type)
    python_type.pop("yfiles", None)
    convert_bool: dict[Any, bool] = dict(GraphML.convert_bool)

    root = parse(str(path)).getroot()
    keys: dict[str | None, tuple[str, Any]] = {}
    graphs = []
    for child in root:
        if child.tag == _TAG_KEY:
            name = child.get("attr.name")
            attr_type = child.get("attr.type")
            if (
                name is None
                or attr_type not in python_type
                or child.get("yfiles.type") is not None
                or len(child)
            ):
                raise _UnsupportedType
            keys[child.get("id")] = (name, python_type[attr_type])
        elif child.tag == _TAG_GRAPH:
            graphs.append(child)
        else:
            raise _UnsupportedType
    if len(graphs) != 1:
        raise _UnsupportedType
    graph_el = graphs[0]
    if graph_el.get("edgedefault") == "directed":
        raise _UnsupportedType  # las redes de build son no dirigidas
    graph_data: dict[str, Any] = {}

    def decode(d: Any, data: dict[str, Any]) -> None:
        if len(d):
            raise _UnsupportedType  # <data> con subelementos (yFiles)
        try:
            name, conv = keys[d.get("key")]
        except KeyError:
            raise _UnsupportedType from None
        text = d.text
        if text is None:
            data[name] = ""
        elif conv is bool:
            data[name] = convert_bool[text.lower()]
        else:
            data[name] = conv(text)

    def data_of(el: Any) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for d in el:
            if d.tag != _TAG_DATA:
                raise _UnsupportedType
            decode(d, data)
        return data

    # Pasada 1: nodos y aristas en el orden del archivo (lo que networkx mete
    # en su MultiGraph intermedio).
    node_data: dict[str, dict[str, Any]] = {}
    file_adj: dict[str, dict[str, dict[str, Any]]] = {}
    seen_edge = False
    for el in graph_el:
        tag = el.tag
        if tag == _TAG_EDGE:
            seen_edge = True
            if el.get("id") is not None or el.get("directed") is not None:
                raise _UnsupportedType
            u = el.get("source")
            v = el.get("target")
            if u is None or v is None:
                raise _UnsupportedType
            for n in (u, v):
                if n not in node_data:
                    node_data[n] = {}
                    file_adj[n] = {}
            if v in file_adj[u]:
                raise _UnsupportedType  # aristas paralelas → MultiGraph
            data = data_of(el) if len(el) else {}
            file_adj[u][v] = data
            file_adj[v][u] = data
        elif tag == _TAG_NODE:
            node_id = el.get("id")
            if (
                seen_edge
                or node_id is None
                or node_id in node_data
                or el.get("yfiles.foldertype") is not None
            ):
                raise _UnsupportedType
            node_data[node_id] = data_of(el) if len(el) else {}
            file_adj[node_id] = {}
        elif tag == _TAG_DATA:
            decode(el, graph_data)
        else:
            raise _UnsupportedType

    # Pasada 2: networkx termina con ``nx.Graph(multigrafo)``, que re-inserta
    # cada arista la primera vez que la ve recorriendo nodo por nodo: el orden
    # de vecinos resultante no es el del archivo.  Se replica ese orden y se
    # cargan las estructuras del ``Graph`` sin pasar por ``add_edge``
    # (equivalencia cubierta por tests contra ``nx.read_graphml``).
    g: _Graph = nx.Graph()
    g.graph.update({"node_default": {}, "edge_default": {}, **graph_data})
    g_node: dict[Any, Any] = g._node  # type: ignore[attr-defined]
    g_adj: dict[Any, Any] = g._adj  # type: ignore[attr-defined]
    for n, nd in node_data.items():
        g_node[n] = nd
        g_adj[n] = {}
    for u, nbrs in file_adj.items():
        adj_u = g_adj[u]
        for v, data in nbrs.items():
            if v not in adj_u:
                adj_u[v] = data
                g_adj[v][u] = data
    return g


def read_graphml(path: str | Path) -> _Graph:
    """Lee un ``network.graphml``: el mismo grafo que ``nx.read_graphml``, más rápido.

    Cubre el formato que escribe ``GraphMLExporter`` (grafo simple, claves
    tipadas sin ``<default>``); cualquier otro caso delega en
    ``nx.read_graphml``, que conserva su comportamiento y sus errores.

    Args:
        path: Archivo GraphML.

    Returns:
        Grafo NetworkX.
    """
    try:
        return _read_graphml_fast(Path(path))
    except _UnsupportedType:
        return nx.read_graphml(str(path))
