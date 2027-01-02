"""sources.reflist — Listas de referencias para ``seed --from-list`` (ADR 0068).

Núcleo puro (sin red ni store): lee una lista de referencias (``.txt`` con una
por línea, o ``.csv``/``.tsv`` con encabezado), extrae de cada entrada sus
identificadores (DOI, arXiv, id de OpenAlex) y, si es una cita libre, su título,
año y primer autor. También puntúa candidatos de OpenAlex contra una cita libre
de forma **determinista** (misma entrada + mismos candidatos → misma confianza).

La red la pone quien orquesta (``cli/commands/_seed_lists.py``); aquí solo hay
parseo y puntaje, testeables sin mocks.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bib2graph.constants import normalize_doi

__all__ = [
    "DEFAULT_MIN_CONFIDENCE",
    "RefEntry",
    "arxiv_doi",
    "load_reference_list",
    "parse_citation",
    "parse_reference_csv",
    "parse_reference_text",
    "score_candidate",
]

#: Umbral por defecto de ``--min-confidence`` para aceptar una cita libre.
DEFAULT_MIN_CONFIDENCE = 0.85

_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
_OPENALEX = re.compile(r"(?:openalex\.org/(?:works/)?)?\b(W\d{5,})\b", re.IGNORECASE)
_ARXIV_NEW = re.compile(
    r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE
)
_ARXIV_OLD = re.compile(
    r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)([a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?",
    re.IGNORECASE,
)
_ARXIV_BARE = re.compile(r"^(\d{4}\.\d{4,5})(?:v\d+)?$")
_YEAR_PAREN = re.compile(r"\((\d{4})[a-z]?\b")
_YEAR_ANY = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")
_LIST_PREFIX = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s+")
_TITLE_MARKS = (
    re.compile(r"\*([^*]{4,}?)\*"),
    re.compile(r"(?<!\w)_([^_]{4,}?)_(?!\w)"),
    re.compile(r"“([^”]{4,}?)”"),
    re.compile(r"\"([^\"]{4,}?)\""),
    re.compile(r"«([^»]{4,}?)»"),
)
_AFTER_YEAR = re.compile(r"\(\d{4}[^)]*\)\.?\s*(.+)")
_TRAILING = ".,;:)]}>"

_CSV_COLUMNS: dict[str, tuple[str, ...]] = {
    "doi": ("doi",),
    "arxiv": ("arxiv", "arxiv_id", "eprint"),
    "openalex_id": ("openalex_id", "openalex", "work_id", "id"),
    "title": ("title", "titulo", "título"),
    "year": ("year", "año", "anio", "publication_year"),
    "author": ("author", "authors", "autor", "autores", "first_author"),
    "citation": ("citation", "cita", "reference", "referencia", "ref"),
}


@dataclass(frozen=True)
class RefEntry:
    """Una entrada de la lista: lo que se pudo extraer de ella, sin red.

    ``line`` es el número de línea en el archivo (1-based, contando el
    encabezado en CSV), para que el reporte de no resueltos sea ubicable.
    """

    line: int
    raw: str
    doi: str | None = None
    arxiv: str | None = None
    openalex_id: str | None = None
    title: str | None = None
    year: int | None = None
    author: str | None = None

    @property
    def kind(self) -> str:
        """Identificador más fuerte de la entrada: ``doi``, ``openalex_id``,
        ``arxiv``, ``citation`` (título) o ``unparsed`` (nada utilizable)."""
        if self.doi:
            return "doi"
        if self.openalex_id:
            return "openalex_id"
        if self.arxiv:
            return "arxiv"
        if self.title:
            return "citation"
        return "unparsed"


def arxiv_doi(arxiv_id: str) -> str:
    """DOI de DataCite de un preprint de arXiv (``10.48550/arxiv.<id>``)."""
    return f"10.48550/arxiv.{arxiv_id.lower()}"


def _clean_doi(raw: str) -> str | None:
    return normalize_doi(raw.rstrip(_TRAILING))


def _find_doi(text: str) -> str | None:
    m = _DOI.search(text)
    return _clean_doi(m.group(1)) if m else None


def _find_arxiv(text: str) -> str | None:
    for rx in (_ARXIV_NEW, _ARXIV_OLD):
        m = rx.search(text)
        if m:
            return m.group(1).lower()
    bare = _ARXIV_BARE.match(text.strip())
    return bare.group(1) if bare else None


def _find_openalex(text: str) -> str | None:
    m = _OPENALEX.search(text)
    return m.group(1).upper() if m else None


def _first_author(prefix: str) -> str | None:
    """Apellido del primer autor: primera palabra antes de coma, ``&`` o ``et al``."""
    prefix = re.sub(r"\bet\s+al\.?", " ", prefix, flags=re.IGNORECASE)
    m = re.match(r"\s*([^\s,&;(]+)", prefix)
    if not m:
        return None
    token = m.group(1).strip(".")
    return token if len(token) >= 2 and not token.isdigit() else None


def _strip_ids(text: str) -> str:
    text = _DOI.sub(" ", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"arxiv\s*:\s*\S+", " ", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip()


def _title_of(text: str, year_match: re.Match[str] | None) -> str | None:
    for rx in _TITLE_MARKS:
        m = rx.search(text)
        if m:
            return m.group(1).strip(" .")
    if year_match is not None:
        after = _AFTER_YEAR.search(text[year_match.start() :])
        if after:
            title = re.split(r"\.\s|\s[\u2014\u2013]\s", after.group(1))[0].strip(" .")
            return title or None
        return None
    stripped = _strip_ids(text).strip(" .")
    # Sin año ni marcas: la línea entera es el título si parece uno.
    return stripped if len(stripped.split()) >= 3 else None


def parse_citation(raw: str, *, line: int = 0) -> RefEntry:
    """Extrae identificadores y (título, año, primer autor) de una línea libre.

    Reglas deterministas: DOI/arXiv/id de OpenAlex por patrón; título entre
    ``*…*``/``_…_``/comillas, o el segmento que sigue a ``(AÑO).`` hasta el
    primer punto; año entre paréntesis o el primero de 4 dígitos plausible;
    primer autor = primera palabra antes de una coma. Lo que no se encuentra
    queda ``None`` (no se adivina).
    """
    text = _LIST_PREFIX.sub("", raw).strip()
    year_m = _YEAR_PAREN.search(text) or _YEAR_ANY.search(text)
    year = int(year_m.group(1)) if year_m else None
    author = _first_author(text[: year_m.start()]) if year_m else None
    title = _title_of(text, year_m)
    doi = _find_doi(text)
    arxiv = _find_arxiv(text)
    if doi and doi.startswith("10.48550/arxiv."):
        arxiv = arxiv or doi.removeprefix("10.48550/arxiv.")
    return RefEntry(
        line=line,
        raw=raw.strip(),
        doi=doi,
        arxiv=arxiv,
        openalex_id=_find_openalex(text),
        title=title,
        year=year,
        author=author,
    )


def parse_reference_text(text: str) -> list[RefEntry]:
    """Una referencia por línea; líneas vacías y las que empiezan con ``#`` se saltan."""
    entries: list[RefEntry] = []
    for i, line in enumerate(text.splitlines(), start=1):
        # Vacías, comentarios y separadores (``---``, ``***``) no son referencias.
        if line.lstrip().startswith("#") or not re.search(r"\w", line):
            continue
        entries.append(parse_citation(line, line=i))
    return entries


