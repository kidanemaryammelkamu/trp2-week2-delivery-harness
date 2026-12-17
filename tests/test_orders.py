"""Order worker tests with a fake world (no network, no Sim Hours attempt)."""

import asyncio
import shutil
import tempfile
from pathlib import Path

import harness.orders as orders
from harness.front_door import FrontDoor
from harness.store import Store

CALLS: list[tuple[str, dict]] = []


class FakeWorld:
    def __init__(self, world, key="factory"):
        assert world["factory_token"] == "secret-token"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass

    async def list_tools(self):
        return [{"name": "view"}]

    async def call(self, tool, args, tries=4):
        CALLS.append((tool, args))
        if tool == "view":
            return {"brief": "Refund desk", "people": [
                {"id": "rosa", "role": "ops", "suggested_questions": ["What is the refund window?"]},
                {"id": "sam", "role": "finance", "suggested_questions": ["Approval limit?", "Label fee?"]},
            ]}
        if tool == "ask_person":
            return {"answer": f"answer to {args['question']}"}
        return {"ok": True, "order_id": args.get("order_id")}


def setup():
    tmp = Path(tempfile.mkdtemp())
    orders.CONVERSATIONS = tmp / "conversations"
    orders.WorldClient = FakeWorld
    CALLS.clear()
    door = FrontDoor(Store(tmp / "t.db"))
    door.deploy.log_path = tmp / "deploys.jsonl"  # never the real ledger
    return tmp, door, orders.OrderWorker(door)


WORLD = {"mcp_url": "https://example.test/api/mcp/runs/r1", "factory_token": "secret-token"}


def test_new_order_goes_live_and_rings_the_bell():
    tmp, door, worker = setup()
    door.submit_order({"order_id": "o1", "product_id": "p1", "world": WORLD})
    asyncio.run(worker.run_new("o1", door.store.get("order", "o1")))
    tools = [t for t, _ in CALLS]
    assert tools[0] == "view" and tools.count("ask_person") >= 3
    asked = [a["question"] for t, a in CALLS if t == "ask_person"]
    assert "What is the refund window?" in asked and len(asked) == len(set((a, ) for a in asked))
    assert tools[-1] == "mark_build_complete"
    release = CALLS[-1][1]["release"]
    assert release["product_id"] == "p1" and release["version"] == "1.0.0"
    assert "webhook_url" not in release  # relay: no webhook_url
    assert door.order_status({"order_id": "o1"}) == {
        "state": "live", "stage": "live", "note": "Version 1.0.0 is live.", "release": "1.0.0"}
    saved = (tmp / "conversations" / "o1" / "order.json").read_text()
    assert "secret-token" not in saved  # tokens never written to evidence
    shutil.rmtree(tmp, ignore_errors=True)


def test_fake_world_address_is_never_called():
    tmp, door, worker = setup()
    door.submit_order({"order_id": "o2", "world": {"mcp_url": "sim://fake", "factory_token": "x"}})
    asyncio.run(worker.run_new("o2", door.store.get("order", "o2")))
    assert CALLS == []
    assert door.order_status({"order_id": "o2"})["state"] == "live"
    shutil.rmtree(tmp, ignore_errors=True)


def test_change_order_switches_version_and_reports():
    tmp, door, worker = setup()
    door.submit_order({"order_id": "o1", "product_id": "p1", "world": WORLD})
    asyncio.run(worker.run_new("o1", door.store.get("order", "o1")))
    door.submit_order({"order_id": "c1", "kind": "change", "product_id": "p1"})  # no world: borrows o1's
    asyncio.run(worker.run_change("c1", door.store.get("order", "c1")))
    assert worker.live_version("p1") == "1.1.0"
    assert CALLS[-1][0] == "report_change_live" and CALLS[-1][1]["order_id"] == "c1"
    d = door.deliver({"request_id": "r9", "product_id": "p1"})
    assert d["served_by_version"] == "1.1.0"
    shutil.rmtree(tmp, ignore_errors=True)


def test_change_that_fails_health_check_is_not_reported_live():
    tmp, door, worker = setup()
    door.submit_order({"order_id": "o1", "product_id": "p1", "world": WORLD})
    asyncio.run(worker.run_new("o1", door.store.get("order", "o1")))
    door.deploy.health = lambda p, v: (v == "1.0.0", "bad build" if v != "1.0.0" else "ok")
    door.submit_order({"order_id": "c1", "kind": "change", "product_id": "p1"})
    asyncio.run(worker.run_change("c1", door.store.get("order", "c1")))
    assert worker.live_version("p1") == "1.0.0"  # blue keeps serving
    assert "report_change_live" not in [t for t, _ in CALLS]
    assert door.order_status({"order_id": "c1"})["state"] == "failed"
    shutil.rmtree(tmp, ignore_errors=True)


def test_submit_order_calls_the_hook_once():
    tmp, door, _ = setup()
    seen = []
    door.on_new_order = seen.append
    door.submit_order({"order_id": "o3"})
    door.submit_order({"order_id": "o3"})  # retry with the same order_id
    assert seen == ["o3"]
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
