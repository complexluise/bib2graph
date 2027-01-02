"""backends.memory — ``InMemoryBackend``: implementación pura en Python.

Mueve la lógica de mutación que vivía en ``corpus.py`` (Hito 1) a este
módulo.  Sin I/O, sin dependencias externas al núcleo.  Es el backend
por defecto del ``Corpus`` y el que usan los tests del núcleo (sin DuckDB).

Las reglas D1/D2/D3 del ADR 0013 se cumplen aquí en Python puro;
``DuckDBBackend`` (Hito 3) las expresará en SQL.

R1 (ADR 0023):
- ``_LIST_COLS`` → ``LIST_COLUMNS`` de ``constants.py`` (fuente única).
- ``_parse_provenance``: falla ruidoso ante JSON corrupto (usa
  ``ProvenanceEvent.parse_list``); ya no traga silencioso.
- Construcción del evento de curación usa ``ProvenanceEvent``.

R2 (ADR 0017 enmendado):
- ``compute_corpus_hash``: excluye ``provenance`` del hash; la identidad
  es del *qué* (contenido bibliográfico), no del *cuándo* (auditoría).
- ``_apply_curation_to_rows``: acepta ``decided_at: str | None``; el
  núcleo **no** llama ``datetime.now()``. El timestamp se inyecta desde
  la frontera (CLI) o se omite pasando ``None`` (lo que activa el
  fallback ``datetime.now(UTC)`` como conveniencia para uso como librería).
  Mecanismo elegido: parámetro opcional ``decided_at`` en lugar de un
  ``clock: Callable`` porque (a) simplifica la firma, (b) los tests
  inyectan el timestamp exacto sin construir closures, y (c) mantiene
  ergonomía para uso como librería (sin argumento → fallback razonable).

ADR 0050 (D1/D3):
- ``build_equation_metadata``: helper puro compartido por ``InMemoryBackend``
  y ``DuckDBBackend`` para poblar la metadata de schema Arrow en
  ``to_arrow()`` (``equation_hash``/``equation_hash_algo``/
  ``equation_expression``/``equation_id``). Política congelada: 1 ecuación
  → metadata presente; 0 o >1 → metadata ausente + warning (no mentir un
  hash que el consumidor programático no podría verificar).
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Literal, cast

import pyarrow as pa
import pyarrow.compute as pc

from bib2graph.backends.base import ProviderMismatchError
from bib2graph.constants import ARROW_NETWORK_COLUMNS, LIST_COLUMNS, Col, CurationStatus
from bib2graph.schemas import CORPUS_SCHEMA, ProvenanceEvent, parse_provenance_migrated

# Re-exportar LIST_COLUMNS con el alias histórico (_LIST_COLS) para que
# backends/duckdb.py y cualquier otro importador de la constante antigua
# no rompa en la transición (se puede retirar en R2).

_LIST_COLS: frozenset[str] = LIST_COLUMNS

# Constantes internas (D3)

_CURATION_PRIORITY: dict[str, int] = {
    CurationStatus.ACCEPTED: 2,
    CurationStatus.REJECTED: 1,
    CurationStatus.CANDIDATE: 0,
}

# Helpers internos — lógica pura movida desde corpus.py


def compute_corpus_hash(table: pa.Table) -> str:
    """Computa el hash order-independent del **contenido bibliográfico** (D2, R2).

    R2 (ADR 0017 enmendado): la columna ``provenance`` (log de auditoría con
    timestamps de curación) se **excluye** del hash.  Dos corridas que aceptan
    los mismos ids en instantes distintos producen el **mismo** hash porque el
    hash es del *qué* (contenido), no del *cuándo* (procedencia).  La
    procedencia sigue persistiendo como log append-only fuera de la identidad.

    ADR 0052 §Constraints: las columnas de red tipada que adhiere
    ``arrow_with_network`` (``ARROW_NETWORK_COLUMNS``) también se excluyen —
    son proyecciones de un artefacto de build, no contenido. Así un
    consumidor que hashea el ``.arrow`` exportado obtiene el mismo hash con y
    sin red.

    ADR 0072: ``cited_by_count`` (conteo global del proveedor, cambia con cada
    consulta) también se excluye — es una observación del momento del fetch,
    no identidad del corpus —, y ``work_type`` entra solo si tiene valor, así
    un store migrado a v5 (columna en ``NULL``) conserva el hash de antes.

    Algoritmo: convertir a lista de dicts **sin** ``provenance`` ni red,
    ordenar por ``(id, provider)`` (la PK; un snapshot de varios carriles
    repite ``id``, ADR 0059 D1), dentro de cada fila ordenar las listas de
    strings, serializar con JSON determinista y aplicar SHA-256.  En un
    carril el orden es el mismo que por ``id``: el hash no cambia.

    Args:
        table: Tabla Arrow del Corpus.

    Returns:
        Hexdigest SHA-256 del contenido bibliográfico (sin provenance).
    """
    rows = table.to_pylist()
    rows.sort(key=lambda r: (r.get("id") or "", r.get(Col.PROVIDER) or ""))
    normalized: list[dict[str, object]] = []
    for row in rows:
        norm_row: dict[str, object] = {}
        for k, v in row.items():
            if k == Col.PROVENANCE or k in ARROW_NETWORK_COLUMNS:
                # R2: provenance es auditoría; la red es proyección (ADR 0052)
                continue
            if k == Col.CITED_BY_COUNT or (k == Col.WORK_TYPE and v is None):
                continue  # ADR 0072: observación volátil / dato ausente
            if isinstance(v, list):
                norm_row[k] = sorted(str(x) for x in v if x is not None)
            else:
                norm_row[k] = v
        normalized.append(norm_row)
    serialized = json.dumps(normalized, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(serialized.encode()).hexdigest()


def build_equation_metadata(
    equations: list[dict[str, object]],
) -> tuple[dict[bytes, bytes], str | None]:
    """Construye la metadata de schema Arrow para ``equation_hash`` (ADR 0050 D3).

    Regla congelada (resolución del PO, 2026-07-25): exactamente **una**
    ecuación en la tabla lateral ``equations`` → la metadata incluye
    ``equation_hash``/``equation_hash_algo``/``equation_expression``/
    ``equation_id``. **Cero o múltiples** ecuaciones → la metadata se omite
    por completo y se devuelve un ``warning`` (nunca se inventa un hash que
    el consumidor programático no podría verificar).

    Normalización EXACTA del hash (contrato de verificación del consumidor):
    ``sha256(raw_query.strip().encode("utf-8")).hexdigest()``. Solo
    ``str.strip()`` — nada de lower/NFC/colapsar espacios internos.

    Args:
        equations: Filas de la tabla lateral ``equations`` (cada dict con
            al menos las claves ``equation_id`` y ``raw_query``).

    Returns:
        Tupla ``(metadata, warning)``: ``metadata`` es un dict ``bytes→bytes``
        listo para ``pa.schema(...).with_metadata(...)`` (vacío si no aplica
        la regla de 1 ecuación); ``warning`` es un mensaje accionable cuando
        la metadata se omitió, o ``None`` cuando se pobló.
    """
    if len(equations) != 1:
        warning = (
            f"equation_hash omitido: el corpus tiene {len(equations)} ecuación(es) "
            "registrada(s) en la tabla 'equations' (se requiere exactamente 1 para "
            "emitir un equation_hash verificable)."
        )
        return {}, warning

    eq = equations[0]
    raw_query = str(eq.get("raw_query") or "")
    equation_id = str(eq.get("equation_id") or "")
    normalized = raw_query.strip()
    equation_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    metadata = {
        b"equation_hash": equation_hash.encode("utf-8"),
        b"equation_hash_algo": b"sha256",
        b"equation_expression": raw_query.encode("utf-8"),
        b"equation_id": equation_id.encode("utf-8"),
    }
    return metadata, None


def _parse_provenance(provenance_json: str | None) -> list[dict[str, object]]:
    """Parsea el JSON de provenance como lista de eventos (dicts).

    Delega a ``parse_provenance_migrated`` (API pública en ``schemas.py``)
    que aplica ``ProvenanceEvent.parse_list`` (falla ruidoso ante JSON
    corrupto) **+** ``migrate_provenance_event`` (migración on-read de
    corpus pre-D2 con ``chaining:*``, ADR 0050 D2 #320).

    Devuelve dicts (no modelos) para mantener compatibilidad con el resto
    de la lógica interna que los manipula como dicts. Cualquier llamada a
    lectura debe pasar por aquí — el parser on-read vive en un solo punto
    (``schemas.parse_provenance_migrated``).  Los demás módulos pueden
    importarlo directo si quieren el mismo comportamiento en lectura pura.

    Args:
        provenance_json: String JSON o None.

    Returns:
        Lista de dicts de eventos (puede ser vacía si JSON es None o ``[]``).
        Cada evento es post-D2 (``source_kind`` poblado si venía de chain).

    Raises:
        ValueError: Si el JSON es corrupto o no es una lista de objetos válidos.
    """
    return parse_provenance_migrated(provenance_json)


def _latest_human_decided_at(events: list[dict[str, object]]) -> str | None:
    """Devuelve el ``decided_at`` más reciente entre eventos con decisión humana.

    Args:
        events: Lista de eventos de provenance.

    Returns:
        ISO8601 string o None si no hay decisiones humanas.
    """
    human_actions = {CurationStatus.ACCEPTED, CurationStatus.REJECTED}
    timestamps = [
        str(e["decided_at"])
        for e in events
        if e.get("action") in human_actions and e.get("decided_at")
    ]
    return max(timestamps) if timestamps else None


def _merge_curation_status(
    status_a: str,
    provenance_a: str | None,
    status_b: str,
    provenance_b: str | None,
) -> str:
    """Resuelve el ``curation_status`` al fusionar dos filas con el mismo id (D3).

    Gana la decisión humana más reciente mirando ``decided_at`` en provenance.
    Si empatan o no hay decisión humana, gana por prioridad: accepted > rejected
    > candidate.

    Args:
        status_a: Estado de la fila original.
        provenance_a: Provenance JSON de la fila original.
        status_b: Estado de la fila entrante.
        provenance_b: Provenance JSON de la fila entrante.

    Returns:
        El ``curation_status`` ganador.
    """
    ts_a = _latest_human_decided_at(_parse_provenance(provenance_a))
    ts_b = _latest_human_decided_at(_parse_provenance(provenance_b))

    if ts_a and ts_b:
        if ts_b > ts_a:
            return status_b
        if ts_a > ts_b:
            return status_a
    elif ts_b and not ts_a:
        return status_b
    elif ts_a and not ts_b:
        return status_a

    return max(status_a, status_b, key=lambda s: _CURATION_PRIORITY.get(s, 0))


def _merge_list_field(a: object, b: object) -> list[str] | None:
    """Unión de sets ordenada y estable para columnas list[string] (D3).

    Si ambos valores son None (no-lista), devuelve None para preservar la
    ausencia de dato (idempotencia: c.merge(c) == c).

    Args:
        a: Lista o None de la fila original.
        b: Lista o None de la fila entrante.

    Returns:
        Lista unión ordenada y deduplicada, o None si ambos son None.
    """
    if not isinstance(a, list) and not isinstance(b, list):
        return None
    # Los None internos (p. ej. ``references_doi`` de una ref sin DOI) se
    # descartan, igual que ``list_distinct`` en DuckDBBackend: sin esto
    # ``sorted`` falla con None vs str (regresión 0.17.0 en chain forward).
    set_a: set[str] = {v for v in a if v is not None} if isinstance(a, list) else set()
    set_b: set[str] = {v for v in b if v is not None} if isinstance(b, list) else set()
    return sorted(set_a | set_b)


def _aligned_refs_doi(
    merged_ids: object,
    sides: list[tuple[object, object]],
) -> list[str | None] | None:
    """Reconstruye ``references_doi`` alineado a ``merged_ids`` (#431, ADR 0062).

    ``references_doi[i]`` es el DOI de ``references_id[i]`` (``None`` = ref sin
    DOI en el proveedor, ya intentada).  El merge no une las dos listas por
    separado —eso rompe la alineación—: arma el mapeo ``rid → doi`` de cada
    lado con un par válido (ambas listas, mismo largo) y lo reproyecta sobre
    la unión de ``references_id``.  Un DOI no nulo gana a un ``None``; entre
    dos DOIs distintos gana el lado posterior (el entrante, como D3).

    Si alguna ref de la unión no tiene mapeo (p. ej. el merge sumó refs
    nuevas a una fila ya resuelta), devuelve ``None``: la fila queda pendiente
    y la pasada refs→DOI reusa lo ya conocido y pide solo lo que falta.

    Args:
        merged_ids: ``references_id`` ya fusionado (unión ordenada).
        sides: Pares ``(references_id, references_doi)`` de cada fila fusionada,
            en orden (original primero, entrante después).

    Returns:
        Lista alineada a ``merged_ids`` o ``None`` si no hay mapeo completo.
    """
    if not isinstance(merged_ids, list):
        return None
    if not any(isinstance(dois, list) for _, dois in sides):
        return None
    mapping: dict[str, str | None] = {}
    for ids, dois in sides:
        if not isinstance(ids, list) or not isinstance(dois, list):
            continue
        if len(ids) != len(dois):
            continue  # par desalineado (legado): no aporta mapeo confiable
        for rid, doi in zip(ids, dois, strict=True):
            if rid is None:
                continue
            if doi is not None or rid not in mapping:
                mapping[str(rid)] = None if doi is None else str(doi)
    if not all(rid in mapping for rid in merged_ids):
        return None
    return [mapping[rid] for rid in merged_ids]


def _merge_scalar(a: object, b: object) -> object:
    """Para escalares: el no-nulo gana; si ambos no-nulos, gana ``b`` (D3).

    Args:
        a: Valor de la fila original.
        b: Valor de la fila entrante (``other``).

    Returns:
        El valor resultante.
    """
    if b is not None:
        return b
    return a


def _merge_rows(
    row_a: dict[str, object], row_b: dict[str, object]
) -> dict[str, object]:
    """Fusiona dos filas con el mismo ``id`` según las reglas de D3.

    Args:
        row_a: Fila del Corpus original.
        row_b: Fila del Corpus entrante (``other``).

    Returns:
        Fila fusionada.
    """
    result: dict[str, object] = {}
    all_keys = set(row_a) | set(row_b)
    for key in all_keys:
        val_a = row_a.get(key)
        val_b = row_b.get(key)
        if key == Col.CURATION_STATUS:
            result[key] = _merge_curation_status(
                str(val_a or CurationStatus.CANDIDATE),
                str(row_a.get(Col.PROVENANCE)) if row_a.get(Col.PROVENANCE) else None,
                str(val_b or CurationStatus.CANDIDATE),
                str(row_b.get(Col.PROVENANCE)) if row_b.get(Col.PROVENANCE) else None,
            )
        elif key == Col.PROVENANCE:
            result[key] = _merge_provenance(
                str(val_a) if val_a else None,
                str(val_b) if val_b else None,
            )
        elif key in LIST_COLUMNS:
            result[key] = _merge_list_field(val_a, val_b)
        elif key == Col.IS_SEED:
            # OR en todo merge (ADR 0054 §Enmienda): una vez semilla, siempre semilla.
            result[key] = bool(val_a) or bool(val_b)
        else:
            result[key] = _merge_scalar(val_a, val_b)
    if Col.REFERENCES_DOI in result:
        # #431: references_doi se reproyecta sobre la unión de references_id.
        result[Col.REFERENCES_DOI] = _aligned_refs_doi(
            result.get(Col.REFERENCES_ID),
            [
                (row_a.get(Col.REFERENCES_ID), row_a.get(Col.REFERENCES_DOI)),
                (row_b.get(Col.REFERENCES_ID), row_b.get(Col.REFERENCES_DOI)),
            ],
        )
    return result


def _merge_provenance(
    provenance_a: str | None,
    provenance_b: str | None,
) -> str | None:
    """Fusiona dos strings de provenance JSON (D4 — log append-only).

    Une los eventos únicos de ambas listas de eventos.  Si ambos son
    ``None`` devuelve ``None`` (preserva la ausencia de dato).

    Exportada para que ``DuckDBBackend`` la registre como UDF Python,
    garantizando equivalencia byte a byte con ``InMemoryBackend``.

    Args:
        provenance_a: JSON de provenance de la fila original (o ``None``).
        provenance_b: JSON de provenance de la fila entrante (o ``None``).

    Returns:
        JSON fusionado como string, o ``None`` si ambos eran ``None``.
    """
    events_a = _parse_provenance(provenance_a)
    events_b = _parse_provenance(provenance_b)
    merged_events = events_a + [e for e in events_b if e not in events_a]
    if not merged_events and not provenance_a and not provenance_b:
        return None
    return json.dumps(merged_events, ensure_ascii=False)


def table_providers(table: pa.Table) -> list[str]:
    """Proveedores (carriles) distintos presentes en ``table``, ordenados.

    Args:
        table: Tabla Arrow con la columna ``provider`` (ADR 0053 D2.1).

    Returns:
        Lista ordenada de tokens ``provider`` no nulos (vacía si no hay filas).

    Raises:
        ProviderMismatchError: Si la tabla no tiene la columna ``provider``.
    """
    if Col.PROVIDER not in table.column_names:
        raise ProviderMismatchError(
            "La tabla no tiene la columna 'provider' (ADR 0053 D2.1): una Source "
            "debe sellar su token en cada fila que produce."
        )
    return sorted(
        str(v) for v in pc.unique(table.column(Col.PROVIDER)).to_pylist() if v
    )


def _rows_to_table(rows: list[dict[str, object]]) -> pa.Table:
    """Construye una tabla Arrow desde una lista de dicts con el schema canónico.

    Args:
        rows: Lista de dicts con los datos de cada fila.

    Returns:
        Tabla Arrow con el schema canónico.
    """
    return pa.Table.from_pylist(rows, schema=CORPUS_SCHEMA)


def _apply_curation_to_rows(
    rows: list[dict[str, object]],
    ids: list[str],
    action: str,
    by: str,
    decided_at: str | None = None,
    source: str | None = None,
) -> list[dict[str, object]]:
    """Aplica la acción de curación en la lista de filas y devuelve la nueva lista.

    R2 (ADR 0017 enmendado): el timestamp ``decided_at`` se recibe como
    parámetro inyectado desde la frontera (CLI).  Si es ``None``, se genera
    ``datetime.now(UTC)`` como conveniencia para uso como librería.  El núcleo
    **no** llama al reloj salvo como fallback cuando el caller no lo provee.

    Args:
        rows: Filas actuales del corpus.
        ids: Ids a actualizar.
        action: ``'accepted'`` o ``'rejected'``.
        by: Identificador de quien decide.
        decided_at: Timestamp ISO8601 UTC de la decisión.  Si es ``None``,
            se usa ``datetime.now(UTC).isoformat()`` como conveniencia
            (uso como librería sin frontera CLI).
        source: Origen del evento (p. ej. criterio de filtro PRISMA).
            Si es ``None``, el campo ``source`` del evento queda vacío.

    Returns:
        Nueva lista de filas con la curación aplicada.
    """
    id_set = set(ids)
    resolved_at: str = (
        decided_at if decided_at is not None else datetime.now(UTC).isoformat()
    )
    evento = ProvenanceEvent(
        action=action,
        equation_id=None,
        chaining_hop=None,
        source=source,
        fetched_at=None,
        decided_by=by,
        decided_at=resolved_at,
    )
    updated: list[dict[str, object]] = []
    for row in rows:
        if row.get(Col.ID) in id_set:
            new_row = dict(row)
            new_row[Col.CURATION_STATUS] = action
            events = _parse_provenance(
                str(row.get(Col.PROVENANCE)) if row.get(Col.PROVENANCE) else None
            )
            events.append(evento.to_dict())
            new_row[Col.PROVENANCE] = json.dumps(events, ensure_ascii=False)
            updated.append(new_row)
        else:
            updated.append(row)
    return updated


# InMemoryBackend


class InMemoryBackend:
    """Backend puro en Python: almacena el corpus como ``pa.Table`` en memoria.

    Preserva la lógica de mutación del Corpus del Hito 1 (``to_pylist()`` →
    mutar en Python → reconstruir la tabla Arrow).  No tiene I/O ni
    dependencias externas; es el backend de referencia para los tests.

    Semántica de valor: todas las operaciones mutantes devuelven una nueva
    instancia; la original no cambia nunca.

    Ref #54: almacena también los IDs backward observados en ``_referenced_refs``
    (lista en memoria, equivalente a la tabla ``referenced_but_not_fetched``
    de ``DuckDBBackend``).
    """

    def __init__(
        self,
        table: pa.Table,
        *,
        referenced_refs: list[str] | None = None,
        external_ids: dict[tuple[str, str], str] | None = None,
        equations: list[dict[str, object]] | None = None,
    ) -> None:
        """Constructor interno.

        Args:
            table: Tabla Arrow con el schema canónico (debe estar validada
                antes de construir el backend).
            referenced_refs: Lista de IDs ya registrados en la tabla auxiliar
                ``referenced_but_not_fetched`` (para clonar el estado en
                operaciones que devuelven una nueva instancia).
            external_ids: Diccionario ``{(paper_id, engine): id}`` con los IDs
                externos registrados (ADR 0036 opción C).  Lateral al corpus:
                no entra en CORPUS_SCHEMA ni en corpus_hash.
            equations: Lista de dicts de la tabla lateral ``equations``
                (ADR 0050 D1).  Lateral al corpus: no entra en CORPUS_SCHEMA
                ni en corpus_hash.
        """
        self._table = table
        # #54: IDs backward observados, en orden de inserción, sin duplicados.
        self._referenced_refs: list[str] = list(referenced_refs or [])
        # ADR 0036: IDs externos por (paper_id, engine).  PK lógica (paper_id, engine).
        self._external_ids: dict[tuple[str, str], str] = dict(external_ids or {})
        # ADR 0050 (D1): ecuaciones persistidas, en orden de inserción; PK equation_id.
        self._equations: list[dict[str, object]] = list(equations or [])

    # ------------------------------------------------------------------
    # TabularBackend protocol
    # ------------------------------------------------------------------

    def to_arrow(self) -> pa.Table:
        """Devuelve la tabla Arrow interna, con metadata de ecuación (ADR 0050 D3).

        Puebla la metadata del schema Arrow con ``equation_hash`` cuando hay
        exactamente una ecuación registrada en la tabla lateral ``equations``.
        Con 0 o >1 ecuaciones, la metadata se omite silenciosamente aquí (no
        se inventa un hash no verificable); ``build_equation_metadata`` sigue
        disponible para que el punto de consumo real (p. ej. el comando de
        export) emita el ``warning`` accionable al usuario en el momento en
        que corresponde — no en cada llamada interna de ``to_arrow()`` del
        pipeline (que ocurre docenas de veces por invocación y no es un
        evento visible al usuario).

        Returns:
            Tabla Arrow con el schema canónico y la metadata de schema
            poblada (o no) según la regla de D3.
        """
        metadata, _warning = build_equation_metadata(self._equations)
        if not metadata:
            return self._table
        return self._table.replace_schema_metadata(metadata)

    def add_paper(self, row: dict[str, object]) -> InMemoryBackend:
        """Agrega una fila al backend y devuelve una nueva instancia.

        Args:
            row: Fila ya validada con todos los campos del schema.

        Returns:
            Nueva instancia con el paper agregado.
        """
        lanes = set(table_providers(self._table))
        row_lane = row.get(Col.PROVIDER)
        if lanes and row_lane not in lanes:
            raise ProviderMismatchError(
                f"La fila trae provider={row_lane!r} pero el corpus es del carril "
                f"{sorted(lanes)} (ADR 0053 D2.1)."
            )
        existing = self._table.to_pylist()
        existing.append(row)
        return InMemoryBackend(
            _rows_to_table(existing),
            referenced_refs=self._referenced_refs,
            external_ids=self._external_ids,
            equations=self._equations,
        )

    def merge(self, other_table: pa.Table) -> InMemoryBackend:
        """Fusiona ``other_table`` respetando D3 y devuelve una nueva instancia.

        Orden: filas de ``self`` primero, luego filas nuevas de ``other_table``.

        Args:
            other_table: Tabla Arrow a fusionar.

        Returns:
            Nueva instancia con las filas fusionadas.
        """
        # ADR 0053 D2.1: un Corpus es mono-proveedor; dos carriles nunca se mergean.
        lanes = sorted(
            set(table_providers(self._table)) | set(table_providers(other_table))
        )
        if len(lanes) > 1:
            raise ProviderMismatchError(
                f"No se pueden fusionar corpora de proveedores distintos {lanes}: "
                "cada proveedor es un carril aparte (ADR 0053 D2). Ingiere cada "
                "proveedor en su propio carril y compara con dos builds."
            )

        rows_self_list = self._table.to_pylist()
        rows_other_list = other_table.to_pylist()

        rows_self: dict[str, dict[str, object]] = {
            str(r["id"]): r for r in rows_self_list
        }
        rows_other: dict[str, dict[str, object]] = {
            str(r["id"]): r for r in rows_other_list
        }

        result_rows: list[dict[str, object]] = []
        for row in rows_self_list:
            id_ = str(row["id"])
            if id_ in rows_other:
                result_rows.append(_merge_rows(row, rows_other[id_]))
            else:
                result_rows.append(row)
        for row in rows_other_list:
            id_ = str(row["id"])
            if id_ not in rows_self:
                result_rows.append(row)

        return InMemoryBackend(
            _rows_to_table(result_rows),
            referenced_refs=self._referenced_refs,
            external_ids=self._external_ids,
            equations=self._equations,
        )

    def apply_curation(
        self,
        ids: list[str],
        *,
        action: str,
        by: str,
        decided_at: str | None = None,
        source: str | None = None,
    ) -> InMemoryBackend:
        """Aplica accept/reject a los ids indicados y devuelve una nueva instancia.

        R2: ``decided_at`` se inyecta desde la frontera (CLI).  Si es ``None``,
        ``_apply_curation_to_rows`` usa ``datetime.now(UTC)`` como fallback.

        Args:
            ids: Lista de ``id`` a actualizar.
            action: ``'accepted'`` o ``'rejected'``.
            by: Identificador de quien decide.
            decided_at: Timestamp ISO8601 UTC de la decisión (inyectado desde
                la frontera CLI; ``None`` = fallback a ``datetime.now(UTC)``).
            source: Origen del evento (p. ej. criterio de filtro PRISMA).
                Si es ``None``, el campo ``source`` del evento queda vacío.

        Returns:
            Nueva instancia con la curación aplicada.
        """
        updated = _apply_curation_to_rows(
            self._table.to_pylist(), ids, action, by, decided_at, source
        )
        return InMemoryBackend(
            _rows_to_table(updated),
            referenced_refs=self._referenced_refs,
            external_ids=self._external_ids,
            equations=self._equations,
        )

    def filter_view(self, view: Literal["seeds", "candidates", "accepted"]) -> pa.Table:
        """Devuelve la tabla filtrada según la vista pedida.

        Args:
            view: ``'seeds'``, ``'candidates'`` o ``'accepted'``.

        Returns:
            Tabla Arrow filtrada.

        Raises:
            ValueError: Si el nombre de vista no es reconocido.
        """
        if view == "seeds":
            mask = self._table.column(Col.IS_SEED)
            return self._table.filter(mask)
        elif view == "candidates":
            col = self._table.column(Col.CURATION_STATUS)
            return self._table.filter(
                pc.equal(col, pa.scalar(CurationStatus.CANDIDATE.value))
            )
        elif view == "accepted":
            col = self._table.column(Col.CURATION_STATUS)
            return self._table.filter(
                pc.equal(col, pa.scalar(CurationStatus.ACCEPTED.value))
            )
        else:
            raise ValueError(
                f"Vista '{view}' no reconocida. Use: seeds, candidates, accepted."
            )

    def corpus_hash(self) -> str:
        """Computa el hash order-independent del contenido (D2).

        Returns:
            Hexdigest SHA-256 del contenido de la tabla.
        """
        return compute_corpus_hash(self._table)

    def __len__(self) -> int:
        """Número de papers en el backend."""
        return len(self._table)

    def __eq__(self, other: object) -> bool:
        """Igualdad canónica: mismo hash de contenido (D2)."""
        if not isinstance(other, InMemoryBackend):
            return False
        return self.corpus_hash() == other.corpus_hash()

    # Extensiones: referenced_but_not_fetched (#54)

    def add_referenced_refs(self, ref_ids: list[str], *, cycle_round: int) -> int:
        """Appendea IDs backward observados a la tabla auxiliar en memoria.

        Solo inserta los que aún no están (idempotente).  ``cycle_round`` se
        acepta por compatibilidad con el protocolo pero no se persiste en
        memoria (el backend en memoria no necesita auditoría de ronda).

        Args:
            ref_ids: IDs de OpenAlex observados en backward chaining.
            cycle_round: Número de ronda del ciclo en curso (ignorado en memoria).

        Returns:
            Número de IDs nuevos insertados.
        """
        existing = set(self._referenced_refs)
        new_ids = [rid for rid in ref_ids if rid not in existing]
        self._referenced_refs.extend(new_ids)
        return len(new_ids)

    def discard_referenced_refs(self, ref_ids: list[str]) -> int:
        """Quita IDs ya incorporados de la tabla auxiliar en memoria (ADR 0064).

        Args:
            ref_ids: IDs a quitar.

        Returns:
            Número de IDs efectivamente quitados.
        """
        drop = set(ref_ids)
        before = len(self._referenced_refs)
        self._referenced_refs = [r for r in self._referenced_refs if r not in drop]
        return before - len(self._referenced_refs)

    def referenced_refs_count(self) -> int:
        """Número de IDs en la tabla auxiliar.

        Returns:
            Conteo total.
        """
        return len(self._referenced_refs)

    def referenced_refs(self) -> list[str]:
        """Lista de IDs en la tabla auxiliar, en orden de inserción.

        Returns:
            Lista de ``ref_id``.
        """
        return list(self._referenced_refs)

    # Extensiones: external_ids (ADR 0036 opción C)

    def add_external_id(self, paper_id: str, engine: str, id: str) -> None:
        """Registra un ID externo para un paper dado un motor.

        Idempotente: si ya existe una entrada ``(paper_id, engine)``, el valor
        se reemplaza (un ID por motor por paper).

        Args:
            paper_id: ID interno del paper en el corpus.
            engine: Nombre del motor / fuente del ID (p. ej. ``'openalex'``,
                ``'s2'``, ``'doi'``).
            id: El ID externo correspondiente a ese motor.
        """
        self._external_ids[(paper_id, engine)] = id

    def add_external_ids_bulk(self, table: pa.Table) -> None:
        """Registra muchos IDs externos y limpia huérfanos (paridad con DuckDB).

        Args:
            table: Tabla Arrow con columnas ``paper_id``, ``engine`` e ``id``.
        """
        for pid, engine, ext_id in zip(
            cast("list[str]", table.column("paper_id").to_pylist()),
            cast("list[str]", table.column("engine").to_pylist()),
            cast("list[str]", table.column("id").to_pylist()),
            strict=True,
        ):
            self._external_ids[(pid, engine)] = ext_id
        live = set(self._table.column(Col.ID).to_pylist())
        self._external_ids = {
            k: v for k, v in self._external_ids.items() if k[0] in live
        }

    def external_ids_for(self, paper_id: str) -> dict[str, str]:
        """Devuelve todos los IDs externos registrados para un paper.

        Args:
            paper_id: ID interno del paper en el corpus.

        Returns:
            Diccionario ``{engine: id}`` con todos los IDs registrados para
            ese paper.  Vacío si el paper no tiene IDs externos registrados.
        """
        return {
            engine: ext_id
            for (pid, engine), ext_id in self._external_ids.items()
            if pid == paper_id
        }

    def all_external_ids(self) -> list[tuple[str, str, str]]:
        """Devuelve todas las entradas de la tabla ``external_ids``.

        Usado internamente para tests de paridad con DuckDBBackend.

        Returns:
            Lista de tuplas ``(paper_id, engine, id)`` en orden no definido.
        """
        return [
            (pid, engine, ext_id)
            for (pid, engine), ext_id in self._external_ids.items()
        ]

    # Extensiones: equations (ADR 0050 D1)

    def persist_equation(
        self,
        equation_id: str,
        *,
        engine: str,
        raw_query: str,
        params_json: str,
        label: str | None = None,
        created_at: str | None = None,
    ) -> None:
        """Persiste (upsert) una ecuación en la tabla lateral en memoria.

        Idempotente: si ``equation_id`` ya existe, reemplaza la fila
        (misma posición en la lista, preserva el orden de primera aparición).

        Args:
            equation_id: PK de la ecuación.
            engine: Motor que ejecutó la búsqueda.
            raw_query: Ecuación cruda tal como la escribió el usuario.
            params_json: JSON string con los parámetros de la ecuación.
            label: Etiqueta humana opcional.
            created_at: Timestamp ISO8601 UTC.  Si es ``None``, se usa
                ``datetime.now(UTC)`` como fallback.
        """
        resolved_at = (
            created_at if created_at is not None else datetime.now(UTC).isoformat()
        )
        row: dict[str, object] = {
            "equation_id": equation_id,
            "engine": engine,
            "raw_query": raw_query,
            "params_json": params_json,
            "label": label,
            "created_at": resolved_at,
        }
        for i, existing in enumerate(self._equations):
            if existing.get("equation_id") == equation_id:
                self._equations[i] = row
                return
        self._equations.append(row)

    def load_equations(self) -> list[dict[str, object]]:
        """Devuelve todas las ecuaciones persistidas, en orden de inserción.

        Returns:
            Lista de dicts (copia defensiva) con las ecuaciones registradas.
        """
        return [dict(eq) for eq in self._equations]
