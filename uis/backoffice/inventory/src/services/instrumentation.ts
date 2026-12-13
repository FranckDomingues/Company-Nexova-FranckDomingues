/**
 * Helpers that turn backoffice state into the allowlisted properties of docs/telemetry/event-schemas.json.
 * Everything is sent through `track()`; nothing here talks to the network.
 */
import { PATHS } from '../context.js';
import type { Asset, Office } from '../lib/inventory.js';
import { track } from './telemetry.js';

export type RouteSection = 'login' | 'register' | 'forgot_password' | 'reset_password' | 'products' | 'inbound_order'
  | 'outbound_order' | 'order_history' | 'profile' | 'change_password' | 'suppliers' | 'incidents' | 'incidents_analysis' | 'other';

const SECTION_BY_PATH: Record<string, RouteSection> = {
  [PATHS.login]: 'login',
  [PATHS.register]: 'register',
  [PATHS.forgotPassword]: 'forgot_password',
  [PATHS.resetPassword]: 'reset_password',
  [PATHS.products]: 'products',
  [PATHS.inbound]: 'inbound_order',
  [PATHS.outbound]: 'outbound_order',
  [PATHS.orders]: 'order_history',
  [PATHS.profile]: 'profile',
  [PATHS.changePassword]: 'change_password',
};

