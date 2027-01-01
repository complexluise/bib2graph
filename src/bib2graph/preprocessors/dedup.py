"""preprocessors.dedup — deduplicación fuzzy determinista de autores y keywords.

Además (#441, ADR 0070): ``group_work_versions`` agrupa versiones del mismo
trabajo (preprint vs publicado, arXiv v1/v2, registros partidos) y elige el
canónico; lo usa ``curate dedup`` y es reutilizable para el canon de refs.

Implementa ``deduplicate_authors`` y ``deduplicate_keywords``: funciones puras
que colapsan variantes ortográficas cercanas en un único canónico, operando
sobre ``authors_id`` y ``keywords_id`` respectivamente (NUNCA sobre ``_raw``).

Decisiones de diseño (ADR 0017 / Hito 7, actualizado #88):
- Librería: ``rapidfuzz`` (dependencia del núcleo desde #88; ya no es extra).
  El import es de nivel de módulo: importar este módulo requiere rapidfuzz.
- Scorer: ``rapidfuzz.fuzz.token_sort_ratio``.  Ordena los tokens antes de
  comparar, lo que maneja variantes de orden en nombres de autores
  (``"smith john"`` vs ``"john smith"``) y en frases multi-palabra de keywords.
  Devuelve 0-100; se compara contra ``threshold * 100``.
- Agrupamiento: componentes conexos sobre el grafo de similitud (si A~B y
  B~C, {A,B,C} forman un cluster).  Las variantes se iteran en orden
  lexicográfico (``sorted``) para determinismo byte a byte.
- Canónico del cluster: variante más frecuente (en cuántos papers aparece);
  desempate por id ascendente (lexicográfico).
- Orden dentro de las listas remapeadas: orden de primera aparición tras el
  remapeo (preserva el orden original de la lista por paper, colapsando
  duplicados).  Determinista porque Arrow entrega orden estable.
- Idempotencia garantizada: tras el colapso, ningún par de variantes
  restantes supera el threshold (el canónico se mapea a sí mismo).
- NO muta la entrada: semántica de valor, devuelve ``Corpus`` nuevo.
- Registra ``PreprocRef`` en el Manifest con librería, versión, threshold y
  número de clusters colapsados (auditoría/reproducibilidad, ADR 0017).

Ver docs/API.md §6, ADR 0017.
"""

from __future__ import annotations

import importlib.metadata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import rapidfuzz.fuzz as _fuzz  # rapidfuzz es dependencia del núcleo (#88)

if TYPE_CHECKING:
    from bib2graph.corpus import Corpus


def _rapidfuzz_version() -> str:
    """Devuelve la versión instalada de rapidfuzz, o 'unknown' si falla."""
    try:
        return importlib.metadata.version("rapidfuzz")
    except Exception:
        return "unknown"


def _build_clusters(
    variants: list[str],
    threshold: float,
) -> list[frozenset[str]]:
    """Agrupa variantes en componentes conexos por similitud ≥ threshold.

    Itera los pares de variantes en orden lexicográfico para garantizar
    determinismo.  La transitividad se resuelve con Union-Find (si A~B y B~C,
    {A,B,C} forman un cluster).

    Args:
        variants: Lista de variantes distintas ordenadas lexicográficamente.
        threshold: Umbral de similitud en [0, 1].  Se compara contra
            ``token_sort_ratio / 100``.

    Returns:
        Lista de frozensets, cada uno representando un cluster de variantes.
    """
    # Union-Find simple con path compression
    parent: dict[str, str] = {v: v for v in variants}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            # Raíz lexicográficamente menor gana (determinismo)
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    threshold_100 = threshold * 100
    for i, va in enumerate(variants):
        for vb in variants[i + 1 :]:
            score = float(_fuzz.token_sort_ratio(va, vb))
            if score >= threshold_100:
                union(va, vb)

    groups: dict[str, set[str]] = {}
    for v in variants:
        root = find(v)
        groups.setdefault(root, set()).add(v)

    return [frozenset(g) for g in groups.values()]


def _canonical_of_cluster(
    cluster: frozenset[str],
    freq: dict[str, int],
) -> str:
    """Elige el canónico del cluster: más frecuente, desempate lexicográfico.

    Clave: ``(-frecuencia, variante)`` → ``min`` devuelve la más frecuente
    y, ante empate, la lexicográficamente menor (id ascendente).

    Args:
        cluster: Conjunto de variantes del cluster.
        freq: Frecuencia de cada variante en el corpus (nº de papers).

    Returns:
        Variante canónica del cluster.
    """
    return min(cluster, key=lambda v: (-freq.get(v, 0), v))


