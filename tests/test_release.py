"""The release commit lands in the product repo (a local stand-in for GitHub), with issue and run."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import harness.product_repo as pr
from harness import release


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class LocalGH:
    """No token, no network: pushes go to a bare repo on disk."""
    def git_env(self):
        return dict(os.environ)


def setup():
    tmp = Path(tempfile.mkdtemp())
    remote = tmp / "remote.git"
    git("init", "-q", "--bare", str(remote), cwd=tmp)
    local = tmp / "work" / "products" / "halden-trail"
    local.parent.mkdir(parents=True)
    git("clone", "-q", str(remote), str(local), cwd=tmp)
    git("config", "user.name", "bot", cwd=local)
    git("config", "user.email", "bot@example.test", cwd=local)
    (local / "README.md").write_text("x")
    git("add", ".", cwd=local)
    git("commit", "-q", "-m", "init", cwd=local)
    git("push", "-q", "origin", "HEAD", cwd=local)
    os.environ["SIMHOURS_WORKDIR"] = str(tmp / "work")
    return tmp, remote, local


def test_release_commit_is_in_the_product_repo_and_names_issue_and_run():
    tmp, remote, local = setup()
    try:
        out = release.commit_release("Halden Trail", "1.0.0", "run-42", "note", gh=LocalGH())
        assert out["commit_repo"] == "product:halden-trail"
        assert git("cat-file", "-t", out["commit"], cwd=remote) == "commit"  # it is on the "GitHub" side
        msg = git("log", "-1", "--format=%B", out["commit"], cwd=remote)
        assert "Issue: #1" in msg and "Run: run-42" in msg
        files = git("ls-tree", "-r", "--name-only", out["commit"], cwd=remote).splitlines()
        assert "live/halden/desk.py" in files and "live/appkit.py" in files and "live/RELEASE.md" in files
    finally:
        os.environ.pop("SIMHOURS_WORKDIR", None)
        shutil.rmtree(tmp, ignore_errors=True)


def test_no_product_repo_falls_back_to_harness_commit_and_says_so():
    tmp = Path(tempfile.mkdtemp())
    os.environ["SIMHOURS_WORKDIR"] = str(tmp)
    try:
        out = release.commit_release("Halden Trail", "1.0.0", "run-42", gh=LocalGH())
        assert out["commit_repo"] == "harness" and out["detail"] == "no product repo clone"
        assert len(out["commit"]) >= 7
    finally:
        os.environ.pop("SIMHOURS_WORKDIR", None)
        shutil.rmtree(tmp, ignore_errors=True)


def test_unknown_client_has_no_app_files():
    assert release.app_files("Juniper Bikes") == {}


def test_record_writes_one_release_row_with_the_mold_hash():
    import hashlib
    import json as _json
    tmp_path = Path(tempfile.mkdtemp())

    order_dir = release.REPO / "conversations" / "larkspur-run6" / "larkspur-order-1"
    mold = order_dir / "mold" / "mold.json"
    ledger = tmp_path / "releases.jsonl"
    order = {"run_id": "run-x", "client_name": "Larkspur Pantry"}
    rel = {"commit": "abc1234", "commit_repo": "product:larkspur-pantry"}
    release.record("first release", order, "larkspur-order-1", "1.0.0", rel, order_dir, "2026-12-20T00:00:00+00:00",
                   ledger=ledger)
    rows = [_json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    row = rows[0]
    assert row["run_id"] == "run-x" and row["version"] == "1.0.0" and row["commit"] == "abc1234"
    assert row["issue"] == 1 and row["source"] == "live"
    assert row["mold_sha256"] == hashlib.sha256(mold.read_bytes()).hexdigest()


def test_record_without_a_product_repo_names_no_issue():
    tmp_path = Path(tempfile.mkdtemp())
    row = release.record("change", {"run_id": "r"}, "p", "1.1.0", {"commit": "h", "commit_repo": "harness"},
                         tmp_path, "t", ledger=tmp_path / "l.jsonl")
    assert row["issue"] is None and row["mold_sha256"] is None


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
    print(f"release: {n} passed")
