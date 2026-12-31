"""equivalence — equivalencias de papers sin DOI entre carriles (ADR 0055).

Núcleo **puro**: sin I/O, sin ``duckdb``, sin red.  Recibe la tabla de TODOS los
carriles y devuelve la tabla derivada ``paper_equivalences`` (``id``,
``class_id``, ``evidence``).  Una equivalencia no cambia ids ni funde registros:
solo dice «estos ids son el mismo trabajo a efectos de curación» (ADR 0053 D2.2
por clase de equivalencia).

Regla (D2, única evidencia del MVP: ``title_year_author``):

1. Clave por fila ``(_title_key(title), year, surname_key(authors_raw[0]))``.
2. Elegible: título de >= 3 tokens, ``year`` no nulo, primer autor con apellido.
3. Si en un carril dos o más ids comparten la clave, ninguno participa
   (ambiguo).
4. Las filas de una misma clave en carriles distintos se unen; las clases se
   cierran por ids compartidos (union-find, O(n)).
5. Se descarta la clase entera si tiene dos ``doi:`` distintos, dos ids del
   mismo carril, o decisiones humanas con ``curation_status`` distinto.
6. ``class_id = MIN(id)``.
"""

from __future__ import annotations

from collections import defaultdict

import pyarrow as pa

from bib2graph.backends.memory import _latest_human_decided_at, _parse_provenance
from bib2graph.corpus import _title_key

EVIDENCE_TITLE_YEAR_AUTHOR = "title_year_author"

EQUIVALENCES_SCHEMA = pa.schema(
    [
        pa.field("id", pa.string(), nullable=False),
        pa.field("class_id", pa.string(), nullable=False),
        pa.field("evidence", pa.string(), nullable=False),
    ]
)

_MIN_TITLE_TOKENS = 3


def surname_key(name: str | None) -> str:
    """Apellido normalizado de un nombre de autor (ADR 0055 D2.1).

    Toma la parte antes de la coma si la hay (``"Morin, Edgar"``) o el nombre
    entero (``"Edgar Morin"``), le aplica ``_title_key`` y devuelve el último
    token.  ``"Higuera-Cárdenas, Luis"`` y ``"Luis Higuera Cárdenas"`` dan
    ``"cardenas"``.  ``""`` si no hay nombre utilizable.
    """
    if not name:
        return ""
    head = name.split(",", 1)[0] if "," in name else name
    tokens = _title_key(head).split()
    return tokens[-1] if tokens else ""


def _find(parent: dict[str, str], x: str) -> str:
    root = x
    while parent[root] != root:
        root = parent[root]
    while parent[x] != root:  # compresión de camino
        parent[x], x = root, parent[x]
    return root


def compute_equivalences(table: pa.Table) -> pa.Table:
    """Calcula las clases de equivalencia entre carriles (ADR 0055 D2).

    Args:
        table: Filas de TODOS los carriles; columnas mínimas ``id``,
            ``provider``, ``title``, ``year``, ``authors_raw``,
            ``curation_status`` y ``provenance``.

    Returns:
        Tabla ``EQUIVALENCES_SCHEMA`` ordenada por ``id``: solo ids en clases
        de dos o más ids.  Determinista y sin depender del orden de entrada.
    """
    ids = table.column("id").to_pylist()
    providers = table.column("provider").to_pylist()
    titles = table.column("title").to_pylist()
    years = table.column("year").to_pylist()
    authors = table.column("authors_raw").to_pylist()
    statuses = table.column("curation_status").to_pylist()
    provs = table.column("provenance").to_pylist()

    id_lanes: dict[str, set[str]] = defaultdict(set)
    human_statuses: dict[str, set[str]] = defaultdict(set)
    # clave -> carril -> ids
    groups: dict[tuple[str, int, str], dict[str, set[str]]] = defaultdict(
        lambda: defaultdict(set)
    )
    for id_, lane, title, year, auth, status, prov in zip(
        ids, providers, titles, years, authors, statuses, provs, strict=True
    ):
        id_lanes[id_].add(lane)
        # Prefiltro barato (superconjunto): solo parsea el JSON si menciona una
        # acción humana; evita pagar el parseo en las miles de filas sin curar.
        if (
            prov
            and ("accepted" in prov or "rejected" in prov)
            and _latest_human_decided_at(_parse_provenance(prov)) is not None
        ):
            human_statuses[id_].add(status)
        if year is None or not title or not auth:
            continue
        tkey = _title_key(title)
        if len(tkey.split()) < _MIN_TITLE_TOKENS:
            continue
        surname = surname_key(auth[0])
        if not surname:
            continue
        groups[(tkey, year, surname)][lane].add(id_)

    parent: dict[str, str] = {}
    for by_lane in groups.values():
        members = sorted(
            {i for lane_ids in by_lane.values() if len(lane_ids) == 1 for i in lane_ids}
        )
        if len(members) < 2:
            continue
        for m in members:
            parent.setdefault(m, m)
        root = _find(parent, members[0])
        for m in members[1:]:
            parent[_find(parent, m)] = root

    classes: dict[str, list[str]] = defaultdict(list)
    for m in parent:
        classes[_find(parent, m)].append(m)

    out: list[tuple[str, str]] = []
    for members in classes.values():
        if len(members) < 2:
            continue
        if sum(1 for m in members if m.startswith("doi:")) > 1:
            continue
        lane_count: dict[str, int] = defaultdict(int)
        for m in members:
            for lane in id_lanes[m]:
                lane_count[lane] += 1
        if any(n > 1 for n in lane_count.values()):
            continue
        humans: set[str] = set()
        for m in members:
            humans |= human_statuses.get(m, set())
        if len(humans) > 1:
            continue
        class_id = min(members)
        out.extend((m, class_id) for m in members)

    out.sort()
    return pa.table(
        {
            "id": [o[0] for o in out],
            "class_id": [o[1] for o in out],
            "evidence": [EVIDENCE_TITLE_YEAR_AUTHOR] * len(out),
        },
        schema=EQUIVALENCES_SCHEMA,
    )
