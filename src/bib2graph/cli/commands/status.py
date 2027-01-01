"""cli.commands.status — Subcomando ``b2g status``.

Expone el CycleState y los conteos por curation_status del corpus.
NO transiciona el CycleState.

R3: el mapa honesto del lazo (ADR 0016 enmendado).  Muestra:
- estado actual (CycleState),
- transiciones disponibles desde ese estado,
- ``curation_available``: accept/reject son acciones SIEMPRE-DISPONIBLES
  (curación transversal, NO transicionan el lazo),
- contador de ronda,
- conteos por curation_status.

QA 0.14.0 (hallazgo #2, ADR 0050 D1): las ecuaciones registradas en la tabla
lateral ``equations`` eran invisibles salvo inspeccionando la metadata del
``.arrow`` exportado. ``status`` ahora las expone (``data["equations"]`` en
JSON, sección "Ecuaciones registradas" en modo humano) sin agregar un verbo
nuevo (ADR 0037, poda a 10 verbos): es información de estado, no una acción.

#437 / ADR 0066: bloque ``health`` (salud y cobertura del corpus: % con
referencias/abstract/DOI, duplicados probables, % que aporta a cada red y
desglose por idioma), calculado con SQL agregado sobre el carril.

ADR 0029 (aditivo): el envelope incluye ``workspace`` con el workspace
resuelto (root, source) para que el agente sepa de dónde salió la biblioteca.
Mantiene ``schema="1"`` (campos nuevos son aditivos, no rompen agentes).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import click

from bib2graph.cli._envelope import build_envelope, emit, emit_human
from bib2graph.cli._errors import handle_errors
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
from bib2graph.constants import DEFAULT_PROVIDER, Provider
from bib2graph.cycle import CURATION_ACTIONS, available_transitions, next_best_action
from bib2graph.networks.facade import predict_build_preview
from bib2graph.service.reads import corpus_health
from bib2graph.sources.registry import Capability, has

# Función núcleo (testeable, sin Click)


def run_status(
    store_path: str | Path,
    provider: Provider | str = DEFAULT_PROVIDER,
    legacy_provider: Provider | str | None = None,
) -> dict[str, Any]:
    """Lee el CycleState, la ronda y los conteos del corpus del store.

    Consulta la última fila de ``loop_state_log`` y hace un GROUP BY sobre
    ``curation_status`` para obtener los conteos.  No transiciona el CycleState.

    R3 — mapa honesto del lazo:
    - ``transitions_available``: acciones de ciclo disponibles desde el estado
      actual, como verbos reales del CLI (re-sembrar = ``seed``; G2-23).
    - ``curation_available``: ``["accept", "reject"]`` SIEMPRE, porque la
      curación es transversal y no transiciona el lazo.  Antes de R3, este
      campo no existía y ``transitions_available`` nunca los listaba (bug).
    - ``round``: contador de ronda (0 = sin estado; 1 = primera ronda; 2+ = re-sembrados).

    ADR 0037 §(e) — campos aditivos (schema="1" intacto):
    - ``next_best_action``: único próximo comando recomendado (derivado del FSM).
    - ``readiness``: si el próximo paso va a dar fruto (preparación, no solo
      alcanzabilidad FSM).
    - ``build_preview``: por cada red proyectable, predice vacío/no-vacío ANTES
      de correr build (diagnóstico de red-vacía en status-time).

    ADR 0053 D2.3 — ``providers``: conteo ``{<carril>: <n_papers>}`` de TODO el
    store (un ``GROUP BY`` barato; no es una vista unificada ni carga carriles).
    Los demás campos (conteos, preview, readiness) son del carril ``provider``.

    Args:
        store_path: Ruta al archivo ``.duckdb``.
        provider: Carril sobre el que se informa (ADR 0053 D2.1).
        legacy_provider: Carril con el que se etiqueta un store v1 si abrirlo
            lo migra (``workspace.json.source``).  ``None`` = ``provider``.

    Returns:
        Dict con ``loop_state``, ``transitions_available``, ``curation_available``,
        ``round``, ``counts_by_status``, ``total_papers``, ``next_best_action``,
        ``readiness``, ``build_preview``, ``equations`` (lista de dicts con
        ``equation_id``, ``raw_query``, ``engine``, ``created_at``; ``[]`` si el
        store no tiene ecuaciones registradas, sin romper — hallazgo #2 QA 0.14.0)
        y ``health`` (panel de salud y cobertura, ``service.reads.corpus_health``;
        #437, ADR 0066).

    Raises:
        StoreError: Si el store está bloqueado.
    """
    # R5: open_store_readonly falla si el archivo no existe (no auto-crea).
    store = open_store_readonly(store_path, provider, legacy_provider or provider)

    loop_state = store.backend.loop_state()
    state_str = loop_state.value if loop_state is not None else None
    current_round = store.backend.loop_round()

    from bib2graph.constants import Col

    counts_table = store.backend.query(
        f"SELECT {Col.CURATION_STATUS.value}, COUNT(*) as cnt FROM corpus_lane GROUP BY 1"
    )
    counts: dict[str, int] = {}
    if len(counts_table) > 0:
        for row in counts_table.to_pylist():
            status = str(row[Col.CURATION_STATUS])
            counts[status] = int(row["cnt"])

    total = sum(counts.values())

    # Transiciones disponibles desde el dominio (cycle.py); re-sembrar = seed
    # cuando hay estado previo.
    transitions = available_transitions(loop_state)
    prov = Provider(provider)
    # Un proveedor sin grafo de citas (p. ej. DOAJ) no puede forrajear: no se
    # ofrece `chain` (daría exit 3). El FSM (cycle.py) queda puro; se filtra aquí.
    can_chain = has(prov, Capability.FORWARD) or has(prov, Capability.BACKWARD)
    if not can_chain:
        transitions = [t for t in transitions if t != "chain"]

    # Curación transversal: siempre disponible, nunca transiciona el lazo.
    curation = list(CURATION_ACTIONS)

    # #54: conteo de IDs backward observados pero no materializados.
    # El campo es aditivo (schema="1" intacto; campos nuevos no rompen agentes).
    referenced_not_fetched = store.backend.referenced_refs_count()

    # ADR 0037 §(e) — campos aditivos: next_best_action, readiness, build_preview.
    # Cargar el corpus para los conteos de columnas (predicados compartidos con
    # los proyectores → fuente única preview ↔ build).
    corpus = store.load()

    # next_best_action: derivado puramente del FSM (cycle.py).
    action = next_best_action(loop_state)
    if action == "chain" and not can_chain:
        action = "build"
    # C-7: un build sobre un carril vacío deja el lazo en BUILT sin nada que
    # leer; el paso útil es sembrar (ni "read" ni "build" mueven la aguja).
    if action == "read" and total == 0:
        action = "seed"

    build_prev = predict_build_preview(
        corpus,
        can_resolve=has(prov, Capability.RESOLVE_DOI),
        has_citations=can_chain,
    )

    # QA 0.14.0 (hallazgo #2, ADR 0050 D1): exponer las ecuaciones registradas
    # en la tabla lateral ``equations`` — hoy invisibles salvo en la metadata
    # del .arrow exportado. Se lee directo de ``load_equations()`` (no del
    # manifest reconstruido) para reflejar la tabla lateral tal cual está en
    # disco, independiente del fix del hallazgo #1.
    equations = [
        {
            "equation_id": eq["equation_id"],
            "raw_query": eq["raw_query"],
            "engine": eq["engine"],
            "created_at": eq["created_at"],
        }
        for eq in store.backend.load_equations()
    ]

    # readiness: si el próximo paso va a DAR FRUTO (no solo si está permitido).
    # Caso crítico "build": ready si al menos 1 red no sería vacía.
    # Caso "chain": ready si al menos 1 seed tiene source_id (necesario para
    #   el forrajeo en OpenAlex).  BibTeX sin --resolve → source_id=None en
    #   todos los seeds → chaining produce 0 papers nuevos (Nota 20, ADR 0037).
    if action == "build":
        all_empty = all(bool(item["would_be_empty"]) for item in build_prev)
        if all_empty:
            readiness: dict[str, Any] = {
                "ready": False,
                "reason": (
                    "Todas las redes proyectables saldrían vacías. "
                    "Revisa build_preview.fix_command para cada red."
                ),
            }
        else:
            readiness = {"ready": True, "reason": None}
    elif action == "chain":
        from bib2graph.constants import Col

        table_for_chain = corpus.to_arrow()
        rows_for_chain = table_for_chain.to_pylist()
        total_seeds_count = sum(1 for r in rows_for_chain if r.get(Col.IS_SEED))
        n_seeds_with_source = sum(
            1
            for r in rows_for_chain
            if r.get(Col.IS_SEED) and r.get(Col.SOURCE_ID) is not None
        )
        if total_seeds_count > 0 and n_seeds_with_source == 0:
            readiness = {
                "ready": False,
                "reason": (
                    f"0/{total_seeds_count} seeds tienen source_id: "
                    "ejecuta 'b2g hydrate' (busca cada paper por DOI en OpenAlex "
                    "y le pone source_id) para poder forrajear."
                ),
            }
        else:
            readiness = {"ready": True, "reason": None}
    else:
        readiness = {"ready": True, "reason": None}

    return {
        "loop_state": state_str,
        "transitions_available": transitions,
        "curation_available": curation,
        "round": current_round,
        "counts_by_status": counts,
        "total_papers": total,
        "providers": store.backend.lane_counts(),
        "referenced_not_fetched": referenced_not_fetched,
        "next_best_action": action,
        "readiness": readiness,
        "build_preview": build_prev,
        "equations": equations,
        # #437 / ADR 0066: panel de salud y cobertura (SQL agregado, aditivo).
        "health": corpus_health(store.backend),
    }


#: Idiomas que muestra el resumen humano (el JSON los trae todos).
_HEALTH_TOP_LANGUAGES = 5


def _preview_line(entry: dict[str, Any]) -> str:
    """Línea humana de una red del ``build_preview`` (sin ``→ None``, S-15)."""
    status_icon = "vacía" if entry["would_be_empty"] else "ok"
    line = f"  [{status_icon}] {entry['kind']}"
    if entry["would_be_empty"] and entry["reason"]:
        line += f" — {entry['reason']}"
        line += (
            f" → {entry['fix_command']}"
            if entry["fix_command"]
            else " (el proveedor del carril no trae ese dato)"
        )
    return line


def _emit_health(health: dict[str, Any]) -> None:
    """Resumen humano del bloque ``health`` (#437, ADR 0066)."""
    emit_human(f"Salud del corpus (scope {health['scope']}, {health['total']} papers):")
    emit_human(
        f"  con referencias {health['with_references']['pct']}% · "
        f"con abstract {health['with_abstract']['pct']}% · "
        f"con DOI {health['with_doi']['pct']}%"
    )
    dup = health["probable_duplicates"]
    if dup["groups"]:
        emit_human(
            f"  versiones probables del mismo trabajo: {dup['papers']} papers en "
            f"{dup['groups']} grupos ({dup['duplicates']} sobrantes) → revísalas con "
            f"`{dup['fix_command']}` y resuélvelas con `{dup['fix_command']} --apply`"
        )
    else:
        emit_human("  versiones probables del mismo trabajo: ninguna")
    nets = ", ".join(
        f"{kind} {m['pct']}%" + (" de semillas" if m.get("base") == "seeds" else "")
        for kind, m in health["networks"].items()
    )
    emit_human(f"  papers que aportan a cada red: {nets}")
    langs = health["by_language"]
    if langs:
        shown = " · ".join(
            f"{g['language'] or 'sin idioma'} {g['total']} "
            f"(refs {g['with_references']['pct']}%, "
            f"acoplamiento {g['in_bibliographic_coupling']['pct']}%)"
            for g in langs[:_HEALTH_TOP_LANGUAGES]
        )
        more = (
            f" · (+{len(langs) - _HEALTH_TOP_LANGUAGES} idiomas más)"
            if len(langs) > _HEALTH_TOP_LANGUAGES
            else ""
        )
        emit_human(f"  por idioma: {shown}{more}")


def _has_networks(networks_dir: Path) -> bool:
    """``True`` si ``networks/`` tiene al menos una red construida en disco."""
    if not networks_dir.is_dir():
        return False
    return any(
        (d / "network.graphml").exists() for d in networks_dir.iterdir() if d.is_dir()
    )


# Comando Click


@click.command("status")
@source_option
@json_option
@click.pass_context
@handle_errors("status")
def status_cmd(
    ctx: click.Context,
    source: str | None,
    json_output: bool,
) -> None:
    """Muestra el estado del lazo (CycleState) y conteos de curación.

    No transiciona el CycleState.

    El mapa del lazo incluye:
    - Estado actual y transiciones disponibles (verbos reales del CLI).
    - accept/reject como acciones siempre-disponibles (curación transversal).
    - Contador de ronda.
    - ADR 0029: workspace resuelto (root y fuente de resolución).
    """
    # ADR 0029: resolver workspace para obtener library_path + info de origen
    ws = resolve_workspace(ctx.obj)
    store_path = ws.library_path

    provider, origin = resolve_provider(source, ws)

    data = run_status(store_path, provider, ws.provider)

    data["workspace"] = workspace_echo(ws)
    data["provider"] = provider_echo(provider, origin)

    # ADR 0029 — aviso de staleness de la cache de redes.
    # Si networks/.corpus_hash existe y no coincide con el corpus vivo,
    # se emite un aviso accionable (no se regenera automáticamente).
    # ADR 0053 D2.3/R5: la cache es de UN carril (networks/.provider); se compara
    # contra el hash vivo de ESE carril, no del pedido, para evitar falsos stale.
    # R5: open_store_readonly para consistencia (no auto-crea ante typo;
    # mapea StoreLockedError → exit 5 vía el decorador @handle_errors).
    # ADR 0045 (#259): warning accionable si el workspace se resolvió por
    # walk-up implícito del cwd (source=="cwd").
    warnings: list[str] = list(workspace_walkup_warning(ws))
    from bib2graph.service.reads import networks_cache_staleness

    stale, sealed_lane = networks_cache_staleness(ws, provider)
    if stale and sealed_lane is not None:
        warnings.append(
            f"La cache de redes (networks/, carril '{sealed_lane.value}') está "
            "desactualizada: el corpus cambió desde el último build. Ejecuta "
            f"'b2g build --source {sealed_lane.value}' para regenerarla."
        )

    data["networks_cache_stale"] = stale
    # Carril de la red en disco (aditivo): networks/ guarda UN carril y el build
    # de otro la pisa.  Si el consultado no es el sellado, sus redes no están.
    data["networks_provider"] = sealed_lane.value if sealed_lane is not None else None
    queried_lane = Provider(provider)
    if (
        sealed_lane is not None
        and sealed_lane is not queried_lane
        and data["total_papers"] > 0
    ):
        warnings.append(
            f"networks/ tiene las redes del carril '{sealed_lane.value}' (el último "
            f"build); el carril consultado ('{queried_lane.value}') no tiene redes "
            "en disco (un build de otro carril las reemplaza). Ejecuta "
            f"'b2g build --source {queried_lane.value}' antes de leer o exportar "
            "sus redes."
        )

    # #433: un workspace restaurado (o con networks/ borrado) puede quedar en
    # BUILT sin redes en disco; "read" no tiene qué leer, el paso es build.
    if (
        data["next_best_action"] == "read"
        and data["total_papers"] > 0
        and not _has_networks(ws.networks_dir)
    ):
        data["next_best_action"] = "build"
        warnings.append(
            "El lazo está en BUILT pero networks/ no tiene redes (p. ej. tras "
            "'b2g snapshot restore'): ejecuta 'b2g build' para regenerarlas."
        )

    # ADR 0054 D2 paso 7: conflictos de curación de la migración v3→v4 que nadie
    # re-decidió desde entonces.
    _store_v4 = open_store_readonly(store_path, provider, ws.provider)
    try:
        v4_conflicts = _store_v4.backend.pending_v4_curation_conflicts()
        # ADR 0059 D2: la versión del store vive en store_meta, no en workspace.json.
        data["store_schema_version"] = _store_v4.backend.store_schema_version()
    finally:
        _store_v4.close()
    if v4_conflicts:
        shown = ", ".join(v4_conflicts[:10])
        more = f" (y {len(v4_conflicts) - 10} más)" if len(v4_conflicts) > 10 else ""
        warnings.append(
            "La migración del store a v4 (DOI canónico) juntó decisiones de "
            f"curación contradictorias en {len(v4_conflicts)} paper(s): {shown}{more}. "
            "Revísalos con 'b2g read show --id <id>' y re-decide con 'b2g curate'."
        )
    # Tope de 10 también en el envelope (ADR 0054); el total va aparte (aditivo).
    data["migration_v4_conflicts"] = v4_conflicts[:10]
    data["migration_v4_conflicts_total"] = len(v4_conflicts)

    if json_mode(json_output):
        envelope = build_envelope(
            command="status",
            ok=True,
            data=data,
            exit_code=0,
            warnings=warnings,
        )
        emit(envelope)
    else:
        state = data["loop_state"] or "INITIAL (sin estado)"
        round_str = f" (ronda {data['round']})" if data["round"] > 0 else ""
        emit_human(f"Estado del lazo: {state}{round_str}")
        emit_human(f"Total papers: {data['total_papers']}")
        emit_human(
            "Papers por proveedor: "
            + (
                ", ".join(f"{k}={v}" for k, v in data["providers"].items())
                or "(ninguno)"
            )
        )
        if data["counts_by_status"]:
            emit_human("Conteos por curation_status:")
            for status, cnt in sorted(data["counts_by_status"].items()):
                emit_human(f"  {status}: {cnt}")
        emit_human(
            f"Próximos pasos disponibles: {', '.join(data['transitions_available'])}"
        )
        emit_human(
            f"Curación (siempre disponible): {', '.join(data['curation_available'])}"
        )
        emit_human(
            f"Workspace: {data['workspace']['root']} (resuelto vía {data['workspace']['source']})"
        )
        emit_human(f"Versión del store: {data['store_schema_version']}")
        ref_count = data.get("referenced_not_fetched", 0)
        if ref_count > 0:
            emit_human(f"Referenciados sin materializar: {ref_count}")
        emit_human(f"Próximo mejor paso: b2g {data['next_best_action']}")
        readiness = data["readiness"]
        ready_str = (
            "listo" if readiness["ready"] else f"NO listo — {readiness['reason']}"
        )
        emit_human(f"Preparación: {ready_str}")
        build_preview = data.get("build_preview", [])
        if build_preview:
            emit_human("Preview de redes (si corrieras build ahora):")
            for entry in build_preview:
                emit_human(_preview_line(entry))
        equations = data.get("equations", [])
        emit_human(f"Ecuaciones registradas ({len(equations)}):")
        for eq in equations:
            raw_query = str(eq["raw_query"])
            recortado = raw_query if len(raw_query) <= 60 else raw_query[:57] + "..."
            emit_human(f"  {eq['equation_id']} · {recortado} · {eq['engine']}")
        _emit_health(data["health"])
        for w in warnings:
            print(f"AVISO: {w}", file=sys.stderr)
