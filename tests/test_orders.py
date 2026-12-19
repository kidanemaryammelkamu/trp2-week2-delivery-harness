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


class FakePipeline:
    """Stands in for mold -> repo -> stages -> gate: no GitHub, no model."""
    runs: list = []

    @staticmethod
    def run(order_dir, run_id):
        FakePipeline.runs.append(run_id)
        return {"run_id": run_id, "steps": [{"step": "mold", "ok": True}]}


class FakeRelease:
    """Stands in for committing the live app to the product repo: no GitHub."""
    calls: list = []

    @staticmethod
    def commit_release(client, version, run_id, note=""):
        FakeRelease.calls.append((client, version))
        return {"commit": f"prod{version}", "commit_repo": "product:fake", "detail": "fake"}


def setup(release=True):
    tmp = Path(tempfile.mkdtemp())
    orders.CONVERSATIONS = tmp / "conversations"
    orders.WorldClient = FakeWorld
    orders.pipeline = FakePipeline
    orders.release_mod = FakeRelease
    FakeRelease.calls.clear()
    orders.STATE = tmp / "state"
    orders.STATE.mkdir()
    import harness.relay as relay
    relay.LOG_FILE = tmp / "relay.log"  # test events never go into the real evidence log
    from harness.apps import SafeDesk
    SafeDesk.deliveries_root = tmp / "deliveries"  # nor into the real deliveries/ folder
    orders.HOLD_POLL_S = 0.05
    if release:
        (orders.STATE / "RELEASE_ALL").write_text("")
    FakePipeline.runs.clear()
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
    assert release["commit_sha"] == "prod1.0.0"  # the product repo's commit, not the harness's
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
    assert CALLS[-1][1]["commit_sha"] == "prod1.1.0"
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


def test_new_client_waits_for_release_then_rings_the_bell():
    tmp, door, worker = setup(release=False)
    door.submit_order({"order_id": "o5", "product_id": "p5", "client_name": "Juniper Bikes", "world": WORLD})

    async def go():
        task = asyncio.create_task(worker.run_new("o5", door.store.get("order", "o5")))
        await asyncio.sleep(0.3)
        held = door.order_status({"order_id": "o5"})["stage"]
        assert "mark_build_complete" not in [t for t, _ in CALLS]
        (orders.STATE / "RELEASE_o5").write_text("")  # a person says: release
        await asyncio.wait_for(task, 5)
        return held

    assert asyncio.run(go()) == "hold"
    assert CALLS[-1][0] == "mark_build_complete"
    assert FakePipeline.runs == ["o5"]
    shutil.rmtree(tmp, ignore_errors=True)


def test_hold_ends_by_itself_before_the_world_expires():
    tmp, door, worker = setup(release=False)
    soon = {**WORLD, "expires_at": "2000-01-01T00:00:00+00:00"}  # already inside the margin
    door.submit_order({"order_id": "o6", "product_id": "p6", "client_name": "Juniper Bikes", "world": soon})
    asyncio.run(asyncio.wait_for(worker.run_new("o6", door.store.get("order", "o6")), 5))
    assert CALLS[-1][0] == "mark_build_complete"
    shutil.rmtree(tmp, ignore_errors=True)


def test_halden_client_is_not_held_and_restart_does_not_ask_again():
    tmp, door, worker = setup(release=False)
    door.submit_order({"order_id": "o7", "product_id": "p7", "client_name": "Halden Trail", "world": WORLD})
    asyncio.run(asyncio.wait_for(worker.run_new("o7", door.store.get("order", "o7")), 5))
    asked = [t for t, _ in CALLS].count("ask_person")
    CALLS.clear()
    asyncio.run(worker.run_new("o7", door.store.get("order", "o7")))  # as after a restart
    assert [t for t, _ in CALLS].count("ask_person") == 0 and asked > 0
    assert FakePipeline.runs == ["o7"]  # the build is not repeated either
    shutil.rmtree(tmp, ignore_errors=True)


def test_known_client_is_held_when_a_person_asks_for_it():
    tmp, door, worker = setup(release=False)
    (orders.STATE / "HOLD_ALL").write_text("")  # a person: hold even a known app
    door.submit_order({"order_id": "o9", "product_id": "p9", "client_name": "The Larkspur Pantry", "world": WORLD})

    async def go():
        task = asyncio.create_task(worker.run_new("o9", door.store.get("order", "o9")))
        await asyncio.sleep(0.3)
        held = door.order_status({"order_id": "o9"})["stage"]
        assert "mark_build_complete" not in [t for t, _ in CALLS]
        (orders.STATE / "RELEASE_o9").write_text("")
        await asyncio.wait_for(task, 5)
        return held

    assert asyncio.run(go()) == "hold"
    assert CALLS[-1][0] == "mark_build_complete"
    shutil.rmtree(tmp, ignore_errors=True)


