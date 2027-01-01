# Delegar en subagentes

Los orquestadores que delegaron barridos copiaron a mano comandos de una
versión vieja (un workflow de 17 barridos usaba la sintaxis de 0.11.0 con 0.15
instalada), lanzaron todo en paralelo (429) e inventaron flags. Si vas a
delegar, usa este bloque y respeta las reglas.

## Reglas

- **No copies comandos entre versiones** ni desde investigaciones viejas. El
  subagente verifica cada flag con `b2g <verbo> --help` de la versión instalada.
- **Los comandos `b2g` van en serie.** Un solo subagente corre `b2g` a la vez
  (cupo compartido y store con un único escritor). Lo que sí se paraleliza es
  **leer y clasificar** archivos ya exportados.
- El subagente trabaja **solo dentro de la carpeta de la investigación** y
  devuelve rutas relativas.
- La decisión final de curación y el `curate apply` los hace el orquestador,
  una vez, con los criterios aprobados por el usuario.

## Bloque listo para pegar

Completa los `<…>` y pégalo como instrucción del subagente:

```
Trabajas con bib2graph (CLI `b2g`) dentro de la carpeta <ruta relativa a la investigación>.

Antes de nada:
1. Ejecuta `b2g --version`. Debe ser <versión del orquestador>. Si no coincide, DETENTE y avisa.
2. Antes de usar cualquier verbo o flag, confírmalo con `b2g <verbo> --help`.
   Si no aparece en el --help, no existe: no lo inventes.

Reglas:
- La API key de OpenAlex va en la misma línea de cada comando:
  <bash: OPENALEX_API_KEY=… b2g …  |  PowerShell: $env:OPENALEX_API_KEY='…'; b2g …>
  No la escribas en archivos.
- Nunca abras library.duckdb. Lee con `b2g read …` o con los archivos de exports/.
- No corras comandos `b2g` en paralelo ni lances otros procesos `b2g` en segundo plano.
- Todo archivo que crees va dentro de la carpeta, en <subcarpeta>.
- No inventes autores, afiliaciones, años ni citas: si un dato falta, "sin dato".
- Usa --json y devuelve el envelope (ok, data, warnings, error) de cada comando.

Tarea: <qué hacer, con la ecuación o el lote exacto>
Entregable: <archivo y formato, p. ej. lotes/decision_lote_3.csv con columnas id,decision,note>
```

## Curación en lotes con subagentes

Para corpus de cientos de candidatos:

1. Orquestador: primero `b2g curate dedup` (y `--apply` con el OK del
   usuario) para no repartir versiones duplicadas; después
   `b2g curate dump --scope candidates --out exports/curacion.csv` (ya trae
   `abstract`, `topics`, `work_type` y citas) y, con un script, pártelo en
   lotes `lotes/lote_N.csv`.
2. Escribe los criterios de inclusión/exclusión con el usuario
   (`lotes/criterios.md`) antes de repartir.
3. Cada subagente lee su lote y escribe `lotes/decision_lote_N.csv` con
   `id,decision,note` (`decision` ∈ `accepted|rejected|undecided`). No corre `b2g`.
4. Orquestador: consolida, marca los duplicados que `curate dedup` no agrupa
   (p. ej. la misma obra en ES y en EN) y revisa con el usuario los dudosos.
5. Un solo `b2g curate apply lotes/decision_final.csv --by <curador>`: aplica
   en lote y muestra el progreso por fase.

Capas extra (núcleo/contraste): columna `tags` del CSV (`nucleo | contraste`) o
`b2g curate tag --tag nucleo --ids …`; después `b2g build --tag nucleo`.
Detalle de selectores y etiquetas en `curacion.md`.
