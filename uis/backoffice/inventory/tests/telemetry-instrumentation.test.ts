/**
 * Task 08: every view emits through track() of the TelemetryService, and every emitted event validates
 * against docs/telemetry/event-schemas.json (envelope + per-event allowlist).
 */
import { readFileSync, readdirSync, statSync } from 'fs';
import { join } from 'path';
import * as Ajv from 'ajv';
import { $, ASSETS, defaultBackend, mountApp, setValue, submit, USER_UUID } from './helpers';
import { configureTelemetry, resetTelemetryForTests, type TelemetryEvent, type TelemetryService } from '../src/services/telemetry';
import { resetInstrumentationForTests } from '../src/services/instrumentation';

const schema = JSON.parse(readFileSync(join(__dirname, '../../../../docs/telemetry/event-schemas.json'), 'utf8')) as object;
const validate = new Ajv({ allErrors: true }).compile(schema);

let service: TelemetryService;
let sent: TelemetryEvent[];

beforeEach(() => {
  sent = [];
  resetInstrumentationForTests();
  service = configureTelemetry({
    endpoint: 'http://api.test/telemetry/events',
    getUserId: () => USER_UUID,
    environment: 'test',
    appVersion: 'test',
    storage: null,
    setTimer: () => 0,
    clearTimer: () => undefined,
    fetcher: (async (_url: RequestInfo | URL, init?: RequestInit) => {
      sent.push(...(JSON.parse(String(init?.body)) as { events: TelemetryEvent[] }).events);
      return new Response('{"received":1}', { status: 200 });
    }) as typeof fetch,
  });
});
afterEach(() => resetTelemetryForTests());

async function emitted(): Promise<TelemetryEvent[]> {
  await service.flush();
  for (const event of sent) {
    const ok = validate(event);
    if (!ok) throw new Error(`${event.event_type} does not match the schema: ${JSON.stringify(validate.errors)}`);
  }
  return sent;
}
const types = (events: TelemetryEvent[]) => events.map(e => e.event_type);
const find = (events: TelemetryEvent[], type: string) => events.find(e => e.event_type === type)!;

