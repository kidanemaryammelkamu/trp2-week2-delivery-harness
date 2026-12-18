"""Which app serves which client.

Restaurant picture: each client gets its own kitchen with its own recipes.
A client we have no kitchen for yet is never served from another client's
kitchen (Halden's refund rules must never move money for a different shop).
Until its own app is registered, its deliveries go to SafeDesk: answered
on time, recorded, and NO side effect (no money, no ticket change).

To add Friday's client: copy harness/client_template.py (built on the shared
plumbing in harness/appkit.py) to harness/<client>/desk.py, fill its rules
from the mold, then add one line to APPS below (a word from the client's
name -> "module:Class").
"""

from __future__ import annotations

import importlib
from typing import Any

APPS: dict[str, str] = {
    "halden": "harness.halden.desk:Desk",
    "larkspur": "harness.larkspur.desk:Desk",  # Friday client, run larkspur-order-1
    # "<word in Friday client's name>": "harness.<client>.desk:Desk",
}


def app_key(client_name: str) -> str | None:
    name = (client_name or "").lower()
    for word in APPS:
        if word in name:
            return word
    return None


def load(key: str, store: Any) -> Any:
    module, cls = APPS[key].split(":")
    return getattr(importlib.import_module(module), cls)(store)


class SafeDesk:
    """Answers every delivery on time and changes nothing in the world."""

    deliveries_root = None  # tests point this at a temp folder

    def __init__(self, store: Any = None) -> None:
        self.store = store

    def handle(self, args: dict, version: str) -> dict:
        from .appkit import DELIVERIES, save_delivery
        from .front_door import now_iso

        out = {"request_id": args.get("request_id"), "status": "deferred",
               "served_by_version": version or "1.0.0",
               "summary": "Received and recorded. This client's app is not released yet, "
                          "so no action was taken; a person will follow up."}
        save_delivery(self.deliveries_root or DELIVERIES, str(args.get("_run") or ""),
                      str(args.get("request_id")),
                      {"request_id": args.get("request_id"), "kind": args.get("kind"), "version": version,
                       "virtual_now": args.get("virtual_now"), "payload": args.get("payload"),
                       "steps": [], "app": "SafeDesk", "at": now_iso(), "answer": out, "ms": 0})
        return out

    def health(self, product_id: str, version: str) -> tuple[bool, str]:
        return True, "safe desk: takes no action"
