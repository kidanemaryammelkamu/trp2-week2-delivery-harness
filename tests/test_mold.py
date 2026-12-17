"""Mold tests: every line has a source or is a marked default."""

import json
import tempfile
from pathlib import Path

from harness import mold


def make_order(tmp: Path, answers: list[tuple[str, str, str]]) -> Path:
    d = tmp / "order"
    d.mkdir()
    (d / "order.json").write_text(json.dumps({
        "order_id": "shop-1", "client_name": "Test Shop",
        "virtual_now": "2026-12-13T23:00:00Z",
        "request_text": "Handle returns. We measure success by tickets closed.",
    }), encoding="utf-8")
    lines = [json.dumps({"persona_id": p, "role": "lead", "question": q, "answer": a,
                         "at": "t"}) for p, q, a in answers]
    (d / "questions.jsonl").write_text("\n".join(lines), encoding="utf-8")
    return d


def test_rule_answer_keeps_its_source():
    with tempfile.TemporaryDirectory() as t:
        d = make_order(Path(t), [("ivy", "Late returns?", "R2 Late returns. Day 31 to 60 get credit.")])
        m = mold.build(d)
        assert m["rules"][0]["id"] == "R2"
        assert m["rules"][0]["sources"][0]["person"] == "ivy"


def test_redirect_reply_is_not_used_as_an_answer():
    with tempfile.TemporaryDirectory() as t:
        d = make_order(Path(t), [("tomas", "Kit pricing?", "Ask me about approvals, limits or fees.")])
        m = mold.build(d)
        assert m["rules"] == [] and m["facts"] == []
        assert m["unanswered_questions"][0]["person"] == "tomas"


def test_unanswered_topics_become_marked_defaults_with_reasons():
    with tempfile.TemporaryDirectory() as t:
        d = make_order(Path(t), [])
        m = mold.build(d)
        assert m["defaults"], "expected defaults when nobody answered"
        assert all(x["default"] is True and x["reason"] for x in m["defaults"])


def test_answered_topic_does_not_get_a_default():
    with tempfile.TemporaryDirectory() as t:
        d = make_order(Path(t), [("sam", "Clock?", "Use the virtual clock in UTC.")])
        topics = {x["topic"] for x in mold.build(d)["defaults"]}
        assert "clock" not in topics


def test_any_business_topics_get_defaults_until_answered():
    with tempfile.TemporaryDirectory() as t:
        topics = {x["topic"] for x in mold.build(make_order(Path(t), []))["defaults"]}
        assert {"approval_limit", "scheduled_work", "people_only", "limits"} <= topics
    with tempfile.TemporaryDirectory() as t:
        d = make_order(Path(t), [("ana", "Jobs?", "The stock count runs every day at 06:00.")])
        topics = {x["topic"] for x in mold.build(d)["defaults"]}
        assert "scheduled_work" not in topics and "approval_limit" in topics


def test_missing_rule_numbers_are_flagged_as_gaps():
    with tempfile.TemporaryDirectory() as t:
        d = make_order(Path(t), [("ivy", "a", "R1 Window. 30 days."), ("ivy", "b", "R4 Final sale. No returns.")])
        assert mold.build(d)["missing_rules"] == ["R2", "R3"]


def test_success_falls_back_to_the_request_sentence():
    with tempfile.TemporaryDirectory() as t:
        d = make_order(Path(t), [])
        s = mold.build(d)["success"]
        assert "measure success" in s["text"] and s["source"] == "request_text"


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); n += 1
    print(f"mold: {n} passed")
