"""Local tests for the front door: correct shapes, and exactly once.

Run: .venv/Scripts/python -m pytest -q tests   (or: python tests/test_front_door.py)
"""

import tempfile
from pathlib import Path

from harness.front_door import FrontDoor, ToolError, redact
from harness.store import Store


def make_door() -> FrontDoor:
    tmp = Path(tempfile.mkdtemp()) / "test.db"
    return FrontDoor(Store(tmp))


def test_describe_has_contract_version_1():
    out = make_door().describe({})
    assert out["contract_version"] == "1"
    assert out["name"] and out["version"]


def test_submit_order_is_idempotent_on_order_id():
    door = make_door()
    a = door.submit_order({"order_id": "o1", "kind": "new_product", "world": {"factory_token": "x"}})
    b = door.submit_order({"order_id": "o1", "kind": "new_product", "client_name": "changed"})
    assert a == b and a["accepted"] is True
    assert door.order_status({"order_id": "o1"})["state"] == "queued"


def test_submit_order_accepts_odd_world_fields():
    # Lesson from Ibsa: never reject an order because world details look unusual.
    out = make_door().submit_order({"order_id": "o2", "world": {"mcp_url": "synthetic://x"}})
    assert out["accepted"] is True


def test_deliver_same_request_id_returns_first_result():
    door = make_door()
    calls = []
    original = door.handle_delivery

    def counting(args):
        calls.append(args["request_id"])
        return original(args)

    door.handle_delivery = counting
    a = door.deliver({"request_id": "r1", "product_id": "p", "kind": "ticket.created", "payload": {}})
    b = door.deliver({"request_id": "r1", "product_id": "p", "kind": "ticket.created", "payload": {"x": 1}})
    assert a == b
    assert calls == ["r1"]  # acted only once


def test_order_status_release_is_a_string():
    door = make_door()
    door.submit_order({"order_id": "o3"})
    door.set_state("o3", "live", release="1.0.0")
    assert door.order_status({"order_id": "o3"})["release"] == "1.0.0"


def test_unknown_tool_is_an_error():
    try:
        make_door().call("nope", {})
    except ToolError as e:
        assert e.code == "unknown_tool"
    else:
        raise AssertionError("expected ToolError")


def test_redact_hides_tokens():
    out = redact({"world": {"factory_token": "abc", "mcp_url": "https://x"}})
    assert out["world"]["factory_token"] == "<redacted>"
    assert out["world"]["mcp_url"] == "https://x"


def test_two_copies_at_the_same_moment_act_once():
    import threading
    import time as _t
    door = make_door()
    work = []

    def slow(args):
        work.append(args["request_id"])
        _t.sleep(0.6)  # the first copy is still working when the second arrives
        return {"request_id": args["request_id"], "status": "done"}
    door.handle_delivery = slow
    req = {"request_id": "r9", "kind": "ticket.created", "payload": {"ticket_id": "T9"}}
    out = []
    ts = [threading.Thread(target=lambda: out.append(door.deliver(dict(req)))) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert work == ["r9"], work  # only ONE copy did the work
    assert out[0] == out[1] == {"request_id": "r9", "status": "done"}


def test_same_request_id_with_different_arguments_keeps_first_result_and_is_recorded():
    door = make_door()
    door.handle_delivery = lambda a: {"status": "done", "ticket": a["payload"]["ticket_id"]}
    a = door.deliver({"request_id": "r1", "kind": "ticket.created", "payload": {"ticket_id": "T1"}})
    b = door.deliver({"request_id": "r1", "kind": "ticket.created", "payload": {"ticket_id": "T2"}})
    assert a == b == {"status": "done", "ticket": "T1"}  # contract: idempotent on request_id
    assert len(door.store.all("delivery_conflict")) == 1


def test_resend_with_a_new_time_is_still_the_same_request():
    door = make_door()
    door.handle_delivery = lambda a: {"status": "done", "n": 1}
    a = door.deliver({"request_id": "r2", "kind": "k", "payload": {"x": 1}, "virtual_now": "T1"})
    b = door.deliver({"request_id": "r2", "kind": "k", "payload": {"x": 1}, "virtual_now": "T2"})
    assert a == b


def test_a_crashed_first_try_lets_the_retry_work_at_once():
    door = make_door()
    state = {"n": 0}

    def flaky(args):
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("boom")
        return {"status": "done"}
    door.handle_delivery = flaky
    req = {"request_id": "r3", "kind": "k", "payload": {}}
    try:
        door.deliver(dict(req))
    except RuntimeError:
        pass
    assert door.deliver(dict(req)) == {"status": "done"} and state["n"] == 2


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("pass", name)
