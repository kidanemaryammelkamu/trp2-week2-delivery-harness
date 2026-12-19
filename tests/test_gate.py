"""Examiner, gate and mutation tests. Fake models only: no network, no cost."""

import json
import tempfile
from pathlib import Path

from harness import gate, stages

GOOD_POLICY = (
    "def decide(case):\n"
    "    if case['days'] <= 30:\n"
    "        return {'action': 'refund', 'amount_cents': case['paid_cents'] - 800, 'rules': ['R1', 'R5']}\n"
    "    return {'action': 'credit', 'amount_cents': case['paid_cents'], 'rules': ['R2']}\n"
)
BAD_POLICY = GOOD_POLICY.replace("<= 30", "< 30")  # day 30 is wrong
INTERFACE = {"input_fields": {"days": "days since delivery", "paid_cents": "paid", "is_gift": "gift"},
             "output_fields": {}, "examples": [{"input": {"days": 1, "paid_cents": 1, "is_gift": True}}]}
CHECKS_RAW = {"checks": [
    {"rule": "R1", "input": {"days": 13, "paid_cents": 18000},
     "expect": {"action": "refund", "amount_cents": 17200, "rules_include": ["R1"]}},
    {"rule": "R1", "input": {"days": 30, "paid_cents": 10000},
     "expect": {"action": "refund", "amount_cents": 9200}},
    {"rule": "R2", "input": {"days": 31, "paid_cents": 10000},
     "expect": {"action": "credit", "amount_cents": 10000, "rules_include": ["R2"]}},
    {"rule": "R9", "input": {"invented_field": 1}, "expect": {"action": "refund"}},  # unknown field: dropped
    {"rule": "R1", "input": {"days": 2}, "expect": {}},  # nothing to check: dropped
]}


def product(tmp, policy):
    d = Path(tmp) / "product"
    (d / "app").mkdir(parents=True)
    (d / "app" / "__init__.py").write_text("")
    (d / "app" / "policy.py").write_text(policy)
    return d


def fake_run(tmp, reply=CHECKS_RAW):
    prompts = []

    def call(model, system, user):
        prompts.append((model, system, user))
        return json.dumps(reply), 500, 400
    return stages.Run(run_id="r1", product="shop", caller=call, ledger=Path(tmp) / "l.jsonl",
                      sleep=lambda s: None), prompts


def test_checks_keep_known_fields_and_fill_the_rest():
    checks = gate.normalise_checks(CHECKS_RAW, INTERFACE)
    assert len(checks) == 3
    assert checks[0]["input"] == {"days": 13, "paid_cents": 18000, "is_gift": False}
    assert checks[0]["money"] is True


def test_examiner_uses_gemma_first_and_sees_no_builder_examples():
    with tempfile.TemporaryDirectory() as t:
        run, prompts = fake_run(t)
        checks, entry = gate.examine(run, {"client": "Shop", "rules": []}, INTERFACE, None)
        assert entry["model"] == "gemma-4-31b-it"
        assert "examples" not in json.loads(prompts[0][2])
        assert entry["model"] not in stages.BUILDER_MODELS


MOLD = {"client": "Shop", "rules": [
    {"id": "R2", "title": "Late returns", "text": "Unused items returned on day 31 to day 60 get store credit."},
    {"id": "R10", "title": "Approval", "text": "Any single refund above $250 waits for approval. An $8 label fee."},
    {"id": "R11", "title": "Person", "text": "More than 3 returns by the same customer in the last 90 days."},
]}


def test_limits_are_read_from_the_mold_and_lookback_periods_skipped():
    lims = {(l["kind"], l["value"]) for l in gate.limits_from_mold(MOLD)}
    assert lims == {("days", 31), ("days", 60), ("cents", 25000), ("count", 3)}  # not 90 days, not the $8 fee


def test_boundary_coverage_counts_checks_on_each_side():
    lims = gate.limits_from_mold(MOLD)
    checks = [{"input": {"days": 30}, "expect": {}}, {"input": {"days": 31}, "expect": {}},
              {"input": {"days": 60}, "expect": {}},  # 60 alone is not enough
              {"input": {"customer_returns_last_90_days": 3}, "expect": {}},
              {"input": {"customer_returns_last_90_days": 4}, "expect": {}}]
    cov = gate.boundary_coverage(checks, lims)
    assert {(l["kind"], l["value"]) for l in cov["covered"]} == {("days", 31), ("count", 3)}
    assert {(l["kind"], l["value"]) for l in cov["missing"]} == {("days", 60), ("cents", 25000)}


def test_examiner_is_asked_once_more_for_uncovered_limits():
    with tempfile.TemporaryDirectory() as t:
        first = {"checks": [{"rule": "R2", "input": {"days": 13, "paid_cents": 18000},
                             "expect": {"action": "refund", "amount_cents": 17200}}]}
        more = {"checks": [{"rule": "R2", "input": {"days": d, "paid_cents": 10000},
                            "expect": {"action": "credit"}} for d in (30, 31, 60, 61)]}
        replies = [first, more]
        prompts = []

        def call(model, system, user):
            prompts.append(user)
            return json.dumps(replies[len(prompts) - 1]), 10, 10
        run = stages.Run(run_id="r1", product="shop", caller=call, ledger=Path(t) / "l.jsonl",
                         sleep=lambda s: None)
        mold = {"client": "Shop", "rules": MOLD["rules"][:1]}
        checks, entry = gate.examine(run, mold, INTERFACE, None)
        assert len(prompts) == 2 and "write_checks_only_for" in json.loads(prompts[1])
        assert len(checks) == 5 and len({c["id"] for c in checks}) == 5
        assert len(entry["boundary_coverage"]["covered"]) == 2


