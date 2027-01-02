"""cli._errors — Jerarquía de errores B2GError y decorador de captura.

Re-exporta la jerarquía de errores desde ``bib2graph.service.errors`` (ADR
0028): la jerarquía y el mapeo error→código viven en la capa de servicios
neutral; ``cli/`` conserva solo el I/O del adaptador (``handle_errors`` y
``_emit_error_envelope``).

Los imports existentes del CLI y de los tests —
``from bib2graph.cli._errors import B2GError, DataError, ...`` — resuelven
a los **mismos objetos** que ``bib2graph.service.errors``.

Mapeo de exit codes (ADR 0021):
  0: éxito
  1: uso (opción faltante/inválida)
  2: datos (schema inválido, ids inexistentes, filtro inválido)
  3: dependencia/capacidad faltante (ImportError)
  4: red (httpx.HTTPError / timeout)
  5: store/snapshot bloqueado o corrupto (StoreLockedError / OSError)

R5 — footguns cerrados:
  - Rama muerta de OSError eliminada: el ``if isinstance(exc, StoreLockedError)``
    y el ``else`` producían el mismo exit code 5 (Nota 06, catálogo de secundarios).
    Ahora se captura OSError directamente, sin bifurcación innecesaria.
  - ``AttributeError`` ya NO se captura aquí como dependencia faltante
    (``exit 3``).  Un ``AttributeError`` genuino (bug en el código) no debe
    disfrazarse de "Capacidad no disponible" — eso escondía bugs reales.
    Los ``AttributeError`` controlados se convierten en ``DependencyError``
    mediante un **pre-check explícito en el borde CLI** (p. ej. ``chain.py``
    verifica ``hasattr(source, 'fetch_citing')`` antes de llamar al Forager).
    Un ``AttributeError`` inesperado ahora se propaga limpio (falla accionable).
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from functools import wraps
from typing import Any, TypeVar

import httpx

# Re-exportar la jerarquía desde la capa de servicios neutral (ADR 0028).
# Los imports existentes de cli/ y tests resuelven a los mismos objetos.
from bib2graph.backends.base import ProviderMismatchError
from bib2graph.cli._options import json_mode as _resolve_json_mode
from bib2graph.service.errors import (
    MSG_SERVER_DISCONNECTED,
    MSG_UPSTREAM_TIMEOUT,
    B2GError,
    DataError,
    DependencyError,
    NetworkError,
    StoreError,
    UsageError,
)

__all__ = [
    "B2GError",
    "DataError",
    "DependencyError",
    "NetworkError",
    "StoreError",
    "UsageError",
    "handle_errors",
]

F = TypeVar("F", bound=Callable[..., Any])


# Importación perezosa del envelope para evitar importación circular
def _emit_error_envelope(
    command: str,
    exit_code: int,
    error_code: str,
    message: str,
    json_mode: bool,
    *,
    subcode: str | None = None,
) -> None:
    """Emite el envelope de error si está en modo JSON; en modo humano, imprime texto.

    Args:
        subcode: Subcódigo opcional del error (ADR 0045 #258), poblado solo
            para ``NETWORK_ERROR``/exit 4 (``RATE_LIMITED``/``UPSTREAM_TIMEOUT``).
            ``None`` para todo lo demás — no se agrega al dict de error para
            no ensuciar el envelope con una clave ``null`` en casos no-red.
    """
    if json_mode:
        from bib2graph.cli._envelope import build_envelope, emit

        error: dict[str, str | None] = {"code": error_code, "message": message}
        if subcode is not None:
            error["subcode"] = subcode

        envelope = build_envelope(
            command=command,
            ok=False,
            data={},
            exit_code=exit_code,
            error=error,
        )
        emit(envelope)
    else:
        print(f"Error: {message}", file=sys.stderr)


def emit_internal_error(command: str, exc: BaseException, json_mode: bool) -> None:
    """Reporta una excepción inesperada (bug) sin romper el contrato del canal.

    G3-9 (inventario 0.18.0): en modo JSON un agente siempre recibe un envelope
    ``ok:false`` con ``error.code='INTERNAL_ERROR'`` (exit 1) en stdout; el
    traceback completo va a stderr en ambos modos, para poder reportarlo.

    Args:
        command: Nombre del subcomando (para el envelope).
        exc: La excepción inesperada.
        json_mode: Si ``True``, emite el envelope a stdout.
    """
    import traceback

    message = (
        f"Error inesperado ({type(exc).__name__}): {exc}. Es un bug de bib2graph: "
        "repórtalo en https://github.com/complexluise/bib2graph/issues con el "
        "comando y el traceback (stderr)."
    )
    traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    _emit_error_envelope(command, 1, "INTERNAL_ERROR", message, json_mode)


#: Cortes de conexión del servidor (N3): transitorios, no son problema local.
_TRANSIENT_DISCONNECTS = (httpx.RemoteProtocolError, httpx.ReadError)


def handle_errors(command: str) -> Callable[[F], F]:
    """Decorador que captura excepciones conocidas y las convierte en exit codes.

    Captura (en orden de precedencia):
    - ``B2GError`` y subclases → exit code propio
    - ``OSError`` (incluye ``StoreLockedError``) → exit 5
    - ``ImportError`` → exit 3
    - ``httpx.HTTPError`` / ``httpx.TimeoutException`` → exit 4

    R5: ``AttributeError`` ya NO se captura aquí.  Un bug real no debe
    disfrazarse de "dependencia faltante"; los ``AttributeError`` controlados
    (p. ej. source sin ``fetch_citing``) se convierten en ``DependencyError``
    mediante un pre-check explícito en el comando CLI que los detecta (p. ej.
    ``chain.py`` verifica ``hasattr`` antes de llamar al Forager).
    Un ``AttributeError`` inesperado se propaga limpio para que sea visible y accionable.

    R5: la rama muerta del ``if isinstance(exc, StoreLockedError)`` / ``else``
    se eliminó: ambas ramas hacían exactamente lo mismo (exit 5).

    ADR 0045 (#258) — grieta 3a: si la excepción capturada es ``NetworkError``
    con ``.subcode`` seteado (``RATE_LIMITED``/``UPSTREAM_TIMEOUT``), se
    propaga a ``error.subcode`` en el envelope. Para ``httpx.HTTPStatusError``
    no traducido explícitamente por el source, se deriva el subcode del
    ``response.status_code`` cuando está disponible (429/504); para
    ``httpx.TimeoutException`` (sin respuesta), se asume ``UPSTREAM_TIMEOUT``.
    En cualquier otro caso, ``subcode`` queda ``None`` (aditivo, no rompe).

    #306: cuando el subcode derivado es ``RATE_LIMITED`` (429), el mensaje
    humano NO usa el genérico "Error de red... Verifica tu conexión...
    reintenta" — un 429 no es un problema de conexión, y "reintenta" es
    peligroso ante un rate-limit account-wide (un agente que lo sigue al
    pie de la letra reintenta en loop y quema más cuota). En su lugar usa
    ``_rate_limit_fallback_message`` (nombra rate-limit/cuota, menciona
    ``Retry-After`` si vino, sugiere esperar el reset o reducir el alcance
    del forrajeo). Los métodos con retry de ``OpenAlexSource`` ya traducen
    el 429 a ``NetworkError`` con este tratamiento antes de llegar aquí; este
    camino es defensa en profundidad para un ``httpx.HTTPStatusError`` 429
    crudo (p. ej. de un source de terceros sin retry propio).

    Args:
        command: Nombre del subcomando (para el envelope).

    Returns:
        Decorador que envuelve la función Click.
    """

    def decorator(func: F) -> F:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            _local_flag = bool(kwargs.get("json_output", False))
            json_mode: bool = _resolve_json_mode(_local_flag)

            from bib2graph.service.notices import begin_run, drain_notices, end_run

            begin_run()
            try:
                return func(*args, **kwargs)
            except B2GError as exc:
                subcode = getattr(exc, "subcode", None)
                _emit_error_envelope(
                    command,
                    exc.exit_code,
                    exc.code,
                    exc.message,
                    json_mode,
                    subcode=subcode,
                )
                sys.exit(exc.exit_code)
            except ProviderMismatchError as exc:
                # ADR 0053 D2.1: una escritura/merge entre carriles distintos es
                # un dato inválido (exit 2), no un crash.
                _emit_error_envelope(command, 2, "DATA_ERROR", str(exc), json_mode)
                sys.exit(2)
            except BrokenPipeError:
                # #433: el lector del stdout cerró el pipe (``b2g … --json |
                # head``). No es un error del store: se propaga a ``main()``,
                # que silencia el stdout sin volver a escribir en él.
                raise
            except OSError as exc:
                _emit_error_envelope(command, 5, "STORE_ERROR", str(exc), json_mode)
                sys.exit(5)
            except ImportError as exc:
                msg = (
                    f"Dependencia faltante: {exc}. "
                    "Instala el extra requerido (ver pyproject.toml [project.optional-dependencies])."
                )
                _emit_error_envelope(command, 3, "DEPENDENCY_ERROR", msg, json_mode)
                sys.exit(3)
            except httpx.HTTPError as exc:
                subcode = _subcode_for_http_error(exc)
                # #306: un 429 crudo que llega hasta aquí (no traducido por el
                # source a NetworkError) NO es un problema de conexión —
                # es rate-limit/cuota. El mensaje genérico de "Verifica tu
                # conexión... reintenta" es un misdiagnóstico peligroso: un
                # agente que sigue ese consejo al pie de la letra reintenta
                # en loop y quema más cuota ante un 429 account-wide.
                if subcode == "RATE_LIMITED":
                    msg = _rate_limit_fallback_message(exc)
                elif subcode in ("AUTH_OR_QUOTA", "FORBIDDEN"):
                    from bib2graph.service.errors import (
                        auth_status_message,
                        response_detail,
                    )

                    auth_msg = auth_status_message(
                        401 if subcode == "AUTH_OR_QUOTA" else 403,
                        _host_of_http_error(exc),
                        response_detail(getattr(exc, "response", None)),
                    )
                    assert auth_msg is not None
                    msg = auth_msg
                elif subcode == "UPSTREAM_TIMEOUT":
                    msg = (
                        MSG_SERVER_DISCONNECTED
                        if isinstance(exc, _TRANSIENT_DISCONNECTS)
                        else MSG_UPSTREAM_TIMEOUT
                    )
                elif isinstance(exc, httpx.ConnectError):
                    # Solo un fallo de conexión real (DNS / sin red) justifica
                    # apuntar a la conectividad local (N3).
                    msg = (
                        f"No se pudo conectar ({type(exc).__name__}): {exc}. "
                        "Verifica tu conexión a internet y reintenta."
                    )
                else:
                    msg = (
                        f"Error de red ({type(exc).__name__}): {exc}. "
                        "Puede ser transitorio del servidor; reintenta en unos "
                        "minutos."
                    )
                _emit_error_envelope(
                    command,
                    4,
                    "NETWORK_ERROR",
                    msg,
                    json_mode,
                    subcode=subcode,
                )
                sys.exit(4)
            finally:
                # ADR 0076/0078: avisos de una vez.  En --json ya salieron en
                # ``warnings`` del envelope (``emit`` los drena); lo que quede
                # (modo humano, o un error antes del envelope) va a stderr.
                for notice in drain_notices():
                    print(f"Aviso: {notice}", file=sys.stderr)
                end_run()

        return wrapper  # type: ignore[return-value]

    return decorator


def _host_of_http_error(exc: httpx.HTTPError) -> str | None:
    """Host de la request fallida (para mensajes conscientes del proveedor)."""
    response = getattr(exc, "response", None)
    if response is None:
        return None
    try:
        return str(response.request.url.host)
    except (RuntimeError, AttributeError):
        # httpx lanza RuntimeError si la response no tiene request asociada.
        return None


def _subcode_for_http_error(exc: httpx.HTTPError) -> str | None:
    """Deriva ``error.subcode`` (ADR 0045 #258) de una ``httpx.HTTPError`` cruda.

    Cubre el caso de un ``httpx.HTTPStatusError``/``httpx.TimeoutException``
    que llega a ``handle_errors`` sin haber sido traducido explícitamente a
    ``NetworkError`` por el source (p. ej. un source de terceros, o un 5xx
    no cubierto por el retry de OpenAlex). No inventa información: si no hay
    ``response`` con status HTTP tipado y no es un timeout, devuelve ``None``.

    Args:
        exc: La excepción ``httpx.HTTPError`` capturada.

    Returns:
        ``RATE_LIMITED``/``UPSTREAM_TIMEOUT`` cuando se puede derivar,
        ``None`` en cualquier otro caso.
    """
    from bib2graph.service.errors import subcode_for_status

    response = getattr(exc, "response", None)
    if response is not None:
        status_code = getattr(response, "status_code", None)
        if status_code is not None:
            return subcode_for_status(int(status_code))
    if isinstance(exc, (httpx.TimeoutException, *_TRANSIENT_DISCONNECTS)):
        return "UPSTREAM_TIMEOUT"
    return None


def _rate_limit_fallback_message(exc: httpx.HTTPError) -> str:
    """Mensaje de fallback para un 429 crudo no traducido por el source (#306).

    Camino de defensa en profundidad: los métodos de ``OpenAlexSource`` con
    retry ya traducen un 429 agotado a ``NetworkError`` con un mensaje
    detallado (ver ``bib2graph.sources.openalex._build_rate_limit_message``).
    Este mensaje cubre el caso residual de un ``httpx.HTTPStatusError`` 429
    que llegue crudo hasta aquí (p. ej. un source de terceros sin retry
    propio) — nombra el error como rate-limit/cuota (no "conexión"), NO
    aconseja reintentar sin más, menciona ``Retry-After`` si vino, y sugiere
    reducir el alcance del forrajeo.

    Args:
        exc: La excepción ``httpx.HTTPError`` (se espera ``HTTPStatusError``
            con ``response.status_code == 429``).

    Returns:
        Mensaje humano accionable, sin "conexión" ni "reintenta" a secas.
    """
    response = getattr(exc, "response", None)
    retry_after = None
    if response is not None:
        retry_after = getattr(response, "headers", {}).get("Retry-After")

    msg = (
        "OpenAlex respondió 429 (Too Many Requests): rate-limit / cuota"
        " agotada. Evita reintentar en loop — la cuota es account-wide y"
        " se recupera en horas."
    )
    if retry_after:
        msg += f" OpenAlex indicó Retry-After: {retry_after}."
    msg += (
        " Espera el reset de cuota, o reduce el alcance de la consulta"
        " (menos papers por pedido)."
    )
    return msg
