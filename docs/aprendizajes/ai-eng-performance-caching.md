# Optimización de rendimiento: caching

- **Qué pedía el reto:**
  - frontend: lazy loading de al menos dos componentes o rutas y un `useMemo` justificado;
  - backend: medir, cachear al menos dos endpoints con TTL e invalidarlos al escribir, sin compartir datos privados;
  - todo justificado en `CACHING_REPORT.md`.
- **Qué se hizo y decisiones clave:**
  - Middleware de timing en la API. El encabezado `Server-Timing` es opcional y solo local: expuesto en producción
    permitiría saber por tiempo si un email está registrado en forgot-password.
  - `scripts/seed_load.py`: 20.000 incidencias y 2.000 proveedores sintéticos, solo en almacenes temporales.
  - `scripts/bench_endpoints.py`: el panel de incidencias pasó de ~102 ms a 0,3 ms y el listado de ~179 ms a 0,3 ms.
  - `app/cache.py`: TTL de 30 s, se cachean los bytes JSON y las escrituras invalidan.
  - Proveedores no se cachean (9 ms); el stock tampoco (debe ser exacto).
  - SPA de inventario:
    - `lazyView(() => import(...))` para los formularios de entrada/salida, el historial y las páginas de cuenta; el
      login pasa de 104 a 72 KiB de JS;
    - `createMemo` (semántica de `useMemo`) para el índice de activos del formulario de salida.
  - Los frontends no son React; se usaron los equivalentes nativos (misma excepción de Next.js que en la tarea 01,
    pendiente de Alex).
- **Conceptos clave:**
  - *Coste × frecuencia × estabilidad:* solo se cachea lo que cumple los tres.
  - *TTL frente a invalidación:* la invalidación da frescura para las escrituras por la API; el TTL acota lo demás.
  - *Generación en la invalidación:* evita guardar un resultado calculado mientras ocurría una escritura.
  - *Caché en proceso frente a Redis:* con un solo worker basta; con varios, la invalidación no se propaga.
  - *Memoización:* reglas de dependencias por identidad (`Object.is`).
- **Comandos que conviene recordar:**
  - `python3 scripts/bench_endpoints.py http://127.0.0.1:8010 --token ...`
  - `node uis/backoffice/inventory/scripts/measure-js-requests.mjs <url>`
  - `uv run pytest -q tests/test_caching.py`
- **Errores que aparecieron y cómo se resolvieron:**
  - Un test de seguridad falló porque `Server-Timing` hacía distinguible un email conocido de uno desconocido →
    encabezado opcional y desactivado por defecto.
  - Las cachés son globales al proceso → fixture autouse en `conftest.py` que las vacía en cada test.
  - El logger `api.timing` no salía con uvicorn → handler propio.
  - Los datos reales (96 filas) no muestran nada que optimizar → seed sintético de volumen.
- **Dónde aplicarlo en el futuro:** medir antes de cachear; cachear bytes ya serializados; nunca claves compartidas
  para datos de usuario; con varios workers, Redis; y paginar los listados grandes en vez de cachear 3,5 MB.
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| ≥2 componentes/rutas con lazy loading y justificación | 5 rutas en `app.ts` (`lazyView` + `import()`); justificación en CACHING_REPORT; `frontend-js-requests.txt` (login −31 %) |
| ≥1 `useMemo` no trivial con dependencias correctas | `createMemo` en `outbound.ts` (dependencia `assets`); `tests/performance.test.ts`; `memo-microbenchmark.txt` |
| ≥2 endpoints cacheados con TTL | `GET /api/incidents/summary` y `GET /api/incidents`, 30 s; `backend-timings.txt` |
| Invalidación al cambiar los datos | `POST` y `PATCH status` invalidan; `test_summary_is_served_from_cache_until_a_write_invalidates_it`, `test_list_cache_is_keyed_by_filters_and_cleared_on_writes` |
| Ningún dato privado en clave compartida | Solo se cachean endpoints sin auth ni datos de usuario; `test_only_shared_unauthenticated_reads_are_cached` |
| `CACHING_REPORT.md` con todas las secciones | Frontend, backend (tabla de los endpoints), intercambios, qué no se cacheó |
| Decisiones específicas y justificadas | Cifras medidas antes/después, volumen 96 → 20.000 filas, frecuencias según `incidents/app.js` |
| Intercambio frescura/rendimiento explícito | Sección «Intercambios reconocidos» (30 s frente a 5 min, en proceso frente a Redis) |
