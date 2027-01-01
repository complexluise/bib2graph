"""#433 — pulido de mensajes y salidas del CLI (hallazgos de la E2E de 0.17.0).

Un test (o más) por punto del issue.  Sin red: DuckDB en ``tmp_path`` y
``httpx.MockTransport`` donde hace falta OpenAlex.
"""

from __future__ import annotations

import errno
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
from bib2graph.constants import Provider
from bib2graph.corpus import Corpus
from bib2graph.cycle import CycleState
from bib2graph.stores.duckdb import DuckDBStore
from bib2graph.workspace import Workspace

pytestmark = pytest.mark.unit

OA = Provider.OPENALEX
DOAJ = Provider.DOAJ


def _ws(tmp_path: Path) -> Workspace:
    return Workspace.init(tmp_path / "w", "w", source=OA)


def _put(ws: Workspace, provider: Provider, rows: list[dict[str, Any]]) -> None:
    store = DuckDBStore(ws.library_path, provider=provider)
    store.persist(Corpus.from_arrow(_table(rows)))
    store.close()


def _run(ws: Workspace, *args: str) -> Any:
    return CliRunner().invoke(b2g, ["--workspace", str(ws.root), *args])


def _json(result: Any) -> dict[str, Any]:
    return json.loads(result.stdout.strip().splitlines()[-1])


# 1. USAGE_ERROR de Click: exit 2, y `b2g schema` lo dice.


def test_schema_documenta_exit_2_de_los_errores_de_parseo_de_click() -> None:
    result = CliRunner().invoke(b2g, ["schema", "--json"])
    codes = {e["code"]: e for e in _json(result)["data"]["exit_codes"]}
    usage = codes[1]
    assert usage["name"] == "USAGE_ERROR"
    assert 2 in usage["also_exit_codes"]
    assert "exit 2" in usage["meaning"]
    assert "INTERNAL_ERROR" in usage["also_error_codes"]


# 2. export por carril: no se pisa el archivo del otro carril.