/** Logical section of a pathname: never the URL itself (the reset link carries a token in its query). */
export function routeSection(pathname: string): RouteSection {
  const path = pathname.split(/[?#]/)[0].replace(/\/+$/, '') || '/';
  return SECTION_BY_PATH[path] ?? 'other';
}

export function officeKey(office: Office): 'valencia' | 'miami' {
  return office === 'Miami' ? 'miami' : 'valencia';
}

export function officeCurrency(office: Office): 'EUR' | 'USD' {
  return office === 'Miami' ? 'USD' : 'EUR';
}

/** The six properties the telemetry BRIEFING requires on every inventory event. */
export function inventoryCore(asset: Asset, quantity: number): Record<string, unknown> {
  return {
    office: officeKey(asset.office),
    product_id: asset.id,
    product_category: asset.category,
    programme_id: asset.programme_id,
    quantity,
    currency: officeCurrency(asset.office),
  };
}

export function uiLanguage(doc: Document = document): 'es' | 'en' {
  return (doc.documentElement.lang || 'es').toLowerCase().startsWith('en') ? 'en' : 'es';
}

export function viewportClass(width: number): 'mobile' | 'tablet' | 'desktop' {
  if (width < 640) return 'mobile';
  if (width < 1024) return 'tablet';
  return 'desktop';
}

/** Route template of an API path: numeric segments become placeholders, the query is dropped. */
export function apiRouteTemplate(path: string): string {
  const clean = path.split(/[?#]/)[0].toLowerCase();
  const named: [RegExp, string][] = [
    [/^\/inventory\/products\/\d+$/, '/inventory/products/{asset_id}'],
    [/^\/suppliers\/\d+(\/[a-z]+)?$/, '/suppliers/{supplier_id}$1'],
    [/^\/users\/\d+$/, '/users/{user_id}'],
  ];
  for (const [pattern, template] of named) if (pattern.test(clean)) return clean.replace(pattern, template);
  return clean.replace(/\/\d+(?=\/|$)/g, '/{id}').replace(/[^a-z0-9_/{}-]/g, '');
}

/** Field names from a FastAPI 422 (only names; values are never read). */
export function fieldNames(fieldErrors: Record<string, string>): string[] {
  return Object.keys(fieldErrors).filter(name => /^[a-z][a-z0-9_]*$/.test(name)).slice(0, 12);
}

// --- error fingerprint (FNV-1a 64-bit: crypto.subtle needs HTTPS and production serves HTTP) ----------
export function normalizeErrorMessage(message: string): string {
  return message
    .replace(/[^\s@]+@[^\s@]+\.[^\s@]+/g, '<email>')
    .replace(/(["'`]).*?\1/g, '<str>')
    .replace(/\d+/g, '<n>')
    .trim()
    .slice(0, 500);
}

export function fnv1a64(text: string): string {
  let hash = 0xcbf29ce484222325n;
  const prime = 0x100000001b3n;
  for (const byte of new TextEncoder().encode(text)) {
    hash ^= BigInt(byte);
    hash = (hash * prime) & 0xffffffffffffffffn;
  }
  return hash.toString(16).padStart(16, '0');
}

export function bundleFileName(url: string | undefined): string {
  const base = (url ?? '').split(/[?#]/)[0].split('/').pop() ?? '';
  return /^[A-Za-z0-9._-]+\.js$/.test(base) ? base.slice(0, 80) : 'inline.js';
}

// --- order form funnel (order_form_started / order_form_abandoned) -------------------------------------
export type OrderFormName = 'inbound_order' | 'outbound_order' | 'product_create';
type ExitReason = 'navigated_away' | 'page_closed' | 'session_expired';

interface FormState { name: OrderFormName; startedAt: number; lastField: string; hadValidationError: boolean }
const activeForms = new Set<FormState>();

export interface FormTracker {
  validationFailed(): void;
  completed(): void;
}

/** Tracks one order form: `started` on first input, `abandoned` if left without a 201. */
export function trackOrderForm(form: HTMLFormElement, name: OrderFormName, now: () => number = Date.now): FormTracker {
  let state: FormState | null = null;
  const onInput = (event: Event) => {
    const field = (event.target as HTMLInputElement | null)?.name;
    if (!state) {
      state = { name, startedAt: now(), lastField: field || 'unknown', hadValidationError: false };
      activeForms.add(state);
      track('order_form_started', { form: name, ui_language: uiLanguage(form.ownerDocument) });
    }
    if (field && /^[a-z][a-z0-9_]*$/.test(field)) state.lastField = field;
  };
  form.addEventListener('input', onInput);
  form.addEventListener('change', onInput);
  return {
    validationFailed() { if (state) state.hadValidationError = true; },
    completed() { if (state) activeForms.delete(state); state = null; },
  };
}

export function hasUnsavedForm(): boolean {
  return activeForms.size > 0;
}

/** Called when the user leaves the view, closes the page or the session expires. */
export function abandonActiveForms(reason: ExitReason, now: () => number = Date.now): void {
  for (const state of activeForms) {
    track('order_form_abandoned', {
      form: state.name, last_field: state.lastField, time_in_form_ms: Math.max(0, now() - state.startedAt),
      had_validation_error: state.hadValidationError, exit_reason: reason,
    });
  }
  activeForms.clear();
}

// --- page views ------------------------------------------------------------------------------------------
let lastSection: RouteSection | null = null;
let lastViewAt = -Infinity;

/** page_viewed with a 2 s debounce for the same section (redirect chains, re-renders). */
export function trackPageView(pathname: string, win: Window = window, now: () => number = Date.now): void {
  const section = routeSection(pathname);
  const at = now();
  if (section === lastSection && at - lastViewAt < 2_000) return;
  track('page_viewed', {
    route_section: section, previous_section: lastSection, ui_language: uiLanguage(win.document),
    viewport_class: viewportClass(win.innerWidth),
  });
  lastSection = section;
  lastViewAt = at;
}

export function currentSection(): RouteSection {
  return lastSection ?? 'other';
}

export function resetInstrumentationForTests(): void {
  activeForms.clear();
  lastSection = null;
  lastViewAt = -Infinity;
  errorState.clear();
  errorsSent = 0;
  apiFailures.clear();
}

// --- uncaught errors -------------------------------------------------------------------------------------
const errorState = new Map<string, { at: number; suppressed: number }>();
let errorsSent = 0;
const ERROR_DEDUPE_MS = 60_000;
const ERROR_CAP = 20;

export function reportError(error: { name?: string; message?: string }, filename: string | undefined, line: number, column: number,
  now: () => number = Date.now): void {
  const fingerprint = fnv1a64(normalizeErrorMessage(error.message ?? ''));
  const at = now();
  const previous = errorState.get(fingerprint);
  if (previous && at - previous.at < ERROR_DEDUPE_MS) { previous.suppressed += 1; return; }
  if (errorsSent >= ERROR_CAP) return;
  errorsSent += 1;
  errorState.set(fingerprint, { at, suppressed: 0 });
  const name = /^[A-Za-z][A-Za-z0-9_]*$/.test(error.name ?? '') ? (error.name as string).slice(0, 60) : 'Error';
  track('frontend_error_captured', {
    error_name: name, message_fingerprint: fingerprint, source_file: bundleFileName(filename),
    line: Math.max(0, line | 0), column: Math.max(0, column | 0), route_section: currentSection(),
    suppressed_count: previous?.suppressed ?? 0,
  });
}

export function installErrorCapture(win: Window): void {
  win.addEventListener('error', event => {
    const e = event as ErrorEvent;
    if (!(e.error || e.message)) return; // resource load errors have no message
    reportError(e.error instanceof Error ? e.error : { name: 'Error', message: e.message }, e.filename, e.lineno, e.colno);
  });
  win.addEventListener('unhandledrejection', event => {
    const reason = (event as PromiseRejectionEvent).reason;
    const err = reason instanceof Error ? reason : { name: 'UnhandledRejection', message: String(reason) };
    const frame = reason instanceof Error ? /(https?:\/\/[^\s)]+):(\d+):(\d+)/.exec(reason.stack ?? '') : null;
    reportError(err, frame?.[1], Number(frame?.[2] ?? 0), Number(frame?.[3] ?? 0));
  });
}

// --- API failures seen by the operator ---------------------------------------------------------------------
const apiFailures = new Map<string, { at: number; suppressed: number }>();

export function reportApiFailure(method: string, path: string, status: number, durationMs: number, now: () => number = Date.now): void {
  const route = apiRouteTemplate(path);
  const key = `${method} ${route} ${status}`;
  const at = now();
  const previous = apiFailures.get(key);
  if (previous && at - previous.at < 30_000) { previous.suppressed += 1; return; }
  apiFailures.set(key, { at, suppressed: 0 });
  track('api_request_failed', {
    route_template: route, http_method: method, http_status: status,
    failure_kind: status === 0 ? 'network_error' : 'server_error', duration_ms: Math.max(0, Math.round(durationMs)),
    suppressed_count: previous?.suppressed ?? 0,
  });
}

// --- page load -------------------------------------------------------------------------------------------
export function measurePageLoad(win: Window, pathname: string): void {
  const nav = win.performance?.getEntriesByType?.('navigation')?.[0] as PerformanceNavigationTiming | undefined;
  if (!nav) return;
  const scripts = (win.performance.getEntriesByType('resource') as PerformanceResourceTiming[])
    .filter(entry => entry.initiatorType === 'script' || /\.m?js(\?|$)/.test(entry.name));
  const type = nav.type === 'reload' || nav.type === 'back_forward' ? nav.type : 'navigate';
  track('page_load_measured', {
    route_section: routeSection(pathname),
    ttfb_ms: Math.max(0, Math.round(nav.responseStart)),
    dom_content_loaded_ms: Math.max(0, Math.round(nav.domContentLoadedEventEnd)),
    load_ms: Math.max(0, Math.round(nav.loadEventEnd || win.performance.now())),
    js_request_count: scripts.length,
    js_transfer_kb: Math.round(scripts.reduce((sum, entry) => sum + (entry.transferSize || 0), 0) / 1024),
    navigation_type: type,
  });
}
