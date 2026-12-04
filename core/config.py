"""Thresholds and rule metadata. The Why-flagged panel reads these same values.

The Business Head sets these parameters; the desk works inside them. They are placeholders to be
tuned with real data, not findings.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from core.models import Mode, Role


@dataclass(frozen=True)
class Thresholds:
    short_min_lbs: Decimal = Decimal("20000")  # ignore shorts smaller than one truckload or so
    aging_days: int = 180  # a lot older than this is flagged for disposition
    excess_share: Decimal = Decimal("0.15")  # long by more than this share of availability
    margin_floor: Decimal = Decimal("0.25")  # minimum gross contribution, $/lb
    yield_shift: Decimal = Decimal("0.01")  # a 1-pt move in whole yield triggers a recompute note
    balanced_band: Decimal = Decimal("0.02")  # within +/-2% of availability counts as balanced


@dataclass(frozen=True)
class RuleMeta:
    id: str
    name: str
    mode: Mode
    owners: tuple[Role, ...]
    trigger: str


RULES: dict[str, RuleMeta] = {
    "P1": RuleMeta(
        "P1",
        "Short position",
        Mode.INFORM_DECIDE,
        (Role.COMMERCIAL, Role.BUSINESS_HEAD),
        "Open contract commitments exceed available product (on hand plus projected sorter output) "
        "by at least short_min_lbs.",
    ),
    "P2": RuleMeta(
        "P2",
        "Aging or excess inventory",
        Mode.RECOMMEND_APPROVE,
        (Role.COMMERCIAL, Role.BUSINESS_HEAD),
        "A lot is older than aging_days, or a product is long by more than excess_share of "
        "availability with no pipeline demand to absorb it.",
    ),
    "P3": RuleMeta(
        "P3",
        "Contract below margin floor",
        Mode.INFORM_DECIDE,
        (Role.COMMERCIAL, Role.BUSINESS_HEAD),
        "An open contract's price minus cost basis is below margin_floor ($/lb).",
    ),
    "P4": RuleMeta(
        "P4",
        "Yield shift",
        Mode.AUTO_RULE,
        (Role.COMMERCIAL, Role.PLANT),
        "A variety's whole yield moves by at least yield_shift. The position is recomputed "
        "automatically and anything that flipped short or long is listed.",
    ),
}

# Judgment calls: no configuration may turn these into an automatic action.
HUMAN_DECIDES: frozenset[str] = frozenset({"P1", "P3"})

for _rid in HUMAN_DECIDES:
    if RULES[_rid].mode is not Mode.INFORM_DECIDE:  # pragma: no cover - guards future edits
        raise RuntimeError(f"{_rid} is a judgment call and must stay INFORM_DECIDE")
