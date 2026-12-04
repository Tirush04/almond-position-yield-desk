"""Domain math, checked against hand calculations on the seed season."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest

from core.config import HUMAN_DECIDES, RULES, Thresholds
from core.disposition import allocate, rank
from core.formulas import (
    d,
    fmt_klbs,
    fmt_lbs,
    fmt_money,
    fmt_pct,
    fmt_price,
    fmt_pts,
    mfg_yield,
    payback_months,
    whole_yield,
)
from core.models import Mode
from core.position import classify, positions, projected_output, totals
from core.rules import evaluate, evaluate_yield_shift
from core.yieldlever import sorter_case
from data.seed import build_world, month_start

AS_OF = date(2026, 12, 2)
CFG = Thresholds()


@pytest.fixture
def world():
    return build_world(AS_OF)


# ---------- formulas ----------


def test_whole_and_mfg_yield_sum_to_one():
    w = whole_yield(D("0.08"), D("0.40"), D("0.10"))
    m = mfg_yield(D("0.08"), D("0.40"), D("0.10"))
    assert w == D("0.9232")
    assert m == D("0.0768")
    assert w + m == 1


def test_parse_refuses_non_numbers_and_infinity():
    assert d("1,234.5") == D("1234.5")
    for bad in ["abc", "NaN", "inf", ""]:
        with pytest.raises(ValueError):
            d(bad)


def test_formatting():
    assert fmt_lbs(D("-45000"), signed=True) == "-45,000 lbs"
    assert fmt_lbs(D("2520"), signed=True) == "+2,520 lbs"
    assert fmt_klbs(D("3155000")) == "3,155K lbs"
    assert fmt_money(D("1140566.09")) == "$1.14M"
    assert fmt_money(D("6975")) == "$7K"
    assert fmt_money(D("-4185"), signed=True) == "-$4K"
    assert fmt_money(D("218608.5"), signed=True) == "+$219K"
    assert fmt_price(D("-0.03")) == "-$0.03"
    assert fmt_pct(D("0.4224")) == "42.2%"
    assert fmt_pts(D("-0.0192")) == "-1.9 pts"


def test_payback():
    assert payback_months(D("1100000"), D("1140566.087")) == D("11.6")
    assert payback_months(D("1000"), D("0")) is None


def test_month_start_rolls_year():
    assert month_start(date(2026, 12, 2), 1) == date(2027, 1, 1)
    assert month_start(date(2026, 12, 2), 3) == date(2027, 3, 1)


# ---------- position ----------


def test_projected_output_hand_calc(world):
    out = projected_output(world)
    assert out["NP2730"] == D("2492640")  # 6,000,000 x 0.9232 x 0.45
    assert out["NP2325"] == D("3046560")  # 6,000,000 x 0.9232 x 0.55
    assert out["MFG"] == D("960040")  # 460,800 + 259,740 + 239,500


def test_position_statuses(world):
    book = positions(world, CFG)
    assert book["NP2730"].net == D("-45000")
    assert book["NP2730"].status == "SHORT"
    assert book["MO2730"].net == D("-139500")
    assert book["MO2730"].after_pipeline == D("-219500")
    assert book["NP2325"].status == "LONG"
    assert book["MFG"].status == "LONG"
    assert book["CA2527"].aging_lbs == D("180000")
    t = totals(book)
    assert t.shorts == 2
    assert t.uncovered == D("184500")
    assert t.cover_cost == D("479250.00")  # 45,000 x 2.90 + 139,500 x 2.50


@pytest.mark.parametrize(
    ("net", "after", "expected"),
    [
        (D("-20001"), D("-20001"), "SHORT"),
        (D("-20000"), D("-20000"), "BALANCED"),  # boundary: exactly the threshold is not short
        (D("2000"), D("2000"), "BALANCED"),  # inside +2% of 100,000
        (D("2001"), D("-1"), "TIGHT"),
        (D("2001"), D("1"), "LONG"),
    ],
)
def test_classify_boundaries(net, after, expected):
    assert classify(net, after, D("100000"), CFG) == expected


# ---------- yield lever ----------


def test_sorter_case_hand_calc(world):
    case = sorter_case(world, CFG, "PILOT")
    assert case.season_recovered_lbs == D("219780")  # 105,600 + 56,430 + 57,750
    assert case.season_value == D("218608.5000")
    assert case.payback_months == D("11.6")
    flips = {dl.product_id: dl.flipped for dl in case.deltas}
    assert flips["NP2730"] == "closed"  # -45,000 -> +2,520
    assert flips["MO2730"] is None  # -139,500 -> -81,750: the sorter alone cannot fix it
    np = next(dl for dl in case.deltas if dl.product_id == "NP2730")
    assert np.net_after == D("2520")


def test_yield_shift_fires_and_names_flips(world):
    vy = world.yields["Nonpareil"]
    import dataclasses

    worse = world.with_changes(yields={**world.yields, "Nonpareil": dataclasses.replace(vy, reject_rate=D("0.10"))})
    shift = evaluate_yield_shift(world, worse, CFG)
    assert shift is not None
    assert "Nonpareil -1.9 pts" in shift.title
    assert shift.opened == ()  # NP 27/30 was already short; it just gets shorter
    assert positions(worse, CFG)["NP2730"].net == D("-96840")

    pilot = world.with_changes(active_sorter="PILOT")
    shift2 = evaluate_yield_shift(world, pilot, CFG)
    assert shift2 is not None
    assert shift2.closed == ("Nonpareil 27/30 Extra No. 1",)


def test_small_yield_move_does_not_fire(world):
    import dataclasses

    vy = world.yields["Carmel"]
    tiny = world.with_changes(yields={**world.yields, "Carmel": dataclasses.replace(vy, reject_rate=D("0.095"))})
    assert evaluate_yield_shift(world, tiny, CFG) is None


# ---------- disposition ----------


def test_disposition_aging_lot_splits_rfq_then_resort(world):
    plan = allocate(world, "CA2527", D("180000"))
    assert [(a.channel_id, a.lbs) for a in plan] == [("PIPE", D("120000")), ("RESORT", D("60000"))]
    assert sum(a.total_net for a in plan) == D("445470.0000")


def test_disposition_mfg_excludes_whole_only_channels(world):
    ids = {o.channel_id for o in rank(world, "MFG", D("510040"))}
    assert "SPOT" not in ids and "RESORT" not in ids
    plan = allocate(world, "MFG", D("510040"))
    assert [(a.channel_id, a.lbs) for a in plan] == [("DICE", D("400000")), ("FLOUR", D("110040"))]


def test_split_beats_best_single_feasible_channel(world):
    lbs = D("510040")
    plan_total = sum(a.total_net for a in allocate(world, "MFG", lbs))
    best_single = max(o.total_net for o in rank(world, "MFG", lbs) if o.feasible)
    assert plan_total >= best_single


# ---------- rules ----------


def test_evaluate_seed_exceptions(world):
    keys = [e.key for e in evaluate(world, CFG)]
    assert keys == ["P1:MO2730", "P1:NP2730", "P2:EXCESS:MFG", "P2:L25-CA-01", "P2:L25-NP-01", "P3:C-1005"]


def test_p1_options_and_no_recommendation(world):
    exc = next(e for e in evaluate(world, CFG) if e.key == "P1:MO2730")
    assert exc.mode is Mode.INFORM_DECIDE
    assert exc.recommended is None
    sub = next(o for o in exc.options if o.id == "SUB-CA2527")
    assert sub.lbs == D("139500")
    assert sub.value == D("-6975.0000")  # (2.55 - 2.50) x 139,500 give-away
    buy = next(o for o in exc.options if o.id == "BUY")
    assert buy.lbs == D("139500")
    retime = next(o for o in exc.options if o.id.startswith("RETIME"))
    assert retime.id == "RETIME-C-1010"  # the latest ship window


def test_p3_margin(world):
    exc = next(e for e in evaluate(world, CFG) if e.key == "P3:C-1005")
    assert "$0.17/lb" in exc.title
    assert exc.severity == D("80000.0000")  # (0.25 - 0.17) x 1,000,000


def test_judgment_calls_are_locked():
    assert {"P1", "P3"} == HUMAN_DECIDES
    for rid in HUMAN_DECIDES:
        assert RULES[rid].mode is Mode.INFORM_DECIDE


def test_fingerprint_changes_with_facts(world):
    import dataclasses

    before = next(e for e in evaluate(world, CFG) if e.key == "P3:C-1005")
    c = world.contracts["C-1005"]
    w2 = world.with_changes(contracts={**world.contracts, "C-1005": dataclasses.replace(c, price=D("2.65"))})
    after = next(e for e in evaluate(w2, CFG) if e.key == "P3:C-1005")
    assert before.fingerprint != after.fingerprint


def test_business_case_is_stable_when_pilot_is_active(world):
    from core.yieldlever import case_pair

    base, pilot = case_pair(world)
    assert (base, pilot) == ("CURRENT", "PILOT")
    switched = world.with_changes(active_sorter="PILOT")
    a = sorter_case(world, CFG, pilot, base)
    b = sorter_case(switched, CFG, pilot, base)
    assert a.annual_value == b.annual_value > 0
    assert [dl.net_after for dl in a.deltas] == [dl.net_after for dl in b.deltas]
