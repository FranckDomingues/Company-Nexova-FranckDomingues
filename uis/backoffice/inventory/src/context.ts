import type { AccountApi } from './lib/account.js';
import type { InventoryApi } from './lib/inventory.js';
import type { KnowledgeApi } from './lib/knowledge.js';
import type { ReportingApi } from './lib/reporting.js';
import type { AuthSession, NexovaAuthModule } from './lib/session.js';

export const PATHS = {
  products: '/backoffice/inventory/products',
  inbound: '/backoffice/inventory/orders/inbound',
  outbound: '/backoffice/inventory/orders/outbound',
  orders: '/backoffice/inventory/orders',
  /** Weekly business report (Hito 6, Parte 3): GET /reporting/weekly-office-program-performance. */
  reporting: '/backoffice/inventory/reporting',
  /** Company knowledge base (task 20, RAG): POST /knowledge/query. */
  knowledge: '/backoffice/inventory/knowledge',
  profile: '/backoffice/account/profile',
  changePassword: '/backoffice/account/change-password',
  forgotPassword: '/backoffice/forgot-password',
  resetPassword: '/backoffice/reset-password',
  login: '/backoffice/login',
  register: '/backoffice/register',
  /** Supplier directory: a separate private page (uis/backoffice/index.html) with its own guard. */
  suppliers: '/backoffice/',
} as const;

export interface ViewContext {
  root: HTMLElement;
  api: InventoryApi;
  accountApi: AccountApi;
  /** services/reporting client; absent in callers that do not show the weekly report. */
  reportingApi?: ReportingApi;
  /** Company knowledge base client; absent in callers that do not offer it. */
  knowledgeApi?: KnowledgeApi;
  session: AuthSession;
  auth: NexovaAuthModule;
  params: URLSearchParams;
  navigate(to: string, options?: { replace?: boolean }): Promise<void>;
  /** Go to a post-authentication destination (SPA route or the supplier directory page). */
  goTo(to: string): Promise<void>;
  /** Clear the session and route to login (reason 'session' = it expired/was rejected during use). */
  redirectToLogin(reason?: 'session'): Promise<void>;
}

export type View = (ctx: ViewContext) => void | Promise<void>;
