"""scripts/privacy_check.py: detecta datos personales sin imprimir su valor."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "privacy_check", ROOT / "scripts" / "privacy_check.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pc = _load()


@pytest.mark.unit
@pytest.mark.parametrize(
    "line",
    [
        "ver C:" + "\\Users\\alguien\\Documents\\x",
        "ver /home/" + "alguien/proyectos",
        "escribime a persona@" + "gmail.com",
        'api_key = "' + "AbCdEf0123456789XyZw99" + '"',
    ],
)
def test_detecta_datos_personales(line: str) -> None:
    assert pc.scan_text(line, "x", [])


@pytest.mark.unit
@pytest.mark.parametrize(
    "line",
    [
        "contacto investigador@example.org",
        "bot 41898282+github-actions[bot]@users.noreply.github.com",
        'api_key="test-key"',
        "OPENALEX_API_KEY=<key>",
        "ruta C:\\Users\\<usuario>\\proyecto",
        "paquete pytest@9.2.0 y a@b.c",
        "/home/runner/work/repo",
    ],
)
def test_permite_placeholders(line: str) -> None:
    assert pc.scan_text(line, "x", []) == []


@pytest.mark.unit
def test_lista_privada_por_palabra_y_sin_imprimir_valor(tmp_path: Path) -> None:
    lista = tmp_path / "denylist.txt"
    lista.write_text("# comentario\nproyecto-secreto\n", encoding="utf-8")
    import os

    os.environ["B2G_PRIVACY_DENYLIST"] = str(lista)
    try:
        deny = pc._denylist()
    finally:
        del os.environ["B2G_PRIVACY_DENYLIST"]
    hallazgos = pc.scan_text("ver proyecto-secreto/notas", "f.md", deny)
    assert hallazgos and "proyecto-secreto" not in " ".join(hallazgos)
    assert pc.scan_text("un proyecto-secretos distinto", "f.md", deny) == []


@pytest.mark.unit
def test_el_repo_esta_limpio_de_patrones_genericos() -> None:
    import subprocess

    files = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    hallazgos: list[str] = []
    for f in files:
        p = ROOT / f
        if (
            p.suffix.lower() in pc.SKIP_SUFFIXES
            or not p.is_file()
            or p.name == "privacy_check.py"
        ):
            continue
        hallazgos += pc.scan_text(p.read_text(encoding="utf-8", errors="ignore"), f, [])
    assert hallazgos == []
