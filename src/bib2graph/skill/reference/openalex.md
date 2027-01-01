# OpenAlex: API key, cuotas y diagnóstico de errores

bib2graph usa OpenAlex como proveedor por defecto. Casi todas las fricciones de
red vistas en uso real salieron de dos cosas: **no tener key** y **leer mal el
error** (un 503 leído como "OpenAlex está caído", un 401 leído como "sin
internet"). Esta referencia evita las dos.

## Qué cambia con y sin key

| | Sin `OPENALEX_API_KEY` | Con key válida |
|---|---|---|
| Cuota | diaria gratuita, pequeña; se agota con un forward o un build con co-citación | mucho mayor |
| Paginación | por páginas, con tope de **10 000 resultados** por consulta (OpenAlex corta ahí) | por cursor, sin ese tope |
| Al agotarse | **429** o **401** (OpenAlex responde 401 también por cuota) | 429 si te pasas del ritmo |

- `--email` (en `seed`, `chain`, `build`) te pone en el *polite pool*: ayuda
  con el ritmo, **no** con la cuota diaria.
- `build` también usa la red: si hay semillas aceptadas, hace la pasada
  `cited_by` para la co-citación y avisa si no hay key.
- Versiones anteriores a 0.16 cortaban la siembra sin key en ~100 papers. Si
  ves corpus de ~100 en una investigación vieja, esa es la causa probable.

## Cómo pasar la key

Cada llamada del agente abre un shell nuevo: un `export` o `set` de una llamada
anterior **no** llega a la siguiente. Pásala en la **misma línea**:

```bash
# Git Bash / bash / zsh
OPENALEX_API_KEY=<key> b2g seed --equation "…"
```

```powershell
# PowerShell
$env:OPENALEX_API_KEY='<key>'; b2g seed --equation "…"
```

```bat
:: cmd.exe
set OPENALEX_API_KEY=<key> && b2g seed --equation "…"
```

Para que quede fija para el usuario (no para el agente en esta sesión), que la
agregue a su perfil de shell o, en Windows, `setx OPENALEX_API_KEY <key>` (vale
para shells **nuevos**). La key se obtiene gratis con una cuenta en openalex.org.

Verifica **sin imprimirla**:
`[ -n "$OPENALEX_API_KEY" ] && echo "con key" || echo "sin key"` (bash) o
`if ($env:OPENALEX_API_KEY) {'con key'} else {'sin key'}` (PowerShell).

Nunca escribas la key en `workspace.json`, la bitácora, scripts versionados ni
commits.

## Diagnóstico por código

Con `--json`, un error de red sale con `exit_code` 4, `error.code`
`NETWORK_ERROR` y, cuando se conoce el status HTTP, `error.subcode`:

| Síntoma | `subcode` | Qué significa | Qué hacer |
|---|---|---|---|
| 429 | `RATE_LIMITED` | cuota o ritmo agotado | **No reintentes en loop.** Configura la key; si ya la hay, espera el `Retry-After` que trae el mensaje; reduce el alcance (`--max-results`, `--budget`, `--top`). Revisa que no haya otro `b2g` corriendo en paralelo. |
| 401 sin key | `AUTH_OR_QUOTA` | cuota gratuita agotada | Configura la key o espera el reset diario. |
| 401 con key | `AUTH_OR_QUOTA` | **key inválida** (caso real: una key vieja en el entorno rompía todo) | Prueba la misma orden **sin key**: bash `OPENALEX_API_KEY= b2g …`; PowerShell `$env:OPENALEX_API_KEY=''; b2g …`. Si así funciona, la key es el problema: pídele una nueva al usuario. |
| 403 | `FORBIDDEN` | allowlist, proxy o firewall del entorno (sandbox) | No es "sin internet". Pídele al usuario que habilite `api.openalex.org`. |
| 504 o timeout | `UPSTREAM_TIMEOUT` | lentitud del servidor | bib2graph ya reintentó 3 veces con backoff. Reintenta en unos minutos o reduce el alcance. |
| 500/502/503 persistente | (sin subcode) | transitorio del upstream **o** límite encubierto de una IP sin key | **No concluyas "OpenAlex caído".** Prueba con key; haz una sola consulta de control (abajo) antes de pausar. |
| exit 4 sin status | (sin subcode) | conexión local | Revisa la red del entorno. |

Consulta de control (una sola llamada, sin tocar el corpus):

```bash
python -c "import urllib.request as u;print(u.urlopen('https://api.openalex.org/works?per-page=1',timeout=20).status)"
```

`200` → OpenAlex responde; el problema es tu consulta, tu key o tu cuota.

## Reglas para no quemar la cuota

- **Un proceso `b2g` a la vez**, también entre workspaces distintos: comparten
  la misma cuota. Si hay varias ecuaciones, siémbralas en serie.
- Antes de un forward o de un build con semillas aceptadas, `chain --preview`
  y `--budget N` (ver `forrajeo.md`).
- `seed --preview` **usa la red y gasta cuota** (2 requests por ecuación, ~20
  créditos; `--batch`, lo mismo por fila: 3 variantes ≈ 60): también puede dar
  429/401. Para razonar la query sin gastar cuota,
  `--offline` (solo traduce). `hydrate` y `read refs` (sin `--no-network`)
  también consultan OpenAlex.
- Ante un 429, no reintentes en loop: cada reintento gasta más cuota.
