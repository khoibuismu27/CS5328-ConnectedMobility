"""Copy into backend/tests/teams/ in the integrated class checkout.

Uses the real mobility, twin and traffic services, not mock twin functions.
Fails (rather than skips) if the cross-team implementation is absent.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.teams.team2_traffic import lab_map, vehicle_source


def test_mobility_to_twin_to_traffic(user_client, device_headers, db_session):
    # The map data is the source of truth for a deterministic in-zone test.
    node = lab_map.load_nodes()[0]
    device_id = f"review-{uuid4().hex}"
    registered = user_client.post("/mobility/devices", json={"device_id": device_id})
    assert registered.status_code == 201, registered.text
    now = datetime.now(timezone.utc)
    sample = {
        "device_id": device_id,
        "timestamp": now.isoformat(),
        "position": {"x": node.x, "y": node.y, "heading_deg": 0.0},
        "speed_mps": 0.25,
        "battery_pct": 80.0,
    }
    response = user_client.post("/mobility/telemetry", json=sample, headers=device_headers)
    assert response.status_code == 202, response.text
    latest = user_client.get("/mobility/telemetry/latest")
    assert latest.status_code == 200, latest.text
    assert next(v for v in latest.json() if v["device_id"] == device_id)["position"] == sample["position"]
    snapshot = user_client.get("/twin/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    twin = next(v for v in snapshot.json()["vehicles"] if v["vehicle_id"] == device_id)
    assert twin["position"] == sample["position"]
    assert twin["speed_mps"] == sample["speed_mps"]
    # Unique ID proves the traffic source is the actual twin, not replay.
    vehicles = vehicle_source.current_vehicles(db_session)
    observed = next(v for v in vehicles if v.vehicle_id == device_id)
    assert observed.speed_mps == sample["speed_mps"]
    conditions = user_client.get("/traffic/conditions")
    assert conditions.status_code == 200, conditions.text
    zone_id = lab_map.nearest_node(node.x, node.y).zone_id
    zone = next(z for z in conditions.json() if z["zone_id"] == zone_id)
    assert zone["vehicle_count"] == 1
    assert zone["average_speed_mps"] == sample["speed_mps"]

    late = {**sample, "timestamp": (now - timedelta(seconds=1)).isoformat(),
            "speed_mps": 1.0}
    response = user_client.post("/mobility/telemetry", json=late, headers=device_headers)
    assert response.status_code == 202, response.text
    snapshot = user_client.get("/twin/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    twin_after = next(v for v in snapshot.json()["vehicles"] if v["vehicle_id"] == device_id)
    assert twin_after == twin
    latest = user_client.get("/mobility/telemetry/latest")
    assert latest.status_code == 200, latest.text
    assert next(v for v in latest.json() if v["device_id"] == device_id)["speed_mps"] == sample["speed_mps"]
