"""#451 / ADR 0071 — la ingesta de ``seed`` no reescribe el carril entero.

Corrección primero: la misma secuencia de lotes sembrada por el camino viejo
(``load().merge`` + ``normalize_and_dedup`` del carril completo +
``persist_replace``) y por el nuevo (``DuckDBStore.ingest``) deja exactamente el
mismo carril (contenido, orden y ``corpus_hash``) y las mismas tablas laterales:
duplicados por DOI y por ``tt:``, dentro del lote y contra el store; ``is_seed``
OR; provenance append-only; curación previa; equivalencias entre carriles con
sincronización de la curación; y un autor nuevo que une dos clusters viejos y
cambia su canónico (obliga a reescribir filas que el lote no trae).

También: atomicidad ante un fallo a mitad de la escritura y caída al camino
completo cuando el carril no es un punto fijo (otro comando lo escribió).
"""

from __future__ import annotations

import json
import random
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import duckdb
import pyarrow as pa
import pytest
from rapidfuzz import fuzz

from bib2graph.backends.duckdb import DuckDBBackend
from bib2graph.backends.memory import compute_corpus_hash
from bib2graph.cli.commands.seed import _ingest_seed
from bib2graph.constants import Col, Provider
from bib2graph.corpus import Corpus, _compute_id
from bib2graph.preprocessors.dedup import _deduplicate_col, remap_plan, variant_freq
from bib2graph.preprocessors.pipeline import (
    INGEST_STAMP_KEY,
    THRESHOLD_AUTHORS,
    ingest_stamp,
    normalize_and_dedup,
)
from bib2graph.schemas import CORPUS_SCHEMA
from bib2graph.stores.duckdb import DuckDBStore

pytestmark = pytest.mark.integration

OA = Provider.OPENALEX
DJ = Provider.DOAJ

# Tres variantes de autor: N se parece a B1 y a B2, pero B1 y B2 no entre sí.
N = "maria fernanda lopez"
B1 = "maria fernanda lopezxyz"
B2 = "qrsmaria fernanda lopez"


# Camino viejo (copia textual del ``_ingest_seed`` previo a ADR 0071)


def _legacy_ingest(store: DuckDBStore, corpus: Corpus) -> None:
    from bib2graph.cycle import apply_transition

    existing = store.load()
    current_state = store.backend.loop_state()
    current_round = store.backend.loop_round()
    if current_state is not None:
        new_state, new_round = apply_transition(current_state, "reseed", current_round)
    else:
        new_state, new_round = apply_transition(None, "seed", current_round)
    merged = existing.merge(corpus)
    merged_close = getattr(merged._backend, "close", None)
    try:
        merged_deduped = normalize_and_dedup(merged, applied_at=datetime.now(UTC))
        store.persist_replace(merged_deduped)
        store.backend.set_loop_state(new_state, cycle_round=new_round)
        store.register_external_ids(merged_deduped)
    finally:
        if merged_close is not None:
            merged_close()


# Datos


def _event(action: str, when: str, **extra: Any) -> dict[str, Any]:
    return {"action": action, "source": "openalex", "fetched_at": when, **extra}


def _row(
    *,
    title: str,
    year: int = 2020,
    doi: str | None = None,
    source_id: str | None = None,
    provider: Provider = OA,
    authors: list[str] | None = None,
    keywords: list[str] | None = None,
    is_seed: bool = True,
    abstract: str | None = None,
    language: str | None = "en-US",
    when: str = "2026-01-01T00:00:00+00:00",
    status: str = "candidate",
    events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {n: None for n in CORPUS_SCHEMA.names}
    row.update(
        {
            Col.ID: _compute_id(doi, source_id, title, year),
            Col.PROVIDER: provider.value,
            Col.SOURCE_ID: source_id,
            Col.DOI: doi,
            Col.TITLE: title,
            Col.YEAR: year,
            Col.ABSTRACT: abstract,
            Col.LANGUAGE: language,
            Col.IS_SEED: is_seed,
            Col.CURATION_STATUS: status,
            Col.PROVENANCE: json.dumps(events or [_event("seeded", when)]),
            Col.AUTHORS_RAW: [a.title() for a in authors] if authors else None,
            Col.AUTHORS_ID: authors,
            Col.KEYWORDS_RAW: keywords,
            Col.KEYWORDS_ID: keywords,
            Col.REFERENCES_ID: [f"W{year}", f"W{len(title)}"],
        }
    )
    return row


def _corpus(rows: list[dict[str, Any]]) -> Corpus:
    return Corpus.from_arrow(pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA))


