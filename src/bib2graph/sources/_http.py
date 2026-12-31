"""Constantes HTTP compartidas por los ``Source`` (sin efectos de import)."""

from __future__ import annotations

import httpx

from bib2graph.service.errors import (
    MSG_SERVER_DISCONNECTED,
    MSG_UPSTREAM_TIMEOUT,
    NetworkError,
)

#: Timeout por defecto de los clientes httpx de las fuentes (H7, e2e 0.16).
#: El default de httpx (5 s) es demasiado bajo para OpenAlex/S2/DOAJ: un
#: ``select`` con 100 works o un ``cites:`` en lote puede tardar >5 s en
#: responder.  Lectura 60 s; conexión 10 s (falla rápido si no hay red).
HTTP_TIMEOUT = httpx.Timeout(60.0, connect=10.0)

#: Errores de transporte transitorios que se reintentan con backoff (N3, e2e
#: 0.16 re-run): timeouts, y el servidor que corta la conexión sin responder
#: (``RemoteProtocolError`` "Server disconnected without sending a response",
#: ``ReadError`` "connection reset").  ``ConnectError`` NO se incluye: suele
#: ser DNS/sin red real, donde reintentar no ayuda.
TRANSIENT_ERRORS: tuple[type[httpx.TransportError], ...] = (
    httpx.TimeoutException,
    httpx.RemoteProtocolError,
    httpx.ReadError,
)


def timeout_network_error(
    provider: str, exc: BaseException | None = None
) -> NetworkError:
    """``NetworkError`` tipado (``UPSTREAM_TIMEOUT``) para fallos transitorios agotados.

    El mensaje dice que el *servidor* tardó en responder o cortó la conexión
    (no "verificá tu conexión") y sugiere reintentar (H7, N3).
    """
    msg = (
        MSG_UPSTREAM_TIMEOUT
        if exc is None or isinstance(exc, httpx.TimeoutException)
        else MSG_SERVER_DISCONNECTED
    )
    return NetworkError(f"{provider}: {msg}", subcode="UPSTREAM_TIMEOUT")
