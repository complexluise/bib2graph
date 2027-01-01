"""Fixtures comunes de la suite."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _sin_aviso_de_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Los tests corren sin OPENALEX_API_KEY: el aviso de una vez (ADR 0076)
    ensuciaría los ``warnings`` que muchos tests comparan exactos. Los tests del
    aviso lo vuelven a encender con ``monkeypatch.setattr(notices, "ENABLED", True)``.
    """
    from bib2graph.service import notices

    monkeypatch.setattr(notices, "ENABLED", False)
    notices.reset_notices()


@pytest.fixture(autouse=True)
def _sin_api_key_del_entorno(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Los tests sin red corren sin OPENALEX_API_KEY, igual que en CI.

    Con una key en el entorno local, el cliente pagina por cursor en vez de
    ``page=N`` y la suite local diverge de CI. Los tests ``network`` la conservan.
    """
    if request.node.get_closest_marker("network") is None:
        monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
