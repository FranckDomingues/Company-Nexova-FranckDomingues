import { PATHS } from '../context.js';
import { h, UI } from '../dom.js';
import { ApiError } from '../lib/inventory.js';
import { TERMS } from '../terms.js';
import { pageHeader } from './products.js';
import { banner, field, fillProductSelect, parseQuantity, parseUnitCost, setFieldError } from './forms.js';
import { fieldNames, inventoryCore, officeKey, trackOrderForm } from '../services/instrumentation.js';
import { track } from '../services/telemetry.js';
/** inbound_order_created (+ kit_cost_variance_detected when the API flagged the unit cost). */
export function trackInboundCreated(asset, entry) {
    const core = inventoryCore(asset, entry.quantity);
    track('inbound_order_created', {
        ...core, order_id: entry.id, supplier_id: entry.supplier_id, unit_cost_minor: entry.unit_cost_minor,
        total_cost_minor: entry.unit_cost_minor * entry.quantity, stock_after: entry.stock_after,
    });
    const variance = entry.cost_variance;
    if (variance) {
        track('kit_cost_variance_detected', {
            ...core, order_id: entry.id, supplier_id: entry.supplier_id, unit_cost_minor: entry.unit_cost_minor,
            baseline_unit_cost_minor: variance.baseline_unit_cost_minor, baseline_sample_size: variance.baseline_sample_size,
            variance_pct: variance.variance_pct, threshold_pct: variance.threshold_pct, direction: variance.direction,
        });
    }
}
/** inbound_order_rejected from the API error (field names only, never values). */
export function trackInboundRejected(error, asset) {
    if (![400, 404, 422].includes(error.status))
        return;
    const reason = error.status === 404 ? 'product_not_found'
        : /office must match/i.test(error.message) ? 'office_mismatch'
            : /supplier not found/i.test(error.message) ? 'supplier_unavailable' : 'validation_failed';
    const failed = fieldNames(error.fieldErrors);
    track('inbound_order_rejected', {
        office: asset ? officeKey(asset.office) : null, product_id: asset?.id ?? null, rejection_reason: reason,
        failed_fields: reason === 'office_mismatch' ? ['office'] : reason === 'supplier_unavailable' ? ['supplier_id'] : failed,
        http_status: error.status,
    });
}
/** "Entrada de activos": a purchase or supplier delivery received by a Nexova office. */
export async function renderInbound(ctx) {
    let assets = [];
    let submitting = false;
    const status = h('div', { id: 'form-status', 'aria-live': 'polite', className: 'mt-5' });
    const asset = field('asset_id', TERMS.asset, h('select', { name: 'asset_id', required: true, className: UI.input }));
    const officeValue = h('output', { id: 'office', className: 'mt-1 flex min-h-11 items-center rounded-md border border-dashed border-slate-300 px-3 text-slate-700' }, '—');
    const quantity = field('quantity', `${TERMS.quantity} (unidades recibidas)`, h('input', { name: 'quantity', type: 'number', inputmode: 'numeric', min: '1', step: '1', required: true, className: UI.input }));
    let suppliers = [];
    const supplier = field('supplier_id', TERMS.supplier, h('select', { name: 'supplier_id', required: true, className: UI.input }));
    const unitCost = field('unit_cost', `${TERMS.unitCost} (moneda de la oficina)`, h('input', { name: 'unit_cost', type: 'text', inputmode: 'decimal', required: true, className: UI.input, placeholder: '12,50' }));
    const submit = h('button', { type: 'submit', className: UI.primary }, TERMS.registerInbound);
    const form = h('form', { id: 'inbound-form', className: 'mt-5 grid gap-4 sm:grid-cols-2', novalidate: true }, asset.wrapper, h('div', {}, h('span', { className: UI.label }, `${TERMS.office} receptora`), officeValue, h('p', { className: 'mt-1 text-xs text-slate-500' }, 'Se toma del activo seleccionado; la API exige que coincidan.')), quantity.wrapper, supplier.wrapper, unitCost.wrapper, h('div', { className: 'sm:col-span-2' }, submit));
    ctx.root.append(pageHeader('Inventario · Entradas', TERMS.inbound, 'Registra una compra o entrega de proveedor recibida en una oficina de Nexova. El stock aumenta al confirmar.'), status, h('section', { className: `mt-5 p-5 sm:p-7 ${UI.card}`, 'aria-labelledby': 'inbound-title' }, h('h2', { id: 'inbound-title', className: 'text-xl font-semibold' }, 'Nueva entrada'), form), h('p', { className: 'mt-4 text-sm' }, h('a', { href: PATHS.products, 'data-link': true, className: 'font-medium text-sky-800 underline' }, '← Volver a activos')));
    const selected = () => assets.find(a => String(a.id) === asset.control.value);
    const syncOffice = () => {
        const chosen = selected();
        officeValue.textContent = chosen ? `${chosen.office} (${chosen.currency})` : '—';
    };
    const funnel = trackOrderForm(form, 'inbound_order');
    async function loadSuppliers() {
        supplier.control.replaceChildren(h('option', { value: '' }, 'Cargando proveedores…'));
        try {
            suppliers = await ctx.api.listSupplierOptions();
            supplier.control.replaceChildren(h('option', { value: '' }, suppliers.length ? 'Selecciona un proveedor' : 'No hay proveedores activos'), ...suppliers.map(option => h('option', { value: String(option.id) }, `${option.name} (${option.currency})`)));
        }
        catch (error) {
            if (error instanceof ApiError && error.status === 401)
                return;
            supplier.control.replaceChildren(h('option', { value: '' }, 'No se pudieron cargar los proveedores'));
        }
    }
    asset.control.addEventListener('change', () => { setFieldError(asset, ''); syncOffice(); });
    async function loadAssets(selectedId) {
        asset.control.disabled = true;
        asset.control.replaceChildren(h('option', { value: '' }, 'Cargando activos…'));
        try {
            assets = await ctx.api.listProducts();
            fillProductSelect(asset.control, assets, selectedId);
            asset.control.disabled = assets.length === 0;
            submit.disabled = assets.length === 0;
            if (!assets.length)
                status.replaceChildren(banner('error', 'No hay activos registrados; no se puede registrar una entrada.'));
            syncOffice();
            return true;
        }
        catch (error) {
            if (error instanceof ApiError && error.status === 401)
                return false;
            submit.disabled = true;
            status.replaceChildren(banner('error', `No se pudieron cargar los activos: ${error.message}`));
            return false;
        }
    }
    function validate() {
        const chosen = selected();
        setFieldError(asset, chosen ? '' : 'Selecciona el activo recibido.');
        const qty = parseQuantity(quantity.control.value);
        setFieldError(quantity, qty.error ?? '');
        const option = suppliers.find(item => String(item.id) === supplier.control.value);
        setFieldError(supplier, option ? '' : 'Selecciona el proveedor del directorio.');
        const cost = parseUnitCost(unitCost.control.value);
        setFieldError(unitCost, cost.error ?? '');
        const failed = [!chosen && 'asset_id', qty.error && 'quantity', !option && 'supplier_id', cost.error && 'unit_cost_minor']
            .filter((name) => Boolean(name));
        if (failed.length) {
            funnel.validationFailed();
            track('form_validation_failed', { form: 'inbound_order', failed_fields: failed, product_id: chosen?.id ?? null });
            return {};
        }
        return { asset: chosen, quantity: qty.value, supplier: option, unitCost: cost.value };
    }
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (submitting)
            return; // duplicate-submission guard (double click / Enter)
        status.replaceChildren();
        const valid = validate();
        if (!valid.asset || valid.quantity === undefined || valid.supplier === undefined || valid.unitCost === undefined)
            return;
        submitting = true;
        submit.disabled = true;
        submit.textContent = 'Registrando…';
        form.setAttribute('aria-busy', 'true');
        try {
            const entry = await ctx.api.createInboundOrder({ asset_id: valid.asset.id, quantity: valid.quantity, supplier_id: valid.supplier.id, unit_cost_minor: valid.unitCost, office: valid.asset.office });
            funnel.completed();
            trackInboundCreated(valid.asset, entry);
            form.reset();
            const refreshed = await loadAssets('');
            const updated = refreshed ? assets.find(a => a.id === valid.asset.id) : undefined;
            const variance = entry.cost_variance
                ? ` Atención: el costo unitario varía ${entry.cost_variance.variance_pct > 0 ? '+' : ''}${entry.cost_variance.variance_pct} % respecto a las últimas órdenes de este proveedor.`
                : '';
            const registered = `Entrada registrada: +${valid.quantity} × ${valid.asset.name} (${valid.asset.sku}) de ${valid.supplier.name}.${variance}`;
            status.replaceChildren(banner('success', updated ? `${registered} ${TERMS.currentStock}: ${updated.current_stock}.` : registered), ...(refreshed ? [] : [h('p', { role: 'alert', className: `mt-2 ${UI.error}`, dataset: { state: 'refresh-error' } }, 'La entrada se registró, pero no se pudo actualizar el stock mostrado. Recarga la página de activos para ver el stock actual.')]));
        }
        catch (error) {
            if (error instanceof ApiError) {
                if (error.status === 401)
                    return;
                funnel.validationFailed();
                trackInboundRejected(error, valid.asset);
                if (error.fieldErrors.quantity)
                    setFieldError(quantity, error.fieldErrors.quantity);
                if (error.fieldErrors.supplier_id)
                    setFieldError(supplier, error.fieldErrors.supplier_id);
                if (error.fieldErrors.unit_cost_minor)
                    setFieldError(unitCost, error.fieldErrors.unit_cost_minor);
                if (error.fieldErrors.asset_id)
                    setFieldError(asset, error.fieldErrors.asset_id);
                status.replaceChildren(banner('error', `No se pudo registrar la entrada (HTTP ${error.status || 'sin conexión'}): ${error.message}`));
            }
            else {
                status.replaceChildren(banner('error', 'No se pudo registrar la entrada.'));
            }
        }
        finally {
            submitting = false;
            submit.disabled = assets.length === 0;
            submit.textContent = TERMS.registerInbound;
            form.removeAttribute('aria-busy');
        }
    });
    await Promise.all([loadAssets(ctx.params.get('asset_id') ?? ''), loadSuppliers()]);
}
