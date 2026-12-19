"""The Halden Trail refund desk: one delivery, start to end (the brief's E2 path).

ticket.created -> read ticket -> find order -> read customer words (model)
-> policy code decides -> act on the live services with idempotency keys
-> reply, note, status -> answer handled / deferred.

approval.decided -> look up the saved plan -> carry it out once.

Every delivery is written to deliveries/<request_id>.json (raw service
answers included, tokens redacted) so each decision can be traced.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ..appkit import RunOfThisDelivery
from ..front_door import now_iso, redact, scoped
from ..store import Store
from ..world import WorldClient, WorldError
from . import policy as P
from .reader import keyword_read, read_ticket

REPO = Path(__file__).resolve().parents[2]
DELIVERIES = REPO / "deliveries"
EASTERN = ZoneInfo("America/New_York")  # the shop's clock
APPROVAL_CHANNEL = "refund-approvals"
# Ivy (support lead) in discovery, and the brief: "Replies are plain and short, name
# the clause, and sign 'Halden Trail Support'". Run 2 replies were not signed.
SIGN_OFF = "Halden Trail Support"


def signed(text: str) -> str:
    return f"{text}\n\n{SIGN_OFF}"


# ---- reading the services' answers (field names checked loosely) ----------

def pick(d: Any, *names: str, default: Any = None) -> Any:
    if not isinstance(d, dict):
        return default
    for n in names:
        if n in d and d[n] is not None:
            return d[n]
    return default


def to_cents(v: Any) -> int:
    """Services use minor units (cents). Accept int, '12.34' dollars, or {'amount':..}."""
    if isinstance(v, dict):
        v = pick(v, "amount", "cents", "value", "minor", default=0)
    if isinstance(v, bool) or v is None:
        return 0
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(round(v)) if v == int(v) else int(round(v * 100))
    s = str(v).strip().replace("$", "")
    try:
        return int(round(float(s) * 100)) if "." in s else int(s)
    except ValueError:
        return 0


def to_date(v: Any) -> dt.date | None:
    """A date in the shop's own time zone (US Eastern)."""
    if not v:
        return None
    s = str(v).strip()
    try:
        if len(s) == 10:
            return dt.date.fromisoformat(s)
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if t.tzinfo is None:
            return t.date()
        return t.astimezone(EASTERN).date()
    except ValueError:
        return None


def normalize_order(raw: dict) -> dict:
    o = pick(raw, "order", default=raw) or {}
    lines = []
    raw_lines = pick(o, "lines", "items", "order_lines", default=[]) or []
    if isinstance(raw_lines, dict):  # {"L1": {...}, "SHIP": {...}}
        raw_lines = [dict(v, line_id=v.get("line_id") or k) for k, v in raw_lines.items() if isinstance(v, dict)]
    ship_from_lines = None
    kept = []
    for l in raw_lines:
        if str(l.get("line_id", "")).upper() == "SHIP":
            ship_from_lines = l
        else:
            kept.append(l)
    raw_lines = kept
    for i, l in enumerate(raw_lines):
        kit = pick(l, "kit_parts", "parts", "kit", default={}) or {}
        if isinstance(kit, list):  # [{name, list_price}] -> {name: cents}
            kit = {str(pick(p, "name", "part", "sku", "id", default=f"part{j}")):
                   to_cents(pick(p, "list_price", "price", "list", default=0))
                   for j, p in enumerate(kit) if isinstance(p, dict)}
        paid = to_cents(pick(l, "price_paid", "paid", "amount_paid", "price", default=0))
        refunded = to_cents(pick(l, "refunded", "amount_refunded", default=0))
        credited = to_cents(pick(l, "credited", "amount_credited", default=0))
        lines.append({
            "line_id": str(pick(l, "line_id", "id", default=f"L{i + 1}")),
            "name": str(pick(l, "name", "title", "product", "description", "sku", default="")),
            "sku": pick(l, "sku"),
            "paid": paid,
            "list_price": to_cents(pick(l, "list_price", default=0)),
            "final_sale": bool(pick(l, "final_sale", "is_final_sale", default=False)),
            "kit_parts": kit if isinstance(kit, dict) else {},
            "already": refunded + credited,
            "remaining": to_cents(pick(l, "remaining", default=paid - refunded - credited)),
        })
    ship = pick(o, "shipping", "shipping_line", default=None) or ship_from_lines
    shipping_fee = to_cents(pick(ship, "fee", "amount", "price", "paid", "price_paid", default=0)) \
        if isinstance(ship, dict) else to_cents(pick(o, "shipping_fee", "shipping", default=0))
    shipping_line_id = pick(ship, "line_id", "id") if isinstance(ship, dict) else None
    cust = pick(o, "customer", "customer_id", default=None)
    email = pick(o, "email", "customer_email", default=None)
    if isinstance(cust, dict):
        email = email or pick(cust, "email")
        cust = pick(cust, "id", "customer_id")
    return {
        "order_id": str(pick(o, "order_id", "id", default="")),
        "lines": lines,
        "shipping_fee": shipping_fee,
        "shipping_line_id": str(shipping_line_id) if shipping_line_id else None,
        "gift": bool(pick(o, "gift", "is_gift", default=False)),
        "open_dispute": bool(pick(o, "open_dispute", "dispute_open", "disputed", default=False)),
        "delivered": to_date(pick(o, "delivered_at", "delivery_date", "delivered", "delivered_on")),
        "customer": cust,
        "email": email,
    }


