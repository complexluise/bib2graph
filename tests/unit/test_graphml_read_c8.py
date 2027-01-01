"""C-8 — ``read_graphml`` devuelve el mismo grafo que ``nx.read_graphml``.

``export --format arrow`` relee ``network.graphml``; con redes densas el lector
de networkx dominaba el tiempo (MultiGraph intermedio + copia).  El lector
propio tiene que ser indistinguible: nodos, atributos, tipos, aristas, orden de
adyacencia (define el orden de ``network_edges`` en el Arrow) y ``graph``.  Lo
que no cubre delega en networkx.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import networkx as nx
import pytest

from bib2graph.exporters.graphml import GraphMLExporter, read_graphml

pytestmark = pytest.mark.unit


def _same(a: Any, b: Any) -> None:
    assert type(a) is type(b)
    assert a.graph == b.graph
    assert list(a.nodes(data=True)) == list(b.nodes(data=True))
    for n in a:
        assert list(a.adj[n].items()) == list(b.adj[n].items())
    for n, d in a.nodes(data=True):
        for k, v in d.items():
            assert type(b.nodes[n][k]) is type(v)
    for u, v, d in a.edges(data=True):
        for k, val in d.items():
            assert type(b.edges[u, v][k]) is type(val)


def _rich_graph() -> nx.Graph:
    g = nx.Graph()
    g.add_node("doi:10.1/a&b", label='Título "con" <escape> & ñ', year=2020)
    g.add_node("src:2", label="Dos\nlíneas\tcon tab", is_seed=True, score=0.5)
    g.add_node("src:3")  # sin atributos
    g.add_node("vacío", label="")
    g.add_edge("doi:10.1/a&b", "src:2", weight=3)
    g.add_edge("src:2", "src:3", weight=1)
    g.add_edge("src:3", "vacío")  # arista sin atributos
    g.add_edge("doi:10.1/a&b", "vacío", weight=2.5)  # tipo mixto en weight
    g.add_edge("src:3", "src:3", weight=1)  # lazo
    return g


def test_grafo_rico_igual_a_networkx(tmp_path: Path) -> None:
    GraphMLExporter().export(_rich_graph(), {"community": {"src:2": 1}}, tmp_path)
    path = tmp_path / "network.graphml"
    _same(nx.read_graphml(path), read_graphml(path))


def test_grafo_vacio_igual_a_networkx(tmp_path: Path) -> None:
    GraphMLExporter().export(nx.Graph(), {}, tmp_path)
    path = tmp_path / "network.graphml"
    _same(nx.read_graphml(path), read_graphml(path))


def test_orden_de_adyacencia_igual_con_aristas_desordenadas(tmp_path: Path) -> None:
    """El orden de vecinos replica el de networkx aunque el archivo no lo siga."""
    rng = random.Random(8)
    nodes = [f"W{i}" for i in range(120)]
    pairs = [(u, v) for i, u in enumerate(nodes) for v in nodes[i + 1 :]]
    pairs = rng.sample(pairs, 2500)
    g = nx.Graph()
    g.add_nodes_from(nodes)
    for u, v in pairs:
        g.add_edge(v, u, weight=rng.randint(1, 9))
    comm = {n: i % 4 for i, n in enumerate(nodes)}
    GraphMLExporter().export(g, {"community": comm}, tmp_path)
    path = tmp_path / "network.graphml"
    _same(nx.read_graphml(path), read_graphml(path))


def test_nodo_implicito_por_arista(tmp_path: Path) -> None:
    path = tmp_path / "n.graphml"
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">\n'
        '  <key id="d0" for="edge" attr.name="weight" attr.type="long" />\n'
        '  <graph edgedefault="undirected">\n'
        '    <node id="a" />\n'
        '    <edge source="a" target="b"><data key="d0">2</data></edge>\n'
        "  </graph>\n</graphml>\n",
        encoding="utf-8",
    )
    _same(nx.read_graphml(path), read_graphml(path))


@pytest.mark.parametrize(
    "body",
    [
        # aristas paralelas → networkx devuelve MultiGraph
        '<graph edgedefault="undirected"><node id="a"/><node id="b"/>'
        '<edge source="a" target="b"/><edge source="b" target="a"/></graph>',
        # grafo dirigido
        '<graph edgedefault="directed"><node id="a"/><node id="b"/>'
        '<edge source="a" target="b"/><edge source="b" target="a"/></graph>',
        # id de arista (networkx lo guarda como atributo "id")
        '<graph edgedefault="undirected"><node id="a"/><node id="b"/>'
        '<edge id="e0" source="a" target="b"/></graph>',
    ],
)
def test_fallback_a_networkx(tmp_path: Path, body: str) -> None:
    path = tmp_path / "f.graphml"
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<graphml xmlns="http://graphml.graphdrawing.org/xmlns">{body}</graphml>',
        encoding="utf-8",
    )
    expected = nx.read_graphml(path)
    got = read_graphml(path)
    assert type(got) is type(expected)
    assert sorted(got.edges(data=True)) == sorted(expected.edges(data=True))


def test_clave_con_default_delegada(tmp_path: Path) -> None:
    path = tmp_path / "d.graphml"
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">\n'
        '  <key id="d0" for="node" attr.name="color" attr.type="string">'
        "<default>azul</default></key>\n"
        '  <graph edgedefault="undirected"><node id="a"/></graph>\n</graphml>\n',
        encoding="utf-8",
    )
    _same(nx.read_graphml(path), read_graphml(path))