def _compute_freq(rows: list[dict[str, object]], col: str) -> dict[str, int]:
    """Cuenta en cuántos papers aparece cada variante de la columna ``col``.

    Args:
        rows: Filas del corpus como lista de dicts.
        col: Nombre de la columna de tipo ``list[str] | None``.

    Returns:
        Dict ``{variante: frecuencia}`` (frecuencia = nº de papers distintos).
    """
    freq: dict[str, int] = {}
    for row in rows:
        variants = row.get(col)
        if not isinstance(variants, list):
            continue
        seen_in_row: set[str] = set()
        for v in variants:
            if isinstance(v, str) and v not in seen_in_row:
                freq[v] = freq.get(v, 0) + 1
                seen_in_row.add(v)
    return freq


def _remap_rows(
    rows: list[dict[str, object]],
    col: str,
    remap: dict[str, str],
) -> list[dict[str, object]]:
    """Aplica el mapa de variante→canónico a la columna ``col`` de cada fila.

    Orden dentro de la lista resultante: orden de primera aparición tras el
    remapeo (los duplicados que surgen por el colapso se eliminan).

    Args:
        rows: Filas del corpus como lista de dicts.
        col: Nombre de la columna a remapear.
        remap: Dict ``{variante: canónico}``.

    Returns:
        Nueva lista de filas con la columna remapeada.
    """
    result: list[dict[str, object]] = []
    for row in rows:
        variants = row.get(col)
        if not isinstance(variants, list):
            result.append(dict(row))
            continue
        new_vals: list[str] = []
        seen: set[str] = set()
        for v in variants:
            if not isinstance(v, str):
                continue
            canonical = remap.get(v, v)
            if canonical not in seen:
                seen.add(canonical)
                new_vals.append(canonical)
        new_row = dict(row)
        new_row[col] = new_vals if new_vals else None
        result.append(new_row)
    return result


def _deduplicate_col(
    corpus: Corpus,
    *,
    col: str,
    threshold: float,
    preproc_name: str,
) -> tuple[Corpus, int]:
    """Núcleo de deduplicación fuzzy sobre una columna de lista de strings.

    Común a autores y keywords.  Devuelve el Corpus nuevo y el nº de clusters
    colapsados (clusters con más de una variante).

    Args:
        corpus: Corpus de entrada (no muta).
        col: Nombre de la columna (``authors_id`` o ``keywords_id``).
        threshold: Umbral de similitud en [0, 1].
        preproc_name: Nombre del preprocesador para registrar en el Manifest.

    Returns:
        Tupla ``(Corpus nuevo, nº de clusters colapsados)``.
    """
    import pyarrow as pa

    from bib2graph.corpus import Corpus as _Corpus
    from bib2graph.corpus import PreprocRef
    from bib2graph.schemas import CORPUS_SCHEMA

    rows = corpus.to_arrow().to_pylist()

    freq = _compute_freq(rows, col)
    if not freq:
        # Sin variantes: corpus sin cambios
        return corpus, 0

    # ordenadas para determinismo byte a byte
    variants_sorted = sorted(freq.keys())

    clusters = _build_clusters(variants_sorted, threshold)

    # solo los clusters con > 1 variante incrementan n_collapsed
    n_collapsed = 0
    remap: dict[str, str] = {}
    for cluster in clusters:
        canonical = _canonical_of_cluster(cluster, freq)
        if len(cluster) > 1:
            n_collapsed += 1
        for v in cluster:
            remap[v] = canonical

    remapped_rows = _remap_rows(rows, col, remap)

    new_table = pa.Table.from_pylist(remapped_rows, schema=CORPUS_SCHEMA)
    new_corpus = _Corpus.from_arrow(new_table)

    rf_version = _rapidfuzz_version()
    preproc_ref = PreprocRef(
        name=preproc_name,
        params={
            "library": "rapidfuzz",
            "rapidfuzz_version": rf_version,
            "scorer": "token_sort_ratio",
            "threshold": str(threshold),
            "n_clusters_collapsed": str(n_collapsed),
        },
    )
    new_manifest = corpus.manifest.model_copy(
        update={"preprocessors": [*corpus.manifest.preprocessors, preproc_ref]}
    )
    return new_corpus.with_manifest(new_manifest), n_collapsed


