"""sources.equation — ``EquationSpec`` y ``load_equation_spec``.

Define la capa declarativa de la ecuación de búsqueda (ADR 0030):
  - ``EquationSpec``: modelo Pydantic que empaqueta los parámetros de
    ``b2g seed`` en un YAML versionable (el artefacto "qué se busca").
  - ``load_equation_spec(path)``: carga y valida el YAML con la misma
    filosofía de errores accionables que ``load_specs`` en ``networks/spec.py``:
    YAML malformado → ``ValueError``; clave raíz ausente → ``ValueError``;
    campo desconocido / tipo incorrecto → ``ValueError`` citando archivo + campo.

Schema YAML (clave raíz ``equation:``, objeto — no lista):

    equation:
      query: '"unequal ecological exchange" OR "ecologically unequal exchange"'
      exclude:
        - "stock exchange"
      max_results: 150
      native: false
      min_year: 1990
      max_year: 2024
      types: [article, preprint]
      languages: [es, pt]
      label: pilar-instrumentos

Los campos mapean 1:1 a los argumentos de ``run_seed`` / ``OpenAlexSource.seed``.

Lote de ecuaciones (ADR 0067 D1): ``load_equation_batch(path)`` lee un TSV con
encabezado cuyas columnas son campos de ``EquationSpec`` (``query`` obligatoria),
para ``b2g seed --preview --batch``.

Ver ADR 0030 §Decisión (Schema de ``equation.yaml``) y ``networks/spec.py``
(precedente directo del patrón de loader).
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

# ADR 0067 D2: forma de los valores (no una lista cerrada: OpenAlex suma tipos).
_RE_TYPE = re.compile(r"^[a-z][a-z-]*$")
_RE_LANGUAGE = re.compile(r"^[a-z]{2}$")


def _split_values(values: list[str] | tuple[str, ...]) -> list[str]:
    """Aplana ``["a,b", "c|d"]`` → ``["a", "b", "c", "d"]`` (sin vacíos)."""
    out: list[str] = []
    for value in values:
        for part in re.split(r"[,|]", value):
            part = part.strip().lower()
            if part and part not in out:
                out.append(part)
    return out


def normalize_types(values: list[str] | tuple[str, ...]) -> list[str]:
    """Tipos de obra de OpenAlex normalizados (minúscula, sin duplicados).

    Acepta valores separados por coma o ``|`` (``"article,preprint"``).

    Raises:
        ValueError: Si un tipo no tiene forma de tipo de OpenAlex
            (``article``, ``book-chapter``…).
    """
    out = _split_values(values)
    bad = [t for t in out if not _RE_TYPE.match(t)]
    if bad:
        raise ValueError(
            f"Tipo(s) inválido(s): {', '.join(bad)}. Usa los tipos de obra de "
            "OpenAlex en minúscula (p. ej. article, preprint, book-chapter, review, "
            "dissertation, report)."
        )
    return out


def normalize_languages(values: list[str] | tuple[str, ...]) -> list[str]:
    """Idiomas ISO 639-1 normalizados (dos letras minúsculas, sin duplicados).

    Acepta valores separados por coma o ``|`` (``"es,pt"``).

    Raises:
        ValueError: Si un idioma no es un código ISO 639-1 de dos letras.
    """
    out = _split_values(values)
    bad = [x for x in out if not _RE_LANGUAGE.match(x)]
    if bad:
        raise ValueError(
            f"Idioma(s) inválido(s): {', '.join(bad)}. Usa códigos ISO 639-1 de "
            "dos letras (p. ej. es, pt, en)."
        )
    return out


class EquationSpec(BaseModel):
    """Configuración declarativa de una ecuación de búsqueda bibliográfica.

    ADR 0030: soporta carga desde YAML vía ``load_equation_spec``.

    ``extra="forbid"``: campos desconocidos en el YAML producen un error
    accionable en ``load_equation_spec`` (citando el campo problemático),
    en vez de ignorarse silenciosamente.

    Los campos mapean 1:1 a los argumentos de ``run_seed``
    (``equation`` → ``query``, ``exclude``, ``max_results``, ``native``,
    ``min_year``, ``max_year``).

    Args:
        query: Ecuación de búsqueda (WoS-style o nativa si ``native=True``).
            Campo requerido; no puede estar vacío.
        exclude: Términos a excluir del título/abstract (#30). Cada uno genera
            ``AND NOT title_and_abstract.search:"…"`` al filtro.
        max_results: Tope de resultados a traer de OpenAlex (#14). ``None``
            usa el default del source (200).
        native: Si es ``True``, pasa la ecuación cruda a OpenAlex sin traducción.
        min_year: Filtro de año mínimo (opcional).
        max_year: Filtro de año máximo (opcional).
        types: Tipos de obra de OpenAlex (``type:a|b``, ADR 0067 D2).
        languages: Idiomas ISO 639-1 (``language:es|pt``, ADR 0067 D2).
        label: Etiqueta del bloque (p. ej. un pilar de la investigación); se
            guarda en ``equations.label`` y agrupa ``read stats --group-by label``.
    """

    model_config = ConfigDict(extra="forbid")

    query: str
    exclude: list[str] = []
    max_results: int | None = None
    native: bool = False
    min_year: int | None = None
    max_year: int | None = None
    types: list[str] = []
    languages: list[str] = []
    label: str | None = None

    @field_validator("types")
    @classmethod
    def _check_types(cls, v: list[str]) -> list[str]:
        return normalize_types(v)

    @field_validator("languages")
    @classmethod
    def _check_languages(cls, v: list[str]) -> list[str]:
        return normalize_languages(v)

    @field_validator("label")
    @classmethod
    def _check_label(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v or None


def load_equation_spec(path: str | Path) -> EquationSpec:
    """Carga y valida una ``EquationSpec`` desde un archivo YAML.

    El documento YAML debe tener la clave raíz ``equation:`` con un objeto
    de campos (no una lista); la entrada se valida construyendo
    ``EquationSpec(**data["equation"])`` para reusar la validación Pydantic.

    Errores accionables (mismo patrón que ``load_specs`` en ``networks/spec.py``):
    - YAML malformado (sintaxis) → ``ValueError`` con el detalle del
      ``yaml.YAMLError``.
    - Clave raíz ``equation:`` ausente → ``ValueError`` accionable.
    - Campo desconocido / tipo incorrecto → ``ValueError`` citando el archivo
      y el campo problemático extraído del ``ValidationError`` de Pydantic.

    Args:
        path: Ruta al archivo YAML con la definición de la ecuación.

    Returns:
        ``EquationSpec`` validada con los parámetros de siembra.

    Raises:
        ValueError: Si el YAML está malformado, falta la clave ``equation:``,
            o la entrada no cumple el schema de ``EquationSpec``.
        FileNotFoundError: Si el archivo no existe.

    Ejemplo de YAML válido::

        equation:
          query: '"unequal exchange" OR "ecological debt"'
          exclude:
            - "stock exchange"
          max_results: 150
          native: false
    """
    import yaml  # importación perezosa — PyYAML es dependencia declarada del proyecto

    resolved = Path(path)

    try:
        raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"YAML malformado en '{resolved}': {exc}") from exc

    if not isinstance(raw, dict) or "equation" not in raw:
        raise ValueError(
            f"El archivo '{resolved}' debe tener una clave raíz 'equation:' "
            "con los parámetros de la ecuación de búsqueda."
        )

    entry = raw["equation"]
    if not isinstance(entry, dict):
        raise ValueError(
            f"La clave 'equation:' en '{resolved}' debe ser un objeto de campos, "
            f"pero se encontró: {type(entry).__name__}."
        )

    try:
        return EquationSpec(**entry)
    except ValidationError as exc:
        first_error = exc.errors()[0]
        field = ".".join(str(loc) for loc in first_error["loc"]) or "<root>"
        msg = first_error["msg"]
        raise ValueError(
            f"'{resolved}' — equation: campo '{field}': {msg}. "
            f"({len(exc.errors())} error(es) de validación en total)"
        ) from exc


# Columnas de lista del TSV de lote: los valores se separan con ``|``.
_BATCH_LIST_FIELDS = frozenset({"exclude", "types", "languages"})
_BATCH_EMPTY = frozenset({"", "-"})


def load_equation_batch(
    path: str | Path, defaults: dict[str, Any] | None = None
) -> list[EquationSpec]:
    """Carga un lote de ecuaciones desde un TSV (``seed --preview --batch``).

    ADR 0067 D1. Formato:

    - Primera línea no comentada = encabezado. Las columnas son campos de
      ``EquationSpec`` (``query`` obligatoria; ``label``, ``types``,
      ``languages``, ``min_year``, ``max_year``, ``exclude``, ``native``,
      ``max_results`` opcionales). Columna desconocida → error.
    - Líneas vacías o que empiezan con ``#`` se ignoran.
    - Celda vacía o ``-`` = no definida: se usa el valor de ``defaults`` (los
      flags del CLI) o el default del modelo.
    - Columnas de lista (``types``, ``languages``, ``exclude``): valores
      separados por ``|`` (``article|preprint``).
    - Sin ``label``, cada fila se etiqueta con su número de línea (``L<n>``).

    Args:
        path: Ruta al TSV.
        defaults: Valores por defecto para celdas no definidas.

    Returns:
        Lista de ``EquationSpec`` en el orden del archivo.

    Raises:
        FileNotFoundError: Si el archivo no existe.
        ValueError: Encabezado sin ``query``, columna desconocida, archivo sin
            filas o fila inválida (citando la línea y el campo).
    """
    resolved = Path(path)
    text = resolved.read_text(encoding="utf-8-sig")
    numbered = [
        (n, line)
        for n, line in enumerate(text.splitlines(), start=1)
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not numbered:
        raise ValueError(f"'{resolved}' no tiene encabezado ni ecuaciones.")

    header = [h.strip() for h in numbered[0][1].split("\t")]
    allowed = set(EquationSpec.model_fields)
    unknown = [h for h in header if h not in allowed]
    if unknown:
        raise ValueError(
            f"'{resolved}': columna(s) desconocida(s) {', '.join(unknown)}. "
            f"Columnas válidas: {', '.join(sorted(allowed))}."
        )
    if "query" not in header:
        raise ValueError(f"'{resolved}': el encabezado necesita la columna 'query'.")

    specs: list[EquationSpec] = []
    for lineno, line in numbered[1:]:
        cells = next(csv.reader([line], delimiter="\t", quoting=csv.QUOTE_NONE))
        row: dict[str, Any] = dict(defaults or {})
        for name, cell in zip(header, cells, strict=False):
            value = cell.strip()
            if value in _BATCH_EMPTY:
                continue
            row[name] = value.split("|") if name in _BATCH_LIST_FIELDS else value
        row.setdefault("label", f"L{lineno}")
        try:
            specs.append(EquationSpec(**row))
        except ValidationError as exc:
            first = exc.errors()[0]
            field = ".".join(str(loc) for loc in first["loc"]) or "<root>"
            raise ValueError(
                f"'{resolved}' línea {lineno}: campo '{field}': {first['msg']}."
            ) from exc
    if not specs:
        raise ValueError(f"'{resolved}' tiene encabezado pero ninguna ecuación.")
    return specs
