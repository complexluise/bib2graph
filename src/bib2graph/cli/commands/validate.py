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
            f"Schema del corpus inválido: {exc}. Verificá la integridad del store."
        ) from exc

    issues: list[str] = []
    warnings: list[str] = []
    rows = table.to_pylist()

    # #337: rechazar no borra. Las inconsistencias de contenido (id/título
    # nulos) en papers ``rejected`` se reportan como advertencia, no error:
    # el investigador ya los descartó. El resto (status inválido) sigue siendo
    # error: un status fuera de dominio no puede ser "rejected" por definición.
    def _split(label: str, pred: Any) -> None:
        bad = [(i, r) for i, r in enumerate(rows) if pred(r)]
        live = [
            i for i, r in bad if r.get(Col.CURATION_STATUS) != CurationStatus.REJECTED
        ]
        rej = [
            i for i, r in bad if r.get(Col.CURATION_STATUS) == CurationStatus.REJECTED
        ]
        if live:
            issues.append(f"{len(live)} papers {label} (filas: {live[:5]}...)")
        if rej:
            warnings.append(
                f"{len(rej)} papers rechazados {label} (filas: {rej[:5]}...); "
                "no se tratan como error"
            )

    _split("con id nulo", lambda r: not r.get(Col.ID))
    _split("sin título", lambda r: not r.get(Col.TITLE))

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
