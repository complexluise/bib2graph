"""sources.roster — Siembra anclada en autores o institución (ADR 0068).

Núcleo puro (sin red): lee un roster de autores (``.csv``/``.tsv`` con
encabezado o ``.txt`` con uno por línea), normaliza ids de OpenAlex (``A…``),
ORCID y ROR, y compila el filtro nativo de OpenAlex que usa ``seed``
(``authorships.author.id:A1|A2``, ``authorships.institutions.ror:…``).

Un nombre sin id **no** se convierte en id aquí: la desambiguación (candidatos
con ORCID, afiliación y obras) la orquesta ``cli/commands/_seed_lists.py`` y la
confirma el usuario escribiendo el id en el roster.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "MAX_FILTER_VALUES",
    "RosterEntry",
    "authors_filter",
    "institution_filter",
    "load_author_roster",
    "normalize_author_id",
    "normalize_orcid",
    "parse_institutions",
    "parse_roster_csv",
    "parse_roster_text",
]

#: OpenAlex admite hasta 100 valores OR (``a|b|…``) por filtro.
MAX_FILTER_VALUES = 100

_AUTHOR_ID = re.compile(r"(?:openalex\.org/(?:authors/)?)?\b(A\d{5,})\b", re.IGNORECASE)
_ORCID = re.compile(r"\b(\d{4}-\d{4}-\d{4}-\d{3}[\dX])\b", re.IGNORECASE)
_ROR = re.compile(r"^(?:https?://)?(?:www\.)?(?:ror\.org/)?(0[a-z0-9]{6}\d{2})/?$")
_INSTITUTION_ID = re.compile(
    r"^(?:https?://)?(?:openalex\.org/(?:institutions/)?)?(I\d{4,})$", re.IGNORECASE
)

_ROSTER_COLUMNS: dict[str, tuple[str, ...]] = {
    "openalex_id": ("openalex_id", "openalex", "author_id", "id"),
    "orcid": ("orcid",),
    "name": ("name", "nombre", "persona", "display_name", "author", "autor"),
}


@dataclass(frozen=True)
class RosterEntry:
    """Una fila del roster: el id (si lo trae), el ORCID y el nombre para mostrar."""

    line: int
    name: str | None = None
    openalex_id: str | None = None
    orcid: str | None = None


def normalize_author_id(value: str | None) -> str | None:
    """``https://openalex.org/A123`` / ``a123`` → ``A123``; otra cosa → ``None``."""
    if not value:
        return None
    m = _AUTHOR_ID.search(value.strip())
    return m.group(1).upper() if m else None


def normalize_orcid(value: str | None) -> str | None:
    """``https://orcid.org/0000-…`` → ``0000-…`` (X final en mayúscula)."""
    if not value:
        return None
    m = _ORCID.search(value.strip())
    return m.group(1).upper() if m else None


def _entry(
    line: int, name: str | None, oa: str | None, orcid: str | None
) -> RosterEntry:
    return RosterEntry(
        line=line,
        name=(name or "").strip() or None,
        openalex_id=normalize_author_id(oa),
        orcid=normalize_orcid(orcid),
    )


