"""S&OP pre-read as a Word document: one page the Business Head can read before the review."""

from __future__ import annotations

from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from app.engine import Snapshot, role_label
from core.config import Thresholds
from core.formulas import fmt_klbs, fmt_lbs, fmt_money
from core.yieldlever import case_pair, sorter_case

FOREST = RGBColor(0x18, 0x35, 0x2D)


def _table(doc: Document, header: list[str], rows: list[list[str]]) -> None:  # type: ignore[valid-type]
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Light Grid Accent 1"
    for i, h in enumerate(header):
        t.rows[0].cells[i].text = h
    for r in rows:
        cells = t.add_row().cells
        for i, v in enumerate(r):
            cells[i].text = v
    for row in t.rows:
        for cell in row.cells:
            for p in cell.paragraphs:
                for run in p.runs:
                    run.font.size = Pt(9)


def build(snap: Snapshot, cfg: Thresholds) -> bytes:
    w = snap.world
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)

    h = doc.add_heading("S&OP pre-read · Almond position", level=1)
    for run in h.runs:
        run.font.color.rgb = FOREST
    meta = doc.add_paragraph(
        f"As of {w.as_of:%d %b %Y} · Prepared by the Commercial Director for the Business Head – Nuts"
    )
    meta.runs[0].italic = True

    t = snap.totals
    need = [it for it in snap.items if it.needs_action]
    doc.add_heading("Headline", level=2)
    doc.add_paragraph(
        f"{t.shorts} product(s) short, {fmt_lbs(t.uncovered)} uncovered "
        f"({fmt_money(t.cover_cost)} to cover at market). {fmt_lbs(t.aging_lbs)} past "
        f"{cfg.aging_days} days. {len(need)} decision(s) needed today."
    )

    doc.add_heading("Position by product", level=2)
    _table(
        doc,
        ["Product", "Available", "Committed", "Net", "Pipeline", "Status"],
        [
            [
                p.name,
                fmt_klbs(p.available),
                fmt_klbs(p.committed),
                fmt_klbs(p.net, signed=True),
                fmt_klbs(p.pipeline),
                p.status,
            ]
            for p in snap.book.values()
        ],
    )

    doc.add_heading("Decisions needed", level=2)
    if not need:
        doc.add_paragraph("None. Every exception has a decision on record.")
    for it in need:
        e = it.exc
        p = doc.add_paragraph(style="List Number")
        p.add_run(f"{e.title}. ").bold = True
        p.add_run(e.summary)
        if it.status == "RECOMMENDED" and it.decision:
            doc.add_paragraph(
                f"Recommended by the Commercial Director: {it.decision.option_label}. Awaiting approval.",
                style="List Bullet 2",
            )
        for o in e.options[:4]:
            tag = " (recommended)" if e.recommended == o.id else ""
            doc.add_paragraph(f"{o.label}{tag}: {o.detail}", style="List Bullet 2")

    doc.add_heading("Plant partnership: reject re-sort case", level=2)
    pair = case_pair(w)
    if pair:
        base, pilot = pair
        case = sorter_case(w, cfg, pilot, base)
        pb = f"{case.payback_months} months" if case.payback_months is not None else "does not pay back"
        doc.add_paragraph(
            f"{w.sorters[pilot].name} vs {w.sorters[base].name}: {fmt_lbs(case.annual_recovered_lbs)} more whole "
            f"kernels a season, worth {fmt_money(case.annual_value)} in gross contribution. Capex "
            f"{fmt_money(case.capex)}, payback {pb}. On the meats still to sort this season: "
            f"{fmt_lbs(case.season_recovered_lbs)}, {fmt_money(case.season_value)}."
        )
        flips = [dl for dl in case.deltas if dl.flipped]
        if flips:
            doc.add_paragraph("Position effect: " + "; ".join(f"{dl.name} short {dl.flipped}" for dl in flips) + ".")

    decided = [it for it in snap.items if it.decision and not it.needs_action]
    doc.add_heading("Decision log", level=2)
    if not decided:
        doc.add_paragraph("No decisions recorded yet.")
    for it in decided:
        dec = it.decision
        if dec is None:
            continue
        doc.add_paragraph(
            f"{dec.at:%d %b %H:%M} · {role_label(dec.role)} · {dec.status.title()}: {it.exc.title} → {dec.option_label or '—'}"
            + (f" ({dec.note})" if dec.note else ""),
            style="List Bullet",
        )

    foot = doc.add_paragraph(
        "Illustrative prototype · fictional data · no ofi information · built by Tirush Kumar Dixit"
    )
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    foot.runs[0].font.size = Pt(8)
    foot.runs[0].italic = True

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()
