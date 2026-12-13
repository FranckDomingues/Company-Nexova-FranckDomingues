import { PATHS } from '../context.js';
import { h, UI } from '../dom.js';
import { ApiError } from '../lib/inventory.js';
import { TERMS, EXIT_TYPE_LABELS, RECIPIENT_TYPE_LABELS } from '../terms.js';
import { pageHeader, stockBadge } from './products.js';
import { banner, field, fillProductSelect, parseQuantity, setFieldError } from './forms.js';
import { createMemo } from '../memo.js';
import { fieldNames, inventoryCore, officeKey, trackOrderForm } from '../services/instrumentation.js';
import { track } from '../services/telemetry.js';
/** outbound_order_created (+ stock_threshold_triggered when the API reports the crossing). */
export function trackOutboundCreated(asset, exit) {
    const core = inventoryCore(asset, exit.quantity);
    track('outbound_order_created', {
        ...core, order_id: exit.id, recipient_type: exit.recipient_type, exit_type: exit.exit_type, stock_after: exit.stock_after,
    });
    if (exit.threshold_crossed) {
        track('stock_threshold_triggered', {
            ...core, trigger_reason: 'outbound_order', trigger_order_id: exit.id, stock_before: exit.stock_before,
            stock_after: exit.stock_after, threshold: exit.threshold, is_depleted: exit.stock_after === 0,
        });
    }
}
/** outbound_order_rejected from the API error (field names and counts only). */
export function trackOutboundRejected(error, asset, requested) {
    if (![400, 404, 422].includes(error.status))
        return;
    const reason = error.status === 400 ? 'insufficient_stock' : error.status === 404 ? 'product_not_found'
        : /office must match/i.test(error.message) ? 'office_mismatch' : 'validation_failed';
    const available = reason === 'insufficient_stock' ? /Available:\s*(\d+)/.exec(error.message) : null;
    track('outbound_order_rejected', {
        office: asset ? officeKey(asset.office) : null, product_id: asset?.id ?? null, rejection_reason: reason,
        failed_fields: reason === 'office_mismatch' ? ['office'] : reason === 'insufficient_stock' ? ['quantity'] : fieldNames(error.fieldErrors),
        http_status: error.status, requested_quantity: requested >= 1 ? requested : null,
        available_stock: available ? Number(available[1]) : null,
    });
}
/**
 * "Salida de activos": an allocation to an employee or a consumption event.
 * The stock shown and the over-quantity warning are advisory; POST /inventory/orders/outbound
 * enforces stock server-side (HTTP 400 is shown inline next to the quantity field).
 */
