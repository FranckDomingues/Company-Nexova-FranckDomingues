#!/usr/bin/env node
/**
 * Task 09 evidence: the backoffice (unchanged) sends real events to the REAL endpoint, which stores them in
 * telemetry_events. Captures the POST /telemetry/events request/response through the Chrome DevTools Protocol
 * Network domain and prints the run's sessionId so the stored rows can be queried.
 *
 * Needs a running local stack: the API (with the real /telemetry/events and DATABASE_URL of the target DB) and
 * `node serve.cjs` with API_INTERNAL_URL=<api> NEXOVA_API_URL=same-origin NEXT_PUBLIC_TELEMETRY_ENDPOINT=/telemetry/events.
 * It creates ONE product (SKU TEL09-<hex>, programme liderazgo-basico, min_stock 2) through the API, then from
 * the UI: an inbound order (5 units) and an outbound order (4 units: 5 → 1 crosses min_stock 2), plus one
 * uncaught frontend error (technical event). Nothing is deleted.
 *
 * Usage (from the repo root): E2E_WEB=http://127.0.0.1:5566 E2E_OUT=<dir> [E2E_SKU=<TEL09-…>] node scripts/e2e/telemetry-storage-e2e.mjs
 * Lives outside uis/ on purpose: task 09 must not change a single line of the frontend.
 */
import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const WEB = process.env.E2E_WEB || 'http://127.0.0.1:5566';
const OUT = process.env.E2E_OUT || join(process.cwd(), 'telemetry-e2e-out');
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const PORT = 9300 + Math.floor(Math.random() * 500);
const sleep = ms => new Promise(r => setTimeout(r, ms));
mkdirSync(OUT, { recursive: true });

async function api(method, path, { body, form, token } = {}) {
  const headers = { Accept: 'application/json' };
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload;
  if (body) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body); }
  if (form) { headers['Content-Type'] = 'application/x-www-form-urlencoded'; payload = new URLSearchParams(form).toString(); }
  const res = await fetch(`${WEB}${path}`, { method, headers, body: payload });
  const text = await res.text();
  if (!res.ok) throw new Error(`${method} ${path} → ${res.status} ${text.slice(0, 200)}`);
  return text ? JSON.parse(text) : null;
}

// --- minimal CDP client with the Network domain -------------------------------------------------------------
const profile = mkdtempSync(join(tmpdir(), 'nexova-telemetry-chrome-'));
const chrome = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`,
  '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--window-size=1280,900', 'about:blank'], { stdio: 'ignore' });
let target;
for (let i = 0; i < 100 && !target; i++) {
  await sleep(100);
  try { target = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(t => t.type === 'page'); } catch { /* starting */ }
}
if (!target) throw new Error('Chrome did not start');
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
let nextId = 0;
const pending = new Map();
const requests = new Map();
const exceptions = [];
ws.onmessage = event => {
  const m = JSON.parse(event.data);
  if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); if (m.error) p.reject(new Error(m.error.message)); else p.resolve(m.result); return; }
  if (m.method === 'Network.requestWillBeSent' && /\/telemetry\/events$/.test(m.params.request.url)) {
    requests.set(m.params.requestId, { requestId: m.params.requestId, url: m.params.request.url, method: m.params.request.method,
      type: m.params.type, initiator: m.params.initiator?.type, startedAt: m.params.wallTime, requestHeaders: m.params.request.headers,
      postData: m.params.request.postData ?? null });
  } else if (m.method === 'Network.responseReceived' && requests.has(m.params.requestId)) {
    Object.assign(requests.get(m.params.requestId), { status: m.params.response.status, responseHeaders: m.params.response.headers, timing: m.params.response.timing });
  } else if (m.method === 'Network.loadingFinished' && requests.has(m.params.requestId)) {
    requests.get(m.params.requestId).finished = true;
  } else if (m.method === 'Runtime.exceptionThrown') {
    exceptions.push(m.params.exceptionDetails?.exception?.description ?? 'exception');
  }
};
const send = (method, params = {}) => new Promise((resolve, reject) => { const id = ++nextId; pending.set(id, { resolve, reject }); ws.send(JSON.stringify({ id, method, params })); });
await send('Page.enable'); await send('Runtime.enable'); await send('Network.enable');
async function evaluate(expression) {
  const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(`evaluate failed: ${r.exceptionDetails.exception?.description ?? expression}`);
  return r.result.value;
}
async function waitFor(expression, timeout = 15000) {
  const end = Date.now() + timeout;
  for (;;) {
    try { if (await evaluate(expression)) return; } catch { /* navigating */ }
    if (Date.now() > end) throw new Error(`Timed out waiting for: ${expression}`);
    await sleep(100);
  }
}
async function screenshot(file) {
  const { data } = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
  writeFileSync(join(OUT, file), Buffer.from(data, 'base64'));
}
const setField = (selector, value, evt = 'input') => evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)});
  el.value = ${JSON.stringify(value)}; el.dispatchEvent(new Event(${JSON.stringify(evt)}, { bubbles: true })); return true; })()`);
const log = [];
const step = text => { log.push(text); console.log(`• ${text}`); };

