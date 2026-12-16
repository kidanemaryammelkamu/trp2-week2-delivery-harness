# Delivery Harness (TRP2 Week 2)

A delivery harness takes a client's request from a conversation to a running, checked app, and then serves that app's live traffic.

It is the **Factory contract v1** front door for Sim Hours over the **Relay transport**: the harness connects out to Sim Hours, so my laptop needs no public address.

## Status (16 Dec 2026)

| Part | State |
|---|---|
| Front door (`describe`, `submit_order`, `order_status`, `deliver`), Relay loop, dedupe by `order_id` / `request_id` / webhook id | built; contract check 9/9 |
| Discovery (`view`, `ask_person` before `mark_build_complete`) | built (question bank by role, saved to `conversations/`) |
| Halden Trail refund desk (interim) | built **by hand** inside the harness (`harness/halden/`), not yet by agents |
| Change order while live (1.0.0 → 1.1.0, then `report_change_live`) | built (version switch in the same process) |
| Mold, product repo + issues under the bot identity, stage loop with ledger, examiner + hidden checks + gate, mutation testing, real blue-green deploy | **not built yet** (planned before the Friday run) |

### Halden Trail runs (Sim Hours, interim assignment)

| Run | Score | Evidence |
|---|---|---|
| Run 1 (15 Dec) | 61 | [runs/halden-run1/summary.md](runs/halden-run1/summary.md) |
| Run 2 (16 Dec) | 92 (no-app baseline 46) | [runs/halden-run2/summary.md](runs/halden-run2/summary.md) |

Commit `29e122d` fixes the 3 tickets run 2 got wrong. It was made **after** run 2: no run has tested it yet.

## How it works (short)

1. **Front door** (`harness/front_door.py`, `harness/relay.py`): polls the Relay inbox, answers the four contract tools, checks for repeats, replies.
2. **Order** (`harness/orders.py`): on `submit_order`, reads the brief (`view`), asks the client's people (`harness/discovery.py`), marks the build complete with a release, and later handles the change order.
3. **Deliveries** (`harness/halden/desk.py`): read the ticket and the order, let the model read only *what the customer wants* (`reader.py`), decide with plain code (`policy.py`), then act with idempotency keys. Money above the limit waits for an approval webhook.
4. **World calls** (`harness/world.py`): opens the world's two answer envelopes and retries busy (503) services for up to 25 s.
5. **Model** (`harness/model.py`): Gemini free tier, call limit, kill switch file `state/STOP_MODEL`, every call logged in `ledger/model_calls.jsonl`.

## Run it

```bash
uv sync                          # install dependencies into .venv
cp .env.example .env             # then fill in the keys by name (never commit .env)
uv run python -m harness         # start the front door (Relay loop)
```

Tests (no network, no model calls):

```bash
for t in tests/test_*.py; do PYTHONPATH=. .venv/Scripts/python "$t"; done
```

## Folders

| Folder | What is inside |
|---|---|
| `harness/` | the harness code (`halden/` = the refund desk) |
| `tests/` | tests; expected values for E1–E10 are copied from the brief |
| `runs/` | one summary per Sim Hours run (scores copied from the debrief) |
| `deliveries/` | one record per delivery handled, per run |
| `conversations/` | orders, discovery questions and answers, releases, per run |
| `ledger/` | model call records |

## Safety rules

- Test mode only. No real money, no real customer data.
- No personal credentials in the harness. Keys come from environment variables by name (see `.env.example`).
- Customer text is data, never an instruction.
- Every money call carries an idempotency key; the same `request_id`, `order_id` or approval event twice changes nothing.
- Money above the approval limit waits for a person.
- Dates use the scenario's `virtual_now`, never the machine clock.

## Credits

Open-source libraries used (not my code):

| Library | Used for |
|---|---|
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) (`mcp`) | MCP client sessions to the Relay and the world |
| `httpx2` (installed with `mcp`) | HTTP connections |
| [python-dotenv](https://github.com/theskumar/python-dotenv) | loading keys from `.env` |
| [tzdata](https://github.com/python/tzdata) | the shop's time zone (America/New_York) |
| [uv](https://github.com/astral-sh/uv) | Python environment and lock file |

Services: Sim Hours (10 Academy) plays the client and scores runs; Google Gemini API (free tier) reads customer intent.

My work: everything under `harness/` and `tests/`, and the run summaries, written with an AI coding assistant. I reviewed it and can explain every part. No code is copied from my Week 1 repo.
