/** Task 08: TelemetryService behaviour — envelope, allowlist guard, batching, retries, beacon flush, session. */
import { createTelemetryService, rejectReason, type TelemetryEvent, type TelemetryOptions } from '../src/services/telemetry';

const USER = 'd67bdd0d-dd09-49c9-9fc3-8aac1130217d';
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const PAGE = { route_section: 'products', previous_section: null, ui_language: 'es', viewport_class: 'desktop' };

interface Harness {
  service: ReturnType<typeof createTelemetryService>;
  posts: TelemetryEvent[][];
  statuses: (number | 'network-error')[];
  timers: { fn: () => void; ms: number }[];
  beacons: string[];
  logger: { warn: jest.Mock; error: jest.Mock };
  runTimers(): Promise<void>;
}

function harness(overrides: Partial<TelemetryOptions> = {}, statuses: (number | 'network-error')[] = []): Harness {
  const posts: TelemetryEvent[][] = [];
  const timers: { fn: () => void; ms: number }[] = [];
  const beacons: string[] = [];
  const logger = { warn: jest.fn(), error: jest.fn() };
  let n = 0;
  const fetcher = jest.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
    posts.push((JSON.parse(String(init?.body)) as { events: TelemetryEvent[] }).events);
    const status = statuses.length ? statuses.shift()! : 200;
    if (status === 'network-error') throw new TypeError('Failed to fetch');
    return new Response(JSON.stringify({ received: 1 }), { status });
  });
  const service = createTelemetryService({
    endpoint: '/telemetry/events',
    getUserId: () => USER,
    environment: 'test',
    appVersion: '1.2.3',
    fetcher: fetcher as unknown as typeof fetch,
    sendBeacon: (_url, data) => { const reader = new FileReader(); reader.onload = () => beacons.push(String(reader.result)); reader.readAsText(data); return true; },
    storage: null,
    uuid: () => `00000000-0000-4000-8000-${String(++n).padStart(12, '0')}`,
    setTimer: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimer: () => undefined,
    logger,
    ...overrides,
  });
  return {
    service, posts, statuses, timers, beacons, logger,
    async runTimers() {
      while (timers.length) { timers.shift()!.fn(); for (let i = 0; i < 5; i++) await Promise.resolve(); await new Promise(r => setTimeout(r, 0)); }
    },
  };
}

