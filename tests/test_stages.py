"""Stage loop tests with fake models: no network, no key, no cost."""

import json
import tempfile
from pathlib import Path

from harness import stages

POLICY = (
    "def decide(case):\n"
    "    if case['days'] <= 30:\n"
    "        return {'action': 'refund', 'amount_cents': case['paid_cents']}\n"
    "    return {'action': 'credit', 'amount_cents': case['paid_cents']}\n"
)
INTERFACE = {
    "function": "decide",
    "input_fields": {"days": "days since delivery", "paid_cents": "price paid"},
    "output_fields": {"action": "refund or credit", "amount_cents": "money"},
    "requirements": [{"id": "q1", "rule": "R1", "text": "30 day window"}],
    "examples": [
        {"input": {"days": 3, "paid_cents": 1000}, "output": {"action": "refund", "amount_cents": 1000}, "rule": "R1"},
        {"input": {"days": 40, "paid_cents": 1000}, "output": {"action": "credit"}, "rule": "R2"},
    ],
}
MOLD = {"client": "Test Shop", "mold_version": "1.0.0", "request": "returns", "success": {"text": "x"},
        "rules": [{"id": "R1", "title": "Window", "text": "30 days", "sources": []}],
        "facts": [], "defaults": []}


def fake_caller(busy_models=()):
    log = []

    def call(model, system, user):
        log.append(model)
        if model in busy_models:
            raise stages.Busy("http 503")
        if system is stages.ANALYSE_SYS:
            return json.dumps(INTERFACE), 100, 50
        if system is stages.PLAN_SYS:
            return json.dumps({"files": [{"path": "app/policy.py", "purpose": "rules", "rules": ["R1"]}]}), 80, 20
        return json.dumps({"path": "app/policy.py", "content": POLICY}), 300, 120
    return call, log


def new_run(tmp, caller, budget=20):
    return stages.Run(run_id="run-1", product="test-shop", caller=caller,
                      ledger=Path(tmp) / "stages.jsonl", budget=budget, sleep=lambda s: None)


def rows(tmp):
    return [json.loads(l) for l in (Path(tmp) / "stages.jsonl").read_text(encoding="utf-8").splitlines()]


def test_busy_model_moves_to_backup_and_ledger_says_why():
    with tempfile.TemporaryDirectory() as t:
        call, log = fake_caller(busy_models=("gemini-3.5-flash-lite",))
        run = new_run(t, call)
        run.ask("analyse", stages.ANALYSE_SYS, "{}", issue=1, stage_calls=[])
        r = rows(t)[0]
        assert log == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
        assert r["model"] == "gemini-3.1-flash-lite"
        assert "busy" in r["routing_change"]


def test_full_build_writes_one_ledger_row_per_stage_run_with_commit():
    with tempfile.TemporaryDirectory() as t:
        call, _ = fake_caller()
        run = new_run(t, call)
        prod = Path(t) / "product"
        prod.mkdir()

        def commit(files, msg):
            for rel, text in files.items():
                p = prod / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
            assert "(#1)" in msg and "Run: run-1" in msg
            return "abc123"

        out = stages.build(run, MOLD, prod, {"mold": 1, "R1": 2}, commit)
        stages_seen = [r["stage"] for r in rows(t)]
        assert stages_seen == ["analyse", "plan", "implement", "evaluate"]
        impl = [r for r in rows(t) if r["stage"] == "implement"][0]
        assert impl["commit"] == "abc123" and impl["tokens_in"] == 300
        assert out["evaluate"]["passed"] == 2 and out["evaluate"]["total"] == 2


def test_run_budget_stops_calls():
    with tempfile.TemporaryDirectory() as t:
        call, log = fake_caller()
        run = new_run(t, call, budget=1)
        run.ask("plan", stages.PLAN_SYS, "{}", stage_calls=[])
        try:
            run.ask("plan", stages.PLAN_SYS, "{}", stage_calls=[])
            assert False, "budget should stop the second call"
        except stages.BudgetSpent:
            pass
        assert len(log) == 1


def test_implement_cap_per_stage():
    with tempfile.TemporaryDirectory() as t:
        call, _ = fake_caller()
        run = new_run(t, call)
        calls = ["m"] * stages.ROUTES["implement"]["max_calls"]
        try:
            run.ask("implement", stages.IMPLEMENT_SYS, "{}", stage_calls=calls)
            assert False
        except stages.BudgetSpent as e:
            assert "cap" in str(e)


def test_kill_switch_stops_before_any_call():
    with tempfile.TemporaryDirectory() as t:
        call, log = fake_caller()
        run = new_run(t, call)
        old = stages.STOP_FILE
        stages.STOP_FILE = Path(t) / "STOP_MODEL"
        stages.STOP_FILE.write_text("stop")
        try:
            run.ask("plan", stages.PLAN_SYS, "{}", stage_calls=[])
            assert False
        except stages.BudgetSpent as e:
            assert "kill switch" in str(e)
        finally:
            stages.STOP_FILE = old
        assert log == []


def test_same_model_is_paced_to_its_per_minute_limit():
    with tempfile.TemporaryDirectory() as t:
        call, _ = fake_caller()
        waits = []
        run = stages.Run(run_id="r", product="p", caller=call, ledger=Path(t) / "l.jsonl",
                         sleep=waits.append)
        run.ask("implement", stages.IMPLEMENT_SYS, "{}", stage_calls=[], defer=True)
        run.ask("implement", stages.IMPLEMENT_SYS, "{}", stage_calls=[], defer=True)
        assert waits and 11 < waits[0] <= 12  # 5 per minute -> 12 s apart


def test_all_busy_waits_and_tries_the_list_once_more():
    with tempfile.TemporaryDirectory() as t:
        state = {"n": 0}

        def call(model, system, user):
            state["n"] += 1
            if state["n"] <= 2:  # both models busy in round 1
                raise stages.Busy("http 503")
            return json.dumps({"files": []}), 1, 1
        waits = []
        run = stages.Run(run_id="r", product="p", caller=call, ledger=Path(t) / "l.jsonl", sleep=waits.append)
        _, entry = run.ask("plan", stages.PLAN_SYS, "{}")
        assert stages.ROUND_WAIT_S in waits and entry["model"] == "gemini-3.5-flash-lite"
        assert len(entry["tried"]) == 2


def test_interface_always_has_action_amount_and_rules():
    i = stages.normalise_interface({"output_fields": {"decision": "x"}, "examples": [{"bad": 1}]})
    assert {"action", "amount_cents", "rules", "decision"} <= set(i["output_fields"])
    assert i["examples"] == [] and i["function"] == "decide"


def test_plan_rules_become_known_rule_ids():
    mold = {"rules": [{"id": "R2"}, {"id": "R11"}]}
    p = stages.normalise_plan({"files": [{"path": "app/policy.py",
                                          "rules": ["Must handle R11 first", "Implement R2 and R99"]}]}, mold)
    assert p["files"][0]["rules"] == ["R2", "R11"]


def test_plan_always_includes_policy_file():
    p = stages.normalise_plan({"files": [{"path": "app/utils.py", "rules": []}]}, {"rules": [{"id": "R1"}]})
    assert p["files"][0]["path"] == "app/policy.py"


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); n += 1
    print(f"stages: {n} passed")
