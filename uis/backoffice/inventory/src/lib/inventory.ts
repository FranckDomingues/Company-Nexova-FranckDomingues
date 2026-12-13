/**
 * Centralized Nexova inventory API client.
 *
 * Every inventory request in the backoffice goes through this module (over the shared authenticated
 * client in ./http.ts); UI views never call `fetch` directly. Types mirror `services/api/app/inventory_schemas.py` exactly.
 */
import { createApiClient, type ApiClientOptions } from './http.js';

export type Category = 'training_kit' | 'certification' | 'onboarding_equipment';
export type Office = 'Valencia' | 'Miami';
export type ExitType = 'allocation' | 'consumption';
export type RecipientType = 'client' | 'candidate' | 'consultant' | 'support_agent';
export type Currency = 'EUR' | 'USD';

/** `AssetResponse` — GET /inventory/products */
export interface Asset {
  id: number;
  name: string;
  sku: string;
  category: Category;
  office: Office;
  /** null only for products created before migration 0002. */
  programme_id: string | null;
  min_stock: number;
  currency: Currency;
  current_stock: number;
}

/** `AssetEntryCreate` — POST /inventory/orders/inbound */
export interface AssetEntryCreate {
  asset_id: number;
  quantity: number;
  supplier_id: number;
  /** Minor units (cents) of the office currency. */
  unit_cost_minor: number;
  office: Office;
}

/** `AssetExitCreate` — POST /inventory/orders/outbound */
export interface AssetExitCreate {
  asset_id: number;
  quantity: number;
  exit_type: ExitType;
  assigned_to: string | null;
  recipient_type: RecipientType;
  office: Office;
}

/** `AssetEntryResponse` */
export interface AssetEntry {
  id: number;
  asset_id: number;
  quantity: number;
  supplier: string;
  supplier_id: number;
  unit_cost_minor: number;
  currency: Currency;
  office: Office;
  created_at: string;
  user_uuid: string;
  stock_after: number;
  /** Set by the API when the unit cost differs >10 % from this product + supplier's median. */
  cost_variance: CostVariance | null;
}

export interface CostVariance {
  baseline_unit_cost_minor: number;
  baseline_sample_size: number;
  variance_pct: number;
  threshold_pct: number;
  direction: 'increase' | 'decrease';
}

/** `AssetExitResponse` */
export interface AssetExit {
  id: number;
  asset_id: number;
  quantity: number;
  exit_type: ExitType;
  assigned_to: string | null;
  recipient_type: RecipientType;
  currency: Currency;
  office: Office;
  created_at: string;
  user_uuid: string;
  stock_before: number;
  stock_after: number;
  threshold: number;
  /** True only on the order that took stock from above the minimum to at/below it. */
  threshold_crossed: boolean;
}

/** `SupplierOption` — GET /inventory/suppliers (active suppliers only). */
export interface SupplierOption {
  id: number;
  name: string;
  currency: Currency;
}

/** Body of the 405 the API returns to any direct stock edit. */
export interface DirectStockEditRejected {
  detail: string;
  code: 'direct_stock_edit_rejected';
  product: { id: number; office: Office; category: Category; programme_id: string | null; currency: Currency } | null;
  attempted_fields: ('current_stock' | 'stock' | 'quantity' | 'other')[];
  attempted_value: number | null;
}

/** `InventoryOrderResponse` — GET /inventory/orders */
export interface InventoryOrder {
  kind: 'inbound' | 'outbound';
  id: number;
  asset_id: number;
  asset_name: string;
  asset_sku: string;
  quantity: number;
  office: Office;
  created_at: string;
  user_uuid: string;
  supplier?: string | null;
  exit_type?: ExitType | null;
  assigned_to?: string | null;
}

export { ApiError, parseErrorResponse } from './http.js';

/** Same options as the shared client (lib/http.ts): Bearer from NexovaAuth, `onUnauthorized` on 401. */
export type InventoryApiOptions = ApiClientOptions;

export interface InventoryApi {
  listProducts(): Promise<Asset[]>;
  listSupplierOptions(): Promise<SupplierOption[]>;
  /** PATCH /inventory/products/{id} with a stock value: the API always rejects it (405). */
  attemptStockEdit(assetId: number, currentStock: number): Promise<never>;
  createInboundOrder(order: AssetEntryCreate): Promise<AssetEntry>;
  createOutboundOrder(order: AssetExitCreate): Promise<AssetExit>;
  listOrders(): Promise<InventoryOrder[]>;
}

export function createInventoryApi(options: InventoryApiOptions): InventoryApi {
  const { request } = createApiClient(options);
  return {
    listProducts: () => request<Asset[]>('GET', '/inventory/products'),
    listSupplierOptions: () => request<SupplierOption[]>('GET', '/inventory/suppliers'),
    attemptStockEdit: (assetId, currentStock) =>
      request<never>('PATCH', `/inventory/products/${encodeURIComponent(String(assetId))}`, { current_stock: currentStock }),
    createInboundOrder: order => request<AssetEntry>('POST', '/inventory/orders/inbound', order),
    createOutboundOrder: order => request<AssetExit>('POST', '/inventory/orders/outbound', order),
    listOrders: () => request<InventoryOrder[]>('GET', '/inventory/orders'),
  };
}