def test_export_bibtex_de_otro_carril_no_pisa_corpus_bib(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _put(ws, OA, [_row("a", "openalex"), _row("b", "openalex")])
    _put(ws, DOAJ, [_row("x", "doaj")])

    oa = _run(ws, "export", "--format", "bibtex", "--json")
    doaj = _run(ws, "export", "--format", "bibtex", "--source", "doaj", "--json")
    assert oa.exit_code == 0, oa.output
    assert doaj.exit_code == 0, doaj.output

    assert _json(oa)["data"]["files_written"] == [str(ws.exports_dir / "corpus.bib")]
    doaj_file = ws.exports_dir / "corpus.doaj.bib"
    assert _json(doaj)["data"]["files_written"] == [str(doaj_file)]
    assert "openalex a" in (ws.exports_dir / "corpus.bib").read_text(encoding="utf-8")
    assert "doaj x" in doaj_file.read_text(encoding="utf-8")


# 3 y 4. Mensajes de export sin build: sin backticks RST, en español.


def test_export_graphml_sin_build_sin_backticks_rst(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _put(ws, OA, [_row("a", "openalex")])
    result = _run(ws, "export", "--format", "graphml", "--json")
    assert result.exit_code == 2
    message = _json(result)["error"]["message"]
    assert "``" not in message
    assert "'b2g build'" in message


def test_export_arrow_sin_build_avisa_en_espanol(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _put(ws, OA, [_row("a", "openalex")])
    result = _run(ws, "export", "--format", "arrow", "--json")
    assert result.exit_code == 0, result.output
    warnings = _json(result)["warnings"]
    assert any("no hay red calculada" in w for w in warnings)
    assert not any("no network computed" in w for w in warnings)


# 5. El 429 de S2 recomienda primero la variable de entorno.


def test_429_de_s2_recomienda_primero_s2_api_key() -> None:
    from bib2graph.sources.semanticscholar import _build_rate_limit_message

    msg = _build_rate_limit_message(has_key=False, retry_after=None, endpoint="x")
    assert msg.index("S2_API_KEY") < msg.index("SemanticScholarSource(api_key")


# 6. Rutas absolutas con --out-dir relativo.


def test_snapshot_create_out_dir_relativo_devuelve_ruta_absoluta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _ws(tmp_path)
    _put(ws, OA, [_row("a", "openalex")])
    monkeypatch.chdir(tmp_path)
    result = _run(ws, "snapshot", "create", "--out-dir", "snaps", "--json")
    assert result.exit_code == 0, result.output
    snap_dir = Path(_json(result)["data"]["snapshot_dir"])
    assert snap_dir.is_absolute()
    assert snap_dir == (tmp_path / "snaps").resolve()


def test_export_out_dir_relativo_devuelve_ruta_absoluta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _ws(tmp_path)
    _put(ws, OA, [_row("a", "openalex")])
    monkeypatch.chdir(tmp_path)
    result = _run(
        ws, "export", "--format", "arrow", "--no-network", "--out-dir", "out", "--json"
    )
    assert result.exit_code == 0, result.output
    assert Path(_json(result)["data"]["out_dir"]).is_absolute()


# 7. `status` en texto muestra la versión del store.


def test_status_texto_muestra_store_schema_version(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _put(ws, OA, [_row("a", "openalex")])
    result = _run(ws, "status")
    assert result.exit_code == 0, result.output
    assert "Versión del store: 5" in result.stdout


# 8. Workspace en BUILT sin redes en disco: el próximo paso es build.


def test_status_built_sin_redes_sugiere_build(tmp_path: Path) -> None:
    ws = _ws(tmp_path)
    _put(ws, OA, [_row("a", "openalex")])
    store = DuckDBStore(ws.library_path, provider=OA)
    store.backend.set_loop_state(CycleState.BUILT, cycle_round=1)
    store.close()

    result = _run(ws, "status", "--json")
    envelope = _json(result)
    assert envelope["data"]["next_best_action"] == "build"
    assert any("b2g build" in w for w in envelope["warnings"])

    # Con redes en disco, BUILT sigue sugiriendo read.
    assert _run(ws, "build", "--json").exit_code == 0
    again = _json(_run(ws, "status", "--json"))
    assert again["data"]["next_best_action"] == "read"


# 9. `seed --from-bib --resolve` avisa qué DOIs no resolvió.


def _resolve_transport(works: list[dict[str, Any]]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"results": works, "meta": {"count": len(works), "next_cursor": None}},
            headers={"x-openalex-api-version": "2026-05-01"},
        )

    return httpx.MockTransport(handler)


def test_seed_from_bib_resolve_lista_los_dois_no_resueltos(tmp_path: Path) -> None:
    from bib2graph.cli.commands.seed import _bib_network_warnings, run_seed_from_bib

    bib = tmp_path / "refs.bib"
    bib.write_text(
        "@article{a, title = {Uno}, year = {2020}, doi = {10.1/ok}}\n"
        "@article{b, title = {Dos}, year = {2021}, doi = {10.1/roto}}\n",
        encoding="utf-8",
    )
    transport = _resolve_transport(
        [{"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1/ok"}]
    )
    data = run_seed_from_bib(
        tmp_path / "library.duckdb", bib, resolve=True, transport=transport
    )
    assert data["resolve"]["resolved"] == 1
    assert data["resolve"]["unresolved"] == 1
    assert data["resolve"]["unresolved_dois"] == ["10.1/roto"]

    warnings = _bib_network_warnings(data, str(bib), resolved=True)
    assert len(warnings) == 1
    assert "10.1/roto" in warnings[0]
    assert "1 de los 2" in warnings[0]


# 10. Pipe cerrado: un solo error, sin doble traceback.


class _ClosedPipe(io.StringIO):
    def write(self, s: str) -> int:
        raise BrokenPipeError(errno.EPIPE, "Broken pipe")

    def flush(self) -> None:
        raise BrokenPipeError(errno.EPIPE, "Broken pipe")


def test_pipe_cerrado_no_da_doble_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    err = io.StringIO()
    monkeypatch.setattr(sys, "argv", ["b2g", "schema", "--json"])
    monkeypatch.setattr(sys, "stdout", _ClosedPipe())
    monkeypatch.setattr(sys, "stderr", err)

    code = main()

    assert code == 1
    assert "Traceback" not in err.getvalue()
