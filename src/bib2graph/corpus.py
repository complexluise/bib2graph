"""corpus - wrapper de semántica de valor sobre ``TabularBackend``.

Implementa ``Corpus``, ``Manifest``, ``CorpusSnapshot`` y los submodelos del
Manifest (``EquationRef``, ``ChainingParams``, ``PreprocRef``, ``FilterStep``,
``EnricherRef``) según API.md §1.2-1.3 y las decisiones D1-D6 (ADR 0013).

A partir del Hito 1.5 el ``Corpus`` delega todas las operaciones sobre datos
en un ``TabularBackend`` (ADR 0015).  Por defecto usa ``InMemoryBackend``;
en el Hito 3 se podrá pasar un ``DuckDBBackend``.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel, Field

from bib2graph.backends import InMemoryBackend, ProviderMismatchError, TabularBackend
from bib2graph.backends.memory import (
    _merge_rows,
    compute_corpus_hash,
    table_providers,
)
from bib2graph.constants import DEFAULT_PROVIDER, Col, CurationStatus, normalize_doi
from bib2graph.schemas import (
    CORPUS_SCHEMA,
    SCHEMA_VERSION,
    PaperRow,
    SchemaError,
    validate_table,
)

# Re-exporta compute_corpus_hash con el nombre histórico que usan los tests
# del Hito 1 (``from bib2graph.corpus import _compute_corpus_hash``).
_compute_corpus_hash = compute_corpus_hash


# Clave de metadata del parquet con la ``SCHEMA_VERSION`` con la que se escribió.
_PARQUET_SCHEMA_VERSION_KEY = b"bib2graph.schema_version"


def _is_pre_v3(schema_version: str | None) -> bool:
    """``True`` si ``schema_version`` declara un esquema anterior a ``"3"``."""
    if schema_version is None:
        return False
    try:
        return int(schema_version) < 3
    except ValueError:
        return False


def read_corpus_parquet(
    path: str | Path, schema_version: str | None = None
) -> pa.Table:
    """Lee un ``corpus.parquet`` y lo devuelve con el schema canónico (compat v1/v2).

    ADR 0053 D2.3: los snapshots con ``schema_version="1"`` no tienen la columna
    ``provider`` (todo corpus pre-#253 es OpenAlex por construcción de la época);
    se completa con ``DEFAULT_PROVIDER`` igual que ``_provenance_compat`` completa
    ``source_kind`` al leer.  Lectura compat: el archivo en disco no se toca.

    ADR 0053 D3 (#254): un snapshot con ``schema_version < "3"`` se calculó con
    la clave ``tt`` vieja (``title.lower().strip()``); sus ids ``tt:`` se
    recalculan al cargar (``_recompute_tt_ids``) para que ``restore`` no duplique
    papers contra un store ya migrado.

    Fuente de la versión, por prioridad: (1) metadata del propio parquet
    (``bib2graph.schema_version``, sellada por ``Corpus.snapshot`` desde #254);
    (2) ``schema_version`` pasado por el llamador o, si es ``None``, el del
    ``manifest.json`` hermano; (3) la ausencia de la columna ``provider``
    (pre-v2, por lo tanto pre-v3).  Una clave ``schema_version`` ausente en el
    manifest, o un manifest ilegible, significan "versión desconocida": igual
    que sin manifest, no se recalcula (salvo por el criterio 3).

    Args:
        path: Ruta al ``corpus.parquet``.
        schema_version: ``schema_version`` del manifest del snapshot, si el
            llamador ya lo tiene.  ``None`` = leer el ``manifest.json`` hermano.

    Returns:
        Tabla Arrow con exactamente ``CORPUS_SCHEMA``.
    """
    path = Path(path)
    table = pq.read_table(str(path))
    meta = table.schema.metadata or {}
    sealed = meta.get(_PARQUET_SCHEMA_VERSION_KEY)
    pre_v3 = False
    if Col.PROVIDER not in table.column_names:
        pre_v3 = True  # sin columna provider => snapshot v1
        table = table.append_column(
            Col.PROVIDER,
            pa.array([DEFAULT_PROVIDER.value] * len(table), type=pa.string()),
        )
    if sealed is not None:
        schema_version = sealed.decode("utf-8")
        pre_v3 = False  # la versión sellada manda sobre la heurística de columnas
    elif schema_version is None:
        manifest_path = path.parent / "manifest.json"
        if manifest_path.exists():
            try:
                declared = json.loads(manifest_path.read_text(encoding="utf-8"))
                raw = declared.get("schema_version")
                # Clave ausente (None) = versión desconocida, no la cadena "None".
                schema_version = None if raw is None else str(raw)
            except (OSError, json.JSONDecodeError, AttributeError):
                schema_version = None  # manifest ilegible: versión desconocida
    # ADR 0072: un snapshot < "5" no trae ``work_type``/``cited_by_count``;
    # se completan con nulos (el dato no estaba, no se inventa).
    for field in CORPUS_SCHEMA:
        if field.name not in table.column_names:
            table = table.append_column(
                field, pa.array([None] * len(table), type=field.type)
            )
    table = table.select(CORPUS_SCHEMA.names).cast(CORPUS_SCHEMA)
    if pre_v3 or _is_pre_v3(schema_version):
        table = _recompute_tt_ids(table)
    # ADR 0054: la columna ``doi`` se normaliza SIEMPRE (también en un parquet
    # v4: puede haberlo escrito otra herramienta) y los ids ``doi:`` se
    # recalculan en consecuencia; ``_recompute_doi_ids`` es pura e idempotente.
    table = _recompute_doi_ids(
        table, reanchor="changed" if _is_at_least_v4(sealed, schema_version) else "all"
    )
    return table


def _is_at_least_v4(sealed: bytes | None, schema_version: str | None) -> bool:
    """``True`` si la versión conocida del snapshot es ``>= "4"`` (ADR 0054)."""
    version = sealed.decode("utf-8") if sealed is not None else schema_version
    if version is None:
        return False
    try:
        return int(version) >= 4
    except ValueError:
        return False


def _lib_version() -> str:
    """Devuelve la versión instalada de bib2graph.

    R5: fallback a ``'unknown'`` (no a ``'0.0.0'``).  Una versión inventada
    entra al ``Manifest`` y engaña sobre la reproducibilidad (Nota 06,
    catálogo de secundarios).  ``'unknown'`` es honesto.
    """
    try:
        import importlib.metadata as _meta

        return _meta.version("bib2graph")
    except Exception:
        return "unknown"


def _title_key(title: str) -> str:
    """Clave de título para el fallback ``tt`` de ``_compute_id`` (ADR 0053 D3).

    Función pura, sin fuzzy.  Pasos, en este orden:

    1. ``casefold`` PRIMERO (``"ß"`` -> ``"ss"``; ``"İ"`` -> ``"i"`` + U+0307).
    2. ``NFKD`` (descompone compatibilidad: ancho completo, ligaduras; separa
       diacríticos) y ``casefold`` otra vez: NFKD puede producir mayúsculas
       (``"™"`` -> ``"TM"``, ``"№"`` -> ``"No"``); sin el segundo casefold la
       función no sería idempotente.
    3. Se descartan las marcas combinantes (``Mn``) y los caracteres de formato
       (``Cf``: guion blando, ZWSP, BOM), SIN convertirlos en espacio, para que
       ``"Self­organization"`` == ``"Selforganization"``.
    4. La puntuación (categoría Unicode ``P*``) se reemplaza por un espacio, no
       se borra: ``Self-Organization`` y ``Self organization`` coinciden.  Los
       símbolos (``S*``, p. ej. ``+``) se conservan: ``C++`` no se funde con ``C``.
    5. Espacios colapsados y recortados.

    Idempotente: ``_title_key(_title_key(x)) == _title_key(x)``.

    Args:
        title: Título crudo.

    Returns:
        Título normalizado.  Es ``""`` si el título es solo puntuación/vacío;
        ``_compute_id`` no usa esa clave (ver su docstring).
    """
    s = unicodedata.normalize("NFKD", title.casefold()).casefold()
    s = "".join(c for c in s if unicodedata.category(c) not in ("Mn", "Cf"))
    s = "".join(" " if unicodedata.category(c).startswith("P") else c for c in s)
    return " ".join(s.split())


def _tt_title_part(title: str | None) -> str:
    """Parte de título de la clave ``tt``: ``_title_key``, o la clave previa a #254.

    Un título de solo puntuación (``"..."``, ``"???"``, ``"—"``) normaliza a
    ``""`` y todos colisionarían en ``"|year"``.  En ese caso (y para título
    vacío/``None``) se usa la clave anterior, ``title.lower().strip()``: sin
    fusión nueva, comportamiento idéntico al previo.
    """
    title = title or ""
    return _title_key(title) or title.lower().strip()


# Identidad canónica: doi > source_id > título+año (D1, ADR 0036; clave tt: ADR 0053 D3)
def _compute_id(
    doi: str | None,
    source_id: str | None,
    title: str,
    year: int | None,
) -> str:
    """Computa el ``id`` canónico de un paper (D1', ADR 0036).

    Precedencia: doi > source_id > título+año.

    El DOI es el identificador interoperable entre motores: un paper con DOI
    tiene el mismo ``id`` venga de OpenAlex, de Semantic Scholar o de un ``.bib``.
    ``source_id`` es el fallback para papers sin DOI (antes de caer a título+año).

    La rama ``tt`` hashea ``f"{_title_key(title)}|{year}"``: título normalizado
    (casefold -> NFKD -> sin diacríticos -> puntuación a espacio -> espacios
    colapsados; ver ``_title_key``) y año exacto (``None`` -> ``"None"``).  Match
    exacto, sin fuzzy.  Si ``_title_key`` da ``""`` (título solo de puntuación,
    vacío o ``None``) se usa la clave previa ``title.lower().strip()``.  Las ramas ``doi`` y ``src`` no cambian.

    Args:
        doi: DOI del paper.  Se normaliza con ``constants.normalize_doi`` (ADR 0054);
            si no es un DOI válido (``n/a``) se ignora y la precedencia sigue a
            ``src``/``tt``.
        source_id: ID del motor de extracción (p. ej. ``W...`` de OpenAlex).
        title: Título del paper.
        year: Año de publicación.

    Returns:
        ``id`` con prefijo ``doi:``, ``src:`` o ``tt:``.
    """
    doi = normalize_doi(doi)
    if doi:
        valor = doi
        prefix = "doi"
    elif source_id:
        valor = source_id
        prefix = "src"
    else:
        valor = f"{_tt_title_part(title)}|{year}"
        prefix = "tt"
    digest = hashlib.sha256(valor.encode()).hexdigest()[:16]
    return f"{prefix}:{digest}"


def _recompute_doi_ids(
    table: pa.Table, *, reanchor: Literal["all", "changed", "none"] = "all"
) -> pa.Table:
    """Normaliza la columna ``doi`` y recalcula los ids ``doi:`` (ADR 0054).

    Pura.  ``doi`` pasa por ``normalize_doi`` en todas las filas; las filas con id
    ``doi:`` recalculan su id con ``_compute_id`` (un DOI basura cae a
    ``src:``/``tt:``).  Las ``src:``/``tt:`` no se re-anclan.  Si dos filas del
    mismo carril colapsan al mismo ``id`` se fusionan con ``_merge_rows``
    (``is_seed`` = OR), en la posición de la primera.

    Args:
        table: Tabla con ``CORPUS_SCHEMA``.
        reanchor: ``"all"`` recalcula todo id ``doi:`` (snapshots pre-v4);
            ``"changed"`` solo los de filas cuyo ``doi`` cambió al normalizar
            (snapshots >= v4: se confía en ids ya consistentes);  ``"none"``
            solo normaliza la columna ``doi`` (``Corpus.from_arrow``: los ids
            ya los calculó la fuente con ``_compute_id``).

    Returns:
        Tabla normalizada (la misma ``table`` si nada cambia).
    """
    dois = table.column(Col.DOI).to_pylist()
    new_dois = [normalize_doi(d) for d in dois]
    ids = table.column(Col.ID).to_pylist()
    sids = table.column(Col.SOURCE_ID).to_pylist()
    titles = table.column(Col.TITLE).to_pylist()
    years = table.column(Col.YEAR).to_pylist()
    # Solo se re-ancla si la columna ``doi`` tenía valor (``doi:`` con columna
    # NULL no da base para recalcular: se conserva el id).
    new_ids = [
        _compute_id(nd, sid, t or "", y)
        if reanchor != "none"
        and (reanchor == "all" or nd != od)
        and i is not None
        and i.startswith("doi:")
        and od is not None
        else i
        for i, od, nd, sid, t, y in zip(
            ids, dois, new_dois, sids, titles, years, strict=True
        )
    ]
    if new_ids == ids and new_dois == dois:
        return table
    table = table.set_column(
        table.schema.get_field_index(Col.DOI),
        CORPUS_SCHEMA.field(Col.DOI),
        pa.array(new_dois, type=pa.string()),
    ).set_column(
        table.schema.get_field_index(Col.ID),
        CORPUS_SCHEMA.field(Col.ID),
        pa.array(new_ids, type=pa.string()),
    )
    providers = table.column(Col.PROVIDER).to_pylist()
    keys = list(zip(new_ids, providers, strict=True))
    if len(set(keys)) == len(keys):
        return table
    merged: dict[tuple[str, str], dict[str, object]] = {}
    for row in table.to_pylist():
        key = (row[Col.ID], row[Col.PROVIDER])
        merged[key] = _merge_rows(merged[key], row) if key in merged else row
    return pa.Table.from_pylist(list(merged.values()), schema=CORPUS_SCHEMA)


def _recompute_tt_ids(table: pa.Table) -> pa.Table:
    """Recalcula los ids ``tt:`` de ``table`` con la clave vigente (ADR 0053 D3).

    Pura.  Solo toca filas cuyo ``id`` empieza con ``tt:`` (mantiene el prefijo y
    no re-ancla a ``doi:``/``src:``); el resto queda intacto.  Si dos filas del
    mismo carril colapsan al mismo ``id`` se fusionan con ``_merge_rows`` (D3 de
    ADR 0013), conservando la posición de la primera.

    Args:
        table: Tabla con ``CORPUS_SCHEMA``.

    Returns:
        Tabla con ids ``tt:`` recalculados (la misma ``table`` si no hay ninguno).
    """
    ids = table.column(Col.ID).to_pylist()
    tt_idx = [i for i, v in enumerate(ids) if v is not None and v.startswith("tt:")]
    if not tt_idx:
        return table
    titles = table.column(Col.TITLE).to_pylist()
    years = table.column(Col.YEAR).to_pylist()
    for i in tt_idx:
        ids[i] = _compute_id(None, None, titles[i] or "", years[i])
    providers = table.column(Col.PROVIDER).to_pylist()
    keys = list(zip(ids, providers, strict=True))
    table = table.set_column(
        table.schema.get_field_index(Col.ID),
        CORPUS_SCHEMA.field(Col.ID),
        pa.array(ids, type=pa.string()),
    )
    if len(set(keys)) == len(keys):
        return table
    merged: dict[tuple[str, str], dict[str, object]] = {}
    for row in table.to_pylist():
        key = (row[Col.ID], row[Col.PROVIDER])
        merged[key] = _merge_rows(merged[key], row) if key in merged else row
    return pa.Table.from_pylist(list(merged.values()), schema=CORPUS_SCHEMA)


def _rows_with_ids(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Pre-computa el ``id`` canónico (D1) para cada fila que no lo tenga.

    Función helper para el bulk-load (R5): los loaders construyen listas de
    filas sin ``id``; esta función las completa antes de armar la tabla Arrow
    de una vez con ``Corpus.from_arrow``.

    Args:
        rows: Lista de dicts con los datos de los papers.  Cada dict debe
            incluir al menos ``title``, ``is_seed`` y ``curation_status``.
            Si ya tiene ``id`` no se recalcula.

    Returns:
        Lista de dicts con ``id`` garantizado (calculado con D1 si ausente).
    """
    result = []
    for row in rows:
        row_copy = dict(row)
        if not row_copy.get(Col.ID):
            raw_year = row_copy.get(Col.YEAR)
            row_copy[Col.ID] = _compute_id(
                doi=str(row_copy[Col.DOI]) if row_copy.get(Col.DOI) else None,
                source_id=str(row_copy[Col.SOURCE_ID])
                if row_copy.get(Col.SOURCE_ID)
                else None,
                title=str(row_copy.get(Col.TITLE, "")),
                year=int(str(raw_year)) if raw_year is not None else None,
            )
        result.append(row_copy)
    return result


class EquationRef(BaseModel):
    """Referencia a una ecuación de búsqueda ejecutada.

    ADR 0050 (D1): se extiende con ``engine``/``params``/``created_at`` para
    persistirse en la tabla lateral ``equations`` del store vivo (no solo
    sellarse en el ``Manifest`` del snapshot). ``query`` sigue siendo la
    query EJECUTADA (traducida) por retrocompat con el uso histórico de este
    campo; la ecuación CRUDA vive en ``params["raw_query"]`` (superconjunto,
    ver ``params_json`` de la tabla ``equations``).

    Fields:
        equation_id: PK, formato ``eq-<YYYYMMDDTHHMMSS>`` (seed).
        query: Query ejecutada (traducida) — campo histórico.
        translation_report: Reporte de traducción (histórico).
        engine: Motor que ejecutó la búsqueda (``'openalex'``; futuro
            ``'s2'``/``'crossref'``). ``None`` si no aplica (compat).
        params: Superconjunto de parámetros de la ecuación — incluye
            ``raw_query``, ``exclude``, ``max_results``, ``native``,
            ``min_year``, ``max_year``, ``executed_query``. Vacío por
            defecto (compat con construcciones existentes).
        created_at: Sello ISO8601 UTC de creación de la ecuación, o ``None``.
        label: Etiqueta humana de la ecuación (``seed --label``, ADR 0067 D5);
            viaja en el manifest para que ``snapshot restore`` la conserve
            (ADR 0077). ``None`` si la ecuación no tiene etiqueta.
    """

    equation_id: str
    query: str
    translation_report: list[str] = Field(default_factory=list)
    engine: str | None = None
    params: dict[str, object] = Field(default_factory=dict)
    created_at: str | None = None
    label: str | None = None


class ChainingParams(BaseModel):
    """Parámetros del forrajeo/chaining."""

    depth: int = 1
    max_candidates: int | None = None
    direction: Literal["backward", "forward", "both"] = "both"


class PreprocRef(BaseModel):
    """Referencia a un preprocesador aplicado."""

    name: str
    params: dict[str, str] = Field(default_factory=dict)


class FilterStep(BaseModel):
    """Paso de filtro PRISMA con conteos."""

    name: str
    criteria: str
    count_before: int
    count_after: int


class EnricherRef(BaseModel):
    """Referencia a un enricher aplicado."""

    name: str
    params: dict[str, str] = Field(default_factory=dict)


class Manifest(BaseModel):
    """Metadatos sellados del Corpus.

    Se serializa a ``manifest.json`` junto al ``corpus.parquet`` del snapshot.
    Los campos obligatorios no tienen default; los opcionales sí (D5).

    ``loop_state``/``loop_round`` (ADR 0059 D2): estado y ronda del lazo del
    workspace al sellar el snapshot; ``None`` en un manifest anterior o en un
    corpus que no salió de un store.
    """

    schema_version: str
    corpus_hash: str
    lib_version: str
    created_at: datetime

    openalex_version: str | None = None
    equations: list[EquationRef] = Field(default_factory=list)
    chaining: ChainingParams | None = None
    preprocessors: list[PreprocRef] = Field(default_factory=list)
    filters: list[FilterStep] = Field(default_factory=list)
    enrichers: list[EnricherRef] = Field(default_factory=list)
    loop_state: str | None = None
    loop_round: int | None = None


class Corpus:
    """Wrapper de semántica de valor sobre un ``TabularBackend`` + un Manifest.

    Lo que circula por el pipeline: Source lo siembra, el Forager lo expande,
    el humano lo cura, el Preprocessor lo normaliza, el Store lo persiste
    (biblioteca viva), los Projectors lo consumen. NO envuelve una base de
    datos directamente; delega en el ``TabularBackend`` inyectado.

    Todos los métodos que modifican el contenido devuelven un ``Corpus``
    nuevo; la instancia original no muta nunca (semántica de valor).
    """

    def __init__(self, backend: TabularBackend, manifest: Manifest) -> None:
        """Constructor interno.

        Prefer ``Corpus.from_arrow`` para construir desde datos externos;
        este constructor asume que la tabla ya fue validada.

        Args:
            backend: Backend de almacenamiento ya inicializado con datos válidos.
            manifest: Metadatos del Corpus.
        """
        self._backend = backend
        self._manifest = manifest

    @property
    def table(self) -> pa.Table:
        """Tabla Arrow del contenido actual (delegada al backend)."""
        return self._backend.to_arrow()

    @property
    def manifest(self) -> Manifest:
        """Metadatos del Corpus (solo lectura)."""
        return self._manifest

    @classmethod
    def from_arrow(
        cls,
        table: pa.Table,
        *,
        backend: TabularBackend | None = None,
    ) -> Corpus:
        """Valida la tabla con el schema canónico y construye el Corpus.

        Falla ruidoso con ``SchemaError`` si el schema no coincide (columna
        faltante, tipo incorrecto o nulo en columna no-nullable).

        Args:
            table: Tabla Arrow a envolver.
            backend: Backend a usar.  Si es ``None`` (default), usa
                ``InMemoryBackend``.  El Hito 3 pasará un ``DuckDBBackend``.

        Returns:
            Instancia de ``Corpus`` validada.

        Raises:
            SchemaError: Si la tabla no cumple el schema canónico.
        """
        validate_table(table)
        if backend is None:
            # ADR 0054: normalizador único también en la ingesta directa.
            table = _recompute_doi_ids(table, reanchor="none")
        resolved_backend: TabularBackend = (
            backend if backend is not None else InMemoryBackend(table)
        )
        manifest = Manifest(
            schema_version=SCHEMA_VERSION,
            corpus_hash="",  # se calcula al sellar (snapshot)
            lib_version=_lib_version(),
            created_at=datetime.now(UTC),
        )
        return cls(resolved_backend, manifest)

    @property
    def provider(self) -> str | None:
        """Carril (proveedor) del corpus, o ``None`` si está vacío (ADR 0053 D2.1).

        Un ``Corpus`` es siempre mono-proveedor; un corpus con varios
        ``provider`` en la tabla viola el invariante y falla fuerte.

        Raises:
            ProviderMismatchError: Si la tabla mezcla proveedores.
        """
        # Sin materializar el corpus: un backend atado a un carril (DuckDB) ya
        # sabe cuál es; el backend en memoria expone su tabla sin copiarla.
        lane = getattr(self._backend, "provider", None)
        if lane is not None:
            return str(lane.value) if len(self._backend) > 0 else None
        table = getattr(self._backend, "_table", None)
        if table is None:
            table = self._backend.to_arrow()
        lanes = table_providers(table)
        if len(lanes) > 1:
            raise ProviderMismatchError(
                f"El corpus mezcla proveedores {lanes}: un Corpus es mono-proveedor "
                "(ADR 0053 D2.1)."
            )
        return lanes[0] if lanes else None

    def to_arrow(self) -> pa.Table:
        """Devuelve la tabla Arrow del contenido actual.

        Returns:
            Tabla Arrow con el schema canónico.
        """
        return self._backend.to_arrow()

    def seeds(self) -> pa.Table:
        """Vista de los papers semilla (``is_seed == True``).

        Returns:
            Tabla Arrow filtrada.
        """
        return self._backend.filter_view("seeds")

    def candidates(self) -> pa.Table:
        """Vista de los candidatos (``curation_status == 'candidate'``).

        Returns:
            Tabla Arrow filtrada.
        """
        return self._backend.filter_view("candidates")

    def accepted(self) -> pa.Table:
        """Vista de los papers aceptados (``curation_status == 'accepted'``).

        Returns:
            Tabla Arrow filtrada.
        """
        return self._backend.filter_view("accepted")

    def scoped(self, scope: str) -> Corpus:
        """Devuelve un Corpus nuevo con el subconjunto de filas según el scope.

        Vista pura: no muta el original; dos llamadas con el mismo scope
        devuelven corpora con el mismo ``corpus_hash``.

        Valores de scope:
        - ``'all'``: corpus completo (sin filtrar).
        - ``'accepted'``: (``is_seed == True`` OR ``curation_status == 'accepted'``)
          AND ``curation_status != 'rejected'`` (issue #307): un paper rechazado
          queda excluido de ``accepted`` aunque sea semilla — la curación PRISMA
          debe reflejarse en el scope "aceptado", incluso sobre semillas.
        - ``'active'``: ``curation_status != 'rejected'`` (ADR 0056): semillas,
          candidatos y aceptados; todo menos los rechazados.
        - ``'seeds_only'``: ``is_seed == True``. NOTA(#307): este scope NO
          excluye rejected; una semilla rechazada sigue apareciendo aquí. Ver
          ADR pendiente del architect para evaluar si conviene alinearlo.

        Args:
            scope: Uno de ``'all'``, ``'active'``, ``'accepted'``, ``'seeds_only'``.

        Returns:
            Nuevo ``Corpus`` con el subconjunto de filas.

        Raises:
            ValueError: Si el scope no es reconocido.
        """
        import pyarrow.compute as pc

        if scope == "all":
            return Corpus(self._backend, self._manifest)

        table = self._backend.to_arrow()

        if scope == "active":
            filtered = table.filter(
                pc.invert(
                    pc.equal(
                        table.column(Col.CURATION_STATUS),
                        pa.scalar(CurationStatus.REJECTED.value),
                    )
                )
            )
        elif scope == "seeds_only":
            # NOTA(#307): seeds_only no excluye rejected; una semilla
            # rechazada sigue apareciendo aquí. Ver ADR pendiente del
            # architect para evaluar si conviene alinear este scope con
            # la exclusión que ya aplica 'accepted'.
            mask = table.column(Col.IS_SEED)
            filtered = table.filter(mask)
        elif scope == "accepted":
            is_seed_mask = table.column(Col.IS_SEED)
            is_accepted_mask = pc.equal(
                table.column(Col.CURATION_STATUS),
                pa.scalar(CurationStatus.ACCEPTED.value),
            )
            is_rejected_mask = pc.equal(
                table.column(Col.CURATION_STATUS),
                pa.scalar(CurationStatus.REJECTED.value),
            )
            mask = pc.and_(
                pc.or_(is_seed_mask, is_accepted_mask),
                pc.invert(is_rejected_mask),
            )
            filtered = table.filter(mask)
        else:
            raise ValueError(
                f"scope '{scope}' no reconocido. Use: all, active, accepted, seeds_only."
            )

        new_backend = InMemoryBackend(filtered)
        return Corpus(new_backend, self._manifest)

    def add_paper(self, row: dict[str, object]) -> Corpus:
        """Agrega un paper validando la fila con ``PaperRow``.

        Si el ``id`` no está presente en el dict, lo calcula automáticamente
        con la lógica de D1' (doi > source_id > título+año, ADR 0036).

        Args:
            row: Diccionario con los datos del paper. Debe incluir al menos
                ``title``, ``is_seed`` y ``curation_status``.

        Returns:
            Nuevo ``Corpus`` con el paper agregado.

        Raises:
            SchemaError: Si los datos no pasan la validación de ``PaperRow``.
        """
        row_copy = dict(row)
        if not row_copy.get(Col.PROVIDER):
            # Un paper agregado sin carril explícito hereda el del corpus
            # (mono-proveedor, ADR 0053 D2.1); un corpus vacío usa el default.
            bound = getattr(self._backend, "provider", None)
            row_copy[Col.PROVIDER] = (
                self.provider
                or (str(bound.value) if bound is not None else None)
                or DEFAULT_PROVIDER.value
            )
        if not row_copy.get(Col.ID):
            raw_year = row_copy.get(Col.YEAR)
            row_copy[Col.ID] = _compute_id(
                doi=str(row_copy[Col.DOI]) if row_copy.get(Col.DOI) else None,
                source_id=str(row_copy[Col.SOURCE_ID])
                if row_copy.get(Col.SOURCE_ID)
                else None,
                title=str(row_copy.get(Col.TITLE, "")),
                year=int(str(raw_year)) if raw_year is not None else None,
            )
        try:
            validated = PaperRow(**row_copy)
        except Exception as exc:
            raise SchemaError(f"Fila inválida: {exc}") from exc

        new_row = validated.model_dump()
        new_backend = self._backend.add_paper(new_row)
        return Corpus(new_backend, self._manifest)

    def with_manifest(self, manifest: Manifest) -> Corpus:
        """Devuelve un ``Corpus`` nuevo con el mismo contenido y un Manifest distinto.

        Semántica de valor: la instancia original no muta nunca.  El
        ``corpus_hash`` del resultado es idéntico al del original porque el
        hash es sobre el contenido (tabla), no sobre el manifest.

        Uso típico: actualizar ``openalex_version``, ``equations``,
        ``chaining``, ``filters`` o ``enrichers`` en el manifest sin tocar
        los datos del backend.

        Args:
            manifest: Nuevo Manifest a asociar al corpus.

        Returns:
            Nuevo ``Corpus`` con el mismo backend y el manifest dado.
        """
        return Corpus(self._backend, manifest)

    def merge(self, other: Corpus) -> Corpus:
        """Combina dos Corpus deduplicando por ``id`` (idempotente).

        Cuando dos filas comparten ``id``, las fusiona campo a campo según D3:
        - Escalares: el no-nulo gana; si ambos no-nulos, gana ``other``.
        - Listas: unión de sets, ordenada y estable.
        - ``curation_status``: decisión humana más reciente (por ``decided_at``
          en provenance); si empatan → prioridad accepted > rejected > candidate.
        - ``provenance``: log append-only (unión de eventos únicos).

        ``merge`` es idempotente: ``c.merge(c)`` produce un Corpus equivalente.
        El orden de filas resultante es determinista: primero las filas de
        ``self`` en su orden original, luego las filas nuevas de ``other``
        (las que no estaban en ``self``) en el orden en que aparecen en ``other``.

        Los dos corpora deben ser del mismo carril (ADR 0053 D2.1): proveedores
        distintos nunca se mezclan.

        Args:
            other: Corpus a fusionar con este.

        Returns:
            Nuevo ``Corpus`` con las filas fusionadas.

        Raises:
            ProviderMismatchError: Si los corpora son de proveedores distintos.
        """
        new_backend = self._backend.merge(other._backend.to_arrow())
        return Corpus(new_backend, self._manifest)

    def accept(
        self,
        ids: list[str],
        *,
        by: str = "human",
        decided_at: datetime | None = None,
    ) -> Corpus:
        """Marca los papers con los ids dados como 'accepted'.

        Agrega un evento al log de provenance con ``action='accepted'``,
        ``decided_by`` y ``decided_at`` (ISO8601 UTC). El Corpus original
        no muta (semántica de valor).

        R2 (ADR 0017 enmendado): ``decided_at`` se inyecta desde la frontera
        (CLI) para que el núcleo no llame al reloj.  Si es ``None``, el
        backend usa ``datetime.now(UTC)`` como conveniencia para uso como
        librería.

        Args:
            ids: Lista de ``id`` a aceptar.
            by: Identificador de quien toma la decisión (default ``'human'``).
            decided_at: Instante de la decisión.  Si es ``None``, el backend
                usa ``datetime.now(UTC)`` como fallback (ergonomía de librería).

        Returns:
            Nuevo ``Corpus`` con los papers aceptados.
        """
        decided_at_str = decided_at.isoformat() if decided_at is not None else None
        new_backend = self._backend.apply_curation(
            ids, action=CurationStatus.ACCEPTED, by=by, decided_at=decided_at_str
        )
        return Corpus(new_backend, self._manifest)

    def reject(
        self,
        ids: list[str],
        *,
        by: str = "human",
        decided_at: datetime | None = None,
        source: str | None = None,
    ) -> Corpus:
        """Marca los papers con los ids dados como 'rejected'.

        Agrega un evento al log de provenance con ``action='rejected'``,
        ``decided_by``, ``source`` y ``decided_at`` (ISO8601 UTC). El Corpus
        original no muta (semántica de valor).

        R2 (ADR 0017 enmendado): ``decided_at`` se inyecta desde la frontera
        (CLI) para que el núcleo no llame al reloj.  Si es ``None``, el
        backend usa ``datetime.now(UTC)`` como conveniencia para uso como
        librería.

        Args:
            ids: Lista de ``id`` a rechazar.
            by: Identificador de quien toma la decisión (default ``'human'``).
            decided_at: Instante de la decisión.  Si es ``None``, el backend
                usa ``datetime.now(UTC)`` como fallback (ergonomía de librería).
            source: Origen del evento de rechazo (p. ej. criterio de filtro
                PRISMA como ``'filter:language:in:["fr"]'``).  Si es ``None``,
                el campo ``source`` del evento queda vacío.

        Returns:
            Nuevo ``Corpus`` con los papers rechazados.
        """
        decided_at_str = decided_at.isoformat() if decided_at is not None else None
        new_backend = self._backend.apply_curation(
            ids,
            action=CurationStatus.REJECTED,
            by=by,
            decided_at=decided_at_str,
            source=source,
        )
        return Corpus(new_backend, self._manifest)

    def materialize(
        self, view: Literal["author", "keyword", "institution"]
    ) -> pa.Table:
        """Materializa una vista explodida por entidad (author/keyword/institution).

        Devuelve una tabla Arrow con una fila por (paper_id, entidad), útil
        para análisis de co-autoría o co-ocurrencia sin salir de Arrow.

        Args:
            view: Nombre de la vista a materializar.

        Returns:
            Tabla Arrow con columnas ``paper_id`` + la columna de la entidad.

        Raises:
            ValueError: Si el nombre de vista no es reconocido.
        """
        col_map = {
            "author": Col.AUTHORS_ID,
            "keyword": Col.KEYWORDS_ID,
            "institution": Col.INSTITUTIONS_ID,
        }
        if view not in col_map:
            raise ValueError(f"Vista '{view}' no reconocida. Use: {list(col_map)}.")
        col = col_map[view]
        rows = self._backend.to_arrow().to_pylist()
        result: list[dict[str, object]] = []
        for row in rows:
            items = row.get(col) or []
            for item in items:
                result.append({"paper_id": row[Col.ID], view: item})
        return pa.table(
            {
                "paper_id": [r["paper_id"] for r in result],
                view: [r[view] for r in result],
            }
        )

    def snapshot(self, path: Path) -> CorpusSnapshot:
        """Exporta una foto sellada del estado actual (parquet + manifest.json).

        Crea la carpeta ``path`` si no existe, escribe ``corpus.parquet`` y
        ``manifest.json`` con el ``corpus_hash`` calculado (D2). NO es la
        persistencia (eso es el Store DuckDB); es un export derivable.

        Args:
            path: Directorio donde escribir el snapshot.

        Returns:
            ``CorpusSnapshot`` apuntando al directorio recién escrito.
        """
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)

        table = self._backend.to_arrow()
        corpus_hash = self._backend.corpus_hash()
        manifest = self._manifest.model_copy(
            update={
                "corpus_hash": corpus_hash,
                "schema_version": SCHEMA_VERSION,
                "created_at": datetime.now(UTC),
            }
        )

        # #254: sella la versión en el propio parquet (señal preferente al leer).
        table = table.replace_schema_metadata(
            {
                **(table.schema.metadata or {}),
                _PARQUET_SCHEMA_VERSION_KEY: SCHEMA_VERSION.encode("utf-8"),
            }
        )
        pq.write_table(table, path / "corpus.parquet")
        (path / "manifest.json").write_text(
            manifest.model_dump_json(indent=2), encoding="utf-8"
        )
        return CorpusSnapshot(path=path, manifest=manifest)

    def __len__(self) -> int:
        """Número de papers en el Corpus."""
        return len(self._backend)

    def __eq__(self, other: object) -> bool:
        """Igualdad canónica: mismo contenido semántico (no manifest ni orden de filas).

        Dos Corpus son iguales sii tienen los mismos papers con los mismos
        valores en todas las columnas, independientemente del orden de filas y
        del orden interno de las columnas de lista. Usa la misma definición
        autoritativa que ``corpus_hash`` (D2), por lo que es consistente con el
        hash y robusta ante cualquier ``PYTHONHASHSEED``.
        """
        if not isinstance(other, Corpus):
            return False
        return self._backend.corpus_hash() == other._backend.corpus_hash()


class CorpusSnapshot:
    """Carpeta con corpus.parquet + manifest.json: export sellado.

    Reproducible y versionable. No es la biblioteca viva, es su foto.
    El ``corpus`` se reconstruye en cada acceso desde el parquet (property
    lazy).
    """

    def __init__(self, path: Path, manifest: Manifest) -> None:
        """Constructor interno.

        Args:
            path: Directorio del snapshot.
            manifest: Manifest del snapshot.
        """
        self._path = path
        self._manifest = manifest

    @property
    def path(self) -> Path:
        """Directorio del snapshot."""
        return self._path

    @property
    def manifest(self) -> Manifest:
        """Manifest del snapshot."""
        return self._manifest

    @property
    def corpus(self) -> Corpus:
        """Reconstruye el Corpus desde el parquet del snapshot.

        Returns:
            ``Corpus`` reconstruido desde ``corpus.parquet``.
        """
        # Compat snapshot v1 (ADR 0053 D2.3): completa provider si falta.
        manifest = self._manifest
        table = read_corpus_parquet(
            self._path / "corpus.parquet", schema_version=manifest.schema_version
        )
        backend: TabularBackend = InMemoryBackend(table)
        return Corpus(backend, manifest)

    @classmethod
    def load(cls, path: Path) -> CorpusSnapshot:
        """Carga un snapshot desde un directorio.

        Lee ``manifest.json`` y verifica que ``corpus.parquet`` exista.

        Args:
            path: Directorio del snapshot.

        Returns:
            ``CorpusSnapshot`` apuntando al directorio dado.

        Raises:
            FileNotFoundError: Si faltan archivos requeridos en el directorio.
            SchemaError: Si el manifest.json no es válido.
        """
        path = Path(path)
        manifest_path = path / "manifest.json"
        parquet_path = path / "corpus.parquet"
        if not manifest_path.exists():
            raise FileNotFoundError(f"manifest.json no encontrado en {path}")
        if not parquet_path.exists():
            raise FileNotFoundError(f"corpus.parquet no encontrado en {path}")
        manifest = Manifest.model_validate_json(
            manifest_path.read_text(encoding="utf-8")
        )
        return cls(path=path, manifest=manifest)
