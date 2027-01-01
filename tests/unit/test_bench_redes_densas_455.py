"""#455 — benchmark de una red de acople densa sintética (~3 M aristas).

Reproduce la forma de el-niño-godzilla (6603 papers, 3 043 875 aristas de
acople, 14 % de densidad), donde ``build`` y ``read top`` no terminaban en
20 min por ``nx.average_clustering``.  Mide el camino de ``build`` para esa
red: proyección, métricas (clustering aproximado, ADR 0074), Louvain,
PageRank intra-comunidad y escritura GraphML.

Marcado ``slow``: fuera del gate (``uv run pytest -m slow
tests/unit/test_bench_redes_densas_455.py -s --no-cov``).  Sin red.

Imprime la tabla ``etapa · segundos``.  El umbral de tiempo es holgado (10 min,
depende de la máquina); en la máquina de referencia el total ronda 1,5 min.
"""

from __future__ import annotations

import random
import time
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

from bib2graph.constants import NetworkKind
from bib2graph.corpus import Corpus
from bib2graph.exporters.graphml import GraphMLExporter
from bib2graph.networks.facade import Networks
from bib2graph.networks.intra_community_pagerank import intra_community_pagerank
from bib2graph.networks.spec import NetworkSpec
from bib2graph.schemas import CORPUS_SCHEMA

pytestmark = [pytest.mark.slow, pytest.mark.unit]

N_PAPERS = 6600
TOPICS = 10
MAX_SECONDS = 600


def _dense_corpus() -> Corpus:
    """Corpus con refs por tópico + refs globales: acople ~14 % denso."""
    rnd = random.Random(455)
    rows: list[dict[str, Any]] = []
    for i in range(N_PAPERS):
        t = i % TOPICS
        refs = [f"T{t}_H{k}" for k in range(3)]
        refs += [f"T{t}_R{rnd.randrange(400)}" for _ in range(15)]
        refs += [f"G{rnd.randrange(2500)}" for _ in range(10)]
        row: dict[str, Any] = dict.fromkeys(CORPUS_SCHEMA.names)
        row.update(
            id=f"P{i:05d}",
            title=f"Paper sintetico {i}",
            year=1995 + i % 30,
            provider="openalex",
            is_seed=True,
            curation_status="candidate",
            references_id=refs,
        )
        rows.append(row)
    return Corpus.from_arrow(pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA))


def test_build_red_de_acople_densa(tmp_path: Path) -> None:
    corpus = _dense_corpus()
    times: dict[str, float] = {}

    t0 = time.perf_counter()
    art = Networks.build(corpus, NetworkSpec(kind=NetworkKind.BIBLIOGRAPHIC_COUPLING))
    times["Networks.build (proyección+métricas+Louvain)"] = time.perf_counter() - t0

    t1 = time.perf_counter()
    intra_community_pagerank(art.graph, art.communities or {})
    times["intra_community_pagerank"] = time.perf_counter() - t1

    t2 = time.perf_counter()
    GraphMLExporter().export(art.graph, {"community": art.communities}, tmp_path)
    times["GraphML"] = time.perf_counter() - t2

    total = time.perf_counter() - t0
    edges = art.graph.number_of_edges()
    print(f"\nred sintética: {art.graph.number_of_nodes()} nodos, {edges} aristas")
    for label, secs in times.items():
        print(f"  {label:48s} {secs:7.1f} s")
    print(f"  {'TOTAL':48s} {total:7.1f} s")

    assert edges > 2_500_000
    assert art.metrics["avg_clustering_method"] == "approx"
    assert (tmp_path / "network.graphml").stat().st_size > 0
    assert total < MAX_SECONDS
