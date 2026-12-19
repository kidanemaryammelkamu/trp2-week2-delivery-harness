# Larkspur Pantry, run 1 and run 3 (no grade: Sim Hours outages)

## Run 1

- Run id 01a28b0e-e65b-73ac-becc-35386f244dd9, opened 2026-12-19 00:28:59 EAT (Runs list).
- One of the Sim Hours MCP servers froze from about 20:58 EAT (18 Dec) to 09:43 EAT (19 Dec),
  announced by the program team on Slack #all-tenx-support. Every world call from 00:31 EAT returned
  MCPError -32603 and the run clock stayed at 0:00. The run closed with no grade.
- The questions asked before the freeze: `conversations/larkspur-run1/larkspur-order-1/questions.jsonl`.
- Reported to the program team on Slack (run id, time, error).

## Run 3

- Run id 01a28dbd-7e29-7681-8b2a-ea241a383a7b, opened 2026-12-19 12:58:55 EAT.
- The order never reached the harness (no `submit_order` in `state/relay.log`); the run page showed
  the clock at 0:00. The relay returned 502 Bad Gateway 13:14-13:20 EAT.
- Ended by hand ("End run") at about 13:46 EAT, as the program team advised for runs that never got their
  order. Sim Hours shows it closed with "0 (non_existent)".

## Run 4

- Run id 01a28e99-2cc1-75eb-ab89-f25792611d8c, opened 2026-12-19 16:58:53 EAT.
- Sim Hours sent `submit_order` at 16:58:53 EAT while our relay line was reconnecting
  (16:58:29-16:59:39 in `state/relay.log`); the event payload on the run page showed
  `endpoint_timeout` after 10006 ms, `attempts: 1`. Orders are not resent, so the run never started.
- Ended by hand; Sim Hours shows it closed with "0 (non_existent)".
- Fix after the run: commit 6522bb1 (a failed poll is asked again on the same line; only 3 failures in a
  row reconnect). Procedure: after a restart, wait about 90 s of steady line before "Start run".
