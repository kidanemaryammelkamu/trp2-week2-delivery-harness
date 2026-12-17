"""Blue-green tests: health check, switch, drain, rollback, no dropped delivery."""

import json
import shutil
import tempfile
import threading
import time
from pathlib import Path

from harness.front_door import FrontDoor
from harness.halden import policy as P
from harness.halden.desk import Desk
from harness.store import Store


class SlowDesk:
    """Stands in for the app: answers after a pause, says which version served."""

    def __init__(self, pause=0.0):
        self.pause = pause
        self.started = threading.Event()

    def handle(self, args, version):
        self.started.set()
        time.sleep(self.pause)
        return {"request_id": args["request_id"], "status": "handled", "served_by_version": version}


def setup(pause=0.0, health=None):
    tmp = Path(tempfile.mkdtemp())
    door = FrontDoor(Store(tmp / "t.db"))
    door.deploy.log_path = tmp / "deploys.jsonl"
    door.deploy.health = health
    door.desk = SlowDesk(pause)
    door.deploy.release_first("p1", "1.0.0")
    return tmp, door


def events(tmp):
    return [json.loads(line) for line in (tmp / "deploys.jsonl").read_text().splitlines()]


def deliver(door, rid):
    return door.deliver({"request_id": rid, "product_id": "p1", "kind": "ticket.created", "payload": {}})


def test_switch_moves_new_deliveries_and_records_it():
    tmp, door = setup()
    assert deliver(door, "a")["served_by_version"] == "1.0.0"
    result = door.deploy.switch("p1", "1.1.0")
    assert result["switched"] and result["from"] == "1.0.0" and result["left_in_blue"] == 0
    assert deliver(door, "b")["served_by_version"] == "1.1.0"
    assert deliver(door, "a")["served_by_version"] == "1.0.0"  # a resend keeps its first answer
    assert [e["event"] for e in events(tmp)][-3:] == ["health", "switched", "drained"]
    shutil.rmtree(tmp, ignore_errors=True)


def test_delivery_in_flight_finishes_in_old_version_and_switch_waits_for_it():
    tmp, door = setup(pause=0.6)
    answers = {}
    t = threading.Thread(target=lambda: answers.update(slow=deliver(door, "slow")))
    t.start()
    door.desk.started.wait(2)
    assert door.deploy.in_flight("p1", "1.0.0") == 1
    started = time.monotonic()
    result = door.deploy.switch("p1", "1.1.0")  # waits for blue to drain
    waited = time.monotonic() - started
    t.join()
    assert result["switched"] and result["left_in_blue"] == 0
    assert waited >= 0.3  # it really waited for the slow delivery
    assert answers["slow"]["served_by_version"] == "1.0.0"  # finished where it started
    switched = [e for e in events(tmp) if e["event"] == "switched"][-1]
    assert switched["in_blue_at_switch"] == 1
    shutil.rmtree(tmp, ignore_errors=True)


def test_failed_health_check_keeps_blue_serving():
    tmp, door = setup(health=lambda p, v: (v != "1.1.0", "1.1.0 gives wrong refunds"))
    result = door.deploy.switch("p1", "1.1.0")
    assert not result["switched"]
    assert door.deploy.live("p1") == "1.0.0"
    assert deliver(door, "x")["served_by_version"] == "1.0.0"
    assert events(tmp)[-1]["event"] == "switch_cancelled"
    shutil.rmtree(tmp, ignore_errors=True)


def test_crashing_health_check_counts_as_failed():
    def boom(p, v):
        raise ValueError("cannot load")
    tmp, door = setup()
    door.deploy.health = boom
    assert not door.deploy.switch("p1", "1.1.0")["switched"]
    assert door.deploy.live("p1") == "1.0.0"
    shutil.rmtree(tmp, ignore_errors=True)


def test_no_delivery_dropped_during_switch():
    tmp, door = setup(pause=0.05)
    answers, errors = [], []

    def send(i):
        try:
            answers.append(deliver(door, f"r{i}"))
        except Exception as e:  # any error is a dropped delivery
            errors.append(e)

    threads = [threading.Thread(target=send, args=(i,)) for i in range(30)]
    for i, t in enumerate(threads):
        t.start()
        if i == 15:
            door.deploy.switch("p1", "1.1.0")
    for t in threads:
        t.join()
    assert errors == [] and len(answers) == 30
    assert {a["served_by_version"] for a in answers} <= {"1.0.0", "1.1.0"}
    assert door.deploy.in_flight("p1", "1.0.0") == 0 and door.deploy.in_flight("p1", "1.1.0") == 0
    shutil.rmtree(tmp, ignore_errors=True)


def test_rollback_returns_to_previous_version():
    tmp, door = setup()
    door.deploy.switch("p1", "1.1.0")
    result = door.deploy.rollback("p1", "complaints")
    assert result["switched"] and door.deploy.live("p1") == "1.0.0"
    shutil.rmtree(tmp, ignore_errors=True)


def test_halden_health_check_knows_the_change_order():
    tmp = Path(tempfile.mkdtemp())
    desk = Desk(Store(tmp / "t.db"))
    assert desk.health("p1", "1.0.0")[0]
    assert desk.health("p1", "1.1.0")[0]
    # A build that forgot the holiday change order must fail the taste test.
    desk.policy_for = lambda v: P.POLICY_V1
    ok, detail = desk.health("p1", "1.1.0")
    assert not ok and "holiday" in detail
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
