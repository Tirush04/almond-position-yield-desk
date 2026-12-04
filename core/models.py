"""Domain entities for an almond handler's commercial desk. All data is fictional.

Frozen dataclasses: every change goes through dataclasses.replace so a before/after pair can be
compared and nothing is mutated behind the engine's back.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any


class Role(StrEnum):
    COMMERCIAL = "commercial"  # Commercial Director: runs the desk, recommends
    BUSINESS_HEAD = "business_head"  # sets pricing/risk parameters, approves
    PLANT = "plant"  # Plant Manager: yield and capex partner


class Mode(StrEnum):
    AUTO_RULE = "AUTO_RULE"  # the rule handles it, people are told
    RECOMMEND_APPROVE = "RECOMMEND_APPROVE"  # the desk recommends, the Business Head approves
    INFORM_DECIDE = "INFORM_DECIDE"  # the desk lays out options, a person decides


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    variety: str
    kind: str  # "whole" | "mfg"
    substitutes: tuple[str, ...] = ()  # products that can ship in its place if the customer agrees


@dataclass(frozen=True)
class VarietyYield:
    """How a variety's unsorted meats turn into saleable product."""

    variety: str
    unsorted_lbs: Decimal  # field-run meats received, not yet through the e-sort lines
    reject_rate: Decimal  # share of sorter input that lands in the reject stream
    good_in_reject: Decimal  # share of the reject stream that is actually good whole kernels
    size_split: tuple[tuple[str, Decimal], ...]  # whole product id -> share of whole output


@dataclass(frozen=True)
class Sorter:
    id: str
    name: str
    recovery: Decimal  # share of good wholes in the reject stream that it recovers on re-sort
    capex: Decimal  # one-off cost to install (0 for the current line)


@dataclass(frozen=True)
class Lot:
    id: str
    product_id: str
    pool: str  # crop year, e.g. "2025 crop"
    lbs: Decimal
    received: date


@dataclass(frozen=True)
class Contract:
    id: str
    customer: str
    product_id: str
    lbs: Decimal
    shipped_lbs: Decimal
    price: Decimal  # $/lb
    ship_month: date  # first day of the ship month
    accepts_substitute: bool = False

    @property
    def open_lbs(self) -> Decimal:
        return self.lbs - self.shipped_lbs


@dataclass(frozen=True)
class PipelineDeal:
    """Demand that is not yet contracted (an RFQ or a customer's forecast)."""

    id: str
    customer: str
    product_id: str
    lbs: Decimal
    target_price: Decimal


@dataclass(frozen=True)
class Channel:
    """A way to move excess or aging product, valued in $/lb."""

    id: str
    name: str
    basis: str  # "market" (a share of the product's market price) | "fixed" ($/lb) | "pipeline"
    price_factor: Decimal  # for basis=market: share of market price realised; fixed: $/lb
    incremental_cost: Decimal  # $/lb (freight, rework, conversion)
    capacity_lbs: Decimal
    lead_days: int
    kinds: tuple[str, ...] = ("whole", "mfg")  # product kinds this channel can take


@dataclass(frozen=True)
class Owner:
    id: str
    name: str
    role: Role


@dataclass(frozen=True)
class World:
    """A snapshot of the business. The engine swaps whole snapshots; nothing mutates in place."""

    products: dict[str, Product]
    yields: dict[str, VarietyYield]  # keyed by variety
    sorters: dict[str, Sorter]
    active_sorter: str
    lots: dict[str, Lot]
    contracts: dict[str, Contract]
    pipeline: dict[str, PipelineDeal]
    market_price: dict[str, Decimal]  # $/lb by product
    cost_basis: dict[str, Decimal]  # $/lb by product (grower payment + processing, mock)
    channels: dict[str, Channel]
    owners: dict[str, Owner]
    annual_sorter_lbs: Decimal  # lbs through the e-sort lines in a season (for the capex case)
    as_of: date

    def with_changes(self, **changes: Any) -> World:
        return dataclasses.replace(self, **changes)

    def owner(self, role: Role) -> Owner:
        for o in self.owners.values():
            if o.role is role:
                return o
        raise LookupError(f"no owner with role {role}")
