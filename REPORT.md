# Informe de resultados — Frontend Performance Audit

## Resumen

Se retiró la compilación/ejecución de Tailwind en el navegador y se reemplazó por CSS minificado y purgado, generado para cada frontend y servido desde el mismo origen. La corrección aborda el costo real de una descarga y ejecución JavaScript externa bloqueante. Los cambios son dirigidos: no hubo migración de framework ni reescritura.

## Comparativa antes/después

Puntuaciones Lighthouse /100 en orden Performance, Accessibility, Best Practices, SEO. Cada evidencia es el informe HTML completo correspondiente en `audit/`.

| Vista | Perfil | Antes → después | FCP | LCP | Evidencia antes → después |
|---|---|---|---:|---:|---|
| Website home | Desktop | 95/100/96/100 → 100/100/96/100 | 2.4 s → 0.9 s | 2.4 s → 0.9 s | `audit/before/website-home-desktop.html` → `audit/after/website-home-desktop.html` |
| Website home | Mobile | 96/100/96/100 → 100/100/96/100 | 2.3 s → 0.9 s | 2.3 s → 0.9 s | `audit/before/website-home-mobile.html` → `audit/after/website-home-mobile.html` |
| Website application | Desktop | 95/100/96/100 → 100/100/96/100 | 2.3 s → 0.9 s | 2.3 s → 0.9 s | `audit/before/website-application-desktop.html` → `audit/after/website-application-desktop.html` |
| Backoffice suppliers (medición raíz redirige a login sin sesión) | Desktop | 88/100/96/90 → 96/100/96/90 | 2.2 s → 1.7 s | 3.6 s → 2.6 s | `audit/before/backoffice-suppliers-desktop.html` → `audit/after/backoffice-suppliers-desktop.html` |
| Backoffice suppliers (medición raíz redirige a login sin sesión) | Mobile | 89/100/96/90 → 96/100/96/90 | 2.2 s → 1.7 s | 3.5 s → 2.6 s | `audit/before/backoffice-suppliers-mobile.html` → `audit/after/backoffice-suppliers-mobile.html` |
| Backoffice login | Desktop | 93/100/96/90 → 99/100/96/90 | 2.2 s → 0.9 s | 2.9 s → 2.0 s | `audit/before/backoffice-login-desktop.html` → `audit/after/backoffice-login-desktop.html` |
| Backoffice login | Mobile | 92/100/96/90 → 99/100/96/90 | 2.1 s → 0.9 s | 3.0 s → 2.0 s | `audit/before/backoffice-login-mobile.html` → `audit/after/backoffice-login-mobile.html` |
| Backoffice análisis CSV | Desktop | 100/95/96/50 → 100/95/96/50 | 0.8 s → 0.8 s | 0.8 s → 0.8 s | `audit/before/backoffice-incidents-analysis-desktop.html` → `audit/after/backoffice-incidents-analysis-desktop.html` |
| Backoffice análisis CSV | Mobile | 100/95/96/50 → 100/95/96/50 | 0.8 s → 0.8 s | 0.8 s → 0.8 s | `audit/before/backoffice-incidents-analysis-mobile.html` → `audit/after/backoffice-incidents-analysis-mobile.html` |

En todas las mediciones antes y después: TBT 0 ms, CLS 0. La medición del backoffice raíz en una sesión sin autenticar devuelve login mediante una redirección intencionada; no se facilitó credencial ni se accedió a API/datos. Por ello no se afirma haber medido una tabla poblada de proveedores.

## Correcciones aplicadas

1. Generar dos bundles CSS minificados y purgados con Tailwind 3.4.17: `uis/website/assets/tailwind.min.css` y `uis/backoffice/assets/tailwind.min.css`.
2. Reemplazar las referencias a `https://cdn.tailwindcss.com` por hojas de estilo autohospedadas en páginas públicas, shell de proveedores y shell de inventario.
3. Mantener CSS y utilidades de ambas aplicaciones; se verificaron selectores de estado dinámicos del directorio (p. ej., `bg-emerald-100`, `bg-slate-200`, `text-rose-700`) en el bundle de backoffice.

## Impacto observado

La mayor mejora provino de eliminar el script CDN render-blocking y la generación de estilos en cliente: home y formulario público llegaron a Performance 100 y el FCP/LCP cayó de ~2.3–2.4 s a 0.9 s. Backoffice login subió 6–7 puntos en Performance; la raíz del directorio subió 7–8 puntos, aunque sigue siendo un flujo con redirect a login. Las vistas de análisis CSV ya eran rápidas y no se alteraron. No se cambiaron indicadores no sustentados (SEO/Best Practices) ni se redujo CLS/TBT, ambos ya en 0.

## Refactorización y calidad

Se implementó `uis/backoffice/shared/status.js`, un helper reusable accesible para estados informativos, errores y éxito. Los consumidores son el directorio de proveedores y el dashboard de análisis de incidencias: los shells cargan el script compartido y conservan sus contenedores/roles ARIA; las pruebas del helper verifican texto seguro, visibilidad, rol y clases. No se unificaron los formularios Vanilla y TypeScript: `uis/backoffice/inventory/src/views/forms.ts` ya resuelve el patrón de campos en inventario y duplicarlo en un módulo común no aportaba una frontera justificada. El candidato de formularios sigue documentado como oportunidad futura, no como criterio pendiente.

Verificación: `node uis/backoffice/shared/status.test.cjs` (4 comprobaciones), `node uis/backoffice/incidents-analysis/tests/dashboard.test.js` (5 escenarios), `npm run typecheck`, `npm run lint`, `npm test -- --runInBand` (14 suites pasan, 142 tests pasan; 1 suite/14 tests omitidos por configuración previa) y `npm run build`, todos exitosos. Los informes Lighthouse finales de `audit/after/` se recapturaron tras integrar el helper desde servidores locales de producción (`http.server` estático para website, `npm run build` + `npm run serve` para backoffice).

## Capturas y skills de agente

- Cada informe HTML de `audit/before/` y `audit/after/` tiene su captura PNG con el mismo nombre (renderizada con Chrome headless a partir del informe Lighthouse guardado; muestra las cuatro puntuaciones y las métricas Core Web Vitals).
- No se instalaron las skills de agente opcionales del CTO (`core-web-vitals`, `performance`, `web-perf`): no aparecen en `.agents/skills/` ni en el historial de la rama. El diagnóstico se basó directamente en los informes Lighthouse (render-blocking del CDN de Tailwind). El criterio condicional de skills no aplica.
