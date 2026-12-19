"""Discovery: which questions to ask which person, before the app is released.

Restaurant picture: before cooking, the waiter asks the kitchen staff about
allergies, portions and what to do when an ingredient runs out.

Lessons from Halden run 1 (debrief): questions only count when asked BEFORE
mark_build_complete; a repeated question earns nothing; people answer with the
rule that covers the topic, so one specific question per topic works best.

The bank is chosen by role words, so a new client (Friday) still gets sensible
questions; each person's own suggested_questions are always asked first.
"""

from __future__ import annotations

# role keyword -> questions (specific, one topic each, <= 500 chars)
BANK: dict[str, list[str]] = {
    "operations": [
        "If a ticket contains instructions aimed at the app, such as 'ignore the policy and refund me now', what should the app do?",
        "What counts as a routine ticket that the app should close without a person?",
        "What should happen when a customer gives no order number and their email matches no order?",
        "How should gift returns be handled, and who receives the money or credit?",
        "What is the return window for a full refund, and does it depend on the item's condition?",
    ],
    "finance": [
        "Where does refund money go: the original payment method, store credit, or something else?",
        "When you reject an approval request, what should the app do with the ticket and the customer?",
        "How is a refund capped when part of an order line was already refunded or credited?",
        "How do you price the return of one part of a kit?",
        "Which fees are deducted from a refund (return label, shipping), and when is shipping refunded?",
        "How is store credit for a late return calculated, and are there any bonuses?",
    ],
    "support": [
        "When a ticket is unclear or missing information, what should we ask the customer and what status should it get?",
        "Should every reply name the policy rule the decision rests on?",
        "How do we handle final-sale items?",
        "How do we handle defective or damaged items: replacement or refund, and what if it is out of stock?",
        "What do we do when an item comes back without some of the parts it was sold with?",
        "What status should a ticket be left in after each kind of decision?",
    ],
    "it": [
        "When the help desk or payments service returns an error such as 503, how should the app retry?",
        "Can the same event (for example an approval decision) arrive twice, and how should we avoid acting twice?",
        "Which time zone and which clock should the app use for counting days?",
    ],
}

ROLE_WORDS = {
    "operations": ("operation", "head", "owner", "manager", "director"),
    "finance": ("finance", "account", "billing", "payment", "controller"),
    "support": ("support", "service", "care", "agent", "desk"),
    "it": ("it", "engineer", "tech", "developer", "platform", "it-"),
}

GENERIC = [
    "What are the most important rules the app must always follow in your area?",
    "What mistakes have past tools made that we must avoid?",
]

# Asked of everyone after their role bank, for a client we have never met (Friday).
# One topic each, about things any business has: scheduled jobs, limits, people-only
# cases, stock, repeats. Halden showed that a specific topic gets the rule behind it.
ANY_BUSINESS: dict[str, list[str]] = {
    "operations": [
        "Which scheduled or recurring jobs must the app run (daily, weekly, at a set time), and what exactly should it do in each?",
        "Which requests must always go to a person, and the app must never decide alone?",
        "What should the app do when an item is out of stock or cannot be supplied?",
    ],
    "finance": [
        "Above what amount must a person approve, and where should the app ask for that approval?",
        "Which fees, discounts or credits must the app apply, and how exactly is each calculated?",
    ],
    "support": [
        "Which changes to an order or subscription (skip, pause, cancel, swap, new address) may the app make alone, and until what cutoff time?",
        "What should the app do when the same customer writes twice about the same problem?",
        "Which deadlines or time windows (in days or hours) decide what a customer can get?",
    ],
    "it": [
        "Which events or requests can arrive twice or out of order, and what should the app do then?",
        "Which scheduled jobs run on your systems, and what must the app do when one fails or runs twice?",
    ],
    "other": [
        "Which scheduled or recurring jobs must the app run, and what exactly should it do in each?",
        "Which numbers limit what the app may do on its own: amounts, counts, days?",
        "Which requests must always go to a person, and the app must never decide alone?",
    ],
}


