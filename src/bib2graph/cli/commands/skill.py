"""cli.commands.skill — Grupo noun-verb ``b2g skill`` (Epic #188, ADR 0046/#193, 0073).

Gestión de las skills vendidas de bib2graph para agentes de código.

  ``skill add``       — instala una skill en el directorio de skills del
                        ``--provider`` elegido (default ``claude-code``),
                        scope ``--user`` (default) o ``--project``. Con
                        ``--skill`` se elige cuál: ``bib2graph`` (default),
                        ``mapeo-estado-arte`` o ``all`` (ADR 0073).
  ``skill providers`` — lista los providers y las skills soportados
                        (introspección agente).

Skills vendidas (tabla ``_SKILLS``, ADR 0073):
  - ``bib2graph`` en ``src/bib2graph/skill/`` — solo markdown (forrajeo).
  - ``mapeo-estado-arte`` en ``src/bib2graph/skills/mapeo-estado-arte/`` —
    markdown + ``assets/*.yaml`` + scripts Python A-E (PEP 723) que ``add``
    **no ejecuta**: los corre el investigador con ``uv run``.

Se localizan vía ``importlib.resources.files("bib2graph")`` con fallback a la
ruta relativa a ``__file__`` (árbol de desarrollo).

Distribución agnóstica del proveedor (ADR 0046, enmienda al ADR 0039):
  El provider se modela como un **dato** (``_Provider``), no como ramas
  ``if provider == ...``. Cada provider fija su raíz de skills en scope
  ``--project``/``--user``; cada skill se instala en ``<raíz>/<nombre>``.
  La skill también es un dato (``_Skill``): agregar una es agregar una fila.

Flags de ``skill add``:
  --skill               Skill a instalar (``bib2graph`` default,
                        ``mapeo-estado-arte``, ``all``).
  --provider            Cliente destino (``claude-code`` default, ``opencode``).
  --user / --project     Scope de instalación (mutuamente excluyentes vía
                        ``flag_value``; default ``--user``).
  --force               Pisar el destino si ya existe.

Comportamiento (idempotente — contrato en ADR 0039/0046/0073 / API.md):
  - Destino no existe → instala.
  - Destino existe e **idéntico** a la versión vendida → **no-op**, exit 0, lo
    reporta (``already_present=True``). Re-correr el comando es seguro.
  - Destino existe y **difiere** (edición del usuario u otra versión), sin
    ``--force`` → ``UsageError`` (exit 1) que sugiere ``--force``. Con
    ``--skill all`` se verifica todo ANTES de copiar nada.
  - Con ``--force`` → pisa (``shutil.rmtree`` + ``shutil.copytree``).
  - **NO requiere workspace** (es comando meta global; no llama a
    ``resolve_workspace``).
  - Emite envelope ``--json`` ``schema="1"`` con ``install_path``, ``scope``,
    ``provider``, ``installed`` y ``already_present`` de la primera skill, y
    ``skills`` con el resultado de cada una (aditivo, ADR 0073).
  - Sin transición de FSM (operación transversal al lazo, como ``gui``).
  - **Version-lock (ADR 0039 M2, preservado por 0046/0073):** el ``--provider``
    cambia SOLO el destino; las skills siempre viajan en el wheel instalado,
    nunca se descargan de otra fuente.
"""

from __future__ import annotations

import filecmp
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click

from bib2graph.cli._envelope import build_envelope, emit, emit_human
from bib2graph.cli._errors import UsageError, handle_errors
from bib2graph.cli._options import json_mode, json_option

# Provider-como-dato (ADR 0046)


@dataclass(frozen=True)
class _Provider:
    """Un cliente de agentes soportado por ``skill add``.

    ``project_root``/``user_root_parts`` son la **raíz de skills** del cliente,
    RELATIVA al cwd y al home respectivamente; cada skill se instala en
    ``<raíz>/<nombre de la skill>`` (se resuelve en ``_resolve_dest``).
    """

    name: str
    project_root: Path
    user_root_parts: tuple[str, ...]  # partes relativas a Path.home()
    description: str


_PROVIDERS: dict[str, _Provider] = {
    "claude-code": _Provider(
        name="claude-code",
        project_root=Path(".claude") / "skills",
        user_root_parts=(".claude", "skills"),
        description="Claude Code (Anthropic) — .claude/skills/<skill>/ (default).",
    ),
    "opencode": _Provider(
        name="opencode",
        project_root=Path(".opencode") / "skills",
        user_root_parts=(".config", "opencode", "skills"),
        description=(
            "OpenCode — .opencode/skills/<skill>/. Comodidad: OpenCode ya lee "
            ".claude/skills/ de todos modos (mismo SKILL.md, sin transformación)."
        ),
    ),
}