def _batches() -> list[tuple[str, Any]]:
    """Secuencia de pasos: ``("seed", provider, rows)``, ``("accept", ids)``, …"""
    t1, t2, t3 = (
        "2026-01-01T00:00:00+00:00",
        "2026-02-01T00:00:00+00:00",
        "2026-03-01T00:00:00+00:00",
    )
    p1 = {"title": "Sistemas complejos y café", "doi": "10.1/P1", "source_id": "W1"}
    p2 = {"title": "Redes de citas", "doi": "https://doi.org/10.1/P2"}
    p3 = {"title": "Morin y la complejidad", "year": 1990}  # sin DOI ni source_id: tt:
    return [
        (
            "seed",
            OA,
            [
                _row(**p1, authors=[B1], keywords=["complex systems"], when=t1),
                _row(**p2, authors=[B2, "José  Pérez"], keywords=["networks"]),
                _row(**p3, authors=["Edgar Morin"], keywords=["complex system"]),
                # Duplicado DENTRO del lote (mismo DOI): is_seed OR + provenance.
                _row(**p1, is_seed=False, abstract="Resumen", when=t2),
            ],
        ),
        ("accept", OA, [_compute_id("10.1/P2", None, "", None)]),
        (
            "seed",
            OA,
            [
                # N une a B1 y B2 y, al ser más frecuente, pasa a ser el canónico:
                # hay que reescribir P1 y P2 aunque el lote no los traiga.
                _row(title="Autora uno", doi="10.1/N1", authors=[N]),
                _row(title="Autora dos", doi="10.1/N2", authors=[N, "edgar morin"]),
                _row(title="Autora tres", doi="10.1/N3", authors=[N]),
                # Duplicado CONTRA el store por DOI (otra forma del DOI) y por tt:.
                _row(title="Redes de citas", doi="10.1/p2", is_seed=False, when=t3),
                _row(**p3, authors=["Edgar  MORIN"], keywords=["Complexity"], when=t3),
            ],
        ),
        # Reingesta sin nada nuevo (idempotencia).
        ("seed", OA, [_row(title="Autora uno", doi="10.1/N1", authors=[N])]),
        # Otro carril con una equivalencia de P3 (título + año + apellido) ya
        # rechazada: sincroniza la curación entre carriles (ADR 0055).
        (
            "seed",
            DJ,
            [
                _row(
                    **p3,
                    source_id="D3",
                    provider=DJ,
                    authors=["edgar morin"],
                    status="rejected",
                    events=[
                        _event("rejected", t3, decided_by="h", decided_at=t3),
                    ],
                ),
                _row(title="Solo en DOAJ", doi="10.1/D1", provider=DJ),
            ],
        ),
        (
            "seed",
            OA,
            [_row(title="Después del carril DOAJ", doi="10.1/N4", authors=[B1])],
        ),
        # Otro comando reescribe el carril (como hydrate): texto sin reparar.
        ("foreign", OA, None),
        ("seed", OA, [_row(title="Tras la escritura ajena", doi="10.1/N5")]),
    ]


def _foreign_write(store: DuckDBStore) -> None:
    table = store.backend.to_arrow()
    rows = table.to_pylist()
    rows[0][Col.ABSTRACT] = "CafÃ© y complejidad"
    rows[0][Col.AUTHORS_ID] = ["Pérez  JOSÉ"]
    store.persist_replace(_corpus(rows))


# Instantánea del store


def _snapshot(path: Path) -> dict[str, Any]:
    con = duckdb.connect(str(path))
    try:

        def q(sql: str) -> list[tuple[Any, ...]]:
            return con.execute(sql).fetchall()

        lanes = {}
        for (provider,) in q("SELECT DISTINCT provider FROM corpus ORDER BY 1"):
            table = con.sql(
                "SELECT * EXCLUDE (_seq) FROM corpus WHERE provider = ? ORDER BY _seq",
                params=[provider],
            ).to_arrow_table()
            lanes[provider] = {
                "rows": table.cast(CORPUS_SCHEMA).to_pylist(),
                "hash": compute_corpus_hash(table.cast(CORPUS_SCHEMA)),
            }
        return {
            "lanes": lanes,
            "equivalences": q("SELECT * FROM paper_equivalences ORDER BY id"),
            "external_ids": q("SELECT * FROM external_ids ORDER BY ALL"),
            "loop": q("SELECT state, round FROM loop_state_log ORDER BY rowid"),
            "ref_doi_cache": q("SELECT * FROM ref_doi_cache ORDER BY ALL"),
            "tags": q("SELECT * FROM paper_tags ORDER BY ALL"),
            "referenced": q(
                "SELECT ref_id, cycle_round, provider FROM referenced_but_not_fetched "
                "ORDER BY ALL"
            ),
            "meta": q(
                f"SELECT * FROM store_meta WHERE key NOT LIKE '{INGEST_STAMP_KEY}%' ORDER BY 1"
            ),
        }
    finally:
        con.close()


