"""constants — fuente única de vocabulario para bib2graph.

Capa base del grafo de dependencias: ``constants`` → núcleo puro → costuras → CLI.
Ningún módulo por debajo define estas constantes; todo el código las importa de aquí.

Un typo de columna falla en import/type-check (mypy), no en runtime tardío.
Cierra CONSTANTS de la Nota 06 (ADR 0023).
"""

from __future__ import annotations

from enum import StrEnum


class Col(StrEnum):
    """Nombres canónicos de columna del schema Arrow del Corpus.

    Coincide exactamente con ``CORPUS_SCHEMA`` en ``schemas.py``.
    Usar ``Col.X`` (no ``"x"`` literal) garantiza que un typo falla en
    import/type-check (mypy strict), no en runtime.

    Ejemplo::

        table.column(Col.REFERENCES_ID)
        row[Col.CURATION_STATUS]
        f"SELECT * FROM corpus_lane WHERE {Col.CURATION_STATUS} = 'accepted'"
        # (para SQL, usar Col.X.value)
    """

    # Identificadores
    ID = "id"
    PROVIDER = "provider"
    SOURCE_ID = "source_id"
    DOI = "doi"

    # Metadatos bibliográficos
    TITLE = "title"
    YEAR = "year"
    ABSTRACT = "abstract"
    SOURCE = "source"
    LANGUAGE = "language"
    PUBLISHER = "publisher"
    RESEARCH_AREAS = "research_areas"

    # Curación y procedencia
    IS_SEED = "is_seed"
    CURATION_STATUS = "curation_status"
    PROVENANCE = "provenance"

    # Autores
    AUTHORS_RAW = "authors_raw"
    AUTHORS_ID = "authors_id"
    AUTHORS_AFFILIATIONS = "authors_affiliations"

    # Keywords
    KEYWORDS_RAW = "keywords_raw"
    KEYWORDS_ID = "keywords_id"

    # Instituciones
    INSTITUTIONS_RAW = "institutions_raw"
    INSTITUTIONS_ID = "institutions_id"

    # Referencias y citantes
    REFERENCES_ID = "references_id"
    REFERENCES_DOI = "references_doi"
    CITED_BY_ID = "cited_by_id"

    # Tipo de obra y conteo global de citas del proveedor (ADR 0072)
    WORK_TYPE = "work_type"
    CITED_BY_COUNT = "cited_by_count"


class CurationStatus(StrEnum):
    """Valores canónicos del campo ``curation_status``.

    Única fuente de verdad; elimina los literales ``"candidate"``,
    ``"accepted"``, ``"rejected"`` dispersos en 11 archivos.
    """

    CANDIDATE = "candidate"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class NetworkKind(StrEnum):
    """Tipos de red bibliométrica disponibles.

    Fuente única para ``NetworkSpec.kind`` (``Literal``) y ``_QUICK_KINDS``
    en ``networks/facade.py``.  Los 5 kinds del Hito 2.
    """

    BIBLIOGRAPHIC_COUPLING = "bibliographic_coupling"
    COCITATION = "cocitation"
    AUTHOR_COLLAB = "author_collab"
    INSTITUTION_COLLAB = "institution_collab"
    KEYWORD_COOCCURRENCE = "keyword_cooccurrence"


class Provider(StrEnum):
    """Proveedor (motor de extracción) de una investigación (ADR 0053 D1).

    Un token por proveedor en todo el sistema: el valor del CLI (``--source``)
    es el valor persistido (``workspace.json.source``, ``equations.engine``,
    ``ProvenanceEvent.source``).  ``doaj`` (#252) es solo sembrador: sin grafo
    de citas (ver ``sources.registry.PROVIDERS``).
    """

    OPENALEX = "openalex"
    S2 = "s2"
    DOAJ = "doaj"


DEFAULT_PROVIDER = Provider.OPENALEX


_DOI_PREFIXES = (
    "https://doi.org/",
    "http://doi.org/",
    "https://dx.doi.org/",
    "http://dx.doi.org/",
    "https://www.doi.org/",
    "http://www.doi.org/",
    "doi.org/",
    "dx.doi.org/",
    "doi:",
)


def normalize_doi(raw: str | None) -> str | None:
    """DOI canónico: minúsculas, sin prefijo URL/``doi:``, o ``None`` si no es un DOI.

    Fuente única de la regla (ADR 0054 D1): la usan ``_compute_id``, todas las
    ``Source`` y ``service/resolve``.  Se recortan espacios, se pasa a minúsculas
    y se quitan los prefijos de ``_DOI_PREFIXES`` (repetidos, p. ej.
    ``doi:https://doi.org/10.1/x``).  Validación mínima: debe empezar con ``10.`` y
    tener un ``/``; lo demás (``n/a``, ``-``, ``10.1234``) devuelve ``None``.  No
    decodifica ``%xx`` ni recorta puntuación final.  Idempotente.

    Args:
        raw: DOI crudo (URL, con prefijo, con espacios) o ``None``.

    Returns:
        DOI canónico (``"10.1/x"``) o ``None``.
    """
    if not raw:
        return None
    s = raw.strip().lower()
    stripped = True
    while stripped:
        stripped = False
        for p in _DOI_PREFIXES:
            if s.startswith(p):
                s = s[len(p) :].strip()
                stripped = True
                break
    if not s.startswith("10.") or "/" not in s:
        return None
    return s


