"""Tests del comando ``b2g skill add`` (Epic #188).

Casos cubiertos:

Registro en el CLI:
  1. ``skill`` aparece en ``b2g --help``.
  2. ``skill add`` aparece en ``b2g skill --help``.

Instalación por scope:
  3. ``skill add --user`` escribe SKILL.md + reference/ciclo.md bajo
     ``<home>/.claude/skills/bib2graph/``.
  4. ``skill add --project`` escribe SKILL.md bajo
     ``<cwd>/.claude/skills/bib2graph/``.

Comportamiento de --force:
  5. Sin ``--force`` sobre destino existente → exit ≠ 0 + mensaje accionable.
  6. Con ``--force`` sobre destino existente → pisa y sale con exit 0.

Default scope:
  7. Sin flag de scope → comportamiento idéntico a ``--user``.

Envelope JSON:
  8. ``skill add --json`` emite envelope ``schema="1"`` válido en stdout
     (parseable, una sola línea).

Sin workspace:
  9. Corre OK en un directorio sin ``workspace.json``.

Version-lock (load-bearing):
  10. ``importlib.resources.files("bib2graph") / "skill" / "SKILL.md"``
      existe y es legible — garantiza que skill == paquete.

Anti-drift (load-bearing — sostiene la promesa central):
  11. Parsea el SKILL.md vendido, extrae todos los comandos invocados con
      prefijo ``b2g ``, y verifica que cada top-level y cada subcomando
      mencionado existen en el grupo ``b2g``.  Si SKILL.md menciona un
      verbo que el CLI no expone, este test falla.

Filosofía (AGENTS.md): se testea la FUNCIÓN detrás del comando cuando es
posible; CliRunner solo donde hay integración necesaria.
Marcador: ``unit`` (sin red ni DuckDB; operaciones de filesystem en tmp_path).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from bib2graph.cli import b2g
from bib2graph.cli.commands.skill import run_skill_add

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Fixtures compartidas
# ---------------------------------------------------------------------------


@pytest.fixture()
def runner() -> CliRunner:
    """CliRunner (Click 8.2+ separa stdout/stderr por defecto)."""
    return CliRunner()


# ---------------------------------------------------------------------------
# 1. Registro: skill en b2g --help
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_aparece_en_b2g_help(runner: CliRunner) -> None:
    """``skill`` aparece listado en ``b2g --help``."""
    result = runner.invoke(b2g, ["--help"])
    assert result.exit_code == 0, f"b2g --help falló: {result.output!r}"
    assert "skill" in result.output, (
        "El grupo 'skill' no aparece en b2g --help. "
        "Verificá que skill_grp esté registrado en cli/__init__.py."
    )


# ---------------------------------------------------------------------------
# 2. Registro: skill add en b2g skill --help
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_aparece_en_skill_help(runner: CliRunner) -> None:
    """``skill add`` aparece listado en ``b2g skill --help``."""
    result = runner.invoke(b2g, ["skill", "--help"])
    assert result.exit_code == 0, f"b2g skill --help falló: {result.output!r}"
    assert "add" in result.output, "El subcomando 'add' no aparece en b2g skill --help."


# ---------------------------------------------------------------------------
# 3. Instalación --user
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_user_copia_archivos(tmp_path: Path) -> None:
    """``skill add --user`` copia SKILL.md + reference/ciclo.md bajo <home>/.claude/."""
    data = run_skill_add(scope="user", force=False, home=tmp_path)

    assert data["scope"] == "user"
    install_path = Path(data["install_path"])
    assert install_path == tmp_path / ".claude" / "skills" / "bib2graph"

    skill_md = install_path / "SKILL.md"
    ciclo_md = install_path / "reference" / "ciclo.md"

    assert skill_md.exists(), f"SKILL.md no fue copiado a {skill_md}"
    assert skill_md.stat().st_size > 0, "SKILL.md está vacío"
    assert ciclo_md.exists(), f"reference/ciclo.md no fue copiado a {ciclo_md}"


@pytest.mark.unit
def test_skill_add_user_via_cli(tmp_path: Path, runner: CliRunner) -> None:
    """``b2g skill add --user`` escribe SKILL.md bajo <tmp>/.claude/... (CliRunner)."""
    with patch.object(Path, "home", return_value=tmp_path):
        result = runner.invoke(b2g, ["skill", "add", "--user"], catch_exceptions=False)

    assert result.exit_code == 0, (
        f"Falló con exit {result.exit_code}: {result.output!r}"
    )
    skill_md = tmp_path / ".claude" / "skills" / "bib2graph" / "SKILL.md"
    assert skill_md.exists(), f"SKILL.md no fue instalado en {skill_md}"


# ---------------------------------------------------------------------------
# 4. Instalación --project
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_project_copia_archivos(tmp_path: Path) -> None:
    """``skill add --project`` copia SKILL.md bajo <cwd>/.claude/skills/bib2graph/."""
    data = run_skill_add(scope="project", force=False, cwd=tmp_path)

    assert data["scope"] == "project"
    install_path = Path(data["install_path"])
    assert install_path == tmp_path / ".claude" / "skills" / "bib2graph"

    skill_md = install_path / "SKILL.md"
    assert skill_md.exists(), f"SKILL.md no fue copiado a {skill_md}"


@pytest.mark.unit
def test_skill_add_project_via_cli(tmp_path: Path, runner: CliRunner) -> None:
    """``b2g skill add --project`` escribe SKILL.md bajo <cwd>/.claude/... (CliRunner)."""
    with patch.object(Path, "cwd", return_value=tmp_path):
        result = runner.invoke(
            b2g, ["skill", "add", "--project"], catch_exceptions=False
        )

    assert result.exit_code == 0, (
        f"Falló con exit {result.exit_code}: {result.output!r}"
    )
    skill_md = tmp_path / ".claude" / "skills" / "bib2graph" / "SKILL.md"
    assert skill_md.exists(), f"SKILL.md no fue instalado en {skill_md}"


# ---------------------------------------------------------------------------
# 5. Sin --force sobre destino existente → error accionable
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_idempotente_noop(tmp_path: Path) -> None:
    """Re-correr con la versión vendida ya instalada → no-op (idempotente).

    Contrato ADR 0039 / API.md: sin --force, si ya está la versión vendida,
    no hace nada y lo reporta (no falla).
    """
    d1 = run_skill_add(scope="user", force=False, home=tmp_path)
    assert d1["installed"] is True
    assert d1["already_present"] is False

    d2 = run_skill_add(scope="user", force=False, home=tmp_path)
    assert d2["installed"] is False, "Re-correr idéntico debe ser no-op."
    assert d2["already_present"] is True
    assert d2["install_path"] == d1["install_path"]


@pytest.mark.unit
def test_skill_add_sin_force_destino_difiere_falla(tmp_path: Path) -> None:
    """Sin --force, si el destino existe y DIFIERE de la vendida → UsageError."""
    from bib2graph.cli._errors import UsageError

    # Primera instalación
    run_skill_add(scope="user", force=False, home=tmp_path)

    # Ensuciar la instalación para que difiera de la versión vendida
    installed = tmp_path / ".claude" / "skills" / "bib2graph" / "SKILL.md"
    installed.write_text(
        installed.read_text(encoding="utf-8") + "\n<!-- EDITADO -->\n",
        encoding="utf-8",
    )

    # Segunda instalación sin --force sobre destino divergente → debe fallar
    with pytest.raises(UsageError) as exc_info:
        run_skill_add(scope="user", force=False, home=tmp_path)

    assert "--force" in str(exc_info.value), (
        "El mensaje de error debe sugerir --force. "
        f"Mensaje obtenido: {exc_info.value!r}"
    )


@pytest.mark.unit
def test_skill_add_sin_force_via_cli_exit_no_cero(
    tmp_path: Path, runner: CliRunner
) -> None:
    """``b2g skill add`` sin --force sobre destino divergente → exit ≠ 0."""
    # Primera instalación OK
    with patch.object(Path, "home", return_value=tmp_path):
        r1 = runner.invoke(b2g, ["skill", "add", "--user"])
    assert r1.exit_code == 0

    # Ensuciar la instalación para que difiera
    installed = tmp_path / ".claude" / "skills" / "bib2graph" / "SKILL.md"
    installed.write_text(
        installed.read_text(encoding="utf-8") + "\n<!-- EDIT -->\n",
        encoding="utf-8",
    )

    # Segunda invocación sin --force → error
    with patch.object(Path, "home", return_value=tmp_path):
        r2 = runner.invoke(b2g, ["skill", "add", "--user"])
    assert r2.exit_code != 0, (
        "Se esperaba exit ≠ 0 cuando el destino difiere y no se pasa --force."
    )
    assert "--force" in r2.output or "--force" in (r2.stderr or ""), (
        "El mensaje de error no sugiere --force."
    )


# ---------------------------------------------------------------------------
# 6. Con --force sobre destino existente → pisa OK
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_force_pisa_destino(tmp_path: Path) -> None:
    """Con --force, pisa un destino divergente y restaura la versión vendida."""
    # Primera instalación
    run_skill_add(scope="user", force=False, home=tmp_path)
    install_path = tmp_path / ".claude" / "skills" / "bib2graph"
    skill_md = install_path / "SKILL.md"
    vendored = skill_md.read_text(encoding="utf-8")

    # Ensuciar la instalación
    skill_md.write_text(vendored + "\n<!-- JUNK -->\n", encoding="utf-8")

    # --force pisa → restaura exactamente la versión vendida
    data = run_skill_add(scope="user", force=True, home=tmp_path)
    assert data["installed"] is True
    assert Path(data["install_path"]).exists()
    assert skill_md.read_text(encoding="utf-8") == vendored, (
        "--force debe restaurar la versión vendida (sin restos de la edición)."
    )


@pytest.mark.unit
def test_skill_add_force_via_cli(tmp_path: Path, runner: CliRunner) -> None:
    """``b2g skill add --force`` pisa el destino y sale con exit 0 (CliRunner)."""
    # Primera instalación
    with patch.object(Path, "home", return_value=tmp_path):
        r1 = runner.invoke(b2g, ["skill", "add", "--user"])
    assert r1.exit_code == 0

    # Segunda con --force → debe salir 0
    with patch.object(Path, "home", return_value=tmp_path):
        r2 = runner.invoke(b2g, ["skill", "add", "--user", "--force"])
    assert r2.exit_code == 0, (
        f"--force debería pisar OK, pero falló con exit {r2.exit_code}: {r2.output!r}"
    )


# ---------------------------------------------------------------------------
# 7. Default scope → --user
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_default_scope_es_user(tmp_path: Path) -> None:
    """Sin flag de scope, run_skill_add usa scope='user' por defecto."""
    # Verificamos llamando la función directamente con scope="user"
    data_user = run_skill_add(scope="user", force=False, home=tmp_path)

    # Y llamando vía CLI sin flag de scope (usando patch de home)
    home2 = tmp_path / "home2"
    home2.mkdir()
    with patch.object(Path, "home", return_value=home2):
        runner = CliRunner()
        result = runner.invoke(b2g, ["skill", "add"], catch_exceptions=False)

    assert result.exit_code == 0
    # Debe instalar en home2/.claude/skills/bib2graph/ (scope user por defecto)
    expected = home2 / ".claude" / "skills" / "bib2graph" / "SKILL.md"
    assert expected.exists(), (
        f"El default scope no fue 'user': SKILL.md no encontrado en {expected}. "
        "Verificá que --user tenga default=True en el comando add."
    )
    # El path de data_user tampoco debe coincidir con project
    assert ".claude/skills" in data_user["install_path"].replace("\\", "/")


# ---------------------------------------------------------------------------
# 8. Envelope --json
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_json_envelope_valido(tmp_path: Path, runner: CliRunner) -> None:
    """``skill add --json`` emite envelope schema='1' válido en stdout (1 sola línea)."""
    with patch.object(Path, "home", return_value=tmp_path):
        result = runner.invoke(
            b2g, ["skill", "add", "--user", "--json"], catch_exceptions=False
        )

    assert result.exit_code == 0, f"Falló: {result.output!r}"

    # stdout debe tener exactamente una línea no vacía
    lines = [ln for ln in result.stdout.splitlines() if ln.strip()]
    assert len(lines) == 1, (
        f"Se esperaba 1 línea en stdout, se obtuvieron {len(lines)}:\n{result.stdout!r}"
    )

    envelope: dict[str, Any] = json.loads(lines[0])
    assert envelope.get("schema") == "1", (
        f"schema incorrecto: {envelope.get('schema')!r}"
    )
    assert envelope.get("ok") is True, f"ok debería ser True: {envelope!r}"
    assert envelope.get("command") == "skill add", (
        f"command incorrecto: {envelope.get('command')!r}"
    )
    assert envelope.get("exit_code") == 0

    data = envelope.get("data", {})
    assert "install_path" in data, f"data no contiene 'install_path': {data!r}"
    assert "scope" in data, f"data no contiene 'scope': {data!r}"
    assert data["scope"] == "user"
    # Campos agénticos: un agente agnóstico se onboardea desde el --json.
    assert "skill_md" in data, f"data no contiene 'skill_md': {data!r}"
    assert data["skill_md"].endswith("SKILL.md")
    assert "how_to" in data, f"data no contiene 'how_to': {data!r}"


# ---------------------------------------------------------------------------
# 9. Sin workspace → OK
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_sin_workspace(tmp_path: Path, runner: CliRunner) -> None:
    """``skill add`` corre OK en un directorio sin workspace.json."""
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    # tmp_path no tiene workspace.json — debe funcionar igual
    with (
        patch.object(Path, "home", return_value=home_dir),
        runner.isolated_filesystem(temp_dir=tmp_path),
    ):
        result = runner.invoke(b2g, ["skill", "add", "--user"], catch_exceptions=False)

    assert result.exit_code == 0, (
        f"skill add falló sin workspace (exit {result.exit_code}): {result.output!r}"
    )


# ---------------------------------------------------------------------------
# 10. Version-lock (load-bearing)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_md_accesible_via_importlib_resources() -> None:
    """importlib.resources.files('bib2graph') / 'skill' / 'SKILL.md' existe y es legible.

    Garantía de que la skill vendida está incluida en el paquete instalado.
    Si este test falla, la instalación via 'b2g skill add' entregará un
    directorio vacío o fallará.
    """
    import importlib.resources as _res

    skill_path = _res.files("bib2graph") / "skill" / "SKILL.md"
    # Convertir a Path para poder usar .exists() y .read_text()
    skill_file = Path(str(skill_path))
    assert skill_file.exists(), (
        f"SKILL.md no encontrado en {skill_file}. "
        "Verificá que src/bib2graph/skill/ esté incluido en el paquete "
        "(pyproject.toml [tool.hatch.build.targets.wheel.force-include])."
    )
    content = skill_file.read_text(encoding="utf-8")
    assert len(content) > 100, (
        f"SKILL.md parece estar vacío o truncado (len={len(content)})."
    )
    assert "bib2graph" in content, "SKILL.md no contiene la palabra 'bib2graph'."


@pytest.mark.unit
def test_skill_reference_ciclo_accesible() -> None:
    """reference/ciclo.md también es accesible vía importlib.resources."""
    import importlib.resources as _res

    ciclo_path = _res.files("bib2graph") / "skill" / "reference" / "ciclo.md"
    ciclo_file = Path(str(ciclo_path))
    assert ciclo_file.exists(), (
        f"reference/ciclo.md no encontrado en {ciclo_file}. "
        "Verificá que src/bib2graph/skill/reference/ esté incluido en el paquete."
    )


# ---------------------------------------------------------------------------
# 11. Anti-drift (load-bearing — sostiene la promesa central)
# ---------------------------------------------------------------------------


#: Skills vendidas (ADR 0073): nombre → carpeta relativa al paquete ``bib2graph``.
_VENDORED_SKILLS = {
    "bib2graph": ("skill",),
    "mapeo-estado-arte": ("skills", "mapeo-estado-arte"),
}


def _skill_dir(skill: str = "bib2graph") -> Path:
    import importlib.resources as _res

    return Path(str(_res.files("bib2graph"))).joinpath(*_VENDORED_SKILLS[skill])


def _skill_docs(skill: str = "bib2graph") -> list[Path]:
    """SKILL.md + ``reference/*.md`` (+ ``scripts/*.py``, que imprimen comandos b2g)."""
    skill_dir = _skill_dir(skill)
    return [
        skill_dir / "SKILL.md",
        *sorted((skill_dir / "reference").glob("*.md")),
        *sorted((skill_dir / "scripts").glob("*.py")),
    ]


@pytest.mark.unit
@pytest.mark.parametrize("skill", sorted(_VENDORED_SKILLS))
def test_skill_md_anti_drift_comandos_en_cli(skill: str) -> None:
    """Todos los verbos b2g mencionados en la skill están registrados en el CLI.

    Parsea el SKILL.md vendido y cada ``reference/*.md``, extrae todos los
    patrones ``b2g <cmd> [<subcmd>]`` (ignorando flags ``--foo`` y placeholders
    ``<...>``), y verifica que:
    - Cada ``<cmd>`` de primer nivel está en ``b2g.commands``.
    - Cada ``<subcmd>`` (cuando existe y es un token-palabra) está en el grupo
      correspondiente.

    Si la skill menciona un verbo que el CLI no expone, este test FALLA.
    Esto impide que el skill describa comandos inexistentes (drift).
    """
    # 1. Leer SKILL.md + reference/*.md
    text = "\n".join(p.read_text(encoding="utf-8") for p in _skill_docs(skill))

    # 2. Extraer patrones: b2g <word> [<word>]
    #    \w+ captura solo chars de palabra (a-z, A-Z, 0-9, _) — filtra
    #    automáticamente flags (--foo) y placeholders (<...>).
    #    [ \t] (no \s) para NO cruzar saltos de línea: con \s, "b2g build\nb2g
    #    read" capturaría (build, b2g) — el subcomando debe estar en la misma línea.
    pattern = re.compile(r"b2g[ \t]+(\w+)(?:[ \t]+(\w+))?")
    raw_matches = pattern.findall(text)

    assert raw_matches, (
        "No se encontraron patrones 'b2g <cmd>' en SKILL.md. "
        "¿El SKILL.md fue vaciado o la regex rota?"
    )

    # 3. Construir el conjunto único de (cmd, subcmd) a verificar
    to_check: set[tuple[str, str]] = set()
    for cmd, subcmd in raw_matches:
        # cmd nunca puede ser vacío dado el regex; subcmd puede ser ''
        to_check.add((cmd, subcmd))

    # 4. Verificar contra b2g.commands
    b2g_cmds: dict[str, Any] = b2g.commands  # type: ignore[attr-defined]

    for cmd, subcmd in sorted(to_check):
        assert cmd in b2g_cmds, (
            f"Comando top-level '{cmd}' mencionado en SKILL.md no está "
            f"registrado en el grupo b2g. "
            f"Comandos registrados: {sorted(b2g_cmds.keys())}. "
            "Actualizá SKILL.md o registrá el comando."
        )
        if subcmd:
            group_obj = b2g_cmds[cmd]
            # Obtener subcomandos si el objeto es un grupo Click
            sub_cmds: dict[str, Any] = getattr(group_obj, "commands", {})
            assert subcmd in sub_cmds, (
                f"Subcomando '{cmd} {subcmd}' mencionado en SKILL.md no está "
                f"registrado. Subcomandos de '{cmd}': {sorted(sub_cmds.keys())}. "
                "Actualizá SKILL.md o registrá el subcomando."
            )


# ---------------------------------------------------------------------------
# 12. Salida agéntica (AgenticExperience) — explícita y agnóstica al proveedor
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_data_incluye_rutas_agenticas(tmp_path: Path) -> None:
    """El ``data`` trae skill_md, reference_dir y how_to (auto-onboarding agnóstico)."""
    data = run_skill_add(scope="user", force=False, home=tmp_path)
    install = tmp_path / ".claude" / "skills" / "bib2graph"

    assert data["skill_md"] == str(install / "SKILL.md")
    assert data["reference_dir"] == str(install / "reference")
    assert "seed→chain→build→read" in data["how_to"], (
        "how_to debe resumir el ciclo a grandes rasgos."
    )
    # Las rutas apuntan a archivos realmente instalados.
    assert Path(data["skill_md"]).exists()


@pytest.mark.unit
def test_skill_add_salida_humana_es_explicita(
    tmp_path: Path, runner: CliRunner
) -> None:
    """La salida humana dice dónde está el SKILL.md y pide leerlo.

    Es la pieza que vuelve la skill usable por un agente de **cualquier**
    proveedor (no solo Claude Code): el CLI es explícito sobre el artículo a leer.
    """
    with patch.object(Path, "home", return_value=tmp_path):
        result = runner.invoke(b2g, ["skill", "add", "--user"], catch_exceptions=False)

    assert result.exit_code == 0
    out = result.output
    assert "SKILL.md" in out, "La salida debe nombrar el SKILL.md."
    assert "leé" in out.lower() or "lee" in out.lower(), (
        "La salida debe pedirle al agente que lea el artículo."
    )
    assert "seed→chain→build→read" in out or "ciclo" in out.lower(), (
        "La salida debe explicar a grandes rasgos cómo opera bib2graph."
    )


# ---------------------------------------------------------------------------
# 13. --provider agnóstico del proveedor (ADR 0046, #193)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_default_provider_es_claude_code(tmp_path: Path) -> None:
    """Sin --provider, run_skill_add usa 'claude-code' — compat 0039 intacta."""
    data = run_skill_add(scope="user", force=False, home=tmp_path)

    assert data["provider"] == "claude-code"
    install_path = Path(data["install_path"])
    assert install_path == tmp_path / ".claude" / "skills" / "bib2graph"


@pytest.mark.unit
def test_skill_add_provider_opencode_scope_project(tmp_path: Path) -> None:
    """--provider opencode --project instala en <cwd>/.opencode/skills/bib2graph/."""
    data = run_skill_add(
        scope="project", force=False, provider="opencode", cwd=tmp_path
    )

    assert data["provider"] == "opencode"
    install_path = Path(data["install_path"])
    assert install_path == tmp_path / ".opencode" / "skills" / "bib2graph"

    skill_md = install_path / "SKILL.md"
    assert skill_md.exists(), f"SKILL.md no fue copiado a {skill_md}"


@pytest.mark.unit
def test_skill_add_provider_opencode_scope_user(tmp_path: Path) -> None:
    """--provider opencode --user instala en ~/.config/opencode/skills/bib2graph/."""
    data = run_skill_add(scope="user", force=False, provider="opencode", home=tmp_path)

    assert data["provider"] == "opencode"
    install_path = Path(data["install_path"])
    assert install_path == tmp_path / ".config" / "opencode" / "skills" / "bib2graph"
    assert (install_path / "SKILL.md").exists()


@pytest.mark.unit
def test_skill_add_provider_opencode_mismo_contenido_que_claude_code(
    tmp_path: Path,
) -> None:
    """La skill instalada vía --provider opencode es idéntica a la de claude-code.

    Transform = identidad (ADR 0046): mismo SKILL.md, distinta carpeta.
    """
    home_cc = tmp_path / "home_cc"
    home_oc = tmp_path / "home_oc"
    home_cc.mkdir()
    home_oc.mkdir()

    d_cc = run_skill_add(scope="user", force=False, home=home_cc)
    d_oc = run_skill_add(scope="user", force=False, provider="opencode", home=home_oc)

    content_cc = Path(d_cc["skill_md"]).read_text(encoding="utf-8")
    content_oc = Path(d_oc["skill_md"]).read_text(encoding="utf-8")
    assert content_cc == content_oc, (
        "El SKILL.md instalado por cada provider debe ser byte-idéntico "
        "(transform=identidad, ADR 0046)."
    )


@pytest.mark.unit
def test_skill_add_provider_opencode_via_cli(tmp_path: Path, runner: CliRunner) -> None:
    """``b2g skill add --provider opencode`` vía CLI instala en .opencode/skills/."""
    with patch.object(Path, "cwd", return_value=tmp_path):
        result = runner.invoke(
            b2g,
            ["skill", "add", "--provider", "opencode", "--project"],
            catch_exceptions=False,
        )

    assert result.exit_code == 0, (
        f"Falló con exit {result.exit_code}: {result.output!r}"
    )
    skill_md = tmp_path / ".opencode" / "skills" / "bib2graph" / "SKILL.md"
    assert skill_md.exists(), f"SKILL.md no fue instalado en {skill_md}"


@pytest.mark.unit
def test_skill_add_provider_claude_code_explicito_sin_cambios(
    tmp_path: Path,
) -> None:
    """--provider claude-code explícito se comporta igual que el default."""
    data = run_skill_add(
        scope="user", force=False, provider="claude-code", home=tmp_path
    )
    assert data["provider"] == "claude-code"
    install_path = Path(data["install_path"])
    assert install_path == tmp_path / ".claude" / "skills" / "bib2graph"


@pytest.mark.unit
def test_skill_add_provider_desconocido_falla(tmp_path: Path) -> None:
    """Un --provider no soportado lanza UsageError accionable."""
    from bib2graph.cli._errors import UsageError

    with pytest.raises(UsageError) as exc_info:
        run_skill_add(scope="user", force=False, provider="cursor", home=tmp_path)

    assert "cursor" in str(exc_info.value)
    assert "skill providers" in str(exc_info.value)


@pytest.mark.unit
def test_skill_add_provider_desconocido_via_cli_exit_no_cero(
    tmp_path: Path, runner: CliRunner
) -> None:
    """``b2g skill add --provider desconocido`` vía CLI falla con exit != 0.

    Click valida contra ``click.Choice`` antes de invocar la función.
    """
    result = runner.invoke(b2g, ["skill", "add", "--provider", "cursor"])
    assert result.exit_code != 0


@pytest.mark.unit
def test_skill_add_provider_opencode_idempotente(tmp_path: Path) -> None:
    """Re-correr --provider opencode con la vendida ya instalada → no-op."""
    d1 = run_skill_add(scope="user", force=False, provider="opencode", home=tmp_path)
    assert d1["installed"] is True

    d2 = run_skill_add(scope="user", force=False, provider="opencode", home=tmp_path)
    assert d2["installed"] is False
    assert d2["already_present"] is True


# ---------------------------------------------------------------------------
# 14. b2g skill providers (ADR 0046, #193)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_providers_aparece_en_skill_help(runner: CliRunner) -> None:
    """``providers`` aparece listado en ``b2g skill --help``."""
    result = runner.invoke(b2g, ["skill", "--help"])
    assert result.exit_code == 0
    assert "providers" in result.output


@pytest.mark.unit
def test_skill_providers_lista_ambos_providers(runner: CliRunner) -> None:
    """``b2g skill providers`` lista claude-code y opencode."""
    result = runner.invoke(b2g, ["skill", "providers"], catch_exceptions=False)
    assert result.exit_code == 0, f"Falló: {result.output!r}"
    assert "claude-code" in result.output
    assert "opencode" in result.output


@pytest.mark.unit
def test_skill_providers_json_envelope_valido(runner: CliRunner) -> None:
    """``b2g skill providers --json`` emite envelope schema='1' con ambos providers."""
    result = runner.invoke(
        b2g, ["skill", "providers", "--json"], catch_exceptions=False
    )
    assert result.exit_code == 0, f"Falló: {result.output!r}"

    lines = [ln for ln in result.stdout.splitlines() if ln.strip()]
    assert len(lines) == 1, (
        f"Se esperaba 1 línea en stdout, se obtuvieron {len(lines)}:\n{result.stdout!r}"
    )

    envelope: dict[str, Any] = json.loads(lines[0])
    assert envelope.get("schema") == "1"
    assert envelope.get("ok") is True
    assert envelope.get("command") == "skill providers"
    assert envelope.get("exit_code") == 0

    data = envelope.get("data", {})
    assert data.get("default_provider") == "claude-code"
    names = {p["name"] for p in data.get("providers", [])}
    assert names == {"claude-code", "opencode"}

    claude_entry = next(p for p in data["providers"] if p["name"] == "claude-code")
    assert claude_entry["default"] is True
    opencode_entry = next(p for p in data["providers"] if p["name"] == "opencode")
    assert opencode_entry["default"] is False


@pytest.mark.unit
def test_skill_providers_no_requiere_workspace(
    tmp_path: Path, runner: CliRunner
) -> None:
    """``skill providers`` corre OK sin workspace.json (comando meta)."""
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(b2g, ["skill", "providers"], catch_exceptions=False)
    assert result.exit_code == 0


@pytest.mark.unit
def test_skill_md_paso_ultima_version_y_version_lock() -> None:
    """SKILL.md exige actualizar a la última versión y respeta skill==cli (#335)."""
    import importlib.resources as _res

    text = (_res.files("bib2graph") / "skill" / "SKILL.md").read_text(encoding="utf-8")
    for needle in (
        "b2g --version",
        "pypi.org/pypi/bib2graph/json",
        "uv tool upgrade bib2graph",
        "b2g skill add --force",
        "Sin red",
    ):
        assert needle in text, f"SKILL.md no menciona {needle!r}"


# ---------------------------------------------------------------------------
# Anti-drift de flags: todo `b2g <cmd> [<sub>] --flag` citado existe (Click)
# ---------------------------------------------------------------------------

_B2G_CALL = re.compile(r"b2g[ \t]+(\w+)(?:[ \t]+(\w+))?")
_FLAG = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]*")
_QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'")
#: Fin de la invocación dentro de una línea: comentario, pipe, redirección,
#: encadenado u otra invocación de b2g.
_CALL_END = re.compile(r"\s[#|;>]|\s&&|\s2>|\bb2g\b")
#: Opciones del grupo raíz ``b2g`` (valen antes del verbo).
_GLOBAL_OPTS = {"--workspace", "--version", "--help"}


def _flags_citados(text: str) -> list[tuple[str, str, str, str]]:
    """Extrae ``(cmd, sub, flag, línea)`` de cada invocación ``b2g …`` del texto.

    La invocación termina en el primer backtick (código inline), comentario,
    pipe, redirección u otra invocación de ``b2g``. El contenido entre comillas
    (ecuaciones) se descarta para no confundir texto con flags.
    """
    found: list[tuple[str, str, str, str]] = []
    for line in text.splitlines():
        for m in _B2G_CALL.finditer(line):
            seg = line[m.end() :].split("`", 1)[0]
            seg = _QUOTED.sub(" ", seg)
            end = _CALL_END.search(seg)
            if end:
                seg = seg[: end.start()]
            for flag in _FLAG.findall(seg):
                found.append((m.group(1), m.group(2) or "", flag, line.strip()))
    return found


@pytest.mark.unit
@pytest.mark.parametrize("skill", sorted(_VENDORED_SKILLS))
def test_skill_anti_drift_flags_en_cli(skill: str) -> None:
    """Cada ``--flag`` de una invocación ``b2g …`` citada en la skill existe en el CLI.

    Introspección de Click: el flag tiene que estar entre los ``opts`` del
    comando (o subcomando) citado, o ser una opción global de ``b2g``. Así la
    skill no puede enseñar flags inexistentes (uso real: agentes que inventaban
    flags) ni arrastrar flags retirados entre versiones.
    """
    b2g_cmds: dict[str, Any] = b2g.commands  # type: ignore[attr-defined]
    citados: list[tuple[str, str, str, str]] = []
    for path in _skill_docs(skill):
        citados.extend(_flags_citados(path.read_text(encoding="utf-8")))

    assert len(citados) > 20, "La regex no encontró flags: ¿se rompió el parser?"

    errores: list[str] = []
    for cmd, sub, flag, line in citados:
        obj = b2g_cmds.get(cmd)
        if obj is None:
            continue  # lo reporta test_skill_md_anti_drift_comandos_en_cli
        if sub and hasattr(obj, "commands"):
            obj = obj.commands.get(sub, obj)
        opts = {o for p in obj.params for o in (*p.opts, *p.secondary_opts)}
        if flag not in opts | _GLOBAL_OPTS:
            errores.append(f"b2g {cmd} {sub}".strip() + f" {flag}  <-  {line}")

    assert not errores, "Flags citados en la skill que el CLI no expone:\n" + "\n".join(
        errores
    )


@pytest.mark.unit
def test_skill_anti_drift_flags_detecta_flag_inventado() -> None:
    """El parser de flags detecta un flag inexistente (control negativo)."""
    citados = _flags_citados("Corré `b2g seed --from-zotero ids.txt --preview`.")
    assert [(c, f) for c, _, f, _ in citados] == [
        ("seed", "--from-zotero"),
        ("seed", "--preview"),
    ]
    seed_opts = {o for p in b2g.commands["seed"].params for o in p.opts}  # type: ignore[attr-defined]
    assert "--from-zotero" not in seed_opts


#: Opciones transversales que ``comandos.md`` documenta una sola vez arriba.
_OPTS_TRANSVERSALES = {"--json", "--source", "--help"}
_ENTRADA_VERBO = re.compile(r"`b2g ([a-z]+)(?: ([a-z]+))?(?: [^`a-z][^`]*)?`")


def _entradas_comandos_md() -> dict[tuple[str, str], set[str]]:
    """Parsea ``## Verbos`` de ``reference/comandos.md``: ``(cmd, sub) → flags``.

    Cada entrada es un bullet ``- `b2g <cmd> [<sub>]` [/ `b2g …`] — …`` con sus
    líneas de continuación; los flags de la entrada valen para todos los verbos
    de su encabezado (antes del ``—``).
    """
    text = (_skill_dir() / "reference" / "comandos.md").read_text(encoding="utf-8")
    seccion = text.split("## Verbos", 1)[1].split("\n## ", 1)[0]
    entradas: dict[tuple[str, str], set[str]] = {}
    bullets = re.split(r"\n(?=- `b2g )", seccion)
    for bullet in bullets:
        if not bullet.startswith("- `b2g "):
            continue
        cabeza, _, cuerpo = bullet.partition(" — ")
        flags = set(_FLAG.findall(cuerpo))
        for cmd, sub in _ENTRADA_VERBO.findall(cabeza):
            entradas[(cmd, sub)] = flags
    return entradas


def _verbos_cli() -> dict[tuple[str, str], set[str]]:
    """``(cmd, sub) → flags largos`` de cada verbo hoja del CLI (introspección)."""
    out: dict[tuple[str, str], set[str]] = {}
    for name, obj in b2g.commands.items():  # type: ignore[attr-defined]
        hojas = getattr(obj, "commands", None)
        pares = [(sub, o) for sub, o in hojas.items()] if hojas else [("", obj)]
        for sub, hoja in pares:
            out[(name, sub)] = {
                o
                for p in hoja.params
                for o in (*p.opts, *p.secondary_opts)
                if o.startswith("--")
            }
    return out


@pytest.mark.unit
def test_comandos_md_cubre_todo_el_cli_y_nada_mas() -> None:
    """``reference/comandos.md`` es el mapa completo de la CLI (0.18, #465).

    - Cada verbo hoja del CLI tiene su entrada, y cada flag suyo (menos los
      transversales ``--json``/``--source``) aparece en ella: una función nueva
      no puede quedar fuera de la skill.
    - Cada flag citado en una entrada existe en ese verbo (sin flags inventados
      ni de otro verbo).
    """
    entradas = _entradas_comandos_md()
    cli = _verbos_cli()
    assert len(entradas) > 20, "¿Se rompió el parser de comandos.md?"

    faltan_verbos = sorted(" ".join(k).strip() for k in cli.keys() - entradas.keys())
    sobran_verbos = sorted(" ".join(k).strip() for k in entradas.keys() - cli.keys())
    assert not faltan_verbos, (
        f"Verbos del CLI sin entrada en comandos.md: {faltan_verbos}"
    )
    assert not sobran_verbos, (
        f"Entradas de comandos.md que el CLI no tiene: {sobran_verbos}"
    )

    errores: list[str] = []
    for key, flags_cli in sorted(cli.items()):
        verbo = " ".join(key).strip()
        citados = entradas[key]
        for flag in sorted(flags_cli - _OPTS_TRANSVERSALES - citados):
            errores.append(f"falta en comandos.md: b2g {verbo} {flag}")
        for flag in sorted(citados - flags_cli):
            errores.append(f"no existe en el CLI: b2g {verbo} {flag}")
    assert not errores, "comandos.md desalineado con el CLI:\n" + "\n".join(errores)


@pytest.mark.unit
@pytest.mark.parametrize("skill", sorted(_VENDORED_SKILLS))
def test_skill_referencias_citadas_existen_y_estan_indexadas(skill: str) -> None:
    """Todo ``reference/<x>.md`` citado en SKILL.md existe, y todo archivo de
    ``reference/`` está citado en SKILL.md (la skill es navegable desde su índice).
    """
    skill_dir = _skill_dir(skill)
    text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    citados = set(re.findall(r"reference/([\w-]+\.md)", text))
    presentes = {p.name for p in (skill_dir / "reference").glob("*.md")}

    assert citados - presentes == set(), f"Citados sin archivo: {citados - presentes}"
    assert presentes - citados == set(), f"Sin citar en SKILL.md: {presentes - citados}"


@pytest.mark.unit
def test_skill_md_reglas_de_uso_real() -> None:
    """SKILL.md conserva las reglas que salieron del uso real (inventario T1)."""
    import importlib.resources as _res

    text = (_res.files("bib2graph") / "skill" / "SKILL.md").read_text(encoding="utf-8")
    for needle in (
        "OPENALEX_API_KEY",  # paso 0: la key
        "library.duckdb",  # nunca abrir el store
        "--help",  # verificar flags antes de usarlos
        "seed --preview",  # calibrar la ecuación
        "snapshot create",  # cerrar con snapshot
        "export --format bibtex --scope accepted",  # entrega a Zotero/Pandoc
    ):
        assert needle in text, f"SKILL.md no menciona {needle!r}"


@pytest.mark.unit
def test_skill_fuente_unica_no_se_versiona_copia_instalada() -> None:
    """La única fuente de la skill es ``src/bib2graph/skill/`` (inventario G1-15).

    Las copias instaladas con ``b2g skill add --project`` viven en
    ``.claude/skills/`` y no se versionan: el ``.gitignore`` del repo ignora
    ``.claude/*`` sin re-incluir ``skills/``. Una copia local desactualizada se
    refresca con ``b2g skill add --project --force``.
    """
    root = Path(__file__).resolve().parents[2]
    lines = [
        ln.strip()
        for ln in (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    ]
    assert ".claude/*" in lines, ".gitignore debe ignorar .claude/* (copias instaladas)"
    assert not any(ln.startswith("!.claude/skills") for ln in lines), (
        "No versiones la copia instalada de la skill: la fuente es src/bib2graph/skill/"
    )


# ---------------------------------------------------------------------------
# Skill mapeo-estado-arte (#454, ADR 0073): --skill, contenido, dependencias
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_skill_add_mapeo_instala_scripts_y_assets(tmp_path: Path) -> None:
    """``--skill mapeo-estado-arte`` copia SKILL.md, reference/, assets/ y scripts/."""
    data = run_skill_add(
        scope="project", force=False, skill="mapeo-estado-arte", cwd=tmp_path
    )
    install = tmp_path / ".claude" / "skills" / "mapeo-estado-arte"
    assert data["skill"] == "mapeo-estado-arte"
    assert Path(data["install_path"]) == install
    assert [s["skill"] for s in data["skills"]] == ["mapeo-estado-arte"]
    for rel in (
        "SKILL.md",
        "reference/pipeline.md",
        "assets/metodo.yaml",
        "assets/esquema-extraccion.yaml",
        *(f"scripts/{n}" for n in _MAPEO_SCRIPTS),
    ):
        assert (install / rel).is_file(), f"falta {rel} en la skill instalada"
    # No arrastra la skill bib2graph ni artefactos de ejecución.
    assert not (tmp_path / ".claude" / "skills" / "bib2graph").exists()
    assert not list(install.rglob("__pycache__"))


@pytest.mark.unit
def test_skill_add_all_instala_ambas_e_idempotente(tmp_path: Path) -> None:
    """``--skill all`` instala las dos skills; re-correr es no-op para ambas."""
    first = run_skill_add(scope="user", force=False, skill="all", home=tmp_path)
    assert [s["skill"] for s in first["skills"]] == ["bib2graph", "mapeo-estado-arte"]
    assert all(s["installed"] for s in first["skills"])
    assert first["skill"] == "bib2graph"  # campos de primer nivel = primera skill
    for name in ("bib2graph", "mapeo-estado-arte"):
        assert (tmp_path / ".claude" / "skills" / name / "SKILL.md").is_file()

    again = run_skill_add(scope="user", force=False, skill="all", home=tmp_path)
    assert all(s["already_present"] and not s["installed"] for s in again["skills"])


@pytest.mark.unit
def test_skill_add_pycache_en_destino_no_rompe_idempotencia(tmp_path: Path) -> None:
    """Correr los scripts deja ``__pycache__``: no cuenta como edición del usuario."""
    run_skill_add(scope="user", force=False, skill="mapeo-estado-arte", home=tmp_path)
    cache = (
        tmp_path
        / ".claude"
        / "skills"
        / "mapeo-estado-arte"
        / "scripts"
        / "__pycache__"
    )
    cache.mkdir()
    (cache / "_comun.cpython-311.pyc").write_bytes(b"\x00")
    data = run_skill_add(
        scope="user", force=False, skill="mapeo-estado-arte", home=tmp_path
    )
    assert data["already_present"] is True


@pytest.mark.unit
def test_skill_add_all_sin_force_no_escribe_nada_si_una_difiere(tmp_path: Path) -> None:
    """Con ``--skill all`` se valida todo antes de copiar: si una difiere, no toca nada."""
    from bib2graph.cli._errors import UsageError

    mapeo = tmp_path / ".claude" / "skills" / "mapeo-estado-arte"
    mapeo.mkdir(parents=True)
    (mapeo / "SKILL.md").write_text("editada a mano", encoding="utf-8")

    with pytest.raises(UsageError, match="--force"):
        run_skill_add(scope="user", force=False, skill="all", home=tmp_path)
    assert not (tmp_path / ".claude" / "skills" / "bib2graph").exists()
    assert (mapeo / "SKILL.md").read_text(encoding="utf-8") == "editada a mano"


@pytest.mark.unit
def test_skill_add_skill_via_cli_json(tmp_path: Path, runner: CliRunner) -> None:
    """``b2g skill add --skill mapeo-estado-arte --project --json``: envelope válido."""
    with runner.isolated_filesystem(temp_dir=tmp_path) as cwd:
        result = runner.invoke(
            b2g, ["skill", "add", "--skill", "mapeo-estado-arte", "--project", "--json"]
        )
        assert result.exit_code == 0, result.output
        env = json.loads(result.stdout)
        assert env["ok"] is True
        assert env["data"]["skill"] == "mapeo-estado-arte"
        assert (
            Path(cwd) / ".claude" / "skills" / "mapeo-estado-arte" / "SKILL.md"
        ).is_file()


@pytest.mark.unit
def test_skill_add_skill_desconocida_falla(tmp_path: Path, runner: CliRunner) -> None:
    result = runner.invoke(b2g, ["skill", "add", "--skill", "nope"])
    assert result.exit_code != 0


@pytest.mark.unit
def test_skill_providers_lista_skills(runner: CliRunner) -> None:
    """``skill providers --json`` enumera las skills vendidas (introspección, ADR 0073)."""
    result = runner.invoke(b2g, ["skill", "providers", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)["data"]
    assert {s["name"] for s in data["skills"]} == set(_VENDORED_SKILLS)
    assert data["default_skill"] == "bib2graph"
    cc = next(p for p in data["providers"] if p["name"] == "claude-code")
    assert cc["project_root"] == ".claude/skills/bib2graph"  # compat pre-0073
    assert cc["skills_root_project"] == ".claude/skills"


@pytest.mark.unit
def test_skill_help_declara_scripts_de_mapeo(runner: CliRunner) -> None:
    """``skill --help`` es honesto: la skill de mapeo trae scripts que add no ejecuta."""
    out = runner.invoke(b2g, ["skill", "--help"]).output
    assert "mapeo-estado-arte" in out and "scripts Python" in out
    assert "NO los ejecuta" in out


_MAPEO_SCRIPTS = (
    "_comun.py",
    "a_clustering.py",
    "b_muestreo.py",
    "c_fetch_abstracts.py",
    "c_extraccion.py",
    "d_pidt.py",
    "e_reporte.py",
)


def _pep723_deps(path: Path) -> list[str]:
    """Dependencias del bloque ``# /// script`` (PEP 723) de un script."""
    import tomllib

    text = path.read_text(encoding="utf-8")
    m = re.search(r"(?m)^# /// script\s*$\n((?:^#.*$\n)+?)^# ///\s*$", text)
    assert m, f"{path.name} no tiene bloque PEP 723"
    toml = "\n".join(
        ln[2:] if ln.startswith("# ") else ln[1:] for ln in m.group(1).splitlines()
    )
    return list(tomllib.loads(toml).get("dependencies", []))


def _req_name(req: str) -> str:
    return (
        re.split(r"[<>=!~;\[ ]", req, maxsplit=1)[0].strip().lower().replace("_", "-")
    )


@pytest.mark.unit
def test_skill_mapeo_deps_pep723_coinciden_con_extra() -> None:
    """Lo que declaran los scripts (PEP 723) = extra ``[mapeo]`` + núcleo (ADR 0073).

    Cada dependencia de un script está en el extra ``mapeo`` o en el núcleo (pyarrow,
    pyyaml); y todo lo del extra lo usa al menos un script. Así ``uv run scripts/x.py``
    (usuario) y ``uv sync --all-extras`` (CI) resuelven lo mismo.
    """
    import tomllib

    root = Path(__file__).resolve().parents[2]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    extra = {_req_name(r) for r in project["optional-dependencies"]["mapeo"]}
    core = {_req_name(r) for r in project["dependencies"]}

    usadas: set[str] = set()
    scripts = _skill_dir("mapeo-estado-arte") / "scripts"
    for name in _MAPEO_SCRIPTS:
        if name.startswith("_"):
            continue  # módulo compartido, no se corre solo
        deps = {_req_name(r) for r in _pep723_deps(scripts / name)}
        fuera = deps - extra - core
        assert not fuera, f"{name} declara {fuera} fuera del extra [mapeo] y del núcleo"
        usadas |= deps
    assert extra - usadas == set(), f"extra [mapeo] con deps sin uso: {extra - usadas}"
    assert "leidenalg" not in core and "matplotlib" not in core  # núcleo liviano


@pytest.mark.unit
@pytest.mark.parametrize("skill", sorted(_VENDORED_SKILLS))
def test_skill_vendida_sin_rutas_absolutas_ni_emails(skill: str) -> None:
    """La skill vendida no arrastra rutas de una máquina ni emails (es pública)."""
    abs_path = re.compile(r"[A-Za-z]:[\\/](?:Users|Documents)|/home/\w|/Users/\w")
    email = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
    for path in sorted(_skill_dir(skill).rglob("*")):
        if not path.is_file() or path.suffix not in {".md", ".py", ".yaml"}:
            continue
        text = path.read_text(encoding="utf-8")
        assert not abs_path.search(text), f"ruta absoluta en {path.name}"
        assert not email.search(text), f"email en {path.name}"