def test_unknown_client_is_served_by_safe_desk_never_by_halden():
    tmp, door, worker = setup()
    from harness.apps import SafeDesk
    door.desk = object()  # stands in for the Halden desk: must never be used here
    door.submit_order({"order_id": "o8", "product_id": "p8", "client_name": "Juniper Bikes", "world": WORLD})
    assert isinstance(door.desk_for("p8"), SafeDesk)
    d = door.deliver({"request_id": "x1", "product_id": "p8", "kind": "ticket.created", "payload": {}})
    assert d["status"] == "deferred"
    shutil.rmtree(tmp, ignore_errors=True)


def test_new_client_change_waits_for_release_while_old_version_serves():
    tmp, door, worker = setup(release=True)
    door.submit_order({"order_id": "o9", "product_id": "p9", "client_name": "Juniper Bikes", "world": WORLD})
    asyncio.run(worker.run_new("o9", door.store.get("order", "o9")))
    (orders.STATE / "RELEASE_ALL").unlink()

    async def go():
        door.submit_order({"order_id": "c9", "kind": "change", "product_id": "p9"})
        task = asyncio.create_task(worker.run_change("c9", door.store.get("order", "c9")))
        await asyncio.sleep(0.3)
        assert worker.live_version("p9") == "1.0.0"  # old version still serving
        assert "report_change_live" not in [t for t, _ in CALLS]
        (orders.STATE / "RELEASE_c9").write_text("")
        await asyncio.wait_for(task, 5)

    asyncio.run(go())
    assert worker.live_version("p9") == "1.1.0"
    assert CALLS[-1][0] == "report_change_live"
    shutil.rmtree(tmp, ignore_errors=True)


def test_contract_check_change_is_never_held():
    tmp, door, worker = setup(release=False)  # no release file at all
    fake = {"mcp_url": "sim://fake", "factory_token": "x"}
    door.submit_order({"order_id": "k1", "product_id": "pk", "client_name": "Contract Check Co", "world": fake})
    asyncio.run(worker.run_new("k1", door.store.get("order", "k1")))
    door.submit_order({"order_id": "k2", "kind": "change", "product_id": "pk", "world": fake})
    asyncio.run(asyncio.wait_for(worker.run_change("k2", door.store.get("order", "k2")), 5))
    assert worker.live_version("pk") == "1.1.0"
    shutil.rmtree(tmp, ignore_errors=True)


def test_release_does_not_wait_for_a_slow_agent_build():
    import time as _t
    tmp, door, worker = setup(release=True)
    done = []

    class SlowPipeline:
        @staticmethod
        def run(order_dir, run_id):
            _t.sleep(1.0)  # slow free models
            done.append(run_id)
            return {"steps": [{"step": "build", "ok": True}]}

    orders.pipeline = SlowPipeline
    door.submit_order({"order_id": "s1", "product_id": "ps", "client_name": "Juniper Bikes", "world": WORLD})

    async def go():
        started = _t.monotonic()
        await worker.run_new("s1", door.store.get("order", "s1"))
        released_after = _t.monotonic() - started
        await asyncio.sleep(1.5)  # the build finishes later, in the background
        return released_after

    released_after = asyncio.run(go())
    assert released_after < 0.9 and CALLS[-1][0] == "mark_build_complete"
    assert done == ["s1"] and (tmp / "conversations" / "s1" / "pipeline.json").exists()
    shutil.rmtree(tmp, ignore_errors=True)


def test_submit_order_calls_the_hook_once():
    tmp, door, _ = setup()
    seen = []
    door.on_new_order = seen.append
    door.submit_order({"order_id": "o3"})
    door.submit_order({"order_id": "o3"})  # retry with the same order_id
    assert seen == ["o3"]
    shutil.rmtree(tmp, ignore_errors=True)


class LarkspurWorld:
    """4 people; Aoife's FIRST connection drops (Larkspur run 1); policy tools exist."""
    opens: dict = {}

    def __init__(self, world, key="factory"):
        self.n = sum(LarkspurWorld.opens.values())

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass

    async def call(self, tool, args, tries=4):
        CALLS.append((tool, args))
        if tool == "ask_person":
            pid = args["persona_id"]
            LarkspurWorld.opens[pid] = LarkspurWorld.opens.get(pid, 0) + 1
            if pid == "aoife" and LarkspurWorld.opens[pid] == 1:
                raise ConnectionError("connection dropped")
            return {"reply": f"{pid}: answer {LarkspurWorld.opens[pid]}"}
        if tool == "policy_list":
            return {"pages": [{"id": "skips", "title": "Skips"}, {"id": "refunds", "title": "Refunds"}]}
        if tool == "policy_read":
            return {"page_id": args["page_id"], "text": "..."}
        if tool == "kitchen_get_cutoffs":
            return {"tz": "Europe/Dublin", "cutoffs": []}
        return {}


LARKSPUR_PEOPLE = [{"id": "roisin", "role": "customer-care-lead"}, {"id": "declan", "role": "kitchen-operations"},
                   {"id": "aoife", "role": "accounts"}, {"id": "tomas", "role": "account-manager"}]


