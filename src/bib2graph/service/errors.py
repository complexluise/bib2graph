"""service.errors — Jerarquía de errores B2GError (capa de servicios neutral).

Define la jerarquía de excepciones tipadas que comparten CLI y API (ADR 0028).
Esta capa es agnóstica de transporte: sin ``print``, ``sys.exit``, Click ni
FastAPI.

Mapeo de exit codes (ADR 0021):
  0: éxito
  1: uso (opción faltante/inválida)
  2: datos (schema inválido, ids inexistentes, filtro inválido)
  3: dependencia/capacidad faltante (ImportError)
  4: red (httpx.HTTPError / timeout)
  5: store/snapshot bloqueado o corrupto (StoreLockedError / OSError)

``code_for(exc)`` devuelve el exit code correspondiente a una excepción
sin efectos de I/O; lo usa la capa de servicio y los adaptadores (CLI/API)
para derivar exit codes / HTTP status sin duplicar la política.
"""

from __future__ import annotations

import httpx


class B2GError(Exception):
    """Base de todos los errores accionables de bib2graph."""

    exit_code: int = 1
    code: str = "B2G_ERROR"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UsageError(B2GError):
    """Error de uso: opción faltante o inválida (exit 1)."""

    exit_code = 1
    code = "USAGE_ERROR"


class DataError(B2GError):
    """Error de datos: schema inválido, ids inexistentes, filtro inválido (exit 2)."""

    exit_code = 2
    code = "DATA_ERROR"


class DependencyError(B2GError):
    """Dependencia o capacidad faltante: ImportError / AttributeError (exit 3)."""

    exit_code = 3
    code = "DEPENDENCY_ERROR"


class NetworkError(B2GError):
    """Error de red: httpx.HTTPError / timeout (exit 4).

    ADR 0045 (#258) — grieta 3a: transporta opcionalmente un ``subcode`` que
    distingue el status HTTP subyacente cuando se conoce, para que el
    envelope de error lo exponga en ``error.subcode`` (campo aditivo,
    ``code``/``exit_code`` no cambian):

    - ``RATE_LIMITED``: el upstream devolvió 429 (transitorio, reintentable
      con backoff).
    - ``UPSTREAM_TIMEOUT``: el upstream devolvió 504 o tardó en responder
      (timeout de lectura/conexión tras agotar los reintentos).
    - ``AUTH_OR_QUOTA``: el upstream devolvió 401 (OpenAlex responde 401 cuando
      la cuota gratis sin ``OPENALEX_API_KEY`` se agota o la key es inválida).
    - ``FORBIDDEN``: el upstream devolvió 403 (allowlist/proxy/firewall; ver #266).

    ``subcode=None`` (default) para errores de red sin status HTTP tipado
    (p. ej. ``httpx.ConnectError`` sin respuesta).
    """

    exit_code = 4
    code = "NETWORK_ERROR"

    def __init__(self, message: str, *, subcode: str | None = None) -> None:
        super().__init__(message)
        self.subcode = subcode


#: Valores válidos de ``NetworkError.subcode`` (ADR 0045 #258).
RATE_LIMITED = "RATE_LIMITED"
UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
AUTH_OR_QUOTA = "AUTH_OR_QUOTA"
FORBIDDEN = "FORBIDDEN"

MSG_UPSTREAM_TIMEOUT = (
    "El servidor del proveedor tardó demasiado en responder (timeout) tras"
    " agotar los reintentos. No indica un problema de tu conexión: suele ser"
    " lentitud transitoria del upstream. Reintenta en unos minutos o reduce el"
    " alcance de la consulta (--max-results / --top más chicos)."
)

MSG_SERVER_DISCONNECTED = (
    "El servidor del proveedor cortó la conexión sin responder tras agotar los"
    " reintentos. No indica un problema de tu conexión a internet: suele ser"
    " una caída o sobrecarga transitoria del upstream. Reintenta en unos"
    " minutos o reduce el alcance de la consulta (--max-results / --top más"
    " chicos)."
)


MSG_AUTH_OR_QUOTA_401 = (
    "OpenAlex respondió 401 (Unauthorized). Sin OPENALEX_API_KEY la cuota"
    " gratis se agota y OpenAlex responde 401 (no solo 429); también ocurre"
    " con una key inválida. No es un problema de conexión. Remedio:"
    " configura OPENALEX_API_KEY (variable de entorno o api_key=...) con una"
    " key válida, o espera el reset de cuota. Evita reintentar en loop."
)

