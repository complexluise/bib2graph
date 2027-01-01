"""service.dedup — ``curate dedup``: versiones del mismo trabajo (#441, ADR 0070).

Capa de servicios neutral: sin ``print``, ``sys.exit`` ni Click.  El agrupado
vive en el núcleo (``preprocessors.dedup.group_work_versions``); este módulo
solo lee el carril, arma el informe y, con ``apply=True``, rechaza las
versiones no canónicas con la nota ``duplicado_de:<id canónico>`` en el
``source`` del evento de provenance.

``decided_at`` lo inyecta el llamador (R2/ADR 0017).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from bib2graph.constants import DEFAULT_PROVIDER, Col, CurationStatus, Provider
from bib2graph.preprocessors.dedup import group_work_versions, is_preprint
from bib2graph.service.curate import _open_writable
from bib2graph.service.errors import DataError

#: Prefijo del ``source`` del evento de rechazo: ``dedup:duplicado_de:<id>``.
DEDUP_SOURCE_PREFIX = "dedup:duplicado_de:"

DEFAULT_DEDUP_THRESHOLD = 0.90
DEFAULT_DEDUP_YEAR_WINDOW = 1


def _paper_view(row: dict[str, Any]) -> dict[str, Any]:
    """Lo que el curador necesita ver de cada versión para decidir."""
    authors = row.get(Col.AUTHORS_RAW) or []
    return {
        "id": str(row[Col.ID]),
        "title": row.get(Col.TITLE),
        "year": row.get(Col.YEAR),
        "first_author": authors[0] if authors else None,
        "doi": row.get(Col.DOI),
        "venue": row.get(Col.SOURCE),
        "has_abstract": bool(row.get(Col.ABSTRACT)),
        "preprint": is_preprint(row),
        "curation_status": row.get(Col.CURATION_STATUS),
    }


def dedup_versions(
    store_path: str | Path,
    *,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
    threshold: float = DEFAULT_DEDUP_THRESHOLD,
    year_window: int = DEFAULT_DEDUP_YEAR_WINDOW,
    apply: bool = False,
    by: str = "cli",
    decided_at: datetime | None = None,
) -> dict[str, Any]:
    """Detecta (y opcionalmente rechaza) versiones del mismo trabajo.

    Agrupa los papers **no rechazados** del carril con
    ``group_work_versions`` (título difuso + apellido del primer autor + año
    ±``year_window``).  En cada grupo se conserva la versión publicada con DOI
    y abstract (ver ADR 0070 D3).  Sin ``apply`` no escribe nada (preview).
    Con ``apply`` rechaza las demás versiones con
    ``source = "dedup:duplicado_de:<canónico>"``; el canónico no se toca.
    Idempotente: una segunda corrida ya no ve los rechazados.

    Args:
        store_path: Ruta al ``library.duckdb``.
        provider: Carril sobre el que se opera.
        legacy_provider: Carril de un store v1 que se migre al abrirlo.
        threshold: Similitud mínima de títulos en ``[0, 1]``.
        year_window: Diferencia máxima de años entre versiones.
        apply: ``True`` rechaza los duplicados; ``False`` solo informa.
        by: Identificador de quien decide.
        decided_at: Timestamp inyectado por el llamador (R2/ADR 0017).

    Returns:
        Dict con ``mode`` (``preview``/``apply``), ``threshold``,
        ``year_window``, ``papers_considered``, ``groups_count``,
        ``duplicates_count``, ``rejected_count`` (0 en preview) y ``groups``
        (lista de ``{canonical, duplicates}`` con la vista de cada paper).

    Raises:
        DataError: Si ``threshold``/``year_window`` son inválidos.
        StoreError: Si el store está bloqueado.
    """
    if not 0.0 <= threshold <= 1.0:
        raise DataError(f"--threshold debe estar entre 0 y 1; se recibió {threshold}.")
    if year_window < 0:
        raise DataError(f"--year-window debe ser >= 0; se recibió {year_window}.")

    updated_backend_close = None
    store = _open_writable(Path(store_path), provider, legacy_provider)
    try:
        corpus = store.load()
        rows = [
            r
            for r in corpus.to_arrow().to_pylist()
            if r.get(Col.CURATION_STATUS) != CurationStatus.REJECTED
        ]
        groups = group_work_versions(rows, threshold=threshold, year_window=year_window)

        rejected = 0
        if apply and groups:
            updated = corpus
            for g in groups:
                updated = updated.reject(
                    list(g.duplicates),
                    by=by,
                    decided_at=decided_at,
                    source=f"{DEDUP_SOURCE_PREFIX}{g.canonical}",
                )
                rejected += len(g.duplicates)
            updated_backend_close = getattr(updated._backend, "close", None)
            store.persist(updated)
    finally:
        if updated_backend_close is not None:
            updated_backend_close()
        store.close()

    by_id = {str(r[Col.ID]): r for r in rows}
    return {
        "mode": "apply" if apply else "preview",
        "threshold": threshold,
        "year_window": year_window,
        "papers_considered": len(rows),
        "groups_count": len(groups),
        "duplicates_count": sum(len(g.duplicates) for g in groups),
        "rejected_count": rejected,
        "groups": [
            {
                "canonical": _paper_view(by_id[g.canonical]),
                "duplicates": [_paper_view(by_id[d]) for d in g.duplicates],
            }
            for g in groups
        ],
    }
