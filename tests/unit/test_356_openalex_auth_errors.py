"""Tests TDD — issue #356: un 401/403 de OpenAlex no es "verificá tu conexión".

Sin ``OPENALEX_API_KEY`` la cuota gratis se agota y OpenAlex responde 401
(no solo 429).  Un 401 → ``NetworkError(subcode="AUTH_OR_QUOTA")`` sugiriendo
configurar la API key; un 403 → ``subcode="FORBIDDEN"`` sugiriendo revisar
allowlist/proxy.  Aditivo sobre ADR 0045.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from bib2graph.service.errors import NetworkError, subcode_for_status
from bib2graph.sources.openalex import OpenAlexSource

pytestmark = pytest.mark.unit


def _transport(status: int) -> httpx.MockTransport:
    return httpx.MockTransport(lambda req: httpx.Response(status, text="x"))


def _paths(source: OpenAlexSource) -> list:
    return [
        lambda: source.seed("machine learning"),
        lambda: source.fetch_citing("W1"),
        lambda: source.fetch_citing_batch(["W1"]),
        lambda: source.fetch_citing_batch_with_works(["W1"]),
        lambda: source.fetch_dois_to_openalex_ids(["10.1/x"]),
        lambda: source.fetch_works_by_ids(["W1"]),
    ]


@pytest.mark.parametrize("idx", range(6))
@pytest.mark.parametrize(
    ("status", "subcode", "needle"),
    [
        (401, "AUTH_OR_QUOTA", "OPENALEX_API_KEY"),
        (403, "FORBIDDEN", "allowlist"),
        (429, "RATE_LIMITED", "OPENALEX_API_KEY"),
    ],
)
def test_status_se_traduce_en_todos_los_caminos(
    idx: int, status: int, subcode: str, needle: str
) -> None:
    source = OpenAlexSource(transport=_transport(status))
    with (
        patch("bib2graph.sources.openalex.time.sleep"),
        pytest.raises(NetworkError) as exc_info,
    ):
        _paths(source)[idx]()
    assert exc_info.value.subcode == subcode
    assert exc_info.value.exit_code == 4
    msg = exc_info.value.message
    assert needle in msg
    assert "conexión a internet" not in msg


def test_subcode_for_status_aditivo() -> None:
    assert subcode_for_status(401) == "AUTH_OR_QUOTA"
    assert subcode_for_status(403) == "FORBIDDEN"
    assert subcode_for_status(429) == "RATE_LIMITED"
    assert subcode_for_status(404) is None


@pytest.mark.parametrize(
    ("status", "subcode"), [(401, "AUTH_OR_QUOTA"), (403, "FORBIDDEN")]
)
def test_handle_errors_fallback_crudo(status: int, subcode: str) -> None:
    """Un HTTPStatusError crudo 401/403 llega al CLI con subcode, sin 'conexión'."""
    import json

    from bib2graph.cli._errors import handle_errors

    @handle_errors("x")
    def fn(json_output: bool = False) -> None:
        req = httpx.Request("GET", "https://api.openalex.org/works")
        raise httpx.HTTPStatusError(
            "boom", request=req, response=httpx.Response(status, request=req)
        )

    with (
        patch("builtins.print") as mock_print,
        pytest.raises(SystemExit) as exc_info,
    ):
        fn(json_output=True)
    assert exc_info.value.code == 4
    env = json.loads(mock_print.call_args_list[0].args[0])
    assert env["error"]["subcode"] == subcode
    assert "conexión a internet" not in env["error"]["message"]


def test_schema_enum_incluye_nuevos_subcodes() -> None:
    from bib2graph.cli.commands import schema

    src = Path(schema.__file__).read_text(encoding="utf-8")
    assert '"AUTH_OR_QUOTA"' in src
    assert '"FORBIDDEN"' in src


@pytest.mark.parametrize("with_key", [False, True])
def test_build_avisa_sin_api_key_antes_de_cited_by(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_key: bool
) -> None:
    """``run_build`` advierte (data['warnings']) si falta OPENALEX_API_KEY."""
    from test_enrich_cocitacion_integrado import (
        _citing_work,
        _make_cited_by_transport,
        _make_row,
        _setup_store,
    )

    from bib2graph.cli.commands.build import run_build

    if with_key:
        monkeypatch.setenv("OPENALEX_API_KEY", "k")
    else:
        monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    store_path = tmp_path / "t.duckdb"
    _setup_store(store_path, [_make_row(id="P1", source_id="W100")])
    transport = _make_cited_by_transport([_citing_work("C1", ["W100"])])

    data = run_build(store_path, out_dir=tmp_path / "networks", transport=transport)

    has = any("OPENALEX_API_KEY" in w for w in data["warnings"])
    assert has is (not with_key)
