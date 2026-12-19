"""Relay poller: a slow or failed poll is asked again on the same line (19 Dec, run 4 lost
its only submit_order while one slow poll made the harness rebuild the whole line)."""

import asyncio

from harness import relay


def make(fail_times: int):
    calls = {"n": 0, "handled": []}

    async def fake_call(name, args, timeout=30):
        calls["n"] += 1
        if calls["n"] <= fail_times:
            raise TimeoutError("poll took too long")
        r.stop.set()  # one good poll, then stop
        return {"item": {"message_id": "m1"}}

    async def fake_handle(item):
        calls["handled"].append(item["message_id"])

    r = object.__new__(relay.RelayWorker)
    r.stop = asyncio.Event()
    r._call = fake_call
    r._handle = fake_handle
    return r, calls


async def _poll_then_let_tasks_run(r):
    await r._poll(0)
    await asyncio.sleep(0)


def test_two_failed_polls_are_asked_again_on_the_same_line():
    relay.asyncio.sleep, real_sleep = (lambda s: real_sleep(0)), relay.asyncio.sleep
    try:
        r, calls = make(fail_times=2)
        asyncio.run(_poll_then_let_tasks_run(r))
        assert calls["n"] == 3 and calls["handled"] == ["m1"]
    finally:
        relay.asyncio.sleep = real_sleep


def test_three_failed_polls_in_a_row_rebuild_the_line():
    relay.asyncio.sleep, real_sleep = (lambda s: real_sleep(0)), relay.asyncio.sleep
    try:
        r, calls = make(fail_times=3)
        try:
            asyncio.run(r._poll(0))
            raise AssertionError("should raise so run_forever reconnects")
        except TimeoutError:
            pass
        assert calls["n"] == relay.POLL_FAILS_BEFORE_RECONNECT
    finally:
        relay.asyncio.sleep = real_sleep


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
    print(f"relay: {n} passed")
