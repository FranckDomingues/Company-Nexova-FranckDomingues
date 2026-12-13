#!/usr/bin/env node
/**
 * Headless Chrome (CDP) check of the weekly business report: real login with a manager account, the nav
 * link, the four KPI tables filled from GET /reporting/weekly-office-program-performance, and screenshots.
 * Usage: WEB=http://127.0.0.1:5501 E2E_EMAIL=… E2E_PASSWORD=… OUT=<dir> LABEL=<name> node dashboard-e2e.mjs
 * (the API and uis/backoffice/inventory/serve.cjs must already be running; nothing is written to the API).
 */
import { writeFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { join } from 'node:path';
import { launchChrome } from '../../../uis/backoffice/inventory/e2e/cdp.mjs';

const { WEB, E2E_EMAIL, E2E_PASSWORD, OUT, LABEL = 'dashboard' } = process.env;
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const freePort = () => new Promise(r => { const s = createServer(); s.listen(0, () => { const { port } = s.address(); s.close(() => r(port)); }); });

const chrome = await launchChrome(CHROME, await freePort());
const report = [];
try {
  await chrome.setViewport(1280, 1900);
  await chrome.goto(`${WEB}/backoffice/inventory/reporting`);
  await chrome.waitFor('!!document.querySelector("#login-form")');
  report.push(`unauthenticated /backoffice/inventory/reporting → ${await chrome.evaluate('location.pathname + location.search')}`);
  await chrome.evaluate(`(() => { const f = document.querySelector('#login-form');
    f.querySelector('[name=username]').value = ${JSON.stringify(E2E_EMAIL)}; f.querySelector('[name=password]').value = ${JSON.stringify(E2E_PASSWORD)};
    f.requestSubmit(); })()`);
  await chrome.waitFor('!!document.querySelector("section[data-kpi], #reporting-content [data-state]:not([data-state=loading])")');
  report.push(`after login → ${await chrome.evaluate('location.pathname + location.search')}`);
  report.push(`nav link → ${await chrome.evaluate('document.querySelector(\'#inventory-nav a[href="/backoffice/inventory/reporting"]\')?.textContent')}`);
  const page = await chrome.evaluate(`JSON.stringify({
    title: document.title,
    h1: document.querySelector('h1')?.textContent,
    period: document.querySelector('#report-period')?.textContent,
    freshness: document.querySelector('[data-freshness]')?.textContent ?? null,
    coverage: document.querySelector('[data-coverage]')?.textContent ?? null,
    state: document.querySelector('#reporting-content [data-state]')?.textContent ?? null,
    kpis: [...document.querySelectorAll('section[data-kpi]')].map(s => ({
      kpi: s.querySelector('h2').textContent,
      rows: [...s.querySelectorAll('tr')].map(tr => [...tr.children].map(c => c.textContent.replace(/\\s/g, ' ')).join(' | ')),
    })),
  }, null, 1)`);
  report.push(page);
  await chrome.screenshot(join(OUT, `${LABEL}.png`));
  await chrome.evaluate('document.querySelector(\'[data-week-nav="previous"]\')?.click()');
  await chrome.waitFor('!!document.querySelector("#report-period") || !!document.querySelector("#reporting-content [data-state=empty]")');
  await new Promise(r => setTimeout(r, 800));
  report.push(`previous week → ${await chrome.evaluate('location.pathname + location.search')} · ${await chrome.evaluate('document.querySelector("#report-period")?.textContent')} · ${await chrome.evaluate('document.querySelectorAll("section[data-kpi]").length')} KPI tables · ${await chrome.evaluate('document.querySelector("#reporting-content [data-state]")?.textContent ?? ""')}`);
  await chrome.screenshot(join(OUT, `${LABEL}-previous-week.png`));
} finally {
  await chrome.close();
}
writeFileSync(join(OUT, `${LABEL}.txt`), report.join('\n') + '\n');
console.log(report.join('\n'));
