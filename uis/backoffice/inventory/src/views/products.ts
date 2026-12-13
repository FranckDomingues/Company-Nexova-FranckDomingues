import type { ViewContext } from '../context.js';
import { PATHS } from '../context.js';
import { h, UI } from '../dom.js';
import { ApiError, type Asset, type DirectStockEditRejected } from '../lib/inventory.js';
import { LOW_STOCK_THRESHOLD, STOCK_LEVEL_META, stockLevel } from '../stock.js';
import { TERMS, categoryLabel } from '../terms.js';
import { officeCurrency, officeKey } from '../services/instrumentation.js';
import { track } from '../services/telemetry.js';

export function stockBadge(currentStock: number, threshold?: number): HTMLSpanElement {
  const level = stockLevel(currentStock, threshold);
  const meta = STOCK_LEVEL_META[level];
  return h('span', { className: `inline-flex rounded-full px-2.5 py-1 text-xs font-semibold ${meta.badgeClass}`, dataset: { stockLevel: level } }, meta.label);
}

export function pageHeader(eyebrow: string, title: string, description: string): HTMLElement {
  return h('div', {},
    h('p', { className: 'text-sm font-semibold uppercase tracking-wider text-sky-700' }, eyebrow),
    h('h1', { className: 'mt-1 text-3xl font-bold tracking-tight' }, title),
    h('p', { className: 'mt-2 max-w-2xl text-slate-600' }, description));
}

function isDirectEditRejection(payload: unknown): payload is DirectStockEditRejected {
  return !!payload && typeof payload === 'object' && (payload as { code?: unknown }).code === 'direct_stock_edit_rejected';
}

/** direct_stock_edit_rejected: the API detected and refused the edit; the backoffice reports it via track(). */
export function trackDirectEditRejection(rejection: DirectStockEditRejected, role: string | undefined): void {
  const product = rejection.product;
  if (role !== 'admin' && role !== 'manager' && role !== 'user') return;
  track('direct_stock_edit_rejected', {
    office: product ? officeKey(product.office) : null,
    product_id: product?.id ?? null,
    product_category: product?.category ?? null,
    programme_id: product?.programme_id ?? null,
    quantity: rejection.attempted_value,
    currency: product ? officeCurrency(product.office) : null,
    target_resolved: product !== null,
    http_method: 'PATCH',
    route_template: '/inventory/products/{asset_id}',
    attempted_fields: rejection.attempted_fields,
    rejection_status: 405,
    user_role: role,
  });
}

function productRow(asset: Asset, onAdjust: (asset: Asset) => void): HTMLTableRowElement {
  const level = stockLevel(asset.current_stock, asset.min_stock);
  const query = `?asset_id=${encodeURIComponent(String(asset.id))}`;
  return h('tr', { dataset: { assetId: String(asset.id), stockLevel: level }, className: level === 'out' ? 'bg-rose-50/40' : '' },
    h('td', { className: 'px-4 py-4' },
      h('div', { className: 'font-semibold text-slate-900' }, asset.name),
      h('div', { className: 'mt-1 font-mono text-xs text-slate-500' }, asset.sku)),
    h('td', { className: 'px-4 py-4' },
      h('div', {}, categoryLabel(asset.category)),
      h('div', { className: 'mt-1 font-mono text-xs text-slate-500', dataset: { programme: asset.programme_id ?? '' } }, asset.programme_id ?? 'sin programa')),
    h('td', { className: 'whitespace-nowrap px-4 py-4' }, asset.office),
    h('td', { className: 'whitespace-nowrap px-4 py-4' },
      h('div', { className: 'flex items-center gap-2' },
        h('span', { className: 'text-lg font-bold tabular-nums', dataset: { currentStock: String(asset.current_stock) } }, asset.current_stock),
        stockBadge(asset.current_stock, asset.min_stock))),
    h('td', { className: 'whitespace-nowrap px-4 py-4' },
      h('div', { className: 'flex flex-wrap gap-2' },
        h('a', { href: `${PATHS.inbound}${query}`, 'data-link': true, className: UI.secondary, 'aria-label': `${TERMS.registerInbound}: ${asset.name} (${asset.sku})`, dataset: { action: 'inbound' } }, `↓ ${TERMS.registerInbound}`),
        h('a', { href: `${PATHS.outbound}${query}`, 'data-link': true, className: UI.secondary, 'aria-label': `${TERMS.registerOutbound}: ${asset.name} (${asset.sku})`, dataset: { action: 'outbound' } }, `↑ ${TERMS.registerOutbound}`),
        h('button', { type: 'button', className: UI.secondary, 'aria-label': `${TERMS.adjustStock}: ${asset.name} (${asset.sku})`, dataset: { action: 'adjust-stock' }, onClick: () => onAdjust(asset) }, `✎ ${TERMS.adjustStock}`))),
  );
}

