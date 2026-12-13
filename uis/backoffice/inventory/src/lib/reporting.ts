/**
 * Business reporting client: the endpoints of services/reporting/ (Hito 6), over the shared authenticated
 * HTTP client (./http.ts). Types mirror services/reporting/router.py (BRIEFING §6 contract).
 */
import { createApiClient, type ApiClientOptions } from './http.js';

export type ReportingOffice = 'valencia' | 'miami';
export type ReportingCurrency = 'EUR' | 'USD';

/** One office × programme row of reporting.weekly_office_program_performance. */
export interface WeeklyPerformanceEntry {
  office: ReportingOffice;
  programme_id: string;
  total_material_cost: number;
  kits_delivered_count: number;
  shortage_events_count: number;
  cost_variance_events_count: number;
  currency: ReportingCurrency;
}

/** GET /reporting/weekly-office-program-performance. `week_start` is null when nothing was computed yet. */
export interface WeeklyPerformance {
  week_start: string | null;
  entries: WeeklyPerformanceEntry[];
}

export interface OfficeWeekReconciliation {
  inbound_gap?: number;
  outbound_gap?: number;
}

/** GET /reporting/pipeline-runs/latest (only the fields the dashboard shows). */
export interface PipelineRun {
  run_id: string;
  status: 'running' | 'completed' | 'failed';
  started_at: string;
  finished_at: string | null;
  window_start: string;
  window_end: string;
  reconciliation: { status?: string; by_office_week?: Record<string, Record<string, OfficeWeekReconciliation>> } | null;
}

export interface ReportingApi {
  weeklyPerformance(weekStart?: string): Promise<WeeklyPerformance>;
  /** null when the pipeline has never run (HTTP 404). */
  latestRun(): Promise<PipelineRun | null>;
}

export function createReportingApi(options: ApiClientOptions): ReportingApi {
  const { request } = createApiClient(options);
  return {
    weeklyPerformance: weekStart => request<WeeklyPerformance>('GET',
      `/reporting/weekly-office-program-performance${weekStart ? `?week_start=${encodeURIComponent(weekStart)}` : ''}`),
    latestRun: async () => {
      try {
        return await request<PipelineRun>('GET', '/reporting/pipeline-runs/latest');
      } catch (error) {
        if ((error as { status?: number }).status === 404) return null;
        throw error;
      }
    },
  };
}
