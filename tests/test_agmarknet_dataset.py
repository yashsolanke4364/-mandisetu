"""Tests for the bundled AGMARKNET CSV price board."""

import asyncio

import httpx

from app.config import Settings
from app.main import create_app


def get_dataset_prices(commodity_id):
    app = create_app(
        Settings(environment="test", session_secret="test-session-secret", docs_enabled=False)
    )

    async def request():
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.get(
                    "/api/prices/dataset", params={"commodity_id": commodity_id}
                )

    return asyncio.run(request())


def test_dataset_prices_keep_published_metadata_without_invented_locations():
    response = get_dataset_prices("onion")

    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "agmarknet_csv_snapshot"
    assert data["data_as_of"] == "2026-12-09"
    assert "Grade A" in data["grades"]
    assert data["rows"]
    for row in data["rows"]:
        assert row["commodity_id"] == "onion"
        assert row["source"] == "agmarknet_csv_snapshot"
        assert row["provenance"] == "verified"
        assert row["reported_on"] == data["data_as_of"]
        assert row["min_price"] <= row["modal_price"] <= row["max_price"]
        assert "market_id" not in row
        assert "arrival_quintals" not in row


def test_csv_aliases_cover_paddy_and_soybean():
    paddy = get_dataset_prices("paddy").json()
    soybean = get_dataset_prices("soybean").json()

    assert paddy["rows"]
    assert soybean["rows"]
    assert all(row["commodity_id"] == "paddy" for row in paddy["rows"])
    assert all(row["commodity_id"] == "soybean" for row in soybean["rows"])


def test_selling_comparison_keeps_its_existing_demo_price_source():
    app = create_app(
        Settings(environment="test", session_secret="test-session-secret", docs_enabled=False)
    )

    async def request():
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.post(
                    "/api/compare",
                    json={
                        "commodity_id": "onion",
                        "grade": "Grade A",
                        "quantity_quintals": 45,
                        "origin_lat": 20.08,
                        "origin_lon": 74.11,
                    },
                )

    response = asyncio.run(request())

    assert response.status_code == 200
    options = response.json()["result"]["options"]
    assert options
    assert {option["net"]["price_source"] for option in options} == {"snapshot_demo"}
