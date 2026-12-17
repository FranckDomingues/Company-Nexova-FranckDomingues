# Progress — Nexova AI Engineering Milestone

## Estado actualizado al 2026-10-26
- Empresa elegida: Nexova Solutions, escenario Valencia (España) + Miami (Florida), según briefing del syllabus y corrección del profesor.
- Repositorio de estudiante: `FranckDomingues/Company-Nexova-FranckDomingues`.
- Rama de entrega: `feature/agent-memory-bank` (no fusionar a `main` antes de la revisión).
- Fuente de briefing verificada: `4GeeksAcademy/ai-engineering-syllabus/content/contexts/00-general-contexts/nexova-BRIEFING.es.md`.
- Este hito prepara contexto y reglas de ingeniería con IA; ninguna aplicación/RAG/ticketing nueva forma parte de la entrega.

## Checklist de aceptación
- [x] Sustituir `BRIEFING.md` por el briefing oficial del syllabus (Valencia + Miami) y alinear todos los documentos de este hito.
- [x] `projectbrief.md` y `techContext.md` con negocio y técnica.
- [x] `AGENTS.md` con lecturas iniciales, >=4 pasos previos a commit y rutas protegidas.
- [x] Regla en `.agents/rules/` con scope explícito.
- [x] Skill en `.agents/skills/` con objetivo, entradas, salidas y aceptación verificable.
- [x] Verificar árbol remoto, existencia y consistencia documental mediante GitHub API y los cinco criterios de la skill (revisión documental). Git CLI local ejecutado en Codespaces: git diff --check origin/main...HEAD PASS; siete archivos verificados; worktree limpio. Pruebas de aplicaciones: NO APLICAN a este hito documental.
- [x] Verificar diff remoto de la rama contra main: siete archivos añadidos, cero archivos de aplicación modificados (GitHub compare). PR #1 creada y abierta hacia main.
- [ ] Profesor: nueva revisión pendiente tras rechazo por geografía incorrecta (sin merge adelantado).

## Próximas decisiones
- La evaluación del profesor resolvió la discrepancia: la versión del syllabus (Valencia + Miami) es obligatoria en este hito. Tras publicar la corrección, solicitar reevaluación de la PR #1.
- Después de aprobarse este hito, definir un solo incremento del asistente de soporte; no iniciar implementación aquí.

## Mantenimiento del banco de memoria
Actualizar este archivo al final de cada entrega relevante con hechos verificados, pruebas ejecutadas, pendientes y decisiones; jamás registrar resultados no comprobados.

## Historial de corrección
- 2026-10-26: el profesor rechazó la entrega por usar una versión geográfica distinta y exigió el archivo oficial `nexova-BRIEFING.es.md` del syllabus (Valencia/Miami). Se ajustaron los siete entregables documentales del hito; no se altera el contexto histórico ni el código de aplicación.
- QA de la corrección: pendiente de verificación completa del diff y sincronización Git local; no reutilizar el PASS previo como prueba de estos cambios.

## Entregas posteriores (ruta de AI Engineering)
- 2026-12-12 · `feat/ai-eng-telemetry-capture` (task 08). **Hechos verificados:**
  - stub `POST /telemetry/events`, `TelemetryService` e instrumentación del backoffice;
  - API: `cost_variance`, `threshold_crossed` y 405 `direct_stock_edit_rejected`;
  - migración `infra/migrations/0002_inventory_telemetry_fields.sql` aplicada solo en PostgreSQL local (**no** en Supabase);
  - seed `scripts/seed_telemetry_briefing.py`.

  Validación: API 161 tests OK (live excluidos), frontend 188 tests OK; E2E local con lote de 13 eventos → 200.

  **Pendiente:** aplicar la migración 0002 en Supabase antes de desplegar (necesita a Francisco). Fase 3: persistencia real (task 09).
- 2026-12-13 · `feat/ai-eng-telemetry-storage` (task 09). **Hechos verificados:**
  - endpoint real `POST /telemetry/events`: validación por evento, un bulk insert y `{received, stored, rejected}`;
  - tabla `telemetry_events` (migración 0003) y migración 0002 aplicadas en Supabase **Nexova-test** con autorización de Francisco; nada borrado;
  - 20 eventos reales guardados.

  Frontend y `TelemetryEvent` sin cambios.

  **Pendiente:** producción del VPS sin `DATABASE_URL`, a la espera de Francisco. **Riesgo observado y no tocado:** las tablas de inventario en Supabase tienen RLS desactivado.