try {
  const email = `telemetry-e2e-${randomBytes(4).toString('hex')}@example.com`;
  const password = randomBytes(16).toString('base64url');
  await api('POST', '/users', { body: { email, password } });
  const { access_token: token } = await api('POST', '/auth/login', { form: { username: email, password } });
  // E2E_SKU reuses a product created by an earlier run (it must have current_stock 0).
  const sku = process.env.E2E_SKU || `TEL09-${randomBytes(3).toString('hex').toUpperCase()}`;
  const existing = process.env.E2E_SKU ? (await api('GET', '/inventory/products', { token })).find(p => p.sku === sku) : null;
  if (process.env.E2E_SKU && (!existing || existing.current_stock !== 0)) throw new Error(`${sku} not found or its stock is not 0`);
  const product = existing ?? await api('POST', '/inventory/products', { token, body: {
    name: 'Kit liderazgo básico (prueba telemetría 09)', sku, category: 'training_kit', office: 'Valencia',
    programme_id: 'liderazgo-basico', min_stock: 2 } });
  step(`product ${sku} (id ${product.id}) ${existing ? 'reused' : 'created through the API'}`);

  await send('Page.navigate', { url: `${WEB}/backoffice/login?next=${encodeURIComponent('/backoffice/inventory/products')}` });
  await waitFor('!!document.querySelector("#login-form")');
  await evaluate(`(() => { const f = document.querySelector('#login-form'); f.username.value = ${JSON.stringify(email)};
    f.password.value = ${JSON.stringify(password)}; f.requestSubmit(); })()`);
  await waitFor(`location.pathname === "/backoffice/inventory/products" && !!document.querySelector('#product-rows tr[data-asset-id="${product.id}"]')`);
  const sessionId = await evaluate('JSON.parse(sessionStorage.getItem("nexova.telemetry.session")).id');
  step(`login → products · telemetry sessionId ${sessionId}`);

  await evaluate(`document.querySelector('#product-rows tr[data-asset-id="${product.id}"] a[href*="orders/inbound"]').click()`);
  await waitFor(`!!document.querySelector("#inbound-form") && document.querySelectorAll("#supplier_id option").length > 1 && document.querySelector("#asset_id").value === "${product.id}"`);
  const supplierId = await evaluate(`[...document.querySelectorAll('#supplier_id option')].find(o => o.value).value`);
  await setField('#quantity', '5');
  await setField('#supplier_id', supplierId, 'change');
  await setField('#unit_cost', '12,50');
  await evaluate('document.querySelector("#inbound-form").requestSubmit()');
  await waitFor('!!document.querySelector("[data-state=success]")');
  step('UI: inbound order +5 registered');

  await evaluate(`document.querySelector('#inventory-nav a[href="/backoffice/inventory/products"]').click()`);
  await waitFor(`!!document.querySelector('#product-rows tr[data-asset-id="${product.id}"] a[href*="orders/outbound"]')`);
  await evaluate(`document.querySelector('#product-rows tr[data-asset-id="${product.id}"] a[href*="orders/outbound"]').click()`);
  await waitFor(`!!document.querySelector("#outbound-form") && document.querySelector("#asset_id").value === "${product.id}" && document.querySelector("[data-available-stock]")?.textContent === "5"`);
  await setField('#exit_type', 'consumption', 'change');
  await setField('#recipient_type', 'consultant', 'change');
  await setField('#quantity', '4');
  await evaluate('document.querySelector("#outbound-form").requestSubmit()');
  await waitFor('!!document.querySelector("[data-state=success]")');
  step('UI: outbound order −4 registered (5 → 1, min_stock 2)');
  await screenshot('storage-app.png');

  // Technical event: an uncaught error in the page (window "error" listener → frontend_error_captured).
  await evaluate('setTimeout(() => { throw new TypeError("telemetry storage e2e probe 42"); }, 0); true');
  await sleep(300);
  step('uncaught TypeError thrown in the page');

  const end = Date.now() + 20_000;
  while (![...requests.values()].some(r => r.status === 200 && r.finished) && Date.now() < end) await sleep(250);
  for (const r of requests.values()) {
    if (r.postData === null) { try { r.postData = (await send('Network.getRequestPostData', { requestId: r.requestId })).postData; } catch { /* not retained */ } }
    try { r.responseBody = JSON.parse((await send('Network.getResponseBody', { requestId: r.requestId })).body); } catch { /* beacon */ }
  }
  const captured = [...requests.values()].map(r => ({ ...r, events: r.postData ? JSON.parse(r.postData).events.map(e => e.event_type) : null, postData: undefined }));
  writeFileSync(join(OUT, 'storage-network.json'), JSON.stringify({ web: WEB, sessionId, sku, steps: log, exceptions: exceptions.filter(e => !e.includes('probe')), requests: captured }, null, 2));
  for (const r of captured) step(`POST /telemetry/events → ${r.status} ${JSON.stringify(r.responseBody ?? null)} · ${(r.events ?? []).join(', ')}`);
  const ok = captured.filter(r => r.status === 200);
  if (!ok.length) { console.error('FAIL: no POST /telemetry/events with HTTP 200'); process.exitCode = 1; }
  const types = captured.flatMap(r => r.events ?? []);
  for (const required of ['inbound_order_created', 'outbound_order_created', 'stock_threshold_triggered', 'frontend_error_captured']) {
    if (!types.includes(required)) { console.error(`FAIL: ${required} not sent`); process.exitCode = 1; }
  }
  console.log(`SESSION_ID=${sessionId}`);
  if (!process.exitCode) console.log('TELEMETRY STORAGE E2E OK');
} finally {
  try { ws.close(); } catch { /* ignore */ }
  chrome.kill('SIGTERM');
  await sleep(300);
  rmSync(profile, { recursive: true, force: true });
}
