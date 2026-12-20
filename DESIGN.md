# DESIGN.md: how the delivery harness works

One picture for the whole design: a restaurant. The front door is the waiter,
discovery is asking about allergies, the mold is the recipe, the agents are the
cooks, the hidden checks are a food inspector whose test the cooks never see,
and blue-green is opening a new kitchen beside the old one.

## 1. Front door (`harness/front_door.py`, `harness/relay.py`)

The harness speaks Factory contract v1 over the Sim Hours **relay**: it connects
out to Sim Hours and polls an inbox (`endpoint_inbox_next` → handle →
`endpoint_reply`), so a laptop with no public address can serve. Four tools:
`describe`, `submit_order` (accepts at once, work runs in the background,
idempotent on `order_id`), `order_status` (reads stored state), and `deliver`.

`deliver` is exactly once per `request_id`: it **reserves the receipt before
working** (`put_first` on a claim), so a copy that arrives at the same moment
waits for and returns the first answer. A crashed try frees the claim so the
retry can work. A resend with a new `virtual_now` is the same request (the
fingerprint is kind + product + payload). State lives in SQLite (`state/`),
keyed by run, because ticket ids repeat across runs.

## 2. Discovery and the mold (`harness/discovery.py`, `harness/mold.py`)

Before release, the harness asks the client's people up to **60 questions**
(the brief's limit) in two rounds. Round 1: each person's own suggested
questions, then a question bank chosen by role words. Round 2 closes gaps:
missing rule numbers (R1 when R2..R11 were stated) are asked by number, and an
unanswered question ("Ask me about approvals…") goes to the person whose hint
words match it. Every question and answer is saved in
`conversations/<order>/questions.jsonl`.

The mold (`mold.json` + `MOLD.md`) turns answers into: rules with their source
(person, question, time); facts; **defaults marked as defaults with a reason**
where nobody answered; gaps (missing rule numbers); and the unanswered
questions. The mold is the only input the builders and the examiner get.

## 3. Stages, routing and the ledger (`harness/stages.py`, `harness/build_product.py`)

The harness creates the product repo and one issue per rule under its own bot
identity (`kidan-harness-bot`, `harness/product_repo.py`), then runs:

| Stage | Models, in order | Cap | Why |
|---|---|---|---|
| analyse | Gemini 3.5 Flash Lite → 3.1 Flash Lite | 2 | short structured reading; cheap model, 500 requests/day |
| plan | same | 2 | a small file list |
| implement | Gemini 3.8 Flash → 3.6 Flash → 3.1 Flash Lite | 8 | strongest free coder first; 20 requests/day, so capped |
| evaluate | none (plain Python) | 0 | runs the examples against the code |
| examine | Gemma 4 31B → Gemini 3.5 Flash Lite | 4 | the checks must not come from a code-writing model |

A busy model (429/500/503/timeout) passes the work to the next one; if all
are busy, the harness waits 20 s and tries the list once more. Calls are paced
to each model's per-minute limit. Every stage run, failed or not, is one row in
`ledger/stages.jsonl`: product, stage, harness, model, tokens, cost, time,
outcome, commit, and the routing change with its reason. A run budget, a
per-stage cap and a kill switch (`state/STOP_MODEL`) bound every model call.
The stages call the model API directly; no separate coding-harness CLI is used.

## 4. Hidden checks and the gate (`harness/gate.py`)

The examiner sees the mold's rules, facts and defaults and the field names
only, never the builders' examples or code. It must put a check on **both
sides of every limit** written in the mold (days, money limits, counts); the
code counts the coverage and asks once more for any limit left uncovered.

**Where the checks live, and who can read them (changed 20 Dec):**

| Who | Can read the checks? | How it is stopped |
|---|---|---|
| Builder models (analyse, plan, implement) | No | Checks never enter a builder prompt (tested); builders write only in `SIMHOURS_WORKDIR/products/<product>`, and the checks are not there |
| The public (this repo on GitHub) | No, from 20 Dec | Checks are in `CHECKS_DIR` (default `../harness-checks`), outside this repo; `.gitignore` blocks `checks/**/checks.json` |
| The gate (`harness/gate.py`) | Yes | It alone knows `CHECKS_DIR`; it sends the checks to the test process on stdin, never as a file in the product folder |
| Anyone checking our work | Sees the proof only | `checks/<product>/<version>/` keeps `gate.json` (results, no inputs or expected values; from 20 Dec a passed check shows no output either, since it would equal the expected one), `mutations.json` and `checks.sha256`. `load_checks` refuses a checks file whose sha256 differs, so the checks cannot be swapped unseen |

**Why builders cannot read old checks in git history, and who still can:** the builders are model API calls (`harness/stages.py`, `harness: gemini-api` in the ledger). They get only the prompt text the harness sends, with no file, git or web access, so they cannot open this repo or its history. But a person, or any agent with web access, can still read the checks committed here before 20 Dec in the public git history. So those check sets are not secret any more, and only check sets written after 20 Dec are hidden.

**What the gate decided in the graded runs:** the gate judges only the agents' build (`decide(case)`). In every Halden and Larkspur run it **blocked** that build. The app that served traffic was the hand-written desk, released after the health check alone (section 5); it never ran the hidden checks (CLAIMS.md, gap 3).

The next step is a **private checks repo**, readable only with a gate-only
token (`CHECKS_TOKEN`). The code already pushes `CHECKS_DIR` when it is a
clone (`push_private_checks`). On 20 Dec the bot's token was refused
("needs a different OAuth scope"), so the private repo does not exist yet.
Before 20 Dec the checks were in this public repo, and git history still
holds them (CLAIMS.md, gap 4).

The gate runs them in a
separate process; money checks run **3 times** (pass^3). It releases a version
only when every check passes. Mutation testing then plants small bugs (flipped
comparisons, changed constants) in a copy of the code and records which check
caught each (`mutations.json`).

## 5. Deployment and the traffic channel (`harness/deploy.py`, `harness/apps.py`)

Each product has one `live_version` pointer. Every delivery reads it **once, at
arrival**, under a lock, and is counted as in flight in that version until it
finishes; its answer carries `served_by_version`, and its record is written to
`deliveries/<request_id>.json`. Each client is served by its own app
(`harness/apps.py`); a client with no app yet gets `SafeDesk`, which answers on
time and moves no money. Client apps share one tested plumbing
(`harness/appkit.py`): one answer per ticket, idempotency keys from the facts,
approval above the limit carried out once, a service error deferred with
nothing paid. Plain code decides amounts; a model only reads what the customer
wants, and customer text is data, never an instruction.

For a new client the order **holds** before `mark_build_complete` until a person
releases it (`state/RELEASE_<order_id>`), so its app can be finished from the
mold while the virtual clock is frozen; it releases by itself 60 minutes before
the world expires.

## 6. How a change goes live (`harness/orders.py` `run_change`, `harness/deploy.py`)

1. The change order arrives; the old version keeps serving.
2. The new version's numbers are set (Halden: version 2 of the policy; a new
   client: the rules file, read fresh, so no restart).
3. **Health check:** the new version must pass known cases from the brief
   (for Halden: a day-42 holiday refund and the new $150 approval limit).
   If it fails, nothing switches and the change is not reported.
4. **Switch:** the pointer moves under the lock; new deliveries go to the new
   version.
5. **Drain:** deliveries the old version started finish there; the switch
   waits until none are in flight (up to 60 s, one deliver deadline).
6. `report_change_live` is called, and each step is written to `ledger/deploys.jsonl`.

Both versions run inside one program, not one process each: the laptop has
8 GB of RAM and all versions must share one receipt store.
