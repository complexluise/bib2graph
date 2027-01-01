"""#455 — ``read top`` y ``build`` en redes densas (ADR 0074).

- ``network_metrics``: ``avg_clustering`` exacto bajo el presupuesto Σ grado²;
  aproximado (muestreo con semilla fija) por encima, declarado en
  ``avg_clustering_method``/``avg_clustering_trials``.
- El proyector de acople/co-citación (producto disperso) es idéntico al
  algoritmo anterior (dict de tuplas): aristas, pesos y orden de inserción.
- ``read top`` no calcula métricas de red y proyecta la red central una sola
  vez aunque pida ``--by-community``.
"""

from __future__ import annotations

import random
from collections import defaultdict
from itertools import combinations
from pathlib import Path
from typing import Any

import networkx as nx
import pyarrow as pa
import pytest

from bib2graph.constants import NetworkKind
from bib2graph.networks import analyzer
from bib2graph.networks.analyzer import (
    APPROX_CLUSTERING_TRIALS,
    clustering_work,
    network_metrics,
)
from bib2graph.networks.projectors import (
    _build_shared_refs_graph,
    collect_item_to_papers,
)
from bib2graph.schemas import CORPUS_SCHEMA

# ---------------------------------------------------------------------------
# network_metrics
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_clustering_exacto_bajo_el_presupuesto() -> None:
    g = nx.karate_club_graph()
    m = network_metrics(g)
    assert m["avg_clustering_method"] == "exact"
    assert "avg_clustering_trials" not in m
    assert m["avg_clustering"] == pytest.approx(nx.average_clustering(g))


@pytest.mark.unit
def test_clustering_aproximado_sobre_el_presupuesto_declarado_y_cercano() -> None:
    g = nx.fast_gnp_random_graph(1500, 0.05, seed=455)
    exact = nx.average_clustering(g)
    m = network_metrics(g, exact_clustering_max_work=clustering_work(g) - 1)
    assert m["avg_clustering_method"] == "approx"
    assert m["avg_clustering_trials"] == APPROX_CLUSTERING_TRIALS
    # Error estándar ≤ 0,0023 con 50 000 muestras: 4 errores estándar de margen.
    assert m["avg_clustering"] == pytest.approx(exact, abs=0.01)
    # Densidad y componentes siguen exactos.
    assert m["density"] == pytest.approx(nx.density(g))
    assert m["num_components"] == nx.number_connected_components(g)


@pytest.mark.unit
def test_clustering_aproximado_es_determinista() -> None:
    g = nx.fast_gnp_random_graph(800, 0.05, seed=1)
    a = network_metrics(g, exact_clustering_max_work=0)
    b = network_metrics(g.copy(), exact_clustering_max_work=0)
    assert a == b


@pytest.mark.unit
def test_clustering_grafo_vacio() -> None:
    m = network_metrics(nx.Graph(), exact_clustering_max_work=0)
    assert m["avg_clustering"] == 0.0
    assert m["avg_clustering_method"] == "exact"


@pytest.mark.unit
def test_clustering_work_es_suma_de_grados_al_cuadrado() -> None:
    g = nx.star_graph(3)  # centro grado 3, hojas grado 1
    assert clustering_work(g) == 9 + 1 + 1 + 1


# ---------------------------------------------------------------------------
# Proyector: idéntico al algoritmo anterior
# ---------------------------------------------------------------------------


def _viejo(
    rows: list[dict[str, object]], id_col: str, list_col: str, *, min_weight: int
) -> nx.Graph:
    """Algoritmo previo a #455 (dict de tuplas), como oráculo."""
    item_to_papers = collect_item_to_papers(rows, id_col, list_col)
    pair_count: dict[tuple[str, str], int] = defaultdict(int)
    for papers in item_to_papers.values():
        for a, b in combinations(sorted(set(papers)), 2):
            pair_count[(a, b)] += 1
    g: nx.Graph = nx.Graph()
    for (a, b), w in sorted(pair_count.items()):
        if w >= min_weight:
            g.add_edge(a, b, weight=w)
    return g


def _rows_aleatorias(seed: int) -> list[dict[str, object]]:
    rnd = random.Random(seed)
    rows: list[dict[str, object]] = []
    for i in range(120):
        refs: list[str | None] = [
            f"R{rnd.randrange(60)}" for _ in range(rnd.randrange(8))
        ]
        if i % 17 == 0:
            refs += [refs[0] if refs else "R1", None]  # ref repetida y None
        rows.append({"id": f"W{rnd.randrange(10_000)}", "references_id": refs or None})
    rows.append({"id": None, "references_id": ["R1", "R2"]})  # id None → ""
    rows.append(dict(rows[0]))  # paper duplicado
    return rows


@pytest.mark.unit
@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("min_weight", [1, 2, 3])
def test_proyector_disperso_identico_al_anterior(seed: int, min_weight: int) -> None:
    rows = _rows_aleatorias(seed)
    old = _viejo(rows, "id", "references_id", min_weight=min_weight)
    new = _build_shared_refs_graph(rows, "id", "references_id", min_weight=min_weight)
    assert list(new.nodes) == list(old.nodes)
    assert list(new.edges(data=True)) == list(old.edges(data=True))
    assert all(list(new.adj[n]) == list(old.adj[n]) for n in old)
    assert all(type(w) is int for _, _, w in new.edges(data="weight"))


@pytest.mark.unit
def test_proyector_sin_items_compartidos_da_grafo_vacio() -> None:
    rows: list[dict[str, object]] = [
        {"id": "A", "references_id": ["R1"]},
        {"id": "B", "references_id": ["R2"]},
        {"id": "C", "references_id": None},
    ]
    g = _build_shared_refs_graph(rows, "id", "references_id", min_weight=1)
    assert g.number_of_nodes() == 0