- 2026-12-13 · `feat/ai-eng-telemetry-report` (task 10).
  - **Hechos verificados:** `services/telemetry/analysis.py` (4 métricas técnicas Pandas) y `GET /telemetry/report` (7 días por defecto, caché de 60 s, rol manager/admin), probados contra Supabase Nexova-test.
  - Pandas añadido como dependencia de la API con aprobación de Francisco; se importa solo en el primer reporte.
- 2026-12-13 · `feat/inventory-rls`. **Hechos verificados:**
  - migración `infra/migrations/0004_inventory_rls.sql`: activa RLS en `inventory_assets`, `inventory_asset_entries` e `inventory_asset_exits` y retira los permisos de `anon`/`authenticated`;
  - probada en local y aplicada en Supabase **Nexova-test** con autorización de Francisco;
  - la API sigue leyendo y escribiendo el inventario (evidencia en `docs/evidence/inventory-rls/`).

  Así queda resuelto el riesgo de RLS desactivado que se anotó en la task 09.
- 2026-12-13 · `feat/ai-eng-milestone-data-pipeline-design` (task 11, hito 6 parte 1). **Hechos verificados:**
  - `data/pipelines/PIPELINE_DESIGN.md`: Reporte Semanal de Desempeño por Oficina y Programa → `reporting.weekly_office_program_performance` + `reporting.pipeline_runs`; Prefect; 3 endpoints `services/reporting/`;
  - checker `data/pipelines/check_pipeline_design.py`: ALL CHECKS PASSED, con prueba de mutación.

  Solo diseño: no hay código de orquestación, ni esquema `reporting` creado, ni cambios en la ruta técnica.

  **Pendiente (partes 2–3):** migración `0005_reporting_schema.sql`, flow de Prefect y módulo `services/reporting/`. **Dato de negocio abierto:** 15 de 16 productos sin `programme_id` (lo decide Elena).
- 2026-12-13 · `feat/ai-eng-milestone-data-pipeline-build` (task 12, hito 6 parte 2). **Hechos verificados en PostgreSQL local:**
  - `data/pipelines/pipeline.py` (Prefect 3), `data/process/weekly_office_program_performance.py`, `infra/migrations/0005_reporting_schema.sql` y `services/reporting/` con 3 endpoints;
  - KPIs idénticos a la verdad de dominio, dos corridas con la misma huella y rollback tras un fallo en la carga;
  - API 226 tests OK y PG local 4/4.

  **Decisiones de Francisco aplicadas (2026-12-13):** Prefect en un entorno aparte (`data/pipelines/requirements.txt`, `PIPELINE_PYTHON`); la imagen, el lockfile y el compose de la API quedan sin cambios (las rutas de reporting solo se registran si existe `services/reporting/`). `0005` aplicada **solo en Supabase Nexova-test** (idempotente, RLS, sin acceso anon/authenticated).
  **Verificado en Nexova-test:** 2 corridas reales con la misma huella (1 fila: valencia/liderazgo-basico/2026-12-07, 62,50 EUR = dominio), conciliación `gap` explicada (entrada de la verificación de RLS sin evento), API local → 202/409/completed, KPIs 200, 422, 401. API 233 tests OK, PG local 4/4.
  **Planificado, no hecho:** desplegar el pipeline y las rutas de reporting en el VPS (decisión aparte).
- 2026-12-13 · `feat/ai-eng-milestone-data-pipeline-enhancement` (task 13, hito 6 parte 3). **Hechos verificados:**
  - el flow principal coordina 3 subflows de etapa + 1 opcional;
  - una task por KPI del BRIEFING;
  - misma huella md5 del destino antes y después del refactor;
  - `tests/pipelines/` 12 tests (10 en `test_pipeline.py`), aislados y con mutaciones detectadas;
  - dashboard `/backoffice/inventory/reporting` probado en Chrome con PostgreSQL local y con Nexova-test (solo lectura);
  - API 233 OK y backoffice 197 OK.

  **Planificado, no hecho:** las rutas de reporting en producción (la imagen de la API y nginx no las incluyen) y la alerta de silencio del lunes (tarea de procesos en segundo plano).
