"""OpenRouter backup door: used last, capped in dollars, recorded in the ledger.

No real call is made: a fake `post` stands in for OpenRouter.
"""

import json
import tempfile
from pathlib import Path

from harness import openrouter, stages


class FakeResponse:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data or {}
        self.text = json.dumps(self._data)

    def json(self):
        return self._data


def ok_post(content, cost=0.0012, seen=None):
    def post(body):
        if seen is not None:
            seen.append(body)
        return FakeResponse(200, {"choices": [{"message": {"content": content}}],
                                  "usage": {"prompt_tokens": 400, "completion_tokens": 100, "cost": cost}})
    return post


def caller_with(post, spent_file, gemini_busy=True, log=None):
    def call(model, system, user):
        if log is not None:
            log.append(model)
        if model.startswith("or:"):
            return openrouter.call(model[3:], system, user, post=post, spent_file=spent_file)
        if gemini_busy:
            raise stages.Busy("http 429")
        return json.dumps({"files": []}), 10, 5
    return call


def rows(path):
    return [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines()]


def test_backup_is_tried_only_after_every_gemini_model_and_ledger_records_it():
    with tempfile.TemporaryDirectory() as t:
        spent, log = Path(t) / "spent.json", []
        call = caller_with(ok_post('{"files": []}'), spent, log=log)
        run = stages.Run(run_id="r", product="p", caller=call, ledger=Path(t) / "l.jsonl",
                         sleep=lambda s: None, backup=True)
        run.ask("plan", stages.PLAN_SYS, "{}", stage_calls=[])
        assert log == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "or:google/gemini-3.5-flash-lite"]
        r = rows(Path(t) / "l.jsonl")[0]
        assert r["model"] == "or:google/gemini-3.5-flash-lite"
        assert r["harness"] == "openrouter-api" and r["cost_usd"] == 0.0012
        assert "429" in r["routing_change"]
        assert openrouter.spent_usd(spent) == 0.0012


def test_backup_off_means_openrouter_is_never_called():
    with tempfile.TemporaryDirectory() as t:
        log = []
        call = caller_with(ok_post("{}"), Path(t) / "spent.json", log=log)
        run = stages.Run(run_id="r", product="p", caller=call, ledger=Path(t) / "l.jsonl",
                         sleep=lambda s: None)
        try:
            run.ask("plan", stages.PLAN_SYS, "{}")
            assert False, "every Gemini model was busy"
        except RuntimeError:
            pass
        assert not any(m.startswith("or:") for m in log)


def test_gemini_working_means_no_backup_and_no_cost():
    with tempfile.TemporaryDirectory() as t:
        spent, log = Path(t) / "spent.json", []
        call = caller_with(ok_post("{}"), spent, gemini_busy=False, log=log)
        run = stages.Run(run_id="r", product="p", caller=call, ledger=Path(t) / "l.jsonl",
                         sleep=lambda s: None, backup=True)
        run.ask("plan", stages.PLAN_SYS, "{}")
        assert log == ["gemini-3.5-flash-lite"] and openrouter.spent_usd(spent) == 0.0


def test_money_cap_refuses_before_calling_and_the_refusal_is_not_counted():
    with tempfile.TemporaryDirectory() as t:
        spent = Path(t) / "spent.json"
        spent.write_text(json.dumps({"usd": openrouter.budget_usd()}), encoding="utf-8")
        seen = []
        call = caller_with(ok_post("{}", seen=seen), spent)
        run = stages.Run(run_id="r", product="p", caller=call, ledger=Path(t) / "l.jsonl",
                         sleep=lambda s: None, backup=True)
        try:
            run.ask("plan", stages.PLAN_SYS, "{}")
            assert False
        except RuntimeError:
            pass
        assert seen == []  # no request reached OpenRouter
        tried = rows(Path(t) / "l.jsonl")[0]["tried"]
        assert any("budget" in x["result"] for x in tried)
        assert run.calls == 0  # busy answers and refusals use no quota or money, so none count


def test_busy_answers_do_not_spend_the_stage_cap_so_the_backup_is_reached():
    with tempfile.TemporaryDirectory() as t:
        log = []
        call = caller_with(ok_post('{"path": "app/policy.py", "content": "x"}'), Path(t) / "s.json", log=log)
        run = stages.Run(run_id="r", product="p", caller=call, ledger=Path(t) / "l.jsonl",
                         sleep=lambda s: None, backup=True, budget=1)
        calls = []
        _, entry = run.ask("implement", stages.IMPLEMENT_SYS, "{}", stage_calls=calls, defer=True)
        assert entry["model"] == "or:google/gemini-3.6-flash"
        assert run.calls == 1 and calls == ["or:google/gemini-3.6-flash"]


def test_cost_falls_back_to_the_checked_price_when_not_reported():
    with tempfile.TemporaryDirectory() as t:
        def post(body):
            return FakeResponse(200, {"choices": [{"message": {"content": "{}"}}],
                                      "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0}})
        _, _, _, cost = openrouter.call("google/gemini-3.6-flash", "s", "u", post=post,
                                        spent_file=Path(t) / "s.json")
        assert cost == 0.75


def test_busy_and_unknown_model_and_kill_switch():
    with tempfile.TemporaryDirectory() as t:
        spent = Path(t) / "s.json"
        try:
            openrouter.call("google/gemini-3.6-flash", "s", "u", post=lambda b: FakeResponse(429), spent_file=spent)
            assert False
        except stages.Busy:
            pass
        try:
            openrouter.call("some/unpriced-model", "s", "u", post=ok_post("{}"), spent_file=spent)
            assert False
        except openrouter.Refused:
            pass
        stop = Path(t) / "STOP_MODEL"
        stop.write_text("stop")
        try:
            openrouter.call("google/gemini-3.6-flash", "s", "u", post=ok_post("{}"), stop_file=stop,
                            spent_file=spent)
            assert False
        except openrouter.Refused as e:
            assert "kill switch" in str(e)
        assert openrouter.spent_usd(spent) == 0.0


def test_examiner_backups_are_never_builder_models_and_every_backup_has_a_price():
    assert not set(stages.OPENROUTER_BACKUPS["examine"]) & stages.BUILDER_MODELS
    for models in stages.OPENROUTER_BACKUPS.values():
        for m in models:
            assert m[3:] in openrouter.PRICES


def test_the_key_is_never_in_the_request_body():
    with tempfile.TemporaryDirectory() as t:
        seen = []
        openrouter.call("google/gemini-3.5-flash-lite", "s", "u", post=ok_post("{}", seen=seen),
                        spent_file=Path(t) / "s.json")
        assert "Authorization" not in json.dumps(seen[0]) and "OPENROUTER" not in json.dumps(seen[0])


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); n += 1
    print(f"openrouter: {n} passed")
