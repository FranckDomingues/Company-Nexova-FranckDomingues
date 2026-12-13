#!/usr/bin/env node
/* global process, setTimeout, fetch, WebSocket, console, URL */
/**
 * Lists the JavaScript files Chrome downloads when a backoffice page loads (CACHING_REPORT.md, lazy loading).
 * Usage: node scripts/measure-js-requests.mjs [--token <JWT>] http://127.0.0.1:5599/backoffice/login [more URLs...]
 *   --token stores a session in localStorage (`nexova.auth.token`) first, to measure private pages.
 * Needs Google Chrome; uses the DevTools protocol directly (Node 22+ global WebSocket), no dependencies.
 */
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const CHROME = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const PORT = 9334;
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const args = process.argv.slice(2);
const tokenAt = args.indexOf('--token');
const token = tokenAt > -1 ? args.splice(tokenAt, 2)[1] : null;

const chrome = spawn(CHROME, ['--headless=new', '--disable-gpu', `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${mkdtempSync(join(tmpdir(), 'nexova-js-'))}`, 'about:blank'], { stdio: 'ignore' });
try {
  let targets;
  for (let i = 0; i < 50 && !targets; i++) {
    try { targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json(); } catch { await sleep(200); }
  }
  const ws = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl);
  await new Promise(resolve => ws.addEventListener('open', resolve, { once: true }));
  let seq = 0;
  const pending = new Map();
  const requests = new Map();
  ws.addEventListener('message', event => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); return; }
    if (msg.method === 'Network.responseReceived' && msg.params.type === 'Script') {
      requests.set(msg.params.requestId, { url: msg.params.response.url, bytes: 0 });
    }
    if (msg.method === 'Network.loadingFinished' && requests.has(msg.params.requestId)) {
      requests.get(msg.params.requestId).bytes = msg.params.encodedDataLength;
    }
  });
  const send = (method, params = {}) => new Promise(resolve => {
    const id = ++seq; pending.set(id, resolve); ws.send(JSON.stringify({ id, method, params }));
  });
  await send('Network.enable');
  await send('Network.setCacheDisabled', { cacheDisabled: true });
  if (token) {
    // Store the session on the target origin before measuring (same as a user who logged in earlier).
    await send('Page.navigate', { url: new URL('/backoffice/login', args[0]).href });
    await sleep(1500);
    await send('Runtime.evaluate', { expression: `localStorage.setItem('nexova.auth.token', ${JSON.stringify(token)})` });
  }
  for (const url of args) {
    requests.clear();
    await send('Page.navigate', { url });
    await sleep(2500);
    const rows = [...requests.values()].filter(r => r.url.includes('/backoffice/'));
    const total = rows.reduce((sum, r) => sum + r.bytes, 0);
    const page = await send('Runtime.evaluate', {
      expression: "document.title + ' | h1: ' + (document.querySelector('h1')?.textContent ?? '-')", returnByValue: true,
    });
    console.log(`\n${url}\n  page: ${page.result.result.value}`);
    console.log(`  ${rows.length} JS files, ${(total / 1024).toFixed(1)} KiB transferred`);
    for (const r of rows.sort((a, b) => a.url.localeCompare(b.url))) {
      console.log(`  ${(r.bytes / 1024).toFixed(1).padStart(6)} KiB  ${new URL(r.url).pathname}`);
    }
  }
  ws.close();
} finally {
  chrome.kill();
}
