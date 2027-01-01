# Notas para Windows (Git Bash, PowerShell, cmd)

La mayoría de los usuarios reales trabajó en Windows 11 con Git Bash y
PowerShell. Estas son las trampas que aparecieron.

## UTF-8

La consola de Windows usa cp1252 por defecto y rompe acentos en la salida de
scripts propios ("FALL�", abstracts con comillas tipográficas).

- Antes de correr Python: bash `PYTHONIOENCODING=utf-8 python scripts/x.py`;
  PowerShell `$env:PYTHONIOENCODING='utf-8'; python scripts/x.py`.
- Dentro de tus scripts: `sys.stdout.reconfigure(encoding="utf-8")` y
  `open(..., encoding="utf-8")` al leer y escribir.
- Para procesar salida de b2g, preferí `--json` y parsealo como UTF-8.

## Redirecciones y archivos basura

- En **Git Bash** el descarte es `/dev/null`. **Nunca** `> nul`: en Git Bash
  crea un archivo llamado `nul` que Windows después no deja borrar fácil.
- En **PowerShell** es `$null` (`… 2>$null`, `… | Out-Null`).
- Verificá el directorio actual antes de `b2g init` para no dejar workspaces
  vacíos en lugares equivocados.

## Rutas

- Citá siempre las rutas con espacios o acentos (`"…/Investigación/mi tema"`).
- En Git Bash usá barras `/`; en PowerShell valen ambas.
- Preferí rutas **relativas** a la carpeta de la investigación en scripts,
  logs y la bitácora: las absolutas se rompen al mover o compartir la carpeta.
- Si trabajás desde otra carpeta, apuntá con la opción global:
  `b2g --workspace "<ruta a la investigación>" status`.

## Variables de entorno

Cada llamada del agente es un shell nuevo: una variable definida en una llamada
anterior no existe en la siguiente. Definila en la **misma línea**:

| Shell | Forma |
|---|---|
| Git Bash | `OPENALEX_API_KEY=<key> b2g seed …` |
| PowerShell | `$env:OPENALEX_API_KEY='<key>'; b2g seed …` |
| cmd | `set OPENALEX_API_KEY=<key> && b2g seed …` |

Persistente para el usuario: `setx OPENALEX_API_KEY <key>` (aplica a shells nuevos).

## Comillas en ecuaciones

- Git Bash: envolvé la ecuación en comillas simples y usá dobles adentro:
  `b2g seed --equation '"minimum wage" AND informality'`.
- PowerShell: igual, comillas simples afuera y dobles adentro. Si la ecuación
  lleva una comilla simple (apóstrofo), duplicala: `'"workers'' rights"'`.
- cmd: escapá las dobles internas con `\"` o, mejor, guardá la ecuación en un
  YAML y usá `b2g seed --spec ecuaciones/e1.yaml`.

## Archivo bloqueado

"Device or resource busy" o "el archivo está en uso" al borrar o mover un
workspace: hay un proceso `b2g` (o un script) con el store abierto. Esperá a
que termine o cerralo; no borres a la fuerza mientras corre.