def remap_plan(
    touched_freq: Mapping[str, int],
    base_freq: Mapping[str, int],
    *,
    threshold: float,
) -> dict[str, str]:
    """Remapeo variante → canónico de ``_deduplicate_col`` sin comparar todo contra todo.

    Ingesta incremental (ADR 0071).  ``base_freq`` son las variantes (y sus
    frecuencias) de las filas que la ingesta NO toca; el llamador garantiza
    que ya son un punto fijo del dedup, es decir, que ningún par de ellas
    alcanza el ``threshold`` (lo son tras cualquier ``_deduplicate_col``).
    ``touched_freq`` son las de las filas entrantes o actualizadas.  Con esa
    premisa, las únicas aristas del grafo de similitud tocan al menos una
    variante nueva (de ``touched_freq`` y ausente de ``base_freq``): basta
    comparar cada nueva contra todas, no todas contra todas.  Con
    ``base_freq`` vacío es el dedup completo.

    Da la misma partición y el mismo canónico (más frecuente sobre base +
    tocadas; desempate lexicográfico) que ``_deduplicate_col`` sobre la unión.
    ``rapidfuzz.process.extract`` solo preselecciona candidatos con un margen
    de un punto; cada par se confirma con la misma llamada que
    ``_build_clusters`` (``token_sort_ratio(menor, mayor) >= threshold*100``).

    Args:
        touched_freq: Frecuencias de las variantes de las filas tocadas.
        base_freq: Frecuencias de las variantes del resto de las filas.
        threshold: Umbral de similitud en [0, 1].

    Returns:
        Solo las variantes que cambian: ``{variante: canónico}`` con
        ``variante != canónico``.
    """
    import rapidfuzz.process as _process

    freq: dict[str, int] = dict(base_freq)
    for v, n in touched_freq.items():
        freq[v] = freq.get(v, 0) + n
    new = sorted(v for v in touched_freq if v not in base_freq)
    if not new:
        return {}
    base_sorted = sorted(base_freq)

    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    threshold_100 = threshold * 100
    cutoff = max(0.0, threshold_100 - 1.0)
    for i, va in enumerate(new):
        # Cada par nuevo-nuevo una sola vez (contra las posteriores).
        choices = base_sorted + new[i + 1 :]
        if not choices:
            continue
        for vb, _score, _idx in _process.extract(
            va,
            choices,
            scorer=_fuzz.token_sort_ratio,
            score_cutoff=cutoff,
            limit=None,
        ):
            lo, hi = (va, vb) if va < vb else (vb, va)
            if float(_fuzz.token_sort_ratio(lo, hi)) >= threshold_100:
                ra, rb = find(lo), find(hi)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)

    groups: dict[str, set[str]] = {}
    for v in list(parent):
        groups.setdefault(find(v), set()).add(v)
    remap: dict[str, str] = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        canonical = _canonical_of_cluster(frozenset(members), freq)
        for v in members:
            if v != canonical:
                remap[v] = canonical
    return remap


def remap_rows(
    rows: list[dict[str, object]], col: str, remap: dict[str, str]
) -> list[dict[str, object]]:
    """``_remap_rows`` público: aplica ``remap`` a ``col`` como el dedup de ingesta.

    Además de remapear, deduplica cada lista (orden de primera aparición),
    descarta los no-``str`` y convierte la lista vacía en ``None``.
    """
    return _remap_rows(rows, col, remap)


def variant_freq(rows: list[dict[str, object]], col: str) -> dict[str, int]:
    """``_compute_freq`` público: en cuántas filas aparece cada variante de ``col``."""
    return _compute_freq(rows, col)


def deduplicate_authors(
    corpus: Corpus,
    *,
    threshold: float = 0.92,
) -> Corpus:
    """Deduplica variantes de ``authors_id`` usando similitud fuzzy.

    Colapsa variantes ortográficas de autores que superan el ``threshold``
    de similitud (``token_sort_ratio`` de rapidfuzz).  El canónico es la
    variante más frecuente en el corpus; ante empate, la lexicográficamente
    menor.

    Solo opera sobre ``authors_id`` (campo ``_id``); ``authors_raw`` no se
    modifica (fuente reversible).

    Idempotente: una segunda pasada no cambia el resultado.
    ``rapidfuzz`` es dependencia del núcleo; siempre disponible.

    Args:
        corpus: Corpus de entrada (no muta).
        threshold: Umbral de similitud en [0, 1].  Default 0.92 (más alto
            que keywords para minimizar colapso de homónimos).

    Returns:
        Nuevo Corpus con ``authors_id`` deduplicado y ``PreprocRef``
        registrado en el Manifest.
    """
    from bib2graph.constants import Col

    result, _ = _deduplicate_col(
        corpus,
        col=Col.AUTHORS_ID,
        threshold=threshold,
        preproc_name="deduplicate_authors",
    )
    return result


