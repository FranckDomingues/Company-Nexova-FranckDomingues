/** Hito 6, Parte 3 — business dashboard: the four BRIEFING KPIs from GET /reporting/weekly-office-program-performance. */
import { PATHS } from '../src/context';
import { KPIS, currentWeekStart, missingOrders, shiftWeek, weekLabel } from '../src/views/reporting';
import { $, defaultBackend, mountApp } from './helpers';

const WEEK = {
  week_start: '2026-12-07',
  entries: [
    { office: 'miami', programme_id: 'ventas-b2b', total_material_cost: 323.6, kits_delivered_count: 2, shortage_events_count: 0, cost_variance_events_count: 0, currency: 'USD' },
    { office: 'valencia', programme_id: 'liderazgo-basico', total_material_cost: 62.5, kits_delivered_count: 1, shortage_events_count: 1, cost_variance_events_count: 0, currency: 'EUR' },
    { office: 'valencia', programme_id: 'ventas-b2b', total_material_cost: 572.5, kits_delivered_count: 4, shortage_events_count: 1, cost_variance_events_count: 1, currency: 'EUR' },
  ],
};
const RUN = {
  run_id: '3c112e86-2e9d-4ce7-b568-042a4e26710b', status: 'completed', started_at: '2026-12-13T12:44:29.105163Z',
  finished_at: '2026-12-13T12:44:37.286084Z', window_start: '2026-11-30', window_end: '2026-12-14',
  reconciliation: { status: 'gap', by_office_week: { valencia: { '2026-12-07': { inbound_gap: 1, outbound_gap: 0 } } } },
};

type Reply = { status?: number; body?: unknown };
function backend(weekly: Reply = { body: WEEK }, latest: Reply = { body: RUN }) {
  return defaultBackend({
    'GET /reporting/weekly-office-program-performance': () => weekly,
    'GET /reporting/pipeline-runs/latest': () => latest,
  });
}
const section = (field: string) => $(`section[data-kpi="${field}"]`);
const cell = (field: string, programme: string, office: string) =>
  section(field).querySelector(`tr[data-programme="${programme}"] td[data-office="${office}"]`)!.textContent!.replace(/\s/g, ' ');
const total = (field: string, office: string) =>
  section(field).querySelector(`tr[data-total] td[data-office="${office}"]`)!.textContent!.replace(/\s/g, ' ');

