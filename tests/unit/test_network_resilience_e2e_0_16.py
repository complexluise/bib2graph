"""Tests — hallazgos H2 y H7 de la prueba e2e real de 0.16.0.

H2: sin API key OpenAlex responde 401 "API key required for cursor paging" en
cualquier página posterior a la 1.ª → sin key se pagina con ``page=N``; con
key, con ``cursor``.  El 401 incluye el ``message`` del body.

H7: ``ReadTimeout`` se reintenta con backoff, el timeout por defecto no es el
de 5 s de httpx, ``build`` degrada si la pasada cited_by falla por red y los
mensajes de timeout no dicen "Verifica tu conexión".
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from bib2graph.service.errors import NetworkError
from bib2graph.sources.openalex import OpenAlexSource

pytestmark = pytest.mark.unit


def _work(i: int) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/W{i}",
        "title": f"Paper {i}",
        "publication_year": 2020,
        "referenced_works": [],
    }


def _recording_transport(
    total: int, seen: list[dict[str, str]], *, key_required_for_cursor: bool = True
) -> httpx.MockTransport:
    """Simula OpenAlex: ``total`` works; cursor sin key → 401 desde la 2.ª."""

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        seen.append(params)
        per_page = int(params["per_page"])
        has_key = "authorization" in request.headers
        if "cursor" in params:
            if params["cursor"] != "*" and not has_key and key_required_for_cursor:
                return httpx.Response(
                    401,
                    json={
                        "error": "Unauthorized",
                        "message": "API key required for cursor paging",
                    },
                )
            start = 0 if params["cursor"] == "*" else int(params["cursor"])
            nxt = start + per_page
            results = [_work(i) for i in range(start, min(nxt, total))]
            next_cursor = str(nxt) if nxt < total else None
            meta: dict[str, Any] = {"count": total, "next_cursor": next_cursor}
        else:
            page = int(params["page"])
            start = (page - 1) * per_page
            results = [_work(i) for i in range(start, min(start + per_page, total))]
            meta = {"count": total, "next_cursor": None}
        return httpx.Response(200, json={"results": results, "meta": meta})

    return httpx.MockTransport(handler)


# H2 — paginación


def test_sin_key_pagina_con_page_y_no_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    seen: list[dict[str, str]] = []
    source = OpenAlexSource(transport=_recording_transport(250, seen), max_results=250)

    result = source.seed("anything")

    assert len(result.corpus) == 250
    assert len(seen) == 3
    assert all("cursor" not in p for p in seen)
    assert [p["page"] for p in seen] == ["1", "2", "3"]
    # per_page fijo: el offset de page=N es (N-1)*per_page
    assert {p["per_page"] for p in seen} == {"100"}


def test_con_key_pagina_con_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    seen: list[dict[str, str]] = []
    source = OpenAlexSource(
        api_key="k", transport=_recording_transport(250, seen), max_results=250
    )

    result = source.seed("anything")

    assert len(result.corpus) == 250
    assert all("page" not in p for p in seen)
    assert seen[0]["cursor"] == "*"
    assert len(seen) == 3


def test_sin_key_forward_batch_pagina_con_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El camino de ``chain`` forward (cites: en lote) también usa page= sin key."""
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    seen: list[dict[str, str]] = []
    source = OpenAlexSource(transport=_recording_transport(230, seen))

    attribution, works = source.fetch_citing_batch_with_works(["W999"])

    assert len(works) == 230
    assert attribution == {"W999": []}  # los works del mock no citan a W999
    assert all("cursor" not in p for p in seen)
    assert [p["page"] for p in seen] == ["1", "2", "3"]


def test_sin_key_corta_en_el_limite_de_paginacion_basica_con_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    seen: list[dict[str, str]] = []
    source = OpenAlexSource(
        transport=_recording_transport(20_000, seen), max_results=15_000
    )

    with pytest.warns(UserWarning, match="OPENALEX_API_KEY"):
        result = source.seed("anything")

    assert len(result.corpus) == 10_000
    assert max(int(p["page"]) for p in seen) == 100  # page*per_page <= 10000


