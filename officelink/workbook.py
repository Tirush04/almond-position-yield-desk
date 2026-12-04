"""The Position Workbook: download the desk as Excel, edit the yellow cells, upload it back.

Only yellow cells are read. Every difference from the live desk becomes one edit, and the whole
upload is applied all-or-nothing through the same engine calls the web forms use.
"""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from core.config import Thresholds
from core.formulas import d
from core.models import World
from core.position import positions

YELLOW = PatternFill("solid", fgColor="FFF2CC")
HEAD = PatternFill("solid", fgColor="18352D")
HEAD_FONT = Font(color="FFFFFF", bold=True)
MAX_UPLOAD = 2 * 1024 * 1024

Change = tuple[str, str, str, Any]


class WorkbookError(ValueError):
    pass


def _header(ws: Any, cols: list[str], widths: list[int]) -> None:
    ws.append(cols)
    for i, w in enumerate(widths, start=1):
        cell = ws.cell(row=1, column=i)
        cell.fill = HEAD
        cell.font = HEAD_FONT
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"


def build(world: World, cfg: Thresholds) -> bytes:
    wb = Workbook()
    readme = wb.active
    readme.title = "Read me"
    for line in [
        ["Almond Position & Yield Desk · Position Workbook"],
        ["Illustrative prototype · fictional data · no ofi information"],
        [f"As of {world.as_of:%d %b %Y}"],
        [],
        ["Change any YELLOW cell, save, and upload the file on the Workbook page."],
        ["Percentages can be typed as 8%, 8 or 0.08. Everything else on the sheets is read-only."],
        ["The upload is all-or-nothing: one bad cell refuses the whole file, with the reason."],
    ]:
        readme.append(line)
    readme["A1"].font = Font(bold=True, size=14)
    readme.column_dimensions["A"].width = 90

    sorter = wb.create_sheet("Sorter")
    sorter["A1"], sorter["B1"] = "Active reject re-sort", world.active_sorter
    sorter["A1"].font = Font(bold=True)
    sorter["B1"].fill = YELLOW
    sorter.append([])
    sorter.append(["Sorter ID", "Name", "Recovery of good wholes in reject", "Capex $"])
    for c in range(1, 5):
        sorter.cell(row=3, column=c).fill = HEAD
        sorter.cell(row=3, column=c).font = HEAD_FONT
    for s in world.sorters.values():
        sorter.append([s.id, s.name, float(s.recovery), float(s.capex)])
        sorter.cell(row=sorter.max_row, column=3).number_format = "0.0%"
        sorter.cell(row=sorter.max_row, column=4).number_format = "$#,##0"
    last = sorter.max_row
    dv = DataValidation(type="list", formula1=f"=$A$4:$A${last}", allow_blank=False)
    sorter.add_data_validation(dv)
    dv.add("B1")
    for col, w in zip("ABCD", (24, 34, 30, 14), strict=True):
        sorter.column_dimensions[col].width = w

    ys = wb.create_sheet("Yields")
    _header(
        ys,
        ["Variety", "Unsorted meats (lbs)", "Reject rate", "Good wholes in reject", "Whole yield (formula)"],
        [14, 22, 14, 22, 22],
    )
    for i, vy in enumerate(world.yields.values(), start=2):
        ys.append([vy.variety, float(vy.unsorted_lbs), float(vy.reject_rate), float(vy.good_in_reject)])
        ys.cell(row=i, column=5, value=f"=(1-C{i})+C{i}*D{i}*VLOOKUP(Sorter!$B$1,Sorter!$A$4:$C${last},3,FALSE)")
        ys.cell(row=i, column=2).number_format = "#,##0"
        for col in (3, 4, 5):
            ys.cell(row=i, column=col).number_format = "0.0%"
        for col in (2, 3, 4):
            ys.cell(row=i, column=col).fill = YELLOW

    cs = wb.create_sheet("Contracts")
    _header(
        cs,
        [
            "Contract",
            "Customer",
            "Product",
            "Ship month",
            "Contract lbs",
            "Shipped lbs",
            "Price $/lb",
            "Open lbs (formula)",
            "Accepts substitute",
        ],
        [10, 24, 10, 12, 14, 14, 12, 18, 18],
    )
    for i, c in enumerate(sorted(world.contracts.values(), key=lambda c: c.id), start=2):
        cs.append(
            [
                c.id,
                c.customer,
                c.product_id,
                c.ship_month.strftime("%b %Y"),
                float(c.lbs),
                float(c.shipped_lbs),
                float(c.price),
                f"=E{i}-F{i}",
                "Yes" if c.accepts_substitute else "No",
            ]
        )
        for col in (5, 6, 8):
            cs.cell(row=i, column=col).number_format = "#,##0"
        cs.cell(row=i, column=7).number_format = "$0.00"
        for col in (5, 6, 7):
            cs.cell(row=i, column=col).fill = YELLOW

    ms = wb.create_sheet("Market")
    _header(ms, ["Product", "Name", "Market $/lb", "Cost basis $/lb"], [10, 38, 14, 16])
    for i, p in enumerate(world.products.values(), start=2):
        ms.append([p.id, p.name, float(world.market_price[p.id]), float(world.cost_basis[p.id])])
        ms.cell(row=i, column=3).fill = YELLOW
        ms.cell(row=i, column=3).number_format = "$0.00"
        ms.cell(row=i, column=4).number_format = "$0.00"

    ps = wb.create_sheet("Position")
    _header(
        ps,
        ["Product", "Name", "On hand", "Projected", "Available", "Committed", "Net", "Pipeline", "Status"],
        [10, 34, 12, 12, 12, 12, 12, 12, 10],
    )
    for i, pos in enumerate(positions(world, cfg).values(), start=2):
        ps.append(
            [
                pos.product_id,
                pos.name,
                float(pos.on_hand),
                float(pos.projected),
                float(pos.available),
                float(pos.committed),
                float(pos.net),
                float(pos.pipeline),
                pos.status,
            ]
        )
        for col in range(3, 9):
            ps.cell(row=i, column=col).number_format = "#,##0;[Red]-#,##0"
    ps.append([])
    ps.append(["Snapshot at download. It does not recalculate in Excel; upload to see the new position."])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _num(value: Any, where: str) -> Decimal:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise WorkbookError(f"{where}: the cell is empty.")
    if isinstance(value, float):
        value = repr(round(value, 6))
    try:
        return d(value)
    except ValueError as exc:
        raise WorkbookError(f"{where}: '{value}' is not a number.") from exc