describe('weekly business report (/backoffice/inventory/reporting)', () => {
  it('shows one table per BRIEFING KPI, named exactly as in the BRIEFING, from the reporting endpoint', async () => {
    const { calls } = await mountApp(PATHS.reporting, { handler: backend() });
    const kpiCalls = calls.filter(c => new URL(c.url).pathname.startsWith('/reporting/'));
    expect(kpiCalls.map(c => `${c.method} ${new URL(c.url).pathname}${new URL(c.url).search}`).sort())
      .toEqual(['GET /reporting/pipeline-runs/latest', 'GET /reporting/weekly-office-program-performance']);
    expect(kpiCalls.every(c => c.headers.Authorization === 'Bearer header.payload.signature')).toBe(true);
    expect([...document.querySelectorAll('section[data-kpi] h2')].map(e => e.textContent)).toEqual([
      'Costo de material por oficina/programa', 'Kits entregados', 'Frecuencia de escasez', 'Frecuencia de variación de costo']);
    expect(document.querySelector('h1')!.textContent).toBe('Reporte Semanal de Desempeño por Oficina y Programa');
    expect(document.title).toBe('Reporte semanal · Nexova Backoffice');
  });

  it('labels the period the data covers (the ISO week, Monday to Sunday)', async () => {
    await mountApp(PATHS.reporting, { handler: backend() });
    expect($('#report-period').textContent).toBe('Semana del lunes, 7 de diciembre al domingo, 13 de diciembre de 2026');
    expect($('#report-period').dataset.weekStart).toBe('2026-12-07');
    expect(document.querySelector('[data-freshness="completed"]')!.textContent).toMatch(/^Datos actualizados el .*2026/);
  });

  it('shows each office in its own currency and never adds EUR and USD together', async () => {
    await mountApp(PATHS.reporting, { handler: backend() });
    expect(cell('total_material_cost', 'ventas-b2b', 'valencia')).toBe('572,50 €');
    expect(cell('total_material_cost', 'ventas-b2b', 'miami')).toBe('323,60 US$');
    expect(total('total_material_cost', 'valencia')).toBe('635,00 €');   // 572.50 + 62.50, both EUR
    expect(total('total_material_cost', 'miami')).toBe('323,60 US$');
    expect(section('total_material_cost').querySelector('thead')!.textContent).toContain('Valencia (EUR)');
    expect(cell('kits_delivered_count', 'ventas-b2b', 'valencia')).toBe('4');
    expect(total('kits_delivered_count', 'valencia')).toBe('5');
    expect(cell('shortage_events_count', 'liderazgo-basico', 'miami')).toBe('—');  // no activity, not a zero
    expect(total('cost_variance_events_count', 'valencia')).toBe('1');
  });

  it('warns when inventory orders of the week are missing from the figures (run reconciliation)', async () => {
    await mountApp(PATHS.reporting, { handler: backend() });
    expect(document.querySelector('[data-coverage]')!.textContent)
      .toBe('Aviso: 1 pedido registrado en el inventario esta semana no está incluido en estas cifras (por ejemplo, de productos sin programa asignado).');
  });

  it('asks for the chosen week and moves between weeks', async () => {
    const { calls } = await mountApp(`${PATHS.reporting}?week_start=2026-11-30`, {
      handler: backend({ body: { week_start: '2026-11-30', entries: [] } }) });
    expect(calls.some(c => c.url === 'http://api.test/reporting/weekly-office-program-performance?week_start=2026-11-30')).toBe(true);
    expect(document.querySelector('[data-state="empty"]')!.textContent).toBe('No hubo actividad de material registrada esta semana.');
    expect(document.querySelector('[data-coverage]')).toBeNull();
    ($('[data-week-nav="previous"]') as HTMLButtonElement).click();
    await new Promise(r => setTimeout(r, 0));
    expect(window.location.search).toBe('?week_start=2026-11-23');
  });

  it('explains a failed update, a report that was never computed, a missing role and an outage in plain words', async () => {
    await mountApp(PATHS.reporting, { handler: backend(undefined, { body: { ...RUN, status: 'failed', finished_at: null } }) });
    expect(document.querySelector('[data-freshness="failed"]')!.textContent).toContain('La última actualización falló');

    await mountApp(PATHS.reporting, { handler: backend({ body: { week_start: null, entries: [] } }, { status: 404, body: { detail: 'The pipeline has not run yet' } }) });
    expect(document.querySelector('[data-state="never-computed"]')).toBeTruthy();

    await mountApp(PATHS.reporting, { handler: backend({ status: 403, body: { detail: 'Insufficient permissions' } }) });
    expect(document.querySelector('[data-state="forbidden"]')!.textContent).toBe('Este reporte es solo para dirección y gerencia (rol manager o admin).');

    await mountApp(PATHS.reporting, { handler: backend({ status: 503, body: { detail: 'Reporting storage unavailable' } }) });
    expect(document.querySelector('[data-state="error"]')!.textContent).toBe('El reporte no está disponible en este momento. Inténtalo de nuevo más tarde.');
  });
});

describe('reporting helpers', () => {
  it('computes weeks in UTC', () => {
    expect(shiftWeek('2026-12-07', -1)).toBe('2026-11-30');
    expect(shiftWeek('2026-12-28', 1)).toBe('2027-01-04');
    expect(currentWeekStart(new Date('2026-12-13T23:59:00Z'))).toBe('2026-12-07');  // Sunday
    expect(currentWeekStart(new Date('2026-12-14T00:00:00Z'))).toBe('2026-12-14');  // Monday
    expect(weekLabel('2026-12-28')).toBe('Semana del lunes, 28 de diciembre al domingo, 3 de enero de 2027');
  });

  it('counts only the positive gaps of the shown week', () => {
    const run = { ...RUN, reconciliation: { by_office_week: {
      valencia: { '2026-12-07': { inbound_gap: 2, outbound_gap: -1 } }, miami: { '2026-11-30': { inbound_gap: 5 } } } } };
    expect(missingOrders(run as never, '2026-12-07')).toBe(2);
    expect(missingOrders(null, '2026-12-07')).toBe(0);
    expect(KPIS).toHaveLength(4);
  });
});
