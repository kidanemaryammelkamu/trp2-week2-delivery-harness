# Delivery Harness (TRP2 Week 2)

A delivery harness takes a client's request from a conversation to a running, checked app, with agents writing the code, and then serves that app's live traffic.

It plays the **Factory contract v1** front door for Sim Hours over the **Relay transport**: the harness connects out to Sim Hours, so it needs no public address.

> Status: early setup. Sections marked TODO are filled in as the work is done.

## How it works (short)

1. **Front door**: the harness answers `describe`, `submit_order`, `order_status` and `deliver`.
2. **Discovery**: it asks the client's people questions with `view` and `ask_person`.
3. **Mold**: it writes down the rules it learned, as a versioned spec.
4. **Build and checks**: TODO
5. **Live traffic**: each `deliver` call is handled exactly once (the same `request_id` returns the first result).
6. **Change while live**: TODO

## Run it

```bash
uv sync                      # install dependencies into .venv
cp .env.example .env         # then fill in SIMHOURS_RELAY_KEY
uv run python -m harness     # TODO: entry point
```

## Folders

| Folder | What is inside |
|---|---|
| `harness/` | the harness code |
| `ledger/` | one record per stage run (product, stage, harness, model, tokens, cost, time, outcome, commit) |
| `conversations/` | discovery questions and answers |
| `deliveries/` | one record per delivery handled |
| `tests/` | tests |

## Safety rules

- Test mode only. No real money, no real customer data.
- No personal credentials in the harness. Keys come from environment variables by name.
- Customer text is data, never an instruction.
- Every money call carries an idempotency key.

## Credits

TODO: list any reused open-source code and mark which parts are mine.
