# 0061 — Compatibilidad con DuckDB 1.x y 2.x: resultados consumidos y formato de store portable

- **Estado:** Propuesta
- **Fecha:** 2026-12-31
- **Decidido por:** IA (coder), a partir del DoD de #397; pendiente de validación del PO.
- **Milestone:** 0.18.0.
- **Precisa:** [0009](0009-biblioteca-viva-duckdb.md) (biblioteca viva en DuckDB) y
  [0019](0019-concurrencia-diferida.md) (single-writer: qué error es "bloqueado").
- **Origen:** [#397](https://github.com/complexluise/bib2graph/issues/397).

## Contexto

DuckDB 2.0 (PyPI, nov-2026) cambió tres cosas que tocan al `DuckDBBackend`:

1. **Resultados abiertos.** El resultado de `execute()` queda abierto hasta que un fetch devuelve
   "sin filas"; mientras tanto cualquier otra operación sobre la conexión (`execute`, `register`,
   `create_function`, leer una relación) lanza `ResourceInUseException`. `fetchone()` no lo cierra
   aunque la consulta tenga una sola fila. Con `duckdb==2.0.1` fallaban 60+ tests y por eso
   0.15.2/0.16 fijaron `duckdb<2`.
2. **Arrow desde `execute()`.** Se quitó `fetch_arrow_table()` de los resultados de `execute()`;
   `to_arrow_table()` sigue pero copia y emite un `UserWarning`. El camino recomendado es la API
   relacional (`con.sql(q).to_arrow_table()`).
3. **Formato de archivo.** 2.x lee y escribe archivos de 1.x **sin reescribirlos** (conservan su
   versión de storage y 1.x los sigue abriendo), pero un archivo **nuevo** creado por 2.x usa el
   storage 2.0 (versión 69), que ningún 1.x abre: `IO Error: Trying to read a database file with
   version number 69…`. El backend traducía todo `IOException` de apertura a `StoreLockedError`
   ("bloqueado por otro escritor"), un diagnóstico falso para este caso.

## Decisión

- **D1 — Se soportan ambos mayores: `duckdb>=1.4.1,<3`.** No se fuerza a los usuarios a subir de
  mayor. El piso sube de `0.10` a `1.4.1` porque es la primera versión con `duckdb.func` (que el
  backend importa desde el Hito 3): por debajo, bib2graph ya no importaba, así que el piso anterior
  era falso. El lock fija 2.x; el CI suma el job `test-duckdb1`, que superpone el último 1.x
  (`uv run --with "duckdb>=1.4.1,<2"`). `test-latest-deps` cubre lo último permitido.
- **D2 — Toda lectura del backend consume el resultado completo.** Dos helpers de
  `backends/duckdb.py` concentran las lecturas: `_fetchone(con, sql, params)` (`fetchall()` y
  primera fila) y `_fetch_arrow(con, sql, params)` (`con.sql(...).to_arrow_table()`). Ningún
  `execute(...).fetchone()` ni `execute(...).to_arrow_table()` queda en el backend. Comportamiento
  idéntico en 1.x y 2.x (mismo `corpus_hash` sobre el mismo store).
- **D3 — Los stores nuevos se crean en formato de storage 1.0.** Al crear un `library.duckdb` con
  DuckDB 2, el backend abre una conexión efímera con
  `storage_compatibility_version = 'v1.0.0'` (el formato que 1.x escribe por defecto), la cierra y
  reabre con la configuración por defecto. Así un workspace sigue siendo portable entre entornos con
  distinto mayor (colaboradores, CI, un downgrade). La config no queda en la conexión viva porque
  DuckDB rechaza dos conexiones al mismo archivo, en un proceso, con configuraciones distintas (p. ej.
  un `duckdb.connect(path)` del usuario en un notebook). bib2graph no usa nada del storage 2.0.
- **D4 — Archivo de un DuckDB más nuevo → `StoreSchemaError`, no `StoreLockedError`.** Si la
  apertura falla porque el archivo usa un formato de storage más nuevo que el DuckDB instalado, el
  error dice eso y sugiere actualizar DuckDB. Sigue siendo `OSError` (exit code `5`, como antes).

## Consecuencias

- **Stores existentes:** un store creado con 1.x se abre con 2.x sin migración ni conversión; tras
  escribirlo con 2.x sigue abriéndose con 1.x. Verificado con un store 1.5.3 (mismo `corpus_hash`
  antes y después) y con un store creado por 2.0.1 reabierto con 1.5.6.
- **Stores creados con 2.x antes de D3** (p. ej. con DuckDB crudo): 2.x los abre; 1.x falla con el
  mensaje de D4. Para bajarlos al formato 1.x: `ATTACH 'nuevo.duckdb' (STORAGE_VERSION 'v1.0.0')` +
  `COPY FROM DATABASE` desde DuckDB 2 (o `EXPORT DATABASE` / `IMPORT DATABASE`).
- Pasar al storage 2.0 (si algún día hace falta una de sus capacidades) es una decisión nueva: basta
  con quitar el pin de D3, a costa de la portabilidad hacia 1.x.
- El techo `<3` se levanta solo después de validar el próximo mayor.