DEFAULT_PROVIDER: str = "claude-code"


# Skill-como-dato (ADR 0073)


@dataclass(frozen=True)
class _Skill:
    """Una skill vendida en el wheel.

    ``package_parts`` es la ruta de su carpeta relativa al paquete
    ``bib2graph``; ``how_to`` es el resumen que ``skill add`` imprime para que
    un agente de cualquier proveedor sepa qué es y vaya al ``SKILL.md``.
    """

    name: str
    package_parts: tuple[str, ...]
    description: str
    how_to: str


_SKILLS: dict[str, _Skill] = {
    "bib2graph": _Skill(
        name="bib2graph",
        package_parts=("skill",),
        description="Forrajeo con b2g (entrevista + seed→chain→build→read). Solo markdown.",
        how_to=(
            "bib2graph entrevista al investigador y corre el ciclo de forrajeo "
            "seed→chain→build→read (one-shot o profundizando), priorizando "
            "candidatos por estructura de citación (determinista, sin IA). El "
            "SKILL.md trae la entrevista y cómo operar cada paso."
        ),
    ),
    "mapeo-estado-arte": _Skill(
        name="mapeo-estado-arte",
        package_parts=("skills", "mapeo-estado-arte"),
        description=(
            "Estado del arte riguroso por comunidades y tensiones sobre b2g. "
            "Markdown + assets + scripts Python A-E (se corren con uv run; "
            "dependencias en el extra [mapeo])."
        ),
        how_to=(
            "mapeo-estado-arte construye sobre el corpus de b2g una partición "
            "canónica con evidencia (gate que frena si el clustering es malo), "
            "muestreo estratificado, extracción de abstracts, síntesis PID+T y un "
            "reporte local md/html. Los scripts A-E se copian a la investigación "
            "y se corren con `uv run`. El SKILL.md trae el protocolo completo."
        ),
    ),
}

DEFAULT_SKILL: str = "bib2graph"
ALL_SKILLS: str = "all"


def _resolve_dest(
    provider: _Provider,
    scope: str,
    *,
    cwd: Path,
    home: Path,
    skill: str = DEFAULT_SKILL,
) -> Path:
    """Resuelve el directorio destino para ``(provider, scope, skill)``.

    Args:
        provider: Dato del provider elegido.
        scope: ``"user"`` o ``"project"``.
        cwd: Directorio de trabajo (para scope ``"project"``).
        home: Directorio home (para scope ``"user"``).
        skill: Nombre de la skill (subcarpeta bajo la raíz de skills).

    Returns:
        Ruta absoluta al directorio destino de instalación.
    """
    if scope == "user":
        return home.joinpath(*provider.user_root_parts, skill)
    return cwd / provider.project_root / skill


# Helpers internos


def _locate_skill_source(skill: str = DEFAULT_SKILL) -> Path:
    """Localiza el directorio de una skill vendida en el paquete instalado.

    Intenta primero con ``importlib.resources.files`` (funciona en editable
    install y en wheel instalado).  Si no existe o falla, usa un fallback
    relativo a ``__file__`` (árbol de desarrollo).

    Args:
        skill: Nombre de la skill (clave de ``_SKILLS``).

    Returns:
        Path al directorio de la skill (contiene ``SKILL.md``).

    Raises:
        RuntimeError: Si no se puede localizar el directorio en ninguna de
            las dos rutas intentadas.
    """
    import importlib.resources as _res

    parts = _SKILLS[skill].package_parts

    # Primario: importlib.resources — funciona tanto en editable install
    # (apunta a src/bib2graph/) como en wheel instalado.
    try:
        skill_dir = Path(str(_res.files("bib2graph"))).joinpath(*parts)
        if skill_dir.exists() and (skill_dir / "SKILL.md").exists():
            return skill_dir
    except Exception:
        pass

    # Fallback: árbol de fuentes relativo a este archivo.
    # Ruta: cli/commands/skill.py → cli/ → bib2graph/ → <parts>
    fallback = Path(__file__).parent.parent.parent.joinpath(*parts)
    if fallback.exists() and (fallback / "SKILL.md").exists():
        return fallback

    raise RuntimeError(
        f"No se puede localizar el directorio de la skill vendida '{skill}'. "
        "Verifica que el paquete bib2graph esté instalado correctamente "
        f"(src/bib2graph/{'/'.join(parts)}/ debe contener SKILL.md)."
    )


