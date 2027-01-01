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
