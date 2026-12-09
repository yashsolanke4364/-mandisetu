"""Manual smoke check: exercises every public endpoint against the demo data.

    python scripts/smoke.py

Prints a compact report. Useful when demoing or after changing the cost engine;
the real assertions live in ``tests/``.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("LOG_LEVEL", "ERROR")

from fastapi.testclient import TestClient  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.main import create_app  # noqa: E402


def main() -> int:
    app = create_app(load_settings())
    logging.getLogger().setLevel(logging.ERROR)
    failures = 0

    with TestClient(app) as client:
        logging.getLogger().setLevel(logging.ERROR)

        def check(label: str, response, expected: int = 200) -> bool:
            nonlocal failures
            ok = response.status_code == expected
            if not ok:
                failures += 1
                print(f"FAIL {label}: {response.status_code} {response.text[:300]}")
            return ok

        # --- Session ---------------------------------------------------
        session = client.post("/api/session", json={"role": "farmer"})
        check("session", session)
        auth = {"Authorization": f"Bearer {session.json()['token']}"}

        # --- Comparison ------------------------------------------------
        body = {
            "commodity_id": "onion",
            "grade": "Grade A",
            "quantity_quintals": 45,
            "origin_lat": 20.08,
            "origin_lon": 74.11,
        }
        res = client.post("/api/compare", json=body)
        if check("compare", res):
            data = res.json()
            print(
                f"compare: best beats nearest by ₹{data['headline_gain_total']:,.0f} "
                f"(₹{data['headline_gain_per_quintal']:,.0f}/qtl)"
            )
            for opt in data["result"]["options"][:4]:
                net = opt["net"]
                print(
                    f"  #{opt['rank']} {opt['market']['name'][:30]:<30} "
                    f"modal ₹{net['modal_price_per_quintal']:>8,.0f}  "
                    f"net/qtl ₹{net['net_per_quintal']:>8,.0f}  "
                    f"{net['distance_km']:>6.1f} km  keeps {net['realization_pct']:.0f}%"
                )
            trend = data["result"]["options"][0]["trend"]
            if trend:
                print(f"  trend: {trend['signal']} ({trend['confidence']} confidence)")

        # --- Advisor ---------------------------------------------------
        for language in ("en", "hi", "mr"):
            res = client.post("/api/advisor", json={**body, "language": language})
            if check(f"advisor[{language}]", res):
                answer = res.json()["answer"]
                print(f"advisor[{language}] via {answer['generator']}: {answer['headline']}")

        # --- Pools -----------------------------------------------------
        res = client.get("/api/pools", params={"with_economics": "true"})
        if check("pools", res):
            for card in res.json()["pools"]:
                eco = card["economics"]
                print(
                    f"pool {card['pool']['id']:<28} {card['total_quintals']:>7.1f} qtl  "
                    f"gain ₹{eco['gain_per_quintal']:>6,.0f}/qtl  "
                    f"total ₹{eco['total_gain']:>9,.0f}  via {eco['vehicle_id']}"
                )
                if eco["next_milestone_quintals"]:
                    print(
                        f"     next milestone: +{eco['next_milestone_quintals']:.0f} qtl "
                        f"→ ₹{eco['next_milestone_extra_gain_per_quintal']:,.0f}/qtl more"
                    )

        res = client.post(
            "/api/pools/pool-niphad-onion-01/simulate",
            json={"quantity_quintals": 12, "distance_to_hub_km": 8},
        )
        if check("pool simulate", res):
            sim = res.json()
            print(
                f"simulate join 12 qtl: ₹{sim['your_gain_total']:,.0f} better off "
                f"(₹{sim['your_gain_per_quintal']:,.0f}/qtl)"
            )

        # --- Buyers ----------------------------------------------------
        res = client.get("/api/buyers", params={"commodity_id": "onion", "quantity_quintals": 45})
        if check("buyers", res):
            for card in res.json()["buyers"][:3]:
                print(
                    f"buyer {card['buyer']['name'][:30]:<30} {card['verification_level']:<9} "
                    f"missing={len(card['missing_checks'])} contact={card['contact_available']}"
                )

        # --- Order lifecycle -------------------------------------------
        res = client.post(
            "/api/orders",
            json={
                "commodity_id": "onion",
                "grade": "Grade A",
                "quantity_quintals": 45,
                "market_id": "vashi",
            },
            headers=auth,
        )
        if check("order create", res, 201):
            order_id = res.json()["order"]["id"]
            print(f"order {order_id} -> {res.json()['order']['status']}")

            buyer_session = client.post("/api/session", json={"role": "buyer"})
            buyer_auth = {"Authorization": f"Bearer {buyer_session.json()['token']}"}

            steps = [
                ("list", auth, {}),
                ("offer", buyer_auth, {"buyer_id": "annapurna-retail", "price_per_quintal": 1900}),
                ("accept", auth, {}),
                ("dispatch", auth, {}),
                ("deliver", buyer_auth, {}),
                ("quality_check", buyer_auth, {}),
                ("raise_invoice", auth, {}),
                ("pay", buyer_auth, {}),
                ("close", auth, {}),
            ]
            for action, headers, extra in steps:
                res = client.post(
                    f"/api/orders/{order_id}/actions",
                    json={"action": action, **extra},
                    headers=headers,
                )
                if check(f"order {action}", res):
                    payload = res.json()
                    print(
                        f"  {action:<14} -> {payload['order']['status']:<16} "
                        f"audit_valid={payload['audit']['valid']} "
                        f"entries={payload['audit']['entries']}"
                    )

            res = client.get(f"/api/orders/{order_id}/audit", headers=auth)
            if check("audit", res):
                print(f"audit chain verified: {res.json()['verification']}")

            # Terminal state must refuse further changes.
            res = client.post(
                f"/api/orders/{order_id}/actions", json={"action": "dispatch"}, headers=auth
            )
            check("terminal order rejects action", res, 409)

        # --- Negative paths --------------------------------------------
        check("unknown commodity", client.get("/api/prices", params={"commodity_id": "unobtanium"}), 404)
        check("bad quantity", client.post("/api/compare", json={**body, "quantity_quintals": -5}), 422)
        check("unknown field", client.post("/api/compare", json={**body, "oops": 1}), 422)
        check("order needs session", client.get("/api/orders"), 401)

    print("\nFAILURES:", failures)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