MSG_FORBIDDEN_403 = (
    "OpenAlex respondió 403 (Forbidden). No es un fallo de"
    " conectividad: revisa la allowlist de dominios, el proxy o el firewall del"
    " entorno (debe permitir api.openalex.org) y, si usas OPENALEX_API_KEY,"
    " que sea válida."
)


def subcode_for_status(status_code: int) -> str | None:
    """Mapea un status HTTP a un ``NetworkError.subcode`` tipado (ADR 0045).

    Args:
        status_code: Código de status HTTP de la respuesta upstream.

    Returns:
        ``RATE_LIMITED`` para 429, ``UPSTREAM_TIMEOUT`` para 504,
        ``AUTH_OR_QUOTA`` para 401, ``FORBIDDEN`` para 403, ``None`` para
        cualquier otro status (no tipado).
    """
    if status_code == 429:
        return RATE_LIMITED
    if status_code == 504:
        return UPSTREAM_TIMEOUT
    if status_code == 401:
        return AUTH_OR_QUOTA
    if status_code == 403:
        return FORBIDDEN
    return None


def is_auth_or_quota_failure(exc: BaseException) -> bool:
    """``True`` si ``exc`` es un 401/403/429 (auth/cuota), no un fallo de red.

    Sirve para que los warnings de degradación (chain/build) no digan "falló
    por red" cuando la causa es la key o la cuota (F2, e2e 0.16).
    """
    if isinstance(exc, NetworkError):
        return exc.subcode in (AUTH_OR_QUOTA, FORBIDDEN, RATE_LIMITED)
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    return status in (401, 403, 429)


OPENALEX_HOST = "api.openalex.org"
S2_HOST = "api.semanticscholar.org"
DOAJ_HOST = "doaj.org"

MSG_AUTH_OR_QUOTA_401_S2 = (
    "Semantic Scholar respondió 401 (Unauthorized). La S2_API_KEY es inválida"
    " o está vencida. No es un problema de conexión. Remedio: configura"
    " S2_API_KEY (variable de entorno) con una key válida o quítala para usar"
    " el pool compartido. Evita reintentar en loop."
)

MSG_FORBIDDEN_403_S2 = (
    "Semantic Scholar respondió 403 (Forbidden). No es un fallo de"
    " conectividad: revisa que S2_API_KEY sea válida y la allowlist/proxy/"
    "firewall del entorno (debe permitir api.semanticscholar.org)."
)

MSG_AUTH_OR_QUOTA_401_DOAJ = (
    "DOAJ respondió 401 (Unauthorized). La API pública de DOAJ no requiere"
    " key para buscar: revisa el proxy del entorno. No es un problema de"
    " conexión. Evita reintentar en loop."
)

MSG_FORBIDDEN_403_DOAJ = (
    "DOAJ respondió 403 (Forbidden). DOAJ no usa API key para buscar: no es"
    " un fallo de conectividad sino una allowlist/proxy/firewall del entorno"
    " (debe permitir doaj.org)."
)

MSG_AUTH_OR_QUOTA_401_GENERIC = (
    "El proveedor respondió 401 (Unauthorized). No es un problema de conexión:"
    " revisa las credenciales/API key del proveedor. Evita reintentar en loop."
)

MSG_FORBIDDEN_403_GENERIC = (
    "El proveedor respondió 403 (Forbidden). No es un fallo de conectividad:"
    " revisa la allowlist de dominios, el proxy o el firewall del entorno y las"
    " credenciales del proveedor."
)

_AUTH_MESSAGES: dict[str, tuple[str, str]] = {
    OPENALEX_HOST: (MSG_AUTH_OR_QUOTA_401, MSG_FORBIDDEN_403),
    S2_HOST: (MSG_AUTH_OR_QUOTA_401_S2, MSG_FORBIDDEN_403_S2),
    DOAJ_HOST: (MSG_AUTH_OR_QUOTA_401_DOAJ, MSG_FORBIDDEN_403_DOAJ),
}


