# Fusionar los 12 PRs abiertos de Nexova

- **Qué pedía el reto:** `main` seguía mostrando la plantilla porque ninguno de los 12 PRs de los hitos estaba
  fusionado. Había que integrarlos todos (respetando los apilados), con `main` arrancando y los tests en verde.
- **Qué se hizo y decisiones clave:**
  - Mapa de dependencias con `git merge-base --is-ancestor`: cadena #4 → #5 → (#8, #9 → #10 → #11 → #12) e
    independientes #1, #2, #3, #6, #7. Un ensayo en un worktree mostró que fusionar primero la cadena larga deja
    solo 4 PRs con conflictos (en orden numérico salían 10).
  - Merge commits (`gh pr merge --merge`) y `gh pr edit N --base main` para cada PR apilado.
  - Conflictos resueltos en la rama de cada PR (`Merge main into …`) para que el PR muestre la resolución.
  - Una sola API: el #6 pasa a `services/api/app/incidents/`; los contratos de error del #6 (400) y del #7
    (`{"error": …}`) se limitan a sus routers con un `APIRoute` propio, sin manejadores globales.
  - Las incidencias usan `INCIDENTS_DATABASE_URL` (SQLite por defecto) y no la `DATABASE_URL` de inventario.
  - UI: `uis/backoffice/incidents/` (gestor) e `incidents-analysis/` (dashboard CSV).
- **Conceptos clave:**
  - *PR apilado:* su base es otra rama; al fusionar la de abajo hay que cambiar la base (#5 → `main`).
  - *Ámbito de los manejadores de error:* `app.exception_handler` afecta a toda la app; `APIRouter(route_class=…)`
    solo a ese router (`app/incidents/router.py`, `app/api/routes/incidents.py`).
  - *Aislamiento de tests:* `test_auth.py` hace `app.dependency_overrides.clear()`; un override a nivel de módulo
    en otro archivo desaparece. Solución: fixture `autouse` por test (`tests/test_incidents.py`).
  - *Lockfiles en CI:* `pip install` resolvió `libpass` sin `bcrypt`; `uv sync --frozen` reproduce `uv.lock`.
  - *Fin de línea:* con `core.autocrlf=input`, `git add` convierte CRLF a LF; para conservar los bytes de un
    dataset hay que usar `git hash-object --no-filters` + `git update-index`.
- **Comandos que conviene recordar:**
  - `gh pr list --state open --json number,headRefName,baseRefName`
  - `git merge-base --is-ancestor A B && echo "A está dentro de B"`
  - `git worktree add <dir> origin/main` (ensayos sin tocar la copia de trabajo)
  - `gh pr edit N --base main` · `gh pr ready N` · `gh pr merge N --merge`
  - `git -c http.postBuffer=524288000 push` (pushes grandes por HTTPS)
- **Errores que aparecieron y cómo se resolvieron:**
  - Test AUTH-03 esperaba hashes `$2…`; el #8 introdujo bcrypt-sha256 → se aceptan ambos prefijos.
  - Tests del guard de proveedores no cargaban `NexovaSupplierUtils` → import en el test.
  - Tests de incidencias escribían en la SQLite de desarrollo → fixture por test.
  - CI del #7 en rojo (sin backend bcrypt) → instalación desde `uv.lock`.
  - El #7 era borrador → `gh pr ready 7` antes del merge.
- **Dónde aplicarlo en el futuro:** cualquier integración de ramas largas: ensayar el orden en un worktree,
  resolver en la rama del PR, limitar el comportamiento global al módulo que lo necesita y fijar dependencias en CI.
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| 0 PRs abiertos; los 12 fusionados en `main` | `gh pr list --state open` → 0; merged #1–#12 (ver `docs/evidence/main-integration/REPORT.md`) |
| `main` arranca (frontend + API) sin errores | REPORT.md: comprobaciones de arranque, clon limpio, E2E 56/56, capturas |
| Tests existentes en verde | REPORT.md: tabla de verificación (API 125, inventory 142, …) y CI en verde |
| README de la raíz actualizado | `README.md` / `README.es.md` |
| Entrada en `autopilot/PROGRESS.md` | repo de notas, tarea 00 |
