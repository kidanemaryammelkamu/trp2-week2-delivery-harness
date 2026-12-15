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


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("pass", name)