def parse_roster_text(text: str) -> list[RosterEntry]:
    """Uno por línea: id ``A…``, ORCID o nombre. ``#`` comenta."""
    out: list[RosterEntry] = []
    for i, line in enumerate(text.splitlines(), start=1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        oa = normalize_author_id(s)
        orcid = normalize_orcid(s)
        name = None if (oa or orcid) else s
        out.append(RosterEntry(line=i, name=name, openalex_id=oa, orcid=orcid))
    return out


def parse_roster_csv(text: str, *, delimiter: str | None = None) -> list[RosterEntry]:
    """Roster tabular: columnas ``openalex_id``/``id``, ``orcid`` y ``name``/``persona``.

    Raises:
        ValueError: Si el encabezado no trae ninguna columna reconocida.
    """
    if delimiter is None:
        sample = text.splitlines()[0] if text.strip() else ""
        delimiter = max((",", ";", "\t"), key=sample.count)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    lowered = {h.strip().lower(): h for h in reader.fieldnames or []}
    cols: dict[str, str] = {}
    for field, aliases in _ROSTER_COLUMNS.items():
        for alias in aliases:
            if alias in lowered:
                cols[field] = lowered[alias]
                break
    if not cols:
        raise ValueError(
            "El roster no trae ninguna columna reconocida en el encabezado "
            "(se esperaba al menos una de: openalex_id, orcid, name)."
        )
    out: list[RosterEntry] = []
    for i, row in enumerate(reader, start=2):
        values = {f: (row.get(c) or "").strip() for f, c in cols.items()}
        if not any(values.values()):
            continue
        out.append(
            _entry(
                i, values.get("name"), values.get("openalex_id"), values.get("orcid")
            )
        )
    return out


def load_author_roster(path: str | Path) -> list[RosterEntry]:
    """Lee el roster según la extensión (``.csv``/``.tsv`` tabular, el resto texto).

    Raises:
        FileNotFoundError: Si el archivo no existe.
        ValueError: Si queda vacío o el CSV no trae columnas reconocidas.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"El roster '{p}' no existe. Verifica la ruta.")
    text = p.read_text(encoding="utf-8-sig")
    suffix = p.suffix.lower()
    if suffix == ".tsv":
        entries = parse_roster_csv(text, delimiter="\t")
    elif suffix == ".csv":
        entries = parse_roster_csv(text)
    else:
        entries = parse_roster_text(text)
    if not entries:
        raise ValueError(f"El roster '{p}' no tiene autores (¿archivo vacío?).")
    return entries


def _check_size(values: list[str], what: str) -> None:
    if len(values) > MAX_FILTER_VALUES:
        raise ValueError(
            f"{len(values)} {what} superan el máximo de {MAX_FILTER_VALUES} valores "
            "por filtro de OpenAlex: parte la lista y siembra los lotes en serie en el "
            "mismo workspace."
        )


def authors_filter(author_ids: list[str]) -> str:
    """``authorships.author.id:A1|A2`` (orden de entrada, sin repetidos).

    Raises:
        ValueError: Si la lista está vacía o supera ``MAX_FILTER_VALUES``.
    """
    ids = list(dict.fromkeys(author_ids))
    if not ids:
        raise ValueError("No hay ids de autor para sembrar.")
    _check_size(ids, "autores")
    return "authorships.author.id:" + "|".join(ids)


def parse_institutions(values: list[str]) -> tuple[str, list[str]]:
    """``("ror", ["https://ror.org/…"])`` o ``("id", ["I…"])``, sin repetidos.

    Raises:
        ValueError: Si un valor no es ROR ni ``I…``, si se mezclan ambos tipos o
            si se supera ``MAX_FILTER_VALUES``.
    """
    rors: list[str] = []
    inst_ids: list[str] = []
    for raw in values:
        for part in raw.split(","):
            v = part.strip()
            if not v:
                continue
            m_ror = _ROR.match(v.lower())
            m_inst = _INSTITUTION_ID.match(v)
            if m_ror:
                rors.append("https://ror.org/" + m_ror.group(1))
            elif m_inst:
                inst_ids.append(m_inst.group(1).upper())
            else:
                raise ValueError(
                    f"--institution {v!r} no es un ROR (p. ej. 0abcdef12 o "
                    "https://ror.org/0abcdef12) ni un id de institución de OpenAlex "
                    "(I…)."
                )
    if rors and inst_ids:
        raise ValueError(
            "--institution mezcla ROR e ids I… de OpenAlex: usa un solo tipo por seed."
        )
    if not rors and not inst_ids:
        raise ValueError("--institution está vacío.")
    if rors:
        rors = list(dict.fromkeys(rors))
        _check_size(rors, "instituciones")
        return "ror", rors
    inst_ids = list(dict.fromkeys(inst_ids))
    _check_size(inst_ids, "instituciones")
    return "id", inst_ids


def institution_filter(values: list[str]) -> str:
    """Filtro de institución desde ROR (con o sin URL) o id ``I…`` de OpenAlex.

    ROR → ``authorships.institutions.ror:https://ror.org/<ror>``; ``I…`` →
    ``authorships.institutions.id:I…``. No se mezclan en un mismo ``seed``
    (serían dos filtros en AND, no un OR).

    Raises:
        ValueError: Si un valor no es ROR ni ``I…``, si se mezclan ambos tipos o
            si se supera ``MAX_FILTER_VALUES``.
    """
    kind, parsed = parse_institutions(values)
    return f"authorships.institutions.{kind}:" + "|".join(parsed)
