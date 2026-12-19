"""World calls keep retrying a busy (503) service within a time budget.

Run 2 lost TK-122: the help desk said 503 for longer than our old 1+2+4 s of retries.
No network: a fake session answers, and a fake clock makes sleeps instant.
"""

import asyncio
from types import SimpleNamespace

from harness import world as world_mod
from harness.world import WorldClient, WorldError

BUSY = {"ok": False, "data": None,
        "error": {"code": "service_unavailable", "message": "helpdesk is busy"}}
GOOD = {"ok": True, "data": {"status": "ok", "replayed": False,
                             "response": {"ticket": {"id": "TK-122"}}}}
NOT_FOUND = {"ok": False, "data": None, "error": {"code": "not_found", "message": "no such ticket"}}

CLOCK = {"now": 0.0}


async def fake_sleep(s):
    CLOCK["now"] += s


world_mod.asyncio.sleep = fake_sleep  # only this test process
world_mod._jitter = lambda w: w  # fixed waits so the counts below are exact
world_mod.time.monotonic = lambda: CLOCK["now"]


class FakeSession:
    def __init__(self, busy_times, after=GOOD, busy=BUSY):
        self.busy_times = busy_times
        self.after = after
        self.busy = busy
        self.calls = 0

    async def call_tool(self, tool, args, read_timeout_seconds=None):
        self.calls += 1
        body = self.busy if self.calls <= self.busy_times else self.after
        return SimpleNamespace(structured_content=body, is_error=False)


def make_client(busy_times, after=GOOD, busy=BUSY):
    CLOCK["now"] = 0.0
    c = WorldClient({"mcp_url": "https://x", "factory_token": "t"})
    c.session = FakeSession(busy_times, after, busy)
    return c


def test_busy_for_six_tries_then_answers():
    # Old code gave up after 4 tries. Now waits 1+2+4+4+4+4 = 19 s and gets the answer.
    c = make_client(busy_times=6)
    data = asyncio.run(c.call("helpdesk_get_ticket", {"ticket_id": "TK-122"}))
    assert data["ticket"]["id"] == "TK-122"
    assert c.session.calls == 7


def test_gives_up_after_budget():
    c = make_client(busy_times=100)
    try:
        asyncio.run(c.call("helpdesk_get_ticket", {"ticket_id": "TK-122"}))
        raise AssertionError("should have given up")
    except WorldError as e:
        assert e.code == "service_unavailable"
    # waits 1+2+4+4+4+4+4 = 23 s; then less than 4 s of the 25 s is left: stop
    assert c.session.calls == 8, c.session.calls


def test_not_busy_errors_are_not_retried():
    c = make_client(busy_times=0, after=NOT_FOUND)
    try:
        asyncio.run(c.call("helpdesk_get_ticket", {"ticket_id": "TK-999"}))
        raise AssertionError("should fail")
    except WorldError as e:
        assert e.code == "not_found"
    assert c.session.calls == 1


def test_empty_and_internal_errors_are_retried():
    # 19 Dec: under load Sim Hours answered {"code": 0, "message": ""} and "Internal server error";
    # the program team said these are overload, to be retried, not "not found".
    for busy in ({"ok": False, "data": None, "error": {"code": 0, "message": ""}},
                 {"ok": False, "data": None, "error": {"code": "", "message": "Internal server error"}},
                 {"ok": False, "data": None, "error": {"code": "internal", "message": "the relay failed; try again"}}):
        c = make_client(busy_times=2, busy=busy)
        data = asyncio.run(c.call("helpdesk_get_ticket", {"ticket_id": "TK-122"}))
        assert data["ticket"]["id"] == "TK-122" and c.session.calls == 3, busy


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn(); n += 1
            print("pass", name)
    print(f"{n} passed")
