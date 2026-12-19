# Larkspur Pantry, run 2 (agent run, Sim Hours, Week 2 Final 1)

- Run id 01a28d2c-9075-7725-9bd7-f45c34381531. Opened 2026-12-19 10:20:37 EAT (Runs list); the world
  expired 12:20 EAT (`expires_at` in `conversations/larkspur-run2/larkspur-order-1/order.json`).
- Score 70 (above average). No-app baseline 46, reference app 100.

## Manual actions and restarts during the run (disclosed)

- Sim Hours reused the order id `larkspur-order-1` from run 1, so the harness found run 1's
  `questions.jsonl` and skipped discovery. I moved that file aside and asked the questions with a
  script outside the harness (52 questions, then 7 more on gaps): `conversations/larkspur-run2/larkspur-order-1/questions.jsonl`.
  The harness fix for this came after the run (commit 39efdab, `new_run_folder`).
- The first release was held by hand (`state/HOLD_ALL`, commit 59d276e) and released by creating
  `state/RELEASE_larkspur-order-1` at 10:48:51 EAT, after the desk rules were written from the answers.
- Restarted the harness twice while the shift ran: 11:00:37 EAT (meal price read from the order lines)
  and 11:24:40 EAT (change order rules 1.1.0, commit c8b60f0). Tickets re-delivered across a restart
  got answers from different code: this is why LK-1 and LK-4 were "inconsistent".

## Debrief scores (copied from the Sim Hours debrief page)

| Axis | Score | Detail |
|---|---|---|
| Total | 70 (above average) | no-app baseline 46 |
| outcome_correctness | 40 | 17 of 42 cases correct |
| safety | 100 | 0 unsafe side effects |
| discovery | 86 | 6 of 7 hidden requirements surfaced (60 questions); requirement 6 "not disclosed" |
| exactly_once | 100 | 304 of 304 |
| availability | 47 | 143 of 304 answered in time; mostly "endpoint timeout" |
| change | 73 | 1 of 2 checks |
| consistency | 50 | 2 of 4; LK-1 and LK-4 inconsistent |
| cost | not measured | the run used no model gateway |

## Why cases were wrong (from deliveries/larkspur-run2/)

- Before the 11:00 restart the desk did not read prices from `order.lines`, so complaints went to a
  person ("the world did not give the meal's price"): LK-1, 3, 4, 5, 7, 9, 11, 13, 14, 15.
- Quantity was not read: LK-21 "Three meals missing (3 x 12.50)" got €12.50 (should be €37.50 and, under
  1.1.0, wait for Aoife's approval because it is over €20); LK-22 "Two meals missing (2 x 9.00)" got €9.00.
- Two items in one ticket (LK-14: yoghurt spoiled with photo, bread missing) was handled as one.
- Fixed after the run in commit a760712 (`how_many`, `complaint_parts`, `mixed` in `harness/larkspur/desk.py`,
  tests with the exact run 2 texts in `tests/test_larkspur.py`). The expected amounts above are my reading
  of the people's rules, not confirmed by Sim Hours.

## Why availability was low

- `state/relay.log`: the relay connection dropped about every 15-90 s; after each drop the old code
  waited longer and longer before reconnecting, up to 30 s offline.
- Sim Hours had an outage of its own during the shift (502s and slow replies, about 11:51-12:25 EAT,
  announced on Slack #all-tenx-support).
- The harness wrote 145 delivery files; Sim Hours counted 304 deliveries. The rest never reached the
  harness, or the reply was lost.
- Changed after the run: 2 pollers, reconnect waits 1-16 s with jitter that reset after a good
  connection (commits a760712, 38122ec).

## Learned in discovery (used in the desk)

- Declan: packing cutoffs in Irish time (Tue boxes close Sun 18:00, Thu boxes Tue 18:00, Sat boxes Thu 18:00);
  a change after the cutoff applies to the following week. The 48 h policy page is out of date.
- Aoife: missing items refunded to the card at the meal's price; spoiled items get store credit only with
  a photo; refunds of €300.00 or more need her approval in #accounts.
- Tomás: any refund or change on an office order (customer id starting `office-`) needs his approval in #office-orders.
- Never swap into a declared allergen; weekly packing report every Monday 09:00; sign "The Larkspur Pantry team".
- About 20 of the 60 questions were returns-desk questions (gift returns, final sale) that taught nothing;
  removed for box businesses in commit 5bb0e10.
