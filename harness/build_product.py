"""Build one product end to end: mold -> repo + issues -> stages -> commit by the bot.

python -m harness.build_product <order_dir> <run_id> [max_model_calls]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from harness import mold as mold_mod
from harness import openrouter
from harness import product_repo as pr
from harness import stages


def main(order_dir: Path, run_id: str, max_calls: int = 8) -> dict:
    m = mold_mod.build(order_dir)
    gh = pr.GitHub()
    repo = pr.ensure_repo(gh, pr.slug(m["client"]), f"{m['client']}: built by a delivery harness from its mold.")
    issues = pr.ensure_issues(gh, repo["full_name"], pr.issues_from_mold(m))
    local = pr.clone(gh, repo)
    run = stages.Run(run_id=run_id, product=repo["name"], budget=max_calls, backup=openrouter.enabled())

    def commit(files: dict[str, str], message: str) -> str | None:
        return pr.commit_and_push(gh, local, files, message)

    out = stages.build(run, m, local, issues, commit)
    out["repo"] = repo["html_url"]
    out["github_calls"] = gh.calls
    return out


if __name__ == "__main__":
    limit = int(sys.argv[3]) if len(sys.argv) > 3 else 8
    print(json.dumps(main(Path(sys.argv[1]), sys.argv[2], limit), indent=2))