def _column_map(header: list[str]) -> dict[str, str]:
    lowered = {h.strip().lower(): h for h in header}
    found: dict[str, str] = {}
    for field, aliases in _CSV_COLUMNS.items():
        for alias in aliases:
            if alias in lowered:
                found[field] = lowered[alias]
                break
    return found


def _to_year(value: str | None) -> int | None:
    if not value:
        return None
    m = _YEAR_ANY.search(value)
    return int(m.group(1)) if m else None


def parse_reference_csv(text: str, *, delimiter: str | None = None) -> list[RefEntry]:
    """Lista tabular con encabezado; las columnas explícitas ganan sobre la cita.

    Columnas reconocidas (sin distinguir mayúsculas): ``doi``; ``arxiv``;
    ``openalex_id``/``openalex``/``id``; ``title``; ``year``; ``author``;
    ``citation``/``reference``. Hace falta al menos una.

    Raises:
        ValueError: Si el encabezado no trae ninguna columna reconocida.
    """
    if delimiter is None:
        sample = text.splitlines()[0] if text.strip() else ""
        delimiter = max((",", ";", "\t"), key=sample.count)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    cols = _column_map(list(reader.fieldnames or []))
    if not cols:
        expected = ", ".join(aliases[0] for aliases in _CSV_COLUMNS.values())
        raise ValueError(
            "La lista no trae ninguna columna reconocida en el encabezado "
            f"(se esperaba al menos una de: {expected})."
        )
    entries: list[RefEntry] = []
    for i, row in enumerate(reader, start=2):

        def cell(field: str, row: dict[str, Any] = row) -> str | None:
            col = cols.get(field)
            value = (row.get(col) or "").strip() if col else ""
            return value or None

        cells = [cell(f) for f in cols]
        if not any(cells):
            continue
        citation = cell("citation")
        base = (
            parse_citation(citation, line=i) if citation else RefEntry(line=i, raw="")
        )
        doi = _find_doi(cell("doi") or "") or base.doi
        arxiv = _find_arxiv(cell("arxiv") or "") or base.arxiv
        oa = _find_openalex(cell("openalex_id") or "") or base.openalex_id
        raw = citation or " | ".join(c for c in cells if c)
        author_cell = cell("author")
        entries.append(
            RefEntry(
                line=i,
                raw=raw,
                doi=doi,
                arxiv=arxiv,
                openalex_id=oa,
                title=cell("title") or base.title,
                year=_to_year(cell("year")) or base.year,
                author=_first_author(author_cell) if author_cell else base.author,
            )
        )
    return entries


