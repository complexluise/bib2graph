# ruff: noqa: RUF001  (los caracteres tipográficos son el dato de los tests de UTF-8)
"""T2 del inventario de investigaciones pasadas (0.18.0): bugs y verificaciones.

G3-5 build con corpus vacío · G3-9 envelope ante excepciones · G3-18 UTF-8 ·
G2-12/G3-7 manifest del snapshot · G2-23 transiciones reales · G3-21 ``is_seed``
con ``--spec`` · G1-3 normalización de DOI en toda ingesta.  Sin red.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from click.testing import CliRunner
from test_lanes_253a import _row, _table

from bib2graph.cli import b2g, main
from bib2graph.constants import Col, Provider
from bib2graph.corpus import Corpus
from bib2graph.schemas import ProvenanceEvent
from bib2graph.stores.duckdb import DuckDBStore
from bib2graph.workspace import Workspace

pytestmark = pytest.mark.unit

OA = Provider.OPENALEX
SAMPLE_WORKS: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "sample_works.json").read_text(
        encoding="utf-8"
    )
)


def _ws(tmp_path: Path) -> Workspace:
    return Workspace.init(tmp_path / "w", "w", source=OA)


def _put(ws: Workspace, rows: list[dict[str, Any]]) -> None:
    store = DuckDBStore(ws.library_path, provider=OA)
    store.persist(Corpus.from_arrow(_table(rows)))
    store.close()


def _run(ws: Workspace, *args: str) -> Any:
    return CliRunner().invoke(b2g, ["--workspace", str(ws.root), *args])


def _json(result: Any) -> dict[str, Any]:
    return json.loads(result.stdout.strip().splitlines()[-1])


def _rows(ws: Workspace) -> list[dict[str, Any]]:
    store = DuckDBStore(ws.library_path, provider=OA)
    try:
        return store.load().to_arrow().to_pylist()
    finally:
        store.close()


# G3-5 — build sin papers: sembrar vs. el scope filtró todo.


def test_build_carril_vacio_sugiere_sembrar_no_scope_all(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    result = _run(ws, "build", "--json")
    assert result.exit_code == 0, result.output
    envelope = _json(result)
    text = " ".join(envelope["warnings"])
    assert "--scope=all" not in text and "--scope all" not in text
    assert "b2g seed" in text
    assert envelope["data"]["fix_command"].startswith("b2g seed")


def test_build_scope_que_filtra_todo_sugiere_otro_scope(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _put(ws, [_row("a", is_seed=False), _row("b", is_seed=False)])
    result = _run(ws, "build", "--scope", "accepted", "--json")
    assert result.exit_code == 0, result.output
    envelope = _json(result)
    text = " ".join(envelope["warnings"])
    assert "dejó 0 papers (de 2 del carril)" in text
    assert envelope["data"]["fix_command"] == "b2g build --scope active"


# G3-9 — envelope siempre, aun ante un bug; UTF-8 fuera del envelope.


def _main(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "argv", ["b2g", *argv])
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    code = main()
    return code, out.getvalue(), err.getvalue()


def _boom(*_args: Any, **_kwargs: Any) -> Any:
    raise RuntimeError("falla inesperada")


def test_excepcion_inesperada_con_json_emite_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("bib2graph.cli.commands.schema.build_schema_data", _boom)
    code, out, err = _main(monkeypatch, ["schema", "--json"])
    assert code == 1
    envelope = json.loads(out.strip())
    assert envelope["ok"] is False
    assert envelope["command"] == "schema"
    assert envelope["exit_code"] == 1
    assert envelope["error"]["code"] == "INTERNAL_ERROR"
    assert "RuntimeError" in envelope["error"]["message"]
    assert "Traceback" in err  # el traceback queda en stderr para reportarlo


def test_excepcion_inesperada_sin_json_no_ensucia_stdout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("B2G_JSON", raising=False)
    monkeypatch.setattr("bib2graph.cli.commands.schema.build_schema_data", _boom)
    code, out, err = _main(monkeypatch, ["schema"])
    assert code == 1
    assert out == ""
    assert "Error: Error inesperado (RuntimeError)" in err


def test_command_from_argv_con_workspace_y_grupo() -> None:
    from bib2graph.cli import _command_from_argv

    assert _command_from_argv(["--workspace", "w", "curate", "apply", "x.csv"]) == (
        "curate apply"
    )
    assert _command_from_argv(["seed", "--equation", "x"]) == "seed"
    assert _command_from_argv([]) == ""


@pytest.mark.parametrize("flag", [[], ["--json"]])
def test_salida_utf8_aunque_la_consola_sea_cp1252(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: list[str]
) -> None:
    """Con la consola en cp1252, b2g igual escribe UTF-8 (G3-9/G3-18, G4-21)."""
    ws = _ws(tmp_path)
    _put(ws, [_row("a", title="Comercio – intercambio “desigual” ’s")])
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(
        sys, "argv", ["b2g", "--workspace", str(ws.root), "read", "list", *flag]
    )
    monkeypatch.setattr(sys, "stdout", stream)
    assert main() == 0
    stream.flush()
    text = raw.getvalue().decode("utf-8")  # no revienta: son bytes UTF-8
    assert "–" in text and "“desigual”" in text


# G3-18 — textos y archivos en cp1252.


def test_repair_text_mojibake_c1_y_sustitutos() -> None:
    from bib2graph._text import repair_text

    assert repair_text("a\x96b \x93c\x94 d\x92s") == "a–b “c” d’s"
    assert repair_text("x\udc96y") == "x–y"
    assert repair_text("ok – ya") == "ok – ya"
    assert repair_text(None) is None
    fixed = repair_text("a\x96b")
    assert repair_text(fixed) == fixed  # idempotente


def test_ingesta_repara_abstract_con_mojibake_cp1252(tmp_path: Path) -> None:
    from bib2graph.preprocessors.pipeline import normalize_and_dedup

    corpus = Corpus.from_arrow(
        _table([_row("a", title="T\x96tulo", abstract="A \x93b\x94 c\x92s")])
    )
    row = normalize_and_dedup(corpus).to_arrow().to_pylist()[0]
    assert row[Col.TITLE] == "T–tulo"
    assert row[Col.ABSTRACT] == "A “b” c’s"
    row[Col.ABSTRACT].encode("utf-8")  # UTF-8 válido


def test_seed_from_bib_en_cp1252_no_revienta(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import _seed_warnings, run_seed_from_bib

    bib = tmp_path / "refs.bib"
    bib.write_bytes(
        "@article{a, title = {Economía – “desigual”}, year = {2020}}\n".encode("cp1252")
    )
    data = run_seed_from_bib(tmp_path / "library.duckdb", bib)
    assert data["papers_added"] == 1
    assert any("cp1252" in w for w in _seed_warnings(data))
    store = DuckDBStore(tmp_path / "library.duckdb", provider=OA)
    try:
        title = store.load().to_arrow().column(Col.TITLE).to_pylist()[0]
    finally:
        store.close()
    assert title == "Economía – “desigual”"


def test_curate_apply_csv_guardado_en_cp1252(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _put(ws, [_row("a"), _row("b")])
    csv_path = tmp_path / "curacion.csv"
    csv_path.write_bytes("id,decision,nota\na,accepted,núcleo – sí\n".encode("cp1252"))
    result = _run(ws, "curate", "apply", str(csv_path), "--json")
    assert result.exit_code == 0, result.output
    envelope = _json(result)
    assert envelope["data"]["accepted_count"] == 1
    assert any("cp1252" in w for w in envelope["warnings"])


# G2-12 / G3-7 — el manifest del snapshot trae ecuaciones y chaining.


def test_snapshot_manifest_trae_ecuaciones_y_chaining(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    fwd = ProvenanceEvent.dump_list(
        [
            ProvenanceEvent(
                action="fetched",
                source="chaining:forward",
                chaining_hop=1,
                source_kind="chaining_forward",
            )
        ]
    )
    _put(ws, [_row("seed"), _row("cand", is_seed=False, provenance=fwd)])
    store = DuckDBStore(ws.library_path, provider=OA)
    store.backend.persist_equation(
        "eq-20260101T000000",
        engine="openalex",
        raw_query="unequal exchange",
        params_json=json.dumps({"raw_query": "unequal exchange"}),
        created_at="2026-01-01T00:00:00+00:00",
    )
    store.close()

    result = _run(ws, "snapshot", "create", "--json")
    assert result.exit_code == 0, result.output
    snap_dir = Path(_json(result)["data"]["snapshot_dir"])
    manifest = json.loads((snap_dir / "manifest.json").read_text(encoding="utf-8"))
    assert [e["equation_id"] for e in manifest["equations"]] == ["eq-20260101T000000"]
    assert manifest["chaining"] == {
        "depth": 1,
        "max_candidates": None,
        "direction": "forward",
    }


def test_snapshot_sin_chain_deja_chaining_null(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _put(ws, [_row("seed")])
    result = _run(ws, "snapshot", "create", "--json")
    snap_dir = Path(_json(result)["data"]["snapshot_dir"])
    manifest = json.loads((snap_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["chaining"] is None


def test_snapshot_chaining_both_con_backward_observado(tmp_path: Path) -> None:
    from bib2graph.service.snapshot import _derive_chaining

    fwd = ProvenanceEvent.dump_list(
        [
            ProvenanceEvent(
                action="fetched", chaining_hop=2, source_kind="chaining_forward"
            )
        ]
    )
    table = _table([_row("c", provenance=fwd)])
    chaining = _derive_chaining([table], backward_seen=True)
    assert chaining is not None
    assert chaining.direction == "both"
    assert chaining.depth == 2


# G2-23 — status solo ofrece comandos que existen.


def test_transiciones_nombran_solo_comandos_reales() -> None:
    from bib2graph.cycle import _AVAILABLE_TRANSITIONS, CLI_VERBS

    registered = set(b2g.commands)
    assert registered >= CLI_VERBS
    for state, transitions in _AVAILABLE_TRANSITIONS.items():
        unknown = set(transitions) - registered
        assert not unknown, f"{state}: {unknown} no son comandos de b2g"


# G3-21 — todos los papers de `seed --spec` quedan como semilla.


def _seed_transport() -> httpx.MockTransport:
    calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        works = SAMPLE_WORKS if calls[0] == 1 else []
        return httpx.Response(
            200,
            json={"results": works, "meta": {"count": len(works), "next_cursor": None}},
            headers={"x-openalex-api-version": "2026-06-17"},
        )

    return httpx.MockTransport(handler)


def test_seed_spec_marca_todos_los_papers_como_semilla(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import bib2graph.cli.commands.seed as seed_mod

    real = seed_mod.make_source

    def with_mock(provider: Provider, **kwargs: Any) -> Any:
        kwargs["transport"] = _seed_transport()
        return real(provider, **kwargs)

    monkeypatch.setattr(seed_mod, "make_source", with_mock)
    ws = _ws(tmp_path)
    spec = tmp_path / "eq.yaml"
    spec.write_text("equation:\n  query: 'unequal exchange'\n", encoding="utf-8")

    result = _run(ws, "seed", "--spec", str(spec), "--json")
    assert result.exit_code == 0, result.output
    rows = _rows(ws)
    assert len(rows) == len(SAMPLE_WORKS)
    assert all(r[Col.IS_SEED] for r in rows)


# G1-3 — DOI normalizado en toda ingesta (from-bib y curate apply).

_DOI_FORMS = ["https://doi.org/10.5555/ABC", "DOI: 10.5555/Def", "10.5555/GHI"]


def test_from_bib_normaliza_doi_con_prefijos_y_mayusculas(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import run_seed_from_bib

    bib = tmp_path / "refs.bib"
    bib.write_text(
        "".join(
            f"@article{{k{i}, title = {{T{i}}}, year = {{2020}}, doi = {{{d}}}}}\n"
            for i, d in enumerate(_DOI_FORMS)
        ),
        encoding="utf-8",
    )
    run_seed_from_bib(tmp_path / "library.duckdb", bib)
    store = DuckDBStore(tmp_path / "library.duckdb", provider=OA)
    try:
        rows = store.load().to_arrow().to_pylist()
    finally:
        store.close()
    assert sorted(r[Col.DOI] for r in rows) == [
        "10.5555/abc",
        "10.5555/def",
        "10.5555/ghi",
    ]
    # El mismo DOI en forma canónica es el mismo paper (misma identidad).
    canon = tmp_path / "canon.bib"
    canon.write_text(
        "".join(
            f"@article{{c{i}, title = {{T{i}}}, year = {{2020}}, doi = {{{d}}}}}\n"
            for i, d in enumerate(["10.5555/abc", "10.5555/def", "10.5555/ghi"])
        ),
        encoding="utf-8",
    )
    again = run_seed_from_bib(tmp_path / "library.duckdb", canon)
    assert again["papers_added"] == 0
    assert again["total_papers"] == 3


def test_curate_apply_acepta_doi_en_cualquier_forma(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _put(
        ws,
        [
            _row("doi:10.5555/abc", doi="10.5555/abc"),
            _row("doi:10.5555/def", doi="10.5555/def"),
            _row("doi:10.5555/ghi", doi="10.5555/ghi"),
        ],
    )
    csv_path = tmp_path / "curacion.csv"
    csv_path.write_text(
        "id,decision\n" + "".join(f"{d},accepted\n" for d in _DOI_FORMS),
        encoding="utf-8",
    )
    result = _run(ws, "curate", "apply", str(csv_path), "--json")
    assert result.exit_code == 0, result.output
    data = _json(result)["data"]
    assert data["accepted_count"] == 3
    assert data["not_found_count"] == 0
    assert {r[Col.CURATION_STATUS] for r in _rows(ws)} == {"accepted"}
