# Informe técnico de caching (PERF-04)

Alcance: backoffice de Nexova (`uis/backoffice/`) y API FastAPI (`services/api`). Todas las cifras salen de
mediciones reproducibles; los scripts y sus salidas están en `docs/evidence/ai-eng-performance-caching/`.

> **Nota sobre el stack.** El enunciado habla de Next.js (`next/dynamic`, `React.lazy`, `useMemo`). Los frontends de
> Nexova son HTML + TypeScript con módulos ES nativos, sin React (decisión de la tarea 01, pendiente de la
> confirmación de Alex). Por eso se aplican las técnicas equivalentes de la plataforma:
> - `import()` dinámico en lugar de `React.lazy`;
> - `createMemo` (misma regla de dependencias que `useMemo`: `Object.is` por dependencia) en lugar del hook.
>
> La decisión de *qué* diferir y *qué* memoizar es la misma que con React.

## Método

1. **Middleware de timing** en `services/api/app/main.py`: una línea `[timing] METHOD path -> status | ms` por
   petición. El encabezado `Server-Timing` es opcional (`NEXOVA_SERVER_TIMING=1`) y solo para pruebas locales:
   expuesto en producción permitiría distinguir por tiempo un email registrado de uno que no existe en
   forgot-password (lo detectó el test `test_forgot_password_unknown_email_is_indistinguishable`).
2. **Volumen realista.** Con los datos reales de hoy (96 incidencias del CSV autorizado y 15 proveedores) todo
   responde en ~1 ms y no hay nada que cachear. `scripts/seed_load.py` genera datos sintéticos coherentes, todos
   marcados como `[synthetic load data]`:
   - 20.000 incidencias: categorías, orígenes, oficinas y estados variados; fechas repartidas en 18 meses;
     descripciones de longitud variable;
   - 2.000 proveedores: países, monedas, categorías y tarifas variadas.

   Solo escribe en almacenes temporales indicados de forma explícita: rechaza los de desarrollo y nunca toca
   producción ni Supabase.
3. **Medición.** `scripts/bench_endpoints.py` lanza 30 peticiones idénticas por endpoint. La tabla da la primera
   petición, la mediana y el p95 de las siguientes.
4. **Frontend.** `uis/backoffice/inventory/scripts/measure-js-requests.mjs` registra con Chrome (DevTools Protocol)
   qué JS descarga cada página.

## Decisiones en el frontend

### Lazy loading (rutas del SPA de inventario)

Antes, `app.ts` importaba estáticamente las 11 vistas. Así, la página de login descargaba también los formularios
de escritura, el historial y las páginas de cuenta, que un usuario sin sesión no puede abrir. Ahora
`lazyView(() => import('./views/x.js'))` (`src/lazy.ts`) pide el módulo en la primera navegación a la ruta y lo
reutiliza. Si la descarga falla, no se cachea el error y se reintenta.

| Ruta diferida | Módulos | Por qué está justificado |
|---|---|---|
| Entrada / Salida de activos (`/inventory/orders/inbound`, `/outbound`) | `inbound.js` (6,7 KiB) y `outbound.js` (9,4 KiB) | Flujos de escritura a los que se llega desde un botón de la página de activos. Son las vistas más pesadas del SPA, y un usuario que solo consulta stock no las abre nunca. |
| Historial (`/inventory/orders`) | `history.js` (5,5 KiB) | Vista de consulta secundaria: no es la página de aterrizaje tras el login (esa es la de activos). |
| Mi perfil / Cambiar contraseña | `profile.js` (6,6 KiB) y `change-password.js` (5,2 KiB) | Páginas de cuenta de uso esporádico, enlazadas desde la cabecera. |

Se quedan **estáticas**:
- **activos:** es la página de aterrizaje, y diferirla solo añadiría un viaje de red;
- **login, registro y recuperación de contraseña:** son la primera pantalla de quien no tiene sesión;
- **`forms.js`:** lo comparten login y registro.

| Página | JS antes | JS después |
|---|---|---|
| `/backoffice/login` | 23 archivos, **104,2 KiB** | 19 archivos, **72,2 KiB** (−31 %) |
| `/backoffice/inventory/products` (con sesión) | 23 archivos (todas las vistas) | 19 archivos, 72,2 KiB |
| `/backoffice/account/profile` | — | 20 archivos: + `profile.js` bajo demanda |
| `/backoffice/inventory/orders/outbound` | — | 21 archivos: + `outbound.js` y `memo.js` bajo demanda |

Coste aceptado: la primera visita a una vista diferida hace una petición más (~5–9 KiB, mismo origen). Las
siguientes navegaciones la reutilizan.

### `useMemo` → `createMemo` (formulario de salida)

En `outbound.ts`, `selected()` buscaba el activo elegido con `assets.find(...)`. Se llama en **cada pulsación** del
campo cantidad, en cada cambio de activo y al validar. Ahora:

