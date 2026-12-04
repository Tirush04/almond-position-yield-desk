"""The desk's in-memory state: the current world, decisions, the change feed and the audit log.

Every edit swaps in a new World snapshot, recomputes the book, runs P4 on the before/after pair
and records what opened or closed. Decisions are tied to an exception's fingerprint: if the facts
behind an exception change after someone decided, it shows as reopened instead of silently
carrying the old decision.
"""

from __future__ import annotations

import dataclasses
import threading
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from core.config import RULES, Thresholds
from core.formulas import d, fmt_lbs
from core.models import Mode, Role, World
from core.position import BookTotals, ProductPosition, positions, totals
from core.rules import Exception_, YieldShift, evaluate, evaluate_yield_shift
from data.seed import build_world

MAX_NOTE = 300


class EngineError(Exception):
    """Base for errors the UI shows as a plain message."""


class NotFound(EngineError):
    pass


class NotAllowed(EngineError):
    pass


class Invalid(EngineError):
    pass


@dataclass
class Decision:
    key: str
    fingerprint: str
    status: str  # DECIDED | RECOMMENDED | APPROVED | REJECTED
    option_id: str | None
    option_label: str | None
    role: Role
    at: datetime
    note: str = ""


@dataclass(frozen=True)
class ChangeEntry:
    seq: int
    at: datetime
    actor: str
    what: str
    lines: tuple[tuple[str, str, str], ...]
    shift: YieldShift | None
    opened: tuple[str, ...]
    closed: tuple[str, ...]


@dataclass(frozen=True)
class AuditEntry:
    seq: int
    at: datetime
    actor: str
    action: str
    detail: str


@dataclass(frozen=True)
class ItemView:
    exc: Exception_
    status: str  # OPEN | REOPENED | DECIDED | RECOMMENDED | APPROVED | REJECTED | AUTO
    decision: Decision | None

    @property
    def needs_action(self) -> bool:
        return self.status in {"OPEN", "REOPENED", "RECOMMENDED"}


@dataclass(frozen=True)
class Snapshot:
    world: World
    book: dict[str, ProductPosition]
    totals: BookTotals
    items: list[ItemView]


# Bounds for edits: wide enough for any real season, tight enough to refuse typos.
BOUNDS: dict[str, tuple[Decimal, Decimal]] = {
    "unsorted_lbs": (Decimal("0"), Decimal("100000000")),
    "reject_rate": (Decimal("0"), Decimal("0.5")),
    "good_in_reject": (Decimal("0"), Decimal("1")),
    "recovery": (Decimal("0"), Decimal("1")),
    "price": (Decimal("0"), Decimal("20")),
    "lbs": (Decimal("0"), Decimal("100000000")),
    "capex": (Decimal("0"), Decimal("100000000")),
}


def bounded(kind: str, raw: object, label: str) -> Decimal:
    try:
        value = d(raw)
    except ValueError as exc:
        raise Invalid(f"{label}: '{raw}' is not a number.") from exc
    lo, hi = BOUNDS[kind]
    if value < lo or value > hi:
        raise Invalid(f"{label}: {value} is outside {lo}–{hi}.")
    return value


def pct_input(raw: object, label: str, kind: str) -> Decimal:
    """Accept 8, 8%, or 0.08 for eight percent."""
    text = str(raw).strip().rstrip("%").strip()
    try:
        value = d(text)
    except ValueError as exc:
        raise Invalid(f"{label}: '{raw}' is not a number.") from exc
    if value > 1:
        value = value / Decimal(100)
    return bounded(kind, value, label)


