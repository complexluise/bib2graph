"""Constantes HTTP compartidas por los ``Source`` (sin efectos de import)."""

from __future__ import annotations

import httpx

from bib2graph.service.errors import MSG_UPSTREAM_TIMEOUT, NetworkError

#: Timeout por defecto de los clientes httpx de las fuentes (H7, e2e 0.16).
#: El default de httpx (5 s) es demasiado bajo para OpenAlex/S2/DOAJ: un
#: ``select`` con 100 works o un ``cites:`` en lote puede tardar >5 s en
#: responder.  Lectura 60 s; conexión 10 s (falla rápido si no hay red).
HTTP_TIMEOUT = httpx.Timeout(60.0, connect=10.0)


def timeout_network_error(provider: str) -> NetworkError:
    """``NetworkError`` tipado (``UPSTREAM_TIMEOUT``) para timeouts agotados.

    El mensaje dice que el *servidor* tardó en responder (no "verificá tu
    conexión") y sugiere reintentar (H7).
    """
    return NetworkError(
        f"{provider}: {MSG_UPSTREAM_TIMEOUT}", subcode="UPSTREAM_TIMEOUT"
    )
