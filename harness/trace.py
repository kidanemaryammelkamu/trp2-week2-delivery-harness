"""Write TRACE.md: for every release, the chain issue -> mold -> stage runs -> release commit -> deploy.

python -m harness.trace           -> rebuild TRACE.md (and backfill ledger/releases.jsonl) from saved files
python -m harness.trace --fetch   -> first refresh trace/<product repo>.json from the public GitHub API

Why: the product repos live on another account, so a reader of this repo could not check the chain.
trace/<repo>.json is a saved copy of the product repo's commits and issues (public API, no token),
so every link below points at a file in THIS repo.

Each link says what a record SHOWS, and anything we only INFER is written under "Inferred".

Reads:
  conversations/<run>/<order>/order.json, release.json, change_live.json, mold/mold.json
  ledger/stages.jsonl, ledger/deploys.jsonl, ledger/releases.jsonl
  trace/<repo>.json
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OWNER = "kidan-harness-bot"
PRODUCT_REPOS = ["larkspur-pantry", "halden-trail"]
SWITCH_WINDOW_S = 15 * 60  # a switch to the released version up to 15 minutes before the release record


def jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def when(s) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def rel(p: Path) -> str:
    return p.relative_to(REPO).as_posix()


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---------- snapshot of the product repos (public API, no token) ----------

def _get(url: str):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "delivery-harness-trace"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def fetch(name: str) -> dict:
    base = f"https://api.github.com/repos/{OWNER}/{name}"
    commits = _get(base + "/commits?per_page=100")
    issues = _get(base + "/issues?state=all&per_page=100")
    return {
        "repo": f"https://github.com/{OWNER}/{name}",
        "fetched_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fetched_from": base + " (public API, no token)",
        "commits": [{"sha": c["sha"], "date": c["commit"]["author"]["date"],
                     "author": (c.get("author") or {}).get("login") or c["commit"]["author"]["name"],
                     "message": c["commit"]["message"]} for c in commits],
        "issues": [{"number": i["number"], "title": i["title"], "state": i["state"],
                    "created_at": i["created_at"], "created_by": i["user"]["login"],
                    "body": i.get("body") or ""} for i in issues if "pull_request" not in i],
    }


def snapshot(name: str) -> dict:
    return read(REPO / "trace" / f"{name}.json")


def parse_message(msg: str) -> dict:
    issue = re.search(r"^Issue: #(\d+)", msg, re.M)
    run = re.search(r"^Run: (\S+)", msg, re.M)
    return {"issue": int(issue.group(1)) if issue else None, "run": run.group(1) if run else None,
            "title": msg.splitlines()[0] if msg else ""}


def find_commit(snap: dict, sha: str) -> dict | None:
    return next((c for c in snap.get("commits", []) if sha and c["sha"].startswith(sha[:7])), None)


# ---------- the release records ----------

def releases() -> list[dict]:
    """One entry per release record the harness saved (first release and each change)."""
    out = []
    conv = REPO / "conversations"
    for f in sorted(conv.glob("*/*/release.json")) + sorted(conv.glob("*/*/change_live.json")):
        rec, order = read(f), read(f.parent / "order.json")
        r = rec.get("release") or {}
        repo = str(rec.get("commit_repo") or "")
        out.append({
            "run_folder": f.parent.parent.name,
            "order_id": f.parent.name,
            "kind": "change" if f.name == "change_live.json" else "first release",
            "product_id": r.get("product_id") or order.get("product_id") or order.get("order_id"),
            "client": order.get("client_name"),
            "version": r.get("version") or rec.get("version"),
            "commit": r.get("commit_sha") or rec.get("commit_sha"),
            "commit_repo": repo or "not recorded (before 18 Dec releases used the harness repo)",
            "in_product_repo": repo.startswith("product:"),
            "product_repo": re.sub(r"[^a-z0-9]+", "-", str(order.get("client_name") or "").lower()).strip("-"),
            "run_id": order.get("run_id"),
            "at": rec.get("at"),
            "record": rel(f),
        })
    return sorted(out, key=lambda x: str(x["at"]))


def mold_of(run_folder: str) -> Path | None:
    found = sorted((REPO / "conversations" / run_folder).glob("*/mold/mold.json"))
    return found[0] if found else None


def release_row(r: dict, source: str) -> dict:
    m = mold_of(r["run_folder"])
    mold = read(m) if m else {}
    return {"at": r["at"], "run_id": r["run_id"], "product_id": r["product_id"], "client": r["client"],
            "kind": r["kind"], "version": r["version"], "commit": r["commit"], "commit_repo": r["commit_repo"],
            "issue": 1 if r["in_product_repo"] else None,
            "mold_path": rel(m) if m else None, "mold_version": mold.get("mold_version"),
            "mold_sha256": sha256(m) if m else None, "record": r["record"], "source": source}


def backfill(rows: list[dict]) -> int:
    """Add a ledger/releases.jsonl row for each release that has none. Marked as backfilled."""
    path = REPO / "ledger" / "releases.jsonl"
    have = {(x.get("run_id"), x.get("product_id"), x.get("version")) for x in jsonl(path)}
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    added = 0
    with path.open("a", encoding="utf-8") as fh:
        for r in rows:
            if (r["run_id"], r["product_id"], r["version"]) in have:
                continue
            fh.write(json.dumps(release_row(r, f"backfilled on {today} from {r['record']}")) + "\n")
            added += 1
    return added


# ---------- TRACE.md ----------

def section(r: dict, stages: list[dict], deploys: list[dict], ledger_rel: list[dict]) -> list[str]:
    snap = snapshot(r["product_repo"]) if r["product_repo"] else {}
    copy = f"`trace/{r['product_repo']}.json`"
    rows: list[tuple[str, str, str]] = []  # (link, what the record shows, record)
    inferred: list[str] = []
    gaps: list[str] = []

    # 1. release commit
    c = find_commit(snap, r["commit"]) if r["in_product_repo"] else None
    msg = parse_message(c["message"]) if c else {}
    if c:
        rows.append(("Release commit", f"`{c['sha'][:7]}` \"{msg['title']}\" by {c['author']} at {c['date']}; "
                     f"message names issue #{msg['issue']} and run `{msg['run']}`",
                     copy))
        if msg["run"] != r["run_id"]:
            gaps.append(f"the commit names run `{msg['run']}` but the order record says `{r['run_id']}`")
    elif r["in_product_repo"]:
        rows.append(("Release commit", f"`{str(r['commit'])[:7]}` NOT FOUND in the saved product repo copy", "-"))
        gaps.append("release commit not found in the product repo copy")
    elif not r["commit"]:
        rows.append(("Release commit", "none recorded: report_change_live was sent without a commit "
                     "(before 18 Dec)", f"`{r['record']}`"))
        gaps.append("no release commit recorded for this change (disclosed in CLAIMS.md)")
    else:
        rows.append(("Release commit", f"`{str(r['commit'])[:7]}` is a harness repo commit "
                     "(releases before 18 Dec used the harness commit)", f"`{r['record']}`"))
        gaps.append("the release commit is not in a product repo (disclosed in CLAIMS.md)")

    # 2. issue
    issue_no = msg.get("issue")
    issue = next((i for i in snap.get("issues", []) if i["number"] == issue_no), None) if issue_no else None
    if issue:
        rows.append(("Issue", f"#{issue['number']} \"{issue['title']}\", opened by {issue['created_by']} "
                     f"at {issue['created_at']}", copy))
        first = min((cm for cm in snap["commits"] if parse_message(cm["message"])["issue"] == issue_no),
                    key=lambda cm: cm["date"], default=None)
        if first and parse_message(first["message"])["run"] != r["run_id"]:
            rows.append(("Issue reuse", f"the issue is older than this run: it was opened at the first build "
                         f"(run `{parse_message(first['message'])['run']}`); later runs find it by title "
                         "and reuse it (`ensure_issues` in `harness/product_repo.py`)",
                         copy))

    # 3. mold
    m = mold_of(r["run_folder"])
    if m:
        mold = read(m)
        rows.append(("Mold", f"version {mold.get('mold_version')}, {len(mold.get('facts') or [])} facts and "
                     f"{len(mold.get('defaults') or [])} defaults, each with its source person and question; "
                     f"sha256 `{sha256(m)[:12]}`", f"`{rel(m)}`"))
    mold_commit = next((cm for cm in snap.get("commits", []) if cm["message"].startswith("Add mold")
                        and parse_message(cm["message"])["run"] == r["run_id"]), None)
    if mold_commit:
        pm = parse_message(mold_commit["message"])
        rows.append(("Mold in product repo", f"`{mold_commit['sha'][:7]}` \"{pm['title']}\" by "
                     f"{mold_commit['author']} at {mold_commit['date']}; names issue #{pm['issue']} and this run",
                     copy))
    if not m and not mold_commit:
        gaps.append("no mold file saved for this run")
    elif not mold_commit:
        gaps.append("the mold was not committed to the product repo in this run (issue #1 says \"built from "
                    "MOLD.md / mold.json\" but no such file was pushed); the mold is in this repo at the path "
                    "above. Fixed for later runs: `harness/build_product.py` now commits the mold first")

    # 4. stage runs of the same run
    mine = [s for s in stages if s.get("run_id") == r["run_id"]]
    if mine:
        parts = [f"{s['stage']} ({s.get('model') or 'no model'}, {s.get('tokens_in', 0)}+{s.get('tokens_out', 0)} "
                 f"tokens, {s.get('ms', 0) / 1000:.1f} s, {s.get('outcome')})" for s in mine]
        rows.append(("Stage runs (same run id)", "; ".join(parts), "`ledger/stages.jsonl`"))
        built = next((s for s in mine if s["stage"] == "implement" and s.get("commit")), None)
        gate = next((s for s in mine if s["stage"] == "gate"), None)
        if built:
            bc = find_commit(snap, built["commit"])
            rows.append(("Agents' commit", f"`{built['commit'][:7]}` "
                         + ("found in the product repo copy" if bc else "NOT found in the product repo copy"),
                         f"`ledger/stages.jsonl`, {copy}"))
        if gate and not str(gate.get("outcome", "")).startswith("released"):
            inferred.append(f"the gate result was \"{gate.get('outcome')}\", so the agents' commit was not "
                            "released; the release commit holds the hand-written desk (CLAIMS.md, gap 3)")
    else:
        rows.append(("Stage runs (same run id)", "none: no stage run in the ledger names this run id",
                     "`ledger/stages.jsonl`"))

    # 5. deploy (blue-green switch to this version just before the release record)
    t = when(r["at"])
    sw = [d for d in deploys if d.get("event") == "switched" and d.get("to") == r["version"]
          and d.get("product_id") == r["product_id"] and t and when(d.get("at"))
          and 0 <= (t - when(d["at"])).total_seconds() <= SWITCH_WINDOW_S]
    if sw:
        d = sw[-1]
        rows.append(("Deploy", f"switched {d.get('from') or '(none)'} -> {d['to']} at {d['at']}",
                     "`ledger/deploys.jsonl`"))
    else:
        rows.append(("Deploy", "no switch row within 15 minutes before the release record", "`ledger/deploys.jsonl`"))

    # 6. release ledger row
    lr = next((x for x in ledger_rel if x.get("run_id") == r["run_id"] and x.get("version") == r["version"]
               and x.get("product_id") == r["product_id"]), None)
    if lr:
        rows.append(("Release ledger row", f"written {'live by the harness' if lr.get('source') == 'live' else lr.get('source')}",
                     "`ledger/releases.jsonl`"))

    out = [f"### {r['client']} {r['version']} ({r['kind']}), {r['run_folder']}", "",
           f"Run `{r['run_id']}`, release record `{r['record']}` at {r['at']}.", "",
           "| Link | What the record shows | Record |", "|---|---|---|"]
    out += [f"| {a} | {b} | {c} |" for a, b, c in rows]
    out += [""]
    if inferred:
        out += ["Inferred (not shown by one record): " + "; ".join(inferred) + ".", ""]
    if gaps:
        out += ["Gaps: " + "; ".join(gaps) + ".", ""]
    return out


def build() -> str:
    rels = releases()
    stages = jsonl(REPO / "ledger" / "stages.jsonl")
    deploys = jsonl(REPO / "ledger" / "deploys.jsonl")
    ledger_rel = jsonl(REPO / "ledger" / "releases.jsonl")
    lines = ["# TRACE.md", "",
             "Generated by `python -m harness.trace`. Do not edit by hand.", "",
             "For each release: the issue, the mold, the stage runs, the release commit and the deploy, "
             "each with the file in THIS repo that shows it. The product repos' commits and issues are saved in "
             "`trace/<repo>.json` (public GitHub API, no token; `fetched_at` inside), so they can be checked "
             "without leaving this repo.", ""]
    for name in PRODUCT_REPOS:
        s = snapshot(name)
        if s:
            lines.append(f"- `trace/{name}.json`: {len(s['commits'])} commits, {len(s['issues'])} issues, "
                         f"fetched {s['fetched_at']} from {s['repo']}")
    lines += ["", "Costs in these rows: see RESULTS.md, \"How cost is measured\".", ""]
    for r in rels:
        lines += section(r, stages, deploys, ledger_rel)
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    if "--fetch" in sys.argv:
        (REPO / "trace").mkdir(exist_ok=True)
        for name in PRODUCT_REPOS:
            data = fetch(name)
            (REPO / "trace" / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            print(f"trace/{name}.json: {len(data['commits'])} commits, {len(data['issues'])} issues")
    print(f"ledger/releases.jsonl: {backfill(releases())} rows backfilled")
    text = build()
    (REPO / "TRACE.md").write_text(text, encoding="utf-8")
    print(text)
