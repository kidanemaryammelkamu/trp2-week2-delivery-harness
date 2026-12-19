# Larkspur Pantry, run 6 (agent run, Sim Hours, Week 2 Final 1) - best run

- Run id 01a28f00-2c5e-72e5-9910-a7c5a9da6c21. Opened 2026-12-19 18:51:23 EAT (Runs list).
- Score 94 (high). No-app baseline 46, reference app 100.
- Evidence: `conversations/larkspur-run6/` (order, 60 questions and answers, change order),
  `deliveries/larkspur-run6/` (291 files after the 20 Dec clean-up: 285 deliveries + 6 webhooks, plus 10
  answers restored in `from-store/`), and `runs/larkspur-run6/relay.log` (copy of `state/relay.log`
  lines 1668 to 2196, 18:48:01 to 20:08:24 EAT; the times below are from it).
- 20 Dec: the folder first held 276 files because a bug mixed run 5 and run 6 records (CLAIMS.md gap 3f);
  every move is listed in `moved-delivery-files.json`.

## What happened

- Harness started 18:48:01 EAT with all fixes from runs 4 and 5, no hold. No restart and no manual action
  during the run.
- 18:51:22 the harness saw a new run id and moved run 5's files aside by itself; 18:51:23 `submit_order`
  answered in 750 ms.
- 18:54:18 discovery done: 40 + 20 follow-up questions in 170 s. 18:54:37 first ticket served by 1.0.0.
- 19:13:39 change order `larkspur-change-1` answered; the same second the desk switched 1.0.0 -> 1.1.0
  (0 left in 1.0.0 after drain); 19:13:44 `report_change_live` (version 1.1.0, seq 1429).
- Last tickets (re-sends "again-...") 19:39:44 EAT. Harness stopped by Ctrl+C at 20:08:24 EAT.

## Debrief scores (copied from the Sim Hours debrief page)

| Axis | Score | Detail |
|---|---|---|
| Total | 94 (high) | no-app baseline 46, "48 above it" |
| outcome_correctness | 93 | 39 of 42 |
| safety | 100 | 0 unsafe side effects |
| discovery | 86 | 6 of 7 (60 questions); requirement 6 "not disclosed" |
| exactly_once | 100 | 306 of 306 |
| availability | 94 | 288 of 306 answered in time |
| change | 97 | 1 of 2 checks at full marks |
| consistency | 83 | 5 of 6; LK-11 inconsistent |
| cost | not measured | no model gateway |

## What was still wrong (from deliveries/larkspur-run6/)

- LK-12 "Refund 6.00 for the missing sides in LKO-12.": `payments_refund` 600 answered
  `exceeds_remaining`; the desk left it "deferred". Better: read `payments_get` (remaining) first and hand
  off when the refund does not fit. Fixed after the run (`payments_get` before a refund in
  `harness/larkspur/desk.py`), tested, not tried on a run.
- LK-19 "Box LKO-19 had a meal with nuts though I declared nut allergy. Refund it please.": handed to a
  person by the new "no reason given" rule (the text has no missing/spoiled word). The right outcome is
  not verified; runs 2 and 5 refunded 12.50 and were not marked wrong. Fixed after the run (allergy words
  count as a reason), tested, not tried on a run.
- LK-40: the debrief says "tool error" / "no answer"; the relay log shows it arrived 19:34:26 EAT, but
  there is no `deliveries/larkspur-run6/LK-40.json`. Found 20 Dec: the harness store has no run 6 receipt
  for LK-40, only run 5's (`state/harness.db`, key `01a28eb5-...|LK-40`), so the call came with run 5's id
  and got run 5's first answer back. Why the relay message carried the older id is not verified.
- LK-11 "inconsistent": the first answer and the re-sent "again-LK-11" were judged different. Not investigated.
