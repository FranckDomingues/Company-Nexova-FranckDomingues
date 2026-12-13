/**
 * TelemetryService — the only way the backoffice emits telemetry (docs/telemetry/telemetry-plan.md).
 *
 * - Local queue: events accumulate in memory.
 * - Batch + debounce: the queue is sent every 10 s, or as soon as it reaches 20 events, whichever comes first.
 * - Reliable flush: on `visibilitychange` (hidden) and `pagehide` pending events go out with navigator.sendBeacon.
 * - Retries: a failed send (network error or 5xx) is retried up to 3 times with exponential backoff
 *   (1 s, 2 s, 4 s); then the batch is dropped. A 4xx is not retried (the batch itself is invalid).
 * - Envelope: eventId, timestamp, sessionId, userId, schemaVersion, requestId, source, environment and
 *   appVersion are added here; callers of `track()` only pass the event type and its allowlisted properties.
 * - Guard: events outside TELEMETRY_CATALOG, keys outside the allowlist, missing required keys and values that
 *   look like an e-mail are never sent.
 */
import { TELEMETRY_CATALOG, TELEMETRY_SCHEMA_VERSION } from './telemetry-catalog.js';
const SESSION_KEY = 'nexova.telemetry.session';
const EMAIL_LIKE = /[^\s@]+@[^\s@]+\.[^\s@]+/;
function defaultUuid() {
    const c = globalThis.crypto;
    if (c && typeof c.randomUUID === 'function')
        return c.randomUUID();
    const bytes = new Uint8Array(16);
    if (c && typeof c.getRandomValues === 'function')
        c.getRandomValues(bytes);
    else
        for (let i = 0; i < 16; i += 1)
            bytes[i] = Math.floor(Math.random() * 256);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
/** Why an event cannot be sent, or null. Messages name keys, never values. */
export function rejectReason(eventType, properties) {
    const rule = TELEMETRY_CATALOG[eventType];
    if (!rule)
        return `unknown event_type ${eventType}`;
    const extra = Object.keys(properties).filter(key => !rule.allowed.includes(key));
    if (extra.length)
        return `${eventType}: keys outside the allowlist: ${extra.join(', ')}`;
    const missing = rule.required.filter(key => properties[key] === undefined);
    if (missing.length)
        return `${eventType}: missing required keys: ${missing.join(', ')}`;
    const nulls = rule.nonNullable.filter(key => properties[key] === null);
    if (nulls.length)
        return `${eventType}: null in non-nullable keys: ${nulls.join(', ')}`;
    const emails = Object.entries(properties).filter(([, value]) => typeof value === 'string' && EMAIL_LIKE.test(value));
    if (emails.length)
        return `${eventType}: e-mail-like value in ${emails.map(([key]) => key).join(', ')}`;
    return null;
}
export function createTelemetryService(options) {
    const endpoint = (options.endpoint ?? '').trim();
    const flushIntervalMs = options.flushIntervalMs ?? 10000;
    const maxBatchSize = options.maxBatchSize ?? 20;
    const maxRetries = options.maxRetries ?? 3;
    const retryBaseMs = options.retryBaseMs ?? 1000;
    const fetcher = options.fetcher ?? ((input, init) => fetch(input, init));
    const beacon = options.sendBeacon ?? (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function'
        ? (url, data) => navigator.sendBeacon(url, data) : null);
    const now = options.now ?? (() => new Date());
    const uuid = options.uuid ?? defaultUuid;
    const setTimer = options.setTimer ?? ((fn, ms) => setTimeout(fn, ms));
    const clearTimer = options.clearTimer ?? ((handle) => clearTimeout(handle));
    const logger = options.logger ?? console;
    const storage = options.storage === undefined ? safeSessionStorage() : options.storage;
    const queue = [];
    let timer = null;
    let sending = false;
    /** Batch currently waiting between retries; a beacon flush takes it over. */
    let retrying = null;
    let disposed = false;
    let current = loadSession();
    function safeSessionStorage() {
        try {
            return typeof sessionStorage === 'undefined' ? null : sessionStorage;
        }
        catch {
            return null;
        }
    }
    function loadSession() {
        try {
            const raw = storage?.getItem(SESSION_KEY);
            const parsed = raw ? JSON.parse(raw) : null;
            if (parsed && typeof parsed.id === 'string' && typeof parsed.startedAt === 'number') {
                return { id: parsed.id, userId: typeof parsed.userId === 'string' ? parsed.userId : null, startedAt: parsed.startedAt };
            }
        }
        catch { /* corrupt entry: start a new anonymous session */ }
        return saveSession({ id: uuid(), userId: null, startedAt: now().getTime() });
    }
    function saveSession(info) {
        try {
            storage?.setItem(SESSION_KEY, JSON.stringify(info));
        }
        catch { /* storage full/blocked: memory only */ }
        return info;
    }
    /** A new sessionId is generated at login: whenever a signed-in user differs from the session's user. */
    function sessionFor(userId) {
        if (userId && userId !== current.userId)
            current = saveSession({ id: uuid(), userId, startedAt: now().getTime() });
        return current;
    }
    function schedule() {
        if (timer !== null || disposed)
            return;
        timer = setTimer(() => { timer = null; void flush(); }, flushIntervalMs);
    }
    function cancelTimer() {
        if (timer !== null) {
            clearTimer(timer);
            timer = null;
        }
    }
    function wait(ms) {
        return new Promise(resolve => { setTimer(resolve, ms); });
    }
    async function post(batch) {
        try {
            const response = await fetcher(endpoint, {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, keepalive: true,
                body: JSON.stringify({ events: batch }),
            });
            if (response.ok)
                return 'ok';
            return response.status >= 500 || response.status === 429 ? 'retry' : 'drop';
        }
        catch {
            return 'retry';
        }
    }
    async function sendWithRetry(batch) {
        for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
            if (attempt > 0) {
                retrying = batch;
                await wait(retryBaseMs * 2 ** (attempt - 1));
                if (retrying !== batch)
                    return; // taken over by a beacon flush meanwhile
                retrying = null;
            }
            const outcome = await post(batch);
            if (outcome === 'ok')
                return;
            if (outcome === 'drop') {
                logger.warn(`[telemetry] batch of ${batch.length} rejected by the endpoint; dropped`);
                return;
            }
        }
        logger.warn(`[telemetry] batch of ${batch.length} dropped after ${maxRetries} retries`);
    }
    async function flush() {
        cancelTimer();
        if (sending || !endpoint)
            return;
        sending = true;
        try {
            while (queue.length)
                await sendWithRetry(queue.splice(0, maxBatchSize));
        }
        finally {
            sending = false;
        }
    }
    function flushWithBeacon() {
        cancelTimer();
        const pending = [...(retrying ?? []), ...queue.splice(0)];
        retrying = null;
        if (!pending.length || !endpoint)
            return;
        for (let i = 0; i < pending.length; i += maxBatchSize) {
            const batch = pending.slice(i, i + maxBatchSize);
            const body = JSON.stringify({ events: batch });
            const sent = beacon ? beacon(endpoint, new Blob([body], { type: 'application/json' })) : false;
            if (!sent)
                void fetcher(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' }, keepalive: true, body }).catch(() => undefined);
        }
    }
    function track(eventType, properties) {
        if (disposed || !endpoint)
            return;
        const reason = rejectReason(eventType, properties);
        if (reason) {
            logger.error(`[telemetry] not sent: ${reason}`);
            return;
        }
        const userId = options.getUserId();
        const session = sessionFor(userId);
        queue.push({
            eventId: uuid(),
            timestamp: now().toISOString(),
            sessionId: session.id,
            userId,
            event_type: eventType,
            schemaVersion: TELEMETRY_SCHEMA_VERSION,
            requestId: uuid(),
            source: 'backoffice_web',
            environment: options.environment ?? 'development',
            appVersion: options.appVersion ?? 'dev',
            properties: { ...properties },
        });
        if (queue.length >= maxBatchSize)
            void flush();
        else
            schedule();
    }
    const onVisibility = () => { if (options.doc?.visibilityState === 'hidden')
        flushWithBeacon(); };
    const onPageHide = () => flushWithBeacon();
    options.doc?.addEventListener('visibilitychange', onVisibility);
    options.win?.addEventListener('pagehide', onPageHide);
    return {
        track,
        flush,
        flushWithBeacon,
        pendingCount: () => queue.length,
        session: () => ({ ...current }),
        dispose() {
            disposed = true;
            cancelTimer();
            options.doc?.removeEventListener('visibilitychange', onVisibility);
            options.win?.removeEventListener('pagehide', onPageHide);
        },
    };
}
// ---------------------------------------------------------------------------------------------------------
// Process-wide instance: views import `track` and never see the transport.
let service = null;
export function configureTelemetry(options) {
    service?.dispose();
    service = createTelemetryService(options);
    return service;
}
/** The single public tracking function of the backoffice. No-op until configureTelemetry() runs. */
export function track(eventType, properties) {
    service?.track(eventType, properties);
}
export function telemetrySession() {
    return service?.session() ?? null;
}
export function resetTelemetryForTests() {
    service?.dispose();
    service = null;
}
