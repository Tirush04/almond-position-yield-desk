"""Number handling. Everything is Decimal; display rounding happens only at the edge.

Money is held to 4 dp, ratios to 6 dp, pounds to whole lbs (half-even). Display: $ to 2 dp
(or $K/$M for totals), lbs with thousands separators, percentages to 1 dp.
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

ZERO = Decimal("0")
ONE = Decimal("1")


def d(value: object) -> Decimal:
    """Parse to a finite Decimal or raise ValueError (never float, never NaN/Inf)."""
    try:
        out = value if isinstance(value, Decimal) else Decimal(str(value).strip().replace(",", ""))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"not a number: {value!r}") from exc
    if not out.is_finite():
        raise ValueError(f"not a finite number: {value!r}")
    return out


def q_lbs(value: Decimal) -> Decimal:
    return value.quantize(ONE, rounding=ROUND_HALF_EVEN)


def q_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)


def q_ratio(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)


def fmt_lbs(value: Decimal, signed: bool = False) -> str:
    v = q_lbs(value)
    sign = "+" if signed and v > 0 else ""
    return f"{sign}{v:,} lbs"


def fmt_klbs(value: Decimal, signed: bool = False) -> str:
    """Compact pounds for tables: 1,234,567 -> 1,235K lbs."""
    v = (value / Decimal(1000)).quantize(ONE, rounding=ROUND_HALF_EVEN)
    sign = "+" if signed and v > 0 else ""
    return f"{sign}{v:,}K lbs"


def fmt_price(value: Decimal) -> str:
    """$/lb to 2 dp."""
    v = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
    return f"-${-v:,.2f}" if v < 0 else f"${v:,.2f}"


def fmt_money(value: Decimal, signed: bool = False) -> str:
    """Totals: $1.23M, $456K, or $789."""
    neg = value < 0
    a = -value if neg else value
    if a >= Decimal(1_000_000):
        body = f"${(a / Decimal(1_000_000)).quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN)}M"
    elif a >= Decimal(1_000):
        body = f"${(a / Decimal(1_000)).quantize(ONE, rounding=ROUND_HALF_EVEN):,}K"
    else:
        body = f"${a.quantize(ONE, rounding=ROUND_HALF_EVEN):,}"
    if neg:
        return "-" + body
    return ("+" + body) if signed and value > 0 else body


def fmt_pct(ratio: Decimal) -> str:
    return f"{(ratio * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_EVEN)}%"


def fmt_pts(ratio: Decimal, signed: bool = True) -> str:
    v = (ratio * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_EVEN)
    sign = "+" if signed and v > 0 else ""
    return f"{sign}{v} pts"


def whole_yield(reject_rate: Decimal, good_in_reject: Decimal, recovery: Decimal) -> Decimal:
    """Share of sorter input that ends up as saleable whole kernels.

    Accepted product (1 - reject_rate) plus the good wholes the sorter recovers from the reject
    stream: reject_rate * good_in_reject * recovery.
    """
    return q_ratio((ONE - reject_rate) + reject_rate * good_in_reject * recovery)


def mfg_yield(reject_rate: Decimal, good_in_reject: Decimal, recovery: Decimal) -> Decimal:
    """Share of sorter input left as manufacturing grade (everything not recovered as wholes)."""
    return q_ratio(reject_rate * (ONE - good_in_reject * recovery))


def payback_months(capex: Decimal, annual_uplift: Decimal) -> Decimal | None:
    """Months to recover capex from an annual gross-contribution uplift. None if it never pays back."""
    if annual_uplift <= 0:
        return None
    return (capex / annual_uplift * Decimal(12)).quantize(Decimal("0.1"), rounding=ROUND_HALF_EVEN)