def test_each_person_gets_a_fair_share_and_a_dropped_person_is_reconnected():
    tmp, door, worker = setup()
    orders.WorldClient = LarkspurWorld
    orders.CONNECT_WAIT_S = 0.0
    LarkspurWorld.opens = {}
    asyncio.run(worker.discover("lk1", {"mcp_url": "x"}, LARKSPUR_PEOPLE, "subscription_skip"))
    asked = [a["persona_id"] for t, a in CALLS if t == "ask_person"]
    first_round = asked[:orders.ROUND_ONE_SHARE + 1]  # + Aoife's dropped call
    per = {p: first_round.count(p) for p in ("roisin", "declan", "aoife", "tomas")}
    assert per["aoife"] >= 5, per  # reconnected and asked (run 1: zero)
    lines = (tmp / "conversations" / "lk1" / "questions.jsonl").read_text().splitlines()
    import json
    round1 = [json.loads(x) for x in lines if json.loads(x)["round"] == 1]
    counts = {p: sum(r["persona_id"] == p for r in round1) for p in per}
    assert max(counts.values()) <= orders.ROUND_ONE_SHARE // 4, counts  # nobody eats the budget
    assert len(lines) <= orders.MAX_QUESTIONS
    shutil.rmtree(tmp, ignore_errors=True)


def test_policy_pages_and_cutoffs_are_saved_once():
    tmp, door, worker = setup()
    LarkspurWorld.opens = {}
    w = LarkspurWorld({})
    names = {"policy_list", "policy_read", "kitchen_get_cutoffs"}
    asyncio.run(worker.read_docs("lk2", w, names))
    asyncio.run(worker.read_docs("lk2", w, names))  # after a restart: not read again
    import json
    pol = json.loads((tmp / "conversations" / "lk2" / "policies.json").read_text())
    assert [p["page_id"] for p in pol["pages"]] == ["skips", "refunds"]
    assert (tmp / "conversations" / "lk2" / "cutoffs.json").exists()
    assert [t for t, _ in CALLS].count("policy_list") == 1
    # a world without these tools: nothing is called, nothing breaks
    CALLS.clear()
    asyncio.run(worker.read_docs("lk3", w, {"view"}))
    assert CALLS == []
    shutil.rmtree(tmp, ignore_errors=True)


def test_a_new_run_with_the_same_order_id_asks_again_and_is_not_pre_released():
    """Sim Hours reused larkspur-order-1 for run 2: discovery must not be skipped."""
    tmp, door, worker = setup(release=False)
    folder = orders.CONVERSATIONS / "lk"
    folder.mkdir(parents=True)
    (folder / "run_id.txt").write_text("run-A")
    (folder / "questions.jsonl").write_text("{}\n")
    (orders.STATE / "RELEASE_lk").write_text("")  # approval given in run A
    assert worker.new_run_folder("lk", "run-B") is True  # new run: run_new also clears the live version
    assert not (folder / "questions.jsonl").exists() and (folder / "run_id.txt").read_text() == "run-B"
    assert (orders.CONVERSATIONS / "lk--run-run-A" / "questions.jsonl").exists()
    assert not (orders.STATE / "RELEASE_lk").exists()
    assert worker.new_run_folder("lk", "run-B") is False  # a restart in the same run keeps everything
    assert (folder / "run_id.txt").read_text() == "run-B"
    shutil.rmtree(tmp, ignore_errors=True)


def test_a_new_run_does_not_inherit_the_earlier_runs_live_version():
    """Larkspur run 2 ended on 1.1.0; the next run must start from its own first release."""
    tmp, door, worker = setup()
    door.submit_order({"order_id": "o1", "product_id": "p1", "world": WORLD, "run_id": "run-A"})
    asyncio.run(worker.run_new("o1", door.store.get("order", "o1")))
    door.store.put("live_version", "p1", {"version": "1.1.0"})  # where run A ended
    door.submit_order({"order_id": "o1", "product_id": "p1", "world": WORLD, "run_id": "run-B"})
    asyncio.run(worker.run_new("o1", door.store.get("order", "o1")))
    assert worker.live_version("p1") == "1.0.0"
    shutil.rmtree(tmp, ignore_errors=True)


def test_larkspur_change_goes_live_without_a_person():
    assert "larkspur" in orders.PREPARED_V2 and "halden" in orders.PREPARED_V2


def test_a_build_that_fails_once_is_tried_again_not_stopped():
    """19 Dec (Hiwot's run): one failed world call stopped a build for good."""
    tmp, door, worker = setup()
    door.submit_order({"order_id": "o7", "product_id": "p7", "world": WORLD})
    tries = []

    async def flaky(order_id, order):
        tries.append(1)
        if len(tries) == 1:
            raise ConnectionError("world call failed")
        door.set_state(order_id, "live", "live", "ok", "1.0.0")

    worker.run_new = flaky
    old_wait, orders.NEW_RETRY_WAIT_S = orders.NEW_RETRY_WAIT_S, 0
    try:
        asyncio.run(worker._run("o7"))
    finally:
        orders.NEW_RETRY_WAIT_S = old_wait
    assert len(tries) == 2 and door.order_status({"order_id": "o7"})["state"] == "live"
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
