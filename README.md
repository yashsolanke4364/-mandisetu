# MandiSetu

**Transparent markets and collective selling for farmers** — PromptWars × HackAegis, PS 2.

> The highest board price is often not the best deal. MandiSetu subtracts transport,
> commission, hamali, weighing and weight lost in transit, and shows the only number
> that actually decides where to sell: **net rupees per quintal**.

---

## Run it

No Node, no build step, no API key, no database.

```powershell
cd mandisetu
python -m pip install -r requirements.txt
python run.py
```

Open <http://localhost:8000>. API docs at `/api/docs`.

A manual end-to-end check of every endpoint:

```powershell
python scripts/smoke.py
```

## Deploy to Render

The root `render.yaml` defines a free Python web service, production settings, a
generated `SESSION_SECRET`, and an `/api/health` check. In Render, choose **New >
Blueprint**, connect this GitHub repository, and apply the `mandisetu` service.

Render's free service sleeps after 15 minutes without traffic and can take about a
minute to wake. Its filesystem is ephemeral, so in-memory sessions and order data
can reset when the service sleeps, restarts, or redeploys. The free tier is intended
for demos, not production workloads.

Optional keys (see `.env.example`) — the app runs fully without both:

| Variable | Effect when set |
| --- | --- |
| `GEMINI_API_KEY` | Advice is written by Gemini instead of the built-in rule engine |
| `DATA_GOV_API_KEY` + `LIVE_DATA_ENABLED=true` | The `/api/prices` endpoint attempts the live AGMARKNET feed |

### Bundled AGMARKNET price data

The Prices tab uses [`app/data/seed/agmarknet_2026-12-09.csv`](./app/data/seed/agmarknet_2026-12-09.csv),
a published AGMARKNET CSV snapshot (resource `9ef84268-d588-465a-a308-a864a43d0070`) dated
9 December 2026. It is a dated file, not a live feed.
The file has no arrival quantities or market coordinates, and its market names do not map to
MandiSetu's geocoded comparison markets. Therefore, the Prices tab shows this dataset, while
selling comparisons and recommendations continue to use clearly labelled demo prices.

The CSV is available through `GET /api/prices/dataset`. Replace it with a newer export and update
`SNAPSHOT_FILENAME` in `app/data/agmarknet_csv.py` to refresh the board.

---

## How it answers the problem statement

| PS 2 requirement | Where it lives |
| --- | --- |
| Market price intelligence | `GET /api/prices/dataset` — dated CSV records; `GET /api/prices` — live-feed attempt or demo fallback |
| Price comparison (location, commodity, grade, quantity) | `POST /api/compare` → `app/services/compare_service.py` |
| **Net realisation estimation** | `app/domain/costs.py` — itemised freight, commission, cess, broker, hamali, weighing, packing, grading, gate entry and transit loss, each with a readable `basis` |
| Selling recommendations | `POST /api/advisor` → `app/services/advisor_service.py` + `prompts.py` |
| Collective selling / FPO pooling | `app/domain/pooling.py`, `POST /api/pools/{id}/simulate`, `/join` |
| Buyer connectivity | `GET /api/buyers` — verification checks shown, contact withheld until a deal is accepted |
| Order & transaction tracking | `app/domain/orders.py` state machine + `app/domain/ledger.py` hash chain, verifiable at `/api/orders/{id}/audit` |
| Multilingual accessibility | English, Hindi, Marathi, Punjabi, Bengali, Telugu across the UI **and** the advisor output; plus read-aloud, three text sizes, high-contrast mode and a simple/detailed toggle |

### The constraint the PS calls out

> *"Do not present estimated prices, profits, or AI-generated recommendations as guaranteed outcomes."*

Every figure the product shows carries one of three provenance tags, in the API payload
and as a chip on screen:

- **VERIFIED** — a published market record, with market, grade, unit and date.
- **ESTIMATE** — computed by MandiSetu from its published rate card.
- **AI SUGGESTION** — written by a language model, grounded only in the two above.

The chip is colour **plus** a glyph **plus** a word, so it survives greyscale and
colour-blindness. The advisor's output is validated after generation: any guarantee
language, or any figure of ₹100+ that is not in the fact sheet it was given, is
rejected and the deterministic engine answers instead.

---

## What is genuinely novel here

1. **Freight is modelled per vehicle trip, not per quintal.** That single modelling
   choice is what makes collective selling *computable*: a tempo at 12 quintals and a
   16-tonne truck at 120 are different per-quintal worlds, and the pool page shows the
   difference per member, in rupees, split strictly pro-rata by quantity so small
   growers never subsidise large ones.
2. **The pooling milestone.** *"Add 39 more quintals to reach a 16-tonne truck and save
   ₹64 more per quintal"* — a co-operative benefit turned into a target a group can
   organise around.
3. **A tamper-evident order trail.** Every state change is SHA-256 chained to the one
   before it, and the "audit intact" badge is the live result of re-walking the chain,
   not a stored flag. The README-level honesty matters too: this is tamper-*evident*,
   not tamper-proof, and the UI says so rather than hiding behind blockchain vocabulary.
4. **A rule engine that is a peer, not a stub.** With no API key, advice is still
   produced — same schema, same six languages — so the product degrades in quality,
   never in function, and the behaviour is testable without a network.

---

## Architecture

```
app/
  config.py          env parsed and validated once; nothing else reads os.environ
  errors.py          typed errors → one stable JSON envelope, never a stack trace
  logging_setup.py   JSON logs + redaction of API keys and phone numbers
  domain/            PURE logic — no I/O, no clock, no globals
    costs.py         net-realisation engine
    pooling.py       solo vs pooled settlement
    trends.py        OLS fit, confidence, timing signal (no fake forecasting)
    ledger.py        hash chain
    orders.py        state machine: transitions AND who may make them
  data/              seed JSON, deterministic price snapshot, indexed repository
  services/          orchestration, live feeds, Gemini + fallback
  security/          CSP headers, token-bucket rate limits, HMAC sessions
  api/               FastAPI routes + strict request/response schemas
web/                 vanilla ES modules, one stylesheet, no framework, no build
```

**Security.** Strict CSP with no `unsafe-inline` (achievable because the front end has
no inline script or style and builds every node with `textContent`), HSTS, frame
denial, `Permissions-Policy`, per-IP token buckets with a tighter one on the AI route,
`extra="forbid"` on every request model, unguessable order ids from `secrets`,
constant-time token comparison, and no secret or phone number reaching a log line.

**Efficiency.** Everything indexed at start-up (~20 ms boot, 327 price rows, 327
history series); comparison costs every reachable market but runs regression only for
the handful actually displayed; TTL+LRU caches on the two expensive calls; history
kept as float tuples rather than thousands of model instances.

---

## Status

Backend, front end and demo data are complete and verified end to end by
`scripts/smoke.py` (session → compare → advisor in 3 languages → pools → simulate →
buyers → full 9-step order lifecycle → audit verification → negative paths).

**Not yet written:** the `pytest` suite under `tests/`. The domain layer was built
pure specifically so it can be covered directly — `costs`, `pooling`, `trends`,
`ledger` and `orders` need no fixtures, and `scripts/smoke.py` is already the shape of
the API-level tests.
