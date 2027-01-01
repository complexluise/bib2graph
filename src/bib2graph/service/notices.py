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
    "begin_run",
    "drain_notices",
    "end_run",
    "note",
    "publish",
    "reset_notices",
]

#: Sin ``OPENALEX_API_KEY``: nunca incluye el valor de ninguna key.
ANONYMOUS_OPENALEX = (
    "OpenAlex corre sin OPENALEX_API_KEY (modo anónimo): la cuota diaria es baja "
    "y la paginación básica corta los resultados grandes. Define la variable de "
    "entorno OPENALEX_API_KEY para cuota completa y paginación por cursor."
)

#: Interruptor para tests que no quieren el aviso en sus envelopes.
ENABLED = True

_pending: list[str] = []
_seen: set[str] = set()
#: Corridas de un adaptador (CLI) en curso que publican los avisos al terminar.
_depth = 0


def note(text: str) -> None:
    """Registra ``text`` si no se avisó todavía en esta corrida."""
    if not ENABLED or text in _seen:
        return
    _seen.add(text)
    _pending.append(text)


def publish(text: str) -> bool:
    """Registra un aviso que **no** se puede perder (p. ej. la migración, ADR 0078).

    A diferencia de :func:`note`, ignora ``ENABLED``.  Solo lo registra si hay
    un adaptador publicando (:func:`begin_run`); si no (uso como biblioteca),
    devuelve ``False`` y el llamador lo emite por su cuenta.

    Returns:
        ``True`` si el adaptador lo publicará (envelope o stderr).
    """
    if _depth == 0:
        return False
    if text not in _seen:
        _seen.add(text)
        _pending.append(text)
    return True


def begin_run() -> None:
    """Un adaptador empieza a publicar avisos (anidable; la externa los reinicia)."""
    global _depth
    if _depth == 0:
        reset_notices()
    _depth += 1


def end_run() -> None:
    """Cierra la corrida abierta por :func:`begin_run`."""
    global _depth
    _depth = max(0, _depth - 1)


def drain_notices() -> list[str]:
    """Devuelve y vacía los avisos pendientes (cada uno sale una sola vez)."""
    out = list(_pending)
    _pending.clear()
    return out


def reset_notices() -> None:
    """Empieza una corrida nueva: olvida lo avisado y lo pendiente."""
    _pending.clear()
    _seen.clear()
