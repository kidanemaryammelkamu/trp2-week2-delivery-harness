"""The front door: the four Factory contract v1 tools.

describe      -> who we are (must answer within 5 s)
submit_order  -> accept an order, kindly; work happens in the background
order_status  -> where the order is now
deliver       -> handle one live request, exactly once per request_id

Phase 2 version: the tools answer correctly and never act twice.
Building the app (discovery, refund rules) is added in Phase 3.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Callable

from .store import Store

HARNESS_NAME = "kidan-delivery-harness"
HARNESS_VERSION = "0.1.0"

SECRET_WORDS = re.compile(r"token|secret|password|authorization|api_?key|^key$", re.I)


def redact(value: Any) -> Any:
    """Copy of value with every secret-looking field replaced, safe to log."""
    if isinstance(value, dict):
        return {
            k: ("<redacted>" if SECRET_WORDS.search(str(k)) else redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def scoped(run: str, key: str) -> str:
    """Memory key for one run: the same ids (orders, tickets, approvals) repeat across runs."""
    return f"{run}|{key}" if run else key


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class FrontDoor:
    def __init__(self, store: Store) -> None:
        self.store = store
        # Set by the relay: called once per new order to start the work in the background.
        self.on_new_order: Callable[[str], None] | None = None
        self.desk: Any = None  # the app behind the door (set by the relay)

    # ---- describe -------------------------------------------------------
    def describe(self, args: dict) -> dict:
        return {
            "contract_version": "1",
            "name": HARNESS_NAME,
            "version": HARNESS_VERSION,
            "harnesses": [],  # TODO Phase 4: coding harnesses the stage loop routes to
            "models": [],  # TODO Phase 3/4: models actually used
        }

    # ---- submit_order ---------------------------------------------------
    def submit_order(self, args: dict) -> dict:
        order_id = str(args.get("order_id") or "").strip()
        if not order_id:
            # The only thing we truly need. Everything else we accept as given.
            raise ToolError("invalid_arguments", "order_id is required")

        kind = args.get("kind") or "new_product"
        product_id = args.get("product_id") or order_id
        answer = {
            "accepted": True,
            "product_id": product_id,
            "message": f"Order {order_id} accepted ({kind}).",
        }
        # Order ids can repeat across runs (run 2 may reuse "halden-order-1"), so the
        # "seen before" memory is kept per run.
        run = str(args.get("run_id") or "")
        stored, is_new = self.store.put_first("order_answer", scoped(run, order_id), answer)
        if is_new:
            # Full order kept locally (state/ is git-ignored) so a crash can resume.
            self.store.put("order", order_id, {**args, "received_at": now_iso()})
            self.store.put(
                "order_state",
                order_id,
                {"state": "queued", "stage": "received", "note": "Order received."},
            )
            if self.on_new_order:
                self.on_new_order(order_id)  # answer now; the work runs in the background
        return stored

    def product_for_run(self, run: str) -> str:
        """The product of this run's first order (for webhooks that name no product)."""
        for oid, o in self.store.all("order").items():
            if str(o.get("run_id") or "") == run and (o.get("kind") or "new_product") != "change":
                return o.get("product_id") or oid
        return ""

    def order_ids(self) -> list[str]:
        return list(self.store.all("order").keys())

    # ---- order_status ---------------------------------------------------
    def order_status(self, args: dict) -> dict:
        order_id = str(args.get("order_id") or "")
        st = self.store.get("order_state", order_id)
        if st is None:
            return {"state": "failed", "note": f"Unknown order_id {order_id}."}
        out = {"state": st["state"]}
        for field in ("stage", "note", "release"):
            if st.get(field):
                out[field] = str(st[field])  # release must be a string like "1.0.0"
        return out

    def set_state(self, order_id: str, state: str, stage: str = "", note: str = "", release: str = "") -> None:
        cur = self.store.get("order_state", order_id) or {}
        cur.update({"state": state, "stage": stage, "note": note})
        if release:
            cur["release"] = release
        self.store.put("order_state", order_id, cur)

    # ---- deliver --------------------------------------------------------
    def deliver(self, args: dict) -> dict:
        request_id = str(args.get("request_id") or "").strip()
        if not request_id:
            raise ToolError("invalid_arguments", "request_id is required")

        key = scoped(str(args.get("_run") or ""), request_id)
        earlier = self.store.get("delivery", key)
        if earlier is not None:
            return earlier["answer"]  # same request_id -> the first result, no new action

        answer = self.handle_delivery(args)
        stored, _ = self.store.put_first(
            "delivery", key, {"answer": answer, "args": redact(args), "at": now_iso()}
        )
        return stored["answer"]

    def handle_delivery(self, args: dict) -> dict:
        """Pass the delivery to the product's live version (read once, at arrival)."""
        product_id = args.get("product_id") or ""
        version = (self.store.get("live_version", product_id) or {}).get("version", "0.0.0")
        if self.desk is not None:
            return self.desk.handle(args, version)
        return {
            "request_id": args["request_id"],
            "status": "deferred",
            "served_by_version": version,
            "summary": "Received and recorded; no action taken by this build.",
        }

    # ---- webhooks (world -> app) ----------------------------------------
    def webhook(self, webhook_id: str, wtype: str, body: Any, run: str = "") -> dict:
        key = scoped(run, webhook_id)
        stored, is_new = self.store.put_first(
            "webhook", key, {"type": wtype, "body": redact(body), "at": now_iso()}
        )
        if not is_new:
            return {}  # same webhook-id again: no new action
        answer: dict = {}
        if self.desk is not None and "approval" in wtype:
            data = body.get("data", body) if isinstance(body, dict) else {}
            product_id = (data or {}).get("product_id") or self.product_for_run(run)
            if not product_id and len(self.store.all("live_version")) == 1:
                product_id = next(iter(self.store.all("live_version")))
            version = (self.store.get("live_version", product_id) or {}).get("version", "")
            answer = self.desk.handle({"request_id": f"webhook-{webhook_id}", "kind": "approval.decided",
                                       "product_id": product_id, "payload": data, "_run": run}, version)
        self.store.put("webhook", key, {**stored, "answer": answer})
        return {}

    # ---- dispatch -------------------------------------------------------
    def call(self, tool: str, args: dict) -> dict:
        handler = {
            "describe": self.describe,
            "submit_order": self.submit_order,
            "order_status": self.order_status,
            "deliver": self.deliver,
        }.get(tool)
        if handler is None:
            raise ToolError("unknown_tool", f"No tool named {tool}")
        return handler(args or {})


class ToolError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
