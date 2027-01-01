---
title: Fuentes (siembra)
---

# Fuentes (siembra)

La costura de **ingesta**: `Source` y sus implementaciones siembran el corpus
inicial desde una ecuación de búsqueda (OpenAlex por defecto; también Semantic
Scholar y DOAJ, cada uno en su carril) o desde un archivo BibTeX. La ecuación y el
`.bib` son puertas primarias. `EquationSpec` es la forma declarativa de la
ecuación (la que lee `b2g seed --spec` y cada fila de `--batch`).

::: bib2graph.Source
::: bib2graph.OpenAlexSource
::: bib2graph.sources.semanticscholar.SemanticScholarSource
::: bib2graph.sources.doaj.DoajSource
::: bib2graph.BibtexSource
::: bib2graph.SeedResult
::: bib2graph.sources.equation.EquationSpec
    options:
      docstring_options:
        warn_unknown_params: false
        warn_missing_types: false
