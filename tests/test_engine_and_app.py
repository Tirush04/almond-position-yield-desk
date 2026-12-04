"""Engine state machine, Excel round trip, Word pre-read, and the HTTP layer."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal as D
from io import BytesIO

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.engine import Engine, Invalid, NotAllowed, NotFound
from app.main import create_app
from core.models import Role
from officelink import preread, workbook

AS_OF = date(2026, 12, 2)


@pytest.fixture
def engine():
    return Engine(AS_OF)


def statuses(engine):
    return {it.exc.key: it.status for it in engine.snapshot().items}


# ---------- engine ----------


def test_recommend_then_approve(engine):
    engine.act("P2:L25-CA-01", "recommend", Role.COMMERCIAL, "PLAN")
    assert statuses(engine)["P2:L25-CA-01"] == "RECOMMENDED"
    dec = engine.act("P2:L25-CA-01", "approve", Role.BUSINESS_HEAD, None)
    assert dec.status == "APPROVED"
    assert dec.option_id == "PLAN"  # approves what was recommended
    with pytest.raises(NotAllowed):
        engine.act("P2:L25-CA-01", "reject", Role.BUSINESS_HEAD, None)


def test_commercial_cannot_approve_and_plant_cannot_act(engine):
    with pytest.raises(NotAllowed):
        engine.act("P2:L25-CA-01", "approve", Role.COMMERCIAL, "PLAN")
    with pytest.raises(NotAllowed):
        engine.act("P1:MO2730", "decide", Role.PLANT, "BUY")
    with pytest.raises(NotAllowed):
        engine.act("P2:L25-CA-01", "recommend", Role.BUSINESS_HEAD, "PLAN")


def test_judgment_call_needs_an_option_and_cannot_be_approved(engine):
    with pytest.raises(Invalid):
        engine.act("P1:MO2730", "decide", Role.COMMERCIAL, None)
    with pytest.raises(NotAllowed):
        engine.act("P1:MO2730", "approve", Role.BUSINESS_HEAD, "BUY")
    with pytest.raises(Invalid):
        engine.act("P1:MO2730", "decide", Role.COMMERCIAL, "NOT-AN-OPTION")
    dec = engine.act("P1:MO2730", "decide", Role.COMMERCIAL, "SUB-CA2527", "x" * 500)
    assert dec.status == "DECIDED"
    assert len(dec.note) == 300


def test_decision_reopens_when_facts_change(engine):
    engine.act("P3:C-1005", "decide", Role.BUSINESS_HEAD, "REVIEW")
    assert statuses(engine)["P3:C-1005"] == "DECIDED"
    engine.set_contract("C-1005", "price", "2.65", "test")  # still below the floor, facts differ
    assert statuses(engine)["P3:C-1005"] == "REOPENED"


def test_exception_clears_and_feed_records_it(engine):
    entry = engine.set_contract("C-1005", "price", "2.75", "test")
    assert "P3:C-1005" in entry.closed
    with pytest.raises(NotFound):
        engine.item("P3:C-1005")


def test_sorter_switch_closes_np_short_and_logs_p4(engine):
    entry = engine.set_sorter("PILOT", "test")
    assert "P1:NP2730" in entry.closed
    assert entry.shift is not None
    assert any(a.actor == "rule P4" for a in engine.audit)
    with pytest.raises(Invalid):
        engine.set_sorter("PILOT", "test")


def test_yield_edit_accepts_percent_forms_and_refuses_bad(engine):
    entry = engine.set_yield("Nonpareil", "reject_rate", "10%", "test")
    assert engine.world.yields["Nonpareil"].reject_rate == D("0.1")
    assert entry.shift is not None
    engine.set_yield("Nonpareil", "reject_rate", "0.09", "test")
    assert engine.world.yields["Nonpareil"].reject_rate == D("0.09")
    for bad in ["abc", "60%", "-1"]:
        with pytest.raises(Invalid):
            engine.set_yield("Nonpareil", "reject_rate", bad, "test")
    with pytest.raises(NotFound):
        engine.set_yield("Pecan", "reject_rate", "5", "test")
    with pytest.raises(Invalid):
        engine.set_yield("Nonpareil", "size_split", "5", "test")


def test_contract_guards(engine):
    with pytest.raises(Invalid):
        engine.set_contract("C-1001", "shipped_lbs", "1300000", "test")  # more than contracted
    with pytest.raises(Invalid):
        engine.set_contract("C-1001", "price", "25", "test")
    with pytest.raises(NotFound):
        engine.set_contract("C-9999", "price", "2", "test")


def test_reset_restores_seed(engine):
    engine.set_sorter("PILOT", "test")
    engine.act("P3:C-1005", "decide", Role.COMMERCIAL, "HOLD")
    engine.reset()
    assert engine.world.active_sorter == "CURRENT"
    assert engine.decisions == {}
    assert engine.feed == []


# ---------- Excel ----------


def edit_workbook(engine, edits):
    wb = load_workbook(BytesIO(workbook.build(engine.world, engine.cfg)))
    for sheet, cell, value in edits:
        wb[sheet][cell] = value
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_workbook_round_trip_no_changes(engine):
    assert workbook.diff(engine.world, workbook.build(engine.world, engine.cfg)) == []


def test_workbook_edits_apply(engine):
    data = edit_workbook(engine, [("Yields", "C2", 0.10), ("Sorter", "B1", "PILOT"), ("Market", "C5", 2.60)])
    changes = workbook.diff(engine.world, data)
    assert ("sorter", "PILOT", "active", "PILOT") in changes
    applied = engine.apply_batch(changes, "test")
    assert len(applied) == 3
    assert engine.world.yields["Nonpareil"].reject_rate == D("0.1")
    assert engine.world.market_price["MO2730"] == D("2.6")


def test_workbook_bad_cell_refuses_everything(engine):
    data = edit_workbook(engine, [("Yields", "C2", 0.10), ("Contracts", "F2", 9_999_999)])  # shipped > contract
    changes = workbook.diff(engine.world, data)
    with pytest.raises(Invalid):
        engine.apply_batch(changes, "test")
    assert engine.world.yields["Nonpareil"].reject_rate == D("0.08")  # nothing applied


def test_workbook_rejects_garbage_and_unknown_rows(engine):
    with pytest.raises(workbook.WorkbookError):
        workbook.diff(engine.world, b"not a workbook")
    with pytest.raises(workbook.WorkbookError):
        workbook.diff(engine.world, edit_workbook(engine, [("Contracts", "A2", "C-0000")]))
    with pytest.raises(workbook.WorkbookError):
        workbook.diff(engine.world, edit_workbook(engine, [("Yields", "C3", "lots")]))
    with pytest.raises(workbook.WorkbookError):
        workbook.diff(engine.world, edit_workbook(engine, [("Sorter", "B1", "NOPE")]))


# ---------- Word ----------


def test_preread_contents(engine):
    engine.act("P3:C-1005", "decide", Role.BUSINESS_HEAD, "REVIEW", "raise in Feb")
    doc = Document(BytesIO(preread.build(engine.snapshot(), engine.cfg)))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "2 product(s) short, 184,500 lbs uncovered" in text
    assert "payback 11.6 months" in text
    assert "Raise at the next price review" in text
    assert "fictional data" in text


# ---------- HTTP ----------


@pytest.fixture
def client():
    return TestClient(create_app(Engine(AS_OF)))


def token(client, path="/"):
    html = client.get(path).text
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def test_pages_render(client):
    for path in [
        "/",
        "/position",
        "/yield",
        "/exceptions",
        "/workbook",
        "/audit",
        "/about",
        "/exceptions/P1%3AMO2730",
        "/exceptions/P2%3AEXCESS%3AMFG",
    ]:
        r = client.get(path)
        assert r.status_code == 200, path
        assert "fictional data" in r.text
    assert client.get("/exceptions/P9%3Anope").status_code == 404


def test_post_without_csrf_is_refused(client):
    r = client.post("/sorter", data={"sorter_id": "PILOT"})
    assert r.status_code == 200  # redirected back with a message
    assert "session expired" in r.text
    assert client.app.state.engine.world.active_sorter == "CURRENT"


def test_full_flow_over_http(client):
    t = token(client)
    client.post("/sorter", data={"sorter_id": "PILOT", "csrf": t})
    assert client.app.state.engine.world.active_sorter == "PILOT"
    r = client.post("/exceptions/P2%3AL25-CA-01/act", data={"action": "recommend", "option_id": "PLAN", "csrf": t})
    assert "Recommended" in r.text
    client.post("/role", data={"role": "business_head", "next": "/exceptions", "csrf": t})
    r = client.post("/exceptions/P2%3AL25-CA-01/act", data={"action": "approve", "csrf": t})
    assert "Approved" in r.text
    r = client.post(
        "/workbook/upload", data={"csrf": t}, files={"file": ("x.xlsx", b"junk", "application/octet-stream")}
    )
    assert "Upload refused" in r.text
    data = edit_workbook(client.app.state.engine, [("Market", "C2", 3.10)])
    r = client.post("/workbook/upload", data={"csrf": t}, files={"file": ("w.xlsx", data, "application/octet-stream")})
    assert "Applied 1 change(s)" in r.text
    assert client.get("/preread.docx").status_code == 200


def test_role_redirect_is_local_only(client):
    t = token(client)
    r = client.post("/role", data={"role": "commercial", "next": "//evil.example", "csrf": t}, follow_redirects=False)
    assert r.headers["location"] == "/"


def test_security_headers(client):
    r = client.get("/")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
