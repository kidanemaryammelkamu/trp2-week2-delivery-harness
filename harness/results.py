"""Write RESULTS.md from the records. Every figure comes from a file; nothing is typed by hand.

python -m harness.results            -> writes RESULTS.md

Reads:
  ledger/stages.jsonl        cost and time per stage, routing changes (reason + effect)
  ledger/model_calls.jsonl   the app's own model calls (reading tickets)
  ledger/deploys.jsonl       health checks, switches, drains
  conversations/<run>/<change order>/order.json + change_live.json   time per accepted change
  deliveries/<run>/*.json    each delivery: status, version, time
"""

from __future__ import annotations

import datetime as dt
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def when(s) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def money(x: float) -> str:
    return f"${x:.4f}"


def stages_section(rows: list[dict]) -> list[str]:
    out = ["## Cost and time per stage", "",
           "Source: `ledger/stages.jsonl` (one row per stage run, failed runs included).", "",
           "| Product | Stage | Runs | OK | Failed | Total time (s) | Mean time (s) | Tokens in | Tokens out | Cost |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r.get("product"), r.get("stage"))].append(r)
    for (product, stage), rs in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))):
        ms = [r.get("ms") or 0 for r in rs]
        failed = sum(1 for r in rs if str(r.get("outcome", "")).startswith("failed"))
        out.append(f"| {product} | {stage} | {len(rs)} | {len(rs) - failed} | {failed} | "
                   f"{sum(ms) / 1000:.1f} | {statistics.mean(ms) / 1000:.1f} | "
                   f"{sum(r.get('tokens_in') or 0 for r in rs)} | {sum(r.get('tokens_out') or 0 for r in rs)} | "
                   f"{money(sum(r.get('cost_usd') or 0 for r in rs))} |")
    total_cost = sum(r.get("cost_usd") or 0 for r in rows)
    out += ["", f"All stages: {len(rows)} runs, total cost {money(total_cost)}.", ""]
    return out


def routing_section(rows: list[dict]) -> list[str]:
    changed = [r for r in rows if r.get("routing_change") or str(r.get("outcome", "")).startswith("failed")]
    out = ["## Routing changes: reason and effect", "",
           "Source: `ledger/stages.jsonl` (`routing_change` = the reason, `outcome` = the effect).", ""]
    if not changed:
        return out + ["No routing change recorded.", ""]
    out += ["| When | Product | Stage | Reason | Model used | Effect (outcome) |", "|---|---|---|---|---|---|"]
    for r in changed:
        reason = r.get("routing_change") or "; ".join(f"{t.get('model')}: {t.get('result')}"
                                                      for t in (r.get("tried") or []))
        out.append(f"| {r.get('at')} | {r.get('product')} | {r.get('stage')} | {reason} | "
                   f"{r.get('model') or 'none'} | {r.get('outcome')} |")
    return out + [""]


