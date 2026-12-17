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


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
    print(f"release: {n} passed")
