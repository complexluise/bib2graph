---
title: Instalación
---

# Instalación

bib2graph necesita **Python ≥ 3.11** y funciona en Linux, macOS y Windows. La biblioteca de cada
investigación es un archivo DuckDB; bib2graph trae DuckDB como dependencia y funciona con
**DuckDB 1.x y 2.x** (≥ 1.4.1).

## Con uv (recomendado)

Recomendamos [**uv**](https://docs.astral.sh/uv/) para gestionar el entorno:

```bash
uv tool install bib2graph   # solo el CLI `b2g`, disponible en todo el sistema
uv add bib2graph            # como librería, dentro de tu proyecto
```

## Con pip

```bash
pip install bib2graph
```

## Extras opcionales

Algunas capacidades viven en extras opcionales para mantener el núcleo liviano:

| Extra | Habilita | Instalar |
|-------|----------|----------|
| `bibtex` | Sembrar el corpus desde archivos `.bib` (`b2g seed --from-bib`) | `uv tool install "bib2graph[bibtex]"` |
| `mapeo` | Dependencias de los scripts A–E de la skill `mapeo-estado-arte` (igraph, leidenalg, pandas…) | `uv add "bib2graph[mapeo]"` |

Con `uv add` o `pip install` se usa la misma sintaxis: `uv add "bib2graph[bibtex]"`,
`pip install "bib2graph[bibtex]"`. Los scripts de `mapeo-estado-arte` también declaran sus
dependencias (PEP 723), así que `uv run scripts/<x>.py` las resuelve sin el extra.

## Verifica la instalación

```bash
b2g --version
b2g --help
```

Deberías ver la versión (`b2g, version 0.18.0` o posterior) y el grupo de comandos del CLI `b2g`.
Si es así, sigue con el [Quickstart](quickstart.md).

## API key de OpenAlex (recomendada)

bib2graph funciona sin credenciales, pero para trabajo real conviene una API key gratuita de
OpenAlex en la variable de entorno `OPENALEX_API_KEY`: sin ella, la cuota gratis se agota rápido y
aparecen errores `429`/`401` en pleno forrajeo. Los pasos están en el
[Quickstart](quickstart.md#antes-de-empezar-consigue-tu-api-key-de-openalex).

## Skills para agentes de código (opcional)

Si trabajas con Claude Code u OpenCode, instala las skills que le enseñan al agente a operar
bib2graph:

```bash
b2g skill add                  # skill bib2graph en ~/.claude/skills/bib2graph/
b2g skill add --skill all      # bib2graph + mapeo-estado-arte
b2g skill add --project        # solo en el proyecto actual (.claude/skills/)
b2g skill add --provider opencode
b2g skill providers            # proveedores y skills disponibles
```

`skill add` copia los archivos vendidos dentro del paquete instalado (sin descargas) y es
idempotente; usa `--force` para reemplazar una versión anterior.

## Actualizar bib2graph

```bash
uv tool upgrade bib2graph     # o: uv add bib2graph --upgrade-package bib2graph · pip install -U bib2graph
```

Si instalaste skills, vuelve a ejecutar `b2g skill add --force` (con las mismas opciones) para
que queden a la par de la versión nueva.

Cuando una versión nueva cambia el formato de la biblioteca (`library.duckdb`), el primer comando
que la abre (cualquiera, también `b2g status`) la migra sola. Antes de migrar:

- copia el archivo junto al original, con la versión de origen en el nombre (p. ej.
  `library.duckdb.schema-v4.pre-v5.bak`); nunca pisa un respaldo anterior;
- avisa una vez (en la terminal, o en `warnings` con `--json`) de qué versión a cuál migró y dónde
  quedó la copia.

Si no hay espacio para la copia, no migra y el comando termina con error (exit 5): libera espacio y
vuelve a intentarlo. Una versión anterior de bib2graph ya no abre la biblioteca migrada; para volver
a ella, renombra el `.bak` a `library.duckdb`. Borra el `.bak` cuando ya no lo necesites. Aun así,
lo más seguro es guardar el estado con `b2g snapshot create` antes de actualizar. Detalle en el
[ADR 0078](../decisiones/0078-respaldo-antes-de-migrar-el-store.md).

Las notas de cada versión (qué cambia y qué hacer al actualizar) están en el
[Changelog](../changelog.md).