- 2026-12-13 · `feat/ai-eng-sales-forecasting-timeseries` (task 18). **Hechos verificados en local:**
  - `data/raw/nexova_sales.csv` (CSV oficial del curso, sha256 registrada), `data/process/sales_forecasting.py` y `scripts/train_sales_forecast.py`;
  - Random Forest sobre `ingresos / lag_12`, entrenado con 2016–2023 y probado con 2024–2025: RMSE 3,88 % del mes medio, Gini 0,83, K² 1,94 (p 0,38), PSI del factor estacional 0,02;
  - `tests/pipelines/test_sales_forecasting.py` (12) con 6 mutaciones detectadas;
  - entorno aparte `scripts/requirements-forecast.txt`, sin cambios en la API.

  **Supuesto documentado:** «K2 Score» = K² de D'Agostino-Pearson, con R² reportado también. **No hecho:** PSI por línea de negocio, porque el CSV solo trae `consolidated`.
- 2026-12-13 · `feat/ai-eng-evaluating-regression-model` (task 19). **Hechos verificados en local** (solo años de entrenamiento):
  - validación cruzada temporal de 5 folds (años 2019–2023), sin barajar ni fuga, comprobada en cada fold;
  - RMSE de validación 6,59 ± 0,80 % del mes medio, frente a 2,09 % en entrenamiento;
  - curva de aprendizaje en `data/eval/learning_curve.png` y reporte en `data/eval/evaluation_report.md`.

  **Diagnóstico:** overfitting. **Acción recomendada, no aplicada:** `min_samples_leaf` de 2 a 16 (5,45 ± 0,33 % en la validación cruzada). **Hallazgo:** sesgo anual ligado al crecimiento alterno del BRIEFING; la feature `prior_year_growth` queda como siguiente paso.
- 2026-12-13 · `feat/ai-eng-cronjobs` (task 14). **Hechos verificados en PostgreSQL local:**
  - `0006_job_runs.sql` (estado = lock con un índice único parcial);
  - `services/job_runner/`;
  - `scripts/nightly_export.py`;
  - escenarios reales: éxito, duplicado, carrera de 2 instancias, lock, fallo del pipeline, SIGTERM, zombi y la línea de cron con `env -i`;
  - fix: SIGTERM reenviado al pipeline, que ahora marca su corrida `failed`;
  - API 245 OK.

  **Hecho tras las decisiones de Francisco (2026-12-13/14):**
  - `0006` aplicada solo en Supabase Nexova-test (dos veces, idempotente);
  - modo `--no-prefect` del pipeline (`data/pipelines/no_prefect.py`, `requirements-cron.txt`, 7 tests);
  - crontab de root en el VPS (`15 2 * * *` UTC) con `/opt/nexova/repo` (solo los archivos del job) y `.venv-cron`;
  - ejecución de prueba con la línea del cron: `completed` en 5,5 s, RSS máximo 162 MB (job + pipeline), disponible mínimo 139 MB; el duplicado se salta.

  **Riesgo:** el VPS va justo de memoria (957 MB, swap de 1,3 GB ya en uso antes del job).
