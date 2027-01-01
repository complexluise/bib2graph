---
title: Instalación
---

# Instalación

bib2graph necesita **Python ≥ 3.11**.

## Con uv (recomendado)

Recomendamos [**uv**](https://docs.astral.sh/uv/) para gestionar el entorno:

```bash
uv add bib2graph
```

## Con pip

```bash
pip install bib2graph
```

## Extras opcionales

Algunas capacidades viven en extras opt-in para mantener el núcleo liviano:

| Extra | Habilita | Instalar |
|-------|----------|----------|
| `bibtex` | Sembrar el corpus desde archivos `.bib` | `uv add "bib2graph[bibtex]"` |
| `gui` | Interfaz local (FastAPI + SPA), aún en construcción | `uv add "bib2graph[gui]"` |

## Verificá la instalación

```bash
b2g --help
```

Deberías ver el grupo de comandos del CLI `b2g`. Si es así, seguí con el
[Quickstart](quickstart.md).

## Actualizar bib2graph

Cuando una versión nueva cambia el formato del store (`library.duckdb`), el primer comando que lo
abre (cualquiera, también `b2g status`) lo migra solo. Antes de migrar:

- copia el archivo junto al original, con la versión de origen en el nombre (p. ej.
  `library.duckdb.schema-v4.pre-v5.bak`);
- avisa una vez en la terminal (stderr) de qué versión a cuál migró y dónde quedó la copia.

Si no hay espacio para la copia, no migra y el comando termina con error (exit 5): liberá espacio y
reintentá. Una versión anterior de bib2graph ya no abre el store migrado; para volver a ella, renombrá
el `.bak` a `library.duckdb`. Borrá el `.bak` cuando ya no lo necesites. Detalle en el
[ADR 0078](../decisiones/0078-respaldo-antes-de-migrar-el-store.md).
