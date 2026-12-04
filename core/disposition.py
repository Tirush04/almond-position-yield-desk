"""Rank the ways to move a block of excess or aging product, by net $/lb and total value.

net $/lb  = realised price - incremental cost (freight, rework, conversion)
GC $/lb   = net $/lb - cost basis
A channel whose capacity is below the lbs to move is still shown, but ranked after the ones that
can take it all, and its total only counts the lbs it can take.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from core.formulas import ZERO, q_money
from core.models import Channel, World


@dataclass(frozen=True)
class ChannelOption:
    channel_id: str
    name: str
    price: Decimal
    net_per_lb: Decimal
    gc_per_lb: Decimal
    lbs: Decimal  # lbs this channel can take
    total_net: Decimal
    feasible: bool  # takes the whole block
    lead_days: int


def channel_price(world: World, channel: Channel, product_id: str) -> Decimal | None:
    if channel.basis == "market":
        return world.market_price[product_id] * channel.price_factor
    if channel.basis == "fixed":
        return channel.price_factor
    deals = [p for p in world.pipeline.values() if p.product_id == product_id]
    if not deals:
        return None
    total = sum((p.lbs for p in deals), ZERO)
    return sum((p.target_price * p.lbs for p in deals), ZERO) / total


def channel_capacity(world: World, channel: Channel, product_id: str) -> Decimal:
    if channel.basis == "pipeline":
        return sum((p.lbs for p in world.pipeline.values() if p.product_id == product_id), ZERO)
    return channel.capacity_lbs


def rank(world: World, product_id: str, lbs: Decimal) -> list[ChannelOption]:
    options: list[ChannelOption] = []
    kind = world.products[product_id].kind
    for ch in world.channels.values():
        if kind not in ch.kinds:
            continue
        price = channel_price(world, ch, product_id)
        if price is None:
            continue
        cap = channel_capacity(world, ch, product_id)
        if cap <= 0:
            continue
        take = min(lbs, cap)
        net = q_money(price - ch.incremental_cost)
        options.append(
            ChannelOption(
                channel_id=ch.id,
                name=ch.name,
                price=q_money(price),
                net_per_lb=net,
                gc_per_lb=q_money(net - world.cost_basis[product_id]),
                lbs=take,
                total_net=q_money(net * take),
                feasible=cap >= lbs,
                lead_days=ch.lead_days,
            )
        )
    options.sort(key=lambda o: (not o.feasible, -o.net_per_lb, o.lead_days, o.channel_id))
    return options


@dataclass(frozen=True)
class Allocation:
    channel_id: str
    name: str
    lbs: Decimal
    net_per_lb: Decimal
    total_net: Decimal


def allocate(world: World, product_id: str, lbs: Decimal) -> list[Allocation]:
    """Fill the best-paying channels first, up to each channel's capacity.

    Always at least as good as the best single channel that can take the whole block, because
    that channel is in the list and only a higher-paying one is filled before it.
    """
    by_value = sorted(rank(world, product_id, lbs), key=lambda o: (-o.net_per_lb, o.lead_days, o.channel_id))
    left = lbs
    plan: list[Allocation] = []
    for opt in by_value:
        if left <= 0:
            break
        take = min(left, opt.lbs)
        plan.append(Allocation(opt.channel_id, opt.name, take, opt.net_per_lb, q_money(take * opt.net_per_lb)))
        left -= take
    return plan
