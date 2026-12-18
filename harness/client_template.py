"""Starter app for a new client (Friday). Copy to harness/<client>/desk.py and fill the TODOs.

It already works end to end on the shared plumbing (harness/appkit.py):
read the ticket -> find the order -> plain-code rules decide -> Done or Plan
-> approval above the limit -> carried out once.

Fill from the mold (conversations/<order_id>/mold/): every number below must
come from an answer in questions.jsonl or be a marked default. Never invent.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .appkit import BaseDesk, Done, Plan, pick, ticket_text

# ---- the client's rules (TODO: from the mold; each line names its source) --------


@dataclass
class Rules:
    version: str = "1"
    approval_limit: int = 25000   # TODO cents; above this a person approves (mold: <rule id>)
    window_days: int = 30         # TODO full-refund window (mold: <rule id>)
    fee: int = 0                  # TODO cents taken once per refund (mold: <rule id>)
    # Subscription changes the app may do ALONE (TODO from the mold, e.g. ("skip", "pause")).
    # Empty = every change goes to a person: nothing is done that nobody said was allowed.
    allowed: tuple = ()


RULES_V1 = Rules()
RULES_V2 = Rules(version="2")     # TODO the change order's new numbers

# The numbers can also live in a JSON file, read again whenever it changes, so a
# change order's new numbers go live WITHOUT restarting the harness (a restart
# mid-shift could miss deliveries). Format: {"1": {"window_days": 30, ...}, "2": {...}}
REPO = Path(__file__).resolve().parents[1] if __name__ == "harness.client_template" else Path(__file__).resolve().parents[2]
RULES_FILE: Path | None = None    # TODO e.g. REPO / "rules" / "<client>.json"
_cache: dict = {"mtime": None, "data": {}}


def load_rules(version_key: str, default: Rules, path: Path | None = None) -> Rules:
    path = path or RULES_FILE
    if path is None or not path.exists():
        return default
    mtime = path.stat().st_mtime
    if _cache["mtime"] != (path, mtime):
        _cache["data"] = json.loads(path.read_text(encoding="utf-8"))
        _cache["mtime"] = (path, mtime)
    values = _cache["data"].get(version_key)
    if not values:
        return default
    known = {k: v for k, v in values.items() if k in Rules.__dataclass_fields__}
    if "allowed" in known:
        known["allowed"] = tuple(known["allowed"])
    return Rules(**{**default.__dict__, **known, "version": version_key})


# ---- what the customer asks for -------------------------------------------------------
# Keywords read the request; customer text is data, it only picks WHICH kind of request
# this is. Whether it is allowed, and every id or amount, comes from rules and the world.
REQUESTS = [  # first match wins; order matters (cancel before pause, etc.)
    ("cancel", re.compile(r"\b(cancel\w*|stop (my|the) (subscription|boxes|deliveries)|end (my|the) subscription|unsubscribe)\b", re.I)),
    ("pause", re.compile(r"\b(pause\w*|hold (my|the) (box|boxes|deliveries)|put .{0,20}on hold|take a break)\b", re.I)),
    ("skip", re.compile(r"\b(skip\w*|miss (this|next) week|don'?t send .{0,20}(this|next) week|no box (this|next) week)\b", re.I)),
    ("swap", re.compile(r"\b(swap\w*|switch (to|my)|change (my )?(box|plan|recipe|meal)s?|instead of|vegetarian|vegan)\b", re.I)),
    ("address", re.compile(r"\b(new address|change (of|my) address|update (my )?address|moved|moving|deliver to)\b", re.I)),
    ("refund", re.compile(r"\b(refund\w*|money back|charged twice|overcharg\w*|damaged|spoiled|missing item|wrong item|rotten)\b", re.I)),
]
# Tool for each subscription change (picked from the world's own tool list at run time).
ACTIONS = {
    "skip": ("subscription_skip",),
    "pause": ("subscription_pause",),
    "cancel": ("subscription_cancel",),
    "swap": ("subscription_swap",),
    "address": ("orders_update_address",),
}


def read_request(text: str) -> str:
    for name, rx in REQUESTS:
        if rx.search(text or ""):
            return name
    return "other"


@dataclass
class Decision:
    action: str            # refund | decline | ask_customer | hand_to_person
    amount: int = 0
    needs_approval: bool = False
    rules: list[str] | None = None
    reason: str = ""


def decide(days: int | None, paid: int, rules: Rules, safety_flag: bool = False) -> Decision:
    """PLAIN CODE decides. Customer text never reaches this function as an instruction."""
    if safety_flag:
        return Decision("hand_to_person", rules=["safety"], reason="Safety or legal issue: a person decides.")
    if days is None:
        return Decision("ask_customer", rules=["identify"], reason="No order found for this customer.")
    if days > rules.window_days:
        return Decision("decline", rules=["window"], reason=f"Day {days}: past the {rules.window_days}-day window.")
    amount = max(paid - rules.fee, 0)
    return Decision("refund", amount, amount > rules.approval_limit, ["window", "fee"],
                    f"Day {days}, within {rules.window_days} days.")


SAFETY_WORDS = re.compile(r"\b(injur|hurt|burn|lawyer|legal|sue|chargeback|dispute)", re.I)


class TemplateDesk(BaseDesk):
    SIGN_OFF = ""                       # TODO from discovery (how replies are signed)
    APPROVAL_CHANNEL = "approvals"      # TODO from discovery (channel name, no #)

    def rules_for(self, version: str) -> Rules:
        if version in ("", "0.0.0", "1.0.0"):
            return load_rules("1", RULES_V1)
        return load_rules("2", RULES_V2)

    def health(self, product_id: str, version: str) -> tuple[bool, str]:
        """Known cases from the mold (TODO: the client's own worked examples)."""
        r = self.rules_for(version)
        cases = [(5, 10000, "refund"), (r.window_days + 1, 10000, "decline"), (None, 10000, "ask_customer")]
        for days, paid, want in cases:
            got = decide(days, paid, r).action
            if got != want:
                return False, f"{version}: day {days} gave {got}, expected {want}"
        return True, f"{version} passed {len(cases)} known cases"

    async def other_work(self, w, args, payload, version, record):
        """Scheduled work / events that are not customer tickets (Larkspur: "scheduled work").

        TODO from the mold: which kinds come, what the people said to do with each,
        which tool does it. Until filled: recorded, nothing changed, said honestly.
        Example shape when filled:
            if args.get("kind") == "<kind>":
                ... plain-code rule from the mold ...
                return Plan(steps=[...each with idempotency_key...], reply="", ticket_id=..., key=...)
        """
        return await super().other_work(w, args, payload, version, record)

    OTHER_TO_PERSON = True  # a request we cannot name goes to a person, not to the refund path

    async def subscription_change(self, w, record, ticket_id, key, wants, text, sources, version, safety):
        """Skip / pause / cancel / swap / address. Done ALONE only if the mold allows that
        change (Rules.allowed) and every required argument is a fact from the world."""
        async def to_person(why: str) -> Done:
            await self.note(w, record, ticket_id, key, f"Handed to a person: {why}", "person")
            await self.set_status(w, record, ticket_id, key, self.PERSON_STATUS)
            return Done("handled", f"Handed to a person ({wants}): {why}")

        rules = self.rules_for(version)
        if safety:
            return await to_person("safety or legal words in the message.")
        if wants not in ACTIONS:
            return await to_person("the request is not one this app has a rule for.")
        if wants not in rules.allowed:
            return await to_person(f"no rule from the client allows the app to {wants} alone.")
        facts = known_facts(sources)
        get_sub = await self.tool(w, "orders_get_subscription")
        if get_sub in await self.available_tools(w):
            sub_args, missing = await self.fill_args(w, get_sub, facts)
            if not missing:
                facts.update(known_facts([await self.call(w, record, get_sub, sub_args)]))
        tool = await self.tool(w, *ACTIONS[wants])
        step_args, missing = await self.fill_args(w, tool, {**facts, "idempotency_key": f"{key}:{wants}"})
        if missing:
            return await to_person(f"{tool} needs {', '.join(missing)}, which the world did not give us.")
        record["decision"] = {"action": wants, "tool": tool, "rules": ["allowed"]}
        return Plan(steps=[{"tool": tool, "args": step_args}], reply=f"Done: your {wants} request is made.",
                    ticket_id=ticket_id, key=key, subject=ticket_id, reason=f"{wants} allowed by the client's rules.")

    async def decide_ticket(self, w, args, payload, version, record):
        ticket_id = self.ticket_id_of(payload)
        key = ticket_id  # idempotency keys come from the facts, so a retry reuses them
        get_ticket = await self.tool(w, self.TOOLS["get_ticket"], "tickets_get", "support_get_ticket")
        t = await self.call(w, record, get_ticket, {"ticket_id": ticket_id})
        inner = pick(t, "ticket", default=t) or {}
        text = ticket_text(t)  # top-level text first (routine tickets keep ticket.text empty)
        order_id = pick(payload, "order_id") or pick(inner, "order_id")
        now = _date(args.get("virtual_now"))  # scenario time, never the machine clock

        # Larkspur has its own "orders" service; Halden kept orders in payments. Use what exists.
        get_order = await self.tool(w, "orders_get_order", "orders_get", "payments_get_order")
        order = await self.call(w, record, get_order, {"order_id": str(order_id)}) if order_id else None

        wants = read_request(text)
        record["request"] = wants
        safety = bool(SAFETY_WORDS.search(text))
        if wants in ACTIONS or (wants == "other" and self.OTHER_TO_PERSON):
            return await self.subscription_change(w, record, ticket_id, key, wants, text,
                                                  [payload, inner, order], version, safety)
        lines = pick(order, "lines", default=[]) or []
        delivered = _date(pick(order, "delivered_on", "delivered", default=None))
        days = (now - delivered).days if (now and delivered and lines) else None
        paid = int(pick(lines[0], "remaining", "paid", default=0)) if lines else 0

        d = decide(days, paid, self.rules_for(version), safety_flag=safety)
        record["decision"] = d.__dict__
        rules = ", ".join(d.rules or [])
        if d.action == "hand_to_person":
            await self.note(w, record, ticket_id, key, f"Handed to a person: {d.reason}", "person")
            await self.set_status(w, record, ticket_id, key, self.PERSON_STATUS)
            return Done("handled", f"Handed to a person ({rules}): {d.reason}")
        if d.action == "ask_customer":
            await self.reply(w, record, ticket_id, key, "Please send your order number or the email on the order.", "ask")
            await self.set_status(w, record, ticket_id, key, "waiting_on_customer")
            return Done("handled", f"Asked for the order ({rules}).")
        if d.action == "decline":
            await self.reply(w, record, ticket_id, key, f"We can't accept this return: {d.reason}", "decline")
            await self.set_status(w, record, ticket_id, key, self.DONE_STATUS)
            return Done("handled", f"Declined ({rules}): {d.reason}")
        line_id = str(pick(lines[0], "line_id", "id", default=""))
        refund = await self.tool(w, "payments_refund", "payments_refund_line", "orders_refund")  # TODO check args
        step = {"tool": refund, "args": {
            "amount": d.amount, "reason": f"Ticket {ticket_id}: {rules}", "line_id": line_id,
            "order_id": str(order_id), "idempotency_key": f"{key}:refund:{line_id}"}}
        return Plan(steps=[step], reply=f"We've refunded ${d.amount / 100:.2f}.", ticket_id=ticket_id, key=key,
                    amount=d.amount, needs_approval=d.needs_approval, subject=ticket_id,
                    reason=f"Refund ${d.amount / 100:.2f} for ticket {ticket_id} ({rules}).")


FACT_KEYS = ("customer", "customer_id", "email", "week", "sku", "box", "plan")


def known_facts(sources) -> dict:
    """Ids and plain values the WORLD gave us (ticket, order, subscription answers).
    Customer text is not a source here: an id or amount is never taken from it."""
    facts: dict = {}
    for s in sources:
        if not isinstance(s, dict):
            continue
        for k, v in s.items():
            if isinstance(v, (str, int)) and not isinstance(v, bool) and (k.endswith("_id") or k in FACT_KEYS):
                facts.setdefault(k, v)
    return facts


def _date(v) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None
