"""N3: cortes de conexión del servidor no se diagnostican como 'tu conexión'."""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx
import pytest

from bib2graph.cli._errors import handle_errors

pytestmark = pytest.mark.unit

_REQ = httpx.Request("GET", "https://api.openalex.org/works")


def _run(exc: Exception) -> dict[str, object]:
    @handle_errors("seed")
    def fn(json_output: bool = False) -> None:
        raise exc

    with patch("builtins.print") as mock_print, pytest.raises(SystemExit) as ei:
        fn(json_output=True)
    assert ei.value.code == 4
    envelope: dict[str, object] = json.loads(mock_print.call_args_list[0].args[0])
    return envelope


@pytest.mark.parametrize("cls", [httpx.RemoteProtocolError, httpx.ReadError])
def test_corte_del_servidor_es_upstream_timeout_sin_culpar_la_conexion(
    cls: type[httpx.TransportError],
) -> None:
    env = _run(cls("Server disconnected without sending a response", request=_REQ))
    err = env["error"]
    assert isinstance(err, dict)
    assert err["subcode"] == "UPSTREAM_TIMEOUT"
    assert "cortó la conexión" in err["message"]
    assert "Verifica tu conexión" not in err["message"]


def test_connect_error_si_apunta_a_la_conexion() -> None:
    env = _run(httpx.ConnectError("dns", request=_REQ))
    err = env["error"]
    assert isinstance(err, dict)
    assert "Verifica tu conexión" in err["message"]


def test_otro_error_de_transporte_no_culpa_la_conexion() -> None:
    env = _run(httpx.WriteError("x", request=_REQ))
    err = env["error"]
    assert isinstance(err, dict)
    assert "Verifica tu conexión" not in err["message"]
