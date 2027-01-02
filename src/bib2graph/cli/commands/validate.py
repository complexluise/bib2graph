"""cli.commands.validate — Subcomando ``b2g validate``.

Valida el schema del store y la consistencia del corpus.
Exit 0: válido. Exit 2: datos inválidos. Exit 5: store corrupto/bloqueado.
NO transiciona el CycleState.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click

from bib2graph.cli._envelope import build_envelope, emit, emit_human
from bib2graph.cli._errors import DataError, StoreError, handle_errors
from bib2graph.cli._options import (
    json_mode,
    json_option,
    provider_echo,
    resolve_provider,
    source_option,
)
from bib2graph.cli._store import (
    open_store_readonly,
    resolve_workspace,
    workspace_echo,
    workspace_walkup_warning,
)
from bib2graph.constants import DEFAULT_PROVIDER, Col, CurationStatus, Provider

#: Cuántos ids se listan en un issue/warning de ``validate`` antes de cortar.
_ID_PREVIEW = 10
#: Cuántos ids lleva como máximo el comando de arreglo sugerido (#456 C-6).
_FIX_MAX_IDS = 50


def _preview(ids: list[str]) -> str:
    """Los primeros ``_ID_PREVIEW`` ids, con ``…`` y el resto contado si hay más."""
    shown = ", ".join(ids[:_ID_PREVIEW])
    rest = len(ids) - _ID_PREVIEW
    return f"{shown}, … (+{rest})" if rest > 0 else shown


def run_validate(
    store_path: str | Path,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
) -> dict[str, Any]:
    """Valida el schema del store y la consistencia del corpus.

    Abre el store, exporta la tabla Arrow y valida con ``validate_table``.
    Verifica que todos los papers tengan ``id`` no nulo y ``title`` no nulo.

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        provider: Carril que se valida (ADR 0053 D2.1).
        legacy_provider: Carril con el que se etiqueta un store v1 si abrirlo
            lo migra (``workspace.json.source``).  ``None`` = ``provider``.

    Returns:
        Dict con ``valid``, ``total_papers``, ``issues`` (lista de problemas) y
        ``warnings`` (inconsistencias en papers ``rejected``, no bloqueantes).

    Raises:
        DataError: Si el schema es inválido o hay inconsistencias.
        StoreError: Si el store está bloqueado o corrupto.
    """
    from bib2graph.schemas import SchemaError, validate_table

    # R5: open_store_readonly falla si el archivo no existe (no auto-crea).
    store = open_store_readonly(store_path, provider, legacy_provider or provider)

    try:
        corpus = store.load()
        table = corpus.to_arrow()
    except SchemaError as exc:
        raise DataError(
            f"Schema inválido en el store: {exc}. "
            "El store puede estar corrupto o ser de una versión incompatible."
        ) from exc
    except Exception as exc:
        exc_class = type(exc).__name__
        if "Schema" in exc_class or "Arrow" in exc_class:
            raise DataError(f"Error de schema: {exc}") from exc
        raise StoreError(
            f"Error al leer el store: {exc}. El archivo puede estar corrupto."
        ) from exc

    try:
        validate_table(table)
    except SchemaError as exc:
        raise DataError(
            f"Schema del corpus inválido: {exc}. Verifica la integridad del store."
        ) from exc

    issues: list[str] = []
    warnings: list[str] = []
    rows = table.to_pylist()

    # #337: rechazar no borra. Las inconsistencias de contenido (id/título
    # nulos) en papers ``rejected`` se reportan como advertencia, no error:
    # el investigador ya los descartó. El resto (status inválido) sigue siendo
    # error: un status fuera de dominio no puede ser "rejected" por definición.
    # #456 C-6: se informan ids (no índices de fila) y, para los vivos, el
    # comando que los lleva al caso "rechazado" (advertencia, exit 0).
    lane = Provider(provider).value

    def _where(group: list[tuple[int, dict[str, Any]]], by_id: bool) -> str:
        if by_id:
            return f"ids: {_preview([str(r.get(Col.ID)) for _, r in group])}"
        return f"filas: {[i for i, _ in group][:5]}..."

    def _split(label: str, pred: Any, *, by_id: bool) -> None:
        bad = [(i, r) for i, r in enumerate(rows) if pred(r)]
        live = [
            (i, r)
            for i, r in bad
            if r.get(Col.CURATION_STATUS) != CurationStatus.REJECTED
        ]
        rej = [
            (i, r)
            for i, r in bad
            if r.get(Col.CURATION_STATUS) == CurationStatus.REJECTED
        ]
        if live:
            issue = f"{len(live)} papers {label} ({_where(live, by_id)})"
            if by_id:
                ids = [str(r.get(Col.ID)) for _, r in live][:_FIX_MAX_IDS]
                issue += (
                    "; si no sirven, recházalos (quedan como advertencia): "
                    f"b2g curate reject --source {lane} "
                    + " ".join(f"--ids {i}" for i in ids)
                )
                if len(live) > _FIX_MAX_IDS:
                    issue += (
                        f" (primeros {_FIX_MAX_IDS}; repite validate para el resto)"
                    )
            issues.append(issue)
        if rej:
            warnings.append(
                f"{len(rej)} papers rechazados {label} ({_where(rej, by_id)}); "
                "no se tratan como error"
            )

    _split("con id nulo", lambda r: not r.get(Col.ID), by_id=False)
    _split("sin título", lambda r: not r.get(Col.TITLE), by_id=True)

    _valid_statuses = {
        CurationStatus.CANDIDATE,
        CurationStatus.ACCEPTED,
        CurationStatus.REJECTED,
    }
    invalid_status = [
        r.get(Col.ID) for r in rows if r.get(Col.CURATION_STATUS) not in _valid_statuses
    ]
    if invalid_status:
        issues.append(f"{len(invalid_status)} papers con curation_status inválido")

    if issues:
        raise DataError(
            "Inconsistencias detectadas en el corpus:\n"
            + "\n".join(f"  - {issue}" for issue in issues)
        )

    return {
        "valid": True,
        "total_papers": len(table),
        "issues": [],
        "warnings": warnings,
    }


@click.command("validate")
@source_option
@json_option
@click.pass_context
@handle_errors("validate")
def validate_cmd(
    ctx: click.Context,
    source: str | None,
    json_output: bool,
) -> None:
    """Valida el schema y consistencia del store.

    Exit 0: válido. Exit 2: datos inválidos. Exit 5: store corrupto.
    """
    ws = resolve_workspace(ctx.obj)
    provider, origin = resolve_provider(source, ws)
    data = run_validate(ws.library_path, provider, ws.provider)

    # ADR 0045 (#259): eco de workspace + warning accionable en walk-up.
    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    if json_mode(json_output):
        envelope = build_envelope(
            command="validate",
            ok=True,
            data=data,
            exit_code=0,
            warnings=(list(data.get("warnings", [])) + workspace_walkup_warning(ws))
            or None,
        )
        emit(envelope)
    else:
        emit_human(f"Store válido. Total papers: {data['total_papers']}")
        for w in data.get("warnings", []):
            emit_human(f"Advertencia: {w}")
