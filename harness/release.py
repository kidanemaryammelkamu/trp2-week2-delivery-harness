"""Put the released app into the PRODUCT repo, and give its commit to the release record.

The Final brief: "A commit in RELEASES.md that is not in its product repository
scores 1 on Build and traceability." So the commit sent with
mark_build_complete / report_change_live must be a commit of the product repo
that contains the code serving the traffic.

At release, the client's app package (harness/<client>/), the shared plumbing
(harness/appkit.py) and its rules file (rules/<client>.json) are copied into
live/ in the product repo and committed by the bot, naming issue #1 and the run.
If the product repo cannot be used (no clone, GitHub down), the harness repo's
commit is used instead and the record says so (`commit_repo`), never hidden.
"""

from __future__ import annotations

import datetime as dt
import importlib
from pathlib import Path

from . import product_repo as pr
from .apps import APPS, app_key

REPO = Path(__file__).resolve().parent.parent


def app_files(client_name: str) -> dict[str, str]:
    """The files that make up this client's live app, as {path in product repo: text}."""
    key = app_key(client_name)
    if key is None:
        return {}
    module = APPS[key].split(":")[0]
    package_dir = Path(importlib.import_module(module).__file__).parent
    files = {f"live/{package_dir.name}/{p.name}": p.read_text(encoding="utf-8")
             for p in sorted(package_dir.glob("*.py"))}
    files["live/appkit.py"] = (REPO / "harness" / "appkit.py").read_text(encoding="utf-8")
    rules = REPO / "rules" / f"{key}.json"
    if rules.exists():
        files[f"live/rules/{key}.json"] = rules.read_text(encoding="utf-8")
    return files


def harness_commit() -> str:
    try:
        return pr._git(["rev-parse", "HEAD"], cwd=REPO)
    except Exception:
        return "not recorded"


def commit_release(client_name: str, version: str, run_id: str, note: str = "",
                   gh: pr.GitHub | None = None) -> dict:
    """Commit the live app into the product repo. Returns {"commit", "commit_repo", "detail"}."""
    local = pr.workdir() / "products" / pr.slug(client_name)
    files = app_files(client_name)
    if not (local / ".git").exists() or not files:
        why = "no product repo clone" if not (local / ".git").exists() else "no app registered for this client"
        return {"commit": harness_commit(), "commit_repo": "harness", "detail": why}
    try:
        gh = gh or pr.GitHub()
        files["live/RELEASE.md"] = (
            f"# Release {version}\n\nRun: {run_id}\nReleased: {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}\n\n"
            "This folder is the code that served live traffic for this version.\n"
            f"{note}\n")
        pr.commit_and_push(gh, local, files, pr.commit_message(f"Release {version}", 1, run_id))
        pr._git(["push", "-q", "origin", "HEAD"], cwd=local, env=gh.git_env())  # make sure HEAD is on GitHub
        return {"commit": pr._git(["rev-parse", "HEAD"], cwd=local), "commit_repo": f"product:{local.name}",
                "detail": "live app committed to the product repo"}
    except Exception as e:
        return {"commit": harness_commit(), "commit_repo": "harness",
                "detail": f"product repo commit failed: {type(e).__name__}: {e}"[:300]}


LEDGER = REPO / "ledger" / "releases.jsonl"


def record(kind: str, order: dict, product_id: str, version: str, rel: dict, mold_dir: Path,
           at: str, ledger: Path | None = None) -> dict:
    """Write one release row to ledger/releases.jsonl at release time (first release or change).

    It ties the run, the version, the release commit, its issue and the mold (by sha256, which
    stays true when the order folder is later moved into conversations/<run folder>/).
    """
    import hashlib
    import json

    mold_file = mold_dir / "mold" / "mold.json"
    mold = json.loads(mold_file.read_text(encoding="utf-8")) if mold_file.exists() else {}
    row = {"at": at, "run_id": order.get("run_id"), "product_id": product_id,
           "client": order.get("client_name"), "kind": kind, "version": version,
           "commit": rel.get("commit"), "commit_repo": rel.get("commit_repo"),
           "issue": 1 if str(rel.get("commit_repo", "")).startswith("product:") else None,
           "mold_path": mold_file.relative_to(REPO).as_posix() if mold else None,
           "mold_version": mold.get("mold_version"),
           "mold_sha256": hashlib.sha256(mold_file.read_bytes()).hexdigest() if mold else None,
           "source": "live"}
    path = ledger or LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return row
