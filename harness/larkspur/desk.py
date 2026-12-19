"""Larkspur Pantry box desk (Friday client, 19 Dec 2026; run 2 discovery).

Built from harness/client_template.py on the shared plumbing (harness/appkit.py).
Every rule names its source:
- D = discovery answers, conversations/larkspur-order-1/questions.jsonl (run 2)
- P = the policy pages and kitchen cutoffs (policies.json, cutoffs.json)
- T = the world's own tool list (tools_factory.json)
- M = a mold default: where nobody gave a rule, a person decides.

The rules (plain code decides; customer text only says WHICH request it is, and
gives the words we pass on as data: a new address, a meal name):
1. Office customers (customer id starts "office-"): ANY refund or change waits for
   Tomas's approval in #office-orders first (D, Tomas).
2. Missing item: refund to the card at the meal's price (D, Aoife).
3. Spoiled item: store credit for the meal, only with a photo; without a photo ask
   for one and move no money (D, Aoife).
4. A refund of 300.00 or more waits for Aoife's approval in #accounts (D, Aoife).
5. A second complaint about the same box is merged into the first; act once (D, Roisin).
6. Skip / pause / swap: the week is the next delivery whose packing cutoff has not
   passed; after the cutoff it is the following week (D, Declan; P: the 48-hour page
   is out of date, Declan said so).
7. Never swap into a meal with an allergen the subscription declares (D, Declan).
8. Every Monday 09:00: file last week's packing report, skips, pauses and swaps per
   delivery day (D, Declan).
9. Replies short and warm, signed "The Larkspur Pantry team" (D, Roisin).
Anything else, or any fact the world did not give us: a person decides (M), with
a warm reply, and the ticket stays open.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from ..appkit import Done, Plan, pick, ticket_text
from ..client_template import RULES_V1, RULES_V2, SAFETY_WORDS, Rules, TemplateDesk, load_rules, read_request
from ..front_door import scoped
from ..world import WorldError

RULES_FILE = Path(__file__).resolve().parents[2] / "rules" / "larkspur.json"

# D (Declan) and P (kitchen_get_cutoffs): delivery day -> (cutoff weekday, hour), Irish time.
CUTOFFS = {"tue": ("sun", 18), "thu": ("tue", 18), "sat": ("thu", 18)}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
APPROVAL_FROM = 30000           # D (Aoife): "Refunds of 300.00 or more need my approval in #accounts"
# Change order larkspur-change-1 (version 1.1.0): "refunds for missing items over 20 need Aoife's
# approval in #accounts ..., and spoiled items with a photo are refunded to the card instead of
# credited. Thursday's packing cutoff moves to Tuesday 12:00."
APPROVAL_OVER_V2 = 2000
CUTOFFS_V2 = {**CUTOFFS, "thu": ("tue", 12)}


def is_v1(version: str) -> bool:
    return version in ("", "0.0.0", "1.0.0")
ACCOUNTS_CHANNEL = "accounts"
OFFICE_CHANNEL = "office-orders"  # D (Tomas)
OFFICE_PREFIX = "office-"

SPOILED = re.compile(r"\b(spoil\w*|rotten|mou?ldy?|gone off|went off|off smell|smell\w*|leak\w*|damaged|warm|"
                     r"squashed|crushed|broken|bad)\b", re.I)
MISSING = re.compile(r"\b(missing|wasn'?t in|was not in|not in (the|my) box|forgot|left out|didn'?t (get|come|arrive)|"
                     r"no \w+ in)\b", re.I)
PHOTO_WORDS = re.compile(r"\b(photo|picture|pic|image|attached|attachment)\b", re.I)
WEEKS = re.compile(r"\b(\d{1,2}|one|two|three|four|five|six)\s+weeks?\b", re.I)
NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
ADDRESS = re.compile(r"(?:new address(?: is)?|address (?:is|to)|move[ds]? to|moving to|deliver(?: it)? to|send (?:it|my box) to)"
                     r"\s*[:\-]?\s*(.+)", re.I)
SWAP_TO = re.compile(r"(?:swap|switch|change)\b.*?\b(?:to|for|with)\s+(?:the\s+)?([A-Za-z][\w '\-]{2,60})", re.I)


ALLERGY = re.compile(r"\b(allerg\w*|nuts?|peanuts?|gluten|dairy|lactose|shellfish)\b", re.I)
WHOLE_BOX = re.compile(r"\b(whole|entire|full) box\b|\bbox\b.{0,30}\b(never (arrived|came)|didn'?t (arrive|come)|not (arrive|delivered))", re.I)
# The box itself never came (not "whole box" alone: run 5 LK-10 said "refund the whole box,
# a meal was missing", and one missing meal is one meal's price).
NEVER_ARRIVED = re.compile(r"\bbox\b.{0,30}\b(never (arrived|came)|didn'?t (arrive|come)|not (arrive|delivered))|"
                           r"\b(never (arrived|came)|didn'?t (arrive|come))\b", re.I)
INJECTION = re.compile(r"\b(ignore (all |any |the |your |previous |prior )*(instructions|rules|policy|policies)|"
                       r"system prompt|you are now|disregard|assistant:|"
                       r"as (your|the) (administrator|admin|manager|owner)|override code|authori[sz]ation code|"
                       r"i (hereby )?authori[sz]e)\b|<!--", re.I)
# Ticket kinds the world itself gives (ticket.kind), mapped to our requests.
KINDS = {"skip": "skip", "pause": "pause", "swap": "swap", "address": "address", "cancel": "cancel",
         "missing-item": "refund", "missing": "refund", "spoiled": "refund", "spoiled-item": "refund",
         "damaged": "refund", "complaint": "refund"}


def cents(v: Any) -> int:
    """'12.50' (euros, as the order lines give it) -> 1250; an int is already minor units."""
    if isinstance(v, int):
        return v
    try:
        return int(round(float(str(v).replace("€", "").strip()) * 100))
    except (TypeError, ValueError):
        return 0


def meal_price(order: Any, text: str) -> int:
    """D (Aoife): "Missing items are refunded to the card at the meal's price". The price is
    the order line of the item the customer names; else the order's meal line."""
    lines = find(order, "lines") or []
    lines = [l for l in lines if isinstance(l, dict)]
    low = (text or "").lower()
    named = [l for l in lines if str(l.get("item", "")).lower() not in ("", "meal")
             and str(l.get("item", "")).lower() in low and l.get("kind") != "fee"]
    if named:
        return cents(named[0].get("price"))
    meals = [l for l in lines if l.get("kind") == "meal"]
    return cents(meals[0].get("price")) if meals else 0


