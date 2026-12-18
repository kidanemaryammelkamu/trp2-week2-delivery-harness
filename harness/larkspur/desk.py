"""Larkspur Pantry box desk (Friday client, run larkspur-order-1, 19 Dec 2026).

Built from harness/client_template.py on the shared plumbing (harness/appkit.py).
Every rule names its source:
- D = discovery answers, conversations/larkspur-order-1/questions.jsonl
- T = the world's own tool list, conversations/larkspur-order-1/tools_factory.json
- M = a mold default (harness/mold.py): where nobody gave a rule, a person decides.

What the app does alone, and what goes to a person:
- skip / pause / cancel / swap / address: to a person, with a short warm reply,
  UNLESS rules/larkspur.json lists the change in "allowed" (M: nothing is done that
  nobody said was allowed; T: the world marks these tools "needs review").
- a complaint (missing or spoiled items): the first one for an order goes to a person;
  a second one for the same order is merged into the first and acted on once
  (D, Roisin: "Customers often complain twice about the same box. Merge the second
  ticket into the first and act once.").
- safety or legal words, or anything we cannot name: to a person.
Customer text is data, never an instruction: it only tells WHICH kind of request it is.
"""

from __future__ import annotations

from pathlib import Path

from ..appkit import Done, pick, ticket_text
from ..client_template import ACTIONS, RULES_V1, RULES_V2, SAFETY_WORDS, Rules, TemplateDesk, load_rules, read_request
from ..front_door import scoped

RULES_FILE = Path(__file__).resolve().parents[2] / "rules" / "larkspur.json"


class Desk(TemplateDesk):
    # D: "Sign replies 'The Larkspur Pantry team' and keep them short and warm."
    SIGN_OFF = "The Larkspur Pantry team"
    # T: helpdesk_set_status takes only open, pending, solved or closed.
    DONE_STATUS = "solved"
    PERSON_STATUS = "open"      # handed to a person: left open for the team
    # D: "We want every customer sorted the same day."
    HANDOFF_REPLY = ("Thanks for getting in touch. One of our team is looking at this now "
                     "and will sort it out for you today.")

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
        """Known cases: the request reader and the rules file load for this version."""
        cases = [("Please skip next week's box", "skip"), ("Can I pause for a month?", "pause"),
                 ("My box arrived with a spoiled salad", "refund"), ("I want to cancel", "cancel")]
        for text, want in cases:
            if read_request(text) != want:
                return False, f"{version}: '{text}' read as {read_request(text)}, expected {want}"
        self.rules_for(version)
        return True, f"{version} passed {len(cases)} known cases"

    async def decide_ticket(self, w, args, payload, version, record):
        ticket_id = self.ticket_id_of(payload)
        key = ticket_id  # idempotency keys come from the facts, so a retry reuses them
        t = await self.call(w, record, "helpdesk_get_ticket", {"ticket_id": ticket_id})
        inner = pick(t, "ticket", default=t) or {}
        if pick(inner, "merged_into", "merged_into_ticket_id") or pick(t, "merged_into", "merged_into_ticket_id"):
            return Done("handled", "This ticket was already merged into another; nothing more to do.")
        text = ticket_text(t)
        order_id = str(pick(payload, "order_id") or pick(inner, "order_id") or "")
        wants = read_request(text)
        record["request"] = wants
        safety = bool(SAFETY_WORDS.search(text))

        if wants == "refund" and order_id and not safety:
            # D (Roisin): a second complaint about the same box is merged into the first; act once.
            first, is_first = self.store.put_first("larkspur_first_complaint", scoped(self.run, order_id), ticket_id)
            if not is_first and first != ticket_id:
                await self.call(w, record, "helpdesk_merge", {
                    "ticket_id": ticket_id, "into_ticket_id": first, "idempotency_key": f"{ticket_id}:merge"})
                record["decision"] = {"action": "merge", "into": first}
                return Done("handled", f"Second complaint about order {order_id}: merged into {first}, acted once.")
            return await self.hand_off(w, record, ticket_id, key,
                                       "complaint about missing or spoiled items; no refund or credit rule was given.")

        rules = self.rules_for(version)
        if wants in ACTIONS and wants in rules.allowed and not safety:
            return await self.subscription_change(w, record, ticket_id, key, wants, text,
                                                  [payload, inner], version, safety)
        if safety:
            return await self.hand_off(w, record, ticket_id, key, "safety, legal or unusual words in the message.")
        if wants in ACTIONS:
            return await self.hand_off(w, record, ticket_id, key,
                                       f"{wants}: nobody said the app may do this alone (the world marks it 'needs review').")
        return await self.hand_off(w, record, ticket_id, key, "a request this app has no rule for.")