def _run(
    path: Path,
    ingest: Callable[[DuckDBStore, Corpus], Any],
    steps: list[tuple[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    states = []
    for kind, provider, payload in steps or _batches():
        store = DuckDBStore(path, provider=provider)
        try:
            if kind == "seed":
                ingest(store, _corpus(payload))
            elif kind == "accept":
                store.backend.apply_curation(
                    payload,
                    action="accept",
                    by="h",
                    decided_at="2026-02-15T00:00:00+00:00",
                ).close()
            else:
                _foreign_write(store)
        finally:
            store.close()
        states.append(_snapshot(path))
    return states


@pytest.fixture
def modes(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Registra si cada ``DuckDBStore.ingest`` fue incremental."""
    seen: list[bool] = []
    original = DuckDBStore.ingest

    def spy(self: DuckDBStore, corpus: Corpus) -> bool:
        result = original(self, corpus)
        seen.append(result)
        return result

    monkeypatch.setattr(DuckDBStore, "ingest", spy)
    return seen


# Tests


def test_premisas_del_escenario() -> None:
    """El autor nuevo une dos clusters viejos que no se unen entre sí."""
    cut = THRESHOLD_AUTHORS * 100
    assert fuzz.token_sort_ratio(N, B1) >= cut
    assert fuzz.token_sort_ratio(N, B2) >= cut
    assert fuzz.token_sort_ratio(B1, B2) < cut


def test_misma_secuencia_mismo_store_que_el_camino_viejo(
    tmp_path: Path, modes: list[bool]
) -> None:
    old = _run(tmp_path / "old.duckdb", _legacy_ingest)
    new = _run(tmp_path / "new.duckdb", _ingest_seed)
    for i, (a, b) in enumerate(zip(old, new, strict=True)):
        assert a == b, f"paso {i} ({_batches()[i][0]}) difiere"
    # Incremental salvo la 1.ª siembra de cada carril y tras la escritura ajena.
    assert modes == [False, True, True, False, True, False]
    final = new[-1]["lanes"]["openalex"]["rows"]
    authors = {a for r in final for a in r[Col.AUTHORS_ID] or []}
    assert N in authors and B1 not in authors and B2 not in authors
    assert new[-1]["equivalences"], "el escenario debe ejercitar equivalencias"
    p3 = _compute_id(None, None, "Morin y la complejidad", 1990)
    assert {r[Col.ID]: r[Col.CURATION_STATUS] for r in final}[p3] == "rejected"


def test_dedup_incremental_equivale_al_completo_en_datos_aleatorios() -> None:
    """``remap_plan`` (base punto fijo + nuevas) == ``_deduplicate_col`` completo."""
    rng = random.Random(451)
    names = ["ana", "anna", "ana maria", "maria", "mario", "jose", "josé", "lopez"]
    for _ in range(40):

        def author() -> str:
            parts = rng.sample(names, rng.randint(1, 3))
            return " ".join(parts) + rng.choice(["", "", "x", "s", " jr"])

        base_rows = [
            {
                **{n: None for n in CORPUS_SCHEMA.names},
                Col.ID: f"b{i}",
                Col.PROVIDER: "openalex",
                Col.TITLE: "t",
                Col.IS_SEED: True,
                Col.CURATION_STATUS: "candidate",
                Col.AUTHORS_ID: [author() for _ in range(rng.randint(1, 3))],
            }
            for i in range(rng.randint(1, 15))
        ]
        base_corpus, _ = _deduplicate_col(
            Corpus.from_arrow(pa.Table.from_pylist(base_rows, schema=CORPUS_SCHEMA)),
            col=Col.AUTHORS_ID,
            threshold=THRESHOLD_AUTHORS,
            preproc_name="x",
        )
        base = base_corpus.to_arrow().to_pylist()
        new_rows = [
            {
                **base_rows[0],
                Col.ID: f"n{i}",
                Col.AUTHORS_ID: [author() for _ in range(rng.randint(1, 3))],
            }
            for i in range(rng.randint(1, 10))
        ]
        full, _ = _deduplicate_col(
            Corpus.from_arrow(
                pa.Table.from_pylist(base + new_rows, schema=CORPUS_SCHEMA)
            ),
            col=Col.AUTHORS_ID,
            threshold=THRESHOLD_AUTHORS,
            preproc_name="x",
        )
        remap = remap_plan(
            variant_freq(cast("list[dict[str, object]]", new_rows), Col.AUTHORS_ID),
            variant_freq(cast("list[dict[str, object]]", base), Col.AUTHORS_ID),
            threshold=THRESHOLD_AUTHORS,
        )
        expected = {r[Col.ID]: r[Col.AUTHORS_ID] for r in full.to_arrow().to_pylist()}
        for row in base + new_rows:
            got = list(dict.fromkeys(remap.get(a, a) for a in row[Col.AUTHORS_ID]))
            assert got == expected[row[Col.ID]]


def _seeded_store(tmp_path: Path) -> Path:
    path = tmp_path / "lib.duckdb"
    steps = _batches()[:3]
    _run(path, _ingest_seed, steps)
    return path


def test_fallo_a_mitad_de_la_escritura_no_deja_nada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _seeded_store(tmp_path)
    before = _snapshot(path)
    with duckdb.connect(str(path)) as con:
        stamp_before = con.execute(
            "SELECT value FROM store_meta WHERE key LIKE ?", [f"{INGEST_STAMP_KEY}%"]
        ).fetchall()

    original = DuckDBBackend.rewrite_lane_rows

    def boom(self: DuckDBBackend, table: pa.Table) -> None:
        original(self, table)  # la reescritura ya corrió dentro de la transacción
        raise RuntimeError("corte a mitad de la escritura")

    monkeypatch.setattr(DuckDBBackend, "rewrite_lane_rows", boom)
    store = DuckDBStore(path, provider=OA)
    try:
        with pytest.raises(RuntimeError, match="corte"):
            _ingest_seed(
                store,
                _corpus([_row(title="Nueva", doi="10.1/X1", authors=[N, "nadie"])]),
            )
    finally:
        store.close()

    assert _snapshot(path) == before
    with duckdb.connect(str(path)) as con:
        assert (
            con.execute(
                "SELECT value FROM store_meta WHERE key LIKE ?",
                [f"{INGEST_STAMP_KEY}%"],
            ).fetchall()
            == stamp_before
        )


def test_fallo_en_la_transicion_del_lazo_revierte_la_siembra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _seeded_store(tmp_path)
    before = _snapshot(path)

    def boom(self: DuckDBBackend, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("corte en set_loop_state")

    monkeypatch.setattr(DuckDBBackend, "set_loop_state", boom)
    store = DuckDBStore(path, provider=OA)
    try:
        with pytest.raises(RuntimeError, match="corte"):
            _ingest_seed(store, _corpus([_row(title="Nueva", doi="10.1/X2")]))
    finally:
        store.close()
    assert _snapshot(path) == before


def test_escritura_sql_ajena_fuerza_el_camino_completo(
    tmp_path: Path, modes: list[bool]
) -> None:
    """Una edición directa del carril invalida la marca: la ingesta es completa."""
    path = _seeded_store(tmp_path)
    old = tmp_path / "old.duckdb"
    shutil.copy(path, old)
    for p in (path, old):
        with duckdb.connect(str(p)) as con:
            con.execute(
                "UPDATE corpus SET authors_id = ['Maria  Fernanda LOPEZ'] "
                "WHERE doi = '10.1/n1'"
            )
    modes.clear()
    batch = [_row(title="Otra", doi="10.1/X3", authors=[B2])]
    new_state = _run(path, _ingest_seed, [("seed", OA, batch)])
    old_state = _run(old, _legacy_ingest, [("seed", OA, batch)])
    assert modes == [False]
    assert new_state == old_state


def test_seed_sucesivo_no_lee_el_carril_entero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """En modo incremental solo se leen las filas del lote (no ``to_arrow``)."""
    path = _seeded_store(tmp_path)
    read: list[int] = []
    original = DuckDBBackend.lane_rows

    def spy(self: DuckDBBackend, ids: list[str]) -> pa.Table:
        read.append(len(ids))
        return original(self, ids)

    def no_full_read(self: DuckDBBackend) -> pa.Table:
        raise AssertionError("la ingesta incremental no debe leer el carril entero")

    monkeypatch.setattr(DuckDBBackend, "lane_rows", spy)
    monkeypatch.setattr(DuckDBBackend, "to_arrow", no_full_read)
    store = DuckDBStore(path, provider=OA)
    try:
        assert store.ingest(_corpus([_row(title="Una más", doi="10.1/X4")])) is True
        # La huella derivada (aditiva) coincide con recorrer el carril.
        assert store.backend.meta_get(f"{INGEST_STAMP_KEY}:openalex") == ingest_stamp(
            store.backend.ingest_fingerprint()
        )
    finally:
        store.close()
    assert read == [1]