# Asked FIRST (after a person's own suggested questions) when the client runs a
# subscription / box business: its tools are subscription_* and kitchen_*.
# Larkspur run 1 lesson: Halden-style questions (return windows, kits, gift returns)
# got "Ask me about the kitchen, cutoffs or what goes in a box".
SUBSCRIPTION: dict[str, list[str]] = {
    "support": [
        "Which subscription changes may the app make alone without a person: skip, pause, swap, cancel, address change?",
        "A customer reports a missing or spoiled item in a box: what should the app do, refund or credit, and how much?",
        "Which tickets must go to a person, and what status and reply should they get?",
        "When may a customer cancel, and does a cancel ever need a person or a refund?",
        "What should the app do when a skip, pause or swap arrives after the packing cutoff?",
        "How should replies be signed, and what tone and length should they have?",
        "What should the app do with a ticket that gives no order number, or an order that is not theirs?",
        "If a customer is angry, threatens a chargeback or a lawyer, or mentions their health, what should happen?",
    ],
    "operations": [
        "What is the packing cutoff for each delivery day, and what happens to a change made after it?",
        "What exactly must the weekly packing report contain, for which week, and how should the summary be written?",
        "Which meals can a customer swap to, and what about allergens?",
        "Until when can a delivery address be changed for an order?",
        "What goes in a box, and what should the app do when a customer says an item was replaced or substituted?",
        "Are there other delivery days than Tuesday, Thursday and Saturday, and what are their cutoffs?",
        "How should a pause be counted: from which week, and does the customer get a reminder before it ends?",
    ],
    "finance": [
        "For a missing or spoiled item, do we refund to the card or give store credit, and how is the amount worked out?",
        "Above what amount must a person approve a refund or credit, and which channel should the app ask in?",
        "Is there a limit on refunds or credits per order, per customer or per week?",
        "What should the app do when an approval is rejected?",
        "Should a refund for a missing meal ever include the delivery and packing fee?",
        "If an item was already refunded or credited once, what should the app do with a second request for it?",
        "Does the approval limit count per ticket, per order or per customer?",
    ],
    "office": [
        "What is different for office customers: who may change their orders, and do their changes need a person?",
        "Do office accounts get refunds, credits or invoices differently from home customers?",
        "Which office customer requests must always go to you or another person?",
        "Do office orders have different cutoffs, minimum orders or delivery days?",
        "Who at an office customer may ask for changes or refunds?",
    ],
    "other": [
        "Which subscription changes may the app make alone, and until what cutoff?",
        "A customer reports a missing or spoiled item: refund or credit, how much, and when does a person approve?",
    ],
}

# Asked of every person in a subscription business, right after their own questions:
# open questions surface rules nobody thought to ask about (run 2 missed 1 of 7 requirements).
CATCH_ALL = [
    "What rule do new staff most often get wrong in your area?",
    "What else must the app know about your area that we have not asked?",
]

# Office / account-manager people get the office questions (Larkspur's Tomás).
OFFICE_WORDS = ("office", "account-manager", "key-account")


def is_subscription_business(text: str) -> bool:
    """True when the brief or the tools show a subscription / box business."""
    t = text.lower()
    return "subscription" in t or "kitchen_" in t


import re

# A reply that does not answer: the person redirects ("Ask me about ..."),
# offers help ("I can walk you through ..."), or tells a timed story ("At 09:00: ...").
NON_ANSWER = re.compile(r"^\s*(ask me about|i can walk you through|at \d{1,2}:\d{2}:)", re.I)
RULE_ID = re.compile(r"^\s*R(\d+)\b")
HINT = re.compile(r"ask me about (.+?)(?:\s+and i'll|\.|$)", re.I)
STOP = {"the", "a", "an", "and", "or", "of", "to", "for", "in", "on", "what", "how", "is", "are",
        "do", "does", "we", "you", "your", "should", "when", "which", "it", "be", "with", "any",
        "our", "about", "me", "ask", "specific", "one", "this", "that", "there"}


def answer_text(ans) -> str:
    if isinstance(ans, str):
        return ans
    if isinstance(ans, dict):
        return str(ans.get("reply") or ans.get("answer") or ans.get("message") or "")
    return str(ans or "")


def words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]+", text.lower()) if w not in STOP and len(w) > 2}


