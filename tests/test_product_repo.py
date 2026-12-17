"""Product repo tests. A fake GitHub is used: no network, no token."""

from harness import product_repo as pr


class FakeGitHub:
    def __init__(self):
        self.calls = 0
        self.repos = {}
        self.issues = []

    def request(self, method, path, body=None):
        self.calls += 1
        if path == "/user":
            return 200, {"login": "bot", "id": 7}
        if method == "GET" and path.startswith("/repos/bot/") and "/issues" not in path:
            name = path.split("/")[-1]
            return (200, self.repos[name]) if name in self.repos else (404, {"message": "Not Found"})
        if method == "POST" and path == "/user/repos":
            r = {"name": body["name"], "full_name": "bot/" + body["name"],
                 "html_url": "https://github.com/bot/" + body["name"],
                 "clone_url": "https://github.com/bot/" + body["name"] + ".git"}
            self.repos[body["name"]] = r
            return 201, r
        if method == "GET" and "/issues" in path:
            return 200, [{"title": i["title"], "number": i["number"]} for i in self.issues]
        if method == "POST" and path.endswith("/issues"):
            n = len(self.issues) + 1
            self.issues.append({"title": body["title"], "number": n})
            return 201, {"number": n}
        return 500, {"message": "unexpected " + path}


MOLD = {
    "mold_version": "1.0.0", "client": "Test Shop", "request": "Handle returns.",
    "success": {"text": "70% closed"},
    "rules": [{"id": "R2", "title": "Late returns", "text": "Credit.", "sources": [{"person": "ivy"}]}],
    "defaults": [{"topic": "clock", "value": "virtual", "reason": "brief"}],
    "missing_rules": ["R1"],
}


def test_commit_message_names_issue_and_run():
    msg = pr.commit_message("Add mold 1.0.0", 3, "run-abc")
    assert "(#3)" in msg and "Run: run-abc" in msg


def test_issues_cover_mold_rules_defaults_and_gaps():
    keys = [i["key"] for i in pr.issues_from_mold(MOLD)]
    assert keys == ["mold", "R2", "defaults", "gaps"]


def test_repo_is_created_once_then_reused():
    gh = FakeGitHub()
    pr.ensure_repo(gh, "test-shop", "d")
    pr.ensure_repo(gh, "test-shop", "d")
    assert list(gh.repos) == ["test-shop"]


def test_issues_are_not_duplicated_on_rerun():
    gh = FakeGitHub()
    wanted = pr.issues_from_mold(MOLD)
    first = pr.ensure_issues(gh, "bot/test-shop", wanted)
    second = pr.ensure_issues(gh, "bot/test-shop", wanted)
    assert first == second and len(gh.issues) == len(wanted)


def test_slug_is_safe_repo_name():
    assert pr.slug("Halden Trail!") == "halden-trail"


def test_git_auth_is_not_in_arguments():
    gh = pr.GitHub(token="secret-value")
    env = gh.git_env()
    assert "secret-value" not in str(env.get("GIT_CONFIG_KEY_0"))
    assert env["GIT_CONFIG_VALUE_0"].startswith("AUTHORIZATION: basic ")


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); n += 1
    print(f"product_repo: {n} passed")