export async function renderOutbound(ctx) {
    let assets = [];
    let submitting = false;
    const status = h('div', { id: 'form-status', 'aria-live': 'polite', className: 'mt-5' });
    const asset = field('asset_id', TERMS.asset, h('select', { name: 'asset_id', required: true, className: UI.input }));
    const stockPanel = h('div', { id: 'stock-panel', 'aria-live': 'polite', className: 'mt-1 flex min-h-11 items-center gap-2 rounded-md border border-dashed border-slate-300 px-3 text-slate-700' }, 'Selecciona un activo para ver su stock.');
    const exitType = field('exit_type', TERMS.exitType, h('select', { name: 'exit_type', required: true, className: UI.input }, ...Object.entries(EXIT_TYPE_LABELS).map(([value, label]) => h('option', { value }, label))));
    const recipientType = field('recipient_type', TERMS.recipientType, h('select', { name: 'recipient_type', required: true, className: UI.input }, h('option', { value: '' }, 'Selecciona el tipo de destinatario'), ...Object.entries(RECIPIENT_TYPE_LABELS).map(([value, label]) => h('option', { value }, label))));
    const assignedTo = field('assigned_to', TERMS.assignedTo, h('input', { name: 'assigned_to', type: 'text', maxlength: '200', className: UI.input, placeholder: 'Nombre o ID del empleado' }));
    const warning = h('p', { id: 'quantity-warning', className: UI.warning, dataset: { quantityWarning: '' }, hidden: true });
    const quantity = field('quantity', `${TERMS.quantity} (unidades)`, h('input', { name: 'quantity', type: 'number', inputmode: 'numeric', min: '1', step: '1', required: true, className: UI.input }), warning);
    const submit = h('button', { type: 'submit', className: UI.primary }, TERMS.registerOutbound);
    const form = h('form', { id: 'outbound-form', className: 'mt-5 grid gap-4 sm:grid-cols-2', novalidate: true }, asset.wrapper, h('div', {}, h('span', { className: UI.label }, TERMS.availableStock), stockPanel), exitType.wrapper, recipientType.wrapper, assignedTo.wrapper, quantity.wrapper, h('div', { className: 'sm:col-span-2' }, submit));
    ctx.root.append(pageHeader('Inventario · Salidas', TERMS.outbound, 'Registra la asignación de un activo a un empleado o un consumo de material. El stock disminuye al confirmar.'), status, h('section', { className: `mt-5 p-5 sm:p-7 ${UI.card}`, 'aria-labelledby': 'outbound-title' }, h('h2', { id: 'outbound-title', className: 'text-xl font-semibold' }, 'Nueva salida'), form), h('p', { className: 'mt-4 text-sm' }, h('a', { href: PATHS.products, 'data-link': true, className: 'font-medium text-sky-800 underline' }, '← Volver a activos')));
    // useMemo-equivalent: the id → asset index is rebuilt only when `assets` changes (a new array after each
    // loadAssets), not on every quantity keystroke; lookups are O(1) instead of a scan of the whole catalogue.
    const assetIndex = createMemo((list) => new Map(list.map(item => [String(item.id), item])));
    const selected = () => assetIndex(assets).get(asset.control.value);
    /** Reactive stock display + client-side warning; recalculated on product/quantity change. */
    function refreshStockView() {
        const chosen = selected();
        if (!chosen) {
            stockPanel.replaceChildren('Selecciona un activo para ver su stock.');
        }
        else {
            stockPanel.replaceChildren(h('span', { className: 'text-lg font-bold tabular-nums', dataset: { availableStock: String(chosen.current_stock) } }, chosen.current_stock), h('span', {}, `unidades en ${chosen.office}`), stockBadge(chosen.current_stock, chosen.min_stock));
        }
        const qty = parseQuantity(quantity.control.value);
        const exceeds = Boolean(chosen && qty.value !== undefined && qty.value > chosen.current_stock);
        warning.hidden = !exceeds;
        warning.textContent = exceeds && chosen
            ? `Atención: la cantidad solicitada (${qty.value}) supera el stock disponible (${chosen.current_stock}). La API rechazará la salida si no hay stock suficiente.`
            : '';
    }
    function syncExitType() {
        const allocation = exitType.control.value === 'allocation';
        assignedTo.control.disabled = !allocation;
        assignedTo.control.required = allocation;
        if (!allocation) {
            assignedTo.control.value = '';
            setFieldError(assignedTo, '');
        }
    }
    asset.control.addEventListener('change', () => { setFieldError(asset, ''); setFieldError(quantity, ''); refreshStockView(); });
    quantity.control.addEventListener('input', () => { setFieldError(quantity, ''); refreshStockView(); });
    exitType.control.addEventListener('change', syncExitType);
    const funnel = trackOrderForm(form, 'outbound_order');
    async function loadAssets(selectedId) {
        asset.control.disabled = true;
        if (!assets.length) {
            // Initial load (refreshes keep the current options so the selection stays visible).
            asset.control.replaceChildren(h('option', { value: '' }, 'Cargando activos…'));
            stockPanel.replaceChildren(h('span', { dataset: { state: 'loading' } }, 'Cargando stock…'));
        }
        try {
            assets = await ctx.api.listProducts();
            fillProductSelect(asset.control, assets, selectedId);
            asset.control.disabled = assets.length === 0;
            submit.disabled = assets.length === 0;
            if (!assets.length)
                status.replaceChildren(banner('error', 'No hay activos registrados; no se puede registrar una salida.'));
        }
        catch (error) {
            if (error instanceof ApiError && error.status === 401)
                return;
            submit.disabled = true;
            status.replaceChildren(banner('error', `No se pudo cargar el stock de los activos: ${error.message}`));
        }
        refreshStockView();
    }
    function validate() {
        const chosen = selected();
        setFieldError(asset, chosen ? '' : 'Selecciona el activo que sale del inventario.');
        const qty = parseQuantity(quantity.control.value);
        setFieldError(quantity, qty.error ?? '');
        const type = exitType.control.value;
        const employee = assignedTo.control.value.trim();
        const employeeError = type === 'allocation' && !employee ? 'Indica el empleado al que se asigna el activo.' : employee.length > 200 ? 'Máximo 200 caracteres.' : '';
        setFieldError(assignedTo, employeeError);
        const recipient = recipientType.control.value;
        setFieldError(recipientType, recipient ? '' : 'Indica a quién se entrega el material.');
        const failed = [!chosen && 'asset_id', qty.value === undefined && 'quantity', employeeError && 'assigned_to', !recipient && 'recipient_type']
            .filter((name) => Boolean(name));
        if (failed.length || !chosen || qty.value === undefined || !recipient) {
            funnel.validationFailed();
            track('form_validation_failed', { form: 'outbound_order', failed_fields: failed, product_id: chosen?.id ?? null });
            return null;
        }
        return { asset: chosen, quantity: qty.value, exit_type: type, recipient_type: recipient, assigned_to: type === 'allocation' ? employee : null };
    }
    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (submitting)
            return; // duplicate-submission guard
        status.replaceChildren();
        const valid = validate();
        if (!valid)
            return;
        submitting = true;
        submit.disabled = true;
        submit.textContent = 'Registrando…';
        form.setAttribute('aria-busy', 'true');
        try {
            const exit = await ctx.api.createOutboundOrder({ asset_id: valid.asset.id, quantity: valid.quantity, exit_type: valid.exit_type, assigned_to: valid.assigned_to, recipient_type: valid.recipient_type, office: valid.asset.office });
            funnel.completed();
            trackOutboundCreated(valid.asset, exit);
            form.reset();
            syncExitType();
            await loadAssets('');
            const updated = assets.find(a => a.id === valid.asset.id);
            const detail = valid.exit_type === 'allocation' ? `asignado a ${valid.assigned_to}` : 'consumo';
            const minimum = exit.threshold_crossed ? ` Atención: el stock ha bajado del mínimo (${exit.threshold}); conviene reponer.` : '';
            status.replaceChildren(banner('success', `Salida registrada: −${valid.quantity} × ${valid.asset.name} (${valid.asset.sku}), ${detail}. ${TERMS.currentStock}: ${updated?.current_stock ?? exit.stock_after}.${minimum}`));
        }
        catch (error) {
            if (!(error instanceof ApiError)) {
                status.replaceChildren(banner('error', 'No se pudo registrar la salida.'));
                return;
            }
            if (error.status === 401)
                return;
            funnel.validationFailed();
            trackOutboundRejected(error, valid.asset, valid.quantity);
            if (error.status === 400) {
                // Insufficient stock: shown inline beside quantity; refresh stock so the user sees the real value.
                setFieldError(quantity, error.message);
                await loadAssets(String(valid.asset.id));
                quantity.control.focus();
            }
            else {
                for (const [name, f] of [['quantity', quantity], ['assigned_to', assignedTo], ['asset_id', asset], ['recipient_type', recipientType]]) {
                    if (error.fieldErrors[name])
                        setFieldError(f, error.fieldErrors[name]);
                }
                status.replaceChildren(banner('error', `No se pudo registrar la salida (HTTP ${error.status || 'sin conexión'}): ${error.message}`));
            }
        }
        finally {
            submitting = false;
            submit.disabled = assets.length === 0;
            submit.textContent = TERMS.registerOutbound;
            form.removeAttribute('aria-busy');
        }
    });
    syncExitType();
    await loadAssets(ctx.params.get('asset_id') ?? '');
}
