/** Task 08: the frontend allowlists must match docs/telemetry/event-schemas.json (single source of truth). */
import { readFileSync } from 'fs';
import { join } from 'path';
import { TELEMETRY_CATALOG, TELEMETRY_SCHEMA_VERSION } from '../src/services/telemetry-catalog';

interface PropSchema { type?: string | string[]; enum?: unknown[]; anyOf?: PropSchema[]; oneOf?: PropSchema[] }
interface EventSchema { properties: { source: { const: string }; properties: { properties: Record<string, PropSchema>; required: string[] } } }
const schemas = JSON.parse(readFileSync(join(__dirname, '../../../../docs/telemetry/event-schemas.json'), 'utf8')) as {
  'x-schema-version': string; definitions: { events: Record<string, EventSchema> };
};
const events = schemas.definitions.events;

function nullable(schema: PropSchema): boolean {
  const types = Array.isArray(schema.type) ? schema.type : [schema.type];
  return types.includes('null') || Boolean(schema.enum?.includes(null)) || [...(schema.anyOf ?? []), ...(schema.oneOf ?? [])].some(nullable);
}

const MANDATORY = ['inbound_order_created', 'outbound_order_created', 'stock_threshold_triggered', 'direct_stock_edit_rejected', 'kit_cost_variance_detected'];

describe('telemetry catalogue vs event-schemas.json', () => {
  it('uses the schema version of the JSON Schema', () => {
    expect(TELEMETRY_SCHEMA_VERSION).toBe(schemas['x-schema-version']);
  });

  it('only contains events whose source is backoffice_web, and all of them', () => {
    const backoffice = Object.entries(events).filter(([, s]) => s.properties.source.const === 'backoffice_web').map(([name]) => name).sort();
    expect(Object.keys(TELEMETRY_CATALOG).sort()).toEqual(backoffice);
  });

  it('includes the five mandatory business events, marked as mandatory', () => {
    for (const name of MANDATORY) expect(TELEMETRY_CATALOG[name]?.mandatory).toBe(true);
    expect(Object.entries(TELEMETRY_CATALOG).filter(([, r]) => r.mandatory).map(([n]) => n).sort()).toEqual([...MANDATORY].sort());
  });

  it.each(Object.keys(TELEMETRY_CATALOG))('%s: allowed/required/nonNullable match the schema', name => {
    const props = events[name].properties.properties;
    const rule = TELEMETRY_CATALOG[name];
    expect([...rule.allowed].sort()).toEqual(Object.keys(props.properties).sort());
    expect([...rule.required].sort()).toEqual([...props.required].sort());
    expect([...rule.nonNullable].sort()).toEqual(Object.entries(props.properties).filter(([, s]) => !nullable(s)).map(([k]) => k).sort());
  });
});
