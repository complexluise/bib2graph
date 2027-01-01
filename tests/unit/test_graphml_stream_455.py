"""#455 — el GraphML por streaming es idéntico, byte a byte, a ``nx.write_graphml``.

``GraphMLExporter`` dejó de construir el árbol XML en memoria (86 s para 3 M
aristas).  Estos tests fijan que el archivo no cambia: mismo orden y tipos de
``<key>``, mismo escape, misma indentación, y fallback a networkx en los casos
no cubiertos.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import networkx as nx
import numpy as np
import pytest

from bib2graph.exporters.graphml import GraphMLExporter

pytestmark = pytest.mark.unit


def _reference(g: nx.Graph, results: dict[str, Any], out: Path, fields: Any) -> bytes:
    """El camino anterior: copia + limpieza de None + ``nx.write_graphml``."""
    export_g = g.copy()
    for name, value in results.items():
        if isinstance(value, dict):
            for node, val in value.items():
                if export_g.has_node(node):
                    export_g.nodes[node][name] = val
    for _, data in export_g.nodes(data=True):
        drop = [k for k, v in data.items() if v is None]
        if fields is not None:
            wanted = {*fields, "label"}
            drop += [k for k in data if k not in wanted and k not in drop]
        for k in drop:
            del data[k]
    for _, _, data in export_g.edges(data=True):
        for k in [k for k, v in data.items() if v is None]:
            del data[k]
    path = out / "ref.graphml"
    nx.write_graphml(export_g, str(path))
    return path.read_bytes()


def _rich_graph() -> nx.Graph:
    g = nx.Graph()
    g.add_node("doi:10.1/a&b", label='Título "con" <escape> & ñ', year=2020)
    g.add_node("src:2", label="Dos\nlíneas\tcon tab", year=None, is_seed=True)
    g.add_node("src:3")  # sin atributos
    g.add_node(4, label="id entero", degree_centrality=0.5)
    g.add_edge("doi:10.1/a&b", "src:2", weight=3)
    g.add_edge("src:2", 4, weight=1, note=None)
    g.add_edge("src:3", 4)  # arista sin atributos
    g.add_edge("doi:10.1/a&b", 4, weight=2.5)  # tipo mixto en weight
    return g


@pytest.mark.parametrize(
    ("results", "fields"),
    [
        ({}, None),
        ({"community": {"src:2": 1, 4: 0, "no-existe": 9}, "density": 0.3}, None),
        ({"community": {"src:2": 1}}, ["year", "community"]),
    ],
)
def test_streaming_identico_a_networkx(
    tmp_path: Path, results: dict[str, Any], fields: Any
) -> None:
    g = _rich_graph()
    expected = _reference(g, results, tmp_path, fields)
    GraphMLExporter().export(g, results, tmp_path, fields=fields)
    assert (tmp_path / "network.graphml").read_bytes() == expected


def test_grafo_vacio_identico(tmp_path: Path) -> None:
    g = nx.Graph()
    expected = _reference(g, {}, tmp_path, None)
    GraphMLExporter().export(g, {}, tmp_path)
    assert (tmp_path / "network.graphml").read_bytes() == expected


def test_red_de_acople_sintetica_identica(tmp_path: Path) -> None:
    g = nx.gnm_random_graph(300, 4000, seed=455)
    g = nx.relabel_nodes(g, {n: f"doi:10.9/{n}" for n in g})
    for i, (_, data) in enumerate(g.nodes(data=True)):
        data.update(label=f"Paper {i}", year=1990 + i % 30, degree_centrality=i / 300)
    for u, v, data in g.edges(data=True):
        data["weight"] = (len(u) + len(v)) % 7 + 1
    comm = {n: i % 5 for i, n in enumerate(g)}
    expected = _reference(g, {"community": comm}, tmp_path, None)
    GraphMLExporter().export(g, {"community": comm}, tmp_path)
    assert (tmp_path / "network.graphml").read_bytes() == expected
    back = nx.read_graphml(tmp_path / "network.graphml")
    assert back.number_of_edges() == g.number_of_edges()


def test_tipos_numpy_identicos(tmp_path: Path) -> None:
    g = nx.Graph()
    g.add_edge("a", "b", weight=np.int64(2))
    g.nodes["a"]["score"] = np.float64(0.25)
    expected = _reference(g, {}, tmp_path, None)
    GraphMLExporter().export(g, {}, tmp_path)
    assert (tmp_path / "network.graphml").read_bytes() == expected


def test_fallback_atributos_de_grafo(tmp_path: Path) -> None:
    g = _rich_graph()
    g.graph["name"] = "con atributos de grafo"
    GraphMLExporter().export(g, {}, tmp_path)
    back = nx.read_graphml(tmp_path / "network.graphml")
    assert back.graph.get("name") == "con atributos de grafo"
    assert g.graph == {"name": "con atributos de grafo"}  # no muta el original


def test_tipo_no_soportado_falla_como_networkx(tmp_path: Path) -> None:
    g = nx.Graph()
    g.add_node("a", raro=[1, 2])
    with pytest.raises(nx.NetworkXError):
        GraphMLExporter().export(g, {}, tmp_path)


def test_no_muta_el_grafo(tmp_path: Path) -> None:
    g = _rich_graph()
    before = (list(g.nodes(data=True)), list(g.edges(data=True)))
    GraphMLExporter().export(g, {"community": {"src:2": 1}}, tmp_path, fields=["x"])
    assert (list(g.nodes(data=True)), list(g.edges(data=True))) == before
