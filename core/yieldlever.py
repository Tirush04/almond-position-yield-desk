"""Translate a plant change (sorter, reject rate) into commercial terms: lbs, position, $ and payback.

The plant sees "good wholes in the reject stream". The commercial desk needs to know which
products get longer, which shorts close, what the recovered lbs are worth, and how fast a new
sorter pays back. Value of a recovered lb = whole market price of its size mix - mfg-grade price,
because without recovery that kernel is sold as manufacturing grade.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from core.config import Thresholds
from core.formulas import ZERO, mfg_yield, payback_months, q_lbs, q_money, whole_yield
from core.models import World
from core.position import MFG_ID, ProductPosition, positions


@dataclass(frozen=True)
class ProductDelta:
    product_id: str
    name: str
    net_before: Decimal
    net_after: Decimal
    status_before: str
    status_after: str

    @property
    def delta(self) -> Decimal:
        return self.net_after - self.net_before

    @property
    def flipped(self) -> str | None:
        if self.status_before == "SHORT" and self.status_after != "SHORT":
            return "closed"
        if self.status_before != "SHORT" and self.status_after == "SHORT":
            return "opened"
        return None


@dataclass(frozen=True)
class SorterCase:
    current_id: str
    pilot_id: str
    season_recovered_lbs: Decimal  # extra wholes from the unsorted meats still in the silos
    season_value: Decimal  # $ uplift on those lbs
    annual_recovered_lbs: Decimal  # at a full season's sorter throughput
    annual_value: Decimal
    capex: Decimal
    payback_months: Decimal | None
    deltas: tuple[ProductDelta, ...]


def whole_price_of_variety(world: World, variety: str) -> Decimal:
    vy = world.yields[variety]
    return sum((world.market_price[pid] * share for pid, share in vy.size_split), ZERO)


def recovered_lbs_and_value(
    world: World, throughput_by_variety: dict[str, Decimal], recovery_from: Decimal, recovery_to: Decimal
) -> tuple[Decimal, Decimal]:
    lbs = ZERO
    value = ZERO
    for variety, through in throughput_by_variety.items():
        vy = world.yields[variety]
        extra = through * vy.reject_rate * vy.good_in_reject * (recovery_to - recovery_from)
        lbs += extra
        value += extra * (whole_price_of_variety(world, variety) - world.market_price[MFG_ID])
    return q_lbs(lbs), q_money(value)


def compare_books(before: dict[str, ProductPosition], after: dict[str, ProductPosition]) -> tuple[ProductDelta, ...]:
    return tuple(
        ProductDelta(
            product_id=pid,
            name=b.name,
            net_before=b.net,
            net_after=after[pid].net,
            status_before=b.status,
            status_after=after[pid].status,
        )
        for pid, b in before.items()
    )


def case_pair(world: World) -> tuple[str, str] | None:
    """(baseline, candidate): the cheapest installed line vs. the costliest alternative.

    The case stays the same whichever sorter is active, so switching the demo to the pilot does
    not turn the business case upside down.
    """
    if len(world.sorters) < 2:
        return None
    ordered = sorted(world.sorters.values(), key=lambda s: (s.capex, s.id))
    return ordered[0].id, ordered[-1].id


def sorter_case(world: World, cfg: Thresholds, pilot_id: str, baseline_id: str | None = None) -> SorterCase:
    current = world.sorters[baseline_id or world.active_sorter]
    pilot = world.sorters[pilot_id]
    season = {v: vy.unsorted_lbs for v, vy in world.yields.items()}
    s_lbs, s_val = recovered_lbs_and_value(world, season, current.recovery, pilot.recovery)
    total_unsorted = sum(season.values(), ZERO)
    if total_unsorted > 0:
        annual = {v: world.annual_sorter_lbs * lbs / total_unsorted for v, lbs in season.items()}
    else:
        share = Decimal(1) / Decimal(len(season)) if season else ZERO
        annual = {v: world.annual_sorter_lbs * share for v in season}
    a_lbs, a_val = recovered_lbs_and_value(world, annual, current.recovery, pilot.recovery)
    deltas = compare_books(positions(world, cfg, current.id), positions(world, cfg, pilot_id))
    return SorterCase(
        current_id=current.id,
        pilot_id=pilot.id,
        season_recovered_lbs=s_lbs,
        season_value=s_val,
        annual_recovered_lbs=a_lbs,
        annual_value=a_val,
        capex=pilot.capex,
        payback_months=payback_months(pilot.capex, a_val),
        deltas=deltas,
    )


@dataclass(frozen=True)
class VarietyYieldView:
    variety: str
    whole_yield: Decimal
    mfg_yield: Decimal


def yield_view(world: World, sorter_id: str | None = None) -> list[VarietyYieldView]:
    rec = world.sorters[sorter_id or world.active_sorter].recovery
    return [
        VarietyYieldView(
            v,
            whole_yield(vy.reject_rate, vy.good_in_reject, rec),
            mfg_yield(vy.reject_rate, vy.good_in_reject, rec),
        )
        for v, vy in world.yields.items()
    ]