def load_reference_list(path: str | Path) -> list[RefEntry]:
    """Lee la lista según la extensión: ``.csv``/``.tsv`` tabular, el resto texto.

    Raises:
        FileNotFoundError: Si el archivo no existe.
        ValueError: Si la lista queda vacía o el CSV no trae columnas reconocidas.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"La lista '{p}' no existe. Verifica la ruta.")
    text = p.read_text(encoding="utf-8-sig")
    suffix = p.suffix.lower()
    if suffix == ".tsv":
        entries = parse_reference_csv(text, delimiter="\t")
    elif suffix == ".csv":
        entries = parse_reference_csv(text)
    else:
        entries = parse_reference_text(text)
    if not entries:
        raise ValueError(f"La lista '{p}' no tiene referencias (¿archivo vacío?).")
    return entries


def _norm(text: str | None) -> str:
    """Minúsculas, sin acentos ni puntuación, espacios colapsados."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_text = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", ascii_text.lower()).strip()


def _candidate_authors(work: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for a in work.get("authorships") or []:
        name = (a.get("author") or {}).get("display_name")
        if name:
            out.append(_norm(name))
    return out


def score_candidate(entry: RefEntry, work: dict[str, Any]) -> float:
    """Confianza (0-1) de que ``work`` (JSON de OpenAlex) sea la cita ``entry``.

    ``similitud de título * factor de año * factor de autor``:

    - título: ``token_sort_ratio`` de rapidfuzz sobre títulos normalizados; si
      el candidato es más largo (la cita omite el subtítulo), también se
      compara contra sus primeras N palabras, con un 5 % de descuento;
    - año: igual → 1; ±1 (preprint vs. publicado) → 0.95; otro → 0.6;
      sin año en la cita → 1; sin año en el candidato → 0.9;
    - autor: el apellido aparece entre los autores del candidato → 1; no
      aparece → 0.85; sin autor en la cita → 1;
    - una cita sin año **ni** autor se descuenta 10 %: el título solo no alcanza
      para títulos cortos o genéricos.

    Determinista: no depende del orden ni de la red.
    """
    from rapidfuzz import fuzz

    title = _norm(entry.title)
    cand_title = _norm(work.get("display_name") or work.get("title"))
    if not title or not cand_title:
        return 0.0
    sim = fuzz.token_sort_ratio(title, cand_title) / 100.0
    words, cand_words = title.split(), cand_title.split()
    if len(words) >= 2 and len(cand_words) > len(words):
        head = " ".join(cand_words[: len(words)])
        sim = max(sim, 0.95 * fuzz.ratio(title, head) / 100.0)
    year_factor = 1.0
    cand_year = work.get("publication_year")
    if entry.year is not None:
        if not isinstance(cand_year, int):
            year_factor = 0.9
        elif cand_year == entry.year:
            year_factor = 1.0
        elif abs(cand_year - entry.year) == 1:
            year_factor = 0.95
        else:
            year_factor = 0.6
    author_factor = 1.0
    if entry.author:
        surname = _norm(entry.author)
        names = _candidate_authors(work)
        if names and not any(surname in name.split() for name in names):
            author_factor = 0.85
    bare_factor = 0.9 if entry.year is None and not entry.author else 1.0
    return round(sim * year_factor * author_factor * bare_factor, 3)
