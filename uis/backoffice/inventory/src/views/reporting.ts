import { PATHS, type ViewContext } from '../context.js';
import { h, UI, formatDateTime } from '../dom.js';
import { ApiError } from '../lib/http.js';
import type { PipelineRun, ReportingCurrency, ReportingOffice, WeeklyPerformance, WeeklyPerformanceEntry } from '../lib/reporting.js';
import { pageHeader } from './products.js';

/**
 * "Reporte Semanal de Desempeño por Oficina y Programa" (data-pipelines BRIEFING §1–§2) for Laura (CEO) and
 * Elena (L&D): the four KPIs of reporting.weekly_office_program_performance, read from
 * GET /reporting/weekly-office-program-performance. One table per KPI, named exactly as in the BRIEFING.
 */

type KpiField = 'total_material_cost' | 'kits_delivered_count' | 'shortage_events_count' | 'cost_variance_events_count';

export interface KpiDefinition { field: KpiField; name: string; measures: string; money: boolean }

/** BRIEFING §2 "KPIs a medir": name and "Qué mide", verbatim. */
export const KPIS: KpiDefinition[] = [
  { field: 'total_material_cost', name: 'Costo de material por oficina/programa', money: true,
    measures: 'Cuánto gastó una oficina adquiriendo material de formación o incorporación para un programa dado, durante la semana.' },
  { field: 'kits_delivered_count', name: 'Kits entregados', money: false,
    measures: 'Cuántos kits o certificados se entregaron realmente a clientes, candidatos, consultores o agentes durante la semana.' },
  { field: 'shortage_events_count', name: 'Frecuencia de escasez', money: false,
    measures: 'Cuántas veces durante la semana el stock de material de un programa cayó por debajo del mínimo configurado.' },
  { field: 'cost_variance_events_count', name: 'Frecuencia de variación de costo', money: false,
    measures: 'Cuántas veces durante la semana el costo de un proveedor de material subió de forma anómala respecto a su histórico.' },
];

const OFFICES: { office: ReportingOffice; label: string; currency: ReportingCurrency }[] = [
  { office: 'valencia', label: 'Valencia', currency: 'EUR' },
  { office: 'miami', label: 'Miami', currency: 'USD' },
];

const DAY_MS = 86_400_000;
const utcDate = (iso: string) => new Date(`${iso}T00:00:00Z`);
const isoDate = (date: Date) => date.toISOString().slice(0, 10);

export function shiftWeek(weekStart: string, weeks: number): string {
  return isoDate(new Date(utcDate(weekStart).getTime() + weeks * 7 * DAY_MS));
}

/** Monday (UTC) of the ISO week that contains `now`. */
export function currentWeekStart(now: Date = new Date()): string {
  const day = (now.getUTCDay() + 6) % 7;
  return isoDate(new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()) - day * DAY_MS));
}

/** "Semana del lunes 7 de diciembre al domingo 13 de diciembre de 2026". */
export function weekLabel(weekStart: string): string {
  const day = new Intl.DateTimeFormat('es-ES', { weekday: 'long', day: 'numeric', month: 'long', timeZone: 'UTC' });
  const year = new Intl.DateTimeFormat('es-ES', { year: 'numeric', timeZone: 'UTC' });
  const monday = utcDate(weekStart);
  const sunday = new Date(monday.getTime() + 6 * DAY_MS);
  return `Semana del ${day.format(monday)} al ${day.format(sunday)} de ${year.format(sunday)}`;
}

export function formatKpi(value: number, kpi: KpiDefinition, currency: ReportingCurrency): string {
  return kpi.money
    ? new Intl.NumberFormat('es-ES', { style: 'currency', currency }).format(value)
    : new Intl.NumberFormat('es-ES').format(value);
}

