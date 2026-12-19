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
