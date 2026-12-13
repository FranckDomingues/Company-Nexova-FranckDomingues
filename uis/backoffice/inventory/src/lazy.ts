import type { View } from './context.js';

/**
 * Route-level lazy loading (the native-ES-module equivalent of `React.lazy`/`next/dynamic` in this
 * HTML + TypeScript SPA): the view's module is requested with `import()` on the first navigation to the
 * route, then reused. A failed download is not cached, so the next navigation retries it.
 * See CACHING_REPORT.md for why each lazy route was chosen.
 */
export function lazyView(load: () => Promise<View>): View {
  let pending: Promise<View> | undefined;
  return async ctx => {
    pending ??= load().catch(error => {
      pending = undefined;
      throw error;
    });
    const view = await pending;
    return view(ctx);
  };
}
