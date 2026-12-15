"""Replay real Halden run-1 service answers (saved in deliveries/) through the desk.

The fake world returns exactly what the real world returned for the reads, so
these tests check the desk against the real data shapes (dict lines, kit
parts as a list, the ticket's own customer). Keyword reader only: no model.
"""

import json
import shutil
import tempfile
from pathlib import Path

import harness.halden.desk as desk_mod
import harness.halden.reader as reader
from harness.front_door import FrontDoor
from harness.store import Store

reader.model.ask_json = lambda *a, **k: None
REPO = Path(__file__).resolve().parent.parent
CALLS = []


def recorded(name):
    r = json.loads((REPO / "deliveries" / "halden-run1" / f"{name}.json").read_text(encoding="utf-8"))
    return {s["tool"]: s["result"] for s in r["steps"] if "result" in s}, r


class ReplayWorld:
    reads: dict = {}

    def __init__(self, world, key="factory"):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass

    async def call(self, tool, args):
        CALLS.append((tool, args))
        if tool in self.reads:
            return self.reads[tool]
        if tool == "helpdesk_customer_returns":
            return {"count": 0}
        return {"ok": True}


def run(name, version="1.1.0"):
    reads, rec = recorded(name)
    ReplayWorld.reads = reads
    tmp = Path(tempfile.mkdtemp())
    desk_mod.DELIVERIES = tmp
    desk_mod.WorldClient = ReplayWorld
    CALLS.clear()
    door = FrontDoor(Store(tmp / "t.db"))
    door.desk = desk_mod.Desk(door.store)
    door.submit_order({"order_id": "o1", "product_id": "p1",
                       "world": {"mcp_url": "https://x.test/r", "factory_token": "f", "app_token": "a"}})
    door.store.put("live_version", "p1", {"version": version})
    out = door.deliver({"request_id": "r-" + name, "product_id": "p1", "kind": "ticket.created",
                        "virtual_now": rec["virtual_now"], "payload": rec["payload"]})
    shutil.rmtree(tmp, ignore_errors=True)
    return out


def test_TK109_kit_pan_is_43_43_not_missing_parts():
    run("again-TK-109")
    refunds = [a for t, a in CALLS if t == "payments_refund"]
    # the real world already refunded 35.71 on this line in run 1, so R6 caps at the
    # remaining; on a fresh order the policy amount is 4343 (checked in policy tests).
    assert refunds and refunds[0]["amount"] in (4343, 4343 - 3571)
    assert all("R7" not in a["reason"] for a in refunds)


def test_TK126_gift_credit_goes_to_recipient():
    run("TK-126")
    credits = [a for t, a in CALLS if t == "payments_credit"]
    assert credits and credits[0]["customer"] == "cust-126"   # the person who wrote, not the buyer
    assert credits[0]["amount"] == 11200


def test_TK129_legal_threat_goes_to_person():
    run("TK-129")
    assert ("helpdesk_set_status" in [t for t, _ in CALLS])
    assert [a["status"] for t, a in CALLS if t == "helpdesk_set_status"] == ["with_person"]
    assert not any(t in ("payments_refund", "payments_credit") for t, _ in CALLS)


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); n += 1
            print("pass", name)
    print(f"{n} passed")
