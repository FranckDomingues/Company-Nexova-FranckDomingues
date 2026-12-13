# Auditoría frontend — Tarea 02

## Alcance y método

- Sitio público: páginas `uis/website/index.html` y `application.html`, servido como build estático de producción en `http://127.0.0.1:3001/`.
- Backoffice: servidor de producción del proyecto (`npm run build` + `npm run serve`, puerto 5501). Se midieron la ruta de login, el directorio de proveedores (la petición sin sesión se redirige a login) y la vista de análisis CSV.
- Lighthouse 13.8.0, Chrome headless, perfil desktop y perfil mobile predeterminado. Cada informe completo HTML, con datos/auditorías Lighthouse y visualización del informe, está en `audit/before/`.
- Limitación: API local no levantada; el directorio no puede mostrar datos autenticados y `/backoffice/` redirige al login. No se usaron credenciales ni bases externas; la pantalla observada es el estado real de sesión ausente de la ruta de producción.

## Mediciones iniciales

Las cifras son puntuaciones Lighthouse /100 en el orden Performance, Accessibility, Best Practices y SEO. CWV entre paréntesis: FCP, LCP, TBT y CLS.

| Vista | Dispositivo | Puntuaciones P/A/B/SEO | FCP / LCP / TBT / CLS | Evidencia |
|---|---|---:|---|---|
| Website home | Desktop | 95 / 100 / 96 / 100 | 2.4 s / 2.4 s / 0 ms / 0 | `audit/before/website-home-desktop.html` |
| Website home | Mobile | 96 / 100 / 96 / 100 | 2.3 s / 2.3 s / 0 ms / 0 | `audit/before/website-home-mobile.html` |
| Website application | Desktop | 95 / 100 / 96 / 100 | 2.3 s / 2.3 s / 0 ms / 0 | `audit/before/website-application-desktop.html` |
| Backoffice suppliers (redirección a login por sesión ausente) | Desktop | 88 / 100 / 96 / 90 | 2.2 s / 3.6 s / 0 ms / 0 | `audit/before/backoffice-suppliers-desktop.html` |
| Backoffice suppliers (redirección a login por sesión ausente) | Mobile | 89 / 100 / 96 / 90 | 2.2 s / 3.5 s / 0 ms / 0 | `audit/before/backoffice-suppliers-mobile.html` |
| Backoffice login | Desktop | 93 / 100 / 96 / 90 | 2.2 s / 2.9 s / 0 ms / 0 | `audit/before/backoffice-login-desktop.html` |
| Backoffice login | Mobile | 92 / 100 / 96 / 90 | 2.1 s / 3.0 s / 0 ms / 0 | `audit/before/backoffice-login-mobile.html` |
| Backoffice análisis CSV | Desktop | 100 / 95 / 96 / 50 | 0.8 s / 0.8 s / 0 ms / 0 | `audit/before/backoffice-incidents-analysis-desktop.html` |
| Backoffice análisis CSV | Mobile | 100 / 95 / 96 / 50 | 0.8 s / 0.8 s / 0 ms / 0 | `audit/before/backoffice-incidents-analysis-mobile.html` |

## Hallazgos y causas raíz

1. **El CSS de Tailwind se generaba en el navegador desde un CDN en runtime.** Los tres documentos públicos/backoffice dependían de `https://cdn.tailwindcss.com`; Lighthouse reportó JS no usado (website, ~38–39 KiB) y una solicitud externa de render-blocking (estimación desktop ~1.48 s en website). El navegador debía descargar y ejecutar JavaScript para descubrir/generar reglas CSS que son conocidas en build. No es una oportunidad especulativa: se confirmó sustituyendo esa ejecución en runtime por CSS Tailwind purgado, autohospedado y generado desde las clases utilizadas.
2. **La entrega externa añade DNS/TLS y dependencia de disponibilidad al primer render.** El render-blocking afecta tanto a la página pública como al dashboard privado. La ruta raíz del backoffice redirige de forma deliberada a login sin sesión; el exceso en la medición inicial combina el costo del CDN y el salto de URL, no un bloqueo por código del dashboard.
3. **No hay imágenes de contenido de gran tamaño ni layout shifts identificados en las vistas medidas.** CLS fue 0 y TBT 0 ms. No se cambiaron imágenes ni arquitectura por no existir evidencia que lo justificara.
4. **SEO del dashboard CSV (50) es deliberadamente limitado por `noindex,nofollow` y ausencia de meta description.** La ruta es herramienta interna, no se debe indexar; no se modificó esta decisión para elevar la puntuación.
5. **Refactorización A implementada, mensajes backoffice:** `uis/backoffice/shared/status.js` expone `NexovaUIStatus.setMessage` para reutilizar la asignación segura de texto, variante, visibilidad y rol ARIA; se integró en `uis/backoffice/incidents-analysis/dashboard.js` y `uis/backoffice/suppliers/supplier-directory.js`. Ambos shells cargan el módulo común. Sus pruebas (`uis/backoffice/shared/status.test.cjs`) cubren cuatro casos. El frontend público conserva su propio contrato de validación y no se acopló al módulo backoffice.
6. **Oportunidad de refactorización B, formularios de inventario:** `uis/backoffice/inventory/src/views/forms.ts` ya demuestra abstracciones de `Field`, `field`, `setFieldError` y `banner`, reutilizadas por perfil, inbound/outbound, registro, cambio/recuperación de contraseña. Las pantallas heredadas proveedor y website construyen manualmente campos con errores y estado. Posible extracción incremental del helper de campo accesible a un módulo compartido frontend común; no conviene unificar las plantillas HTML/TS enteras ni duplicar la abstracción ya existente.

## Cambio de auditoría ejecutado

`uis/website/assets/tailwind.min.css` y `uis/backoffice/assets/tailwind.min.css` son CSS de producción generados con Tailwind CSS 3.4.17 y selección de utilidades según el HTML y JS/TS fuente correspondiente. Las páginas web y shells backoffice relevantes enlazan el CSS local en vez de ejecutar el CDN. No se cambió el contenido funcional ni el diseño de los frontends.
