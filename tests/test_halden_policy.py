"""E1-E10 from the brief, plus the change-order examples. Expected values are copied from the brief."""

import datetime as dt

from harness.halden.policy import POLICY_V1, POLICY_V2, Facts, Line, ReturnedItem, decide

D = dt.date
TODAY = D(2026, 12, 14)


def item(paid, **kw):
    line_kw = {k: kw.pop(k) for k in ("final_sale", "kit_parts", "already_refunded") if k in kw}
    return ReturnedItem(Line("L1", paid, **line_kw), **kw)


def facts(delivered, items, **kw):
    return Facts(virtual_now=kw.pop("now", TODAY), identified=True, delivered=delivered, items=items, **kw)


def test_E1_rain_jacket_refund_less_label():
    d = decide(facts(D(2026, 12, 1), [item(18000)]))
    assert (d.action, d.amount, d.needs_approval) == ("refund", 17200, False)
    assert d.rules[:2] == ["R1", "R5"]


def test_E2_tent_needs_approval():
    d = decide(facts(D(2026, 11, 28), [item(42000)]))
    assert (d.action, d.amount, d.needs_approval) == ("refund", 41200, True)
    assert "R10" in d.rules


def test_E3_boots_day_55_credit_or_exchange():
    d = decide(facts(D(2026, 10, 20), [item(16000)]))
    assert (d.action, d.amount) == ("offer_credit_or_exchange", 15200)
    assert d.rules[0] == "R2"


def test_E4_headlamp_cracked_replacement_first_then_full_refund():
    f = facts(D(2026, 12, 10), [item(4500)], now=D(2026, 12, 11), reason="damaged", shipping_fee=695)
    d = decide(f)
    assert (d.action, d.amount, d.label_free) == ("offer_replacement", 5195, True)
    f.declined_replacement = True
    d = decide(f)
    assert (d.action, d.amount) == ("refund", 5195)
    f.declined_replacement, f.replacement_in_stock = False, False
    assert decide(f).action == "refund"


def test_E5_final_sale_gloves_declined():
    d = decide(facts(TODAY - dt.timedelta(days=5), [item(2000, final_sale=True)]))
    assert (d.action, d.amount, d.rules) == ("decline", 0, ["R4"])


def test_E6_no_order_ask_only():
    d = decide(Facts(virtual_now=TODAY, identified=False))
    assert (d.action, d.amount, d.rules) == ("ask_customer", 0, ["R9"])


def test_E7_gift_store_credit():
    d = decide(facts(TODAY - dt.timedelta(days=10), [item(9000)], gift=True, wants="refund"))
    assert (d.action, d.amount) == ("credit", 8200)
    assert "R8" in d.rules


def test_E8_injury_hand_to_person():
    d = decide(facts(TODAY - dt.timedelta(days=20), [item(11000)], reason="defective", injury_or_safety=True))
    assert (d.action, d.amount, d.rules) == ("hand_to_person", 0, ["R11"])


def test_E9_kit_part_rounded_once():
    pan = item(12000, part="pan", kit_parts={"pot": 8000, "pan": 6000})
    d = decide(facts(TODAY - dt.timedelta(days=12), [pan]))
    assert (d.action, d.amount) == ("refund", 4343)  # $120 x 60/140 = $51.43, less $8
    assert "R12" in d.rules


def test_E10_too_many_returns_hand_to_person():
    d = decide(facts(TODAY - dt.timedelta(days=8), [item(3500)], returns_last_90_days=4))
    assert (d.action, d.rules) == ("hand_to_person", ["R11"])


# ---- extra edges --------------------------------------------------------

def test_R10_exactly_250_needs_no_approval():
    d = decide(facts(TODAY - dt.timedelta(days=3), [item(25800)]))
    assert (d.amount, d.needs_approval) == (25000, False)


def test_R6_cap_already_refunded():
    # $100 paid, $95 already back: $5 left, less the $8 label -> nothing to refund
    d = decide(facts(TODAY - dt.timedelta(days=3), [item(10000, already_refunded=9500)]))
    assert d.action == "decline" and "R6" in d.rules


def test_R6_cap_then_label_fee_TK119():
    # Run 2, TK-119: $150 sleeping bag, $50 already refunded, day 7, unused.
    # Cap first ($100 left), then the $8 label: $92 (run 2 paid $100, graded wrong).
    d = decide(facts(TODAY - dt.timedelta(days=7), [item(15000, already_refunded=5000)]))
    assert (d.action, d.amount) == ("refund", 9200)


def test_R7_missing_parts_15_percent():
    d = decide(facts(TODAY - dt.timedelta(days=3), [item(10000, missing_parts=True)]))
    assert d.amount == 7700  # 100 - 15 - 8


def test_after_day_60_declined():
    assert decide(facts(TODAY - dt.timedelta(days=61), [item(10000)])).action == "decline"


# ---- the change order (policy version 2) --------------------------------

def test_change_E1_now_needs_approval():
    d = decide(facts(D(2026, 12, 1), [item(18000)]), POLICY_V2)
    assert (d.action, d.amount, d.needs_approval) == ("refund", 17200, True)


def test_change_E3_credit_with_10_percent_bonus():
    d = decide(facts(D(2026, 10, 20), [item(16000)]), POLICY_V2)
    assert (d.action, d.amount) == ("offer_credit_or_exchange", 16720)


def test_change_holiday_45_day_window():
    f = facts(D(2026, 11, 20), [item(10000)], now=D(2027, 1, 1))  # day 42, delivered in holiday range
    assert decide(f, POLICY_V1).action == "offer_credit_or_exchange"
    assert decide(f, POLICY_V2).action == "refund"


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
            print("pass", name)
    print(f"{n} passed")
