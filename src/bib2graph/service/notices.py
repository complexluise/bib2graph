"""service.notices — Avisos de una sola vez por corrida (ADR 0076).

Un aviso que no depende de un comando en particular (p. ej. "OpenAlex corre sin
API key") lo registra quien lo detecta —la ``Source``, al abrir su primera
conexión— y el adaptador CLI lo publica **una vez** por invocación: en
``warnings`` del envelope (``--json``) o por stderr (modo humano).

Capa neutral (ADR 0028): sin ``print`` ni Click; solo el registro.
"""

from __future__ import annotations

__all__ = [
    "ANONYMOUS_OPENALEX",
    "drain_notices",
    "note",
    "reset_notices",
]

#: Sin ``OPENALEX_API_KEY``: nunca incluye el valor de ninguna key.
ANONYMOUS_OPENALEX = (
    "OpenAlex corre sin OPENALEX_API_KEY (modo anónimo): la cuota diaria es baja "
    "y la paginación básica corta los resultados grandes. Definí la variable de "
    "entorno OPENALEX_API_KEY para cuota completa y paginación por cursor."
)

#: Interruptor para tests que no quieren el aviso en sus envelopes.
ENABLED = True

_pending: list[str] = []
_seen: set[str] = set()


def note(text: str) -> None:
    """Registra ``text`` si no se avisó todavía en esta corrida."""
    if not ENABLED or text in _seen:
        return
    _seen.add(text)
    _pending.append(text)


def drain_notices() -> list[str]:
    """Devuelve y vacía los avisos pendientes (cada uno sale una sola vez)."""
    out = list(_pending)
    _pending.clear()
    return out


def reset_notices() -> None:
    """Empieza una corrida nueva: olvida lo avisado y lo pendiente."""
    _pending.clear()
    _seen.clear()