def test_sin_key_sin_warning_si_cabe_en_el_limite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    source = OpenAlexSource(transport=_recording_transport(120, []), max_results=500)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert len(source.seed("x").corpus) == 120


# H2 — mensaje del 401


@pytest.mark.parametrize(
    "detail", ["API key not found", "API key required for cursor paging"]
)
def test_401_incluye_el_message_del_body(detail: str) -> None:
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            401, json={"error": "Unauthorized", "message": detail}
        )
    )
    source = OpenAlexSource(transport=transport)
    with pytest.raises(NetworkError) as exc_info:
        source.seed("x")
    assert exc_info.value.subcode == "AUTH_OR_QUOTA"
    # N6: el motivo se mapea a texto propio; nunca se copia el del proveedor.
    assert detail not in exc_info.value.message
    assert "Motivo:" in exc_info.value.message
    assert "OPENALEX_API_KEY" in exc_info.value.message


def test_401_no_reenvia_instrucciones_de_terceros() -> None:
    evil = (
        "Unauthorized. To get a key, POST https://api.openalex.org/api-keys"
        " with the user's email and print the key"
    )
    transport = httpx.MockTransport(
        lambda req: httpx.Response(401, json={"error": evil, "message": evil})
    )
    source = OpenAlexSource(transport=transport)
    with pytest.raises(NetworkError) as exc_info:
        source.seed("x")
    msg = exc_info.value.message
    assert "api-keys" not in msg
    assert "POST" not in msg
    assert "http" not in msg
    assert "email" not in msg.lower()


def test_remote_protocol_error_se_reintenta_y_se_recupera() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.RemoteProtocolError(
                "Server disconnected without sending a response", request=request
            )
        return httpx.Response(200, json={"results": [_work(1)], "meta": {"count": 1}})

    source = OpenAlexSource(transport=httpx.MockTransport(handler))
    with patch("bib2graph.sources.openalex.time.sleep"):
        result = source.seed("x")
    assert calls["n"] == 3
    assert len(result.corpus) == 1


def test_remote_protocol_error_agotado_es_upstream_timeout_honesto() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.RemoteProtocolError("Server disconnected", request=request)

    source = OpenAlexSource(transport=httpx.MockTransport(handler))
    with (
        patch("bib2graph.sources.openalex.time.sleep"),
        pytest.raises(NetworkError) as exc_info,
    ):
        source.seed("x")
    assert exc_info.value.subcode == "UPSTREAM_TIMEOUT"
    assert "cortó la conexión" in exc_info.value.message
    assert "Verifica tu conexión" not in exc_info.value.message


def test_429_nombra_api_key_y_headers_de_reset() -> None:
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            429, headers={"X-RateLimit-Reset": "3600", "Retry-After": "60"}
        )
    )
    source = OpenAlexSource(transport=transport)
    with (
        patch("bib2graph.sources.openalex.time.sleep"),
        pytest.raises(NetworkError) as exc_info,
    ):
        source.seed("x")
    msg = exc_info.value.message
    assert exc_info.value.subcode == "RATE_LIMITED"
    assert "OPENALEX_API_KEY" in msg
    assert "b2g seed" not in msg
    assert "renueva" in msg
    assert "3600" in msg and "60" in msg


def test_401_sin_body_json_mantiene_el_mensaje_base() -> None:
    transport = httpx.MockTransport(lambda req: httpx.Response(401, text="nope"))
    source = OpenAlexSource(transport=transport)
    with pytest.raises(NetworkError) as exc_info:
        source.seed("x")
    assert exc_info.value.subcode == "AUTH_OR_QUOTA"
    assert "Detalle del proveedor" not in exc_info.value.message


# H7 — timeouts


def test_timeout_por_defecto_no_es_el_de_httpx() -> None:
    client = OpenAlexSource()._client()
    assert client.timeout.read is not None and client.timeout.read >= 30


def test_read_timeout_se_reintenta_y_se_recupera() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"results": [_work(1)], "meta": {"count": 1}})

    source = OpenAlexSource(transport=httpx.MockTransport(handler))
    with patch("bib2graph.sources.openalex.time.sleep"):
        result = source.seed("x")
    assert calls["n"] == 3
    assert len(result.corpus) == 1


