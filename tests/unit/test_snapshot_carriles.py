"""#393 (ADR 0059 D1): el snapshot fotografía TODOS los carriles del workspace.

`snapshot create` sin `--source` lleva todos los carriles (PK `(id, provider)`);
con `--source` sigue siendo de un carril. `snapshot restore` restaura cada carril
que declara el parquet. Un snapshot viejo (un carril, o sin columna `provider`)
se restaura igual que antes. Sin red; DuckDB en `tmp_path`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest
from click.testing import CliRunner
from test_lanes_253a import _row, _statuses, _table

from bib2graph.backends.memory import compute_corpus_hash
from bib2graph.cli import b2g
from bib2graph.constants import Col, Provider
from bib2graph.corpus import Corpus
from bib2graph.stores.duckdb import DuckDBStore
from bib2graph.workspace import Workspace

pytestmark = pytest.mark.integration

OA = Provider.OPENALEX
S2 = Provider.S2


def _put(ws: Workspace, provider: Provider, ids: list[str]) -> None:
    store = DuckDBStore(ws.library_path, provider=provider)
    try:
        store.persist(Corpus.from_arrow(_table([_row(i, provider.value) for i in ids])))
    finally:
        store.close()


def _two_lane_ws(tmp_path: Path, name: str = "w") -> Workspace:
    ws = Workspace.init(tmp_path / name, name)
    _put(ws, OA, ["a", "b", "c"])
    _put(ws, S2, ["a", "y"])  # "a" existe en los dos carriles
    return ws


def _run(ws: Workspace, *args: str) -> dict[str, Any]:
    result = CliRunner().invoke(b2g, ["--workspace", str(ws.root), *args, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout.strip().splitlines()[-1])  # type: ignore[no-any-return]


def _lanes_in(parquet: Path) -> dict[str, int]:
    table = pq.read_table(str(parquet))  # type: ignore[no-untyped-call]
    lanes: dict[str, int] = {}
    for lane in table.column(Col.PROVIDER).to_pylist():
        lanes[lane] = lanes.get(lane, 0) + 1
    return lanes


def test_create_sin_source_lleva_todos_los_carriles(tmp_path: Path) -> None:
    ws = _two_lane_ws(tmp_path)
    data = _run(ws, "snapshot", "create")["data"]

    assert _lanes_in(Path(data["snapshot_dir"]) / "corpus.parquet") == {
        "openalex": 3,
        "s2": 2,
    }
    assert data["total_papers"] == 5
    assert data["providers"] == {"openalex": 3, "s2": 2}
    assert "provider" not in data  # no hay un carril único que ecoar


def test_create_con_source_sigue_siendo_de_un_carril(tmp_path: Path) -> None:
    ws = _two_lane_ws(tmp_path)
    data = _run(ws, "snapshot", "create", "--source", "s2")["data"]

    assert _lanes_in(Path(data["snapshot_dir"]) / "corpus.parquet") == {"s2": 2}
    assert data["providers"] == {"s2": 2}
    assert data["provider"] == {"name": "s2", "origin": "flag"}


def test_round_trip_restaura_todos_los_carriles_en_un_workspace_nuevo(
    tmp_path: Path,
) -> None:
    src = _two_lane_ws(tmp_path, "src")
    snap = _run(src, "snapshot", "create")["data"]["snapshot_dir"]
    dst = Workspace.init(tmp_path / "dst", "dst")

    data = _run(
        dst, "snapshot", "restore", "--from-corpus", str(Path(snap) / "corpus.parquet")
    )["data"]

    assert {(i, p) for i, p, _ in _statuses(dst.library_path)} == {
        ("a", "openalex"),
        ("b", "openalex"),
        ("c", "openalex"),
        ("a", "s2"),
        ("y", "s2"),
    }
    assert data["papers_loaded"] == 5
    assert data["providers"] == {"openalex": 3, "s2": 2}
    assert "provider" not in data


def test_round_trip_conserva_las_ecuaciones_de_cada_carril(tmp_path: Path) -> None:
    src = _two_lane_ws(tmp_path, "src")
    for lane, eq_id in ((OA, "eq-oa"), (S2, "eq-s2")):
        store = DuckDBStore(src.library_path, provider=lane)
        try:
            store.backend.persist_equation(
                eq_id, engine=lane.value, raw_query=f"q {lane.value}", params_json="{}"
            )
        finally:
            store.close()
    snap = _run(src, "snapshot", "create")["data"]["snapshot_dir"]
    dst = Workspace.init(tmp_path / "dst", "dst")
    _run(
        dst, "snapshot", "restore", "--from-corpus", str(Path(snap) / "corpus.parquet")
    )

    for lane, eq_id in ((OA, "eq-oa"), (S2, "eq-s2")):
        store = DuckDBStore(dst.library_path, provider=lane)
        try:
            got = [e["equation_id"] for e in store.backend.load_equations()]
        finally:
            store.close()
        assert got == [eq_id]


def test_snapshot_viejo_de_un_carril_se_restaura_como_antes(tmp_path: Path) -> None:
    ws = Workspace.init(tmp_path / "w", "w")
    parquet = tmp_path / "c.parquet"
    pq.write_table(_table([_row("x", "s2")]), str(parquet))  # type: ignore[no-untyped-call]

    data = _run(ws, "snapshot", "restore", "--from-corpus", str(parquet))["data"]

    assert data["provider"] == {"name": "s2", "origin": "snapshot"}
    assert data["providers"] == {"s2": 1}
    assert {p for _, p, _ in _statuses(ws.library_path)} == {"s2"}


def test_corpus_hash_de_varios_carriles_no_depende_del_orden() -> None:
    rows = [_row("a", "openalex"), _row("a", "s2"), _row("b", "openalex")]
    forward = compute_corpus_hash(_table(rows))
    backward = compute_corpus_hash(_table(list(reversed(rows))))
    assert forward == backward


# #394 (ADR 0059 D2): estado del lazo al restaurar y versión del store.


def _set_state(ws: Workspace, state: str, round_: int) -> None:
    from bib2graph.cycle import CycleState

    store = DuckDBStore(ws.library_path)
    try:
        store.backend.set_loop_state(CycleState(state), cycle_round=round_)
    finally:
        store.close()


def _state(ws: Workspace) -> tuple[str | None, int]:
    store = DuckDBStore(ws.library_path)
    try:
        state = store.backend.loop_state()
        return (str(state) if state else None, store.backend.loop_round())
    finally:
        store.close()


def test_snapshot_sella_el_estado_del_lazo_en_el_manifest(tmp_path: Path) -> None:
    ws = _two_lane_ws(tmp_path)
    _set_state(ws, "BUILT", 2)
    snap = Path(_run(ws, "snapshot", "create")["data"]["snapshot_dir"])
    manifest = json.loads((snap / "manifest.json").read_text(encoding="utf-8"))
    assert (manifest["loop_state"], manifest["loop_round"]) == ("BUILT", 2)


def test_restore_en_workspace_nuevo_adopta_el_estado_sellado(tmp_path: Path) -> None:
    src = _two_lane_ws(tmp_path, "src")
    _set_state(src, "SEEDED", 1)
    snap = _run(src, "snapshot", "create")["data"]["snapshot_dir"]
    dst = Workspace.init(tmp_path / "dst", "dst")

    data = _run(
        dst, "snapshot", "restore", "--from-corpus", str(Path(snap) / "corpus.parquet")
    )["data"]

    assert (data["state"], data["round"]) == ("SEEDED", 1)
    assert _state(dst) == ("SEEDED", 1)


def test_restore_sobre_una_investigacion_en_curso_sigue_yendo_a_filtered(
    tmp_path: Path,
) -> None:
    src = _two_lane_ws(tmp_path, "src")
    _set_state(src, "SEEDED", 1)
    snap = _run(src, "snapshot", "create")["data"]["snapshot_dir"]
    dst = _two_lane_ws(tmp_path, "dst")
    _set_state(dst, "BUILT", 3)

    data = _run(
        dst, "snapshot", "restore", "--from-corpus", str(Path(snap) / "corpus.parquet")
    )["data"]

    assert (data["state"], data["round"]) == ("FILTERED", 3)


def test_status_informa_la_version_del_store_y_no_la_del_workspace(
    tmp_path: Path,
) -> None:
    ws = Workspace.init(tmp_path / "w", "w")
    data = _run(ws, "status")["data"]
    assert data["store_schema_version"] == "4"
    manifest = json.loads((ws.root / "workspace.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "1"  # versiona el formato de workspace.json
