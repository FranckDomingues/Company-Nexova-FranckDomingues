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
};
