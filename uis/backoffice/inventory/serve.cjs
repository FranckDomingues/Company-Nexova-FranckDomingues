#!/usr/bin/env node
/**
 * Dependency-free static server for the Nexova backoffice.
 *   /backoffice/*                        -> files under uis/backoffice/
 *   /backoffice/login, /backoffice/register, /backoffice/account/profile,
 *   /backoffice/inventory/<route> (no file extension)
 *                                        -> inventory/index.html (client-side routing)
 *   /login, /register, /account/profile, /account/change-password, /forgot-password, /reset-password
 *                                        -> 302 to the /backoffice/ equivalents (AUTH-02/03 route names)
 * Usage: node serve.cjs [--port 5500]  (env: PORT, HOST, NEXOVA_API_URL, API_INTERNAL_URL, NEXT_PUBLIC_TELEMETRY_ENDPOINT)
 *   API_INTERNAL_URL (e.g. http://api:8000 in Docker Compose): API paths (/auth, /users, /profiles,
 *   /suppliers, /inventory, /telemetry, /reporting, /tasks, /knowledge, /api, /health) are proxied server-side to that URL, so the browser stays
 *   same-origin and container-to-container traffic uses the Compose service name.
 *   NEXOVA_API_URL=same-origin makes /backoffice/config.js point the browser at this server.
 */
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..');
const SHELL = path.join(__dirname, 'index.html');
const argPort = process.argv.indexOf('--port');
const PORT = Number(argPort > -1 ? process.argv[argPort + 1] : process.env.PORT || 5500);
const HOST = process.env.HOST || '127.0.0.1';
const SHELL_ROUTES = new Set(['/backoffice/login', '/backoffice/register', '/backoffice/account/profile',
  '/backoffice/account/change-password', '/backoffice/forgot-password', '/backoffice/reset-password']);
const ALIASES = {
  '/login': '/backoffice/login', '/register': '/backoffice/register', '/account/profile': '/backoffice/account/profile',
  '/account/change-password': '/backoffice/account/change-password', '/forgot-password': '/backoffice/forgot-password',
  '/reset-password': '/backoffice/reset-password',
};
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon' };

const API_INTERNAL_URL = process.env.API_INTERNAL_URL ? new URL(process.env.API_INTERNAL_URL) : null;
const API_PATHS = /^\/(auth|users|profiles|suppliers|inventory|telemetry|reporting|tasks|knowledge|api|health)(\/|$)/;

function proxyToApi(req, res) {
  const upstream = http.request({
    hostname: API_INTERNAL_URL.hostname, port: API_INTERNAL_URL.port || 80, method: req.method,
    path: req.url, headers: { ...req.headers, host: API_INTERNAL_URL.host },
  }, upstreamRes => { res.writeHead(upstreamRes.statusCode || 502, upstreamRes.headers); upstreamRes.pipe(res); });
  upstream.on('error', () => send(res, 502, JSON.stringify({ detail: 'API unavailable' }), TYPES['.json']));
  req.pipe(upstream);
}

function send(res, status, body, type) {
  res.writeHead(status, { 'Content-Type': type, 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer' });
  res.end(body);
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, `http://${req.headers.host || 'localhost'}`);
  let pathname;
  try { pathname = decodeURIComponent(url.pathname); } catch { return send(res, 400, 'Bad request', 'text/plain'); }
  if (API_INTERNAL_URL && API_PATHS.test(pathname)) return proxyToApi(req, res);
  if (pathname === '/' ) { res.writeHead(302, { Location: '/backoffice/' }); return res.end(); }
  if (Object.hasOwn(ALIASES, pathname)) { res.writeHead(302, { Location: `${ALIASES[pathname]}${url.search}` }); return res.end(); }
  if (pathname === '/backoffice/config.js') {
    const apiUrl = process.env.NEXOVA_API_URL;
    const api = apiUrl === 'same-origin' ? 'window.NEXOVA_API_URL = window.location.origin;\n'
      : apiUrl ? `window.NEXOVA_API_URL = ${JSON.stringify(apiUrl)};\n` : '/* default API base */\n';
    // Telemetry intake (TelemetryService). Empty → telemetry disabled in the browser.
    const telemetry = `window.NEXT_PUBLIC_TELEMETRY_ENDPOINT = ${JSON.stringify(process.env.NEXT_PUBLIC_TELEMETRY_ENDPOINT || '')};\n` +
      `window.NEXOVA_TELEMETRY_ENVIRONMENT = ${JSON.stringify(process.env.NEXOVA_TELEMETRY_ENVIRONMENT || 'development')};\n`;
    return send(res, 200, api + telemetry, TYPES['.js']);
  }
  if (!pathname.startsWith('/backoffice/')) return send(res, 404, 'Not found', 'text/plain');
  const route = pathname.replace(/\/$/, '');
  const isAppRoute = SHELL_ROUTES.has(route) || /^\/backoffice\/inventory(\/[a-z/]*)?$/.test(route);
  if (isAppRoute && !path.extname(pathname)) return send(res, 200, fs.readFileSync(SHELL), TYPES['.html']);
  let file = path.resolve(ROOT, '.' + pathname.slice('/backoffice'.length));
  if (!file.startsWith(ROOT + path.sep) && file !== ROOT) return send(res, 403, 'Forbidden', 'text/plain');
  if (/[\\/](node_modules|tests|e2e|coverage)[\\/]/.test(file)) return send(res, 404, 'Not found', 'text/plain');
  if (fs.existsSync(file) && fs.statSync(file).isDirectory()) file = path.join(file, 'index.html');
  if (!fs.existsSync(file)) return send(res, 404, 'Not found', 'text/plain');
  send(res, 200, fs.readFileSync(file), TYPES[path.extname(file)] || 'application/octet-stream');
});

server.listen(PORT, HOST, () => console.log(`Nexova backoffice: http://${HOST}:${PORT}/backoffice/inventory/products`));
