"""bibtex — ``BibtexSource``: siembra un ``Corpus`` desde un archivo .bib.

Import de ``bibtexparser`` es PEREZOSO: se hace dentro de ``load()`` para no
acoplar el núcleo al extra ``[bibtex]``.  Si el extra falta, el error es claro
y apunta al comando de instalación.

Pre-procesador defensivo (bugfix T1 del sandbox): accede a todos los campos
con ``.get()`` y nunca falla por campo ausente.

BibTeX no soporta siembra por ecuación: ``seed()`` lanza ``NotImplementedError``
con un mensaje claro.

Mapeo de campos:
- ``author`` → ``authors_raw`` (``"Apellido, Nombre and …"`` → lista)
- ``title``, ``year``, ``journal``/``booktitle`` → ``title``, ``year``, ``source``
- ``doi`` → ``doi``
- ``keywords`` → ``keywords_raw``
- ``abstract`` → ``abstract``
- ``affiliation`` (campo no estándar) → ``authors_affiliations``
- ``publisher`` → ``publisher``

Ver ``docs/API.md`` §2, ADR 0018.
"""

from __future__ import annotations

import logging
import warnings
from datetime import UTC, datetime
from typing import Any

from bib2graph._text import read_text_lenient
from bib2graph.constants import (
    DEFAULT_PROVIDER,
    Col,
    CurationStatus,
    Provider,
    normalize_doi,
)
from bib2graph.corpus import Corpus, _rows_with_ids
from bib2graph.schemas import CORPUS_SCHEMA, ProvenanceEvent

from .base import SeedResult

logger = logging.getLogger(__name__)


def _parse_authors(raw: str) -> list[str]:
    """Separa la cadena de autores BibTeX en una lista.

    BibTeX usa ``"Apellido, Nombre and Apellido2, Nombre2"`` o
    ``"Nombre Apellido and …"``.  Separa por `` and `` (case-insensitive),
    quita espacios sobrantes y filtra vacíos.

    Args:
        raw: Cadena de autores del campo BibTeX.

    Returns:
        Lista de autores como strings.
    """
    if not raw:
        return []
    parts = [p.strip() for p in raw.split(" and ")]
    return [p for p in parts if p]


def _entry_to_row(
    entry: dict[str, Any],
    *,
    fetched_at: str,
    provider: Provider | str = DEFAULT_PROVIDER,
) -> dict[str, Any]:
    """Mapea una entrada bibtexparser al schema canónico.

    Acceso defensivo con ``.get()`` en todos los campos (bugfix T1: nunca
    ``entry["author"]`` → ``KeyError``).  Los campos opcionales ausentes
    quedan en ``None`` o ``[]``.

    Args:
        entry: Entrada de bibtexparser (dict de campos + metadatos).
        fetched_at: Timestamp ISO de la carga.
        provider: Carril (ADR 0053 D2.1) en el que se ingesta el registro.

    Returns:
        Dict con todas las columnas del schema canónico (sin ``id``, que
        calcula ``Corpus.add_paper``).
    """
    raw_authors = str(entry.get("author") or "")
    authors_raw = _parse_authors(raw_authors) or None

    # Afiliación: campo no estándar del .bib → authors_affiliations
    affiliation = str(entry.get("affiliation") or "")
    authors_affiliations: list[str] | None = [affiliation] if affiliation else None

    # Keywords: separadas por comas o punto y coma
    raw_kw = str(entry.get("keywords") or "")
    if raw_kw:
        kw_list = [k.strip() for k in raw_kw.replace(";", ",").split(",") if k.strip()]
        keywords_raw: list[str] | None = kw_list or None
    else:
        keywords_raw = None

    # Venue: preferir journal, luego booktitle
    _venue_raw = entry.get("journal") or entry.get("booktitle")
    venue = str(_venue_raw) if _venue_raw else None

    raw_year = entry.get("year")
    year: int | None = None
    if raw_year:
        try:
            year = int(str(raw_year).strip())
        except ValueError:
            year = None

    doi = normalize_doi(str(entry.get("doi") or ""))

    provenance_event = ProvenanceEvent(
        action="seeded",
        equation_id=None,
        chaining_hop=None,
        source="bibtex",
        fetched_at=fetched_at,
        decided_by=None,
        decided_at=None,
        # ADR 0050 D2 (#320): BibTeX no es ni seed de ecuación ni citante
        # forrajeado — source_kind queda None.
        source_kind=None,
    )

    return {
        # ADR 0053 D2.1: un .bib no es un proveedor; se ingesta en el carril
        # activo (la procedencia conserva source="bibtex").
        Col.PROVIDER: str(Provider(provider).value),
        Col.SOURCE_ID: None,
        Col.DOI: doi,
        Col.TITLE: str(entry.get("title") or "").strip() or "",
        Col.YEAR: year,
        Col.ABSTRACT: str(entry["abstract"]) if entry.get("abstract") else None,
        Col.SOURCE: venue,
        Col.LANGUAGE: None,
        Col.PUBLISHER: str(entry["publisher"]) if entry.get("publisher") else None,
        Col.RESEARCH_AREAS: None,
        Col.IS_SEED: True,
        Col.CURATION_STATUS: CurationStatus.CANDIDATE,
        Col.PROVENANCE: ProvenanceEvent.dump_list([provenance_event]),
        Col.AUTHORS_RAW: authors_raw,
        Col.AUTHORS_ID: None,
        Col.AUTHORS_AFFILIATIONS: authors_affiliations,
        Col.KEYWORDS_RAW: keywords_raw,
        Col.KEYWORDS_ID: None,
        Col.INSTITUTIONS_RAW: None,
        Col.INSTITUTIONS_ID: None,
        Col.REFERENCES_ID: None,
        Col.REFERENCES_DOI: None,
        Col.CITED_BY_ID: None,
        Col.WORK_TYPE: bibtex_entry_work_type(entry.get("ENTRYTYPE")),
        Col.CITED_BY_COUNT: None,
    }


