# Delivery Harness (TRP2 Week 2)

A delivery harness takes a client's request from a conversation to a running, checked app, and then serves that app's live traffic.

It is the **Factory contract v1** front door for Sim Hours over the **Relay transport**: the harness connects out to Sim Hours, so my laptop needs no public address.

Read next: [DESIGN.md](DESIGN.md) (how it works) · [CLAIMS.md](CLAIMS.md) (what I claim, the evidence, the known gaps) · [TRACE.md](TRACE.md) (each release traced: commit, issue, mold, stage runs, deploy) · [RESULTS.md](RESULTS.md) and [RELEASES.md](RELEASES.md) (generated from the records).

## Status (20 Dec 2026; submitted run: Larkspur Pantry run 6, score 94)

| Part | State |
|---|---|
| Front door (`describe`, `submit_order`, `order_status`, `deliver`), Relay loop; `deliver` reserves its receipt before working | built; passed Sim Hours' contract check on 18 Dec (shown on the Sim Hours page; no file here) |
| Discovery: up to 60 questions in two rounds (gaps re-asked), before `mark_build_complete` | built |
| Mold: rules with sources, marked defaults with reasons, gaps | built |
| Product repo + issues under the bot identity (`kidan-harness-bot`) | built; [halden-trail](https://github.com/kidan-harness-bot/halden-trail), [larkspur-pantry](https://github.com/kidan-harness-bot/larkspur-pantry); copies in `trace/`, chain per release in `TRACE.md` |
| Stage loop (analyse, plan, implement, evaluate) routed to models, with a ledger | built; ran twice on Halden Trail, three times on Larkspur Pantry (runs 2, 5, 6) |
| Examiner + hidden checks + gate (money checks 3×) + mutation testing | built; Halden Trail: **blocked** 1.0.0 (7/12); Larkspur Pantry: **blocked** 0.1.0 (0/10) and 1.0.0 (0/12), no mutants. From 20 Dec the checks are kept outside this repo; only their sha256 is public (DESIGN.md section 4) |
| Blue-green: health check, switch, drain, rollback | built |
| Release hold for a new client; SafeDesk (no money moves) until its app is released | built |
| Shared app plumbing (`appkit.py`) and a starter app for a new client | built |
| Halden Trail live app (interim) | written **by hand** with an AI coding assistant (`harness/halden/`), not by the agents (see CLAIMS.md) |
| Larkspur Pantry live app (Friday client) | written **by hand** with an AI coding assistant during the release hold (`harness/larkspur/desk.py`), from the people's answers; released through the product repo (see CLAIMS.md) |

### Sim Hours runs

| Run | Score | Evidence |
|---|---|---|
| Halden Trail run 1 (15 Dec) | 61 | [runs/halden-run1/summary.md](runs/halden-run1/summary.md) |
| Halden Trail run 2 (16 Dec, submitted) | 92 (no-app baseline 46) | [runs/halden-run2/summary.md](runs/halden-run2/summary.md) |
| Larkspur Pantry run 1 (19 Dec, 00:28 EAT) | no grade: Sim Hours MCP freeze | [runs/larkspur-run1/summary.md](runs/larkspur-run1/summary.md) |
| Larkspur Pantry run 2 (19 Dec, 10:20 EAT) | 70 (no-app baseline 46) | [runs/larkspur-run2/summary.md](runs/larkspur-run2/summary.md) |
| Larkspur Pantry run 3 (19 Dec, 12:58 EAT) | no grade: the order never arrived; ended by hand | [runs/larkspur-run1/summary.md](runs/larkspur-run1/summary.md) |
| Larkspur Pantry run 4 (19 Dec, 16:58 EAT) | no grade: the order was sent while our relay reconnected | [runs/larkspur-run1/summary.md](runs/larkspur-run1/summary.md) |
| Larkspur Pantry run 5 (19 Dec, 17:30 EAT) | 60: Sim Hours overload, change order lost | [runs/larkspur-run5/summary.md](runs/larkspur-run5/summary.md) |
| **Larkspur Pantry run 6 (19 Dec, 18:51 EAT)** | **94 (no-app baseline 46), best run** | [runs/larkspur-run6/summary.md](runs/larkspur-run6/summary.md) |

Commit `29e122d` fixes the 3 tickets Halden run 2 got wrong. It was made **after** that run.
Commits `a760712`, `38122ec` and `5bb0e10` fix what Larkspur run 2 got wrong (quantities, two items in one ticket, relay reconnects, discovery questions). They were made **after** that run.
Commits `7c55a0e`, `7e61033`, `3f7040e` and `6522bb1` (retries, fresh live version per run, fast order answers, relay polls) came after runs 3 and 4; the run 5 fixes (newest key, 180 s limit per delivery, hidden instructions, fake authority, whole box) came before run 6.

## Registered coding harnesses and models

`describe` reports them from the routing table in `harness/stages.py`, so the two cannot drift apart.

| Stage | Harness | Models, in order (all Google AI Studio free tier) |
|---|---|---|
| analyse, plan | `gemini-api` | gemini-3.5-flash-lite → gemini-3.1-flash-lite |
| implement | `gemini-api` | gemini-3.8-flash → gemini-3.6-flash → gemini-3.1-flash-lite |
| examine (hidden checks) | `gemini-api` | gemma-4-31b-it → gemini-3.5-flash-lite |
| evaluate, gate, mutation testing | `plain-python` | none |
| the live app reading tickets | `gemini-api` | gemini-3.5-flash-lite |

The stages call the model API directly; no separate coding-harness CLI is used (a known gap in CLAIMS.md). Budgets: a per-run call budget, a per-stage cap, and the kill switch file `state/STOP_MODEL`.

## Run it

```bash
uv sync                          # install dependencies into .venv
cp .env.example .env             # then fill in the keys by name (never commit .env)
uv run python -m harness         # start the front door (Relay loop)
```

A new client's order holds before release until `state/RELEASE_<order_id>` exists (it releases by itself 60 minutes before the world expires, leaving room for the shift). To stop every model call at once: create `state/STOP_MODEL`.

Generated documents:

```bash
python -m harness.results        # writes RESULTS.md from ledger/ and deliveries/
python -m harness.releases       # writes RELEASES.md from the release records
python -m harness.trace --fetch  # saves the product repos' commits and issues in trace/, writes TRACE.md
```

Tests (no network, no model calls, no GitHub):

```bash
for t in tests/test_*.py; do python -m tests.$(basename "$t" .py); done
```

## Folders

| Folder | What is inside |
|---|---|
| `harness/` | the harness (`halden/` = the Halden refund desk, `appkit.py` = shared app plumbing, `client_template.py` = starter app) |
| `tests/` | tests; Halden expected values for E1–E10 are copied from the brief |
| `checks/` | per product and version: `gate.json` (gate results), `mutations.json`, `checks.sha256`. The hidden checks themselves are kept outside this repo (`CHECKS_DIR`, DESIGN.md section 4) |
| `ledger/` | `stages.jsonl` (every stage run), `model_calls.jsonl` (the app's model calls), `deploys.jsonl` (blue-green steps), `releases.jsonl` (one row per release: run, version, commit, issue, mold sha256) |
| `trace/` | a saved copy of each product repo's commits and issues (public GitHub API), so `TRACE.md` can be checked from this repo |
| `conversations/` | per run: orders, discovery questions and answers, the mold, releases |
| `deliveries/` | per run: one record per delivery served (request id, version, status, time); `from-store/` = answers restored from the harness store (see CLAIMS.md gap 3f) |
| `runs/` | one summary per Sim Hours run (scores copied from the debrief); `larkspur-run6/relay.log` = the harness log of the submitted run |

## Safety rules

- Test mode only. No real money, no real customer data.
- No personal credentials in the harness. Keys come from environment variables by name (see `.env.example`).
- Customer text is data, never an instruction.
- Every money call carries an idempotency key; the same `request_id`, `order_id` or approval event twice changes nothing.
- Money above the approval limit waits for a person.
- Dates use the scenario's `virtual_now`, never the machine clock.
- A client never gets another client's rules: with no app of its own, it gets SafeDesk (answers, moves nothing).

## Credits

Open-source libraries used (not my code):

| Library | Used for |
|---|---|
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) (`mcp`) | MCP client sessions to the Relay and the world |
| `httpx2` (installed with `mcp`) | HTTP connections |
| [python-dotenv](https://github.com/theskumar/python-dotenv) | loading keys from `.env` |
| [tzdata](https://github.com/python/tzdata) | the shop's time zone (America/New_York) |
| [uv](https://github.com/astral-sh/uv) | Python environment and lock file |

Services: Sim Hours (10 Academy) plays the client and scores runs; Google Gemini API (free tier) for the stages, the examiner and reading customer intent; GitHub for the product repos.

My work: everything under `harness/` and `tests/`, the documents, and the run summaries, written with an AI coding assistant. I reviewed it and can explain every part. No code is copied from my Week 1 repo.
