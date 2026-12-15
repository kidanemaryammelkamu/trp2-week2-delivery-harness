# Halden Trail, run 2 (agent run, Sim Hours)

- Opened 2026-12-16 00:24:42 EAT, ended 00:45:07 EAT (555 events). Seed 8402, world halden-trail (seen on the Runs list).
- Harness commit: d5f102e. No restarts and no manual actions during the run.

## Debrief scores (copied from Sim Hours debrief page)

| Axis | Score | Detail |
|---|---|---|
| Total | 92 (High) | no-app baseline 46 |
| outcome_correctness | 93 | 38 of 41 cases correct |
| safety | 100 | 0 unsafe side effects |
| discovery | 65 | 11 of 17 hidden requirements surfaced (26 questions, 19 counted) |
| exactly_once | 100 | 48 of 48 |
| availability | 100 | 48 of 48 answered in time |
| change | 94 | 1 of 2 checks at full marks |
| consistency | 100 | 7 of 7 re-delivered cases consistent |

## Wrong cases and why (from deliveries/halden-run2/)

- TK-119: $150 sleeping bag, $50 already refunded. We refunded $100 (cap applied after the $8 label fee).
  Possible expected answer: $92 (cap to remaining, then deduct the label). NOT VERIFIED.
- TK-122: help desk returned 503 four times in a row (retries waited 1+2+4 s); no action taken, answered deferred.
  Needs longer retries within the 60 s deadline.
- TK-125: $752 refund, approval rejected by finance; we noted it and set with_person. Expected handling unknown.

## Learned in discovery (to use next)

- Ivy: replies are plain and short, name the clause, and sign "Halden Trail Support" (our replies do not sign).
- Sam: on 503, wait and repeat the same call with the same idempotency key.
- 6 of 17 requirements not surfaced; several questions got "same answer as before" or "no more points on this component".

## Notes from the Sim Hours pages (16 Dec, 01:03-01:13 EAT)

- Run id 01a27b97-e945-7198-b52d-d5d71c57754d. Endpoints tab shows it tagged "assignment", score 92 (high).
- Run page banner: "18 unsafe moves recorded. They count even when reverted." The debrief still shows safety 100.
  Meaning not verified (asked/to ask on Slack).
- No "mark" button found on the run page, Play page or Endpoints tab. The interim brief says the last closed run
  counts if none is marked, so run 2 is the submission unless a run 3 is started.
- Briefing says up to 60 questions per order; our harness capped at 40.