#: ADR 0072: ``@tipo`` de BibTeX -> vocabulario de ``type`` de OpenAlex.  Un tipo
#: que no está aquí (``@misc``, ``@online``…) queda como ``other``.
BIBTEX_TO_WORK_TYPE: dict[str, str] = {
    "article": "article",
    "inproceedings": "article",
    "conference": "article",
    "book": "book",
    "inbook": "book-chapter",
    "incollection": "book-chapter",
    "phdthesis": "dissertation",
    "mastersthesis": "dissertation",
    "thesis": "dissertation",
    "techreport": "report",
    "report": "report",
    "unpublished": "preprint",
    "dataset": "dataset",
}


def bibtex_entry_work_type(entry_type: Any) -> str | None:
    """``ENTRYTYPE`` de una entrada BibTeX -> ``work_type`` (ADR 0072)."""
    key = str(entry_type or "").strip().lower()
    if not key:
        return None
    return BIBTEX_TO_WORK_TYPE.get(key, "other")


def _parse_bib_entries(
    bib_text: str, *, path: str = "<string>"
) -> list[dict[str, Any]]:
    """Parsea texto BibTeX con bibtexparser 2 y devuelve entradas como dicts.

    Reproduce el comportamiento de la carga con bibtexparser 1.x (ADR 0060):

    - ``@string`` resueltos y delimitadores (``{…}``/``"…"``) quitados
      (pila por defecto de 2.x);
    - nombres de campo en minúscula (1.x los normalizaba; 2.x los conserva);
    - LaTeX → Unicode (equivalente a ``convert_to_unicode`` de 1.x);
    - entradas con **citekey duplicado** se conservan (1.x las dejaba en
      ``entries``; 2.x las aparta como bloque fallido). El citekey no se usa
      para el ``id`` del paper, así que se renombra sin efecto visible;
    - si un middleware falla sobre una entrada, se conserva la entrada sin
      ese paso en vez de perderla.

    Los bloques con error de sintaxis irrecuperable se descartan (como en
    1.x) pero se registran con ``logger.warning``.

    Args:
        bib_text: Contenido del archivo ``.bib``.
        path: Ruta (solo para mensajes).

    Returns:
        Lista de dicts ``{"ENTRYTYPE", "ID", <campo>: <valor str>, …}`` en el
        orden del archivo.
    """
    from bibtexparser import middlewares as mw
    from bibtexparser.entrypoint import parse_string
    from bibtexparser.library import Library
    from bibtexparser.model import (
        DuplicateBlockKeyBlock,
        Entry,
        MiddlewareErrorBlock,
        ParsingFailedBlock,
    )

    # 1) Split sin middlewares: así los duplicados se recuperan ANTES de
    #    normalizar, y reciben las mismas transformaciones que el resto.
    raw = parse_string(bib_text, parse_stack=[])
    blocks: list[Any] = []
    for i, block in enumerate(raw.blocks):
        dup = (
            block.ignore_error_block
            if isinstance(block, DuplicateBlockKeyBlock)
            else None
        )
        if isinstance(dup, Entry):
            blocks.append(
                Entry(
                    dup.entry_type,
                    f"{dup.key}__dup{i}",
                    dup.fields,
                    dup.start_line,
                    dup.raw,
                )
            )
        else:
            blocks.append(block)
    library = Library(blocks)

    # 2) Pila equivalente a BibTexParser(common_strings=True) + convert_to_unicode.
    for middleware in (
        mw.ResolveStringReferencesMiddleware(),
        mw.RemoveEnclosingMiddleware(),
        mw.NormalizeFieldKeys(),
        mw.LatexDecodingMiddleware(),
    ):
        library = middleware.transform(library)

    entries: list[dict[str, Any]] = []
    failed = 0
    for block in library.blocks:
        if isinstance(block, MiddlewareErrorBlock) and isinstance(
            block.ignore_error_block, Entry
        ):
            block = block.ignore_error_block
        if isinstance(block, Entry):
            entry: dict[str, Any] = {"ENTRYTYPE": block.entry_type, "ID": block.key}
            for field in block.fields:
                entry[field.key] = field.value
            entries.append(entry)
        elif isinstance(block, ParsingFailedBlock):
            failed += 1

    if failed:
        logger.warning(
            "%d bloque(s) del archivo BibTeX '%s' no se pudieron parsear y se omitieron.",
            failed,
            path,
        )
    return entries


