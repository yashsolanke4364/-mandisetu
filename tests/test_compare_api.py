"""Regression tests for the farmer-facing market comparison contract."""

import asyncio

import httpx
import pytest
from app.config import Settings
from app.main import create_app


def post_compare(body):
    app = create_app(
        Settings(environment="test", session_secret="test-session-secret", docs_enabled=False)
    )

    async def send():
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.post("/api/compare", json=body)

    return asyncio.run(send())


def test_compare_ranks_markets_and_labels_price_and_cost_provenance():
    response = post_compare(
        {
            "commodity_id": "onion",
            "grade": "Grade A",
            "quantity_quintals": 45,
            "origin_lat": 20.08,
            "origin_lon": 74.11,
        }
    )

    assert response.status_code == 200
    data = response.json()
    options = data["result"]["options"]
    assert options
    assert [option["rank"] for option in options] == list(range(1, len(options) + 1))
    assert options[0]["net"]["price_provenance"] == "verified"
    assert options[0]["net"]["cost_provenance"] == "estimate"
    assert options[0]["net"]["net_total"] == pytest.approx(
        options[0]["net"]["gross_total"] - options[0]["net"]["deductions_total"],
        abs=0.02,
    )


@pytest.mark.parametrize("distance", [0, 1501])
def test_compare_rejects_distance_outside_supported_range(distance):
    response = post_compare(
        {
            "commodity_id": "onion",
            "grade": "Grade A",
            "quantity_quintals": 45,
            "origin_lat": 20.08,
            "origin_lon": 74.11,
            "max_distance_km": distance,
        }
    )

    assert response.status_code == 422
