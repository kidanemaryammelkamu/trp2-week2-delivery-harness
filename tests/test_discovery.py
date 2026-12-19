"""Discovery round 2: ask about the gaps, never repeat a question to the same person."""

from harness.discovery import follow_ups, unanswered

PEOPLE = [{"id": "rosa", "role": "ops"}, {"id": "tomas", "role": "finance"}, {"id": "ivy", "role": "support"}]


def rec(pid, q, a):
    return {"persona_id": pid, "question": q, "answer": a}


RECORDS = [
    rec("ivy", "Late returns?", "R2 Late returns. Day 31 to 60 get store credit."),
    rec("ivy", "Defects?", "R3 Defects. Covered for one year."),
    rec("tomas", "Approval limit?", "R5 Approvals. Above $250 needs a person."),
    rec("rosa", "How are kit parts priced?", "Ask me about approvals, limits, fees or repeat refunds and I'll give you the exact rule."),
    rec("tomas", "What fees are deducted from a refund?", "Ask me about approvals, limits, fees or repeat refunds and I'll give you the exact rule."),
    rec("rosa", "Gift returns?", "At 09:00: Return requests went up this month."),
]


def test_redirects_and_timed_stories_are_unanswered():
    qs = [r["question"] for r in unanswered(RECORDS)]
    assert qs == ["How are kit parts priced?", "What fees are deducted from a refund?", "Gift returns?"]


def test_missing_rule_numbers_are_asked_to_the_rule_person():
    plan = follow_ups(RECORDS, PEOPLE, 20)
    assert ("ivy", "What exactly does rule R1 say, with its numbers?") in plan
    assert ("ivy", "What exactly does rule R4 say, with its numbers?") in plan
    assert not any("R2 say" in q or "R5 say" in q for _, q in plan)  # already known


def test_unanswered_question_goes_to_a_different_person_matching_their_hint():
    plan = dict((q, pid) for pid, q in follow_ups(RECORDS, PEOPLE, 20))
    assert plan["How are kit parts priced?"] != "rosa"
    assert plan["What fees are deducted from a refund?"] != "tomas"
    # rosa's redirect names "fees": the fee question tomas did not answer goes to rosa
    assert plan["What fees are deducted from a refund?"] == "rosa"


def test_never_the_same_question_to_the_same_person_and_limit_kept():
    plan = follow_ups(RECORDS, PEOPLE, 3)
    assert len(plan) == 3
    asked = {(r["persona_id"], r["question"].lower()) for r in RECORDS}
    assert all((p, q.lower()) not in asked for p, q in plan)
    assert len(set(plan)) == len(plan)


def test_unknown_business_questions_come_early_and_fit_the_limit():
    from harness.discovery import questions_for
    qs = questions_for({"id": "x", "role": "founder", "suggested_questions": ["What do you sell?"]})
    assert qs[0] == "What do you sell?"  # their own question first
    assert "scheduled" in qs[1]  # then the most important any-business question
    assert any("person" in q for q in qs) and any("amounts, counts, days" in q for q in qs)
    assert all(len(q) <= 500 for q in qs) and len(qs) == len(set(qs))


def test_subscription_business_gets_box_questions_first():
    """Larkspur run 1: Halden-style questions got 'Ask me about the kitchen, cutoffs or
    what goes in a box'. A subscription business now gets box questions first."""
    from harness.discovery import CATCH_ALL, SUBSCRIPTION, questions_for
    business = "Customers write to skip, pause, cancel ... subscription_skip kitchen_get_cutoffs"
    care = questions_for({"id": "roisin", "role": "customer-care-lead", "suggested_questions": []}, business)
    kitchen = questions_for({"id": "declan", "role": "kitchen-operations"}, business)
    accounts = questions_for({"id": "aoife", "role": "accounts"}, business)
    office = questions_for({"id": "tomas", "role": "account-manager"}, business)
    # run 2: an open "what do new staff get wrong" question first, then the box questions
    assert care[0] == CATCH_ALL[0]
    assert care[1:1 + len(SUBSCRIPTION["support"])] == SUBSCRIPTION["support"]
    assert kitchen[1] == SUBSCRIPTION["operations"][0] and "cutoff" in kitchen[1]
    assert accounts[1] == SUBSCRIPTION["finance"][0]
    assert office[1] == SUBSCRIPTION["office"][0]  # not the accounts questions again
    for person in (care, kitchen, accounts, office):
        assert CATCH_ALL[1] in person
        # run 2: returns-desk questions taught a meal-box business nothing
        assert not any(w in q.lower() for q in person for w in ("gift", "final-sale", "return window"))
    # a refund desk (Halden) is unchanged: no box questions
    halden = questions_for({"id": "x", "role": "support lead"}, "refund desk payments_refund")
    assert not any(q in halden for q in SUBSCRIPTION["support"])


def test_suggested_questions_given_as_text_are_ignored_not_split():
    from harness.discovery import questions_for
    qs = questions_for({"id": "x", "role": "accounts", "suggested_questions": "[]"})
    assert "[" not in qs and "]" not in qs and qs


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
    print(f"discovery: {n} passed")