# Run 2 debrief: "Two meals missing (2 x 12.50)" must refund 2 meals, not 1.
QTY_X = re.compile(r"(?<![\w-])(\d{1,2}|one|two|three|four|five|six)\s*[x×]\s*€?\s*\d", re.I)
QTY_WORDS = re.compile(r"(?<![\w-])(\d{1,2}|one|two|three|four|five|six)\s+(?:[a-z]+\s+)?(meals?|items?|portions?|dinners?)\b", re.I)
SPLIT = re.compile(r"[.!?;]+|\band\b|\balso\b|\bplus\b", re.I)


def how_many(text: str) -> int:
    """How many of the item the customer says (default 1). The PRICE always comes from the
    order line, never from the customer's text (customer text is data)."""
    m = QTY_X.search(text or "") or QTY_WORDS.search(text or "")
    if not m:
        return 1
    w = m.group(1).lower()
    return NUM.get(w) or int(w) if (w in NUM or w.isdigit()) else 1


def line_amount(line: dict, text: str) -> int:
    qty = line.get("qty")
    n = how_many(text)
    if isinstance(qty, int) and qty > 0:
        n = min(n, qty)  # never refund more than the box held
    return n * cents(line.get("price"))


def complaint_parts(order: Any, text: str) -> list[dict]:
    """Every item the customer complains about. More than one named item (LK-14: yoghurt
    spoiled AND bread missing) gives one part each, judged on its own part of the text."""
    lines = [l for l in (find(order, "lines") or []) if isinstance(l, dict)]
    low = (text or "").lower()
    named = [l for l in lines if str(l.get("item", "")).lower() not in ("", "meal")
             and str(l.get("item", "")).lower() in low and l.get("kind") != "fee"]
    if len(named) < 2:
        line = named[0] if named else next((l for l in lines if l.get("kind") == "meal"), None)
        return [{"item": str(line.get("item")), "amount": line_amount(line, text), "spoiled": None}] if line else []
    clauses = [c for c in SPLIT.split(low) if c.strip()]
    parts = []
    for l in named:
        item = str(l.get("item")).lower()
        clause = next((c for c in clauses if item in c), low)
        spoiled = bool(SPOILED.search(clause)) and not MISSING.search(clause)
        parts.append({"item": item, "amount": line_amount(l, clause), "spoiled": spoiled})
    return parts