def _ignored(name: str) -> bool:
    """Artefactos locales que nunca forman parte de la skill vendida."""
    return name == "__pycache__" or name.endswith((".pyc", ".pyo"))


def _trees_identical(a: Path, b: Path) -> bool:
    """True si ``a`` y ``b`` tienen los mismos archivos con idéntico contenido.

    Comparación **por contenido** (``shallow=False``), recursiva. Si difiere
    cualquier archivo, falta o sobra alguno, devuelve ``False``. Es la base de
    la idempotencia: ``skill add`` es no-op solo si lo instalado coincide
    exactamente con la versión vendida. Se ignoran ``__pycache__``/``*.pyc``
    (los genera correr los scripts de la skill, no son edición del usuario).
    """
    cmp = filecmp.dircmp(str(a), str(b), ignore=["__pycache__"])
    left_only = [n for n in cmp.left_only if not _ignored(n)]
    right_only = [n for n in cmp.right_only if not _ignored(n)]
    if left_only or right_only or cmp.funny_files:
        return False
    common = [n for n in cmp.common_files if not _ignored(n)]
    _, mismatch, errors = filecmp.cmpfiles(str(a), str(b), common, shallow=False)
    if mismatch or errors:
        return False
    return all(_trees_identical(a / sub, b / sub) for sub in cmp.common_dirs)


def _build_result(
    dest: Path,
    scope: str,
    provider: str,
    skill: str,
    *,
    installed: bool,
    already_present: bool,
) -> dict[str, Any]:
    """Arma el dict de resultado de ``skill add`` para una skill.

    Incluye las rutas que un agente necesita para **leer** la skill —``skill_md``
    y ``reference_dir``— y el resumen ``how_to``, de modo que un agente agnóstico
    al proveedor pueda auto-onboardearse desde la salida ``--json`` sin depender
    del mecanismo de descubrimiento de Claude Code.
    """
    return {
        "skill": skill,
        "install_path": str(dest),
        "scope": scope,
        "provider": provider,
        "installed": installed,
        "already_present": already_present,
        "skill_md": str(dest / "SKILL.md"),
        "reference_dir": str(dest / "reference"),
        "how_to": _SKILLS[skill].how_to,
    }


def _expand_skills(skill: str) -> list[str]:
    """``all`` → todas las skills (en el orden de ``_SKILLS``); si no, ``[skill]``."""
    if skill == ALL_SKILLS:
        return list(_SKILLS)
    if skill not in _SKILLS:
        raise UsageError(
            f"Skill '{skill}' no existe. "
            f"Skills disponibles: {sorted(_SKILLS)} (o '{ALL_SKILLS}'). "
            "Ejecuta `b2g skill providers` para ver la lista completa."
        )
    return [skill]