describe('backoffice instrumentation', () => {
  it('page_viewed per route, with the internal user id and no PII', async () => {
    await mountApp('/backoffice/inventory/products');
    const events = await emitted();
    expect(find(events, 'page_viewed').properties).toMatchObject({ route_section: 'products', previous_section: null });
    for (const event of events) {
      expect(event.userId).toBe(USER_UUID);
      expect(JSON.stringify(event)).not.toContain('ops@nexova.example');
    }
  });

  it('inbound: form funnel + inbound_order_created; kit_cost_variance_detected when the API flags the cost', async () => {
    await mountApp('/backoffice/inventory/orders/inbound?asset_id=1', { handler: defaultBackend({
      'POST /inventory/orders/inbound': call => ({ status: 201, body: { id: 77, ...(call.body as object), supplier: 'Imprenta Turia', currency: 'EUR',
        created_at: '2026-12-12T10:00:00Z', user_uuid: USER_UUID, stock_after: 17,
        cost_variance: { baseline_unit_cost_minor: 1250, baseline_sample_size: 3, variance_pct: 16, threshold_pct: 10, direction: 'increase' } } }),
    }) });
    setValue('#quantity', '5');
    setValue('#supplier_id', '4', 'change');
    setValue('#unit_cost', '14,50');
    await submit('#inbound-form');
    const events = await emitted();
    expect(types(events)).toEqual(expect.arrayContaining(['order_form_started', 'inbound_order_created', 'kit_cost_variance_detected']));
    expect(find(events, 'inbound_order_created').properties).toEqual({
      office: 'valencia', product_id: 1, product_category: 'onboarding_equipment', programme_id: 'onboarding-soporte', quantity: 5,
      currency: 'EUR', order_id: 77, supplier_id: 4, unit_cost_minor: 1450, total_cost_minor: 7250, stock_after: 17,
    });
    expect(find(events, 'kit_cost_variance_detected').properties).toMatchObject({ variance_pct: 16, baseline_unit_cost_minor: 1250, direction: 'increase' });
    expect(types(events)).not.toContain('order_form_abandoned');
  });

  it('inbound: no variance event when the API returns cost_variance=null; validation failures are tracked by field name', async () => {
    await mountApp('/backoffice/inventory/orders/inbound?asset_id=1');
    setValue('#quantity', '0');
    await submit('#inbound-form');
    setValue('#quantity', '2');
    setValue('#supplier_id', '7', 'change');
    setValue('#unit_cost', '9,99');
    await submit('#inbound-form');
    const events = await emitted();
    expect(find(events, 'form_validation_failed').properties).toEqual({ form: 'inbound_order', failed_fields: ['quantity', 'supplier_id', 'unit_cost_minor'], product_id: 1 });
    expect(types(events)).toContain('inbound_order_created');
    expect(types(events)).not.toContain('kit_cost_variance_detected');
  });

  it('inbound: an API rejection becomes inbound_order_rejected (reason, never values)', async () => {
    await mountApp('/backoffice/inventory/orders/inbound?asset_id=1', { handler: defaultBackend({
      'POST /inventory/orders/inbound': () => ({ status: 422, body: { detail: 'Supplier not found or not active' } }),
    }) });
    setValue('#quantity', '2');
    setValue('#supplier_id', '4', 'change');
    setValue('#unit_cost', '1');
    await submit('#inbound-form');
    const events = await emitted();
    expect(find(events, 'inbound_order_rejected').properties).toEqual({ office: 'valencia', product_id: 1, rejection_reason: 'supplier_unavailable', failed_fields: ['supplier_id'], http_status: 422 });
  });

  it('outbound: outbound_order_created + stock_threshold_triggered when the API reports the crossing', async () => {
    await mountApp('/backoffice/inventory/orders/outbound?asset_id=1');
    setValue('#exit_type', 'consumption', 'change');
    setValue('#recipient_type', 'consultant', 'change');
    setValue('#quantity', '8'); // 12 → 4 crosses min_stock 5
    await submit('#outbound-form');
    const events = await emitted();
    expect(find(events, 'outbound_order_created').properties).toMatchObject({ recipient_type: 'consultant', exit_type: 'consumption', stock_after: 4, currency: 'EUR' });
    expect(find(events, 'stock_threshold_triggered').properties).toMatchObject({ stock_before: 12, stock_after: 4, threshold: 5, is_depleted: false, trigger_reason: 'outbound_order', trigger_order_id: 98 });
  });

  it('outbound: no threshold event when stock stays above the minimum; 400 → outbound_order_rejected', async () => {
    await mountApp('/backoffice/inventory/orders/outbound?asset_id=1', { handler: defaultBackend({
      'POST /inventory/orders/outbound': () => ({ status: 400, body: { detail: "Insufficient stock for asset 'Portátil'. Available: 12, requested: 20." } }),
    }) });
    setValue('#exit_type', 'consumption', 'change');
    setValue('#recipient_type', 'client', 'change');
    setValue('#quantity', '20');
    await submit('#outbound-form');
    const events = await emitted();
    expect(types(events)).not.toContain('stock_threshold_triggered');
    expect(find(events, 'outbound_order_rejected').properties).toMatchObject({ rejection_reason: 'insufficient_stock', requested_quantity: 20, available_stock: 12, http_status: 400 });
  });

  it('"Ajustar stock": the API 405 becomes direct_stock_edit_rejected and the operator sees why', async () => {
    const rejection = {
      detail: 'El stock no se edita directamente: registra una entrada o una salida.', code: 'direct_stock_edit_rejected',
      product: { id: 3, office: 'Valencia', category: 'onboarding_equipment', programme_id: 'onboarding-soporte', currency: 'EUR' },
      attempted_fields: ['current_stock'], attempted_value: 10,
    };
    const { calls } = await mountApp('/backoffice/inventory/products', { handler: defaultBackend({
      'PATCH /inventory/products/3': () => ({ status: 405, body: rejection }),
    }) });
    (document.querySelectorAll('[data-action="adjust-stock"]')[1] as HTMLButtonElement).click();
    setValue('#adjust-stock-value', '10');
    await submit('#adjust-stock-form');
    expect(calls.find(c => c.method === 'PATCH')!.body).toEqual({ current_stock: 10 });
    expect($('[data-state="direct-edit-rejected"]').textContent).toContain('registra una entrada o una salida');
    const events = await emitted();
    expect(find(events, 'direct_stock_edit_rejected').properties).toMatchObject({ office: 'valencia', product_id: 3, attempted_fields: ['current_stock'], rejection_status: 405, quantity: 10, user_role: 'user' });
  });

  it('leaving a half-filled form emits order_form_abandoned with the last field and the exit reason', async () => {
    const { app } = await mountApp('/backoffice/inventory/orders/outbound?asset_id=1');
    setValue('#quantity', '3');
    await app.navigate('/backoffice/inventory/products');
    const events = await emitted();
    expect(find(events, 'order_form_abandoned').properties).toMatchObject({ form: 'outbound_order', last_field: 'quantity', exit_reason: 'navigated_away', had_validation_error: false });
  });

  it('a 5xx from the API is reported as api_request_failed with the route template', async () => {
    await mountApp('/backoffice/inventory/products', { handler: defaultBackend({ 'GET /inventory/products': () => ({ status: 503, body: { detail: 'down' } }) }) });
    const events = await emitted();
    expect(find(events, 'api_request_failed').properties).toMatchObject({ route_template: '/inventory/products', http_method: 'GET', http_status: 503, failure_kind: 'server_error' });
  });

  it('no module outside src/services posts to the telemetry endpoint', () => {
    const files: string[] = [];
    const walk = (dir: string) => { for (const name of readdirSync(dir)) { const p = join(dir, name); if (statSync(p).isDirectory()) walk(p); else if (p.endsWith('.ts')) files.push(p); } };
    walk(join(__dirname, '../src'));
    const offenders = files.filter(f => !f.includes(`${join('src', 'services')}`) && /telemetry\/events|sendBeacon/.test(readFileSync(f, 'utf8')));
    expect(offenders).toEqual([]);
    expect(ASSETS.length).toBeGreaterThan(0);
  });
});
