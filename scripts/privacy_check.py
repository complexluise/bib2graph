#!/usr/bin/env python
"""Verificador de privacidad: que nada personal salga publicado.

El repo es público. Este script bloquea (exit 1) si encuentra, en archivos o en
texto por stdin:

- rutas de un usuario local (``C:\\Users\\<x>``, ``/Users/<x>``, ``/home/<x>``);
- emails reales (se permiten solo dominios de ejemplo y noreply);
- valores con forma de credencial asignados a ``api_key``/``token``/``secret``…;
- cualquier término de la lista privada del usuario, si existe en la máquina
  (``$B2G_PRIVACY_DENYLIST`` o ``~/.config/b2g-privacy/denylist.txt``). Esa
  lista NO se versiona: vive solo en la máquina del dueño.

Nunca imprime el valor encontrado: solo archivo, línea y tipo de hallazgo.

Uso:
    python scripts/privacy_check.py ARCHIVO...      # archivos
    git diff --cached | python scripts/privacy_check.py -   # texto por stdin
    python scripts/privacy_check.py --staged          # lo que está en stage
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ALLOWED_EMAIL_DOMAINS = (
    "example.com",
    "example.org",
    "example.net",
    "users.noreply.github.com",
    "noreply.github.com",
    "anthropic.com",
    "correo.org",
    "correo.edu",
    "email.com",
    "ej.org",
    "test",
    "invalid",
    "localhost",
)

USER_PATH = re.compile(
    r"(?i)(?:[a-z]:[\\/]+users[\\/]+|/users/|/home/)(?!<|\{|\$|user\b|usuario\b|runner\b|you\b|tu\b|x\b|name\b|nombre\b)[a-z0-9._-]+"
)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})\b")
CREDENTIAL = re.compile(
    r"""(?ix)
    (?:api[_-]?key|apikey|token|secret|password|passwd|bearer)
    ["']?\s*[:=]\s*["']?
    ([A-Za-z0-9_\-]{20,})
    """
)
PLACEHOLDER = re.compile(
    r"(?i)^(x+|tu[_-]?key.*|your[_-]?key.*|test[_-].*|fake.*|dummy.*|<.*>)$"
)
SKIP_SUFFIXES = {
    ".lock",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".pdf",
    ".parquet",
    ".duckdb",
    ".arrow",
    ".whl",
    ".gz",
    ".zip",
    ".ico",
    ".svg",
}


def _denylist() -> list[re.Pattern[str]]:
    path = Path(
        os.environ.get("B2G_PRIVACY_DENYLIST")
        or Path.home() / ".config" / "b2g-privacy" / "denylist.txt"
    )
    terms: list[str] = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                terms.append(line)
    key_file = Path.home() / ".openalex_key"
    if key_file.is_file():
        key = key_file.read_text(encoding="utf-8", errors="ignore").strip()
        if key:
            terms.append(key)
    pats = []
    for t in terms:
        esc = re.escape(t)
        # palabras sueltas: límite de palabra para no confundir subcadenas
        if re.fullmatch(r"[\w-]+", t):
            esc = rf"(?<![\w-]){esc}(?![\w-])"
        pats.append(re.compile(esc, re.IGNORECASE))
    return pats


def scan_text(text: str, where: str, deny: list[re.Pattern[str]]) -> list[str]:
    findings: list[str] = []
    for n, line in enumerate(text.splitlines(), 1):
        if USER_PATH.search(line):
            findings.append(f"{where}:{n}: ruta de usuario local")
        for m in EMAIL.finditer(line):
            dom = m.group(1).lower()
            if not any(
                dom == d or dom.endswith("." + d) for d in ALLOWED_EMAIL_DOMAINS
            ):
                findings.append(f"{where}:{n}: email real (dominio {dom})")
        for m in CREDENTIAL.finditer(line):
            if not PLACEHOLDER.match(m.group(1)):
                findings.append(f"{where}:{n}: valor con forma de credencial")
        for p in deny:
            if p.search(line):
                findings.append(f"{where}:{n}: término de la lista privada")
                break
    return findings


def _staged_files() -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return [f for f in out.splitlines() if f]


def main(argv: list[str]) -> int:
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    deny = _denylist()
    findings: list[str] = []
    if argv == ["-"]:
        findings += scan_text(sys.stdin.read(), "<stdin>", deny)
    else:
        files = _staged_files() if argv == ["--staged"] else argv
        for f in files:
            p = Path(f)
            if p.suffix.lower() in SKIP_SUFFIXES or not p.is_file():
                continue
            if p.name == "privacy_check.py":
                continue  # este archivo describe los patrones
            text = p.read_text(encoding="utf-8", errors="ignore")
            findings += scan_text(text, f, deny)
    if findings:
        print(
            "[privacidad] Bloqueado: se encontraron datos que no deben publicarse.",
            file=sys.stderr,
        )
        for f in findings[:50]:
            print("  - " + f, file=sys.stderr)
        if len(findings) > 50:
            print(f"  … y {len(findings) - 50} más", file=sys.stderr)
        print(
            "Reemplaza por datos ficticios (p. ej. investigador@example.org).",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