def run_skill_add(
    *,
    scope: str,
    force: bool,
    provider: str = DEFAULT_PROVIDER,
    skill: str = DEFAULT_SKILL,
    cwd: Path | None = None,
    home: Path | None = None,
) -> dict[str, Any]:
    """Instala una o varias skills vendidas en el directorio de skills del provider.

    Args:
        scope: ``"user"`` (instala en la raíz global del provider) o
               ``"project"`` (instala en ``<cwd>/<project_root del provider>``).
        force: Si ``True``, pisa el destino si ya existe.
        provider: Cliente destino (``"claude-code"`` default, ``"opencode"``).
            Ver ``_PROVIDERS`` (ADR 0046).
        skill: Skill a instalar: ``"bib2graph"`` (default),
            ``"mapeo-estado-arte"`` o ``"all"`` (ADR 0073).
        cwd: Directorio de trabajo para el scope ``"project"`` (inyectable
             en tests; default: ``Path.cwd()``).
        home: Directorio home para el scope ``"user"`` (inyectable en tests;
              default: ``Path.home()``).

    Returns:
        Dict con los campos de la PRIMERA skill instalada —``skill``,
        ``install_path``, ``scope``, ``provider``, ``installed`` (``True`` si
        copió/pisó, ``False`` si fue no-op), ``already_present``, ``skill_md``,
        ``reference_dir``, ``how_to``— y ``skills``: la lista con ese mismo
        dict para cada skill (una sola salvo ``skill="all"``).

    Raises:
        UsageError: Si ``provider`` o ``skill`` no están soportados, o si algún
            destino existe, **difiere** de la versión vendida y
            ``force=False`` (en ese caso no se copia nada).
        RuntimeError: Si no se puede localizar el directorio de una skill.
    """
    if provider not in _PROVIDERS:
        raise UsageError(
            f"Provider '{provider}' no soportado. "
            f"Providers disponibles: {sorted(_PROVIDERS)}. "
            "Ejecuta `b2g skill providers` para ver la lista completa."
        )
    names = _expand_skills(skill)

    effective_home = home if home is not None else Path.home()
    effective_cwd = cwd if cwd is not None else Path.cwd()
    provider_data = _PROVIDERS[provider]

    # 1. Planificar y validar TODO antes de escribir (atomicidad con --skill all).
    plan: list[tuple[str, Path, Path, bool]] = []  # (skill, source, dest, idéntico)
    for name in names:
        dest = _resolve_dest(
            provider_data, scope, cwd=effective_cwd, home=effective_home, skill=name
        )
        source = _locate_skill_source(name)
        identical = dest.exists() and _trees_identical(source, dest)
        if dest.exists() and not identical and not force:
            raise UsageError(
                f"El destino ya existe y difiere de la versión vendida: {dest}. "
                "Usa --force para pisar la instalación existente."
            )
        plan.append((name, source, dest, identical))

    # 2. Ejecutar.
    results: list[dict[str, Any]] = []
    for name, source, dest, identical in plan:
        if identical:
            results.append(
                _build_result(
                    dest, scope, provider, name, installed=False, already_present=True
                )
            )
            continue
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            source, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
        results.append(
            _build_result(
                dest, scope, provider, name, installed=True, already_present=False
            )
        )

    return {**results[0], "skills": results}


def run_skill_providers() -> dict[str, Any]:
    """Enumera los providers y las skills soportados por ``skill add``.

    Comando meta introspectable (ADR 0046 #193, ADR 0073): un agente puede
    descubrir qué clientes puede targetear y qué skills puede instalar sin
    leer el código ni la documentación.

    Returns:
        Dict con ``providers``: lista de dicts ``{name, default, description,
        project_root, user_root, skills_root_project, skills_root_user}``
        (``project_root``/``user_root`` = destino de la skill default, como
        antes de ADR 0073), ``default_provider``, ``skills`` (lista de
        ``{name, default, description}``) y ``default_skill``.
    """
    providers = []
    for name, data in _PROVIDERS.items():
        project = str(data.project_root).replace("\\", "/")
        user = "~/" + "/".join(data.user_root_parts)
        providers.append(
            {
                "name": name,
                "default": name == DEFAULT_PROVIDER,
                "description": data.description,
                "project_root": f"{project}/{DEFAULT_SKILL}",
                "user_root": f"{user}/{DEFAULT_SKILL}",
                "skills_root_project": project,
                "skills_root_user": user,
            }
        )
    skills = [
        {
            "name": s.name,
            "default": s.name == DEFAULT_SKILL,
            "description": s.description,
        }
        for s in _SKILLS.values()
    ]
    return {
        "providers": providers,
        "default_provider": DEFAULT_PROVIDER,
        "skills": skills,
        "default_skill": DEFAULT_SKILL,
    }


# Grupo raíz


@click.group("skill", invoke_without_command=True)
@click.pass_context
def skill_grp(ctx: click.Context) -> None:
    """Gestión de las skills de bib2graph para agentes de código.

    Subcomandos: add, providers.

    \b
    Qué se instala: la skill bib2graph (default) es SOLO texto markdown
    (SKILL.md + reference/*.md) que le enseña al agente a usar el CLI b2g.
    No hay código ejecutable, scripts, hooks ni dependencias; add solo copia
    esos archivos (vendidos en el wheel, sin descargas) al directorio de
    skills del cliente. La skill mapeo-estado-arte (--skill) trae además
    assets YAML y scripts Python A-E: add NO los ejecuta; los corre el
    investigador con uv run (dependencias en el extra [mapeo]).
    Audítalas antes con:
    python -c "import bib2graph,pathlib;print(pathlib.Path(bib2graph.__file__).parent)"

    Ejemplos:
        b2g skill add
        b2g skill add --project
        b2g skill add --skill mapeo-estado-arte
        b2g skill add --skill all
        b2g skill add --provider opencode
        b2g skill add --force
        b2g skill providers
    """
    ctx.ensure_object(dict)
    # Click 8.4: no_args_is_help=True en grupos termina con exit 2.
    # Usamos invoke_without_command=True + check manual para exit 0 correcto.
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