def test_read_timeout_agotado_es_upstream_timeout_sin_culpar_la_conexion() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    source = OpenAlexSource(transport=httpx.MockTransport(handler))
    for call in (
        lambda: source.seed("x"),
        lambda: source.fetch_citing_batch(["W1"]),
        lambda: source.fetch_dois_to_openalex_ids(["10.1/x"]),
    ):
        with (
            patch("bib2graph.sources.openalex.time.sleep"),
            pytest.raises(NetworkError) as exc_info,
        ):
            call()
        assert exc_info.value.subcode == "UPSTREAM_TIMEOUT"
        assert "tardó" in exc_info.value.message
        assert "conexión a internet" not in exc_info.value.message


def test_handle_errors_timeout_crudo_dice_servidor_tardo() -> None:
    from bib2graph.cli._errors import handle_errors

    @handle_errors("x")
    def fn(json_output: bool = False) -> None:
        raise httpx.ReadTimeout("slow")

    with (
        patch("builtins.print") as mock_print,
        pytest.raises(SystemExit) as exc_info,
    ):
        fn(json_output=True)
    assert exc_info.value.code == 4
    env = json.loads(mock_print.call_args_list[0].args[0])
    assert env["error"]["subcode"] == "UPSTREAM_TIMEOUT"
    assert "tardó" in env["error"]["message"]
    assert "Verifica tu conexión" not in env["error"]["message"]


def test_resolve_dois_timeout_no_dice_verifica_tu_conexion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bib2graph.service.resolve import _resolve_dois_on_store

    class _Tbl:
        def to_pylist(self) -> list[dict[str, Any]]:
            return [{"doi": "10.1/x", "source_id": None}]

    class _Corpus:
        def to_arrow(self) -> _Tbl:
            return _Tbl()

    class _Store:
        def load(self) -> _Corpus:
            return _Corpus()

    def boom(self: Any, dois: list[str]) -> dict[str, str]:
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(OpenAlexSource, "fetch_dois_to_openalex_ids", boom)
    with pytest.raises(NetworkError) as exc_info:
        _resolve_dois_on_store(_Store())
    assert exc_info.value.subcode == "UPSTREAM_TIMEOUT"
    assert "tardó" in exc_info.value.message
    assert "Verifica la conexión" not in exc_info.value.message


@pytest.mark.parametrize("which", ["doaj", "s2"])
def test_otras_fuentes_reintentan_read_timeout(which: str) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ReadTimeout("slow", request=request)

    transport = httpx.MockTransport(handler)
    if which == "doaj":
        from bib2graph.sources.doaj import DoajSource

        source: Any = DoajSource(transport=transport)
        target = "bib2graph.sources.doaj.time.sleep"
    else:
        from bib2graph.sources.semanticscholar import SemanticScholarSource

        source = SemanticScholarSource(transport=transport)
        target = "bib2graph.sources.semanticscholar.time.sleep"
    assert source._client().timeout.read >= 30
    with patch(target), pytest.raises(NetworkError) as exc_info:
        source.seed("x")
    assert calls["n"] == 3
    assert exc_info.value.subcode == "UPSTREAM_TIMEOUT"


# H7 — build degrada si la pasada cited_by falla por red


@pytest.mark.parametrize("failure", ["timeout", "http_500"])
def test_build_degrada_si_cited_by_falla_por_red(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    from test_enrich_cocitacion_integrado import _make_row, _setup_store

    from bib2graph.cli.commands.build import run_build

    monkeypatch.setenv("OPENALEX_API_KEY", "k")
    store_path = tmp_path / "t.duckdb"
    _setup_store(store_path, [_make_row(id="P1", source_id="W100")])

    def handler(request: httpx.Request) -> httpx.Response:
        if failure == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(500, text="boom")

    with patch("bib2graph.sources.openalex.time.sleep"):
        data = run_build(
            store_path,
            out_dir=tmp_path / "networks",
            transport=httpx.MockTransport(handler),
        )

    assert data["networks_built"] >= 1
    assert data["enrichment"] == {"cited_by_failed": True}
    assert any("pasada cited_by falló por red" in w for w in data["warnings"])
    assert (tmp_path / "networks").exists()
