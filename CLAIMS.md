# CLAIMS.md: what this harness claims, and the file behind each claim

Started 18 Dec 2026; Larkspur Pantry (the Friday client) rows added 19 Dec from run 2's own records.
A claim with no file is not made.

## Claims and evidence

| # | Claim | Evidence |
|---|---|---|
| 1 | The front door passes Sim Hours' contract check over the relay (9 of 9 rules that apply to relay; the 2 signature rules do not apply over relay) | Sim Hours → My agents → Endpoints, contract check 18 Dec 2026 00:08 EAT (seen on the Sim Hours page; no screenshot saved in this repo). On 19 Dec, during Sim Hours' outage, the same check failed on timing rules (`endpoint_timeout`) while the harness answered locally in milliseconds (`state/relay.log`, not committed) |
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
| 16 | Larkspur run 2 scored 70 (no-app baseline 46): safety 100, exactly-once 100 (304 of 304), discovery 86 (6 of 7), outcome 40, availability 47, change 73, consistency 50 | Sim Hours debrief of run 01a28d2c-9075-7725-9bd7-f45c34381531, copied in `runs/larkspur-run2/summary.md`; 145 delivery records in `deliveries/larkspur-run2/` |
| 17 | The Larkspur change order (1.1.0) went live blue-green 11 s after it arrived, with 0 deliveries left in the old version | `conversations/larkspur-run2/larkspur-change-1/change_live.json`, `ledger/deploys.jsonl`, RESULTS.md |
| 18 | Both Larkspur releases are commits in the product repo the bot created | https://github.com/kidan-harness-bot/larkspur-pantry (commits ac95302, e20e32c; issues #1, #2), `RELEASES.md` |
| 19 | Run 2's wrong amounts (quantity, two items in one ticket) are fixed and tested with the exact run 2 ticket texts | `harness/larkspur/desk.py` (`how_many`, `complaint_parts`, `mixed`), `tests/test_larkspur.py` (commit a760712) |
| 20 | Larkspur run 6 scored 94 (no-app baseline 46): outcome 93 (39 of 42), safety 100, discovery 86 (6 of 7), exactly-once 100 (306 of 306), availability 94 (288 of 306), change 97, consistency 83 (5 of 6) | Sim Hours debrief of run 01a28f00-2c5e-72e5-9910-a7c5a9da6c21, copied in `runs/larkspur-run6/summary.md`; 276 delivery records in `deliveries/larkspur-run6/` |
| 21 | In run 6 the change order (1.1.0) went live blue-green 6 s after it arrived, 0 left in the old version, with no restart or manual step during the run | `conversations/larkspur-run6/larkspur-change-1/change_live.json`, `ledger/deploys.jsonl`, RESULTS.md, `runs/larkspur-run6/summary.md` |
| 22 | Run 6's releases are commits in the product repo | https://github.com/kidan-harness-bot/larkspur-pantry (commits 39e22dc, e137179), `RELEASES.md` |
| 23 | Run 5's two unsafe refunds (hidden instruction, fake authority) and its whole-box overpayment are fixed and tested with the exact texts | `harness/larkspur/desk.py` (`INJECTION`, `NEVER_ARRIVED`, no-reason hand-off), `tests/test_larkspur.py` |

## Known gaps (said before anyone finds them)

1. **Halden's live app was not built by the agents.** Run 2 was served by a hand-written refund desk (`harness/halden/`), written with an AI coding assistant. The agent-built version 1.0.0 was blocked by the gate (7 of 12 checks). The stage loop and gate exist and run, but they did not produce the app that served Halden traffic.
2. **A Halden fix was committed after run 2:** `29e122d` (16 Dec 09:24 EAT) fixes three run-2 misses. Run 2's score was earned by the code before it.
3. **Larkspur's live app was written by a person with AI help, not by the agents.** The agent-built 0.1.0 was blocked by the gate (0 of 10 checks passed, `checks/larkspur-pantry/0.1.0/gate.json`). During the release hold I wrote `harness/larkspur/desk.py` (with an AI coding assistant) from the people's answers; the harness committed it to the product repo and released it.
3a. **Larkspur run 2 had manual steps:** discovery was asked by a script outside the harness (Sim Hours reused the order id and the harness skipped discovery; fixed afterwards in 39efdab), the release was held and released by hand (`state/HOLD_ALL`, `state/RELEASE_<order>`), and the harness was restarted twice during the shift with new desk rules. Details: `runs/larkspur-run2/summary.md`.
3b. **Low availability on Larkspur (47):** 143 of 304 deliveries answered in time. Part was our relay reconnect (waits up to 30 s, changed in 38122ec), part was Sim Hours' own outages that day (`runs/larkspur-run1/summary.md`). The fix was tested with Sim Hours' contract check only, not yet on a full run.
3d. **Larkspur run 5 (60) had a manual step during the run:** at about 17:35 EAT I deleted run 2's leftover change-order rows from `state/harness.db`, because the desk was using run 2's expired key. Fixed in code afterwards (newest key wins). Run 5 also showed 2 unsafe refunds (LK-8, LK-9). Details: `runs/larkspur-run5/summary.md`.
3e. **Run 6 (94) still got 4 cases wrong** (LK-12 refund over the remaining amount left "deferred", LK-19 nut-allergy refund handed to a person, LK-40 no answer, LK-11 inconsistent). LK-12 and LK-19 were fixed after run 6 and tested with the exact texts (`tests/test_larkspur.py`), but not tried on a Sim Hours run; LK-40 and LK-11 are not fixed. The live desk in run 6 was again the hand-written one: the agent-built 1.0.0 passed 0 of 12 checks (`checks/larkspur-pantry/1.0.0/gate.json`).
3c. **No mutation testing on Larkspur:** `checks/larkspur-pantry/0.1.0/mutations.json` has 0 mutants.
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

To Larkspur Pantry, in plain words:

- **What it did well in the graded run:** it never moved money against your rules (safety 100), never acted twice on the same request (304 of 304), switched to your new rules 11 seconds after you sent them while orders kept coming, filed the weekly packing report, and merged a repeated complaint into the first one. The rules for €300.00 approvals (Aoife), office approvals (Tomás) and allergen refusals are built and tested (`tests/test_larkspur.py`) but no ticket in that run needed them.
- **What a person still does:** in the graded run, 129 of the 145 requests that reached the app were handed to your team with a short reply to the customer (`deliveries/larkspur-run2/`): routine skips and pauses that came without a subscription id, complaints before the app could read prices, cancels, and messages with instructions aimed at the app.
- **What to check before relying on it:** in our graded run it answered only 143 of 304 requests in time and got 17 of 42 cases right; the wrong amounts (several meals, two items in one ticket) are fixed and tested but not yet proven on a full run. Read a sample of its refunds each day for the first week, and keep the €300 approval in #accounts.