# skill add


@skill_grp.command("add")
@click.option(
    "--skill",
    "skill",
    type=click.Choice([*_SKILLS, ALL_SKILLS]),
    default=DEFAULT_SKILL,
    show_default=True,
    help="Skill a instalar: bib2graph, mapeo-estado-arte o all (ADR 0073).",
)
@click.option(
    "--provider",
    "provider",
    type=click.Choice(sorted(_PROVIDERS)),
    default=DEFAULT_PROVIDER,
    show_default=True,
    help="Cliente destino de la instalación (ADR 0046).",
)
@click.option(
    "--user",
    "scope",
    flag_value="user",
    default=True,
    help="Instala la skill en la raíz global del provider (default).",
)
@click.option(
    "--project",
    "scope",
    flag_value="project",
    help="Instala la skill en <cwd>/<ruta de proyecto del provider>.",
)
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="Pisar el destino si ya existe.",
)
@json_option
@click.pass_context
@handle_errors("skill add")
def add_cmd(
    ctx: click.Context,
    skill: str,
    provider: str,
    scope: str,
    force: bool,
    json_output: bool,
) -> None:
    """Instala una skill de bib2graph en el directorio de skills del provider.

    Por defecto instala la skill ``bib2graph`` con el provider ``claude-code``
    en ~/.claude/skills/bib2graph/ (scope --user). Con --project instala en
    <cwd>/.claude/skills/<skill>/. Con --provider opencode instala en la
    ruta nativa de OpenCode (.opencode/skills/<skill>/). Con
    --skill mapeo-estado-arte instala la skill de estado del arte; con
    --skill all, ambas.

    Es idempotente: si la versión vendida ya está instalada, no hace nada y lo
    reporta. Si el destino existe pero difiere, use --force para pisarlo.

    La skill bib2graph es solo markdown; mapeo-estado-arte trae además scripts
    Python que add no ejecuta. Se copian tal cual desde el wheel instalado.
    """
    data = run_skill_add(scope=scope, force=force, provider=provider, skill=skill)

    if json_mode(json_output):
        envelope = build_envelope(
            command="skill add",
            ok=True,
            data=data,
            exit_code=0,
        )
        emit(envelope)
        return

    # Salida explícita y agnóstica al proveedor: dónde quedó cada skill, qué
    # hace a grandes rasgos, y la instrucción de leerla (cualquier agente, no
    # solo Claude Code, puede auto-onboardearse así).
    for i, item in enumerate(data["skills"]):
        if i:
            emit_human("")
        estado = (
            "Skill ya instalada (versión vendida)"
            if item["already_present"]
            else "Skill instalada"
        )
        emit_human(
            f"{estado} {item['skill']} ({item['provider']}) en: {item['install_path']}\n"
            "\n"
            "Qué hace (a grandes rasgos):\n"
            f"  {item['how_to']}\n"
            "\n"
            "Agente (cualquier proveedor): lee este archivo para operarla →\n"
            f"  {item['skill_md']}"
        )
        if item["skill"] == DEFAULT_SKILL:
            emit_human(f"  (marco teórico en {item['reference_dir']}/ciclo.md)")
        else:
            emit_human(f"  (detalle de método en {item['reference_dir']}/)")


# skill providers


@skill_grp.command("providers")
@json_option
@handle_errors("skill providers")
def providers_cmd(json_output: bool) -> None:
    """Lista los providers y las skills soportados por ``skill add``.

    Comando meta e introspectable (ADR 0046 #193, ADR 0073): no requiere
    workspace ni transiciona FSM.
    """
    data = run_skill_providers()

    if json_mode(json_output):
        envelope = build_envelope(
            command="skill providers",
            ok=True,
            data=data,
            exit_code=0,
        )
        emit(envelope)
    else:
        emit_human(f"Providers soportados ({len(data['providers'])}):")
        for p in data["providers"]:
            marca = " (default)" if p["default"] else ""
            emit_human(f"  {p['name']}{marca}")
            emit_human(f"    project: {p['skills_root_project']}/<skill>")
            emit_human(f"    user:    {p['skills_root_user']}/<skill>")
            emit_human(f"    {p['description']}")
        emit_human(f"\nSkills vendidas ({len(data['skills'])}; --skill):")
        for s in data["skills"]:
            marca = " (default)" if s["default"] else ""
            emit_human(f"  {s['name']}{marca}")
            emit_human(f"    {s['description']}")
