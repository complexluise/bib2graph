"""Benchmark de ``b2g export --format arrow`` sobre una red sintética densa (C-8).

No es un test (no lo recoge pytest): arma un workspace en un directorio
temporal con un corpus sintético cuyas referencias comparten un pool chico
(→ red de acoplamiento casi completa), corre ``build`` una vez y mide
``export --format arrow`` embebiendo ``bibliographic_coupling``.

Uso::

    uv run python scripts/bench_export_arrow.py --papers 2500 --pool 60 --refs 12
    uv run python scripts/bench_export_arrow.py --papers 2500 --profile

Con ``--papers 2500`` la red ronda los 3 M de aristas (el tamaño que motivó
C-8 en la batería de compatibilidad pre-release).  Sin red: todo es local.
"""

from __future__ import annotations

import argparse
import cProfile
import pstats
import random
import tempfile
import time
from pathlib import Path

import pyarrow as pa


def _rows(n: int, pool: int, refs: int, seed: int) -> list[dict[str, object]]:
    rng = random.Random(seed)
    ref_pool = [f"R{i}" for i in range(pool)]
    rows: list[dict[str, object]] = []
    for i in range(n):
        rows.append(
            {
                "id": f"W{i}",
                "title": f"Paper sintético {i}",
                "year": 2000 + i % 25,
                "provider": "openalex",
                "is_seed": i % 10 == 0,
                "curation_status": "candidate",
                "references_id": rng.sample(ref_pool, refs),
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--papers", type=int, default=2500)
    parser.add_argument("--pool", type=int, default=60)
    parser.add_argument("--refs", type=int, default=12)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()

    from bib2graph.cli.commands.build import run_build
    from bib2graph.cli.commands.export import run_export
    from bib2graph.corpus import Corpus
    from bib2graph.schemas import CORPUS_SCHEMA
    from bib2graph.stores.duckdb import DuckDBStore
    from bib2graph.workspace import Workspace

    with tempfile.TemporaryDirectory(prefix="b2g-bench-") as tmp:
        ws = Workspace.init(Path(tmp) / "ws", "bench")
        table = pa.Table.from_pylist(
            _rows(args.papers, args.pool, args.refs, args.seed),
            schema=CORPUS_SCHEMA,
        )
        store = DuckDBStore(ws.library_path)
        store.persist(Corpus.from_arrow(table))
        store.close()

        t0 = time.perf_counter()
        built = run_build(ws.library_path, out_dir=ws.networks_dir, corpus_scope="all")
        edges = {n["kind"]: n["edges"] for n in built["networks"]}
        print(f"build: {time.perf_counter() - t0:.1f}s  aristas={edges}")

        def _export() -> dict[str, object]:
            return run_export(
                ws.library_path,
                format="arrow",
                out_dir=Path(tmp) / "out",
                networks_dir=ws.networks_dir,
                network_type="bibliographic_coupling",
            )

        for _ in range(args.repeat):
            prof = cProfile.Profile() if args.profile else None
            t0 = time.perf_counter()
            if prof is not None:
                prof.enable()
            data = _export()
            if prof is not None:
                prof.disable()
            dt = time.perf_counter() - t0
            print(
                f"export arrow: {dt:.1f}s  edges={data.get('network_edges')} "
                f"modularity={data.get('network_modularity')}"
            )
            if prof is not None:
                pstats.Stats(prof).sort_stats("cumulative").print_stats(25)


if __name__ == "__main__":
    main()