```ts
const assetIndex = createMemo((list: Asset[]) => new Map(list.map(item => [String(item.id), item] as const)));
const selected = () => assetIndex(assets).get(asset.control.value);
```

- **Dependencia: `assets`.** Es un array nuevo solo cuando `loadAssets()` recarga el catálogo (al entrar y tras
  registrar una salida). El índice se reconstruye exactamente entonces, y no en cada pulsación.
- **Beneficio medido** (`memo-microbenchmark.txt`, peor caso: el último activo):

  | Activos | Búsqueda por pulsación | Construir el índice (una vez por carga) |
  |---|---|---|
  | 2.000 | 13,5 µs → ~0 | 0,4 ms |
  | 20.000 | 167 µs → ~0 | 1 ms |

  Con los 6 activos de la semilla actual la ganancia es despreciable. Se aplica porque es el único cálculo del SPA
  que se repite por interacción y crece con el catálogo. No se memoizó nada trivial: por ejemplo, el ordenado del
  historial se ejecuta una sola vez por render.
- **Tests:** `tests/performance.test.ts` comprueba que recalcula solo si cambia la identidad de una dependencia,
  igual que React.

## Decisiones en el backend

### Evaluación de todos los endpoints

**Coste** = mediana con 20.000 incidencias y 2.000 proveedores, sin caché. **Frecuencia** = cuánto lo llama la UI
(no hay telemetría de producción todavía). **Estabilidad** = cada cuánto cambian los datos.

| Endpoint | Coste | Frecuencia | Estabilidad / datos | ¿Cachear? |
|---|---|---|---|---|
| `GET /api/incidents/summary` | **~102 ms** (carga 20.000 filas para contar) | En cada apertura de la pestaña Panel del dashboard | Cambia solo al crear o cambiar el estado de una incidencia; mismo resultado para todos (endpoint sin datos de usuario) | ✅ |
| `GET /api/incidents` (+ filtros) | **~179 ms** sin filtros (3,5 MB); ~11 ms con filtros | En cada apertura de la pestaña Incidencias, cada cambio de filtro y tras cada cambio de estado | Igual que el anterior | ✅ |
| `GET /api/incidents/{id}`, `POST`, `PATCH .../status` | <5 ms (estimado: lectura por clave primaria), o escritura | Bajo | Escrituras, o lectura por clave primaria | ❌ |
| `POST /api/incidents/analyze`, `GET .../results/export` | Proporcional al CSV | Puntual | Cada subida es única; el export ya sale de un almacén en memoria por `analysis_id` | ❌ |
| `GET /suppliers` (+ filtros) | **~9 ms** (2.000 filas) | Al abrir el directorio y al filtrar | Cambia con altas y ediciones de managers | ❌ (ver abajo) |
| `GET /suppliers/{id}`, escrituras de proveedores | <2 ms (estimado: TinyDB en memoria), o escritura | Bajo | — | ❌ |
| `GET /inventory/products`, `GET /inventory/orders` | Postgres (no medible hoy) | Alto | **Stock**: debe ser exacto para no vender de más | ❌ |
| `POST /inventory/orders/*`, `POST /inventory/products` | Escritura | — | — | ❌ |
| `/auth/*`, `/users*`, `/profiles/me` | <5 ms (login ~200 ms por bcrypt, a propósito) | Por sesión | **Personales o de sesión** | ❌ |
| `GET /health` | <1 ms | Healthcheck cada 30 s | — | ❌ |

### Endpoints cacheados

Implementación: `services/api/app/cache.py`, un `TTLCache` en proceso.
- Es un diccionario protegido por un lock, con TTL obligatorio y tamaño máximo.
- `invalidate()` incrementa una *generación*: un resultado calculado mientras ocurría una escritura se sirve, pero
  no se guarda.
- Se cachean **los bytes JSON finales** (generados con el `response_model` mediante `TypeAdapter`). Así un acierto
  se salta la consulta y también la serialización de 20.000 elementos.

| | `GET /api/incidents/summary` | `GET /api/incidents` |
|---|---|---|
| Coste antes (20k filas) | 1.ª 117 ms · mediana 102 ms · p95 117 ms | 1.ª 174 ms · mediana 179 ms · p95 195 ms |
| Después | 1.ª (fallo) 120 ms · **mediana 0,3 ms** · p95 0,4 ms | 1.ª (fallo) 198 ms · **mediana 0,3 ms** · p95 0,4 ms |
| Frecuencia estimada | Cada apertura del Panel, por cada persona de soporte de Valencia y Miami | Cada apertura de la lista, cada filtro y tras cada cambio de estado |
| Clave | `"summary"` (única) | Tupla `(status, origin, branch, category)`, una entrada por combinación de filtros (máx. 256) |
| TTL | **30 s** | **30 s** |
| Invalidación | `POST /api/incidents` y `PATCH /{id}/status` vacían las dos cachés tras el `commit` | Igual |
| ¿Datos privados? | No. El endpoint no tiene autenticación ni campos por usuario, así que la clave compartida es correcta. Un test verifica que estos handlers no dependen del llamante. | Igual |