def test_gate_releases_good_code_and_runs_money_checks_three_times():
    with tempfile.TemporaryDirectory() as t:
        d = product(t, GOOD_POLICY)
        run, _ = fake_run(t)
        checks = gate.normalise_checks(CHECKS_RAW, INTERFACE)
        old = gate.CHECKS_ROOT, gate.PRIVATE_CHECKS_ROOT
        gate.CHECKS_ROOT, gate.PRIVATE_CHECKS_ROOT = Path(t) / "checks", Path(t) / "private"
        try:
            out = gate.gate(run, d, "shop", "1.0.0", "abc", checks, "gemma-4-31b-it", None)
        finally:
            gate.CHECKS_ROOT, gate.PRIVATE_CHECKS_ROOT = old
        assert out["released"] is True and out["passed"] == 3
        saved = json.loads((Path(t) / "checks/shop/1.0.0/gate.json").read_text())
        assert all(r["runs"] == 3 for r in saved["results"])


def test_gate_blocks_a_boundary_bug():
    with tempfile.TemporaryDirectory() as t:
        d = product(t, BAD_POLICY)
        run, _ = fake_run(t)
        checks = gate.normalise_checks(CHECKS_RAW, INTERFACE)
        old = gate.CHECKS_ROOT, gate.PRIVATE_CHECKS_ROOT
        gate.CHECKS_ROOT, gate.PRIVATE_CHECKS_ROOT = Path(t) / "checks", Path(t) / "private"
        try:
            out = gate.gate(run, d, "shop", "1.0.0", "abc", checks, "gemma-4-31b-it", None)
        finally:
            gate.CHECKS_ROOT, gate.PRIVATE_CHECKS_ROOT = old
        assert out["released"] is False
        assert [f["id"] for f in out["failed"]] == ["C2"]  # the day-30 check
        row = json.loads((Path(t) / "l.jsonl").read_text().splitlines()[-1])
        assert row["stage"] == "gate" and row["outcome"].startswith("blocked")


def test_checks_stay_private_and_only_their_sha256_is_public():
    with tempfile.TemporaryDirectory() as t:
        d = product(t, GOOD_POLICY)
        run, _ = fake_run(t)
        checks = gate.normalise_checks(CHECKS_RAW, INTERFACE)
        old = gate.CHECKS_ROOT, gate.PRIVATE_CHECKS_ROOT
        gate.CHECKS_ROOT, gate.PRIVATE_CHECKS_ROOT = Path(t) / "checks", Path(t) / "private"
        try:
            gate.gate(run, d, "shop", "1.0.0", "abc", checks, "gemma-4-31b-it", None)
            public = Path(t) / "checks/shop/1.0.0"
            assert not (public / "checks.json").exists()            # nothing to read in the public repo
            assert (Path(t) / "private/shop/1.0.0/checks.json").exists()
            saved = json.loads((public / "gate.json").read_text())
            assert saved["checks_sha256"] == (public / "checks.sha256").read_text().split()[0]
            assert all("got" not in r for r in saved["results"] if r["passed"])  # no expected value leaks
            assert gate.load_checks("shop", "1.0.0") == checks       # the gate can read them back
            (Path(t) / "private/shop/1.0.0/checks.json").write_text("[]")
            try:                                                     # a swapped file is refused
                gate.load_checks("shop", "1.0.0")
                assert False, "a changed checks file must be refused"
            except ValueError:
                pass
        finally:
            gate.CHECKS_ROOT, gate.PRIVATE_CHECKS_ROOT = old


def test_mutation_testing_records_which_check_caught_each_planted_bug():
    with tempfile.TemporaryDirectory() as t:
        d = product(t, GOOD_POLICY)
        checks = gate.normalise_checks(CHECKS_RAW, INTERFACE)
        res = gate.mutation_test(d, checks)
        assert res["mutants"] >= 3
        lt = [r for r in res["results"] if r["original"].startswith("if case['days'] <= 30")]
        assert lt and lt[0]["caught"] and "C2" in lt[0]["caught_by"]


def test_checks_never_reach_a_builder_prompt():
    with tempfile.TemporaryDirectory() as t:
        marker = "HIDDEN-CHECK-MARKER-42"
        seen = []

        def call(model, system, user):
            seen.append(system + user)
            if system is stages.ANALYSE_SYS:
                return json.dumps({"input_fields": {"days": "d"}, "examples": []}), 1, 1
            if system is stages.PLAN_SYS:
                return json.dumps({"files": [{"path": "app/policy.py", "rules": []}]}), 1, 1
            return json.dumps({"path": "app/policy.py", "content": GOOD_POLICY}), 1, 1
        run = stages.Run(run_id="r", product="p", caller=call, ledger=Path(t) / "l.jsonl", sleep=lambda s: None)
        checks_dir = Path(t) / "checks"
        checks_dir.mkdir()
        (checks_dir / "checks.json").write_text(marker)
        prod = Path(t) / "prod"
        prod.mkdir()
        stages.build(run, {"client": "S", "mold_version": "1.0.0", "rules": [], "defaults": [], "facts": []},
                     prod, {"mold": 1})
        assert seen and all(marker not in s for s in seen)
        assert not any("checks" in p.name for p in prod.rglob("*"))


def test_gemma_reply_in_code_fences_is_parsed():
    assert stages.parse_json('Here:\n```json\n{"checks": []}\n```') == {"checks": []}


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); n += 1
    print(f"gate: {n} passed")
