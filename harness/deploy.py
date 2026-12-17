"""Blue-green deployment: open the new kitchen beside the old one.

Each released version of a product is its own "kitchen" (blue = the one
serving now, green = the new one). A change-over goes like this:

1. Health check: green answers a few known test cases (no money, no world
   calls). If it fails, the switch is cancelled and blue keeps serving.
2. Switch: one pointer (live_version) moves to green, under a lock. Every
   delivery reads the pointer once, at arrival, under the same lock, so no
   delivery ever sees half a switch.
3. Drain: deliveries that blue already started are allowed to finish. We
   wait until blue has none in flight (up to DRAIN_S), and record the count.
4. Record: every step goes to ledger/deploys.jsonl, and every delivery
   answer carries served_by_version.

Why kitchens live in one program and not one process each: the laptop has
8 GB of RAM, and every version must share the same receipt store (exactly
once). Each version keeps its own rules (policy) and its own in-flight count.
"""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

from .front_door import now_iso
from .store import Store

REPO = Path(__file__).resolve().parent.parent
DEPLOY_LOG = REPO / "ledger" / "deploys.jsonl"

DRAIN_S = 60.0  # one deliver deadline: anything older than this has already timed out

# health(product_id, version) -> (ok, detail)
HealthCheck = Callable[[str, str], "tuple[bool, str]"]


class Deployer:
    def __init__(self, store: Store, health: HealthCheck | None = None,
                 log_path: Path | None = None) -> None:
        self.store = store
        self.health = health
        self.log_path = log_path or DEPLOY_LOG
        self._lock = threading.Lock()
        self._in_flight: dict[tuple[str, str], int] = defaultdict(int)

    # ---- reading -----------------------------------------------------------
    def live(self, product_id: str) -> str:
        return (self.store.get("live_version", product_id) or {}).get("version", "")

    def in_flight(self, product_id: str, version: str) -> int:
        with self._lock:
            return self._in_flight[(product_id, version)]

    # ---- serving -----------------------------------------------------------
    @contextmanager
    def serving(self, product_id: str) -> Iterator[str]:
        """Pick the live version once, at arrival, and count the delivery as in flight
        in that version's kitchen until it is finished (even if a switch happens meanwhile)."""
        with self._lock:
            version = self.live(product_id) or "0.0.0"
            self._in_flight[(product_id, version)] += 1
        try:
            yield version
        finally:
            with self._lock:
                self._in_flight[(product_id, version)] -= 1

    # ---- releasing -----------------------------------------------------------
    def check(self, product_id: str, version: str) -> tuple[bool, str]:
        if self.health is None:
            return True, "no health check configured"
        try:
            return self.health(product_id, version)
        except Exception as e:  # a crashing health check is a failed health check
            return False, f"health check crashed: {type(e).__name__}: {e}"

    def release_first(self, product_id: str, version: str) -> dict:
        """The very first version: nothing to switch from, but it is still health-checked."""
        return self.switch(product_id, version, drain_s=0)

    def switch(self, product_id: str, new: str, drain_s: float = DRAIN_S,
               sleep: Callable[[float], None] = time.sleep) -> dict:
        """Health-check green, switch new deliveries to it, then let blue drain.

        Returns {"switched": bool, "from", "to", "health", "left_in_blue"}.
        """
        old = self.live(product_id)
        ok, detail = self.check(product_id, new)
        self.record({"event": "health", "product_id": product_id, "version": new,
                     "ok": ok, "detail": detail})
        if not ok:
            self.record({"event": "switch_cancelled", "product_id": product_id,
                         "kept": old, "rejected": new, "reason": detail})
            return {"switched": False, "from": old, "to": new, "health": detail,
                    "left_in_blue": 0}

        with self._lock:  # same lock as serving(): the pointer moves between deliveries
            self.store.put("live_version", product_id, {"version": new, "since": now_iso(),
                                                        "previous": old})
            waiting = self._in_flight[(product_id, old)] if old else 0
        self.record({"event": "switched", "product_id": product_id, "from": old, "to": new,
                     "in_blue_at_switch": waiting})

        left = self.drain(product_id, old, drain_s, sleep) if old and old != new else 0
        if old and old != new:
            self.record({"event": "drained" if left == 0 else "drain_timeout",
                         "product_id": product_id, "version": old, "left_in_blue": left})
        return {"switched": True, "from": old, "to": new, "health": detail, "left_in_blue": left}

    def drain(self, product_id: str, version: str, drain_s: float,
              sleep: Callable[[float], None] = time.sleep) -> int:
        """Wait until the old kitchen has finished what it started. Returns how many are left."""
        deadline = time.monotonic() + drain_s
        while True:
            left = self.in_flight(product_id, version)
            if left == 0 or time.monotonic() >= deadline:
                return left
            sleep(0.2)

    def rollback(self, product_id: str, reason: str) -> dict:
        """Move back to the version before the current one (it is still known)."""
        previous = (self.store.get("live_version", product_id) or {}).get("previous", "")
        if not previous:
            return {"switched": False, "reason": "no earlier version"}
        self.record({"event": "rollback", "product_id": product_id, "to": previous, "reason": reason})
        return self.switch(product_id, previous)

    # ---- evidence ------------------------------------------------------------
    def record(self, entry: dict) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now_iso(), **entry}, ensure_ascii=False) + "\n")
