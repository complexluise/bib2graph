# Delegar en subagentes

Los orquestadores que delegaron barridos copiaron a mano comandos de una
versión vieja (un workflow de 17 barridos usaba la sintaxis de 0.11.0 con 0.15
instalada), lanzaron todo en paralelo (429) e inventaron flags. Si vas a
delegar, usá este bloque y respetá las reglas.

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

Completá los `<…>` y pegalo como instrucción del subagente:

```
Trabajás con bib2graph (CLI `b2g`) dentro de la carpeta <ruta relativa a la investigación>.

Antes de nada:
1. Corré `b2g --version`. Debe ser <versión del orquestador>. Si no coincide, PARÁ y avisá.
2. Antes de usar cualquier verbo o flag, confirmalo con `b2g <verbo> --help`.
   Si no aparece en el --help, no existe: no lo inventes.

Reglas:
- La API key de OpenAlex va en la misma línea de cada comando:
  <bash: OPENALEX_API_KEY=… b2g …  |  PowerShell: $env:OPENALEX_API_KEY='…'; b2g …>
  No la escribas en archivos.
- Nunca abras library.duckdb. Leé con `b2g read …` o con los archivos de exports/.
- No corras comandos `b2g` en paralelo ni lances otros procesos `b2g` en segundo plano.
- Todo archivo que crees va dentro de la carpeta, en <subcarpeta>.
- No inventes autores, afiliaciones, años ni citas: si un dato falta, "sin dato".
- Usá --json y devolvé el envelope (ok, data, warnings, error) de cada comando.

Tarea: <qué hacer, con la ecuación o el lote exacto>
Entregable: <archivo y formato, p. ej. lotes/decision_lote_3.csv con columnas id,decision,note>
```

## Curación en lotes con subagentes

Para corpus de cientos de candidatos:

1. Orquestador: primero `b2g curate dedup` (y `--apply` con el OK del
   usuario) para no repartir versiones duplicadas; después
   `b2g curate dump --scope candidates --out exports/curacion.csv` (ya trae
   `abstract`, `topics`, `work_type` y citas) y, con un script, partilo en
   lotes `lotes/lote_N.csv`.
2. Escribí los criterios de inclusión/exclusión con el usuario
   (`lotes/criterios.md`) antes de repartir.
3. Cada subagente lee su lote y escribe `lotes/decision_lote_N.csv` con
   `id,decision,note` (`decision` ∈ `accepted|rejected|undecided`). No corre `b2g`.
4. Orquestador: consolidá, marcá los duplicados que `curate dedup` no agrupa
   (p. ej. la misma obra en ES y en EN) y revisá con el usuario los dudosos.
5. Un solo `b2g curate apply lotes/decision_final.csv --by <curador>`: aplica
   en lote y muestra el progreso por fase.

Capas extra (núcleo/contraste): columna `tags` del CSV (`nucleo | contraste`) o
`b2g curate tag --tag nucleo --ids …`; después `b2g build --tag nucleo`.
Detalle de selectores y etiquetas en `curacion.md`.
