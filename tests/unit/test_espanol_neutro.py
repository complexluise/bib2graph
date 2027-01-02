"""El repo se escribe en español neutro (Colombia) con trato de tú, sin voseo.

Busca formas de voseo inequívocas en los archivos versionados. La lista es
cerrada a propósito: un patrón genérico (``-á``, ``-ás``) confunde el voseo con
futuros de tú ("podrás") o de tercera persona ("será"). Si aparece un voseo que
no está aquí, agrégalo a ``_VOSEO``.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

_VOSEO = {
    # pronombres y ser
    "vos", "sos",
    # presentes de 2.ª persona
    "tenés", "podés", "querés", "sabés", "debés", "necesitás", "hacés", "ponés",
    "decís", "seguís", "pedís", "preferís", "venís", "salís", "corrés", "usás",
    "elegís", "escribís", "sembrás", "pasás", "probás", "mirás",
    # imperativos
    "usá", "corré", "leé", "hacé", "poné", "tené", "volvé", "ejecutá", "instalá",
    "agregá", "revisá", "pasá", "probá", "actualizá", "rameá", "verificá",
    "reemplazá", "borrá", "copiá", "creá", "guardá", "sembrá", "pegá", "cambiá",
    "indicá", "activá", "esperá", "contá", "mostrá", "exportá", "mirá", "dejá",
    "tomá", "quitá", "buscá", "chequeá", "consultá", "confirmá", "descartá",
    "eliminá", "importá", "compará", "etiquetá", "rechazá", "aceptá", "restaurá",
    "listá", "cargá", "seleccioná", "filtrá", "ordená", "documentá", "registrá",
    "reportá", "lanzá", "conectá", "configurá", "completá", "retomá", "reanudá",
    "limpiá", "anotá", "aumentá", "bajá", "sacá", "cortá", "agrupá", "separá",
    # con enclíticos
    "fijate", "asegurate", "acordate", "usalo", "usala", "corrélo", "leéla",
    "decime", "mostrame", "avisame", "contame", "pasame", "dejalo", "hacelo",
    "ponelo", "sacalo", "borralo", "copialo", "guardalo", "reemplazalo",
    "reemplazalos", "rechazalos", "revisalo", "probalo", "instalalo",
    # léxico rioplatense
    "acá", "che",
}  # fmt: skip

_WORD = re.compile(r"[A-Za-zÁÉÍÓÚáéíóúÑñÜü]+")

# Notas y ADRs citan a propósito mensajes viejos de la CLI y a terceros;
# CHANGELOG es histórico y lo escribe release-please.
_EXCLUDED_PREFIXES = ("docs/Notas/", "docs/decisiones/")
_EXCLUDED_FILES = {
    "CHANGELOG.md",
    "uv.lock",
    "tests/unit/test_espanol_neutro.py",
    # dato de prueba del detector de emails
    "tests/unit/test_privacy_check.py",
}
_SUFFIXES = (".md", ".py", ".yml", ".yaml", ".toml", ".txt", ".feature", ".html")


def _tracked_text_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    names = [f for f in out.splitlines() if f.endswith(_SUFFIXES)]
    names += [f for f in out.splitlines() if f in (".gitignore",)]
    return [
        f
        for f in names
        if f not in _EXCLUDED_FILES and not f.startswith(_EXCLUDED_PREFIXES)
    ]


def _voseo_in(text: str) -> list[str]:
    return [w for w in _WORD.findall(text) if w.lower() in _VOSEO]


@pytest.mark.unit
@pytest.mark.parametrize(
    "line",
    ["Usá un workspace temporal", "si tenés la key", "Asegurate de correrlo", "vos"],
)
def test_detecta_voseo(line: str) -> None:
    assert _voseo_in(line)


@pytest.mark.unit
@pytest.mark.parametrize(
    "line",
    ["Usa un workspace temporal", "podrás ver", "será más rápido", "está aquí"],
)
def test_tuteo_y_futuros_no_son_voseo(line: str) -> None:
    assert not _voseo_in(line)


@pytest.mark.unit
def test_repo_sin_voseo() -> None:
    hits: list[str] = []
    for name in _tracked_text_files():
        path = ROOT / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for i, line in enumerate(text.splitlines(), 1):
            hits += [f"{name}:{i}: {w}" for w in _voseo_in(line)]
    assert not hits, "Voseo en el repo (usa trato de tú):\n" + "\n".join(hits[:50])
