# 0057 — Aviso de walk-up solo al subir a un ancestro del cwd

- **Estado:** Propuesta (pendiente de revisión y aprobación del mantenedor).
- **Fecha:** 2026-12-31.
- **Decidido por:** propuesta de implementación asistida por IA para el bug
  informado por el mantenedor en [#382](https://github.com/complexluise/bib2graph/issues/382).
  La solicitud del issue fija el comportamiento esperado; esta propuesta no
  implica que el mantenedor ya haya aprobado el diseño o el PR.
- **Enmienda a:** [0045](0045-cerrar-tres-grietas-agent-native.md) §(3b), sin
  alterar el texto histórico del ADR.

## Contexto

`Workspace.source` no distingue la resolución desde la propia raíz de una
resolución que encontró `workspace.json` en un ancestro: ambas deben conservar
`source="cwd"`. El aviso creado en el ADR 0045 §(3b) se emite también desde la
raíz del workspace, aunque no se subió de directorio (#382).

## Decisión propuesta

- `Workspace.resolve` normaliza el cwd inicial y registra si el directorio
  encontrado es distinto de ese cwd. `Workspace.walked_up` expone el dato
  como propiedad de solo lectura; la resolución por flag, entorno o creación
  no implica ascenso.
- `workspace_walkup_warning` conserva el texto literal del aviso, pero solo
  lo devuelve si `source="cwd"` y `walked_up` es verdadero. No consulta el
  cwd nuevamente al componer el aviso.
- `data.workspace` sigue siendo el mismo objeto `{root, source}`; no se
  alteran la precedencia, el schema del envelope ni los exit codes.

## Consecuencias y verificación

La raíz encontrada por resolución implícita conserva `source="cwd"` sin el
aviso espurio; un ancestro encontrado por walk-up sí lo conserva. Se comprueba
con rutas sintéticas, incluyendo un cwd normalizado y cambios de cwd después
de resolver, y con los envelopes de `status`, `read list` y `validate`.
La corrección es reversible y no cambia los datos del workspace. La aprobación
del ADR queda a cargo del mantenedor antes del merge.
