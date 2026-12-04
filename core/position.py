"""The position book: what we own (on hand + projected sorter output) against what we have sold.

available     = on hand + projected output from unsorted meats at today's yields
committed     = open contract lbs (contracted minus shipped)
net           = available - committed          (negative = short)
after_pipeline= net - pipeline (RFQ) lbs         (would we still be long if the pipeline closed?)
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from core.config import Thresholds
from core.formulas import ZERO, mfg_yield, q_lbs, whole_yield
from core.models import Sorter, World

MFG_ID = "MFG"


@dataclass(frozen=True)
class ProductPosition:
    product_id: str
    name: str
    on_hand: Decimal
    projected: Decimal
    available: Decimal
    committed: Decimal
    net: Decimal
    pipeline: Decimal
    after_pipeline: Decimal
    aging_lbs: Decimal
    market_price: Decimal
    status: str  # SHORT | TIGHT | BALANCED | LONG

    @property
    def uncovered(self) -> Decimal:
        return -self.net if self.net < 0 else ZERO

    @property
    def cover_cost(self) -> Decimal:
        """What buying the shortfall in the market would cost at today's price."""
        return self.uncovered * self.market_price

    @property
    def long_value(self) -> Decimal:
        return self.net * self.market_price if self.net > 0 else ZERO


def sorter_of(world: World, sorter_id: str | None = None) -> Sorter:
    return world.sorters[sorter_id or world.active_sorter]


def projected_output(world: World, sorter_id: str | None = None) -> dict[str, Decimal]:
    """Lbs of each product the unsorted meats will produce at current yields and sorter."""
    recovery = sorter_of(world, sorter_id).recovery
    out: dict[str, Decimal] = {pid: ZERO for pid in world.products}
    for vy in world.yields.values():
        wholes = vy.unsorted_lbs * whole_yield(vy.reject_rate, vy.good_in_reject, recovery)
        mfg = vy.unsorted_lbs * mfg_yield(vy.reject_rate, vy.good_in_reject, recovery)
        for pid, share in vy.size_split:
            out[pid] += wholes * share
        out[MFG_ID] += mfg
    return {pid: q_lbs(v) for pid, v in out.items()}


def lot_age_days(world: World, lot_id: str) -> int:
    return (world.as_of - world.lots[lot_id].received).days


def positions(world: World, cfg: Thresholds, sorter_id: str | None = None) -> dict[str, ProductPosition]:
    projected = projected_output(world, sorter_id)
    result: dict[str, ProductPosition] = {}
    for pid, product in world.products.items():
        on_hand = sum((lot.lbs for lot in world.lots.values() if lot.product_id == pid), ZERO)
        aging = sum(
            (
                lot.lbs
                for lot in world.lots.values()
                if lot.product_id == pid and lot_age_days(world, lot.id) > cfg.aging_days
            ),
            ZERO,
        )
        committed = sum((c.open_lbs for c in world.contracts.values() if c.product_id == pid), ZERO)
        pipeline = sum((p.lbs for p in world.pipeline.values() if p.product_id == pid), ZERO)
        available = on_hand + projected[pid]
        net = available - committed
        after = net - pipeline
        result[pid] = ProductPosition(
            product_id=pid,
            name=product.name,
            on_hand=on_hand,
            projected=projected[pid],
            available=available,
            committed=committed,
            net=net,
            pipeline=pipeline,
            after_pipeline=after,
            aging_lbs=aging,
            market_price=world.market_price[pid],
            status=classify(net, after, available, cfg),
        )
    return result


def classify(net: Decimal, after_pipeline: Decimal, available: Decimal, cfg: Thresholds) -> str:
    """SHORT below -short_min_lbs; BALANCED up to +balanced_band of availability; TIGHT if long
    today but short once the open pipeline converts; otherwise LONG."""
    band = available * cfg.balanced_band
    if net < -cfg.short_min_lbs:
        return "SHORT"
    if net <= band:
        return "BALANCED"
    if after_pipeline < 0:
        return "TIGHT"  # long today, short if the open pipeline converts
    return "LONG"


@dataclass(frozen=True)
class BookTotals:
    available: Decimal
    committed: Decimal
    uncovered: Decimal
    cover_cost: Decimal
    long_value: Decimal
    aging_lbs: Decimal
    shorts: int


def totals(book: dict[str, ProductPosition]) -> BookTotals:
    rows = list(book.values())
    return BookTotals(
        available=sum((r.available for r in rows), ZERO),
        committed=sum((r.committed for r in rows), ZERO),
        uncovered=sum((r.uncovered for r in rows), ZERO),
        cover_cost=sum((r.cover_cost for r in rows), ZERO),
        long_value=sum((r.long_value for r in rows), ZERO),
        aging_lbs=sum((r.aging_lbs for r in rows), ZERO),
        shorts=sum(1 for r in rows if r.status == "SHORT"),
    )