def deduplicate_keywords(
    corpus: Corpus,
    *,
    threshold: float = 0.90,
) -> Corpus:
    """Deduplica variantes de ``keywords_id`` usando similitud fuzzy.

    Colapsa variantes ortográficas de keywords que superan el ``threshold``
    de similitud (``token_sort_ratio`` de rapidfuzz).  El canónico es la
    variante más frecuente en el corpus; ante empate, la lexicográficamente
    menor.

    Solo opera sobre ``keywords_id`` (campo ``_id``); ``keywords_raw`` no se
    modifica (fuente reversible).

    Idealmente se llama después del thesaurus (Hito 5), pero no depende de él.
    Idempotente: una segunda pasada no cambia el resultado.
    ``rapidfuzz`` es dependencia del núcleo; siempre disponible.

    Args:
        corpus: Corpus de entrada (no muta).
        threshold: Umbral de similitud en [0, 1].  Default 0.90.

    Returns:
        Nuevo Corpus con ``keywords_id`` deduplicado y ``PreprocRef``
        registrado en el Manifest.
    """
    from bib2graph.constants import Col

    result, _ = _deduplicate_col(
        corpus,
        col=Col.KEYWORDS_ID,
        threshold=threshold,
        preproc_name="deduplicate_keywords",
    )
    return result


# ---------------------------------------------------------------------------
# Versiones del mismo trabajo (#441, ADR 0070)
# ---------------------------------------------------------------------------

#: Prefijos DOI de servidores de preprints y series de working papers:
#: SSRN, NBER, arXiv, Research Square, bioRxiv/medRxiv, OSF/PsyArXiv/SocArXiv,
#: Preprints.org, TechRxiv, ChemRxiv y Zenodo.
PREPRINT_DOI_PREFIXES: tuple[str, ...] = (
    "10.2139/",
    "10.3386/",
    "10.48550/",
    "10.21203/",
    "10.1101/",
    "10.31219/",
    "10.31234/",
    "10.31235/",
    "10.20944/",
    "10.36227/",
    "10.26434/",
    "10.5281/",
)

#: Marcas en el nombre de la venue (``source``) que delatan un preprint.
PREPRINT_VENUE_MARKERS: tuple[str, ...] = (
    "ssrn",
    "nber",
    "national bureau of economic research",
    "arxiv",
    "repec",
    "research square",
    "biorxiv",
    "medrxiv",
    "socarxiv",
    "psyarxiv",
    "osf preprints",
    "preprint",
    "working paper",
    "discussion paper",
)

