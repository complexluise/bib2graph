"""_text — UTF-8 robusto en la frontera de ingesta (G3-18, inventario 0.18.0).

Funciones puras, sin dependencias.  Dos problemas reales de Windows:

- **Archivos en cp1252.** Un ``.bib`` exportado por un gestor viejo o un CSV de
  curación guardado por Excel llegan en Windows-1252; leerlos como UTF-8
  revienta con ``UnicodeDecodeError``.  ``read_text_lenient`` prueba UTF-8 y,
  si falla, decodifica cp1252 y lo avisa.
- **Mojibake cp1252 en los textos.** Bytes 0x80-0x9F de cp1252 (comillas
  tipográficas, guiones) decodificados como latin-1 quedan como caracteres de
  control C1 (U+0093, U+0096) que rompen a los lectores UTF-8 estrictos y a
  las consolas; y los sustitutos sueltos (U+DC93, de ``surrogateescape``) ni
  siquiera se pueden codificar en UTF-8.  ``repair_text`` los convierte a su
  carácter real.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

#: Caracteres a reparar: control C1 o sustituto suelto (búsqueda en C, rápida).
_NEEDS_REPAIR = re.compile("[\\x80-\\x9f\\ud800-\\udfff]")
#: Rango de control C1: en texto real casi siempre es cp1252 leído como latin-1.
_C1 = range(0x80, 0xA0)
#: Sustitutos bajos de ``surrogateescape`` (un byte no decodificable).
_LOW_SURROGATES = range(0xDC80, 0xDD00)


def _cp1252_char(byte: int) -> str:
    """Carácter cp1252 del byte, o U+FFFD si cp1252 no lo define."""
    try:
        return bytes([byte]).decode("cp1252")
    except UnicodeDecodeError:
        return "�"


def repair_text(value: str | None) -> str | None:
    """Repara un texto con mojibake cp1252 o sustitutos sueltos (idempotente).

    - Carácter de control C1 (U+0080-U+009F) → el carácter cp1252 de ese byte
      (U+0096 → U+2013 en-dash, U+0092 → U+2019 comilla tipográfica).
    - Sustituto suelto de ``surrogateescape`` (U+DC80-U+DCFF) → el carácter
      cp1252 del byte original.
    - Cualquier otro sustituto suelto → U+FFFD.

    Args:
        value: Texto a reparar, o ``None``.

    Returns:
        El texto reparado (el mismo objeto si no había nada que reparar).
    """
    if not value or _NEEDS_REPAIR.search(value) is None:
        return value
    out: list[str] = []
    for c in value:
        code = ord(c)
        if code in _C1:
            out.append(_cp1252_char(code))
        elif code in _LOW_SURROGATES:
            out.append(_cp1252_char(code - 0xDC00))
        elif 0xD800 <= code <= 0xDFFF:
            out.append("�")
        else:
            out.append(c)
    return "".join(out)


def read_text_lenient(path: str | Path) -> tuple[str, str | None]:
    """Lee un archivo de texto como UTF-8 (con o sin BOM) o, si falla, cp1252.

    Args:
        path: Ruta al archivo.

    Returns:
        ``(texto, aviso)``: ``aviso`` es ``None`` si el archivo era UTF-8; si se
        tuvo que leer como cp1252, un mensaje accionable para el usuario.
    """
    raw = Path(path).read_bytes()
    try:
        return raw.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
        return text, (
            f"'{path}' no es UTF-8: se leyó como Windows-1252 (cp1252). "
            "Revisá acentos y comillas; para evitarlo, guardalo como UTF-8."
        )


def fold_text(value: str | None) -> str:
    """Forma de comparación insensible a mayúsculas y acentos (S-4, 0.18).

    ``casefold`` → NFKD → sin marcas combinantes → ``casefold`` otra vez (NFKD
    puede producir mayúsculas: ``"™"`` → ``"TM"``).  ``"Economía"`` y
    ``"ECONOMIA"`` quedan iguales; ``None`` da ``""``.
    """
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def text_contains(haystack: str | None, needle: str) -> bool:
    """``True`` si ``needle`` aparece en ``haystack`` ignorando mayúsculas y acentos.

    Es el criterio del selector ``--query`` (``read list``, ``curate
    accept|reject|tag``): ``"economia"`` encuentra ``"Economía circular"``.
    """
    return fold_text(needle) in fold_text(haystack)