describe('TelemetryService', () => {
  it('adds the full envelope; callers only pass event_type and allowlisted properties', async () => {
    const h = harness();
    h.service.track('page_viewed', PAGE);
    await h.service.flush();
    const [event] = h.posts[0];
    expect(Object.keys(event).sort()).toEqual(['appVersion', 'environment', 'eventId', 'event_type', 'properties', 'requestId', 'schemaVersion', 'sessionId', 'source', 'timestamp', 'userId'].sort());
    expect(event).toMatchObject({ event_type: 'page_viewed', userId: USER, source: 'backoffice_web', environment: 'test', appVersion: '1.2.3', schemaVersion: '1.0.0', properties: PAGE });
    expect(event.eventId).toMatch(UUID_RE);
    expect(event.requestId).not.toBe(event.eventId);
    expect(new Date(event.timestamp).toISOString()).toBe(event.timestamp);
  });

  it('never sends unknown events, extra keys, missing keys, nulls in non-nullable keys or e-mail-like values', async () => {
    const h = harness();
    h.service.track('made_up_event', {});
    h.service.track('page_viewed', { ...PAGE, email: 'x' });
    h.service.track('page_viewed', { route_section: 'products' });
    h.service.track('page_viewed', { ...PAGE, route_section: null });
    h.service.track('page_viewed', { ...PAGE, ui_language: 'elena@nexova.example' });
    expect(h.service.pendingCount()).toBe(0);
    expect(h.logger.error).toHaveBeenCalledTimes(5);
    for (const [message] of h.logger.error.mock.calls) expect(message).not.toContain('elena@');
    expect(rejectReason('page_viewed', PAGE)).toBeNull();
  });

  it('queues locally and flushes once after the 10 s debounce', async () => {
    const h = harness();
    h.service.track('page_viewed', PAGE);
    h.service.track('page_viewed', { ...PAGE, route_section: 'inbound', previous_section: 'products' });
    expect(h.posts).toHaveLength(0);
    expect(h.timers.map(t => t.ms)).toEqual([10_000]); // one timer for the whole batch
    await h.runTimers();
    expect(h.posts).toHaveLength(1);
    expect(h.posts[0]).toHaveLength(2);
    expect(h.service.pendingCount()).toBe(0);
  });

  it('sends immediately when the queue reaches 20 events', async () => {
    const h = harness();
    for (let i = 0; i < 20; i++) h.service.track('page_viewed', PAGE);
    await new Promise(r => setTimeout(r, 0));
    expect(h.posts).toHaveLength(1);
    expect(h.posts[0]).toHaveLength(20);
  });

  it('retries network errors and 5xx with exponential backoff (1 s, 2 s, 4 s), then drops', async () => {
    const h = harness({}, ['network-error', 503, 500, 502]);
    h.service.track('page_viewed', PAGE);
    const flushing = h.service.flush();
    await h.runTimers();
    await flushing;
    expect(h.posts).toHaveLength(4); // 1 attempt + 3 retries
    expect(h.logger.warn).toHaveBeenCalledWith(expect.stringContaining('dropped after 3 retries'));
  });

  it('succeeds on a retry without dropping the batch', async () => {
    const h = harness({}, [500, 200]);
    h.service.track('page_viewed', PAGE);
    const flushing = h.service.flush();
    await h.runTimers();
    await flushing;
    expect(h.posts).toHaveLength(2);
    expect(h.logger.warn).not.toHaveBeenCalled();
  });

  it('uses 1 s, 2 s and 4 s between attempts', async () => {
    const seen: number[] = [];
    const h = harness({ setTimer: (fn, ms) => { seen.push(ms); setTimeout(fn, 0); return 0; } }, [500, 500, 500, 500]);
    h.service.track('page_viewed', PAGE);
    await h.service.flush();
    expect(seen.filter(ms => ms !== 10_000)).toEqual([1_000, 2_000, 4_000]);
  });

  it('does not retry a 4xx: the batch itself is invalid', async () => {
    const h = harness({}, [422]);
    h.service.track('page_viewed', PAGE);
    await h.service.flush();
    expect(h.posts).toHaveLength(1);
    expect(h.logger.warn).toHaveBeenCalledWith(expect.stringContaining('rejected by the endpoint'));
  });

  it('flushes pending events with sendBeacon when the tab is hidden or the page closes', async () => {
    const listeners: Record<string, () => void> = {};
    const doc = { visibilityState: 'visible' as DocumentVisibilityState, addEventListener: (t: string, fn: () => void) => { listeners[t] = fn; }, removeEventListener: jest.fn() };
    const win = { addEventListener: (t: string, fn: () => void) => { listeners[t] = fn; }, removeEventListener: jest.fn() };
    const h = harness({ doc: doc as unknown as Document, win: win as unknown as Window });
    h.service.track('page_viewed', PAGE);
    doc.visibilityState = 'hidden';
    listeners.visibilitychange();
    h.service.track('session_ended', { session_duration_s: 30, route_section: 'products' });
    listeners.pagehide();
    await new Promise(r => setTimeout(r, 20));
    expect(h.beacons.map(b => (JSON.parse(b) as { events: TelemetryEvent[] }).events.map(e => e.event_type))).toEqual([['page_viewed'], ['session_ended']]);
    expect(h.posts).toHaveLength(0);
  });

  it('keeps one sessionId per login and rotates it when another user signs in', async () => {
    let user: string | null = null;
    const store = new Map<string, string>();
    const storage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => { store.set(k, v); } };
    const h = harness({ getUserId: () => user, storage });
    h.service.track('page_viewed', PAGE);
    const anonymous = h.service.session().id;
    user = USER;
    h.service.track('page_viewed', PAGE);
    h.service.track('page_viewed', PAGE);
    const signedIn = h.service.session().id;
    user = '11111111-2222-4333-8444-555555555555';
    h.service.track('page_viewed', PAGE);
    await h.service.flush();
    const ids = h.posts[0].map(e => e.sessionId);
    expect(ids).toEqual([anonymous, signedIn, signedIn, h.service.session().id]);
    expect(new Set(ids).size).toBe(3);
    expect(h.posts[0][0].userId).toBeNull();
    expect(JSON.parse(store.get('nexova.telemetry.session')!)).toMatchObject({ userId: '11111111-2222-4333-8444-555555555555' });
  });

  it('is disabled (no-op) when the endpoint is not configured', async () => {
    const h = harness({ endpoint: '' });
    h.service.track('page_viewed', PAGE);
    await h.service.flush();
    expect(h.service.pendingCount()).toBe(0);
    expect(h.posts).toHaveLength(0);
  });
});