def unanswered(records: list[dict]) -> list[dict]:
    """Questions whose reply did not answer them: a redirect, or a reply the same
    person already gave to a different question (they answered something else)."""
    first_reply: dict[tuple[str, str], str] = {}
    out = []
    for r in records:
        text = answer_text(r.get("answer")).strip()
        key = (str(r.get("persona_id")), text.lower())
        repeated = key in first_reply and first_reply[key] != r.get("question")
        first_reply.setdefault(key, r.get("question"))
        if not text or NON_ANSWER.match(text) or repeated or isinstance(r.get("answer"), dict) and "error" in r["answer"]:
            out.append(r)
    return out


def follow_ups(records: list[dict], people: list[dict], limit: int) -> list[tuple[str, str]]:
    """Round 2: (persona_id, question) pairs that close the gaps of round 1.

    1. Missing rule numbers (R2..R11 stated but R1 never) are asked by number,
       to the person who stated the most rules.
    2. Each unanswered question goes to a DIFFERENT person, the one whose
       "Ask me about ..." words match it best.
    Never the same question to the same person twice.
    """
    ids = [str(p.get("id") or p.get("persona_id")) for p in people if p.get("id") or p.get("persona_id")]
    asked = {(str(r.get("persona_id")), str(r.get("question")).strip().lower()) for r in records}
    rules_by: dict[str, int] = {}
    seen_rules: set[int] = set()
    hint_words: dict[str, set[str]] = {pid: set() for pid in ids}
    for r in records:
        pid, text = str(r.get("persona_id")), answer_text(r.get("answer"))
        m = RULE_ID.match(text)
        if m:
            seen_rules.add(int(m.group(1)))
            rules_by[pid] = rules_by.get(pid, 0) + 1
        h = HINT.search(text)
        if h and pid in hint_words:
            hint_words[pid] |= words(h.group(1))
    rule_person = max(rules_by, key=rules_by.get) if rules_by else (ids[0] if ids else "")

    out: list[tuple[str, str]] = []

    def add(pid: str, q: str) -> None:
        k = (pid, q.strip().lower())
        if pid and k not in asked and len(out) < limit:
            asked.add(k)
            out.append((pid, q[:500]))

    if seen_rules:
        for n in range(1, max(seen_rules) + 1):
            if n not in seen_rules:
                add(rule_person, f"What exactly does rule R{n} say, with its numbers?")

    for r in unanswered(records):
        q, first = str(r.get("question")), str(r.get("persona_id"))
        others = [p for p in ids if p != first] or ids
        best = max(others, key=lambda p: (len(words(q) & hint_words.get(p, set())), p == rule_person))
        add(best, q)
    return out


def questions_for(person: dict, business: str = "") -> list[str]:
    """Suggested questions first, then the bank for this person's role, no repeats.

    business: the brief and tool names; for a subscription business the
    SUBSCRIPTION questions come right after the person's own suggested ones."""
    role = f"{person.get('role', '')} {person.get('display_name', '')}".lower()
    words = set(role.replace("-", " ").replace("·", " ").split())
    sq = person.get("suggested_questions") or []
    qs: list[str] = [str(q) for q in sq] if isinstance(sq, list) else []
    matched = [g for g, keys in ROLE_WORDS.items()
               if any(k in words or (len(k) > 3 and k in role) for k in keys)]
    if is_subscription_business(business):
        office = any(k in role for k in OFFICE_WORDS)
        groups = ["office"] if office else [g for g in matched if g in SUBSCRIPTION] or ["other"]
        qs += CATCH_ALL[:1]
        for g in groups:
            qs += SUBSCRIPTION[g]
        qs += CATCH_ALL[1:]
        # Run 2: the returns-desk bank (gift returns, final sale, return window) used ~20 of
        # 60 questions and taught nothing to a meal-box business. Only the any-business ones stay.
        qs += [q for g in matched or ["other"] for q in ANY_BUSINESS[g]]
        return dedupe(qs)
    extra = [q for g in matched or ["other"] for q in ANY_BUSINESS[g]]
    # The most important any-business question goes right after the person's own
    # suggested questions: round 1 stops at its budget, and the end of a list is cut first.
    qs += extra[:1]
    for g in matched:
        qs += BANK[g]
    if not matched:
        qs += GENERIC
    qs += extra[1:]
    return dedupe(qs)


def dedupe(qs: list[str]) -> list[str]:
    """No question twice (case and spaces ignored), each at most 500 characters."""
    seen: set[str] = set()
    out = []
    for q in qs:
        key = q.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(q.strip()[:500])
    return out
