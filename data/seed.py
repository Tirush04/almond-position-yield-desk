"""A fictional almond season for one handler. Every customer, price, yield and volume is invented.

Dates are relative to `as_of` so the demo always looks current. The shapes are chosen so the
first screen has something to decide:
  * NP 27/30 is slightly short (a better reject re-sort would close it),
  * MO 27/30 is short by more than the sorter can fix (needs a commercial answer),
  * a 2025-crop Carmel lot is aging, manufacturing grade is long,
  * one export contract sits below the margin floor.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal as D

from core.models import (
    Channel,
    Contract,
    Lot,
    Owner,
    PipelineDeal,
    Product,
    Role,
    Sorter,
    VarietyYield,
    World,
)


def month_start(as_of: date, offset: int) -> date:
    y, m = as_of.year, as_of.month - 1 + offset
    return date(y + m // 12, m % 12 + 1, 1)


def build_world(as_of: date | None = None) -> World:
    today = as_of or date.today()

    def ago(days: int) -> date:
        return today - timedelta(days=days)

    products = {
        p.id: p
        for p in [
            Product("NP2325", "Nonpareil 23/25 Extra No. 1", "Nonpareil", "whole"),
            Product("NP2730", "Nonpareil 27/30 Extra No. 1", "Nonpareil", "whole", ("NP2325",)),
            Product("CA2527", "Carmel 25/27 Supreme", "Carmel", "whole"),
            Product("MO2730", "Monterey 27/30 Extra No. 1", "Monterey", "whole", ("CA2527",)),
            Product("MFG", "Manufacturing grade (all varieties)", "Mixed", "mfg"),
        ]
    }
    yields = {
        "Nonpareil": VarietyYield(
            "Nonpareil", D("6000000"), D("0.08"), D("0.40"), (("NP2325", D("0.55")), ("NP2730", D("0.45")))
        ),
        "Carmel": VarietyYield("Carmel", D("3000000"), D("0.09"), D("0.38"), (("CA2527", D("1")),)),
        "Monterey": VarietyYield("Monterey", D("2500000"), D("0.10"), D("0.42"), (("MO2730", D("1")),)),
    }
    sorters = {
        "CURRENT": Sorter("CURRENT", "Current reject re-sort", D("0.10"), D("0")),
        "PILOT": Sorter("PILOT", "Vision re-sort (pilot unit)", D("0.65"), D("1100000")),
    }
    lots = {
        lot.id: lot
        for lot in [
            Lot("L25-CA-01", "CA2527", "2025 crop", D("180000"), ago(240)),
            Lot("L25-NP-01", "NP2325", "2025 crop", D("60000"), ago(200)),
            Lot("L26-NP-01", "NP2325", "2026 crop", D("900000"), ago(40)),
            Lot("L26-NP-02", "NP2730", "2026 crop", D("662360"), ago(35)),
            Lot("L26-CA-01", "CA2527", "2026 crop", D("400000"), ago(30)),
            Lot("L26-MO-01", "MO2730", "2026 crop", D("300000"), ago(25)),
            Lot("L26-MF-01", "MFG", "2026 crop", D("250000"), ago(20)),
        ]
    }
    m = lambda k: month_start(today, k)  # noqa: E731
    contracts = {
        c.id: c
        for c in [
            Contract("C-1001", "Northfield Snacks", "NP2325", D("1200000"), D("300000"), D("3.00"), m(0)),
            Contract("C-1002", "Bay Cereal Co.", "NP2325", D("1500000"), D("0"), D("3.08"), m(1)),
            Contract("C-1003", "Harbor Confections", "NP2325", D("1300000"), D("0"), D("2.98"), m(3)),
            Contract("C-1004", "Greenleaf Bars", "NP2730", D("1400000"), D("200000"), D("2.88"), m(0), True),
            Contract("C-1005", "Lowlands Nut Trading", "NP2730", D("1000000"), D("0"), D("2.62"), m(2)),
            Contract("C-1006", "Sunridge Trail Mix", "NP2730", D("1000000"), D("0"), D("2.92"), m(3), True),
            Contract("C-1007", "Pacific Granola Works", "CA2527", D("1600000"), D("250000"), D("2.58"), m(1)),
            Contract("C-1008", "Meadowbrook Bakery", "CA2527", D("1600000"), D("0"), D("2.52"), m(2)),
            Contract("C-1009", "Cascade Snack Co.", "MO2730", D("1500000"), D("0"), D("2.48"), m(1), True),
            Contract("C-1010", "Bay Cereal Co.", "MO2730", D("1200000"), D("0"), D("2.46"), m(3)),
            Contract("C-1011", "Valley Flour Mills", "MFG", D("700000"), D("0"), D("1.80"), m(1)),
        ]
    }
    pipeline = {
        p.id: p
        for p in [
            PipelineDeal("RFQ-01", "Northfield Snacks", "NP2325", D("150000"), D("3.02")),
            PipelineDeal("RFQ-02", "Lakeside Cereal", "CA2527", D("120000"), D("2.50")),
            PipelineDeal("RFQ-03", "Cascade Snack Co.", "MO2730", D("80000"), D("2.52")),
        ]
    }
    market = {"NP2325": D("3.05"), "NP2730": D("2.90"), "CA2527": D("2.55"), "MO2730": D("2.50"), "MFG": D("1.75")}
    cost = {"NP2325": D("2.55"), "NP2730": D("2.45"), "CA2527": D("2.15"), "MO2730": D("2.10"), "MFG": D("1.55")}
    channels = {
        c.id: c
        for c in [
            Channel("PIPE", "Hold for an open RFQ", "pipeline", D("0"), D("0"), D("0"), 30),
            Channel(
                "RESORT",
                "Re-sort, re-certify, offer to contract buyers",
                "market",
                D("0.99"),
                D("0.10"),
                D("250000"),
                21,
                ("whole",),
            ),
            Channel("SPOT", "Spot sale as natural wholes", "market", D("0.96"), D("0.03"), D("500000"), 14, ("whole",)),
            Channel("DICE", "Divert to in-house dice / slice", "fixed", D("2.35"), D("0.22"), D("400000"), 10),
            Channel("FLOUR", "Divert to in-house flour / meal", "fixed", D("2.05"), D("0.18"), D("600000"), 7),
            Channel("THIRD", "Third-party sale, as is", "market", D("0.88"), D("0.02"), D("2000000"), 5),
        ]
    }
    owners = {
        o.id: o
        for o in [
            Owner("cd", "Commercial Director", Role.COMMERCIAL),
            Owner("bh", "Business Head – Nuts", Role.BUSINESS_HEAD),
            Owner("pm", "Plant Manager", Role.PLANT),
        ]
    }
    return World(
        products=products,
        yields=yields,
        sorters=sorters,
        active_sorter="CURRENT",
        lots=lots,
        contracts=contracts,
        pipeline=pipeline,
        market_price=market,
        cost_basis=cost,
        channels=channels,
        owners=owners,
        annual_sorter_lbs=D("60000000"),
        as_of=today,
    )