/** Orders of the shown week that exist in the inventory but not in the report (run reconciliation). */
export function missingOrders(run: PipelineRun | null, weekStart: string): number {
  const offices = run?.reconciliation?.by_office_week ?? {};
  return Object.values(offices).reduce((total, weeks) => {
    const week = weeks[weekStart];
    return total + Math.max(0, week?.inbound_gap ?? 0) + Math.max(0, week?.outbound_gap ?? 0);
  }, 0);
}

function kpiTable(kpi: KpiDefinition, entries: WeeklyPerformanceEntry[]): HTMLElement {
  const programmes = [...new Set(entries.map(e => e.programme_id))].sort();
  const value = (office: ReportingOffice, programme: string) =>
    entries.find(e => e.office === office && e.programme_id === programme);
  const cellClass = 'whitespace-nowrap px-4 py-3 text-right tabular-nums';
  const rows = programmes.map(programme => h('tr', { dataset: { programme } },
    h('th', { scope: 'row', className: 'px-4 py-3 text-left font-medium text-slate-900' }, programme),
    ...OFFICES.map(({ office, currency }) => {
      const entry = value(office, programme);
      return h('td', { className: cellClass, dataset: { office } },
        entry ? formatKpi(entry[kpi.field], kpi, currency) : h('span', { className: 'text-slate-400', title: 'Sin actividad' }, '—'));
    })));
  // Totals per office: each in its own currency, never summed across offices (BRIEFING §7).
  const totals = h('tr', { className: 'border-t-2 border-slate-300 bg-slate-50 font-semibold', dataset: { total: '' } },
    h('th', { scope: 'row', className: 'px-4 py-3 text-left' }, 'Total de la oficina'),
    ...OFFICES.map(({ office, currency }) => h('td', { className: cellClass, dataset: { office } },
      formatKpi(entries.filter(e => e.office === office).reduce((sum, e) => sum + e[kpi.field], 0), kpi, currency))));
  return h('section', { className: `mt-6 overflow-hidden ${UI.card}`, 'aria-labelledby': `kpi-${kpi.field}`, dataset: { kpi: kpi.field } },
    h('div', { className: 'border-b border-slate-200 px-4 py-3' },
      h('h2', { id: `kpi-${kpi.field}`, className: 'text-lg font-semibold' }, kpi.name),
      h('p', { className: 'mt-1 text-sm text-slate-600' }, kpi.measures)),
    h('div', { className: 'overflow-x-auto' },
      h('table', { className: 'min-w-full divide-y divide-slate-200 text-sm' },
        h('thead', { className: 'bg-slate-50 text-xs uppercase tracking-wide text-slate-600' },
          h('tr', {},
            h('th', { scope: 'col', className: 'px-4 py-3 text-left' }, 'Programa'),
            ...OFFICES.map(({ label, currency }) => h('th', { scope: 'col', className: 'px-4 py-3 text-right' },
              kpi.money ? `${label} (${currency})` : label)))),
        h('tbody', { className: 'divide-y divide-slate-100' }, ...rows, totals))));
}

function freshness(run: PipelineRun | null): HTMLElement | null {
  if (!run) return null;
  if (run.status === 'failed') {
    return h('p', { role: 'status', className: `mt-3 ${UI.warning}`, dataset: { freshness: 'failed' } },
      `La última actualización falló (${formatDateTime(run.started_at)}). Se muestran las cifras de la última actualización correcta.`);
  }
  if (run.status === 'running') {
    return h('p', { className: 'mt-3 text-sm text-slate-600', dataset: { freshness: 'running' } },
      'Hay una actualización en curso; vuelve a cargar la página en unos minutos.');
  }
  return h('p', { className: 'mt-3 text-sm text-slate-600', dataset: { freshness: 'completed' } },
    `Datos actualizados el ${formatDateTime(run.finished_at ?? run.started_at)}.`);
}

function message(text: string, state: string, alert = false): HTMLElement {
  return h('div', { role: alert ? 'alert' : 'status', className: `mt-6 ${alert ? UI.error : `${UI.card} px-4 py-8 text-center text-slate-600`}`, dataset: { state } }, text);
}

