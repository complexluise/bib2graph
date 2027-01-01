#!/usr/bin/env python
"""Guardarraíl de PreToolUse para bib2graph.

Lee el JSON del hook por stdin. Si el comando viola una regla dura del flujo,
imprime el porqué en stderr y sale con código 2 (Claude Code bloquea la acción).
Si todo está bien, sale 0 y la acción procede.

Reglas (las no-negociables del proyecto):
  - npm           -> usar pnpm (preferencia firme del PO)
  - pip install   -> usar uv
  - push a main/dev (push directo a rama protegida)
  - commit estando parado en main/dev (ramear primero)
  - editar CHANGELOG.md / version de pyproject a mano (lo hace release-please)
  - publicar datos personales (commit/PR/issue/comentario o archivo del repo
    con rutas locales, emails reales, credenciales o términos privados)
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

with contextlib.suppress(Exception):
    sys.stderr.reconfigure(encoding="utf-8")  # mensajes con acentos sin mojibake


def block(reason: str) -> None:
    print(f"[guardarraíl bib2graph] {reason}", file=sys.stderr)
    sys.exit(2)


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)  # sin payload válido, no bloqueamos nada

    tool = data.get("tool_name", "")
    ti = data.get("tool_input", {}) or {}
    cmd = ti.get("command") or ""
    low = cmd.lower()

    # --- Reglas sobre comandos de shell (Bash / PowerShell) ---
    if tool in ("Bash", "PowerShell"):
        if re.search(r"(^|\s|&|;|\|)npm(\s|$)", low):
            block("Usa pnpm, no npm (preferencia firme del PO).")

        if re.search(r"pip\s+install", low):
            block("Usa uv (uv add / uv sync), no pip install.")

        if re.search(r"git\s+push", low) and re.search(r"\b(main|dev)\b", low):
            block(
                "Push directo a main/dev prohibido. Crea una rama (feat/...) y abre un PR."
            )

        if re.match(r"\s*git\s+commit", low):
            try:
                branch = subprocess.check_output(
                    ["git", "rev-parse", "--abbrev-ref", "HEAD"], text=True
                ).strip()
            except Exception:
                branch = ""
            if branch in ("main", "dev"):
                block(
                    f"Estás en '{branch}' (rama protegida). Crea una rama (feat/...) antes "
                    "de commitear; el trabajo va por PR."
                )

    # --- Reglas sobre edición de archivos gestionados por el bot ---
    if tool in ("Edit", "Write"):
        path = (ti.get("file_path") or "").replace("\\", "/").lower()
        if path.endswith("changelog.md"):
            block("CHANGELOG.md lo gestiona release-please. No lo edites a mano.")

    privacy_guard(tool, ti, cmd)
    sys.exit(0)


# --- Privacidad: nada personal sale publicado (el repo es público) -----------
# Bloquea lo que publica (commit, PR, issue, comentario, release, gh api de
# escritura) y lo que se escribe dentro del repo si contiene rutas locales,
# emails reales, credenciales o términos de la lista privada del dueño
# (~/.config/b2g-privacy/denylist.txt, fuera del repo). Ver scripts/privacy_check.py.

_PUBLISH = re.compile(
    r"git\s+commit|git\s+tag|gh\s+(pr|issue|release|discussion)\s+"
    r"(create|edit|comment|review|close|reopen)|gh\s+api\b.*(-X\s*(POST|PATCH|PUT)|\s-[fF]\s)"
)
_FILE_ARGS = re.compile(
    r"(?:--body-file|--notes-file|-F|--file|--input)\s+[\"']?@?([^\s\"']+)|=@([^\s\"']+)"
)


def _privacy_module() -> Any:
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "privacy_check", root / "scripts" / "privacy_check.py"
    )
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _in_repo(path: str) -> bool:
    root = Path(__file__).resolve().parents[2]
    try:
        Path(path).resolve().relative_to(root)
    except (ValueError, OSError):
        return False
    return True


def privacy_guard(tool: str, ti: dict[str, Any], cmd: str) -> None:
    try:
        pc = _privacy_module()
    except Exception:
        return
    if pc is None:
        return
    deny = pc._denylist()
    findings: list[str] = []
    if tool in ("Bash", "PowerShell") and _PUBLISH.search(cmd):
        text = re.sub(r"(?i)\bcd\s+(\"[^\"]*\"|'[^']*'|\S+)", " ", cmd)
        for m in _FILE_ARGS.finditer(cmd):
            f = (m.group(1) or m.group(2) or "").strip()
            p = Path(os.path.expanduser(f))
            if f and p.is_file():
                findings += pc.scan_text(
                    p.read_text(encoding="utf-8", errors="ignore"), p.name, deny
                )
                text = text.replace(f, " ")
        findings += pc.scan_text(text, "comando", deny)
    elif tool in ("Edit", "Write"):
        path = ti.get("file_path") or ""
        if path and _in_repo(path):
            content = ti.get("content") or ti.get("new_string") or ""
            findings += pc.scan_text(content, Path(path).name, deny)
    if findings:
        detail = "; ".join(findings[:5])
        block(
            "Privacidad: esto publicaría datos personales o de investigaciones "
            f"privadas ({detail}). Reemplázalos por datos ficticios."
        )


if __name__ == "__main__":
    main()