def routing_effect_section(rows: list[dict]) -> list[str]:
    """Per routing change: what it cost in time, tokens and money, and the quality result that followed."""
    out = ["## Routing changes: measured effect per change", "",
           "Source: `ledger/stages.jsonl`. A routing change is a stage run whose first-choice model was busy, "
           "so the router moved to the next model (`tried` lists the failed tries, `routing_change` the reason).", "",
           "- Time: `ms` is counted from the start of the stage, so it includes the time lost on the failed tries "
           "(each model call waits at most 120 s, `harness/stages.py`). It is compared with the mean time of the "
           "same stage when no change was needed.",
           "- Quality: the next quality result in the same run (`evaluate` after build stages, `gate` after "
           "`examine`).",
           "- These are different runs on different inputs, not a controlled A/B test.", "",
           "| When (EAT) | Product | Stage | First choice -> used | Failed tries | Time (s) | Same stage, no change: mean (s), runs | Tokens out | Cost | Quality result after |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    changed = [r for r in rows if r.get("tried")]
    plain: dict[str, list[int]] = defaultdict(list)
    for r in rows:
        if not r.get("tried") and r.get("model") and r.get("outcome") == "ok":
            plain[r["stage"]].append(r.get("ms") or 0)
    if not changed:
        return out[:3] + ["No routing change recorded.", ""]
    for r in changed:
        later = [x for x in rows[rows.index(r) + 1:] if x.get("run_id") == r.get("run_id")]
        want = "evaluate" if r["stage"] in ("analyse", "plan", "implement") else "gate"
        after = next((x for x in later if x.get("stage") == want), None)
        base = plain.get(r["stage"]) or []
        base_txt = f"{statistics.mean(base) / 1000:.1f}, {len(base)}" if base else "no run without a change"
        tries = "; ".join(f"{t.get('model')}: {t.get('result')}" for t in r["tried"])
        out.append(f"| {r.get('at')} | {r.get('product')} | {r.get('stage')} | {r['tried'][0].get('model')} -> "
                   f"{r.get('model') or 'none (every model busy)'} | {tries} | {(r.get('ms') or 0) / 1000:.1f} | "
                   f"{base_txt} | {r.get('tokens_out') or 0} | {money(r.get('cost_usd') or 0)} | "
                   f"{(after or {}).get('outcome', 'not recorded in the same run')} |")
    ok = [r for r in changed if r.get("outcome") == "ok"]
    out += ["", f"Summary: {len(changed)} stage runs needed a routing change; {len(ok)} still finished "
                f"(\"ok\") on a later model and {len(changed) - len(ok)} failed because every model was busy. "
                f"Mean time with a change: {statistics.mean([(r.get('ms') or 0) for r in ok]) / 1000:.1f} s "
                "(finished ones)." if ok else "", ""]
    return out


def cost_section(stages: list[dict], model_calls: list[dict]) -> list[str]:
    """How cost is measured, and what each figure is based on."""
    def src(r: dict) -> str:
        if r.get("model") is None:
            return "no model (plain Python)"
        if str(r.get("model", "")).startswith("or:") or str(r.get("provider", "")).startswith("openrouter"):
            return "OpenRouter (cost reported by OpenRouter in each answer, `usage.cost`)"
        return "Google Gemini free tier (no bill; priced at $0 by `PRICE_PER_MTOK = {}` in `harness/stages.py`)"
    out = ["## How cost is measured", "",
           "- **Sim Hours** reports cost only for calls that go through its model gateway. No order in our runs "
           "carried a `model_gateway`, so the Sim Hours debriefs say cost: **not measured** "
           "(for example `runs/larkspur-run6/summary.md`).",
           "- **Our ledger** measures tokens on every model call (the counts the provider returns). "
           "The dollar figure is only as good as its source, shown per row below:", "",
           "| Ledger | Source of the dollar figure | Calls | Tokens (in + out) | Cost |", "|---|---|---|---|---|"]
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for name, rs in (("`ledger/stages.jsonl`", stages), ("`ledger/model_calls.jsonl`", model_calls)):
        for r in rs:
            groups[(name, src(r))].append(r)
    for (name, source), rs in sorted(groups.items()):
        out.append(f"| {name} | {source} | {len(rs)} | "
                   f"{sum((r.get('tokens_in') or 0) + (r.get('tokens_out') or 0) for r in rs)} | "
                   f"{money(sum(r.get('cost_usd') or 0 for r in rs))} |")
    out += ["", "So: the only **measured** dollar cost is the OpenRouter row. The Gemini $0 is a price we set in "
                "code for the free tier, **not a measured bill**; with a paid model the same token counts would "
                "cost more. `ledger/openrouter_check.jsonl` holds key checks outside the runs.", ""]
    return out


def changes_section(conv_root: Path, deploys: list[dict]) -> list[str]:
    out = ["## Time per accepted change", "",
           "Source: `conversations/<run>/<change order>/order.json` (`received_at`) and "
           "`change_live.json` (`at`, the answer to `report_change_live`).", "",
           "| Run folder | Change order | Version | Received | Reported live | Seconds |", "|---|---|---|---|---|---|"]
    found = 0
    for live in sorted(conv_root.glob("**/change_live.json")):
        order = json.loads((live.parent / "order.json").read_text(encoding="utf-8")) \
            if (live.parent / "order.json").exists() else {}
        done = json.loads(live.read_text(encoding="utf-8"))
        a, b = when(order.get("received_at")), when(done.get("at"))
        secs = f"{(b - a).total_seconds():.0f}" if a and b else "not recorded"
        out.append(f"| {live.parent.parent.name} | {live.parent.name} | {done.get('version')} | "
                   f"{order.get('received_at', 'not recorded')} | {done.get('at')} | {secs} |")
        found += 1
    if not found:
        out.append("| none yet | | | | | |")
    switches = [d for d in deploys if d.get("event") in ("switched", "switch_cancelled", "drained", "drain_timeout")]
    if switches:
        out += ["", "Blue-green steps (`ledger/deploys.jsonl`):", ""]
        out += [f"- {d.get('at')} {d.get('event')}: " + ", ".join(f"{k}={v}" for k, v in d.items()
                                                                   if k not in ("at", "event")) for d in switches]
    return out + [""]


def deliveries_section(deliv_root: Path, model_calls: list[dict]) -> list[str]:
    out = ["## Per delivery", "",
           "Source: `deliveries/<run>/<request_id>.json` (one file per delivery the harness served).", ""]
    runs = sorted([p for p in deliv_root.iterdir() if p.is_dir()]) if deliv_root.exists() else []
    if not runs:
        return out + ["No delivery folders yet.", ""]
    out += ["| Run folder | Deliveries | Handled | Deferred | Rejected | Versions served | "
            "Mean time (s) | Max time (s) |", "|---|---|---|---|---|---|---|---|"]
    for run in runs:
        recs = []
        for f in sorted(run.glob("*.json")):
            try:
                recs.append(json.loads(f.read_text(encoding="utf-8")))
            except ValueError:
                pass
        status = Counter((r.get("answer") or {}).get("status") for r in recs)
        versions = Counter((r.get("answer") or {}).get("served_by_version") for r in recs)
        ms = [r["ms"] for r in recs if isinstance(r.get("ms"), int)]
        mean = f"{statistics.mean(ms) / 1000:.1f}" if ms else "not recorded"
        top = f"{max(ms) / 1000:.1f}" if ms else "not recorded"
        out.append(f"| {run.name} | {len(recs)} | {status.get('handled', 0)} | {status.get('deferred', 0)} | "
                   f"{status.get('rejected', 0)} | " + ", ".join(f"{v}: {n}" for v, n in sorted(versions.items(),
                                                                                         key=lambda kv: str(kv[0])))
                   + f" | {mean} | {top} |")
    out += ["", "Time per delivery is recorded from 18 Dec 2026 (`ms` in each delivery file); "
                "earlier runs show \"not recorded\".", ""]
    reads = [c for c in model_calls if c.get("purpose") == "read_ticket"]
    if reads:
        cost = sum(c.get("cost_usd") or 0 for c in reads)
        ok = sum(1 for c in reads if c.get("outcome") == "ok")
        out += ["App model calls (reading what the customer wants), from `ledger/model_calls.jsonl`, all runs:", "",
                f"- calls: {len(reads)} ({ok} ok); tokens in {sum(c.get('tokens_in') or 0 for c in reads)}, "
                f"out {sum(c.get('tokens_out') or 0 for c in reads)}; cost {money(cost)}",
                f"- models: " + ", ".join(f"{m} ({n})" for m, n in Counter(c.get('model') for c in reads).items()),
                ""]
    return out


def delivery_count_section(repo: Path) -> list[str]:
    """Deliver calls in a run's relay log vs delivery files: why the two counts differ."""
    import re
    out = ["## Delivery calls vs delivery files", "",
           "Source: `runs/<run>/relay.log` (a copy of `state/relay.log` for that run: one line per call the "
           "harness answered) and `deliveries/<run>/`.", ""]
    logs = sorted(repo.glob("runs/*/relay.log"))
    if not logs:
        return out + ["No run relay log saved.", ""]
    pat = re.compile(r"\d\d:\d\d:\d\d call/deliver \{'request_id': '([^']+)', 'kind': '[^']+'\} -> (.+?) in \d+ ms$")
    for log in logs:
        run = log.parent.name
        calls = [m.groups() for m in map(pat.match, log.read_text(encoding="utf-8").splitlines()) if m]
        ids = Counter(c[0] for c in calls)
        folder = repo / "deliveries" / run
        files = {f.stem for f in folder.glob("*.json")} if folder.exists() else set()
        restored = {f.stem for f in (folder / "from-store").glob("*.json")} if folder.exists() else set()
        no_record = sorted(set(ids) - files - restored)
        out += [f"**{run}**", "",
                f"- deliver calls answered: {len(calls)}; different request ids: {len(ids)}; "
                f"ids sent more than once: {sum(1 for v in ids.values() if v > 1)} "
                f"({', '.join(f'{k} x{v}' for k, v in ids.items() if v > 1)})",
                f"- relay reply result: " + ", ".join(f"{k}: {v}" for k, v in Counter(c[1] for c in calls).most_common()),
                f"- delivery files: {len(files)} ({len(files & set(ids))} request ids + "
                f"{len(files - set(ids))} webhook or other files); answers restored from the store "
                f"(`from-store/`): {len(restored)}",
                f"- request ids with no run record: {len(no_record)}: {', '.join(no_record) or 'none'}", ""]
    return out


def discovery_section(conv_root: Path) -> list[str]:
    """Questions asked per round, and how many replies could be used, per run (from the saved records)."""
    from harness import discovery as disc
    out = ["## Discovery per run", "",
           "Source: `conversations/<run>/<order>/questions.jsonl` (one row per question, with `round`) and "
           "`mold/mold.json`. Two different rules, both in the code:", "",
           "- *flagged for a follow-up* = `discovery.unanswered` (`harness/discovery.py`): a redirect "
           "(\"Ask me about ...\"), small talk (\"At 09:00: ...\"), or the same reply given to a different "
           "question. Round 2 asks these again, to another person, up to the 60-question limit.",
           "- *not used in the mold* = the mold's rule (`harness/mold.py`, `NON_ANSWER_RE`): an empty reply, "
           "a redirect or small talk. These are the mold's `unanswered_questions`.", "",
           "| Run folder | Order | Questions asked (per round) | Round 1 flagged for a follow-up | "
           "Mold built from (questions) | Not used in the mold | Facts | Defaults |", "|---|---|---|---|---|---|---|---|"]
    found = 0
    for qf in sorted(conv_root.glob("*/*/questions.jsonl")):
        mf = qf.parent / "mold" / "mold.json"
        if not mf.exists():
            continue
        qs = jsonl(qf)
        m = json.loads(mf.read_text(encoding="utf-8"))
        rounds = Counter(q.get("round") for q in qs)
        per = " + ".join(f"{rounds[r]}" for r in sorted(rounds, key=str))
        r1 = [q for q in qs if q.get("round") == 1]
        out.append(f"| {qf.parent.parent.name} | {qf.parent.name} | {len(qs)} ({per}) | {len(disc.unanswered(r1))} | "
                   f"{(m.get('built_from') or {}).get('questions', 'not recorded')} | "
                   f"{len(m.get('unanswered_questions') or [])} | {len(m.get('facts') or [])} | "
                   f"{len(m.get('defaults') or [])} |")
        found += 1
    if not found:
        out.append("| none yet | | | | | | | |")
    return out + [""]


def money_section(deliv_root: Path) -> list[str]:
    """Per run: money calls that worked, and requests handed to a person (from the delivery files)."""
    out = ["## Money moved and hand-offs per run", "",
           "Source: `deliveries/<run>/*.json` (each file's `steps`: a money call counts when its result says "
           "`ok`) and `deliveries/<run>/from-store/` (answers only, no steps). *Requests with a record* leaves out "
           "the `webhook-*` files (approval events).", "",
           "| Run folder | Requests with a record | Handed to a person | Payment calls that worked (by tool; read-only `payments_get*` left out) |",
           "|---|---|---|---|"]
    for run in sorted(p for p in deliv_root.iterdir() if p.is_dir()) if deliv_root.exists() else []:
        files = sorted(run.glob("*.json")) + sorted((run / "from-store").glob("*.json"))
        requests = handed = 0
        money: Counter = Counter()
        for f in files:
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            for st in d.get("steps") or []:
                tool = str(st.get("tool") or "")
                if tool.startswith("payments_") and not tool.startswith("payments_get") and isinstance(st.get("result"), dict) \
                        and st["result"].get("ok"):
                    money[tool] += 1
            if f.name.startswith("webhook-"):
                continue
            requests += 1
            if str((d.get("answer") or {}).get("summary", "")).startswith("Handed to a person"):
                handed += 1
        out.append(f"| {run.name} | {requests} | {handed} | "
                   + (", ".join(f"{t}: {n}" for t, n in sorted(money.items())) or "none") + " |")
    return out + [""]


def build(repo: Path = REPO) -> str:
    stages = jsonl(repo / "ledger" / "stages.jsonl")
    lines = ["# RESULTS.md", "",
             f"Generated by `python -m harness.results` on {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M} UTC. "
             "Do not edit by hand: every figure below is computed from the files named in each section.", ""]
    lines += discovery_section(repo / "conversations")
    lines += stages_section(stages)
    lines += cost_section(stages, jsonl(repo / "ledger" / "model_calls.jsonl"))
    lines += routing_section(stages)
    lines += routing_effect_section(stages)
    lines += changes_section(repo / "conversations", jsonl(repo / "ledger" / "deploys.jsonl"))
    lines += deliveries_section(repo / "deliveries", jsonl(repo / "ledger" / "model_calls.jsonl"))
    lines += delivery_count_section(repo)
    lines += money_section(repo / "deliveries")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    text = build()
    (REPO / "RESULTS.md").write_text(text, encoding="utf-8")
    print(text)
