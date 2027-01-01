"""G3-4 (inventario 0.18.0) — benchmark de seeds sucesivos sobre un store grande.

En ``instrumentos-politica-publica`` (16 k papers, 52 ecuaciones) cada ``seed``
pasó de 30 s a 30 min.  Este benchmark mide si el costo de UN seed crece con el
tamaño del store (reescritura completa) en vez de con el tamaño del lote.

Marcado ``slow``: fuera del gate (correr con ``uv run pytest -m slow
tests/unit/test_bench_seed_sucesivos.py -s --no-cov``).  Sin red: el proveedor
es un ``httpx.MockTransport`` que devuelve lotes sintéticos de works OpenAlex.

Imprime una tabla ``seed · papers en store · segundos`` por escenario.  No
fija umbrales de tiempo (dependen de la máquina); sí afirma la forma: el seed
sobre el store grande no puede ser más barato que sobre el chico.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.slow, pytest.mark.integration]

BATCH = 200
SEEDS = 20
BIG = 15_000
SMALL = 500


def _work(n: int) -> dict[str, Any]:
    a, b = n % 997, n % 389
    return {
        "id": f"https://openalex.org/W{10_000_000 + n}",
        "doi": f"https://doi.org/10.9999/bench.{n}",
        "title": f"Paper sintetico numero {n} sobre intercambio desigual {a}",
        "display_name": f"Paper sintetico numero {n}",
        "publication_year": 1990 + n % 35,
        "language": "en",
        "abstract_inverted_index": {"unequal": [0], "exchange": [1], f"t{a}": [2]},
        "authorships": [
            {
                "author": {
                    "id": f"https://openalex.org/A{a}",
                    "display_name": f"Autor {a}",
                    "orcid": None,
                },
                "institutions": [
                    {"id": f"https://openalex.org/I{b}", "display_name": f"Inst {b}"}
                ],
            }
        ],
        "keywords": [
            {"id": f"https://openalex.org/K{b}", "display_name": f"keyword {b}"}
        ],
        "referenced_works": [
            f"https://openalex.org/W{10_000_000 + (n * 7 + k) % 50_000}"
            for k in range(5)
        ],
        "primary_location": {"source": {"display_name": f"Revista {b % 40}"}},
        "type": "article",
    }


def _transport(start: int) -> httpx.MockTransport:
    calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        works = [_work(start + i) for i in range(BATCH)] if calls[0] == 1 else []
        return httpx.Response(
            200,
            json={"results": works, "meta": {"count": len(works), "next_cursor": None}},
            headers={"x-openalex-api-version": "2026-06-17"},
        )

    return httpx.MockTransport(handler)


def _preload(store_path: Path, n: int) -> None:
    """Carga ``n`` papers con la misma ruta de ingesta (un solo lote grande)."""
    from bib2graph.cli.commands.seed import run_seed

    calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        works = [_work(1_000_000 + i) for i in range(n)] if calls[0] == 1 else []
        return httpx.Response(
            200,
            json={"results": works, "meta": {"count": len(works), "next_cursor": None}},
            headers={"x-openalex-api-version": "2026-06-17"},
        )

    run_seed(
        store_path,
        "precarga",
        transport=httpx.MockTransport(handler),
        max_results=n,
    )


def _successive_seeds(store_path: Path) -> list[tuple[int, float]]:
    from bib2graph.cli.commands.seed import run_seed

    timings: list[tuple[int, float]] = []
    for i in range(SEEDS):
        t0 = time.perf_counter()
        data = run_seed(store_path, f"ecuacion {i}", transport=_transport(i * BATCH))
        timings.append((int(data["total_papers"]), time.perf_counter() - t0))
    return timings


def _report(label: str, timings: list[tuple[int, float]]) -> None:
    print(f"\n[{label}] seed · papers en store · segundos")
    for i, (total, secs) in enumerate(timings, start=1):
        print(f"  {i:>2} · {total:>6} · {secs:6.2f}")
    mean = sum(s for _, s in timings) / len(timings)
    print(f"  media: {mean:.2f} s/seed")


def test_bench_seeds_sucesivos_store_chico_vs_grande(tmp_path: Path) -> None:
    small = tmp_path / "small.duckdb"
    big = tmp_path / "big.duckdb"
    _preload(small, SMALL)
    _preload(big, BIG)

    t_small = _successive_seeds(small)
    t_big = _successive_seeds(big)
    _report(f"store {SMALL}", t_small)
    _report(f"store {BIG}", t_big)

    mean_small = sum(s for _, s in t_small) / SEEDS
    mean_big = sum(s for _, s in t_big) / SEEDS
    print(f"\nrazón grande/chico: {mean_big / mean_small:.1f}x (lote fijo de {BATCH})")
    assert t_big[-1][0] == BIG + SEEDS * BATCH
    assert mean_big >= mean_small