export async function renderReporting(ctx: ViewContext): Promise<void> {
  const requested = ctx.params.get('week_start');
  const content = h('div', { id: 'reporting-content', 'aria-live': 'polite' },
    h('p', { className: 'mt-6 text-slate-500', dataset: { state: 'loading' } }, 'Cargando el reporte…'));
  ctx.root.append(
    pageHeader('Dirección · Reporte semanal', 'Reporte Semanal de Desempeño por Oficina y Programa',
      'Costo de material, kits entregados y actividad de escasez de material de Valencia y Miami, por programa de formación.'),
    content);

  if (!ctx.reportingApi) {
    content.replaceChildren(message('El reporte no está disponible en esta página.', 'error', true));
    return;
  }
  const [weekly, latest] = await Promise.allSettled([
    ctx.reportingApi.weeklyPerformance(requested ?? undefined), ctx.reportingApi.latestRun()]);
  if (weekly.status === 'rejected') {
    const error = weekly.reason;
    if (error instanceof ApiError && error.status === 401) return;
    const text = error instanceof ApiError && error.status === 403
      ? 'Este reporte es solo para dirección y gerencia (rol manager o admin).'
      : error instanceof ApiError && error.status === 503
        ? 'El reporte no está disponible en este momento. Inténtalo de nuevo más tarde.'
        : `No se pudo cargar el reporte: ${error instanceof Error ? error.message : String(error)}`;
    content.replaceChildren(message(text, error instanceof ApiError && error.status === 403 ? 'forbidden' : 'error', true));
    return;
  }
  const report: WeeklyPerformance = weekly.value;
  const run: PipelineRun | null = latest.status === 'fulfilled' ? latest.value : null;

  if (!report.week_start) {
    content.replaceChildren(message('Todavía no hay ningún reporte semanal calculado. El primero estará listo el próximo lunes por la mañana.', 'never-computed'));
    return;
  }
  const week = report.week_start;
  const nav = (label: string, target: string, disabled: boolean, rel: string) => {
    const button = h('button', { type: 'button', className: UI.secondary, dataset: { weekNav: rel }, disabled }, label);
    button.addEventListener('click', () => { void ctx.navigate(`${PATHS.reporting}?week_start=${target}`); });
    return button;
  };
  const gap = missingOrders(run, week);
  const parts: (HTMLElement | null)[] = [
    h('div', { className: 'mt-6 flex flex-wrap items-center justify-between gap-3' },
      h('h2', { id: 'report-period', className: 'text-xl font-semibold text-slate-900', dataset: { weekStart: week } }, weekLabel(week)),
      h('div', { className: 'flex gap-2' },
        nav('← Semana anterior', shiftWeek(week, -1), false, 'previous'),
        nav('Semana siguiente →', shiftWeek(week, 1), shiftWeek(week, 1) > currentWeekStart(), 'next'))),
    h('p', { className: 'mt-2 text-sm text-slate-600' },
      'Valencia en euros (EUR) y Miami en dólares (USD): cada oficina se muestra en su moneda y nunca se suman entre sí. «—» = sin actividad esa semana.'),
    freshness(run),
    gap > 0 ? h('p', { role: 'note', className: `mt-2 ${UI.warning}`, dataset: { coverage: String(gap) } },
      `Aviso: ${gap} ${gap === 1 ? 'pedido registrado' : 'pedidos registrados'} en el inventario esta semana no ${gap === 1 ? 'está incluido' : 'están incluidos'} en estas cifras (por ejemplo, de productos sin programa asignado).`) : null,
    ...(report.entries.length
      ? KPIS.map(kpi => kpiTable(kpi, report.entries))
      : [message('No hubo actividad de material registrada esta semana.', 'empty')]),
  ];
  content.replaceChildren(...parts.filter((part): part is HTMLElement => part !== null));
}
