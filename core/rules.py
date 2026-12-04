"""Rules P1–P4. Pure functions: (world, thresholds) -> exceptions. Every number shown comes from here.

An exception carries its options, the facts behind them, and a Why-flagged panel. The desk
never picks for a judgment call (P1, P3): those have options and no recommendation.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal

from core.config import RULES, Thresholds
from core.disposition import allocate, rank
from core.formulas import ZERO, fmt_lbs, fmt_money, fmt_pct, fmt_price, fmt_pts, q_money
from core.models import Mode, World
from core.position import ProductPosition, lot_age_days, positions
from core.yieldlever import compare_books, yield_view


@dataclass(frozen=True)
class Option:
    id: str
    label: str
    detail: str
    lbs: Decimal = ZERO
    value: Decimal | None = None  # $ effect vs. doing nothing, if it can be quantified


@dataclass(frozen=True)
class WhyFlagged:
    rule_id: str
    rule_name: str
    trigger: str
    inputs: tuple[tuple[str, str], ...]
    thresholds: tuple[tuple[str, str], ...]
    outcome: str


@dataclass(frozen=True)
class Exception_:
    key: str  # stable id: rule + subject
    rule_id: str
    mode: Mode
    title: str
    subject: str
    severity: Decimal  # $ at stake, for sorting
    summary: str
    why: WhyFlagged
    options: tuple[Option, ...] = ()
    recommended: str | None = None
    facts: dict[str, str] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        blob = json.dumps(
            {"facts": self.facts, "options": [(o.id, str(o.lbs), str(o.value)) for o in self.options]},
            sort_keys=True,
        )
        return hashlib.sha256(blob.encode()).hexdigest()[:12]


def _why(rule_id: str, inputs: list[tuple[str, str]], thresholds: list[tuple[str, str]], outcome: str) -> WhyFlagged:
    meta = RULES[rule_id]
    return WhyFlagged(rule_id, meta.name, meta.trigger, tuple(inputs), tuple(thresholds), outcome)


# ---------- P1 short position ----------


def short_options(world: World, pos: ProductPosition, book: dict[str, ProductPosition]) -> list[Option]:
    short = pos.uncovered
    pid = pos.product_id
    opts: list[Option] = []
    product = world.products[pid]
    sub_ok = sum((c.open_lbs for c in world.contracts.values() if c.product_id == pid and c.accepts_substitute), ZERO)
    for sub_id in product.substitutes:
        sub = book[sub_id]
        spare = sub.net if sub.net > 0 else ZERO
        lbs = min(short, spare, sub_ok)
        if lbs <= 0:
            continue
        giveaway = q_money(lbs * (world.market_price[sub_id] - world.market_price[pid]))
        opts.append(
            Option(
                f"SUB-{sub_id}",
                f"Substitute {sub.name}",
                f"Ship {fmt_lbs(lbs)} of {sub.name} (long {fmt_lbs(spare)}) against contracts that accept a "
                f"substitute. Grade give-away at market: {fmt_money(giveaway)}.",
                lbs,
                -giveaway,
            )
        )
    latest = sorted(
        (c for c in world.contracts.values() if c.product_id == pid and c.open_lbs > 0),
        key=lambda c: (c.ship_month, c.id),
        reverse=True,
    )
    if latest:
        c = latest[0]
        lbs = min(short, c.open_lbs)
        opts.append(
            Option(
                f"RETIME-{c.id}",
                f"Ask {c.customer} to move volume",
                f"Move {fmt_lbs(lbs)} of {c.id} ({c.ship_month:%b %Y}) into next crop or a later window. "
                "No cash cost; uses customer goodwill.",
                lbs,
                None,
            )
        )
    open_c = [c for c in world.contracts.values() if c.product_id == pid and c.open_lbs > 0]
    total_open = sum((c.open_lbs for c in open_c), ZERO)
    avg_price = (sum((c.price * c.open_lbs for c in open_c), ZERO) / total_open) if total_open else ZERO
    # Bought-in lbs earn the contract price but cost market price instead of our own cost basis.
    gc_on_cover = q_money(short * (avg_price - world.market_price[pid]))
    opts.append(
        Option(
            "BUY",
            "Buy the shortfall in the market",
            f"Buy {fmt_lbs(short)} at {fmt_price(world.market_price[pid])}/lb ({fmt_money(pos.cover_cost)} cash). "
            f"Average open contract price {fmt_price(avg_price)}/lb, so gross contribution on those lbs is "
            f"{fmt_money(gc_on_cover)}.",
            short,
            gc_on_cover,
        )
    )
    return opts


def evaluate_shorts(world: World, cfg: Thresholds, book: dict[str, ProductPosition]) -> list[Exception_]:
    out: list[Exception_] = []
    for pos in book.values():
        if pos.status != "SHORT":
            continue
        opts = short_options(world, pos, book)
        out.append(
            Exception_(
                key=f"P1:{pos.product_id}",
                rule_id="P1",
                mode=RULES["P1"].mode,
                title=f"{pos.name} is short {fmt_lbs(pos.uncovered)}",
                subject=pos.product_id,
                severity=pos.cover_cost,
                summary=(
                    f"Open commitments {fmt_lbs(pos.committed)} vs available {fmt_lbs(pos.available)} "
                    f"(on hand {fmt_lbs(pos.on_hand)} + projected {fmt_lbs(pos.projected)}). "
                    f"Covering in the market would cost {fmt_money(pos.cover_cost)}."
                ),
                why=_why(
                    "P1",
                    [
                        ("On hand", fmt_lbs(pos.on_hand)),
                        ("Projected sorter output", fmt_lbs(pos.projected)),
                        ("Open commitments", fmt_lbs(pos.committed)),
                        ("Net position", fmt_lbs(pos.net, signed=True)),
                        ("Pipeline (not contracted)", fmt_lbs(pos.pipeline)),
                    ],
                    [("short_min_lbs", fmt_lbs(cfg.short_min_lbs))],
                    f"Short by {fmt_lbs(pos.uncovered)}. A judgment call: options are laid out, a person decides.",
                ),
                options=tuple(opts),
                facts={"net": str(pos.net), "committed": str(pos.committed), "available": str(pos.available)},
            )
        )
    return out


# ---------- P2 aging / excess ----------


def _disposition_exception(
    world: World, key: str, product_id: str, lbs: Decimal, title: str, summary: str, why: WhyFlagged
) -> Exception_:
    ranked = rank(world, product_id, lbs)
    plan = allocate(world, product_id, lbs)
    plan_total = sum((a.total_net for a in plan), ZERO)
    plan_detail = "; ".join(f"{fmt_lbs(a.lbs)} → {a.name} at {fmt_price(a.net_per_lb)}/lb" for a in plan)
    opts = (
        [
            Option(
                "PLAN",
                "Split across the best-paying channels" if len(plan) > 1 else f"{plan[0].name}",
                f"{plan_detail}. Total {fmt_money(plan_total)}.",
                lbs,
                q_money(plan_total),
            )
        ]
        if plan
        else []
    )
    for o in ranked:
        cap = "" if o.feasible else f" (can take only {fmt_lbs(o.lbs)})"
        opts.append(
            Option(
                f"CH-{o.channel_id}",
                o.name,
                f"Net {fmt_price(o.net_per_lb)}/lb, gross contribution {fmt_price(o.gc_per_lb)}/lb, "
                f"{o.lead_days} days{cap}. Total {fmt_money(o.total_net)}.",
                o.lbs,
                o.total_net,
            )
        )
    return Exception_(
        key=key,
        rule_id="P2",
        mode=RULES["P2"].mode,
        title=title,
        subject=product_id,
        severity=lbs * world.market_price[product_id],
        summary=summary,
        why=why,
        options=tuple(opts),
        recommended="PLAN" if plan else None,
        facts={"lbs": str(lbs), "plan_total": str(plan_total), "product": product_id},
    )


def evaluate_inventory(world: World, cfg: Thresholds, book: dict[str, ProductPosition]) -> list[Exception_]:
    out: list[Exception_] = []
    for lot in sorted(world.lots.values(), key=lambda lot: lot.id):
        age = lot_age_days(world, lot.id)
        if age <= cfg.aging_days:
            continue
        name = world.products[lot.product_id].name
        out.append(
            _disposition_exception(
                world,
                f"P2:{lot.id}",
                lot.product_id,
                lot.lbs,
                f"Aging lot {lot.id}: {fmt_lbs(lot.lbs)} of {name}, {age} days",
                f"{lot.pool} product past the {cfg.aging_days}-day line. Quality and price both erode "
                "the longer it sits; best to move it ahead of fresh crop.",
                _why(
                    "P2",
                    [("Lot", lot.id), ("Pool", lot.pool), ("Lbs", fmt_lbs(lot.lbs)), ("Age", f"{age} days")],
                    [("aging_days", str(cfg.aging_days))],
                    "Ranked every channel by net $/lb; recommends filling the best-paying ones first. "
                    "The Business Head approves.",
                ),
            )
        )
    for pos in book.values():
        if pos.available <= 0 or pos.pipeline > 0:
            continue
        share = pos.net / pos.available
        if share <= cfg.excess_share:
            continue
        out.append(
            _disposition_exception(
                world,
                f"P2:EXCESS:{pos.product_id}",
                pos.product_id,
                pos.net,
                f"{pos.name} is long {fmt_lbs(pos.net)} ({fmt_pct(share)} of availability)",
                "Long beyond the excess line with no open RFQ to absorb it.",
                _why(
                    "P2",
                    [
                        ("Available", fmt_lbs(pos.available)),
                        ("Open commitments", fmt_lbs(pos.committed)),
                        ("Net long", fmt_lbs(pos.net)),
                        ("Pipeline", fmt_lbs(pos.pipeline)),
                    ],
                    [("excess_share", fmt_pct(cfg.excess_share))],
                    "Ranked every channel by net $/lb; recommends filling the best-paying ones first. "
                    "The Business Head approves.",
                ),
            )
        )
    return out


# ---------- P3 margin floor ----------


def evaluate_margins(world: World, cfg: Thresholds) -> list[Exception_]:
    out: list[Exception_] = []
    for c in sorted(world.contracts.values(), key=lambda c: c.id):
        if c.open_lbs <= 0:
            continue
        cost = world.cost_basis[c.product_id]
        gc = c.price - cost
        if gc >= cfg.margin_floor:
            continue
        gap = q_money((cfg.margin_floor - gc) * c.open_lbs)
        market = world.market_price[c.product_id]
        out.append(
            Exception_(
                key=f"P3:{c.id}",
                rule_id="P3",
                mode=RULES["P3"].mode,
                title=f"{c.id} {c.customer} at {fmt_price(gc)}/lb gross contribution",
                subject=c.product_id,
                severity=gap,
                summary=(
                    f"{fmt_lbs(c.open_lbs)} open at {fmt_price(c.price)}/lb against a cost basis of "
                    f"{fmt_price(cost)}/lb. {fmt_money(gap)} below the floor on the open volume; "
                    f"market is {fmt_price(market)}/lb."
                ),
                why=_why(
                    "P3",
                    [
                        ("Contract price", fmt_price(c.price)),
                        ("Cost basis", fmt_price(cost)),
                        ("Gross contribution", fmt_price(gc)),
                        ("Open lbs", fmt_lbs(c.open_lbs)),
                    ],
                    [("margin_floor", fmt_price(cfg.margin_floor))],
                    "Below the floor. A judgment call (customer relationship, price review timing).",
                ),
                options=(
                    Option(
                        "HOLD",
                        "Ship as contracted",
                        f"Keep the commitment; GC {fmt_money(q_money(gc * c.open_lbs))} on the open volume.",
                        c.open_lbs,
                        None,
                    ),
                    Option(
                        "REVIEW",
                        "Raise at the next price review",
                        "Bring cost-basis and market facts to the customer at the next window.",
                        c.open_lbs,
                        None,
                    ),
                    Option(
                        "ALLOCATE",
                        "Fill from the lowest-cost pool",
                        "Ask planning to ship it from the lowest-cost lots in the pool to protect contribution.",
                        c.open_lbs,
                        None,
                    ),
                ),
                facts={"price": str(c.price), "cost": str(cost), "open": str(c.open_lbs)},
            )
        )
    return out


def evaluate(world: World, cfg: Thresholds) -> list[Exception_]:
    book = positions(world, cfg)
    items = evaluate_shorts(world, cfg, book) + evaluate_inventory(world, cfg, book) + evaluate_margins(world, cfg)
    return sorted(items, key=lambda e: (e.rule_id, -e.severity, e.key))


# ---------- P4 yield shift (event-driven) ----------


@dataclass(frozen=True)
class YieldShift:
    title: str
    lines: tuple[tuple[str, str, str], ...]  # (label, before, after)
    opened: tuple[str, ...]
    closed: tuple[str, ...]
    why: WhyFlagged


def evaluate_yield_shift(before: World, after: World, cfg: Thresholds) -> YieldShift | None:
    """Fires when any variety's whole yield moves by at least cfg.yield_shift."""
    yb = {v.variety: v for v in yield_view(before)}
    ya = {v.variety: v for v in yield_view(after)}
    moved = [
        (v, yb[v].whole_yield, ya[v].whole_yield)
        for v in ya
        if v in yb and abs(ya[v].whole_yield - yb[v].whole_yield) >= cfg.yield_shift
    ]
    if not moved:
        return None
    deltas = compare_books(positions(before, cfg), positions(after, cfg))
    lines = [(f"{v} whole yield", fmt_pct(b), fmt_pct(a)) for v, b, a in moved]
    lines += [
        (d.name, fmt_lbs(d.net_before, signed=True), fmt_lbs(d.net_after, signed=True)) for d in deltas if d.delta != 0
    ]
    opened = tuple(d.name for d in deltas if d.flipped == "opened")
    closed = tuple(d.name for d in deltas if d.flipped == "closed")
    shift = ", ".join(f"{v} {fmt_pts(a - b)}" for v, b, a in moved)
    return YieldShift(
        title=f"Yield shift: {shift}. Position recomputed.",
        lines=tuple(lines),
        opened=opened,
        closed=closed,
        why=_why(
            "P4",
            [(f"{v} whole yield", f"{fmt_pct(b)} → {fmt_pct(a)}") for v, b, a in moved],
            [("yield_shift", fmt_pts(cfg.yield_shift, signed=False))],
            "Recomputed automatically. "
            + (f"Newly short: {', '.join(opened)}. " if opened else "")
            + (f"Short closed: {', '.join(closed)}." if closed else ""),
        ),
    )
