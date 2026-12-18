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
import hashlib
import json
import re
import time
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


CLAIM_WAIT_S = 45.0    # a copy waits this long for the first answer (deliver deadline is 60 s)
CLAIM_STALE_S = 120.0  # a claim with no answer after this long means the first worker died
# A delivery the world could not serve (outage) waits on the "retry" list and is tried
# again every RETRY_EVERY_S, at most RETRY_MAX_TRIES times (about an hour).
RETRY_EVERY_S = 60.0
RETRY_MAX_TRIES = 60


def fingerprint(args: dict) -> str:
    """What the request is about. Timestamps such as virtual_now are left out on purpose:
    a resend may carry a new time but is still the same request."""
    core = {"kind": args.get("kind"), "product_id": args.get("product_id"), "payload": args.get("payload")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()[:16]


def registered_models() -> list[str]:
    """Every model the stages may route to (harness/stages.py ROUTES), plus the app's reader model."""
    from .stages import OPENROUTER_BACKUPS, ROUTES

    seen: list[str] = []
    for models in [r["models"] for r in ROUTES.values()] + list(OPENROUTER_BACKUPS.values()):
        for m in models:
            if m not in seen:
                seen.append(m)
    return seen


def registered_harnesses() -> list[str]:
    # The stages call the model APIs directly; no separate coding-harness CLI (CLAIMS.md, known gaps).
    # openrouter-api is the backup door, used only when every Gemini model of a stage failed.
    return ["gemini-api", "openrouter-api", "plain-python"]


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class FrontDoor:
    def __init__(self, store: Store) -> None:
        self.store = store
        # Set by the relay: called once per new order to start the work in the background.
        self.on_new_order: Callable[[str], None] | None = None
        self.desk: Any = None  # the app behind the door (set by the relay)
        from .deploy import Deployer  # here, not at the top: deploy.py imports this file

        self.deploy = Deployer(store)  # blue-green: which version serves, and what is in flight
        self.apps: dict[str, Any] = {}  # product_id -> that client's app (see desk_for)

    # ---- describe -------------------------------------------------------
    def describe(self, args: dict) -> dict:
        return {
            "contract_version": "1",
            "name": HARNESS_NAME,
            "version": HARNESS_VERSION,
            "harnesses": registered_harnesses(),
            "models": registered_models(),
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
        fp = fingerprint(args)

        # 1) Reserve the receipt number BEFORE doing any work, so two copies
        #    arriving at the same moment cannot both act.
        claim, mine = self.store.put_first("delivery_claim", key, {"fp": fp, "at": time.time()})
        if not mine:
            if claim.get("fp") != fp:
                # The contract says deliver is idempotent on request_id: the first result
                # wins. We do not error (that could fail Sim Hours' contract check);
                # we record the mismatch so a person can look at it.
                self.store.put_first("delivery_conflict", f"{key}|{fp}",
                                     {"request_id": request_id, "first_fp": claim.get("fp"),
                                      "this_fp": fp, "args": redact(args), "at": now_iso()})
            earlier = self.store.get("delivery", key) if claim.get("failed") else self.wait_for_result(key)
            if earlier is not None:
                return earlier["answer"]  # same request_id -> the first result, no new action
            if not claim.get("failed") and time.time() - float(claim.get("at", 0)) < CLAIM_STALE_S:
                return {"request_id": request_id, "status": "deferred",
                        "summary": "Already being handled; the first result will be kept."}
            # The first worker died mid-way (restart): take over. Safe, because every
            # money call carries an idempotency key built from the facts.
            self.store.put("delivery_claim", key, {"fp": fp, "at": time.time(), "takeover": True})

        try:
            answer = self.handle_delivery(args)
        except Exception:
            # Free the receipt so Sim Hours' retry can try again at once.
            self.store.put("delivery_claim", key, {"fp": fp, "at": 0, "failed": True})
            raise
        stored, _ = self.store.put_first(
            "delivery", key, {"answer": answer, "args": redact(args), "at": now_iso()}
        )
        return stored["answer"]

    def wait_for_result(self, key: str, wait_s: float | None = None) -> dict | None:
        """A copy of a request already in progress waits for the first worker's answer."""
        deadline = time.monotonic() + (CLAIM_WAIT_S if wait_s is None else wait_s)
        while True:
            earlier = self.store.get("delivery", key)
            if earlier is not None or time.monotonic() >= deadline:
                return earlier
            time.sleep(0.5)

    def handle_delivery(self, args: dict) -> dict:
        """Pass the delivery to the product's live version, picked once at arrival.

        If a switch happens while this delivery is being handled, it still finishes
        in the version it started in (the old kitchen drains)."""
        product_id = args.get("product_id") or ""
        with self.deploy.serving(product_id) as version:
            return self._serve(args, version)

    def client_of(self, product_id: str) -> str | None:
        """The client name on the product's first order, or None if no order names it."""
        for oid, o in self.store.all("order").items():
            if (o.get("product_id") or oid) == product_id and (o.get("kind") or "new_product") != "change":
                return o.get("client_name") or ""
        return None

    def desk_for(self, product_id: str) -> Any:
        """Each client's own app. A client with no app of its own gets SafeDesk,
        never another client's rules (see harness/apps.py)."""
        from .apps import SafeDesk, app_key, load

        if product_id in self.apps:
            return self.apps[product_id]
        client = self.client_of(product_id)
        if not client:  # no named client (tests, contract check): the default app
            return self.desk
        key = app_key(client)
        if key is None:
            return SafeDesk(self.store)
        desk = self.desk if key == "halden" and self.desk is not None else load(key, self.store)
        self.apps[product_id] = desk
        return desk

    def health(self, product_id: str, version: str) -> tuple[bool, str]:
        """Blue-green taste test, done by the product's own app."""
        desk = self.desk_for(product_id)
        if desk is None or not hasattr(desk, "health"):
            return True, "app has no health check"
        return desk.health(product_id, version)

    def _serve(self, args: dict, version: str) -> dict:
        desk = self.desk_for(args.get("product_id") or "")
        if desk is not None:
            return desk.handle(args, version)
        return {
            "request_id": args["request_id"],
            "status": "deferred",
            "served_by_version": version,
            "summary": "Received and recorded; no action taken by this build.",
        }

    # ---- retries after an outage ---------------------------------------
    def retry_deferred(self, now: float | None = None) -> list[str]:
        """Try again every delivery the world could not serve (called every RETRY_EVERY_S).

        Safe to repeat: a ticket is marked handled only after it succeeded, and every
        world write carries its idempotency_key, so nothing is done twice. Each retry
        uses the version the delivery first arrived in (same rules as at arrival).
        When a retry succeeds, the saved answer is replaced, so a resend of the same
        request_id gets the real result. Returns the keys that are now done."""
        now = time.time() if now is None else now
        done = []
        for key, item in self.store.all("retry").items():
            if item.get("state") != "waiting" or now < float(item.get("next_at", 0)):
                continue
            if int(item.get("tries", 0)) >= RETRY_MAX_TRIES:
                self.store.put("retry", key, {**item, "state": "gave_up"})
                continue
            args = {**item["args"], "_retry": True}
            desk = self.desk_for(args.get("product_id") or "")
            if desk is None:
                continue
            answer = desk.handle(args, item.get("version", ""))
            if (self.store.get("retry", key) or {}).get("state") == "done":
                saved = self.store.get("delivery", key)
                if saved is not None:
                    self.store.put("delivery", key, {**saved, "answer": answer, "retried_at": now_iso()})
                done.append(key)
        return done

    # ---- webhooks (world -> app) ----------------------------------------
    def webhook(self, webhook_id: str, wtype: str, body: Any, run: str = "") -> dict:
        key = scoped(run, webhook_id)
        stored, is_new = self.store.put_first(
            "webhook", key, {"type": wtype, "body": redact(body), "at": now_iso()}
        )
        if not is_new:
            return {}  # same webhook-id again: no new action
        answer: dict = {}
        if "approval" in wtype:
            data = body.get("data", body) if isinstance(body, dict) else {}
            product_id = (data or {}).get("product_id") or self.product_for_run(run)
            if not product_id and len(self.store.all("live_version")) == 1:
                product_id = next(iter(self.store.all("live_version")))
            version = (self.store.get("live_version", product_id) or {}).get("version", "")
            desk = self.desk_for(product_id)
            if desk is None:
                self.store.put("webhook", key, {**stored, "answer": {}})
                return {}
            answer = desk.handle({"request_id": f"webhook-{webhook_id}", "kind": "approval.decided",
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
