"""Hallazgos de la auditoría pre-release 0.16.0 (D1, D3)."""

from __future__ import annotations

import inspect
import json
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from bib2graph.service.errors import auth_status_message, subcode_for_status

pytestmark = pytest.mark.unit


def _raw_error(status: int, url: str) -> dict[str, Any]:
    from bib2graph.cli._errors import handle_errors

    @handle_errors("x")
    def fn(json_output: bool = False) -> None:
        req = httpx.Request("GET", url)
        raise httpx.HTTPStatusError(
            "boom", request=req, response=httpx.Response(status, request=req)
        )

    with (
        patch("builtins.print") as mock_print,
        pytest.raises(SystemExit) as exc_info,
    ):
        fn(json_output=True)
    assert exc_info.value.code == 4
    return json.loads(mock_print.call_args_list[0].args[0])["error"]  # type: ignore[no-any-return]


def test_d1_s2_401_nombra_s2_api_key() -> None:
    err = _raw_error(401, "https://api.semanticscholar.org/graph/v1/paper/x")
    assert err["subcode"] == "AUTH_OR_QUOTA"
    assert "S2_API_KEY" in err["message"]
    assert "OpenAlex" not in err["message"]
    assert "OPENALEX_API_KEY" not in err["message"]


def test_d1_doaj_403_sin_key_y_sin_openalex() -> None:
    err = _raw_error(403, "https://doaj.org/api/v4/search/articles/x")
    assert err["subcode"] == "FORBIDDEN"
    assert "DOAJ" in err["message"]
    assert "allowlist" in err["message"]
    assert "OPENALEX" not in err["message"].upper()


@pytest.mark.parametrize("status", [401, 403])
def test_d1_host_desconocido_es_generico(status: int) -> None:
    err = _raw_error(status, "https://example.org/api")
    assert "OPENALEX" not in err["message"].upper()


def test_d1_openalex_sigue_igual() -> None:
    err = _raw_error(401, "https://api.openalex.org/works")
    assert "OPENALEX_API_KEY" in err["message"]
    assert auth_status_message(401) == auth_status_message(401, "api.openalex.org")
    assert auth_status_message(200) is None


def test_d3_descripciones_mencionan_todos_los_subcodes() -> None:
    from bib2graph.cli.commands import schema

    doc = subcode_for_status.__doc__ or ""
    assert "AUTH_OR_QUOTA" in doc and "FORBIDDEN" in doc
    src = inspect.getsource(schema)
    assert src.count("AUTH_OR_QUOTA") >= 3  # enum + description + meaning
    assert src.count("FORBIDDEN") >= 3
