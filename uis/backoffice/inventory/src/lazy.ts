import type { View } from './context.js';
import { track } from './services/telemetry.js';

export type LazyViewName = 'inbound_order' | 'outbound_order' | 'order_history' | 'profile' | 'change_password';

/**
 * Route-level lazy loading (the native-ES-module equivalent of `React.lazy`/`next/dynamic` in this
 * HTML + TypeScript SPA): the view's module is requested with `import()` on the first navigation to the
 * route, then reused. A failed download is not cached, so the next navigation retries it.
 * See CACHING_REPORT.md for why each lazy route was chosen.
 */
export function lazyView(load: () => Promise<View>, name?: LazyViewName): View {
  let pending: Promise<View> | undefined;
  let failures = 0;
  return async ctx => {
    pending ??= load().catch(error => {
      pending = undefined;
      failures += 1;
      // view_chunk_load_failed: a missing chunk after a deploy blocks this view for every operator.
      if (name) track('view_chunk_load_failed', { view: name, failures_in_session: failures, network_online: typeof navigator === 'undefined' ? true : navigator.onLine });
      throw error;
    });
    const view = await pending;
    return view(ctx);
  };
}