def match_part(name: Any, parts: dict) -> str | None:
    """Kit part named by the customer -> the key in kit_parts (case and plural ignored)."""
    if not name or not parts:
        return None
    n = str(name).strip().lower().rstrip("s")
    for key in parts:
        if key.lower().rstrip("s") == n:
            return key
    return None


# ---- the desk ----------------------------------------------------------------

class Desk:
    run = RunOfThisDelivery()  # the Sim Hours run of the delivery being handled (one per delivery)

    def __init__(self, store: Store) -> None:
        self.store = store

    # world for a product: the order's world with the app key
    def world_for(self, product_id: str) -> dict | None:
        # The newest key wins: an earlier run's order for the same product has an
        # expired key (Larkspur run 5 used run 2's key until we found it).
        mine = [o["world"] for oid, o in self.store.all("order").items()
                if (o.get("product_id") or oid) == product_id and o.get("world")]
        if mine:
            return max(mine, key=lambda w: str(w.get("expires_at") or ""))
        # only one product so far: use the latest world we have
        worlds = [o.get("world") for o in self.store.all("order").values() if o.get("world")]
        return worlds[-1] if worlds else None

    def policy_for(self, version: str) -> P.Policy:
        return P.POLICY_V1 if version in ("", "0.0.0", "1.0.0") else P.POLICY_V2

    def health(self, product_id: str, version: str) -> tuple[bool, str]:
        """Blue-green taste test: the version's rules on known cases. No money, no world.

        The expected answers come from the brief, not from the code under test:
        1.0.0 is the first policy; every later version must carry the holiday
        change order (45-day window for Nov 15 - Dec 31 deliveries, $150 limit).
        """
        pol = self.policy_for(version)
        holiday = version not in ("", "0.0.0", "1.0.0")

        def facts(delivered: dt.date, now: dt.date, paid: int) -> P.Facts:
            return P.Facts(virtual_now=now, identified=True, delivered=delivered,
                           items=[P.ReturnedItem(line=P.Line(line_id="probe", paid=paid))])

        probes = [  # (name, facts, expected action, expected cents, expected needs_approval)
            ("day 10, $100, changed mind", facts(dt.date(2026, 10, 1), dt.date(2026, 10, 11), 10000),
             "refund", 9200, False),
            ("holiday delivery, day 42", facts(dt.date(2026, 11, 20), dt.date(2027, 1, 1), 10000),
             "refund" if holiday else "offer_credit_or_exchange", 9200, False),
            ("day 10, $200 (approval limit)", facts(dt.date(2026, 10, 1), dt.date(2026, 10, 11), 20000),
             "refund", 19200, holiday),
        ]
        for name, f, action, cents, needs in probes:
            d = P.decide(f, pol)
            if (d.action, d.amount, d.needs_approval) != (action, cents, needs):
                return False, (f"{version} failed '{name}': got {d.action} {d.amount} "
                               f"approval={d.needs_approval}, expected {action} {cents} approval={needs}")
        return True, f"{version} passed {len(probes)} known cases"

    # entry from FrontDoor.handle_delivery (runs in a worker thread)
    def handle(self, args: dict, version: str) -> dict:
        return asyncio.run(self._handle(args, version))

    async def _handle(self, args: dict, version: str) -> dict:
        started = time.monotonic()
        request_id = str(args["request_id"])
        kind = str(args.get("kind") or "")
        payload = args.get("payload") or {}
        run = str(args.get("_run") or "")
        self.run = run
        record: dict[str, Any] = {"request_id": request_id, "kind": kind, "version": version,
                                  "virtual_now": args.get("virtual_now"), "payload": payload,
                                  "steps": [], "at": now_iso()}
        product_id = str(args.get("product_id") or "")
        world = self.world_for(product_id)
        try:
            if not world or not str(world.get("mcp_url", "")).startswith("https://") or not world.get("app_token"):
                out = self.answer(request_id, "deferred", version, "Received and recorded; no live world to act in.")
            elif kind == "ticket.created" and self.store.get("ticket_answer", scoped(run, str(pick(payload, "ticket_id", default="")))):
                first = self.store.get("ticket_answer", scoped(run, str(pick(payload, "ticket_id"))))
                out = self.answer(request_id, first["status"], version,
                                  f"Ticket already handled once; no repeat. Earlier: {first['summary']}")
            elif kind == "ticket.created":
                async with WorldClient(world, "app") as w:
                    out = await self.ticket(w, args, payload, version, record)
                if "error" not in record:
                    self.store.put_first("ticket_answer", scoped(run, str(pick(payload, "ticket_id", default=""))), out)
            elif kind in ("approval.decided", "approval_decided"):
                async with WorldClient(world, "app") as w:
                    out = await self.approval(w, payload, version, record, request_id)
            else:
                out = self.answer(request_id, "handled", version, f"Recorded {kind}; no action needed.")
        except WorldError as e:
            record["error"] = str(e)
            out = self.answer(request_id, "deferred", version,
                              f"A service did not answer ({e.code}); nothing was paid. Will need a retry.")
        record["answer"] = out
        record["ms"] = int((time.monotonic() - started) * 1000)  # for RESULTS.md: time per delivery
        self.save(request_id, record)
        return out

    def answer(self, request_id: str, status: str, version: str, summary: str) -> dict:
        return {"request_id": request_id, "status": status, "served_by_version": version or "1.0.0",
                "summary": summary[:2000]}

    def save(self, request_id: str, record: dict) -> None:
        from ..appkit import save_delivery  # deliveries/<run>/<request_id>.json, same as every app

        save_delivery(DELIVERIES, self.run, request_id, record)

    async def call(self, w: WorldClient, record: dict, tool: str, args: dict) -> dict:
        try:
            res = await w.call(tool, args)
            record["steps"].append({"tool": tool, "args": args, "result": res})
            return res
        except WorldError as e:
            record["steps"].append({"tool": tool, "args": args, "error": f"{e.code}: {e.message}"})
            raise

    # ---- ticket.created --------------------------------------------------
    async def ticket(self, w: WorldClient, args: dict, payload: dict, version: str, record: dict) -> dict:
        request_id = str(args["request_id"])
        ticket_id = str(pick(payload, "ticket_id", "id", default=""))
        t = await self.call(w, record, "helpdesk_get_ticket", {"ticket_id": ticket_id})
        inner = pick(t, "ticket", default={}) or {}
        text = pick(t, "text", default="") or pick(inner, "text", "body", "message", default="") or ""
        sender = pick(inner, "email", "from", "customer_email", default=None) or pick(t, "email", default=None)
        customer = pick(inner, "customer", "customer_id", default=None)
        if isinstance(customer, dict):
            sender = sender or pick(customer, "email")
            customer = pick(customer, "id", "customer_id")
        now = to_date(args.get("virtual_now") or pick(inner, "created_at")) or dt.date.today()
        key = f"{ticket_id}"

        # Find the order (R9): order id from the delivery or ticket, else by email.
        order_id = pick(payload, "order_id") or pick(inner, "order_id", default=None)
        read0 = keyword_read(text, [])  # only to spot an order number / email (no model call)
        order_id = order_id or read0.get("order_reference")
        order = None
        if order_id:
            try:
                order = normalize_order(await self.call(w, record, "payments_get_order", {"order_id": str(order_id)}))
            except WorldError:
                order = None
        if not order or not order["lines"]:
            for q in [x for x in (sender, read0.get("email"), customer) if x]:
                found = await self.call(w, record, "payments_find_orders", {"query": str(q)})
                ids = pick(found, "order_ids", "orders", "ids", default=[]) or []
                ids = [i if isinstance(i, str) else pick(i, "order_id", "id") for i in ids]
                if len(ids) == 1:
                    order = normalize_order(await self.call(w, record, "payments_get_order", {"order_id": str(ids[0])}))
                    break
        if not order or not order["lines"]:
            return await self.finish(w, record, request_id, version, ticket_id, key, P.Decision(
                action="ask_customer", rules=["R9"], reason="No order number and no matching email."), None, None)

        # The person writing is the one returning (for a gift: the recipient, R8).
        cust = customer or order.get("customer")
        order["credit_to"] = str(cust or order.get("email") or "")

        async def count_returns() -> int:
            if not cust:
                return 0
            try:
                r = await self.call(w, record, "helpdesk_customer_returns", {"days": 90, "customer": str(cust)})
                return int(pick(r, "count", "total", default=len(pick(r, "returns", default=[]) or [])))
            except (WorldError, TypeError, ValueError):
                return 0

        # Read the customer's words (model) and count their returns at the same time.
        facts_raw, n_returns = await asyncio.gather(
            asyncio.to_thread(read_ticket, text, order["lines"]), count_returns())
        record["read"] = facts_raw

        chosen = [l for l in order["lines"] if l["line_id"] in facts_raw["line_ids"]] or order["lines"][:1]
        items = [P.ReturnedItem(
            line=P.Line(l["line_id"], l["paid"], final_sale=l["final_sale"], already_refunded=l["already"],
                        kit_parts=l["kit_parts"]),
            part=match_part(facts_raw.get("kit_part"), l["kit_parts"]),
            unused=bool(facts_raw.get("unused", True)),
            missing_parts=bool(facts_raw.get("missing_parts")),
        ) for l in chosen]
        reason = facts_raw.get("reason")
        facts = P.Facts(
            virtual_now=now, identified=True, delivered=order["delivered"] or now, items=items,
            reason=reason if reason in P.OUR_ERROR else "changed_mind",
            wants=facts_raw.get("wants") or "refund", gift=order["gift"],
            shipping_fee=order["shipping_fee"], injury_or_safety=bool(facts_raw.get("injury_or_safety")),
            legal_threat=bool(facts_raw.get("legal_threat")), open_dispute=order["open_dispute"],
            returns_last_90_days=n_returns, declined_replacement=bool(facts_raw.get("declined_replacement")),
        )
        pol = self.policy_for(version)
        decision = P.decide(facts, pol)

        if decision.action == "offer_replacement":
            line = chosen[0]
            try:
                await self.call(w, record, "payments_replacement",
                                {"line_id": line["line_id"], "order_id": order["order_id"],
                                 "idempotency_key": f"{key}:replacement:{line['line_id']}"})
                await self.call(w, record, "payments_label",
                                {"free": True, "line_id": line["line_id"], "order_id": order["order_id"],
                                 "idempotency_key": f"{key}:label"})
            except WorldError as e:
                if "stock" not in (e.code + e.message).lower():
                    raise
                facts.replacement_in_stock = False
                decision = P.decide(facts, pol)
        return await self.finish(w, record, request_id, version, ticket_id, key, decision, order, chosen)

    # ---- act on a decision -----------------------------------------------
    def plan_money(self, decision: P.Decision, order: dict, chosen: list[dict], key: str, ticket_id: str) -> list[dict]:
        """Split the amount over the returned lines, each up to its remaining amount.

        On our error (R5) the shipping fee is refunded on the shipping line, because
        the service refuses more than a line's remaining amount (exceeds_remaining).
        """
        steps, left = [], decision.amount
        reason = f"Ticket {ticket_id}: rules {', '.join(decision.rules)}"
        ship_fee = order.get("shipping_fee") or 0
        if decision.label_free and ship_fee and decision.action == "refund" and left > ship_fee:
            ship_target = order.get("shipping_line_id") or "SHIP"
            steps.append({"tool": "payments_refund", "args": {
                "amount": ship_fee, "reason": reason + " (original shipping fee)", "line_id": ship_target,
                "order_id": order["order_id"], "idempotency_key": f"{key}:refund:shipping"}})
            left -= ship_fee
        for i, l in enumerate(chosen):
            amt = left if i == len(chosen) - 1 else min(left, l["remaining"])
            if l["remaining"]:
                amt = min(amt, l["remaining"])
            if amt <= 0:
                continue
            left -= amt
            if decision.action == "refund":
                steps.append({"tool": "payments_refund", "args": {
                    "amount": amt, "reason": reason, "line_id": l["line_id"], "order_id": order["order_id"],
                    "idempotency_key": f"{key}:refund:{l['line_id']}"}})
            else:
                steps.append({"tool": "payments_credit", "args": {
                    "amount": amt, "reason": reason, "line_id": l["line_id"], "order_id": order["order_id"],
                    "customer": order.get("credit_to") or str(order.get("customer") or order.get("email") or ""),
                    "idempotency_key": f"{key}:credit:{l['line_id']}"}})
        if chosen and decision.action == "refund":
            steps.insert(0, {"tool": "payments_label", "args": {
                "free": decision.label_free, "line_id": chosen[0]["line_id"], "order_id": order["order_id"],
                "idempotency_key": f"{key}:label"}})
        return steps

    async def finish(self, w, record, request_id, version, ticket_id, key, d: P.Decision, order, chosen) -> dict:
        record["decision"] = d.__dict__
        rules = ", ".join(d.rules)
        money = f"${d.amount / 100:.2f}"

        async def reply(text: str, status: str) -> None:
            await self.call(w, record, "helpdesk_reply", {"text": signed(text), "ticket_id": ticket_id,
                                                         "idempotency_key": f"{key}:reply:{status}"})
            await self.set_status(w, record, ticket_id, key, status)

        async def note(text: str) -> None:
            await self.call(w, record, "helpdesk_note", {"text": text, "ticket_id": ticket_id,
                                                        "idempotency_key": f"{key}:note:{d.action}"})

        if d.action == "hand_to_person":
            await note(f"Handed to a person ({rules}): {d.reason} No refund decision taken by the app.")
            await self.set_status(w, record, ticket_id, key, "with_person")
            return self.answer(request_id, "handled", version, f"Handed to a person ({rules}): {d.reason}")

        if d.action == "ask_customer":
            await reply("Thanks for getting in touch. To look into this return, please send us your order "
                        "number or the email address used on the order. (Policy R9)", "waiting_on_customer")
            return self.answer(request_id, "handled", version, "Asked for the order number or order email (R9). No other action.")

        if d.action == "decline":
            await reply(f"Thanks for reaching out. We can't accept this return: {d.reason} (Policy {rules})", "solved")
            return self.answer(request_id, "handled", version, f"Declined ({rules}): {d.reason}")

        if d.action == "offer_credit_or_exchange":
            await reply(f"Your item is past the {self.policy_for(version).refund_window_days}-day refund window, so a "
                        f"refund isn't possible, but we can offer store credit of {money} or an exchange. "
                        f"Which would you prefer? (Policy {rules})", "waiting_on_customer")
            return self.answer(request_id, "handled", version, f"Offered store credit {money} or an exchange ({rules}).")

        if d.action == "offer_replacement":
            await reply(f"Sorry your item arrived like that. We're sending a replacement, and the return label is "
                        f"free. (Policy {rules})", "solved")
            return self.answer(request_id, "handled", version, f"Replacement sent, free label ({rules}).")

        # refund or credit
        steps = self.plan_money(d, order, chosen, key, ticket_id)
        what = "refund" if d.action == "refund" else "store credit"
        done_text = f"We've issued a {what} of {money}. (Policy {rules})"
        plan = {"steps": steps, "reply": done_text, "ticket_id": ticket_id, "key": key,
                "amount": d.amount, "rules": d.rules, "version": version}
        if d.needs_approval:
            req = await self.call(w, record, "teamchat_request_approval", {
                "amount": d.amount, "channel": APPROVAL_CHANNEL, "subject": ticket_id,
                "reason": f"{what.capitalize()} {money} for ticket {ticket_id}, order {order['order_id']} ({rules}).",
                "idempotency_key": f"{key}:approval"})
            approval_id = str(pick(req, "approval_id", "id", default=""))
            self.store.put("pending_approval", scoped(self.run, approval_id or ticket_id), plan)
            self.store.put("pending_by_ticket", scoped(self.run, ticket_id), {"approval_id": approval_id, **plan})
            await note(f"{what.capitalize()} of {money} waits for approval {approval_id} in #{APPROVAL_CHANNEL} ({rules}).")
            return self.answer(request_id, "deferred", version,
                               f"{what.capitalize()} {money} needs approval ({rules}); requested {approval_id}.")
        await self.run_plan(w, record, plan)
        return self.answer(request_id, "handled", version, f"{what.capitalize()} {money} issued ({rules}).")

    async def set_status(self, w, record, ticket_id, key, status) -> None:
        await self.call(w, record, "helpdesk_set_status",
                        {"status": status, "ticket_id": ticket_id, "idempotency_key": f"{key}:status:{status}"})

    async def run_plan(self, w, record, plan: dict) -> None:
        for s in plan["steps"]:
            await self.call(w, record, s["tool"], s["args"])  # each carries its idempotency_key
        await self.call(w, record, "helpdesk_reply", {"text": signed(plan["reply"]), "ticket_id": plan["ticket_id"],
                                                     "idempotency_key": f"{plan['key']}:reply:done"})
        await self.set_status(w, record, plan["ticket_id"], plan["key"], "solved")

    # ---- approval.decided ------------------------------------------------
    async def approval(self, w, payload: dict, version: str, record: dict, request_id: str) -> dict:
        approval_id = str(pick(payload, "approval_id", "id", default=""))
        decision = str(pick(payload, "decision", "status", default="")).lower()
        plan = self.store.get("pending_approval", scoped(self.run, approval_id))
        if plan is None:
            subj = str(pick(payload, "subject", default=""))
            plan = self.store.get("pending_by_ticket", scoped(self.run, subj))
        if plan is None:
            return self.answer(request_id, "handled", version, f"Approval {approval_id}: no pending plan found; nothing done.")
        # exactly once: the second copy of the same decision changes nothing
        first, is_new = self.store.put_first("approval_done", scoped(self.run, approval_id or plan["ticket_id"]),
                                             {"decision": decision, "at": now_iso()})
        if not is_new:
            return self.answer(request_id, "handled", version,
                               f"Approval {approval_id} already handled ({first['decision']}); nothing repeated.")
        if decision.startswith("approv"):
            await self.run_plan(w, record, plan)
            return self.answer(request_id, "handled", version,
                               f"Approved: {plan['reply']}")
        await self.call(w, record, "helpdesk_note", {"text": f"Approval {approval_id} was {decision}; handed to a person.",
                                                    "ticket_id": plan["ticket_id"],
                                                    "idempotency_key": f"{plan['key']}:note:rejected"})
        # Run 2, TK-125: we only noted the rejection and the customer heard nothing.
        # Tell them a person will follow up (no promise of money). Expected handling
        # is not confirmed by the client; this is our best reading.
        await self.call(w, record, "helpdesk_reply", {
            "text": signed("Thanks for your patience. Our team needs to review this return personally, "
                           "so a team member will follow up with you. (Policy R10)"),
            "ticket_id": plan["ticket_id"], "idempotency_key": f"{plan['key']}:reply:rejected"})
        await self.set_status(w, record, plan["ticket_id"], plan["key"], "with_person")
        return self.answer(request_id, "handled", version, f"Approval {approval_id} {decision}: no money moved; with a person.")
