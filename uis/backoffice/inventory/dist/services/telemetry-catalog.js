/**
 * Allowlists of the events the backoffice instruments, taken from docs/telemetry/event-schemas.json
 * (tests/telemetry-catalog.test.ts fails if they drift). The TelemetryService drops any event whose
 * event_type is not here, that carries a key outside `allowed`, misses a `required` key, or has null in a
 * `nonNullable` key.
 */
export const TELEMETRY_SCHEMA_VERSION = '1.0.0';
export const TELEMETRY_CATALOG = {
    inbound_order_created: {
        allowed: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'order_id', 'supplier_id', 'unit_cost_minor', 'total_cost_minor', 'stock_after'],
        required: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'order_id', 'supplier_id', 'unit_cost_minor', 'total_cost_minor', 'stock_after'],
        nonNullable: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'order_id', 'supplier_id', 'unit_cost_minor', 'total_cost_minor', 'stock_after'],
        mandatory: true,
    },
    outbound_order_created: {
        allowed: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'order_id', 'recipient_type', 'exit_type', 'stock_after'],
        required: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'order_id', 'recipient_type', 'exit_type', 'stock_after'],
        nonNullable: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'order_id', 'recipient_type', 'exit_type', 'stock_after'],
        mandatory: true,
    },
    stock_threshold_triggered: {
        allowed: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'trigger_reason', 'trigger_order_id', 'stock_before', 'stock_after', 'threshold', 'is_depleted'],
        required: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'trigger_reason', 'trigger_order_id', 'stock_before', 'stock_after', 'threshold', 'is_depleted'],
        nonNullable: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'trigger_reason', 'stock_before', 'stock_after', 'threshold', 'is_depleted'],
        mandatory: true,
    },
    direct_stock_edit_rejected: {
        allowed: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'target_resolved', 'http_method', 'route_template', 'attempted_fields', 'rejection_status', 'user_role'],
        required: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'target_resolved', 'http_method', 'route_template', 'attempted_fields', 'rejection_status', 'user_role'],
        nonNullable: ['target_resolved', 'http_method', 'route_template', 'attempted_fields', 'rejection_status', 'user_role'],
        mandatory: true,
    },
    kit_cost_variance_detected: {
        allowed: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'order_id', 'supplier_id', 'unit_cost_minor', 'baseline_unit_cost_minor', 'baseline_sample_size', 'variance_pct', 'threshold_pct', 'direction'],
        required: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'order_id', 'supplier_id', 'unit_cost_minor', 'baseline_unit_cost_minor', 'baseline_sample_size', 'variance_pct', 'threshold_pct', 'direction'],
        nonNullable: ['office', 'product_id', 'product_category', 'programme_id', 'quantity', 'currency', 'order_id', 'supplier_id', 'unit_cost_minor', 'baseline_unit_cost_minor', 'baseline_sample_size', 'variance_pct', 'threshold_pct', 'direction'],
        mandatory: true,
    },
    inbound_order_rejected: {
        allowed: ['office', 'product_id', 'rejection_reason', 'failed_fields', 'http_status'],
        required: ['office', 'product_id', 'rejection_reason', 'failed_fields', 'http_status'],
        nonNullable: ['rejection_reason', 'failed_fields', 'http_status'],
        mandatory: false,
    },
    outbound_order_rejected: {
        allowed: ['office', 'product_id', 'rejection_reason', 'failed_fields', 'http_status', 'requested_quantity', 'available_stock'],
        required: ['office', 'product_id', 'rejection_reason', 'failed_fields', 'http_status', 'requested_quantity', 'available_stock'],
        nonNullable: ['rejection_reason', 'failed_fields', 'http_status'],
        mandatory: false,
    },
    order_form_started: {
        allowed: ['form', 'ui_language'],
        required: ['form', 'ui_language'],
        nonNullable: ['form', 'ui_language'],
        mandatory: false,
    },
    order_form_abandoned: {
        allowed: ['form', 'last_field', 'time_in_form_ms', 'had_validation_error', 'exit_reason'],
        required: ['form', 'last_field', 'time_in_form_ms', 'had_validation_error', 'exit_reason'],
        nonNullable: ['form', 'last_field', 'time_in_form_ms', 'had_validation_error', 'exit_reason'],
        mandatory: false,
    },
    form_validation_failed: {
        allowed: ['form', 'failed_fields', 'product_id'],
        required: ['form', 'failed_fields', 'product_id'],
        nonNullable: ['form', 'failed_fields'],
        mandatory: false,
    },
    page_viewed: {
        allowed: ['route_section', 'previous_section', 'ui_language', 'viewport_class'],
        required: ['route_section', 'previous_section', 'ui_language', 'viewport_class'],
        nonNullable: ['route_section', 'ui_language', 'viewport_class'],
        mandatory: false,
    },
    page_load_measured: {
        allowed: ['route_section', 'ttfb_ms', 'dom_content_loaded_ms', 'load_ms', 'js_request_count', 'js_transfer_kb', 'navigation_type'],
        required: ['route_section', 'ttfb_ms', 'dom_content_loaded_ms', 'load_ms', 'js_request_count', 'js_transfer_kb', 'navigation_type'],
        nonNullable: ['route_section', 'ttfb_ms', 'dom_content_loaded_ms', 'load_ms', 'js_request_count', 'js_transfer_kb', 'navigation_type'],
        mandatory: false,
    },
    frontend_error_captured: {
        allowed: ['error_name', 'message_fingerprint', 'source_file', 'line', 'column', 'route_section', 'suppressed_count'],
        required: ['error_name', 'message_fingerprint', 'source_file', 'line', 'column', 'route_section', 'suppressed_count'],
        nonNullable: ['error_name', 'message_fingerprint', 'source_file', 'line', 'column', 'route_section', 'suppressed_count'],
        mandatory: false,
    },
    view_chunk_load_failed: {
        allowed: ['view', 'failures_in_session', 'network_online'],
        required: ['view', 'failures_in_session', 'network_online'],
        nonNullable: ['view', 'failures_in_session', 'network_online'],
        mandatory: false,
    },
    api_request_failed: {
        allowed: ['route_template', 'http_method', 'http_status', 'failure_kind', 'duration_ms', 'suppressed_count'],
        required: ['route_template', 'http_method', 'http_status', 'failure_kind', 'duration_ms', 'suppressed_count'],
        nonNullable: ['route_template', 'http_method', 'http_status', 'failure_kind', 'duration_ms', 'suppressed_count'],
        mandatory: false,
    },
    session_expired: {
        allowed: ['reason', 'session_age_s', 'route_section', 'had_unsaved_form'],
        required: ['reason', 'session_age_s', 'route_section', 'had_unsaved_form'],
        nonNullable: ['reason', 'session_age_s', 'route_section', 'had_unsaved_form'],
        mandatory: false,
    },
    session_ended: {
        allowed: ['session_duration_s', 'route_section'],
        required: ['session_duration_s', 'route_section'],
        nonNullable: ['session_duration_s', 'route_section'],
        mandatory: false,
    },
};
