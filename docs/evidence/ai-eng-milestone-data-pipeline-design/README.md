# Evidencia — Diseño del pipeline de desempeño de negocio (Hito 6, parte 1)

| Archivo | Qué demuestra |
|---|---|
| `pipeline-state.txt` | Estado real de Supabase Nexova-test (transacción de **solo lectura**, 2026-12-13): eventos fuente por oficina, programa y moneda; productos con `programme_id`; el esquema `reporting` aún no existe. Lo cita §1.2 del diseño. |
| `sb_pipeline_state.py` | El script que produjo esa salida. Comprueba que el destino es Nexova-test sin imprimir la URL, y hace `SET TRANSACTION READ ONLY` + rollback. |
| `checker-output.txt` | `data/pipelines/check_pipeline_design.py` → ALL CHECKS PASSED. Comprueba secciones, DDL exacto del BRIEFING, eventos y campos contra `event-schemas.json`, endpoints, flow y tasks de Prefect, log de ejecución y que la ruta técnica no se tocó. |
| `checker-mutation.txt` | Prueba de mutación: con otro nombre de tabla, sin la task de carga o sin el endpoint de disparo, el checker falla (exit 1). |
