# 0060 — Extra `[bibtex]`: solo bibtexparser 2

- **Estado:** Propuesta
- **Fecha:** 2026-12-31
- **Decidido por:** síntesis de la IA sobre [#402](https://github.com/complexluise/bib2graph/issues/402)
  (el issue admitía "bibtexparser 2 o ambas mayores"); la valida el PO al revisar el PR.
- **Milestone:** 0.18.0. Cambia el **piso** de una dependencia del extra `[bibtex]`; el
  comportamiento de `seed --from-bib` y `export --format bibtex` se mantiene.
- **Relacionada con:** [0005](0005-dependencias-extras.md) (política de extras),
  [0030](0030-ecuacion-declarativa-corpus-ejemplo.md) (`seed --from-bib`),
  [0050](0050-contrato-export-corpus-arrow-bibtex-ecuacion.md) D4 (`export --format bibtex`),
  [0054](0054-normalizador-unico-doi-migracion-v4.md) (normalización de DOI).

## Contexto

bibtexparser 2 reescribió la API: ya no existen `bibtexparser.bparser`, `bwriter`,
`bibdatabase` ni `customization`. En 0.15.3 se fijó `bibtexparser>=1.4.4,<2` para que una
instalación nueva no rompiera `seed --from-bib` ni `export --format bibtex` (43 tests caían en
`test-latest-deps`). 2.x es estable en PyPI desde 2026-09 (2.0.1; hoy 2.1.1) y 1.4.x ya no
recibe cambios.

## Decisión

1. **El extra `[bibtex]` exige `bibtexparser>=2.0.1,<3`.** Se deja de soportar 1.x; no hay capa
   de compatibilidad entre mayores.
2. **La carga (`BibtexSource.load`) reproduce lo que hacía 1.x** con
   `BibTexParser(common_strings=True)` + `convert_to_unicode`, usando middlewares de 2.x:
   `ResolveStringReferencesMiddleware`, `RemoveEnclosingMiddleware`, `NormalizeFieldKeys`
   (1.x pasaba los nombres de campo a minúscula; 2.x los deja como vienen) y
   `LatexDecodingMiddleware` (LaTeX → Unicode). Cada entrada se convierte a un `dict` plano antes
   del mapeo al schema canónico, así que el mapeo (`_entry_to_row`) no cambia: mismos campos,
   mismo DOI normalizado, mismas entradas sin título omitidas con `UserWarning`.
3. **Citekeys duplicados:** 1.x dejaba las dos entradas; 2.x aparta la segunda como bloque
   fallido. Se recupera y se le cambia el citekey. El citekey no participa del `id` del paper, así
   que no cambia nada visible.
4. **Bloques fallidos:** si un middleware falla sobre una entrada, se conserva la entrada sin ese
   paso. Los bloques con error de sintaxis se descartan, como en 1.x, pero ahora quedan en el log
   (`logger.warning`).
5. **El export** arma una `Library` de `Entry` en el orden del corpus y escribe con
   `write_string`. Los campos y citekeys son los mismos de antes (ADR 0050 D4). El formato
   cambia un poco (tabulación en vez de espacio, campos en el orden de emisión) pero no el
   contenido.

## Alternativas descartadas

- **Soportar 1.x y 2.x a la vez.** Duplica los caminos de código y obliga a correr los tests
  contra las dos mayores, y 2.x ya es estable. Tampoco hay usuarios que no puedan actualizar: el
  extra es opcional y no tiene otros dependientes.
- **Mantener el techo `<2`.** Deja a los usuarios en una mayor sin mantenimiento y vuelve a
  romper cuando otra dependencia exija 2.x.

## Consecuencias

- Un entorno con el extra `[bibtex]` ahora instala `pylatexenc` (dependencia de 2.x) y deja de
  instalar `pyparsing`.
- Los tests que leían el `.bib` exportado con `bibtexparser.loads` pasan a usar
  `bibtexparser.parse_string`. Las entradas de 2.x aceptan `e["ID"]` y `e["ENTRYTYPE"]`.
- `tests/unit/test_bibtexparser2_compat.py` cubre LaTeX, `@string`, campos en mayúscula,
  citekeys duplicados, bloques rotos y el ciclo export → seed.