Verificación (`tests/test_caching.py`, 6 tests):
- caducidad del TTL con reloj simulado;
- invalidación al escribir por la API;
- una clave por combinación de filtros;
- un resultado calculado durante una escritura no se guarda;
- el TTL es obligatorio;
- solo existen las dos cachés de incidencias.

En la ejecución real, un `POST` seguido de `GET /summary` produjo un fallo (115 ms) que ya devolvía
`total = 20001`, y después aciertos de 0,5 ms.

## Intercambios reconocidos (frescura frente a rendimiento)

- **TTL de 30 s en el panel y en la lista de incidencias.** Toda escritura que pasa por la API invalida al momento,
  así que quien crea o mueve una incidencia ve su cambio enseguida. El TTL solo acota la desactualización de las
  escrituras que **no** pasan por la API:
  - el seed `scripts/seed_incidents.py`;
  - cambios manuales en la base de datos;
  - en el futuro, una segunda réplica de la API.

  Para un panel de seguimiento de incidencias, ver un contador con hasta 30 s de retraso en esos casos raros es
  aceptable. No se toman decisiones al segundo con él: los SLA de primera respuesta se miden en horas. A cambio,
  cada apertura del panel pasa de ~100–180 ms de CPU a <1 ms.
- **¿Por qué no un TTL más largo?** Con 5 minutos, la invalidación cubriría igual las escrituras por la API, pero el
  peor caso (escritura externa) sería un panel desfasado durante toda una reunión de seguimiento. 30 s es un valor
  que el usuario no percibe y que, aun así, absorbe las ráfagas: varias personas abriendo el panel o cambiando
  filtros en el mismo medio minuto.
- **Caché en proceso, no Redis.** Producción ejecuta **un solo worker** de uvicorn (`docker-compose.prod.yml`), en
  un VPS de 957 MB compartido con OpenClaw: un contenedor Redis más no compensa. Con varios workers, cada uno
  tendría su copia y la invalidación solo limpiaría la del proceso que atendió la escritura (los demás quedarían
  hasta 30 s desfasados). Ese es el momento de pasar a Redis.
- **Memoria.** La entrada sin filtros pesa ~3,5 MB con 20.000 incidencias. Con un máximo de 256 entradas (la
  mayoría filtradas y mucho más pequeñas) y el límite de 256 MB del contenedor, está controlado. Con el volumen
  real actual (96 filas) es despreciable.

## Qué no se cacheó y por qué

- **`GET /suppliers`.** Se midió como candidato (se llama al abrir el directorio y en cada filtro), pero cuesta
  ~9 ms incluso con 2.000 proveedores: TinyDB ya mantiene el documento en memoria. Es el caso «tarda poco y los
  datos los editan managers con frecuencia» del enunciado. Además es un endpoint autenticado: aunque los datos no
  son personales, cachearlo exigiría razonar sobre roles a cambio de ahorrar ~8 ms.
- **Stock de inventario (`/inventory/products`, `/inventory/orders`).** El stock decide si una salida se acepta.
  Un valor cacheado podría mostrar unidades que ya no existen. La API ya bloquea la sobreventa en la base de datos,
  pero la pantalla debe reflejar el dato real. La frescura gana aquí.
- **Cualquier endpoint personal o de sesión** (`/auth/me`, `/profiles/me`, `/users/{id}`). Con una clave
  compartida sería una fuga de datos. No hay ningún caso con un coste que justifique una caché por usuario.
- **El listado sin paginar.** La caché resuelve la CPU de la API, pero `GET /api/incidents` sigue enviando 3,5 MB
  con 20.000 incidencias. La solución de fondo para ese volumen es **paginar**: es un cambio de contrato y queda
  como trabajo siguiente.

## Cómo reproducir

```bash
uv run --project services/api python scripts/seed_load.py --incidents-db sqlite:////tmp/load/incidents.db --suppliers-db /tmp/load/suppliers.json
NEXOVA_SERVER_TIMING=1 SUPPLIER_DB_PATH=/tmp/load/suppliers.json INCIDENTS_DATABASE_URL=sqlite:////tmp/load/incidents.db \
  JWT_SECRET_KEY=<local> uv run --project services/api uvicorn app.main:app --app-dir services/api --port 8010
python3 scripts/bench_endpoints.py http://127.0.0.1:8010 --token <JWT de un manager>
node uis/backoffice/inventory/scripts/measure-js-requests.mjs http://127.0.0.1:5599/backoffice/login
```
