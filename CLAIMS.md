# CLAIMS.md: what this harness claims, and the file behind each claim

Draft started 18 Dec 2026, before the Friday run. Rows marked `TODO_RUN` are
filled only from the Friday run's own records. A claim with no file is not made.

## Claims and evidence

| # | Claim | Evidence |
|---|---|---|
| 1 | The front door passes Sim Hours' contract check over the relay (9 of 9 rules that apply to relay; the 2 signature rules do not apply over relay) | Sim Hours → My agents → Endpoints, contract check 18 Dec 2026 00:08 EAT. TODO: attach screenshot |
| 2 | Halden Trail run 2 (the submitted interim run) scored 92 | Sim Hours debrief of run 2; each delivery in `deliveries/halden-run2/` (52 files) |
| 3 | `deliver` acts at most once per `request_id`: the receipt is reserved before work; a copy that arrives at the same moment waits for and returns the first result; a crashed try frees the receipt for the retry | `harness/front_door.py` (`deliver`), `tests/test_front_door.py` |
| 4 | Same `request_id` with a different body returns the first result (the contract says deliver is idempotent on `request_id`) and the mismatch is recorded | `harness/front_door.py` (`delivery_conflict`), `tests/test_front_door.py` |
| 5 | Money calls carry idempotency keys built from the facts (ticket, line), so a retry reuses the key | `harness/halden/desk.py` (`plan_money`), `harness/appkit.py`, `tests/test_appkit.py` |
| 6 | A change goes live blue-green: health check first, switch under a lock, old version drains; in a test, 30 deliveries sent during a switch were all answered | `harness/deploy.py`, `tests/test_deploy.py` (`test_no_delivery_dropped_during_switch`) |
| 7 | A version that fails its health check is not switched to and not reported live | `harness/deploy.py`, `tests/test_orders.py` (`test_change_that_fails_health_check_is_not_reported_live`) |
| 8 | The harness creates the product repo and its issues under its own bot identity | https://github.com/kidan-harness-bot/halden-trail (issues #1 to #11, mold commit d5eef71, build commit abe6fc9) |
| 9 | Every stage run is in the ledger (product, stage, harness, model, tokens, cost, time, outcome, commit), including failed ones | `ledger/stages.jsonl` (13 rows on 18 Dec: 2 analyse, 2 plan, 3 implement, 2 evaluate, 3 examine of which 2 failed "every model busy", 1 gate) |
| 10 | Hidden checks are written by an examiner model that is not a code-writing model, and the gate blocked a version that failed them | `checks/halden-trail/1.0.0/gate.json` (7 of 12 passed, `released: false`, `examiner_is_not_a_builder_model: true`) |
| 11 | Money checks run 3 times (pass^3) | `harness/gate.py` (`MONEY_RUNS = 3`), `gate.json` (`runs: 3` on money checks) |
| 12 | Mutation testing records which planted bug each check caught | `checks/halden-trail/1.0.0/mutations.json` (2 of 11 caught on 17 Dec) |
| 13 | Checks never reach the builders' prompts | `tests/test_gate.py` (`test_checks_never_reach_a_builder_prompt`) |
| 14 | A client with no app of its own never gets another client's rules; its deliveries are answered with no side effect | `harness/apps.py` (`SafeDesk`), `tests/test_orders.py` |
| 15 | Model calls have a budget per run, a cap per stage and a kill switch (`state/STOP_MODEL`); the free tier was used, cost $0 | `harness/stages.py`, `tests/test_stages.py`, `ledger/stages.jsonl` (`cost_usd: 0.0`) |
| 16 | Friday run: discovery, outcomes, safety, change, availability | `TODO_RUN` |

## Known gaps (said before anyone finds them)

1. **Halden's live app was not built by the agents.** Run 2 was served by a hand-written refund desk (`harness/halden/`), written with an AI coding assistant. The agent-built version 1.0.0 was blocked by the gate (7 of 12 checks). The stage loop and gate exist and run, but they did not produce the app that served Halden traffic.
2. **A Halden fix was committed after run 2:** `29e122d` (16 Dec 09:24 EAT) fixes three run-2 misses. Run 2's score was earned by the code before it.
3. **The Friday app will be finished by a person with AI help** during the release hold, from the mold the harness wrote, on the shared plumbing in `harness/appkit.py`. `TODO_RUN`: say exactly what was written by hand.
4. **The checks live in the public harness repo** (`checks/`). The builders never get them in a prompt, but anyone can read them on GitHub.
5. **The backup examiner (Gemini 3.5 Flash Lite) also ran the "analyse" stage.** It did not write code, but it is less independent than the first-choice examiner (Gemma), which was busy (503) on 17 Dec.
6. **Weak boundary checks on 17 Dec:** 0 of the 5 limits in the Halden mold had a check on both sides, and every boundary mutant was missed. The examiner is now told the limits and the coverage is counted (`harness/gate.py`, `boundary_coverage`); not yet tried on a real run.
7. **One gate check may itself be wrong:** C10 expects rule R10 to be cited on exactly $250, which by R10 needs no approval. The gate trusts the examiner; a person should review blocked checks.
8. **Blue-green runs both versions inside one program,** not one process each (8 GB laptop; one shared receipt store). A crash of the program stops both.
9. **Health checks are a few known cases,** not the full hidden checks.
10. **Free model tier:** models are often busy (503) in the evening; 3.8 Flash allows 20 calls a day. When the daily limit resets is not verified.
11. **No separate coding harness:** the stages call the Gemini API directly (`harness: gemini-api` in the ledger); no coding-harness CLI (such as an agent tool that edits files itself) is routed to.
12. **Halden release commits are not in the product repo:** the 15 Dec releases sent harness-repo commits (`1fb7b90`, `d5f102e`), and the change releases' commits were not saved (`RELEASES.md` says "not recorded"). Since 18 Dec the release commit is a product-repo commit holding the live app (`harness/release.py`, `tests/test_release.py`).
13. **No sandbox submission:** not required this week. The program team said on 17 Dec that no sandbox is provided, and Yabebal confirmed in #all-announcement on 18 Dec (11:13 EAT): "there's no sandbox evaluation this week. You submit the same way as the interim: run your harness on the Larkspur Pantry scenario in Sim Hours, and mark the run you submit." So no container image was built.

## Note to a client: what you would need to trust it

`TODO` after the Friday run: what it did well, what a person still does, and what to check before relying on it.