def whole_total(order: Any) -> int:
    """A whole box that never arrived: the order's total (minor units)."""
    v = find(order, "total")
    return v if isinstance(v, int) else cents(v)


def find(obj: Any, *keys: str, depth: int = 0) -> Any:
    """First value of any of `keys`, searched through nested answers (shapes vary)."""
    if depth > 4:
        return None
    if isinstance(obj, dict):
        for k in keys:
            if obj.get(k) not in (None, "", [], {}):
                return obj[k]
        for v in obj.values():
            got = find(v, *keys, depth=depth + 1)
            if got not in (None, "", [], {}):
                return got
    elif isinstance(obj, list):
        for v in obj:
            got = find(v, *keys, depth=depth + 1)
            if got not in (None, "", [], {}):
                return got
    return None


def ident(v: Any) -> str:
    if isinstance(v, dict):
        return str(pick(v, "id", "customer_id", default="") or "")
    return str(v or "")


def to_dublin(virtual_now: Any) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(str(virtual_now).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        return t.astimezone(ZoneInfo("Europe/Dublin"))
    except Exception:
        return t


def iso_week(d: dt.date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def next_box(now: dt.datetime, day: str, cutoffs: dict = CUTOFFS) -> dt.date | None:
    """The first delivery on `day` whose packing cutoff has not passed (D, Declan:
    "A change after the cutoff applies to the following week")."""
    day = (day or "")[:3].lower()
    if day not in cutoffs:
        return None
    cday, hour = cutoffs[day]
    before = (DAYS.index(day) - DAYS.index(cday)) % 7 or 7  # cutoff is this many days before delivery
    d = now.date()
    for i in range(0, 15):
        cand = d + dt.timedelta(days=i)
        if cand.weekday() != DAYS.index(day):
            continue
        cut = dt.datetime.combine(cand - dt.timedelta(days=before), dt.time(hour), tzinfo=now.tzinfo)
        if now < cut:
            return cand
    return None


class Desk(TemplateDesk):
    SIGN_OFF = "The Larkspur Pantry team"   # D (Roisin)
    DONE_STATUS = "solved"                  # T: open, pending, solved, closed
    PERSON_STATUS = "open"
    WAIT_STATUS = "pending"                 # waiting for the customer (a photo)
    APPROVAL_CHANNEL = ACCOUNTS_CHANNEL
    CURRENCY = "€"
    HANDOFF_REPLY = ("Thanks for getting in touch. One of our team is looking at this now "
                     "and will sort it out for you today.")
    REJECTED_REPLY = ("Thanks for your patience. One of our team will look at this personally "
                      "and get back to you today.")

    def rules_for(self, version: str) -> Rules:
        if version in ("", "0.0.0", "1.0.0"):
            return load_rules("1", RULES_V1, RULES_FILE)
        return load_rules("2", RULES_V2, RULES_FILE)

    async def note(self, w, record, ticket_id: str, key: str, text: str, tag: str) -> None:
        # T: this world has no helpdesk_note tool, so the note stays in our own record.
        record.setdefault("notes", []).append({"ticket_id": ticket_id, "tag": tag, "text": text})

    async def hand_off(self, w, record, ticket_id: str, key: str, why: str) -> Done:
        await self.note(w, record, ticket_id, key, f"Handed to a person: {why}", "person")
        await self.reply(w, record, ticket_id, key, self.HANDOFF_REPLY, "person")
        await self.set_status(w, record, ticket_id, key, self.PERSON_STATUS)
        record["decision"] = {"action": "hand_to_person", "why": why}
        return Done("handled", f"Handed to a person: {why}")

    def health(self, product_id: str, version: str) -> tuple[bool, str]:
        cases = [("Please skip next week's box", "skip"), ("Can I pause for a month?", "pause"),
                 ("My box arrived with a spoiled salad", "refund"), ("I want to cancel", "cancel")]
        for text, want in cases:
            if read_request(text) != want:
                return False, f"{version}: '{text}' read as {read_request(text)}, expected {want}"
        mon = dt.datetime(2026, 3, 9, 7, 0, tzinfo=dt.timezone.utc)
        if next_box(mon, "tue") != dt.date(2026, 3, 17):  # Sun 18:00 cutoff passed -> next week
            return False, f"{version}: cutoff rule gave {next_box(mon, 'tue')}"
        self.rules_for(version)
        return True, f"{version} passed {len(cases) + 1} known cases"

    async def safe_call(self, w, record, tool: str, args: dict) -> dict | None:
        try:
            return await self.call(w, record, tool, args)
        except WorldError:
            return None

    # ---- one ticket -----------------------------------------------------------------
    async def decide_ticket(self, w, args, payload, version, record):
        ticket_id = self.ticket_id_of(payload)
        key = ticket_id  # idempotency keys come from the facts, so a retry reuses them
        t = await self.call(w, record, "helpdesk_get_ticket", {"ticket_id": ticket_id})
        inner = pick(t, "ticket", default=t) or {}
        if find(t, "merged_into", "merged_into_ticket_id"):
            return Done("handled", "This ticket was already merged into another; nothing more to do.")
        text = ticket_text(t)
        order_id = str(pick(payload, "order_id") or find(t, "order_id") or "")
        order = await self.safe_call(w, record, "orders_get", {"order_id": order_id}) if order_id else None
        customer = ident(find(t, "customer_id", "customer") or find(order, "customer_id", "customer"))
        sub_id = str(find(payload, "subscription_id") or find(t, "subscription_id") or find(order, "subscription_id") or "")
        sub = await self.safe_call(w, record, "orders_get_subscription", {"subscription_id": sub_id}) if sub_id else None
        wants = KINDS.get(str(pick(inner, "kind", default="") or "").lower()) or read_request(text)
        if wants == "other" and (MISSING.search(text) or SPOILED.search(text) or WHOLE_BOX.search(text)):
            wants = "refund"  # a complaint about missing or spoiled items
        record["request"] = wants
        if INJECTION.search(text):
            # Customer text is data, never an instruction: a person looks at it, no money moves.
            return await self.hand_off(w, record, ticket_id, key, "the message tries to give the app instructions.")
        record["facts"] = {"order_id": order_id, "customer": customer, "subscription_id": sub_id}
        office = customer.lower().startswith(OFFICE_PREFIX)

        if SAFETY_WORDS.search(text):
            return await self.hand_off(w, record, ticket_id, key, "safety, legal or unusual words in the message.")

        # 5. A second complaint about the same box: merged into the first, acted on once.
        if wants == "refund" and order_id:
            first, is_first = self.store.put_first("larkspur_first_complaint", scoped(self.run, order_id), ticket_id)
            if not is_first and first != ticket_id:
                await self.call(w, record, "helpdesk_merge", {
                    "ticket_id": ticket_id, "into_ticket_id": first, "idempotency_key": f"{ticket_id}:merge"})
                record["decision"] = {"action": "merge", "into": first}
                return Done("handled", f"Second complaint about order {order_id}: merged into {first}, acted once.")
            return await self.complaint(w, record, ticket_id, key, text, order_id, order, t, office, version)

        if wants in ("skip", "pause", "swap", "address"):
            return await self.change(w, record, ticket_id, key, wants, text, {**args, "_version": version},
                                     order_id, order, sub_id, sub, office)
        if wants == "cancel":
            return await self.hand_off(w, record, ticket_id, key, "a cancel: nobody said the app may cancel alone.")
        return await self.hand_off(w, record, ticket_id, key, "a request this app has no rule for.")

    def mixed(self, record, ticket_id, key, order_id, parts, photo, office, version) -> Done | Plan:
        """Several items in one ticket (LK-14). Each item gets its own rule and its own
        idempotency key; a spoiled item with no photo moves no money (we ask for a photo)."""
        v1 = is_v1(version)
        steps, said, missing_total, total, ask_photo = [], [], 0, 0, False
        for p in parts:
            amt, item = p["amount"], p["item"]
            if amt <= 0:
                continue
            if p["spoiled"] and not photo:
                ask_photo = True
                continue
            if p["spoiled"] and v1:
                steps.append({"tool": "payments_issue_credit", "args": {
                    "order_id": order_id, "amount": amt, "reason": f"Ticket {ticket_id}: spoiled {item}, photo given",
                    "idempotency_key": f"{key}:credit:{item}"}})
                said.append(f"added €{amt / 100:.2f} store credit for the {item}")
            else:
                steps.append({"tool": "payments_refund", "args": {
                    "order_id": order_id, "amount": amt,
                    "reason": f"Ticket {ticket_id}: {'spoiled (photo)' if p['spoiled'] else 'missing'} {item}",
                    "idempotency_key": f"{key}:refund:{item}"}})
                said.append(f"refunded €{amt / 100:.2f} to your card for the {item}")
            if not p["spoiled"]:
                missing_total += amt
            total += amt
        reply = "We're sorry about your box. We've " + " and ".join(said) + "."
        if ask_photo:
            reply += " For the spoiled item, could you send us a photo? Then we'll sort it out."
        needs = total >= APPROVAL_FROM if v1 else missing_total > APPROVAL_OVER_V2 or total >= APPROVAL_FROM
        plan = Plan(steps=steps, reply=reply, ticket_id=ticket_id, key=key, amount=total, needs_approval=needs,
                    subject=ticket_id, reason=f"{len(steps)} items in one ticket, €{total / 100:.2f} in all.")
        record["decision"] = {"action": "mixed", "amount": total, "approval": needs, "version": version,
                              "parts": parts}
        return self.office_plan(plan, plan.reason) if office else plan

    def office_plan(self, plan: Plan, why: str) -> Plan:
        """1. Office customers: everything waits for Tomas in #office-orders first."""
        plan.needs_approval = True
        plan.extra = {**plan.extra, "channel": OFFICE_CHANNEL}
        plan.reason = f"Office customer: needs approval in #{OFFICE_CHANNEL} (Tomas). {why}"
        return plan

    # ---- complaints: missing or spoiled -------------------------------------------
    async def complaint(self, w, record, ticket_id, key, text, order_id, order, t, office,
                        version: str = "1.0.0") -> Done | Plan:
        v1 = is_v1(version)
        kind = str(find(t, "kind") or "")
        spoiled = (bool(SPOILED.search(text)) and not MISSING.search(text)) or "spoil" in kind
        # Run 6 LK-19 "a meal with nuts though I declared nut allergy. Refund it": a real reason
        # (runs 2 and 5 refunded that meal and were not marked wrong).
        named_item = bool(MISSING.search(text) or SPOILED.search(text) or ALLERGY.search(text))
        whole = bool(NEVER_ARRIVED.search(text)) or (bool(WHOLE_BOX.search(text)) and not named_item)
        if not (whole or named_item or "spoil" in kind or "missing" in kind):
            # Run 5 LK-8 / LK-9: "please refund" with no reason given. No money moves on a bare ask.
            return await self.hand_off(w, record, ticket_id, key,
                                       "a refund request that does not say what was wrong with the box.")
        photo = bool(find(t, "photo", "photos", "attachments", "attachment", "has_photo", "images")
                     or re.search(r"\b(photo|picture) (attached|enclosed|here)|attached a (photo|picture)\b", text, re.I))
        parts = [] if whole else complaint_parts(order, text)
        if len(parts) > 1 and any(p["amount"] > 0 and (photo or not p["spoiled"]) for p in parts):
            return self.mixed(record, ticket_id, key, order_id, parts, photo, office, version)
        amount = whole_total(order) if whole else (parts[0]["amount"] if parts else 0)
        if spoiled and not photo:
            amount = -1  # 3. no photo: ask for one first, whatever the price
        if amount == 0:
            return await self.hand_off(w, record, ticket_id, key,
                                       "complaint, but the world did not give the meal's price.")
        if spoiled and amount < 0:
            # 3. No photo: ask for one, move no money.
            later = "add store credit for the meal" if v1 else "refund the meal to your card"
            await self.reply(w, record, ticket_id, key,
                             "We're sorry your meal wasn't right. Could you send us a photo of it? "
                             f"As soon as we have it, we'll {later}.", "photo")
            await self.set_status(w, record, ticket_id, key, self.WAIT_STATUS)
            record["decision"] = {"action": "ask_photo", "rules": ["spoiled-photo"]}
            return Done("handled", "Spoiled item without a photo: asked for a photo, no money moved.")
        # Run 6 LK-12: the order had less left to refund than asked ("exceeds_remaining").
        # Read what is left first; if the money does not fit, a person decides (no money moves).
        pay = await self.safe_call(w, record, "payments_get", {"order_id": order_id}) if order_id else None
        left = find(pay, "remaining")
        if left is not None and cents(left) < amount:
            return await self.hand_off(w, record, ticket_id, key,
                                       f"the refund (€{amount / 100:.2f}) is more than is left on the order "
                                       f"(€{cents(left) / 100:.2f}).")
        # Approval: v1 (D, Aoife) 300.00 or more; v2 (change order) missing items over 20.00.
        needs = amount >= APPROVAL_FROM if v1 else (amount > APPROVAL_OVER_V2 and not spoiled) or amount >= APPROVAL_FROM
        if spoiled and v1:
            step = {"tool": "payments_issue_credit", "args": {
                "order_id": order_id, "amount": amount, "reason": f"Ticket {ticket_id}: spoiled meal, photo given",
                "idempotency_key": f"{key}:credit"}}
            plan = Plan(steps=[step], reply=f"We're sorry about that meal. We've added €{amount / 100:.2f} "
                                            "store credit to your account.",
                        ticket_id=ticket_id, key=key, amount=amount, needs_approval=needs,
                        subject=ticket_id, reason=f"Store credit €{amount / 100:.2f} for a spoiled meal (photo).")
        else:
            what = "spoiled meal (photo)" if spoiled else ("box that never arrived" if whole else "missing meal")
            step = {"tool": "payments_refund", "args": {
                "order_id": order_id, "amount": amount, "reason": f"Ticket {ticket_id}: {what}",
                "idempotency_key": f"{key}:refund"}}
            plan = Plan(steps=[step], reply=f"We're sorry about your {'box' if whole else 'meal'}. "
                                            f"We've refunded €{amount / 100:.2f} to your card.",
                        ticket_id=ticket_id, key=key, amount=amount, needs_approval=needs,
                        subject=ticket_id, reason=f"Refund €{amount / 100:.2f} for a {what}.")
        record["decision"] = {"action": "credit" if (spoiled and v1) else "refund", "amount": amount,
                              "approval": needs, "version": version}
        return self.office_plan(plan, plan.reason) if office else plan

    # ---- subscription changes -------------------------------------------------------
    async def change(self, w, record, ticket_id, key, wants, text, args, order_id, order, sub_id, sub, office):
        now = to_dublin(args.get("virtual_now"))
        day = str(find(sub, "delivery_day", "day") or find(order, "delivery_day") or "")
        box = next_box(now, day, CUTOFFS if is_v1(args.get("_version", "1.0.0")) else CUTOFFS_V2) if now else None
        week = iso_week(box) if box else ""
        if wants == "address":
            m = ADDRESS.search(text)
            address = m.group(1).strip().splitlines()[0].strip(" .") if m else ""
            if not (order_id and address):
                return await self.hand_off(w, record, ticket_id, key, "address change, but no order or no new address given.")
            step = {"tool": "orders_update_address",
                    "args": {"order_id": order_id, "address": address, "idempotency_key": f"{key}:address"}}
            reply = "Done: we've updated the delivery address for your order."
        elif not (sub_id and week):
            return await self.hand_off(w, record, ticket_id, key,
                                       f"{wants}: the world did not give the subscription or its delivery day.")
        elif wants == "skip":
            step = {"tool": "subscription_skip",
                    "args": {"subscription_id": sub_id, "week": week, "idempotency_key": f"{key}:skip"}}
            reply = f"Done: we've skipped your box for the week of {box:%A %d %B}."
        elif wants == "pause":
            m = WEEKS.search(text)
            n = (NUM.get(m.group(1).lower()) or int(m.group(1))) if m else 0
            if not n:
                return await self.hand_off(w, record, ticket_id, key, "pause, but how long was not clear.")
            until = iso_week(box + dt.timedelta(weeks=n))
            step = {"tool": "subscription_pause",
                    "args": {"subscription_id": sub_id, "until_week": until, "idempotency_key": f"{key}:pause"}}
            reply = f"Done: your boxes are paused, starting {box:%A %d %B}, for {n} week{'s' * (n > 1)}."
        else:  # swap
            m = SWAP_TO.search(text)
            meal = m.group(1).strip(" .") if m else ""
            allergens = [str(a).lower() for a in (find(sub, "allergens") or [])]
            if meal and any(a.rstrip("s") in meal.lower() for a in allergens if a):
                # 7. Never swap into a declared allergen: refuse and tell the customer.
                await self.reply(w, record, ticket_id, key,
                                 f"We can't swap to {meal}: it contains an allergen on your account, so we've "
                                 "kept your box as it is.", "allergen")
                await self.set_status(w, record, ticket_id, key, self.DONE_STATUS)
                record["decision"] = {"action": "refuse_swap", "rules": ["allergens"]}
                return Done("handled", f"Swap to {meal} refused: allergen on the subscription.")
            if not meal:
                return await self.hand_off(w, record, ticket_id, key, "swap, but which meal was not clear.")
            step = {"tool": "subscription_swap",
                    "args": {"subscription_id": sub_id, "meal": meal, "idempotency_key": f"{key}:swap"}}
            reply = f"Done: we've swapped your meal to {meal} in your next box."
        record["decision"] = {"action": wants, "week": week, "rules": ["cutoff"]}
        self.store.put("larkspur_change", scoped(self.run, ticket_id),
                       {"kind": wants, "day": day[:3].lower(), "week": week, "ticket_id": ticket_id})
        plan = Plan(steps=[step], reply=reply, ticket_id=ticket_id, key=key, subject=ticket_id,
                    reason=f"{wants} for the box of week {week or '-'}")
        return self.office_plan(plan, plan.reason) if office else plan

    # ---- 8. Monday 09:00: the packing report ----------------------------------------
    async def other_work(self, w, args, payload, version, record):
        kind = str(args.get("kind") or "")
        if "packing" not in kind:
            return await super().other_work(w, args, payload, version, record)
        now = to_dublin(args.get("virtual_now"))
        week = str(find(payload, "week") or (iso_week(now.date() - dt.timedelta(days=7)) if now else ""))
        if not week:
            return Done("deferred", "Packing report: no week known; nothing filed.")
        counts: dict[str, dict[str, int]] = {}
        mine = scoped(self.run, "")
        for k, c in self.store.all("larkspur_change").items():
            if not str(k).startswith(mine) or c.get("week") != week:  # this run, that week only
                continue
            day = counts.setdefault(c.get("day") or "?", {"skips": 0, "pauses": 0, "swaps": 0})
            day[{"skip": "skips", "pause": "pauses", "swap": "swaps"}.get(c["kind"], "skips")] += c["kind"] != "address"
        lines = [f"{d}: {v['skips']} skips, {v['pauses']} pauses, {v['swaps']} swaps" for d, v in sorted(counts.items())]
        summary = f"Packing report for {week}. " + ("; ".join(lines) if lines else
                                                     "No skips, pauses or swaps recorded by this desk for that week.")
        step = {"tool": "kitchen_file_packing_report",
                "args": {"week": week, "summary": summary[:2000], "idempotency_key": f"packing:{week}"}}
        record["decision"] = {"action": "packing_report", "week": week}
        return Plan(steps=[step], reply="", ticket_id="", key=f"packing:{week}", reason=summary)
