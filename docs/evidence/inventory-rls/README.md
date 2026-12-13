# Evidencia — RLS en las tablas de inventario (migración 0004)

Autorización de Francisco: activar RLS en las 3 tablas de inventario de Supabase **Nexova-test** (solo ese proyecto), probándolo antes en local y verificando después que la API sigue leyendo y escribiendo.

| Archivo | Qué demuestra |
|---|---|
| `rls-local.txt` | PostgreSQL local (Docker) con los roles `anon`/`authenticated` emulados con todos los permisos: antes leen los activos; después de la migración, SELECT, DELETE y TRUNCATE dan "permission denied". La segunda ejecución también pasa (es idempotente). |
| `rls-supabase-apply.txt` | La migración aplicada dos veces en Nexova-test, más una verificación de solo lectura: RLS activo en las 3 tablas, 0 permisos para `anon`/`authenticated` y sin USAGE en las secuencias. |
| `rls-api-check.txt` | La API (rol `postgres` con `bypassrls`) contra Nexova-test tras la migración: GET de productos 200, POST de una entrada de inventario 201 (stock 1 → 2) y GET de pedidos 200. |

Datos escritos en Nexova-test: una entrada de +1 en el producto de prueba `TEL09-D82646`. No se borró nada y no se ejecutaron los tests en vivo.

Por qué la API no se rompe: se conecta con el rol `postgres`, que es dueño de las tablas y tiene `rolbypassrls`. RLS sin políticas solo cierra el acceso que la Data API de Supabase daba con la clave `anon`.
