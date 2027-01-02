"""cli.commands._seed_preview — ``b2g seed --preview``: calibrar antes de sembrar.

Dos niveles (ADR 0049 #287 → ADR 0067 D1):

- ``preview_seed_query``: traducción pura (sin red, sin store). Es lo que
  devuelve ``--preview --offline`` y el preview de un proveedor sin la
  capacidad ``preview_count``.
- ``measure_seed_query``: suma el universo (``meta.count``), el histograma por
  año, las ventanas "desde AÑO" y el top por citas, con dos requests baratas
  al proveedor. No abre el store ni transiciona la FSM.

``render_preview_human`` / ``render_batch_human`` pintan la salida humana.
El comando Click vive en ``seed.py``; aquí solo hay lógica testeable.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from bib2graph.cli._envelope import emit_human
from bib2graph.cli._errors import DataError, UsageError
from bib2graph.constants import DEFAULT_PROVIDER, Provider
from bib2graph.sources.equation import EquationSpec
from bib2graph.sources.registry import Capability, has, make_source, require

#: Años hacia atrás de las ventanas por defecto ("desde hace 10 y 5 años").
DEFAULT_WINDOW_SPANS: tuple[int, ...] = (10, 5)


def default_windows(today: datetime | None = None) -> list[int]:
    """Años de corte por defecto: hace 10 y hace 5 años (ascendente)."""
    year = (today or datetime.now(UTC)).year
    return sorted(year - span for span in DEFAULT_WINDOW_SPANS)


def parse_windows(raw: str | None) -> list[int]:
    """``"2016,2022"`` → ``[2016, 2022]``; ``None`` → ventanas por defecto.

    Raises:
        UsageError: Si algún valor no es un año entero.
    """
    if raw is None:
        return default_windows()
    try:
        years = sorted({int(p) for p in raw.split(",") if p.strip()})
    except ValueError as exc:
        raise UsageError(
            f"--windows espera años separados por coma (p. ej. 2016,2022); "
            f"se recibió {raw!r}."
        ) from exc
    if not years:
        raise UsageError("--windows no puede estar vacío (p. ej. 2016,2022).")
    return years


def window_counts(
    by_year: list[dict[str, int]], windows: list[int]
) -> list[dict[str, int]]:
    """Conteos "desde AÑO" (inclusive) a partir del histograma por año."""
    return [
        {
            "since": since,
            "count": sum(g["count"] for g in by_year if g["year"] >= since),
        }
        for since in windows
    ]


def windows_in_range(
    windows: list[int], min_year: int | None, max_year: int | None
) -> list[int]:
    """Solo las ventanas que dicen algo dentro de ``--min-year``/``--max-year``.

    "Desde 2022" con ``--max-year 2012`` da 0 siempre, y "desde 2005" con
    ``--min-year 2008`` repite el universo: ninguna informa, se omiten.
    """
    return [
        w
        for w in windows
        if (min_year is None or w > min_year) and (max_year is None or w <= max_year)
    ]


def preview_seed_query(
    equation: str,
    *,
    native: bool = False,
    exclude: list[str] | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    types: list[str] | None = None,
    languages: list[str] | None = None,
    provider: Provider = DEFAULT_PROVIDER,
) -> dict[str, Any]:
    """Traduce la ecuación a la query del proveedor SIN fetchear ni tocar el corpus.

    #287 fricción #2: la semántica AND de ``--equation`` era opaca hasta gastar
    la llamada. Función pura: solo traduce (``_translate``); no abre store ni
    hace red.

    Con un proveedor sin ``seed_filters`` (S2/DOAJ) la query se devuelve
    nativa y el ``translation_report`` declara "sin traducción"; los filtros
    (incluidos ``types``/``languages``) fallan antes (``DependencyError``).

    Returns:
        Dict con ``preview=True``, ``executed_query`` y ``translation_report``.

    Raises:
        DataError: Si la ecuación está vacía.
        DependencyError: Si el proveedor no soporta los filtros pedidos.
        UsageError: Si un tipo o idioma no tiene forma válida.
    """
    if not equation or not equation.strip():
        raise DataError("La ecuación de búsqueda no puede estar vacía.")

    require(provider, Capability.SEED)
    filters = (
        native
        or exclude
        or types
        or languages
        or min_year is not None
        or max_year is not None
    )
    if not has(provider, Capability.SEED_FILTERS):
        if filters:
            require(provider, Capability.SEED_FILTERS)
        # Reporte honesto por proveedor (query nativa, sin traducción WoS).
        if provider is Provider.DOAJ:
            from bib2graph.sources.doaj import TRANSLATION_REPORT_LINE
        else:
            from bib2graph.sources.semanticscholar import TRANSLATION_REPORT_LINE

        return {
            "preview": True,
            "executed_query": equation,
            "translation_report": [TRANSLATION_REPORT_LINE],
        }

    from bib2graph.sources.openalex import _translate

    try:
        executed_query, translation_report = _translate(
            equation,
            native=native,
            exclude=exclude,
            min_year=min_year,
            max_year=max_year,
            types=types,
            languages=languages,
        )
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    return {
        "preview": True,
        "executed_query": executed_query,
        "translation_report": translation_report,
    }


def _spec_filters(spec: EquationSpec) -> dict[str, Any]:
    return {
        "native": spec.native,
        "exclude": spec.exclude or None,
        "min_year": spec.min_year,
        "max_year": spec.max_year,
        "types": spec.types or None,
        "languages": spec.languages or None,
    }


def measure_seed_query(
    spec: EquationSpec,
    *,
    provider: Provider = DEFAULT_PROVIDER,
    windows: list[int] | None = None,
    offline: bool = False,
    email: str | None = None,
    transport: Any = None,
) -> dict[str, Any]:
    """Preview de una ecuación con universo, ventanas y top (ADR 0067 D1).

    Con ``offline=True`` o un proveedor sin ``preview_count`` devuelve la
    traducción pura con ``counted=False`` y un ``warning`` que dice por qué
    (no hay universo que reportar). La forma de ``data`` es la misma en ambos
    casos: ``universe``/``by_year``/``windows``/``top`` quedan vacíos.

    Returns:
        Dict con ``preview``, ``label``, ``executed_query``,
        ``translation_report``, ``counted``, ``universe``, ``by_year``,
        ``windows``, ``top``, ``max_results``, ``would_truncate`` y
        ``warnings``.
    """
    filters = _spec_filters(spec)
    data = preview_seed_query(spec.query, provider=provider, **filters)
    try:
        source = make_source(
            provider, email=email, transport=transport, max_results=spec.max_results
        )
    except ValueError as exc:  # max_results fuera de rango en S2/DOAJ
        raise UsageError(str(exc)) from exc
    max_results = int(source.max_results)
    data.update(
        {
            "label": spec.label,
            "counted": False,
            "universe": None,
            "by_year": [],
            "windows": [],
            "top": [],
            "max_results": max_results,
            "would_truncate": None,
            "warnings": [],
        }
    )
    if offline:
        data["warnings"].append(
            "--offline: solo se tradujo la ecuación; sin universo ni top."
        )
        return data
    if not has(provider, Capability.PREVIEW_COUNT):
        data["warnings"].append(
            f"El proveedor '{provider.value}' no declara 'preview_count': el preview "
            "solo traduce la ecuación (sin universo ni top). Mide el universo con "
            "--source openalex."
        )
        return data

    measured = source.preview(spec.query, **filters)
    universe = measured["universe"]
    data.update(
        {
            "counted": True,
            "universe": universe,
            "by_year": measured["by_year"],
            "windows": window_counts(
                measured["by_year"],
                windows_in_range(
                    windows or default_windows(), spec.min_year, spec.max_year
                ),
            ),
            "top": measured["top"],
            "would_truncate": (universe > max_results)
            if universe is not None
            else None,
        }
    )
    if universe is not None and universe > max_results:
        data["warnings"].append(
            f"El universo ({universe}) supera --max-results ({max_results}): sembrar "
            f"traería una muestra de {max_results}. Sube --max-results o acota la "
            "ecuación (--min-year, --type, --language, --exclude)."
        )
    return data


def render_preview_human(data: dict[str, Any], *, equation: bool = True) -> None:
    """Salida humana de un preview individual.

    ``equation=False`` (siembra por ``--authors``/``--institution``): no hay
    términos de búsqueda, así que no se explica la semántica AND.
    """
    emit_human(f"[preview] Query que se ejecutaría: {data['executed_query']}")
    if equation:
        emit_human(
            "[preview] Los términos van en AND: agregar términos reduce los "
            "resultados. No se sembró nada ni se tocó el corpus."
        )
    else:
        emit_human("[preview] No se sembró nada ni se tocó el corpus.")
    if data.get("counted"):
        emit_human(
            f"[preview] Universo (meta.count): {data['universe']} · "
            f"--max-results: {data['max_results']}"
        )
        if data["windows"]:
            emit_human(
                "[preview] Por ventana: "
                + " · ".join(
                    f"desde {w['since']}: {w['count']}" for w in data["windows"]
                )
            )
        if data["top"]:
            emit_human(f"[preview] Top {len(data['top'])} por citas:")
            for i, w in enumerate(data["top"], start=1):
                emit_human(
                    f"  {i:>2}. ({w.get('year')}, {w.get('cited_by_count')} citas, "
                    f"{w.get('language')}) {(w.get('title') or '')[:100]} — {w.get('id')}"
                )
    if data.get("translation_report"):
        emit_human("Advertencias de traducción:")
        for w in data["translation_report"]:
            emit_human(f"  - {w}")
    for w in data.get("warnings", []):
        emit_human(f"Advertencia: {w}")


def render_batch_human(items: list[dict[str, Any]]) -> None:
    """Salida humana de ``--preview --batch``: una línea por ecuación."""
    emit_human(f"[preview] {len(items)} ecuaciones (no se sembró nada).")
    width = max((len(str(it.get("label"))) for it in items), default=5)
    for it in items:
        if it.get("counted"):
            wins = "  ".join(f"{w['since']}+={w['count']}" for w in it["windows"])
            flag = "  (> --max-results)" if it.get("would_truncate") else ""
            emit_human(
                f"  {it.get('label')!s:<{width}}  T={it['universe']}  {wins}{flag}"
            )
        else:
            emit_human(f"  {it.get('label')!s:<{width}}  {it['executed_query']}")
