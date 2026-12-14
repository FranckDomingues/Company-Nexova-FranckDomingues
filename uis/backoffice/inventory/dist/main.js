import { createApp } from './app.js';
import { createAccountApi } from './lib/account.js';
import { createInventoryApi } from './lib/inventory.js';
import { createKnowledgeApi } from './lib/knowledge.js';
import { createReportingApi } from './lib/reporting.js';
import { getNexovaAuth } from './lib/session.js';
import { abandonActiveForms, installErrorCapture, measurePageLoad } from './services/instrumentation.js';
import { configureTelemetry } from './services/telemetry.js';
// Same API base convention as the supplier directory (uis/backoffice/suppliers).
const apiBase = window.NEXOVA_API_URL || 'http://127.0.0.1:8000';
const auth = getNexovaAuth(window);
const session = auth.createAuthSession({ apiBase });
// Abandoned forms must be queued before the TelemetryService's own pagehide beacon flush runs.
window.addEventListener('pagehide', () => abandonActiveForms('page_closed'));
const endpoint = window.NEXT_PUBLIC_TELEMETRY_ENDPOINT;
if (!endpoint)
    console.warn('[telemetry] NEXT_PUBLIC_TELEMETRY_ENDPOINT is not set: telemetry disabled.');
configureTelemetry({
    endpoint,
    getUserId: () => session.account?.user_uuid ?? null,
    environment: window.NEXOVA_TELEMETRY_ENVIRONMENT ?? 'development',
    appVersion: window.NEXOVA_APP_VERSION ?? 'dev',
    win: window,
    doc: document,
});
installErrorCapture(window);
if (document.readyState === 'complete')
    setTimeout(() => measurePageLoad(window, window.location.pathname), 0);
else
    window.addEventListener('load', () => setTimeout(() => measurePageLoad(window, window.location.pathname), 0), { once: true });
let app = null;
// One authenticated client configuration for every protected resource (Bearer + 401 handling).
const clientOptions = {
    apiBase,
    getAuthorizationHeader: () => session.getAuthorizationHeader(),
    onUnauthorized: rejected => { void app?.handleUnauthorized(rejected); },
};
const root = document.getElementById('app');
if (!root)
    throw new Error('Missing #app root element');
app = createApp({
    root,
    win: window,
    session,
    auth,
    api: createInventoryApi(clientOptions),
    accountApi: createAccountApi(clientOptions),
    reportingApi: createReportingApi(clientOptions),
    knowledgeApi: createKnowledgeApi(clientOptions),
    nav: document.getElementById('inventory-nav'),
    account: document.getElementById('account-tools'),
});
void app.start();
