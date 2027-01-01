"""workspace — Abstracción de «una investigación = una carpeta workspace».

Capa seam-level: maneja filesystem, paths y manifest.  El núcleo puro
(corpus, cycle, projectors, analyzer) **NO importa este módulo**.

Estructura canónica de un workspace:

    mi-investigacion/
    ├── workspace.json    # marcador + manifest mínimo
    ├── library.duckdb    # biblioteca viva
    ├── networks/         # cache de redes (build), regenerable
    ├── snapshots/        # snapshots sellados
    └── exports/          # exports regenerables

Resolución ambiente (patrón git/cargo), de mayor a menor precedencia:
  1. ``--workspace`` explícito en la invocación CLI.
  2. Variable de entorno ``B2G_WORKSPACE``.
  3. Caminar hacia arriba desde cwd buscando ``workspace.json``.
  4. Sin ninguno → ``WorkspaceNotFoundError`` con sugerencia accionable.

El modo degenerado (``--store archivo.duckdb`` suelto) fue eliminado en #75.
La única unidad canónica de persistencia es la carpeta con ``workspace.json``.

ADR 0029: https://github.com/complexluise/bib2graph/docs/decisiones/0029-workspace-por-investigacion.md
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from bib2graph.constants import DEFAULT_PROVIDER, Provider

WORKSPACE_MANIFEST_FILE = "workspace.json"
WORKSPACE_SCHEMA_VERSION = "1"
LIBRARY_FILENAME = "library.duckdb"


def _lib_version() -> str:
    """Devuelve la versión instalada de bib2graph (fallback 'unknown')."""
    try:
        import importlib.metadata as _meta

        return _meta.version("bib2graph")
    except Exception:
        return "unknown"


class WorkspaceManifest(BaseModel):
    """Manifest mínimo del workspace (marcador + metadatos de versión).

    Campos:
        name: Nombre legible de la investigación.
        created_at: Timestamp ISO-8601 UTC de creación (frontera, no entra a hashes).
        bib2graph_version: Versión del paquete al momento de la creación.
        schema_version: Versión del **formato de** ``workspace.json`` (``"1"``).
            No es la versión del store: esa vive en ``store_meta`` del
            ``library.duckdb``, la migra el backend al abrirlo y la informa
            ``b2g status`` (``data.store_schema_version``; ADR 0059 D2).
        source: Proveedor por defecto de la investigación (ADR 0053 D1;
            ``openalex`` | ``s2`` | ``doaj``).  Campo aditivo con default: un
            ``workspace.json`` sin él se lee como ``openalex`` (sin migración;
            ``schema_version`` no cambia).
    """

    name: str
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    bib2graph_version: str = Field(default_factory=_lib_version)
    schema_version: str = WORKSPACE_SCHEMA_VERSION
    source: Provider = DEFAULT_PROVIDER


class WorkspaceManifestError(Exception):
    """El ``workspace.json`` existe pero su contenido no es válido.

    Mensaje accionable (p. ej. ``source`` con un proveedor desconocido: lista
    los válidos).
    """


class WorkspaceNotFoundError(Exception):
    """No se pudo resolver ningún workspace desde el contexto actual.

    Incluye un mensaje accionable que sugiere ``b2g init .`` o ``--workspace``.
    """

    def __init__(self, message: str | None = None) -> None:
        if message is None:
            message = (
                "No se encontró un workspace activo.\n"
                "  • Crea uno con: b2g init <nombre> (o b2g init . para el directorio actual)\n"
                "  • O apunta a uno con: --workspace <carpeta>\n"
                "  • O exporta la variable: export B2G_WORKSPACE=<carpeta>"
            )
        super().__init__(message)


class WorkspaceExistsError(Exception):
    """Ya existe un workspace.json en el directorio destino."""


_DIRS = ("networks", "snapshots", "exports")


class Workspace:
    """Abstracción de «una investigación = una carpeta workspace».

    Maneja scaffolding, resolución ambiente y acceso a paths derivados.
    No importa duckdb ni ningún módulo del núcleo.

    Atributos principales:
        root: Carpeta raíz del workspace.
        manifest: ``WorkspaceManifest`` leído/creado.
        library_path: Ruta al archivo ``library.duckdb``.
        networks_dir: Ruta al directorio ``networks/``.
        snapshots_dir: Ruta al directorio ``snapshots/``.
        exports_dir: Ruta al directorio ``exports/``.
        source: De dónde salió la resolución (``"flag"``, ``"env"``, ``"cwd"``, ``"init"``).
    """

    def __init__(
        self,
        *,
        root: Path,
        library_path: Path,
        manifest: WorkspaceManifest | None,
        source: str,
        walked_up: bool = False,
    ) -> None:
        self._root = root
        self._library_path = library_path
        self._manifest = manifest
        self._source = source
        self._walked_up = walked_up

    @property
    def root(self) -> Path:
        """Carpeta raíz del workspace."""
        return self._root

    @property
    def library_path(self) -> Path:
        """Ruta al archivo ``library.duckdb``."""
        return self._library_path

    @property
    def networks_dir(self) -> Path:
        """Directorio ``networks/`` del workspace."""
        return self._root / "networks"

    @property
    def snapshots_dir(self) -> Path:
        """Directorio ``snapshots/`` del workspace."""
        return self._root / "snapshots"

    @property
    def exports_dir(self) -> Path:
        """Directorio ``exports/`` del workspace."""
        return self._root / "exports"

    @property
    def manifest(self) -> WorkspaceManifest | None:
        """Manifest del workspace."""
        return self._manifest

    @property
    def source(self) -> str:
        """De dónde salió la resolución del workspace.

        Valores posibles: ``"flag"``, ``"env"``, ``"cwd"``, ``"init"``.
        """
        return self._source

    @property
    def walked_up(self) -> bool:
        """``True`` si la resolución subió de directorio desde el cwd (#382).

        Solo es ``True`` con ``source == "cwd"`` cuando ``workspace.json`` no
        estaba en el cwd mismo sino en un ancestro.
        """
        return self._walked_up

    @property
    def provider(self) -> Provider:
        """Proveedor por defecto de la investigación (``workspace.json.source``).

        No reutilizar ``Workspace.source`` (origen de resolución del workspace):
        ADR 0053 D1.7.  Un workspace sin manifest cae al default (``openalex``).
        """
        return self._manifest.source if self._manifest else DEFAULT_PROVIDER

    @classmethod
    def init(
        cls, path: Path, name: str, *, source: Provider = DEFAULT_PROVIDER
    ) -> Workspace:
        """Scaffolds una carpeta como workspace nuevo.

        Crea el directorio ``path`` (si no existe), escribe ``workspace.json``,
        crea los subdirectorios ``networks/``, ``snapshots/``, ``exports/`` y
        toca ``library.duckdb`` mediante el store existente para inicializarlo.

        Args:
            path: Ruta de la carpeta a inicializar como workspace.
            name: Nombre legible de la investigación.
            source: Proveedor por defecto de la investigación (se escribe como
                ``"source"`` en ``workspace.json``).

        Returns:
            Workspace recién creado.

        Raises:
            WorkspaceExistsError: Si ya existe un ``workspace.json`` en ``path``.
        """
        root = path.resolve()
        manifest_path = root / WORKSPACE_MANIFEST_FILE

        if manifest_path.exists():
            raise WorkspaceExistsError(
                f"Ya existe un workspace en '{root}'. "
                "Si quieres reiniciarlo, borra workspace.json manualmente."
            )

        root.mkdir(parents=True, exist_ok=True)
        for d in _DIRS:
            (root / d).mkdir(exist_ok=True)

        manifest = WorkspaceManifest(name=name, source=source)
        manifest_path.write_text(
            json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # Inicializar library.duckdb vía DuckDBStore (carga perezosa de duckdb)
        library_path = root / LIBRARY_FILENAME
        _init_library(library_path, source)

        return cls(
            root=root,
            library_path=library_path,
            manifest=manifest,
            source="init",
        )

    @classmethod
    def open(
        cls, path: Path, *, source: str = "flag", walked_up: bool = False
    ) -> Workspace:
        """Abre un workspace existente desde su carpeta raíz.

        Args:
            path: Carpeta raíz del workspace (debe contener ``workspace.json``).
            source: Etiqueta de origen para diagnóstico.
            walked_up: Si la resolución subió de directorio desde el cwd.

        Returns:
            Workspace resuelto.

        Raises:
            WorkspaceNotFoundError: Si no existe ``workspace.json`` en ``path``.
        """
        root = path.resolve()
        manifest_path = root / WORKSPACE_MANIFEST_FILE
        if not manifest_path.exists():
            raise WorkspaceNotFoundError(
                f"No se encontró workspace.json en '{root}'. "
                "¿Es esta la carpeta correcta? Puedes crear el workspace con "
                f"'b2g init {root.name}' o apuntar a otro con '--workspace <carpeta>'."
            )
        manifest = _read_manifest(manifest_path)
        library_path = root / LIBRARY_FILENAME
        return cls(
            root=root,
            library_path=library_path,
            manifest=manifest,
            source=source,
            walked_up=walked_up,
        )

    @classmethod
    def resolve(
        cls,
        *,
        workspace: str | None = None,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> Workspace:
        """Resuelve el workspace activo aplicando la precedencia del ADR 0029.

        Precedencia (de mayor a menor):
          1. ``workspace`` (--workspace explícito) → ``Workspace.open()``.
          2. ``B2G_WORKSPACE`` en ``env`` → ``Workspace.open()``.
          3. Caminar hacia arriba desde ``cwd`` buscando ``workspace.json``.
          4. Ninguno → ``WorkspaceNotFoundError``.

        El modo degenerado (--store archivo.duckdb suelto) fue eliminado en #75.
        El flag ``--store`` ya no existe en el CLI: pasarlo produce el error
        estándar de Click ("No such option"). La única unidad canónica es la
        carpeta con ``workspace.json``.

        Args:
            workspace: Ruta a la carpeta del workspace (--workspace).
            cwd: Directorio actual (default: ``Path.cwd()``).
            env: Variables de entorno (default: ``os.environ``).

        Returns:
            El ``Workspace`` resuelto.

        Raises:
            WorkspaceNotFoundError: Si no se puede resolver ningún workspace.
        """
        if env is None:
            env = dict(os.environ)
        if cwd is None:
            cwd = Path.cwd()

        if workspace is not None:
            return cls.open(Path(workspace), source="flag")

        env_ws = env.get("B2G_WORKSPACE")
        if env_ws:
            return cls.open(Path(env_ws), source="env")

        found = _walk_up(cwd)
        if found is not None:
            return cls.open(found, source="cwd", walked_up=found != cwd.resolve())

        raise WorkspaceNotFoundError()

    def __repr__(self) -> str:
        return (
            f"Workspace(root={self._root!r}, "
            f"library={self._library_path!r}, source={self._source!r})"
        )

    def read_networks_corpus_hash(self) -> str | None:
        """Lee el ``corpus_hash`` sellado en ``networks/.corpus_hash``.

        Devuelve ``None`` si el archivo no existe (cache no generada aún).

        Returns:
            El hash sellado como string, o ``None``.
        """
        hash_file = self.networks_dir / ".corpus_hash"
        if not hash_file.exists():
            return None
        return hash_file.read_text(encoding="utf-8").strip()

    def read_networks_provider(self) -> Provider:
        """Carril (proveedor) con el que se construyó la cache ``networks/``.

        Lee ``networks/.provider`` (sellado por ``build``, ADR 0053 D2.3/R5).
        Una cache anterior a #253 no lo tiene: se construyó bajo el guard de un
        único proveedor por investigación, o sea con ``workspace.json.source``.

        Returns:
            El carril sellado, o ``self.provider`` si no hay sello.

        Raises:
            ValueError: Si el sello contiene un proveedor desconocido.
        """
        return read_sealed_provider(self.networks_dir) or self.provider

    def read_networks_scope(self) -> str:
        """Scope (vocab interno) con el que ``build`` sembró ``networks/``.

        Lee ``networks/.scope`` (ADR 0056 D2).  Una cache anterior a 0.16.0 no
        lo tiene: se construyó con el default de entonces, ``all``.

        Returns:
            Token interno (``active``/``all``/``accepted``/``seeds_only``).
        """
        seal = self.networks_dir / ".scope"
        if not seal.exists():
            return "all"
        return seal.read_text(encoding="utf-8").strip() or "all"

    def read_networks_tags(self) -> list[str]:
        """Etiquetas con las que ``build --tag`` recortó ``networks/`` (ADR 0069 D6).

        Lee ``networks/.tags`` (una por línea); sin sello → ``[]`` (sin recorte).
        """
        seal = self.networks_dir / ".tags"
        if not seal.exists():
            return []
        return [t for t in seal.read_text(encoding="utf-8").splitlines() if t.strip()]

    def is_networks_cache_stale(self, live_corpus_hash: str) -> bool:
        """Verifica si la cache de redes está desactualizada respecto al corpus vivo.

        Compara el ``corpus_hash`` sellado en ``networks/.corpus_hash`` con el
        ``live_corpus_hash`` del corpus actual.  Devuelve ``True`` si la cache
        existe pero su hash no coincide (stale); ``False`` si coincide o si la
        cache todavía no existe (no hay cache que invalidar).

        Args:
            live_corpus_hash: Hash del corpus vivo (calculado con
                ``compute_corpus_hash``).

        Returns:
            ``True`` si la cache existe y su hash difiere del corpus vivo.
            ``False`` en cualquier otro caso.
        """
        sealed = self.read_networks_corpus_hash()
        if sealed is None:
            return False
        return sealed != live_corpus_hash

    def list_snapshots(self) -> list[dict[str, Any]]:
        """Escanea ``snapshots_dir`` y devuelve los metadatos de cada snapshot.

        Para cada subdirectorio de ``snapshots/`` que contenga
        ``corpus.parquet`` + ``manifest.json``, lee el manifest y cuenta las
        filas del parquet.  Devuelve la lista ordenada por nombre de directorio
        (lexicográfico, que coincide con el orden cronológico cuando los nombres
        son timestamps o contadores).

        Returns:
            Lista de dicts
            ``{id, corpus_hash, created_at, total_papers, schema_version}``,
            ordenada por nombre del directorio snapshot.
        """
        import contextlib
        import json as _json

        snapshots: list[dict[str, Any]] = []

        if not self.snapshots_dir.exists():
            return snapshots

        for snap_dir in sorted(self.snapshots_dir.iterdir()):
            if not snap_dir.is_dir():
                continue
            parquet_path = snap_dir / "corpus.parquet"
            if not parquet_path.exists():
                continue

            manifest_data: dict[str, Any] = {}
            manifest_path = snap_dir / "manifest.json"
            if manifest_path.exists():
                with contextlib.suppress(_json.JSONDecodeError, OSError):
                    manifest_data = _json.loads(
                        manifest_path.read_text(encoding="utf-8")
                    )

            # Contar filas sin cargar todas las columnas
            total_papers = 0
            try:
                import pyarrow.parquet as pq

                meta = pq.read_metadata(parquet_path)
                total_papers = meta.num_rows
            except Exception:
                pass

            snapshots.append(
                {
                    "id": snap_dir.name,
                    "corpus_hash": manifest_data.get("corpus_hash"),
                    "created_at": manifest_data.get("created_at"),
                    "total_papers": total_papers,
                    "schema_version": manifest_data.get("schema_version"),
                }
            )

        return snapshots

    def to_dict(self) -> dict[str, Any]:
        """Serializa el workspace a dict para el envelope JSON del CLI."""
        return {
            "root": str(self._root),
            "library_path": str(self._library_path),
            "networks_dir": str(self.networks_dir),
            "snapshots_dir": str(self.snapshots_dir),
            "exports_dir": str(self.exports_dir),
            "source": self._source,
            "manifest": (
                self._manifest.model_dump(mode="json") if self._manifest else None
            ),
        }


# Helpers internos
def read_sealed_provider(networks_dir: Path) -> Provider | None:
    """Lee ``<networks_dir>/.provider``; ``None`` si no existe (ADR 0053 R5).

    Raises:
        ValueError: Si el archivo contiene un proveedor desconocido.
    """
    seal = networks_dir / ".provider"
    if not seal.exists():
        return None
    return Provider(seal.read_text(encoding="utf-8").strip())


def _walk_up(start: Path) -> Path | None:
    """Camina hacia arriba desde ``start`` buscando un directorio con workspace.json.

    Args:
        start: Directorio desde donde comenzar la búsqueda.

    Returns:
        El primer directorio que contiene ``workspace.json``, o ``None``.
    """
    current = start.resolve()
    while True:
        if (current / WORKSPACE_MANIFEST_FILE).exists():
            return current
        parent = current.parent
        if parent == current:
            # Llegamos a la raíz del filesystem sin encontrar nada
            return None
        current = parent


def _read_manifest(path: Path) -> WorkspaceManifest:
    """Lee y valida el manifest desde un archivo workspace.json.

    Args:
        path: Ruta al archivo ``workspace.json``.

    Returns:
        WorkspaceManifest validado con Pydantic.
    """
    raw = json.loads(path.read_text(encoding="utf-8"))
    try:
        return WorkspaceManifest.model_validate(raw)
    except ValidationError as exc:
        valid = ", ".join(p.value for p in Provider)
        if any(err["loc"] == ("source",) for err in exc.errors()):
            raise WorkspaceManifestError(
                f"workspace.json ('{path}') tiene un 'source' inválido: "
                f"{raw.get('source')!r}. Proveedores válidos: {valid}. "
                "Corrige el campo 'source' del archivo."
            ) from exc
        raise WorkspaceManifestError(
            f"workspace.json ('{path}') es inválido: {exc}"
        ) from exc


def _init_library(library_path: Path, provider: Provider = DEFAULT_PROVIDER) -> None:
    """Inicializa la biblioteca viva en ``library_path`` vía DuckDBStore.

    Importación perezosa de duckdb: solo se importa cuando se llama esta función.
    El núcleo (workspace.py en sí) no importa duckdb al nivel de módulo.

    Si ``library_path`` es un store v1 (``b2g init .`` adopta un ``.duckdb``
    legacy), esta apertura lo migra a v2 etiquetando sus filas con ``provider``
    (= ``workspace.json.source``; ADR 0053 D2.4).

    Args:
        library_path: Ruta donde crear el archivo ``library.duckdb``.
        provider: Carril del workspace; también es el carril legacy de la
            migración.
    """
    from bib2graph.stores.duckdb import DuckDBStore

    DuckDBStore(library_path, provider, provider).close()