- 2026-12-14 · CI · `.github/workflows/pipelines-tests.yml` (PR #29): `tests/pipelines/` en los entornos pipeline y forecast.
- 2026-12-14 · `feat/ai-eng-message-queue` (task 15). **Hechos verificados en local con `docker compose`:**
  - `POST /api/incidents/analyze` encola `{"upload_id"}` y responde 202 (127–153 ms con 37 MB, frente a 850 ms síncrono); `GET /tasks/{task_id}`;
  - Celery (`celery[redis]` en la API, autorizado), worker aparte como `nobody`, Redis `noeviction` y Flower `:5555`, solo en `docker-compose.yml` de desarrollo;
  - reintentos `5·2^n` s con `max_retries=3`; DLQ `task_dead_letters` (`0007`, solo en el PostgreSQL local);
  - el dashboard del backoffice sigue la tarea y el proxy reenvía `/tasks`;
  - 12 tests (6/6 mutaciones), API completa en verde, dashboard 8/8.

  **Supuesto/decisión:** sin `REDIS_URL` la API sigue síncrona (CI y VPS no cambian). **No hecho:** cola en producción (fuera del alcance por decisión de Francisco).
- 2026-12-14 · `feat/ai-eng-milestone-rag-knowledge-base` (task 20, Hito 7). **Hechos verificados en local:**
  - corpus de 4 documentos en `docs/company-knowledge-base/`, copiados literalmente del syllabus;
  - `data/process/rag.py` (chunking por párrafo semántico, 14 chunks, IDs uuid5 idempotentes) y `data/pipelines/rag.py` (`retrieve` con `min_score` 0.30, `generate_answer`, `query`);
  - `POST /knowledge/query` y la vista del backoffice `/backoffice/inventory/knowledge`;
  - Recall@3 del 93% (13/14);
  - 14 + 6 + 6 tests;
  - diseño en `docs/rag/rag-design.md`.

  **Decisiones autorizadas por Francisco:** `qdrant-client` y `openai` como dependencias de la API; Qdrant solo en el `docker-compose.yml` de desarrollo, nunca en el VPS.

  **Supuesto:** el backoffice no tiene modo oscuro, así que ese criterio no aplica. **No hecho:** Qdrant o el RAG en producción.
- 2026-12-14 · `feat/ai-eng-langgraph-agent-base` (task 21, LangGraph Parte 1). **Hechos verificados en local:**
  - `services/agent/`: estado mínimo, 4 nodos, aristas condicionales, compilación con comprobaciones estructurales, `MemorySaver` y traza JSONL propia;
  - `POST /agent/query` y `GET /agent/traces/{id}` (manager/admin);
  - 22 evals sobre trazas grabadas (`data/eval/agent/`), 17 tests del grafo y 8 de API;
  - los tests RAG siguen en verde.

  **Decisión de Francisco:** `langgraph` en `services/api/pyproject.toml` + `uv.lock` (opción a), solo en local, nunca en el VPS. **No hecho:** el agente en producción (la imagen no copia `services/agent/`).
- 2026-12-14 · `feat/ai-eng-langgraph-agent-tools` (task 22, LangGraph Parte 2). **Hechos verificados en local:**
  - tool `incident_lookup`: contrato tipado, solo `GET /api/incidents[/{id}]` por HTTP, timeout de 4 s, fallback `unavailable`/`not_found`;
  - planner determinista (tool, RAG o ambos, por cláusulas de la pregunta);
  - nodo `respond`; la traza marca `source` por nodo y `sources` por corrida;
  - 49 evals sobre 13 trazas grabadas (incluidos el gestor caído y el lento), 27 tests de tool/planner/enrutado y 3 de contrato contra los enums de la API.

  **Supuesto:** el gestor de incidencias no tiene autenticación (`INCIDENTS_API_TOKEN` opcional). **No hecho:** la tool de inventario (extra opcional; exigiría pasar el JWT del usuario por el grafo).
- 2026-12-14 · task 23 (MCP Server) **BLOQUEADA**: esperando 4 decisiones de Francisco (lockfiles, proveedor OAuth, URL pública de Codespaces, datos de inventario en Codespaces).
- 2026-12-14 · `feat/ai-eng-milestone-agentic-engineering` (task 24, Hito 8 parte 1: memoria). **Hechos verificados en local:**
  - `services/agent/memory/`: política del briefing en código, store SQLite (memorias, una propuesta pendiente por conversación, auditoría *append-only*), respuesta + `propuesta_memoria` en una sola llamada estructurada, clasificador de la respuesta del usuario;
  - nodos `resolve_pending`, `recall_memory` y `propose_memory`; `conversation_id` en `POST /agent/query`; `GET /agent/memory` y `/agent/memory/audit` (manager/admin);
  - 48 tests de memoria y 6 de API; 8/8 mutantes detectados;
  - en vivo: los 3 + 3 ejemplos del briefing, ciclo aprobado y ciclo rechazado, sustitución aprobada, ambiguo descartado, prueba de envenenamiento;
  - diseño en `docs/agent/memory-design.md`.

  **Decisiones (de diseño, en el doc):**
  - memoria semántica en SQLite, separada del RAG;
  - unificada, con la línea de negocio como etiqueta;
  - términos comerciales prohibidos además de lo que prohíbe el briefing;
  - la similitud no decide sola una sustitución: la calibración en vivo mostró que reformulación, corrección y alcance más estrecho se solapan.

  **Supuesto:** construida sobre el agente de la task 22, porque la 23 (MCP) está bloqueada. **No hecho:** integración con el cliente MCP; memoria en producción (solo local).

## 2026-12-14 · Tarea 23 · BLOQUEADA (8/9)

Se revisó la rama `feat/ai-eng-mcp-company-tools` a partir de `01d9db5`, sobre el merge de memoria
`2582981` (#34). [Matriz y evidencia](../docs/evidence/ai-eng-mcp-company-tools/README.md).
El cliente MCP completó 23/23 en local y 23/23 contra Docker. Se verificaron los rechazos OAuth,
el ciclo del ticket, el inventario de solo lectura y la ruta conjunta de MCP, RAG y memoria aprobada.
Las suites seleccionadas cubrieron 524 casos distintos tras repetir las omisiones en sus entornos.
Falta comprobar las cinco herramientas en MCP Playground mediante la URL pública de Codespaces.
GitHub CLI requiere consentimiento para el permiso `codespace` y hay que confirmar la cuota gratuita.
Mantener la PR pendiente hasta aportar la prueba y obtener la aprobación correspondiente.

## 2026-12-15 · Tarea 23 · 9/9 criterios técnicos, pendiente de aprobación

[Playground](../docs/evidence/ai-eng-mcp-company-tools/README.md) ejecutó las cinco herramientas sobre
la URL pública de Codespaces. Se usó el cliente oficial autoalojado por indisponibilidad del sitio (402).
El formulario de inventario envía un objeto vacío incluso al leer. Se corrigió esa incompatibilidad y se
repitieron las 36 pruebas MCP y las 23 comprobaciones HTTPS con éxito. Ambos puertos volvieron a privados
y no quedan Codespaces. Falta revisión humana de la PR #35. La repetibilidad del modelo local de la 24
sigue limitada según las trazas. No se inició la tarea 25.

## 2026-12-16 · Tarea 25 · iniciada, integración pendiente de alcance

Francisco autorizó iniciar el harness. Rama `feat/ai-eng-agent-harness` desde `0fd4b95` (MCP #35, abierta, con memoria #34). Enunciado y briefing específico contrastados con GitHub.

Hechos: primitivas de seguridad, validación de salida, serialización de contenido externo y resumen JSONL en `services/agent/harness.py`; 26 pruebas deterministas aprobadas, 0 fallos, 0 omitidas. Aún no conectadas al agente. [Auditoría y matriz](../docs/evidence/ai-eng-agent-harness/README.md).

Pendiente de decisión: el briefing pide soporte externo por cliente, pero el agente y corpus actuales son comerciales, sin pertenencia de tickets o memorias a empresas. Se propuso adaptar el mismo agente a soporte, denegar datos sin pertenencia verificable y usar fixtures sintéticos para validar en local. No inventar documentos oficiales ni declarar aislamiento real. La decisión sigue pendiente. Sin cambios de comportamiento, despliegues ni merge.

## 2026-12-17 · Tarea 25 · harness adaptado y validado localmente

Francisco resolvió la decisión: adaptar el mismo agente a soporte. Se mantiene LangGraph, MCP y memoria, con prompt de soporte, permisos por cuenta configurados en servidor y SQLite/trazas separados. Sin permisos verificables se deniega el acceso. No se asignó el corpus comercial a soporte ni se inventaron procedimientos oficiales.

Verificado: 9/9 criterios en el alcance sintético local acordado; 76 pruebas nuevas del harness. Suites completas: API 291 + 9 subtests, pipelines 263, MCP 36 y forecast 16 aprobadas, 0 fallos. Diez omisiones iniciales, una cubierta por forecast; permanecen nueve tests PostgreSQL omitidos. Demo con transporte MCP HTTP real, modelo simulado y fixtures: 11/11 casos. [Matriz, registros y límites](../docs/evidence/ai-eng-agent-harness/README.md).

Entrega mediante PR abierta contra main, incluyendo la dependencia de MCP #35. Corrección académica antes de merge. Sin despliegue ni envío a 4Geeks. No se recertifica la repetibilidad del modelo local de la 24. Graphify es herramienta de análisis separada y no condición de aceptación del hito.