def _pct(value: Any, where: str) -> Decimal:
    if isinstance(value, str):
        value = value.strip().rstrip("%")
        num = _num(value, where)
        return num / 100 if num > 1 else num
    num = _num(value, where)
    return num / 100 if num > 1 else num


def diff(world: World, data: bytes) -> list[Change]:
    """Read an uploaded workbook and return the edits it implies. Raises WorkbookError on bad input."""
    if len(data) > MAX_UPLOAD:
        raise WorkbookError("That file is larger than 2 MB. Upload the Position Workbook you downloaded.")
    try:
        wb = load_workbook(BytesIO(data), data_only=False, read_only=False)
    except Exception as exc:  # openpyxl raises many types for a non-xlsx file
        raise WorkbookError("That is not an .xlsx file this desk can read.") from exc
    for name in ("Sorter", "Yields", "Contracts", "Market"):
        if name not in wb.sheetnames:
            raise WorkbookError(f"Sheet '{name}' is missing. Upload the Position Workbook you downloaded.")
    changes: list[Change] = []

    active = str(wb["Sorter"]["B1"].value or "").strip()
    if active not in world.sorters:
        raise WorkbookError(f"Sorter!B1: '{active}' is not a sorter ID ({', '.join(world.sorters)}).")
    if active != world.active_sorter:
        changes.append(("sorter", active, "active", active))

    seen: set[str] = set()
    for row in wb["Yields"].iter_rows(min_row=2, max_col=4, values_only=True):
        variety = str(row[0] or "").strip()
        if not variety:
            continue
        vy = world.yields.get(variety)
        if vy is None:
            raise WorkbookError(f"Yields: unknown variety '{variety}'. Varieties cannot be added here.")
        seen.add(variety)
        unsorted = _num(row[1], f"Yields {variety} unsorted lbs")
        reject = _pct(row[2], f"Yields {variety} reject rate")
        good = _pct(row[3], f"Yields {variety} good wholes in reject")
        if unsorted != vy.unsorted_lbs:
            changes.append(("yield", variety, "unsorted_lbs", unsorted))
        if reject != vy.reject_rate:
            changes.append(("yield", variety, "reject_rate", reject))
        if good != vy.good_in_reject:
            changes.append(("yield", variety, "good_in_reject", good))
    missing = set(world.yields) - seen
    if missing:
        raise WorkbookError(f"Yields: rows missing for {', '.join(sorted(missing))}.")

    for row in wb["Contracts"].iter_rows(min_row=2, max_col=7, values_only=True):
        cid = str(row[0] or "").strip()
        if not cid:
            continue
        c = world.contracts.get(cid)
        if c is None:
            raise WorkbookError(f"Contracts: unknown contract '{cid}'. New contracts are entered in the ERP, not here.")
        lbs = _num(row[4], f"Contracts {cid} contract lbs")
        shipped = _num(row[5], f"Contracts {cid} shipped lbs")
        price = _num(row[6], f"Contracts {cid} price")
        if lbs != c.lbs:
            changes.append(("contract", cid, "lbs", lbs))
        if shipped != c.shipped_lbs:
            changes.append(("contract", cid, "shipped_lbs", shipped))
        if price != c.price:
            changes.append(("contract", cid, "price", price))

    for row in wb["Market"].iter_rows(min_row=2, max_col=3, values_only=True):
        pid = str(row[0] or "").strip()
        if not pid:
            continue
        if pid not in world.products:
            raise WorkbookError(f"Market: unknown product '{pid}'.")
        price = _num(row[2], f"Market {pid} price")
        if price != world.market_price[pid]:
            changes.append(("market", pid, "price", price))

    # A raised contract lbs must land before a raised shipped lbs, or the shipped<=lbs check trips.
    order = {"sorter": 0, "yield": 1, "market": 2, "contract": 3}
    field_order = {"lbs": 0, "shipped_lbs": 1, "price": 2}
    changes.sort(key=lambda c: (order[c[0]], c[1], field_order.get(c[2], 9)))
    return changes