def doi_to_url(doi: str | None) -> str | None:
    """Deriva la URL canónica ``https://doi.org/<doi>`` a partir de un DOI.

    Criterio compartido por ``networks/decorate.py`` y ``service/reads.py``
    para evitar drift en la regla de derivación.

    Args:
        doi: String del DOI (sin prefijo URL), o ``None``.

    Returns:
        ``"https://doi.org/<doi>"`` si ``doi`` es un string no vacío;
        ``None`` en cualquier otro caso (None, vacío).
    """
    if isinstance(doi, str) and doi:
        return f"https://doi.org/{doi}"
    return None


def openalex_id_to_url(source_id: str | None) -> str | None:
    """Deriva la URL de OpenAlex ``https://openalex.org/<source_id>`` desde un id corto.

    ``source_id`` (``Col.SOURCE_ID``) es el id corto de OpenAlex (p. ej. ``W12345``)
    cuando el paper proviene de ``OpenAlexSource`` — las demás fuentes (p. ej.
    ``BibtexSource``) siempre lo dejan en ``None``, así que un ``source_id`` truthy
    es seguro de interpretar como id de OpenAlex.

    Args:
        source_id: Id corto de OpenAlex, o ``None``.

    Returns:
        ``"https://openalex.org/<source_id>"`` si ``source_id`` es un string no
        vacío; ``None`` en cualquier otro caso.
    """
    if isinstance(source_id, str) and source_id:
        return f"https://openalex.org/{source_id}"
    return None


def resolve_paper_url(doi: str | None, source_id: str | None) -> str | None:
    """URL canónica del paper: DOI primero, OpenAlex como fallback (#203).

    Precedencia: ``https://doi.org/<doi>`` si hay DOI; si no, y solo si hay
    ``source_id`` (OpenAlex), ``https://openalex.org/<source_id>``. ``None``
    si no hay ninguno de los dos — nunca inventa una URL.

    Reusa ``doi_to_url``/``openalex_id_to_url`` (fuente única de cada regla de
    derivación) para no duplicar el criterio de "string no vacío".

    Args:
        doi: DOI del paper (sin prefijo URL), o ``None``.
        source_id: Id corto de OpenAlex, o ``None``.

    Returns:
        La URL canónica, o ``None`` si no hay DOI ni ``source_id``.
    """
    return doi_to_url(doi) or openalex_id_to_url(source_id)


LIST_COLUMNS: frozenset[str] = frozenset(
    {
        Col.RESEARCH_AREAS,
        Col.AUTHORS_RAW,
        Col.AUTHORS_ID,
        Col.AUTHORS_AFFILIATIONS,
        Col.KEYWORDS_RAW,
        Col.KEYWORDS_ID,
        Col.INSTITUTIONS_RAW,
        Col.INSTITUTIONS_ID,
        Col.REFERENCES_ID,
        Col.REFERENCES_DOI,
        Col.CITED_BY_ID,
    }
)


# Kinds de red cuyo nodo es un paper id (Col.ID). Fuente única: ``constants`` (ADR 0023).
# Reemplaza las copias locales en ``networks/decorate.py``, ``networks/clusters.py``,
# ``exporters/arrow.py`` y ``service/export_network.py``. Si se suma un kind de paper
# (p. ej. ``direct_citation``), se agrega aquí y todos los imports lo ven.
PAPER_NETWORK_KINDS: frozenset[str] = frozenset(
    {NetworkKind.BIBLIOGRAPHIC_COUPLING, NetworkKind.COCITATION}
)


# Columnas de red tipada que ``exporters/arrow.py::arrow_with_network`` adhiere al
# Arrow del corpus (ADR 0052 D1). Son proyecciones de un artefacto de build, no
# contenido bibliográfico: ``compute_corpus_hash`` las excluye para que el mismo
# corpus exportado con y sin red tenga el mismo ``corpus_hash`` (ADR 0052 §Constraints).
ARROW_NETWORK_COLUMNS: frozenset[str] = frozenset(
    {
        "community_id",
        "degree_weighted",
        "intra_community_pagerank",
        "network_edges",
        "network_communities",
    }
)


# Fuente única de la sugerencia para poblar la co-citación (#357).  El comando que
# llena ``cited_by_id`` sin depender de la curación es ``b2g chain --direction forward``
# (ADR 0048); la pasada cited_by de ``b2g build`` solo corre con semillas
# ACEPTADAS.  status / read top / build / chain --preview reusan estas constantes.
COCITATION_FIX_COMMAND = "b2g chain --direction forward"
#: Arreglo de cualquier red cuando el carril está vacío (ADR 0076).
EMPTY_CORPUS_FIX_COMMAND = "b2g seed --equation '<ecuación>' --preview"
COCITATION_HINT = (
    f"Puebla la cocitación con `{COCITATION_FIX_COMMAND}` (puebla cited_by_id sin "
    "requerir semillas aceptadas, ADR 0048); la pasada cited_by de `b2g build` "
    "solo corre si hay semillas aceptadas (`b2g curate accept`)."
)
