# 0078 — Respaldo del store antes de la migración automática

- **Estado:** Aceptada (2027-01-01, PO; publicada en 0.18.0)
- **Fecha:** 2027-01-01
- **Decidido por:** PO (migración automática con respaldo y aviso); forma = síntesis IA. Pendiente de
  validación del PO.
- **Milestone:** 0.18.0.
- **Precisa:** [0053](0053-multiproveedor-seleccion-coexistencia-identidad.md) D2.4/D3,
  [0054](0054-normalizador-unico-doi-migracion-v4.md) D2 y
  [0072](0072-tipo-de-obra-y-citas-globales-en-el-corpus.md) (cadena de migraciones del store).
- **Origen:** simulaciones pre-release de 0.18 (hallazgo S-2).

## Contexto

Abrir un store con `schema_version` `"1"` a `"4"` lo migra a `"5"` en la misma apertura, también
desde un comando de solo lectura como `b2g status`. La migración es correcta y transaccional, pero
era silenciosa (`warnings: []`) y sin vuelta atrás: después de un `status`, bib2graph 0.17.x ya no
abre el store ("schema_version=5, más nuevo"). La doc recomendaba `b2g snapshot create` antes de
actualizar, pero nada lo recordaba en el momento de migrar.

## Decisión

- **D1 — La migración automática se mantiene.** Pedir un comando explícito rompería los flujos de
  agente que abren el store con cualquier verbo; el problema era la falta de respaldo y de aviso,
  no la migración.
- **D2 — Antes de migrar se copia el archivo.** `DuckDBBackend` lee la versión del schema con una
  conexión de **solo lectura** (no modifica el archivo ni toma el lock de escritura). Si es `"1"` a
  `"4"`, copia el `.duckdb` (y su `.wal`, si hay) junto al store, **antes de abrirlo para escribir**
  (las migraciones aditivas de v1 corren antes de la transacción, así que el respaldo tiene que ser
  previo a todo). Nombre: `<store>.schema-v<origen>.pre-v<destino>.bak`, p. ej.
  `library.duckdb.schema-v1.pre-v5.bak`. Nunca se pisa un respaldo: si el nombre existe (un intento
  anterior que falló), se usa `….pre-v5.1.bak`, `.2.bak`… La ruta queda en
  `DuckDBBackend.migration_backup` (`None` si esa apertura no migró).
- **D3 — Sin respaldo no hay migración.** Si no hay espacio libre para la copia (`shutil.disk_usage`)
  o la copia falla, se lanza `StoreSchemaError` (exit 5) con el motivo, y el store queda intacto en su
  versión original. La copia parcial se borra.
- **D4 — Un aviso, en stderr, en la apertura que migra.** Dice de qué versión a cuál se migró,
  dónde quedó el respaldo y que versiones anteriores de bib2graph no abren el store migrado (para
  volver a una, se usa el respaldo con el nombre del store). Va a stderr para no romper el envelope
  `--json` de stdout, y sale una sola vez porque la apertura siguiente ya ve `"5"`.
  *Precisión (verificación pre-release 0.18):* desde el CLI el aviso va por `service.notices`
  (ADR 0076) — con `--json` sale en `warnings` del envelope (y no se repite en stderr); en modo
  humano, por stderr como `Aviso: …`. Usado como biblioteca (sin CLI), sigue yendo a stderr.

## Consecuencias

- La primera apertura de un store viejo ocupa el doble de disco mientras exista el respaldo; el
  usuario lo borra cuando ya no lo necesite. La copia es O(tamaño del archivo).
- Cada apertura de un store en disco hace una lectura previa de la versión (una conexión de solo
  lectura, barata). Si esa lectura falla (archivo bloqueado, de un DuckDB más nuevo, no-DuckDB), no
  se respalda y la apertura normal reporta el error de siempre.
- `b2g snapshot create` sigue siendo la forma recomendada de guardar el estado antes de actualizar;
  el respaldo es la red de seguridad cuando nadie lo hizo.
- Sin cambios de contrato en el envelope ni en los exit codes.
