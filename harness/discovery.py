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


def questions_for(person: dict) -> list[str]:
    """Suggested questions first, then the bank for this person's role, no repeats."""
    role = f"{person.get('role', '')} {person.get('display_name', '')}".lower()
    words = set(role.replace("-", " ").replace("·", " ").split())
    qs: list[str] = [str(q) for q in (person.get("suggested_questions") or [])]
    matched = False
    for group, keys in ROLE_WORDS.items():
        if any(k in words or (len(k) > 3 and k in role) for k in keys):
            qs += BANK[group]
            matched = True
    if not matched:
        qs += GENERIC
    seen: set[str] = set()
    out = []
    for q in qs:
        key = q.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(q.strip()[:500])
    return out