_MIN_VERSION_TITLE_TOKENS = 3
_ROMAN = frozenset(
    {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii"}
)


def is_preprint(record: Mapping[str, Any]) -> bool:
    """``True`` si el registro parece un preprint o working paper (ADR 0070 D3).

    Mira el prefijo del DOI (``PREPRINT_DOI_PREFIXES``) y el nombre de la
    venue (``source``, contra ``PREPRINT_VENUE_MARKERS``, sin mayúsculas).
    """
    doi = str(record.get("doi") or "").lower()
    if doi.startswith(PREPRINT_DOI_PREFIXES):
        return True
    venue = str(record.get("source") or "").casefold()
    return any(m in venue for m in PREPRINT_VENUE_MARKERS)


@dataclass(frozen=True)
class VersionGroup:
    """Grupo de versiones del mismo trabajo (ADR 0070).

    Attributes:
        canonical: Id de la versión que se conserva.
        duplicates: Ids de las otras versiones, ordenados.
    """

    canonical: str
    duplicates: tuple[str, ...]

    @property
    def members(self) -> tuple[str, ...]:
        """Todos los ids del grupo, ordenados."""
        return tuple(sorted((self.canonical, *self.duplicates)))


def _ordinal_tokens(title_key: str) -> tuple[str, ...]:
    """Tokens numéricos o romanos del título (``part ii``, ``vol 3``)."""
    return tuple(t for t in title_key.split() if t.isdigit() or t in _ROMAN)


def _version_rank(
    record: Mapping[str, Any],
) -> tuple[bool, bool, bool, bool, int, str]:
    """Clave de orden: la menor es la versión canónica (ADR 0070 D3).

    Publicada antes que preprint; con DOI; con abstract; ya ``accepted``; año
    más reciente; id menor como desempate final.
    """
    year = record.get("year")
    return (
        is_preprint(record),
        not record.get("doi"),
        not record.get("abstract"),
        record.get("curation_status") != "accepted",
        -(int(year) if year is not None else 0),
        str(record["id"]),
    )


def group_work_versions(
    records: Iterable[Mapping[str, Any]],
    *,
    threshold: float = 0.90,
    year_window: int = 1,
) -> list[VersionGroup]:
    """Agrupa versiones del mismo trabajo y elige el canónico (ADR 0070).

    Función pura y determinista: no depende del orden de entrada.  Dos
    registros son versiones del mismo trabajo si comparten el apellido del
    primer autor (``equivalence.surname_key``), sus años difieren a lo sumo en
    ``year_window``, tienen los mismos tokens numéricos/romanos en el título
    (``Part I`` no se funde con ``Part II``) y la similitud
    ``rapidfuzz.fuzz.token_sort_ratio`` entre sus ``_title_key`` es
    ``>= threshold * 100``.  Los grupos se cierran por transitividad
    (union-find).  Un grupo con dos DOIs distintos que no son de preprint se
    descarta entero (ambiguo: no se adivina cuál es el trabajo).

    Registros no elegibles (título de menos de 3 tokens, sin año o sin primer
    autor) nunca se agrupan.  No traduce: el mismo trabajo en dos idiomas no
    se detecta.

    Reutilizable fuera del corpus (p. ej. para consolidar el canon de
    referencias, #435): solo necesita dicts con ``id``, ``title``, ``year``,
    ``authors_raw`` (lista) y, para elegir el canónico, ``doi``,
    ``abstract``, ``source`` y ``curation_status`` (opcionales).

    Args:
        records: Registros a agrupar (ids únicos).
        threshold: Similitud mínima de títulos en ``[0, 1]``.
        year_window: Diferencia máxima de años (``>= 0``).

    Returns:
        Grupos de dos o más versiones, ordenados por ``canonical``.

    Raises:
        ValueError: Si ``threshold`` no está en ``[0, 1]`` o ``year_window < 0``.
    """
    from bib2graph.corpus import _title_key
    from bib2graph.equivalence import surname_key

    if not 0.0 <= threshold <= 1.0:
        raise ValueError(f"threshold debe estar en [0, 1]; se recibió {threshold}.")
    if year_window < 0:
        raise ValueError(f"year_window debe ser >= 0; se recibió {year_window}.")

    by_id: dict[str, Mapping[str, Any]] = {}
    # apellido del primer autor -> [(id, title_key, year, ordinales)]
    blocks: dict[str, list[tuple[str, str, int, tuple[str, ...]]]] = {}
    for rec in records:
        id_ = str(rec["id"])
        by_id[id_] = rec
        title, year, authors = rec.get("title"), rec.get("year"), rec.get("authors_raw")
        if not title or year is None or not authors:
            continue
        tkey = _title_key(str(title))
        if len(tkey.split()) < _MIN_VERSION_TITLE_TOKENS:
            continue
        surname = surname_key(str(authors[0]) if authors[0] else None)
        if not surname:
            continue
        blocks.setdefault(surname, []).append(
            (id_, tkey, int(year), _ordinal_tokens(tkey))
        )

    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    threshold_100 = threshold * 100
    for surname in sorted(blocks):
        block = sorted(blocks[surname])
        for i, (ida, ta, ya, oa) in enumerate(block):
            for idb, tb, yb, ob in block[i + 1 :]:
                if abs(ya - yb) > year_window or oa != ob:
                    continue
                if float(_fuzz.token_sort_ratio(ta, tb)) < threshold_100:
                    continue
                parent.setdefault(ida, ida)
                parent.setdefault(idb, idb)
                ra, rb = find(ida), find(idb)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)

    members_by_root: dict[str, list[str]] = {}
    for id_ in parent:
        members_by_root.setdefault(find(id_), []).append(id_)

    groups: list[VersionGroup] = []
    for members in members_by_root.values():
        published_dois = {
            str(by_id[m].get("doi")).lower()
            for m in members
            if by_id[m].get("doi") and not is_preprint(by_id[m])
        }
        if len(published_dois) > 1:
            continue
        ordered = sorted(members, key=lambda m: _version_rank(by_id[m]))
        groups.append(
            VersionGroup(canonical=ordered[0], duplicates=tuple(sorted(ordered[1:])))
        )
    return sorted(groups, key=lambda g: g.canonical)