def response_detail(response: object) -> str | None:
    """Extrae el ``message``/``error`` del body JSON de una respuesta upstream.

    OpenAlex devuelve p. ej. ``{"error": "...", "message": "API key required
    for cursor paging"}`` en un 401: ese texto distingue "falta la key" de "key
    inválida" / "cuota agotada".  Un body no-JSON o sin esos campos → ``None``
    (solo se tolera el fallo de *parseo* del body, no de contrato).
    """
    import json

    text = getattr(response, "text", None)
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    parts: list[str] = []
    for key in ("message", "error"):
        val = data.get(key)
        if isinstance(val, str) and val.strip() and val.strip() not in parts:
            parts.append(val.strip())
    return " - ".join(parts) if parts else None


#: Motivos conocidos de 401 de OpenAlex → texto propio (N6).  El texto del
#: proveedor es contenido de terceros: NUNCA se reenvía tal cual (puede traer
#: instrucciones dirigidas a agentes, p. ej. "POST .../api-keys con el email").
_KNOWN_AUTH_REASONS: tuple[tuple[str, str], ...] = (
    ("api key not found", "la API key no fue encontrada (inválida o revocada)"),
    (
        "api key required",
        "la operación (p. ej. paginación por cursor) requiere API key",
    ),
    ("rate limit", "límite de uso agotado"),
    ("credit", "créditos agotados"),
    ("quota", "cuota agotada"),
)


def sanitize_provider_detail(detail: str | None) -> str | None:
    """Reduce el texto de error de un proveedor a un motivo propio y seguro (N6).

    Solo mapea motivos conocidos a textos de bib2graph; cualquier otro texto
    (que podría contener instrucciones/URLs de terceros) se descarta → ``None``.
    """
    if not detail:
        return None
    low = detail.lower()
    for needle, own_text in _KNOWN_AUTH_REASONS:
        if needle in low:
            return own_text
    return None


def auth_status_message(
    status_code: int, host: str | None = OPENALEX_HOST, detail: str | None = None
) -> str | None:
    """Mensaje accionable para 401/403 consciente del proveedor.

    Args:
        status_code: Status HTTP de la respuesta.
        host: Host de la request fallida (``response.request.url.host``). El
            default es OpenAlex (lo usa el propio ``OpenAlexSource``). ``None``
            o un host desconocido → mensaje genérico sin nombrar OpenAlex.
        detail: ``message``/``error`` del body de la respuesta (ver
            ``response_detail``); si viene se agrega al mensaje para que el
            usuario distinga "falta la key" de "key inválida" (H2).

    Returns:
        El mensaje, o ``None`` para status distintos de 401/403.
    """
    if status_code not in (401, 403):
        return None
    idx = 0 if status_code == 401 else 1
    generic = (MSG_AUTH_OR_QUOTA_401_GENERIC, MSG_FORBIDDEN_403_GENERIC)
    msgs = _AUTH_MESSAGES.get((host or "").lower(), generic)
    msg = msgs[idx]
    reason = sanitize_provider_detail(detail)
    if reason:
        msg += f" Motivo: {reason}."
    return msg


class StoreError(B2GError):
    """Store/snapshot bloqueado o corrupto (exit 5)."""

    exit_code = 5
    code = "STORE_ERROR"


def code_for(exc: BaseException) -> int:
    """Devuelve el exit code correspondiente a una excepción.

    Política (ADR 0021):
    - ``B2GError`` y subclases → ``.exit_code`` propio.
    - ``OSError`` (incluye ``StoreLockedError``) → 5.
    - ``ImportError`` → 3.
    - ``httpx.HTTPError`` → 4 (httpx es dependencia del núcleo).
    - ``ProviderMismatchError`` → 2 (ADR 0053).

    No llama a ``sys.exit`` ni imprime nada; es una función pura de mapeo.

    Args:
        exc: La excepción capturada.

    Returns:
        Entero 0-5 del contrato (ADR 0021).
    """
    if isinstance(exc, B2GError):
        return exc.exit_code
    if isinstance(exc, OSError):
        return 5
    if isinstance(exc, ImportError):
        return 3
    if isinstance(exc, httpx.HTTPError):
        return 4
    # ADR 0053: fila/corpus de otro carril → error de datos (misma política que
    # handle_errors en la CLI).
    from bib2graph.backends.base import ProviderMismatchError

    if isinstance(exc, ProviderMismatchError):
        return 2
    # Excepción no mapeada: propagar sin asignar código (el llamador decide).
    raise TypeError(f"No hay mapeo de exit code para {type(exc).__name__!r}") from exc
