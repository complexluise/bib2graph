---
title: Inicio
---

# bib2graph

> De una búsqueda bibliográfica a **redes de citación reproducibles** — una
> biblioteca de literatura que curas tú, sin servidores ni hojas de cálculo.

**bib2graph** toma una ecuación de búsqueda (o un archivo `.bib`, una lista de DOI, un grupo
de autores o una institución), arma un corpus de papers desde [OpenAlex](https://openalex.org), te deja **curarlo** y lo proyecta a
**redes bibliométricas** listas para analizar en Gephi, Cytoscape, networkx o donde quieras:
acoplamiento bibliográfico, co-citación, co-autoría, colaboración institucional y co-ocurrencia de keywords.

El corpus **persiste y crece** entre sesiones, y el resultado es **reproducible**:
mismo input, mismas redes.

!!! warning "Alpha"
    Mientras la versión sea `0.x`, la API puede cambiar entre releases menores.
    Úsalo para explorar y validar, no como dependencia estable de producción
    todavía.

---

## Empieza: pídeselo a un asistente de IA

No hace falta instalar nada en tu máquina. Abre Claude, ChatGPT o MiniMax (con
ejecución de código activada) y pégale esto:

!!! example
    ```text
    Instala la librería de Python "bib2graph" (pip install bib2graph) en tu
    entorno de ejecución de código, entiende el CLI corriendo `b2g --help`, y
    confírmame que tienes salida a internet hacia la API de OpenAlex.
    ```

El [asistente de IA](reference/glosario.md#asistente-de-ia) instala bib2graph en
su propio entorno y te confirma si puede operarlo — tú no abres una terminal.
Este es el camino recomendado, programes o no: incluso si escribes código todos
los días, para una exploración puntual es más rápido que instalarlo tú mismo.

👉 [Tutorial completo: Tu primer mapa de investigación (5 min)](tutoriales/primer-mapa.md)

---

## ¿Prefieres instalarlo tú? Más control

Para scripting, integraciones, o si quieres correr bib2graph directamente en tu
propio código:

<div class="grid cards" markdown>

-   :material-download: **[Instalación](getting-started/installation.md)**

    Instala `bib2graph` con `uv` o `pip` en un minuto.

-   :material-rocket-launch: **[Quickstart](getting-started/quickstart.md)**

    El ciclo mínimo en 2 minutos — desde ecuación a GraphML.

-   :material-hammer-wrench: **[Guías (CLI + asistente)](guias/index.md)**

    Instalas bib2graph y un asistente te ayuda con las partes difíciles.

</div>

## Qué hace

- **Calibra antes de sembrar:** `seed --preview` muestra el universo de resultados, conteos por
  ventana de años y el top 10 por citas sin tocar el corpus; `--batch` compara varias ecuaciones.
- **Siembra** desde una ecuación (OpenAlex por defecto; también Semantic Scholar y DOAJ), un
  archivo BibTeX, una lista de DOI/arXiv/citas, un grupo de autores o una institución.
- **Completa lo que falta** (`hydrate`): abstract, referencias, autores, tipo de obra, citas.
- **Expande** el corpus siguiendo citaciones, rankeando candidatos por
  estructura — sin IA. Con `--budget` corta limpio y la siguiente corrida retoma.
- **Panel de salud** en `status`: cobertura, duplicados probables y qué aporta a cada red.
- **Curas tú:** acepta/rechaza papers, filtros PRISMA, versiones duplicadas (`curate dedup`),
  etiquetas o capas propias (`curate tag`), todo versionable en CSV.
- **5 redes bibliométricas:** acoplamiento, co-citación, co-autoría,
  instituciones, co-keywords; lectura por comunidad.
- **Biblioteca persistente** (DuckDB) que crece entre sesiones, con respaldo automático antes
  de migrar de formato.
- **Reproducible:** mismo corpus → mismas redes y comunidades (hash de contenido).
- **Dos interfaces:** CLI scriptable (`b2g`, salida `--json`) y librería de Python.
- **Exporta** a GraphML/CSV (con comunidad, metadatos y etiquetas por nodo) para Gephi,
  Cytoscape, networkx, etc., y el corpus a Arrow o BibTeX.

## Cómo se construye (y la IA)

bib2graph se desarrolla **con la IA en el lazo**: una persona plantea el problema,
decide y **aprueba cada cambio**; modelos de IA implementan el código, los tests y
la documentación bajo esa dirección. **El producto en sí no usa IA generativa** —
el ranking del forrajeo es estructura bibliométrica determinista (acoplamiento,
co-citación, centralidad), sin LLM ni embeddings, y la curación es 100% humana. El
detalle está en [IA en el desarrollo](ai-disclosure.md).

## Licencia

[GPL-3.0-or-later](https://github.com/complexluise/bib2graph/blob/main/LICENSE) —
software libre con copyleft fuerte: cualquier derivado que se distribuya debe
seguir siendo libre y de código abierto. Es deliberado: esta herramienta queda
para la comunidad y no puede cerrarse en un producto propietario.
