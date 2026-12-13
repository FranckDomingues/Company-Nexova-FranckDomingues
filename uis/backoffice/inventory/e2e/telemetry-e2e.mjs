#!/usr/bin/env node
/**
 * Task 08 evidence: drive the real backoffice in headless Chrome and capture, through the Chrome DevTools
 * Protocol Network domain (the same data the DevTools Network panel shows), the POST /telemetry/events batches
 * the TelemetryService sends.
 *
 * Needs an already running local stack (never Supabase):
 *   - API (services/api) on a LOCAL PostgreSQL with the BRIEFING seed (scripts/seed_telemetry_briefing.py);
 *   - `node serve.cjs` with API_INTERNAL_URL=<api> NEXOVA_API_URL=same-origin NEXT_PUBLIC_TELEMETRY_ENDPOINT=/telemetry/events.
 *
 * Usage: E2E_WEB=http://127.0.0.1:5566 E2E_OUT=<dir> node e2e/telemetry-e2e.mjs
 * Flow: login → "Ajustar stock" (API 405 → direct_stock_edit_rejected) → entrada with a unit cost 20 % above the
 * median (kit_cost_variance_detected) → salida that crosses min_stock (stock_threshold_triggered) → wait for the
 * 10 s debounce flush → write network.json, network.png (DevTools-style table) and app.png.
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
  // 1. Operator account created through the public API (random, local only).
  const email = `telemetry-e2e-${randomBytes(4).toString('hex')}@example.com`;
  const password = randomBytes(16).toString('base64url');
  await api('POST', '/users', { body: { email, password } });
  const { access_token: token } = await api('POST', '/auth/login', { form: { username: email, password } });
  const products = await api('GET', '/inventory/products', { token });
  const cert = products.find(p => p.sku === 'BRF-VLC-CERT-VB2B');
  const manual = products.find(p => p.sku === 'BRF-VLC-MAN-SOP');
  if (!cert || !manual) throw new Error('BRIEFING seed not found: run scripts/seed_telemetry_briefing.py first');
  if (manual.current_stock <= manual.min_stock) throw new Error('BRF-VLC-MAN-SOP is already at/below min_stock: reseed with --reset');
  step(`seed ok: ${cert.sku} stock ${cert.current_stock}; ${manual.sku} stock ${manual.current_stock} (min ${manual.min_stock})`);

  // 2. Login in the browser.
  await send('Page.navigate', { url: `${WEB}/backoffice/login?next=${encodeURIComponent('/backoffice/inventory/products')}` });
  await waitFor('!!document.querySelector("#login-form")');
  await evaluate(`(() => { const f = document.querySelector('#login-form'); f.username.value = ${JSON.stringify(email)};
    f.password.value = ${JSON.stringify(password)}; f.requestSubmit(); })()`);
  await waitFor('location.pathname === "/backoffice/inventory/products" && document.querySelectorAll("#product-rows tr[data-asset-id]").length > 0');
  step('login → /backoffice/inventory/products');

  // 3. "Ajustar stock" → API 405 → direct_stock_edit_rejected.
  await evaluate(`document.querySelector('#product-rows tr[data-asset-id="${manual.id}"] [data-action="adjust-stock"]').click()`);
  await waitFor('!!document.querySelector("#adjust-stock-form")');
  await setField('#adjust-stock-value', String(manual.current_stock + 50));
  await evaluate('document.querySelector("#adjust-stock-form").requestSubmit()');
  await waitFor('!!document.querySelector("[data-state=direct-edit-rejected]")');
  step('Ajustar stock → HTTP 405 shown to the operator');

  // 4. Entrada 20 % above the median unit cost → cost_variance → kit_cost_variance_detected.
  await evaluate(`document.querySelector('#product-rows tr[data-asset-id="${cert.id}"] a[href*="orders/inbound"]').click()`);
  await waitFor('!!document.querySelector("#inbound-form") && document.querySelectorAll("#supplier_id option").length > 1');
  const supplierId = await evaluate(`[...document.querySelectorAll('#supplier_id option')].find(o => o.textContent.includes('Imprenta Turia')).value`);
  await setField('#quantity', '3');
  await setField('#supplier_id', supplierId, 'change');
  await setField('#unit_cost', '15,00');
  await evaluate('document.querySelector("#inbound-form").requestSubmit()');
  await waitFor('!!document.querySelector("[data-state=success]")');
  step('Entrada +3 at 15,00 EUR (median 12,50) registered');

  // 5. Salida that crosses min_stock → threshold_crossed → stock_threshold_triggered.
  const qty = manual.current_stock - manual.min_stock + 1;
  await evaluate(`document.querySelector('#inventory-nav a[href="/backoffice/inventory/products"]').click()`);
  await waitFor(`!!document.querySelector('#product-rows tr[data-asset-id="${manual.id}"] a[href*="orders/outbound"]')`);
  await evaluate(`document.querySelector('#product-rows tr[data-asset-id="${manual.id}"] a[href*="orders/outbound"]').click()`);
  await waitFor('!!document.querySelector("#outbound-form") && document.querySelector("[data-available-stock]")?.textContent !== ""');
  await setField('#exit_type', 'consumption', 'change');
  await setField('#recipient_type', 'support_agent', 'change');
  await setField('#quantity', String(qty));
  await evaluate('document.querySelector("#outbound-form").requestSubmit()');
  await waitFor('!!document.querySelector("[data-state=success]")');
  step(`Salida −${qty} of ${manual.sku}: ${manual.current_stock} → ${manual.current_stock - qty} (min ${manual.min_stock})`);
  await screenshot('app.png');

  // 6. Wait for the debounced batch (10 s) to reach the API.
  const end = Date.now() + 20_000;
  while (![...requests.values()].some(r => r.status === 200 && r.finished) && Date.now() < end) await sleep(250);
  for (const r of requests.values()) {
    if (r.postData === null) { try { r.postData = (await send('Network.getRequestPostData', { requestId: r.requestId })).postData; } catch { /* beacon body not retained */ } }
  }
  const captured = [...requests.values()].map(r => ({ ...r, events: r.postData ? JSON.parse(r.postData).events : null }));
  writeFileSync(join(OUT, 'network.json'), JSON.stringify({ web: WEB, steps: log, exceptions, requests: captured }, null, 2));
  const ok = captured.filter(r => r.status === 200);
  step(`captured ${captured.length} POST /telemetry/events request(s); ${ok.length} with HTTP 200`);
  const types = captured.flatMap(r => (r.events ?? []).map(e => e.event_type));
  step(`event types sent: ${types.join(', ')}`);

  // 7. DevTools-style rendering of the captured request (same fields as the Network panel's Headers/Payload tabs).
  const main = ok[ok.length - 1] ?? captured[0];
  const esc = s => String(s).replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[c]);
  const rows = captured.map(r => `<tr${r === main ? ' class="sel"' : ''}><td>events</td><td>${r.method}</td><td>${r.status ?? '(pending)'}</td><td>${esc(r.type)}</td><td>${(r.events ?? []).length} events</td></tr>`).join('');
  const html = `<!doctype html><meta charset="utf-8"><style>
    body{font:12px/1.4 -apple-system,Segoe UI,sans-serif;margin:0;color:#202124}
    .bar{background:#f1f3f4;border-bottom:1px solid #cbcdd1;padding:6px 10px;font-weight:600}
    .wrap{display:flex;height:100vh}.left{width:38%;border-right:1px solid #cbcdd1}.right{flex:1;overflow:hidden}
    table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #e8eaed;padding:3px 8px;text-align:left}
    th{background:#f8f9fa;font-weight:500}.sel td{background:#d2e3fc}h3{margin:8px 10px 2px;font-size:12px}
    .kv{margin:0 10px 6px}.kv b{color:#5f6368;font-weight:500;display:inline-block;width:150px}
    pre{margin:0 10px;font:11px/1.35 Menlo,monospace;white-space:pre-wrap;background:#fafafa;border:1px solid #eee;padding:6px;max-height:560px;overflow:hidden}
    .note{color:#5f6368;margin:6px 10px}</style>
    <div class="bar">Network · filter: /telemetry/events · captured with the Chrome DevTools Protocol (Network domain)</div>
    <div class="wrap"><div class="left"><table><tr><th>Name</th><th>Method</th><th>Status</th><th>Type</th><th>Payload</th></tr>${rows}</table>
    <p class="note">${esc(log.join(' · '))}</p></div>
    <div class="right"><h3>General</h3>
    <div class="kv"><b>Request URL</b>${esc(main?.url)}</div><div class="kv"><b>Request Method</b>${esc(main?.method)}</div>
    <div class="kv"><b>Status Code</b>${esc(main?.status)}</div><div class="kv"><b>Content-Type</b>${esc(main?.requestHeaders?.['Content-Type'] ?? '')}</div>
    <h3>Response</h3><pre>${esc(JSON.stringify({ received: (main?.events ?? []).length }))}</pre>
    <h3>Payload (${(main?.events ?? []).length} events: ${esc((main?.events ?? []).map(e => e.event_type).join(', '))})</h3>
    <pre>${esc(JSON.stringify({ events: (main?.events ?? []).filter(e => /order_created|threshold|variance|direct_stock/.test(e.event_type)) }, null, 2))}</pre></div></div>`;
  writeFileSync(join(OUT, 'network.html'), html);
  await send('Emulation.setDeviceMetricsOverride', { width: 1500, height: 1000, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url: `file://${join(OUT, 'network.html')}` });
  await sleep(600);
  await screenshot('network.png');
  if (!ok.length) { console.error('FAIL: no POST /telemetry/events with HTTP 200'); process.exitCode = 1; }
  for (const required of ['direct_stock_edit_rejected', 'inbound_order_created', 'kit_cost_variance_detected', 'outbound_order_created', 'stock_threshold_triggered']) {
    if (!types.includes(required)) { console.error(`FAIL: ${required} not sent`); process.exitCode = 1; }
  }
  if (exceptions.length) { console.error(`page exceptions: ${exceptions.join(' | ')}`); process.exitCode = 1; }
  if (!process.exitCode) console.log('TELEMETRY E2E OK');
} finally {
  try { ws.close(); } catch { /* ignore */ }
  chrome.kill('SIGTERM');
  await sleep(300);
  rmSync(profile, { recursive: true, force: true });
}