export async function renderProducts(ctx: ViewContext): Promise<void> {
  const status = h('div', { id: 'products-status', 'aria-live': 'polite', className: 'mt-5' });
  const body = h('tbody', { id: 'product-rows', className: 'divide-y divide-slate-100' });
  const table = h('section', { className: `mt-5 overflow-hidden ${UI.card}`, 'aria-labelledby': 'products-title' },
    h('h2', { id: 'products-title', className: 'sr-only' }, TERMS.assets),
    h('div', { className: 'overflow-x-auto' },
      h('table', { className: 'min-w-full divide-y divide-slate-200 text-left text-sm' },
        h('thead', { className: 'bg-slate-50 text-xs uppercase tracking-wide text-slate-600' },
          h('tr', {}, ...[`${TERMS.asset} / ${TERMS.sku}`, `Categoría / ${TERMS.programme}`, TERMS.office, TERMS.currentStock, 'Acciones'].map(label => h('th', { scope: 'col', className: 'px-4 py-3' }, label)))),
        body)));
  const legend = h('p', { className: 'mt-4 text-xs text-slate-500' },
    `Indicadores: “Sin stock” = 0 unidades · “Stock bajo” = hasta el stock mínimo del producto (${LOW_STOCK_THRESHOLD} por defecto) · “Disponible” = por encima. El stock se calcula como entradas − salidas y solo cambia con órdenes.`);
  ctx.root.append(
    h('div', { className: 'flex flex-wrap items-end justify-between gap-4' },
      pageHeader('Operaciones · L&D y RRHH', 'Activos en inventario', 'Kits de formación, certificaciones y equipos de incorporación de las oficinas de Valencia y Miami con su stock actual.'),
      h('div', { className: 'flex gap-2' },
        h('a', { href: PATHS.inbound, 'data-link': true, className: UI.primary + ' inline-flex items-center' }, `+ ${TERMS.registerInbound}`))),
    status, table, legend);

  /** "Ajustar stock": the API never accepts a direct edit; the rejection is explained and tracked. */
  function openAdjust(asset: Asset): void {
    const input = h('input', { id: 'adjust-stock-value', name: 'current_stock', type: 'number', inputmode: 'numeric', min: '0', step: '1', required: true, className: UI.input, value: String(asset.current_stock) });
    const submit = h('button', { type: 'submit', className: UI.primary }, 'Guardar stock');
    const cancel = h('button', { type: 'button', className: 'ml-3 min-h-11 rounded-md border border-slate-300 px-4 font-medium hover:bg-slate-50', onClick: () => status.replaceChildren() }, 'Cancelar');
    const form = h('form', { id: 'adjust-stock-form', className: `p-5 ${UI.card}`, novalidate: true },
      h('h2', { className: 'text-lg font-semibold' }, `${TERMS.adjustStock}: ${asset.name} (${asset.sku})`),
      h('label', { for: 'adjust-stock-value', className: `mt-3 ${UI.label}` }, 'Nuevo stock (unidades)'), input,
      h('div', { className: 'mt-4' }, submit, cancel));
    form.addEventListener('submit', async event => {
      event.preventDefault();
      const value = Number(input.value);
      submit.disabled = true;
      try {
        await ctx.api.attemptStockEdit(asset.id, Number.isSafeInteger(value) ? value : 0);
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return;
        if (error instanceof ApiError && isDirectEditRejection(error.payload)) {
          trackDirectEditRejection(error.payload, ctx.session.account?.role);
          status.replaceChildren(h('div', { role: 'alert', className: UI.error, dataset: { state: 'direct-edit-rejected' } },
            h('p', {}, error.payload.detail),
            h('p', { className: 'mt-2' },
              h('a', { href: `${PATHS.inbound}?asset_id=${asset.id}`, 'data-link': true, className: 'font-semibold underline' }, TERMS.registerInbound), ' · ',
              h('a', { href: `${PATHS.outbound}?asset_id=${asset.id}`, 'data-link': true, className: 'font-semibold underline' }, TERMS.registerOutbound))));
          return;
        }
        status.replaceChildren(h('div', { role: 'alert', className: UI.error }, `No se pudo procesar el ajuste: ${error instanceof Error ? error.message : String(error)}`));
      } finally {
        submit.disabled = false;
      }
    });
    status.replaceChildren(form);
    input.focus();
  }

  async function load(): Promise<void> {
    status.replaceChildren();
    body.replaceChildren(h('tr', {}, h('td', { colspan: 5, className: 'px-4 py-8 text-center text-slate-500', dataset: { state: 'loading' } }, 'Cargando activos…')));
    try {
      const assets = await ctx.api.listProducts();
      if (!assets.length) {
        body.replaceChildren(h('tr', {}, h('td', { colspan: 5, className: 'px-4 py-8 text-center text-slate-500', dataset: { state: 'empty' } }, 'No hay activos registrados en el inventario.')));
        return;
      }
      body.replaceChildren(...assets.map(asset => productRow(asset, openAdjust)));
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return;
      body.replaceChildren();
      status.replaceChildren(h('div', { role: 'alert', className: UI.error, dataset: { state: 'error' } },
        h('span', {}, `No se pudieron cargar los activos: ${error instanceof Error ? error.message : String(error)} `),
        h('button', { type: 'button', className: 'ml-2 font-semibold underline', onClick: () => { void load(); } }, 'Reintentar')));
    }
  }
  await load();
}
