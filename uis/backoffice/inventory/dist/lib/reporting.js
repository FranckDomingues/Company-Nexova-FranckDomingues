/**
 * Business reporting client: the endpoints of services/reporting/ (Hito 6), over the shared authenticated
 * HTTP client (./http.ts). Types mirror services/reporting/router.py (BRIEFING §6 contract).
 */
import { createApiClient } from './http.js';
export function createReportingApi(options) {
    const { request } = createApiClient(options);
    return {
        weeklyPerformance: weekStart => request('GET', `/reporting/weekly-office-program-performance${weekStart ? `?week_start=${encodeURIComponent(weekStart)}` : ''}`),
        latestRun: async () => {
            try {
                return await request('GET', '/reporting/pipeline-runs/latest');
            }
            catch (error) {
                if (error.status === 404)
                    return null;
                throw error;
            }
        },
    };
}
