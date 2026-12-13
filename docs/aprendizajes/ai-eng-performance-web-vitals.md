# Frontend Performance Audit
- **Qué pedía el reto:** auditar el sitio y backoffice con Lighthouse en producción, conservar informes antes/después, explicar causas raíz, mejorar resultados en ambos frontends, extraer una abstracción reutilizable, probar regresiones y documentar las mediciones.
- **Qué se hizo y decisiones clave:** `audit/before/` contiene informes iniciales; `audit/after/` contiene las mediciones finales; los informes afectados se recapturaron después de integrar el módulo compartido. Se reemplazó Tailwind runtime CDN por CSS local minificado/purgado en `uis/website/assets/tailwind.min.css` y `uis/backoffice/assets/tailwind.min.css`. No se tocaron API, datos de trabajo, VPS ni credenciales. El acceso a proveedores sin sesión redirige a login, por lo que se documentó esa limitación.
- **Conceptos clave:** el render-blocking puede depender de JS necesario solo para generar estilos; extraer las utilidades usadas en build elimina JS/CSS innecesario. Lighthouse debe comparar misma ruta, entorno de producción y perfil. Un dashboard interno con `noindex` no debe cambiar su política SEO para inflar la puntuación.
- **Comandos que conviene recordar:** `npx --yes lighthouse <url> --chrome-path='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' --output html --output-path=audit/before/<vista>.html --chrome-flags='--headless --no-sandbox'`; backoffice `npm run build && npm run serve`; pruebas `npm run typecheck && npm run lint && npm test -- --runInBand`.
- **Errores que aparecieron y cómo se resolvieron:** la ruta raíz `/backoffice/` es privada y redirige al login sin sesión; se usaron rutas de login y análisis que sí se podían medir localmente. `git diff --check` señaló espacios finales en reportes Lighthouse HTML; se normalizaron antes de commitear. `services/api/data/` ya estaba sin seguimiento y se preservó.
- **Dónde aplicarlo en el futuro:** en páginas con estilos utility-first y CSS conocido al build, generar los estilos de producción según el contenido real y servirlos localmente; volver a medir con el mismo perfil y documentar límites del entorno.
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| Lighthouse antes/después en producción para website y backoffice, escritorio/móvil | `audit/before/`, `audit/after/`; métricas resumidas en `AUDIT.md` y `REPORT.md` |
| Causas raíz y dos posibilidades de refactorización | `AUDIT.md`, secciones de hallazgos 1–6 |
| Mejora medible en ambos frontends | `REPORT.md`, tabla antes/después |
| Regresiones y build | comando/resultado en `REPORT.md`; 142 pruebas y build pasan |
| Extracción integrada de un componente/hook | `uis/backoffice/shared/status.js`, usado por proveedores y análisis de incidencias; pruebas en `uis/backoffice/shared/status.test.cjs` |
