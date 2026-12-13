"""Read-only: current state of the 4 source events and the reporting schema in Nexova-test (no secrets)."""
from sqlalchemy import text
from app.sql_database import database_url_from_environment, get_engine
u = database_url_from_environment()
assert "onnfoktgfezvwhxaamse" in f"{u.username} {u.host}", "NOT Nexova-test: stop"
print("target: Nexova-test (onnfoktgfezvwhxaamse), read-only transaction")
with get_engine().connect() as c:
    c.execute(text("SET TRANSACTION READ ONLY"))
    print("telemetry_events total:", c.execute(text("select count(*) from telemetry_events")).scalar())
    q = """select event_type, tags->>'office', tags->>'programme_id', tags->>'currency', count(*),
                  count(distinct tags->'_envelope'->>'eventId'), min("timestamp")::date, max("timestamp")::date,
                  sum((tags->>'total_cost_minor')::bigint)
           from telemetry_events
           where event_type in ('inbound_order_created','outbound_order_created','stock_threshold_triggered','kit_cost_variance_detected')
           group by 1,2,3,4 order by 1,2,3"""
    print("event_type | office | programme_id | currency | rows | distinct eventId | first | last | sum total_cost_minor")
    for r in c.execute(text(q)): print(" | ".join(str(x) for x in r))
    print("assets with programme_id:", c.execute(text("select count(*) filter (where programme_id is not null), count(*) from inventory_assets")).one())
    print("schema reporting exists:", c.execute(text("select exists(select 1 from pg_namespace where nspname='reporting')")).scalar())
    c.rollback()