# ---------------------------------------------------------------------------
# read top: sin métricas, una sola proyección
# ---------------------------------------------------------------------------


def _row(i: int, refs: list[str]) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(CORPUS_SCHEMA.names)
    row.update(
        id=f"P{i}",
        title=f"Paper {i}",
        year=2020,
        provider="openalex",
        is_seed=True,
        curation_status="candidate",
        references_id=refs,
    )
    return row


def _workspace(tmp_path: Path) -> Any:
    from bib2graph.corpus import Corpus
    from bib2graph.stores.duckdb import DuckDBStore
    from bib2graph.workspace import Workspace

    ws = Workspace.init(tmp_path / "ws", "ws")
    rows = [_row(i, [f"R{i % 3}", "RX", f"R{i % 5 + 10}"]) for i in range(12)]
    table = pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)
    DuckDBStore(ws.library_path).persist(Corpus.from_arrow(table))
    return ws


@pytest.mark.integration
def test_read_top_no_calcula_metricas_ni_proyecta_dos_veces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bib2graph.networks import facade, projectors
    from bib2graph.service.reads import get_top

    ws = _workspace(tmp_path)

    def _boom(*_a: Any, **_k: Any) -> dict[str, object]:
        raise AssertionError("read top no debe calcular network_metrics")

    monkeypatch.setattr(facade, "network_metrics", _boom)
    monkeypatch.setattr(analyzer, "network_metrics", _boom)

    calls: list[int] = []
    original = projectors.BibliographicCouplingProjector.project

    def _count(self: Any, *a: Any, **k: Any) -> Any:
        calls.append(1)
        return original(self, *a, **k)

    monkeypatch.setattr(projectors.BibliographicCouplingProjector, "project", _count)

    result = get_top(ws, n=3, by_community=True, k=2)
    assert len(result["central"]) == 3
    assert result["partition"]["source"] == "recomputed"
    assert result["by_community"]
    assert len(calls) == 1


@pytest.mark.integration
def test_get_network_declara_el_metodo_de_clustering(tmp_path: Path) -> None:
    from bib2graph.service.reads import get_network

    ws = _workspace(tmp_path)
    metrics = get_network(ws, NetworkKind.BIBLIOGRAPHIC_COUPLING)["metrics"]
    assert metrics["avg_clustering_method"] == "exact"
    assert "avg_clustering_trials" not in metrics
    assert metrics["n_edges"] > 0


# ---------------------------------------------------------------------------
# read top --by-community con build al día: no relee el GraphML
# ---------------------------------------------------------------------------


def _built_workspace(tmp_path: Path) -> Any:
    from bib2graph.cli.commands.build import run_build

    ws = _workspace(tmp_path)
    run_build(ws.library_path, out_dir=ws.networks_dir)
    return ws


@pytest.mark.integration
def test_by_community_con_build_al_dia_no_relee_graphml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bib2graph.service import export_network
    from bib2graph.service.reads import get_top

    ws = _built_workspace(tmp_path)
    # Camino de referencia: la partición se lee del GraphML del build.
    import bib2graph.service.reads as reads

    monkeypatch.setattr(reads, "_matches_build", lambda *_a: False)
    desde_disco = get_top(ws, by_community=True, k=3)
    monkeypatch.undo()

    def _boom(*_a: Any, **_k: Any) -> None:
        raise AssertionError("no debe releer network.graphml")

    monkeypatch.setattr(export_network, "load_artifact_from_disk", _boom)
    rapido = get_top(ws, by_community=True, k=3)
    assert desde_disco["partition"]["source"] == "build"
    assert rapido["partition"] == desde_disco["partition"]
    assert rapido["singletons"] == desde_disco["singletons"]
    strip = [
        {**b, "top": [{**n, "intra_community_pagerank": 0} for n in b["top"]]}
        for b in rapido["by_community"]
    ]
    strip_ref = [
        {**b, "top": [{**n, "intra_community_pagerank": 0} for n in b["top"]]}
        for b in desde_disco["by_community"]
    ]
    assert strip == strip_ref
    for a, b in zip(rapido["by_community"], desde_disco["by_community"], strict=True):
        for x, y in zip(a["top"], b["top"], strict=True):
            assert x["intra_community_pagerank"] == pytest.approx(
                y["intra_community_pagerank"], abs=1e-12
            )


@pytest.mark.integration
def test_by_community_build_con_otros_conteos_lee_graphml(tmp_path: Path) -> None:
    import json

    import bib2graph.service.reads as reads

    ws = _built_workspace(tmp_path)
    live = reads._live_artifact(ws, "bibliographic_coupling", None, "active")
    assert reads._matches_build(ws, "bibliographic_coupling", live)

    metrics_path = ws.networks_dir / "bibliographic_coupling" / "metrics.json"
    raw = json.loads(metrics_path.read_text(encoding="utf-8"))
    raw["edges"] += 1  # como si el build hubiera usado otro --min-weight
    metrics_path.write_text(json.dumps(raw), encoding="utf-8")
    assert not reads._matches_build(ws, "bibliographic_coupling", live)

    data = reads.get_top(ws, by_community=True, k=3)
    assert data["partition"]["source"] == "build"  # vino del GraphML


@pytest.mark.integration
def test_matches_build_sin_clusters_csv_es_false(tmp_path: Path) -> None:
    import bib2graph.service.reads as reads

    ws = _built_workspace(tmp_path)
    (ws.networks_dir / "bibliographic_coupling" / "clusters.csv").unlink()
    live = reads._live_artifact(ws, "bibliographic_coupling", None, "active")
    assert not reads._matches_build(ws, "bibliographic_coupling", live)
