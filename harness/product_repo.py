"""Product repo: a home per product, created by the harness under its own identity.

Restaurant picture: each client gets its own recipe binder (the repo). The
order tickets pinned on the kitchen wall are the issues. The binder is signed
with the restaurant's name (the bot account), not the owner's.

Rules from the brief:
- the repo and issues are created by the harness under its own identity;
- each commit names its issue and the run that made it.

The bot token is read from the environment by name (GITHUB_BOT_TOKEN) and is
never printed, logged or written into a file or a git config.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from harness import mold as mold_mod

REPO_ROOT = Path(__file__).resolve().parent.parent
API = "https://api.github.com"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "product").lower()).strip("-")[:60] or "product"


def commit_message(summary: str, issue: int, run_id: str) -> str:
    """Every commit names its issue and the run that made it."""
    return f"{summary} (#{issue})\n\nIssue: #{issue}\nRun: {run_id}"


def issues_from_mold(m: dict) -> list[dict]:
    """The work list for the cooks, made from the recipe."""
    v = m["mold_version"]
    out = [{
        "key": "mold",
        "title": f"Mold {v}: build {m['client']} from this mold",
        "body": "The product is built from MOLD.md / mold.json.\n\n"
                f"Request:\n> {m['request']}\n\nSuccess: {m['success']['text']}",
    }]
    for r in m["rules"]:
        names = ", ".join(sorted({s["person"] for s in r["sources"]}))
        out.append({
            "key": r["id"],
            "title": f"Implement {r['id']} {r['title']}",
            "body": f"{r['text']}\n\nSource: {names} (see MOLD.md).",
        })
    if m["defaults"]:
        lines = "\n".join(f"- **{d['topic']}**: {d['value']} (reason: {d['reason']})" for d in m["defaults"])
        out.append({
            "key": "defaults",
            "title": f"Confirm {len(m['defaults'])} defaults with the client",
            "body": "Nobody answered these, so the harness chose a default. Confirm or correct:\n\n" + lines,
        })
    if m.get("missing_rules"):
        out.append({
            "key": "gaps",
            "title": "Gap: rules " + ", ".join(m["missing_rules"]) + " never stated",
            "body": "Ask the client's people about these rules before the next build.",
        })
    return out


class GitHub:
    """Tiny GitHub REST client. The token stays in memory only."""

    def __init__(self, token: str | None = None):
        if token is None:
            from dotenv import load_dotenv
            load_dotenv(REPO_ROOT / ".env")
            token = os.environ.get("GITHUB_BOT_TOKEN", "")
        if not token:
            raise RuntimeError("GITHUB_BOT_TOKEN is empty")
        self._token = token
        self.calls = 0

    def request(self, method: str, path: str, body: dict | None = None):
        self.calls += 1
        req = urllib.request.Request(
            API + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self._token}",
                     "Accept": "application/vnd.github+json",
                     "User-Agent": "delivery-harness"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                data = json.loads(raw)
            except Exception:
                data = {"message": raw[:200].decode(errors="replace")}
            return e.code, data

    def git_env(self) -> dict:
        """Auth for git push through env vars, so the token is never in argv or .git/config."""
        basic = base64.b64encode(f"x-access-token:{self._token}".encode()).decode()
        env = dict(os.environ)
        env.update({"GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                    "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
                    "GIT_TERMINAL_PROMPT": "0"})
        return env


def _ok(status: int, data, what: str):
    if status >= 300:
        raise RuntimeError(f"GitHub {what} failed: {status} {data.get('message') if isinstance(data, dict) else data}")
    return data


def ensure_repo(gh: GitHub, name: str, description: str) -> dict:
    me = _ok(*gh.request("GET", "/user"), "who am I")
    status, data = gh.request("GET", f"/repos/{me['login']}/{name}")
    if status == 404:
        data = _ok(*gh.request("POST", "/user/repos", {
            "name": name, "description": description[:300],
            "private": False, "auto_init": True, "has_issues": True}), "create repo")
    else:
        _ok(status, data, "read repo")
    data["_me"] = me
    return data


def ensure_issues(gh: GitHub, full_name: str, wanted: list[dict]) -> dict[str, int]:
    """Create each issue once; re-running finds the existing one by title."""
    existing: dict[str, int] = {}
    page = 1
    while True:
        items = _ok(*gh.request("GET", f"/repos/{full_name}/issues?state=all&per_page=100&page={page}"), "list issues")
        for it in items:
            if "pull_request" not in it:
                existing[it["title"]] = it["number"]
        if len(items) < 100:
            break
        page += 1
    numbers = {}
    for w in wanted:
        if w["title"] in existing:
            numbers[w["key"]] = existing[w["title"]]
            continue
        it = _ok(*gh.request("POST", f"/repos/{full_name}/issues",
                             {"title": w["title"], "body": w["body"]}), "create issue")
        numbers[w["key"]] = it["number"]
    return numbers


def workdir() -> Path:
    return Path(os.environ.get("SIMHOURS_WORKDIR") or (REPO_ROOT.parent / "harness-work"))


def _git(args: list[str], cwd: Path, env: dict | None = None) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def clone(gh: GitHub, repo: dict) -> Path:
    local = workdir() / "products" / repo["name"]
    if not (local / ".git").exists():
        local.parent.mkdir(parents=True, exist_ok=True)
        _git(["clone", repo["clone_url"], str(local)], cwd=local.parent, env=gh.git_env())
    me = repo["_me"]
    _git(["config", "user.name", me["login"]], cwd=local)
    _git(["config", "user.email", f"{me['id']}+{me['login']}@users.noreply.github.com"], cwd=local)
    _git(["pull", "--ff-only"], cwd=local, env=gh.git_env())
    return local


def commit_and_push(gh: GitHub, local: Path, files: dict[str, str], message: str) -> str | None:
    for rel, text in files.items():
        p = local / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    _git(["add", *files.keys()], cwd=local)
    if not _git(["status", "--porcelain"], cwd=local):
        return None  # nothing changed: no empty commit
    _git(["commit", "-q", "-m", message], cwd=local)
    _git(["push", "-q", "origin", "HEAD"], cwd=local, env=gh.git_env())
    return _git(["rev-parse", "HEAD"], cwd=local)


def publish_mold(order_dir: Path, run_id: str, version: str | None = None, gh: GitHub | None = None) -> dict:
    """Create (or reuse) the product repo, its issues, and commit the mold."""
    m = mold_mod.build(order_dir, version)
    gh = gh or GitHub()
    name = slug(m["client"])
    repo = ensure_repo(gh, name, f"{m['client']}: built by a delivery harness from its mold.")
    wanted = issues_from_mold(m)
    numbers = ensure_issues(gh, repo["full_name"], wanted)
    local = clone(gh, repo)
    sha = commit_and_push(gh, local, {
        "MOLD.md": mold_mod.to_markdown(m),
        "mold.json": json.dumps(m, indent=2, ensure_ascii=False) + "\n",
    }, commit_message(f"Add mold {m['mold_version']}", numbers["mold"], run_id))
    return {"repo": repo["html_url"], "issues": numbers, "commit": sha,
            "mold_version": m["mold_version"], "github_calls": gh.calls}


def plan(order_dir: Path, run_id: str, version: str | None = None) -> str:
    """What publish_mold would do, without calling GitHub."""
    m = mold_mod.build(order_dir, version)
    lines = [f"repo: kidan-harness-bot/{slug(m['client'])} (public; reused if it exists)", "issues:"]
    lines += [f"  - {w['title']}" for w in issues_from_mold(m)]
    lines += ["commit: MOLD.md + mold.json", "message:",
              "  " + commit_message(f"Add mold {m['mold_version']}", 1, run_id).replace("\n", "\n  ")]
    return "\n".join(lines)


if __name__ == "__main__":
    # python -m harness.product_repo <order_dir> <run_id> [--go]
    od, rid = Path(sys.argv[1]), sys.argv[2]
    if "--go" in sys.argv:
        print(json.dumps(publish_mold(od, rid), indent=2))
    else:
        print(plan(od, rid))
        print("\n(dry run: add --go to create it on GitHub)")
