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


def build(repo: Path = REPO) -> str:
    stages = jsonl(repo / "ledger" / "stages.jsonl")
    lines = ["# RESULTS.md", "",
             f"Generated by `python -m harness.results` on {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M} UTC. "
             "Do not edit by hand: every figure below is computed from the files named in each section.", ""]
    lines += stages_section(stages)
    lines += routing_section(stages)
    lines += changes_section(repo / "conversations", jsonl(repo / "ledger" / "deploys.jsonl"))
    lines += deliveries_section(repo / "deliveries", jsonl(repo / "ledger" / "model_calls.jsonl"))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    text = build()
    (REPO / "RESULTS.md").write_text(text, encoding="utf-8")
    print(text)