class Engine:
    def __init__(self, as_of: date | None = None, cfg: Thresholds | None = None) -> None:
        self._lock = threading.RLock()
        self._as_of = as_of
        self.cfg = cfg or Thresholds()
        self.reset(actor="system")

    # ---------- state ----------

    def reset(self, actor: str = "user") -> None:
        with self._lock:
            self.world: World = build_world(self._as_of)
            self.decisions: dict[str, Decision] = {}
            self.feed: list[ChangeEntry] = []
            self.audit: list[AuditEntry] = []
            self._seq = 0
            self._log(actor, "reset", "Demo reset to the seed season.")

    def _now(self) -> datetime:
        return datetime.now().replace(microsecond=0)

    def _next(self) -> int:
        self._seq += 1
        return self._seq

    def _log(self, actor: str, action: str, detail: str) -> None:
        self.audit.append(AuditEntry(self._next(), self._now(), actor, action, detail))

    def snapshot(self) -> Snapshot:
        with self._lock:
            book = positions(self.world, self.cfg)
            items = [self._view(e) for e in evaluate(self.world, self.cfg)]
            return Snapshot(self.world, book, totals(book), items)

    def _view(self, exc: Exception_) -> ItemView:
        if exc.mode is Mode.AUTO_RULE:
            return ItemView(exc, "AUTO", None)
        dec = self.decisions.get(exc.key)
        if dec is None:
            return ItemView(exc, "OPEN", None)
        if dec.fingerprint != exc.fingerprint:
            return ItemView(exc, "REOPENED", dec)
        return ItemView(exc, dec.status, dec)

    def item(self, key: str) -> ItemView:
        for it in self.snapshot().items:
            if it.exc.key == key:
                return it
        raise NotFound(f"No open exception {key}. It may have cleared after a change.")

    # ---------- edits ----------

    def _apply(self, new_world: World, actor: str, what: str) -> ChangeEntry:
        with self._lock:
            before_world = self.world
            before_keys = {e.key for e in evaluate(before_world, self.cfg)}
            before_book = positions(before_world, self.cfg)
            self.world = new_world
            after_keys = {e.key for e in evaluate(new_world, self.cfg)}
            after_book = positions(new_world, self.cfg)
            lines = tuple(
                (b.name, fmt_lbs(b.net, signed=True), fmt_lbs(after_book[pid].net, signed=True))
                for pid, b in before_book.items()
                if b.net != after_book[pid].net
            )
            entry = ChangeEntry(
                seq=self._next(),
                at=self._now(),
                actor=actor,
                what=what,
                lines=lines,
                shift=evaluate_yield_shift(before_world, new_world, self.cfg),
                opened=tuple(sorted(after_keys - before_keys)),
                closed=tuple(sorted(before_keys - after_keys)),
            )
            self.feed.append(entry)
            self._log(actor, "edit", what)
            if entry.shift is not None:
                self._log("rule P4", "auto", entry.shift.title)
            return entry

    def set_yield(self, variety: str, field_name: str, raw: object, actor: str) -> ChangeEntry:
        with self._lock:
            vy = self.world.yields.get(variety)
            if vy is None:
                raise NotFound(f"Unknown variety {variety}.")
            if field_name == "unsorted_lbs":
                value = bounded("unsorted_lbs", raw, f"{variety} unsorted lbs")
                shown = fmt_lbs(value)
            elif field_name in ("reject_rate", "good_in_reject"):
                value = pct_input(raw, f"{variety} {field_name.replace('_', ' ')}", field_name)
                shown = f"{(value * 100).normalize():f}%"
            else:
                raise Invalid(f"Field {field_name} cannot be edited.")
            old = getattr(vy, field_name)
            if old == value:
                raise Invalid("No change: that is already the value.")
            yields = dict(self.world.yields)
            yields[variety] = dataclasses.replace(vy, **{field_name: value})
            return self._apply(
                self.world.with_changes(yields=yields),
                actor,
                f"{variety} {field_name.replace('_', ' ')} set to {shown}",
            )

    def set_sorter(self, sorter_id: str, actor: str) -> ChangeEntry:
        with self._lock:
            if sorter_id not in self.world.sorters:
                raise NotFound(f"Unknown sorter {sorter_id}.")
            if sorter_id == self.world.active_sorter:
                raise Invalid("That sorter is already the active one.")
            name = self.world.sorters[sorter_id].name
            return self._apply(
                self.world.with_changes(active_sorter=sorter_id), actor, f"Reject re-sort switched to {name}"
            )

    def set_contract(self, contract_id: str, field_name: str, raw: object, actor: str) -> ChangeEntry:
        with self._lock:
            c = self.world.contracts.get(contract_id)
            if c is None:
                raise NotFound(f"Unknown contract {contract_id}.")
            if field_name == "price":
                value = bounded("price", raw, f"{contract_id} price")
            elif field_name in ("lbs", "shipped_lbs"):
                value = bounded("lbs", raw, f"{contract_id} {field_name.replace('_', ' ')}")
            else:
                raise Invalid(f"Field {field_name} cannot be edited.")
            new = dataclasses.replace(c, **{field_name: value})
            if new.shipped_lbs > new.lbs:
                raise Invalid(f"{contract_id}: shipped lbs cannot exceed contracted lbs.")
            if getattr(c, field_name) == value:
                raise Invalid("No change: that is already the value.")
            contracts = dict(self.world.contracts)
            contracts[contract_id] = new
            return self._apply(
                self.world.with_changes(contracts=contracts),
                actor,
                f"{contract_id} {field_name.replace('_', ' ')} set to {value}",
            )

    def set_market(self, product_id: str, raw: object, actor: str) -> ChangeEntry:
        with self._lock:
            if product_id not in self.world.products:
                raise NotFound(f"Unknown product {product_id}.")
            value = bounded("price", raw, f"{product_id} market price")
            if self.world.market_price[product_id] == value:
                raise Invalid("No change: that is already the value.")
            market = dict(self.world.market_price)
            market[product_id] = value
            return self._apply(
                self.world.with_changes(market_price=market), actor, f"{product_id} market price set to ${value}/lb"
            )

    def apply_batch(self, changes: list[tuple[str, str, str, object]], actor: str) -> list[str]:
        """Apply (kind, id, field, value) edits all-or-nothing. Returns a line per applied change.

        Validation runs against a scratch engine first so a bad cell refuses the whole upload.
        """
        with self._lock:
            scratch = Engine(self._as_of, self.cfg)
            scratch.world = self.world
            for change in changes:
                scratch._dispatch(*change, actor=actor)
            applied = []
            for change in changes:
                entry = self._dispatch(*change, actor=actor)
                applied.append(entry.what)
            return applied

    def _dispatch(self, kind: str, ident: str, field_name: str, value: object, actor: str) -> ChangeEntry:
        if kind == "yield":
            return self.set_yield(ident, field_name, value, actor)
        if kind == "contract":
            return self.set_contract(ident, field_name, value, actor)
        if kind == "market":
            return self.set_market(ident, value, actor)
        if kind == "sorter":
            return self.set_sorter(ident, actor)
        raise Invalid(f"Unknown change kind {kind}.")

    # ---------- decisions ----------

    def act(self, key: str, action: str, role: Role, option_id: str | None, note: str = "") -> Decision:
        with self._lock:
            it = self.item(key)
            exc = it.exc
            note = note.strip()[:MAX_NOTE]
            rule = RULES[exc.rule_id]
            if role not in (Role.COMMERCIAL, Role.BUSINESS_HEAD):
                raise NotAllowed("Only the Commercial Director or the Business Head can act on exceptions.")
            if exc.mode is Mode.AUTO_RULE:
                raise NotAllowed("This rule handles itself.")
            opt = None
            if option_id:
                opt = next((o for o in exc.options if o.id == option_id), None)
                if opt is None:
                    raise Invalid("That option is not on this exception.")
            current = it.status
            if exc.mode is Mode.INFORM_DECIDE:
                if action != "decide":
                    raise NotAllowed(f"{rule.name} is a judgment call: record a decision.")
                if opt is None:
                    raise Invalid("Pick an option to record a decision.")
                status = "DECIDED"
            else:  # RECOMMEND_APPROVE
                if action == "recommend":
                    if role is not Role.COMMERCIAL:
                        raise NotAllowed("The Commercial Director recommends; the Business Head approves.")
                    if opt is None:
                        raise Invalid("Pick an option to recommend.")
                    status = "RECOMMENDED"
                elif action in ("approve", "reject"):
                    if role is not Role.BUSINESS_HEAD:
                        raise NotAllowed("Only the Business Head can approve or reject.")
                    if current in ("APPROVED", "REJECTED"):
                        raise NotAllowed("Already handled.")
                    if opt is None:
                        prior = it.decision.option_id if it.decision and current == "RECOMMENDED" else exc.recommended
                        opt = next((o for o in exc.options if o.id == prior), None)
                    status = "APPROVED" if action == "approve" else "REJECTED"
                else:
                    raise NotAllowed(f"Unknown action {action}.")
            dec = Decision(
                key=key,
                fingerprint=exc.fingerprint,
                status=status,
                option_id=opt.id if opt else None,
                option_label=opt.label if opt else None,
                role=role,
                at=self._now(),
                note=note,
            )
            self.decisions[key] = dec
            self._log(
                role_label(role),
                status.lower(),
                f"{exc.title} → {opt.label if opt else '(no option)'}" + (f" · note: {note}" if note else ""),
            )
            return dec


ROLE_LABELS = {
    Role.COMMERCIAL: "Commercial Director",
    Role.BUSINESS_HEAD: "Business Head – Nuts",
    Role.PLANT: "Plant Manager",
}


def role_label(role: Role) -> str:
    return ROLE_LABELS[role]


def parse_role(raw: Any) -> Role:
    try:
        return Role(str(raw))
    except ValueError:
        return Role.COMMERCIAL
