"""API signals the backoffice turns into telemetry events (stock_threshold_triggered,
kit_cost_variance_detected, direct_stock_edit_rejected); see docs/telemetry/telemetry-plan.md."""

import pytest

from app.routes.inventory import detect_cost_variance, threshold_crossed
from tests.test_inventory import auth_headers, create_asset, inventory_client  # noqa: F401 (fixture)


def inbound(client, asset_id, cost, quantity=10, supplier_id=1, office="Valencia"):
    payload = {"asset_id": asset_id, "quantity": quantity, "supplier_id": supplier_id, "unit_cost_minor": cost, "office": office}
    return client.post("/inventory/orders/inbound", json=payload, headers=auth_headers())


def outbound(client, asset_id, quantity, office="Valencia"):
    payload = {"asset_id": asset_id, "quantity": quantity, "exit_type": "consumption", "assigned_to": None,
               "recipient_type": "candidate", "office": office}
    return client.post("/inventory/orders/outbound", json=payload, headers=auth_headers())


@pytest.mark.parametrize("history,cost,expected", [
    ([1250, 1250], 2000, None),                       # fewer than 3 previous orders: no baseline
    ([1250, 1250, 1250], 1370, None),                 # +9.6 %: within 10 %
    ([1250, 1250, 1250], 1450, ("increase", 16.0)),
    ([1250, 1250, 1250, 1300, 1200], 1000, ("decrease", -20.0)),
    ([1000, 1000, 1000, 1000, 1000, 5000], 1000, None),  # only the last 5 count
])
def test_cost_variance_rule(history, cost, expected):
    result = detect_cost_variance(history, cost, 10.0)
    if expected is None:
        assert result is None
    else:
        assert (result.direction, result.variance_pct) == expected
        assert result.threshold_pct == 10.0


def test_threshold_fires_only_on_the_downward_crossing():
    assert threshold_crossed(7, 4, 5)
    assert threshold_crossed(6, 5, 5)
    assert not threshold_crossed(5, 3, 5)   # already at/below the minimum
    assert not threshold_crossed(9, 6, 5)


def test_products_expose_briefing_fields_and_office_currency(inventory_client):
    client, _, _ = inventory_client
    created = create_asset(client, sku="BRF-1", office="Miami", min_stock=3).json()
    assert {k: created[k] for k in ("category", "programme_id", "min_stock", "currency")} == {
        "category": "onboarding_equipment", "programme_id": "onboarding-soporte", "min_stock": 3, "currency": "USD"}
    assert create_asset(client, sku="BRF-2", programme_id="Ventas B2B").status_code == 422
    assert create_asset(client, sku="BRF-3", category="hardware").status_code == 422
    missing = {"name": "x", "sku": "BRF-4", "category": "certification", "office": "Valencia"}
    assert client.post("/inventory/products", json=missing, headers=auth_headers()).status_code == 422


def test_inbound_returns_cost_variance_against_supplier_history(inventory_client):
    client, _, _ = inventory_client
    asset = create_asset(client).json()
    for _ in range(3):
        body = inbound(client, asset["id"], 1250).json()
        assert body["cost_variance"] is None
    assert body["currency"] == "EUR" and body["supplier"] == "Imprenta Turia" and body["stock_after"] == 30
    spike = inbound(client, asset["id"], 1450)
    assert spike.status_code == 201
    assert spike.json()["cost_variance"] == {"baseline_unit_cost_minor": 1250, "baseline_sample_size": 3,
                                             "variance_pct": 16.0, "threshold_pct": 10.0, "direction": "increase"}


def test_inbound_requires_an_active_directory_supplier_and_cost(inventory_client):
    client, _, _ = inventory_client
    asset = create_asset(client).json()
    assert inbound(client, asset["id"], 100, supplier_id=2).status_code == 422   # suspended
    assert inbound(client, asset["id"], 100, supplier_id=99).status_code == 422  # unknown
    legacy = {"asset_id": asset["id"], "quantity": 1, "supplier": "free text", "office": "Valencia"}
    assert client.post("/inventory/orders/inbound", json=legacy, headers=auth_headers()).status_code == 422


def test_outbound_reports_threshold_crossing_once(inventory_client):
    client, _, _ = inventory_client
    asset = create_asset(client, min_stock=5).json()
    inbound(client, asset["id"], 100, quantity=8)
    first = outbound(client, asset["id"], 3).json()
    assert (first["stock_before"], first["stock_after"], first["threshold"], first["threshold_crossed"]) == (8, 5, 5, True)
    assert first["recipient_type"] == "candidate" and first["currency"] == "EUR"
    second = outbound(client, asset["id"], 2).json()
    assert (second["stock_after"], second["threshold_crossed"]) == (3, False)


@pytest.mark.parametrize("method", ["put", "patch"])
def test_direct_stock_edit_is_rejected_with_context(inventory_client, method):
    client, engine, _ = inventory_client
    asset = create_asset(client).json()
    response = getattr(client, method)(f"/inventory/products/{asset['id']}", json={"current_stock": 100}, headers=auth_headers())
    assert response.status_code == 405 and response.headers["allow"] == "GET"
    assert response.json() == {
        "detail": response.json()["detail"], "code": "direct_stock_edit_rejected",
        "product": {"id": asset["id"], "office": "Valencia", "category": "onboarding_equipment",
                    "programme_id": "onboarding-soporte", "currency": "EUR"},
        "attempted_fields": ["current_stock"], "attempted_value": 100}
    assert client.get(f"/inventory/products/{asset['id']}").json()["current_stock"] == 0
    unknown = client.patch("/inventory/products/999", json={"name": "x"}, headers=auth_headers()).json()
    assert unknown["product"] is None and unknown["attempted_fields"] == ["other"] and unknown["attempted_value"] is None


def test_supplier_options_hide_contacts_and_inactive(inventory_client):
    client, _, _ = inventory_client
    assert client.get("/inventory/suppliers", headers=auth_headers()).json() == [{"id": 1, "name": "Imprenta Turia", "currency": "EUR"}]