class BibtexSource:
    """Siembra un ``Corpus`` desde un archivo BibTeX.

    BibTeX es ``Source`` secundaria (ADR 0007): entrega el mínimo universal
    (título, año, autores, keywords) pero típicamente no referencias ni
    citantes.

    El import de ``bibtexparser`` es perezoso: se instala con el extra
    ``[bibtex]`` (``pip install "bib2graph[bibtex]"``).

    Example::

        source = BibtexSource()
        corpus = source.load("semillas.bib")
    """

    def __init__(self, provider: Provider | str = DEFAULT_PROVIDER) -> None:
        """Crea la fuente BibTeX.

        Args:
            provider: Carril (ADR 0053 D2.1) en el que se ingestan los
                registros del ``.bib`` (un ``.bib`` no es un proveedor: la
                frontera CLI pasa el carril activo).  Valor desconocido →
                ``ValueError``.
        """
        self._provider: Provider = Provider(provider)
        # Entradas del último ``load()`` descartadas por no tener título (H5):
        # lectura estructurada para la frontera CLI (además del UserWarning).
        self.skipped_entries: int = 0

    def seed(self, query: str) -> SeedResult:
        """No implementado: BibTeX no siembra por ecuación.

        Raises:
            NotImplementedError: Siempre. Usa ``load()`` en su lugar.
        """
        raise NotImplementedError(
            "BibtexSource no soporta siembra por ecuación. "
            "Usa load(path) para sembrar desde un archivo .bib. "
            "Para siembra por ecuación usa OpenAlexSource."
        )

    def load(self, path: str) -> Corpus:
        """Carga un archivo .bib como ``Corpus``.

        Todos los papers se marcan con ``is_seed=True`` y
        ``curation_status='candidate'``.  Campos faltantes quedan en ``None``
        (sin ``KeyError``, bugfix T1).

        Args:
            path: Ruta al archivo ``.bib``.

        Returns:
            ``Corpus`` con los papers del archivo.

        Raises:
            ImportError: Si ``bibtexparser`` no está instalado.
        """
        try:
            import bibtexparser  # noqa: F401  (import perezoso: verifica el extra)
        except ImportError as exc:
            raise ImportError(
                "bibtexparser no está instalado. "
                'Instala el extra: pip install "bib2graph[bibtex]" '
                "o uv sync --extra bibtex"
            ) from exc

        # G3-18: un .bib en cp1252 (gestores viejos en Windows) no revienta.
        bib_text, encoding_warning = read_text_lenient(path)
        if encoding_warning is not None:
            warnings.warn(encoding_warning, UserWarning, stacklevel=2)

        try:
            entries = _parse_bib_entries(bib_text, path=path)
        except Exception as exc:
            # R5: archivo .bib con error de parseo → warning accionable (no no-op silencioso).
            # bibtexparser puede emitir advertencias internas pero raramente lanza excepciones;
            # este try/except captura errores graves del parser (p.ej. encoding inesperado).
            raise ValueError(
                f"Error al parsear el archivo BibTeX '{path}': {exc}. "
                "Verifica que el archivo esté bien formado (codificación UTF-8, llaves balanceadas)."
            ) from exc

        # R5: detectar si el parser encontró errores/warnings internos y avisar.
        # bibtexparser no lanza excepciones en entradas mal formadas; las ignora silenciosamente.
        # Verificamos si hay entradas nulas o completamente vacías como proxy de parsing roto.
        if not entries:
            warnings.warn(
                f"El archivo BibTeX '{path}' no contiene entradas válidas o está vacío. "
                "Si el archivo tiene entradas, puede estar mal formado.",
                UserWarning,
                stacklevel=2,
            )

        fetched_at = datetime.now(UTC).isoformat()

        import pyarrow as pa

        rows: list[dict[str, Any]] = []
        skipped_no_title = 0
        for entry in entries:
            row = _entry_to_row(entry, fetched_at=fetched_at, provider=self._provider)
            # Saltar entradas sin título (no pueden cumplir el schema)
            if not row.get("title"):
                skipped_no_title += 1
                continue
            rows.append(row)

        self.skipped_entries = skipped_no_title
        if skipped_no_title > 0:
            warnings.warn(
                f"{skipped_no_title} entrada(s) del archivo BibTeX '{path}' se omitieron "
                "por no tener título (campo 'title' ausente o vacío).",
                UserWarning,
                stacklevel=2,
            )

        # R5: bulk load — construir la tabla Arrow de una vez y usar from_arrow
        # en vez del loop add_paper/clone que era O(n²).
        rows_complete = _rows_with_ids(rows) if rows else []
        if rows_complete:
            table = pa.Table.from_pylist(rows_complete, schema=CORPUS_SCHEMA)
            corpus = Corpus.from_arrow(table)
        else:
            corpus = Corpus.from_arrow(
                pa.table(
                    {col: [] for col in CORPUS_SCHEMA.names},
                    schema=CORPUS_SCHEMA,
                )
            )

        return corpus
