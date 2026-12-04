"""FastAPI app: the Almond Position & Yield Desk.

Run: uvicorn app.main:app --reload   (http://127.0.0.1:8000)
"""

from __future__ import annotations

import os
import secrets
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from fastapi import FastAPI, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.engine import ROLE_LABELS, Engine, EngineError, parse_role, role_label
from core.config import RULES
from core.formulas import fmt_klbs, fmt_lbs, fmt_money, fmt_pct, fmt_price, fmt_pts
from core.models import Mode, Role
from core.position import lot_age_days
from core.yieldlever import case_pair, sorter_case, yield_view
from officelink import preread, workbook

HERE = Path(__file__).parent
STATUS_LABELS = {
    "OPEN": "Needs a decision",
    "REOPENED": "Reopened: facts changed",
    "RECOMMENDED": "Recommended, awaiting approval",
    "DECIDED": "Decided",
    "APPROVED": "Approved",
    "REJECTED": "Rejected",
    "AUTO": "Handled by rule",
}
MODE_LABELS = {
    Mode.INFORM_DECIDE: "Desk informs · a person decides",
    Mode.RECOMMEND_APPROVE: "Desk recommends · Business Head approves",
    Mode.AUTO_RULE: "Rule handles it · people told",
}


def create_app(engine: Engine | None = None) -> FastAPI:
    app = FastAPI(title="Almond Position & Yield Desk", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine = engine or Engine(
        date.fromisoformat(os.environ["DESK_AS_OF"]) if os.environ.get("DESK_AS_OF") else None
    )
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    env = templates.env
    env.filters.update(
        lbs=fmt_lbs,
        slbs=lambda v: fmt_lbs(v, signed=True),
        klbs=fmt_klbs,
        sklbs=lambda v: fmt_klbs(v, signed=True),
        money=fmt_money,
        smoney=lambda v: fmt_money(v, signed=True),
        price=fmt_price,
        pct=fmt_pct,
        pctnum=lambda v: f"{(v * 100).normalize():f}",
        pts=fmt_pts,
        role_label=role_label,
        status_label=lambda s: STATUS_LABELS.get(s, s),
        mode_label=lambda m: MODE_LABELS[m],
        urlkey=lambda k: quote(k, safe=""),
    )

    def eng(request: Request) -> Engine:
        return request.app.state.engine  # type: ignore[no-any-return]

    def role_of(request: Request) -> Role:
        return parse_role(request.cookies.get("role", Role.COMMERCIAL.value))

    def render(request: Request, name: str, status_code: int = 200, **ctx: Any) -> HTMLResponse:
        token = request.cookies.get("csrf") or secrets.token_urlsafe(24)
        flash = request.cookies.get("flash")
        snap = eng(request).snapshot()
        resp = templates.TemplateResponse(
            request,
            name,
            {
                "path": request.url.path,
                "csrf": token,
                "flash": unquote(flash) if flash else None,
                "role": role_of(request),
                "roles": list(ROLE_LABELS),
                "snap": snap,
                "cfg": eng(request).cfg,
                "needs": [it for it in snap.items if it.needs_action],
                **ctx,
            },
            status_code=status_code,
        )
        resp.set_cookie("csrf", token, httponly=True, samesite="strict")
        if flash:
            resp.delete_cookie("flash")
        return resp

    def back(to: str, message: str | None = None) -> RedirectResponse:
        resp = RedirectResponse(to, status_code=303)
        if message:
            resp.set_cookie("flash", quote(message[:400]), samesite="strict")
        return resp

    def check_csrf(request: Request, token: str) -> None:
        cookie = request.cookies.get("csrf", "")
        if not cookie or not secrets.compare_digest(cookie, token):
            raise EngineError("Your session expired. Reload the page and try again.")

    def safe_next(nxt: str) -> str:
        return nxt if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt else "/"

    # ---------- pages ----------

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request) -> HTMLResponse:
        e = eng(request)
        return render(request, "home.html", feed=list(reversed(e.feed))[:5])

    @app.get("/position", response_class=HTMLResponse)
    def position(request: Request) -> HTMLResponse:
        w = eng(request).world
        lots = sorted(w.lots.values(), key=lambda lot: (lot.product_id, lot.received))
        ages = {lot.id: lot_age_days(w, lot.id) for lot in lots}
        contracts = sorted(w.contracts.values(), key=lambda c: (c.product_id, c.ship_month, c.id))
        return render(
            request, "position.html", lots=lots, ages=ages, contracts=contracts, aging_days=eng(request).cfg.aging_days
        )

    @app.get("/yield", response_class=HTMLResponse)
    def yield_page(request: Request) -> HTMLResponse:
        e = eng(request)
        w = e.world
        pair = case_pair(w)
        case = sorter_case(w, e.cfg, pair[1], pair[0]) if pair else None
        pilot = pair[1] if pair else None
        last_shift = next((f for f in reversed(e.feed) if f.shift is not None), None)
        return render(
            request,
            "yield.html",
            views={v.variety: v for v in yield_view(w)},
            case=case,
            pilot=pilot,
            last_shift=last_shift,
        )

    @app.get("/exceptions", response_class=HTMLResponse)
    def exceptions(request: Request) -> HTMLResponse:
        return render(request, "exceptions.html", rules=RULES)

    @app.get("/exceptions/{key:path}", response_class=HTMLResponse)
    def exception_detail(request: Request, key: str) -> HTMLResponse:
        try:
            item = eng(request).item(unquote(key))
        except EngineError as err:
            return render(request, "missing.html", status_code=404, message=str(err))
        return render(request, "exception.html", item=item, rule=RULES[item.exc.rule_id])

    @app.get("/workbook", response_class=HTMLResponse)
    def workbook_page(request: Request) -> HTMLResponse:
        return render(request, "workbook.html")

    @app.get("/workbook/position-workbook.xlsx")
    def workbook_download(request: Request) -> Response:
        e = eng(request)
        data = workbook.build(e.world, e.cfg)
        return Response(
            data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="Position_Workbook.xlsx"'},
        )

    @app.get("/preread.docx")
    def preread_download(request: Request) -> Response:
        e = eng(request)
        data = preread.build(e.snapshot(), e.cfg)
        return Response(
            data,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": 'attachment; filename="SOP_PreRead.docx"'},
        )

    @app.get("/audit", response_class=HTMLResponse)
    def audit(request: Request) -> HTMLResponse:
        e = eng(request)
        return render(request, "audit.html", audit=list(reversed(e.audit)), feed=list(reversed(e.feed)))

    @app.get("/about", response_class=HTMLResponse)
    def about(request: Request) -> HTMLResponse:
        return render(request, "about.html", rules=RULES, cfg=eng(request).cfg)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # ---------- actions ----------

    @app.post("/role")
    def set_role(request: Request, role: str = Form(...), next: str = Form("/"), csrf: str = Form("")) -> Response:
        try:
            check_csrf(request, csrf)
        except EngineError as err:
            return back(safe_next(next), str(err))
        r = parse_role(role)
        resp = back(safe_next(next), f"Viewing as {role_label(r)}.")
        resp.set_cookie("role", r.value, samesite="strict")
        return resp

    @app.post("/yield/edit")
    def yield_edit(
        request: Request, variety: str = Form(...), field: str = Form(...), value: str = Form(...), csrf: str = Form("")
    ) -> Response:
        try:
            check_csrf(request, csrf)
            entry = eng(request).set_yield(variety, field, value, role_label(role_of(request)))
        except EngineError as err:
            return back("/yield", str(err))
        msg = entry.what + "."
        if entry.shift:
            msg += " " + entry.shift.why.outcome
        return back("/yield", msg)

    @app.post("/sorter")
    def sorter(request: Request, sorter_id: str = Form(...), csrf: str = Form("")) -> Response:
        try:
            check_csrf(request, csrf)
            entry = eng(request).set_sorter(sorter_id, role_label(role_of(request)))
        except EngineError as err:
            return back("/yield", str(err))
        return back("/yield", entry.what + ". " + (entry.shift.why.outcome if entry.shift else ""))

    @app.post("/contracts/edit")
    def contract_edit(
        request: Request,
        contract_id: str = Form(...),
        field: str = Form(...),
        value: str = Form(...),
        csrf: str = Form(""),
    ) -> Response:
        try:
            check_csrf(request, csrf)
            entry = eng(request).set_contract(contract_id, field, value, role_label(role_of(request)))
        except EngineError as err:
            return back("/position", str(err))
        extra = ""
        if entry.opened:
            extra += f" New: {', '.join(entry.opened)}."
        if entry.closed:
            extra += f" Cleared: {', '.join(entry.closed)}."
        return back("/position", entry.what + "." + extra)

    @app.post("/market/edit")
    def market_edit(
        request: Request, product_id: str = Form(...), value: str = Form(...), csrf: str = Form("")
    ) -> Response:
        try:
            check_csrf(request, csrf)
            entry = eng(request).set_market(product_id, value, role_label(role_of(request)))
        except EngineError as err:
            return back("/position", str(err))
        return back("/position", entry.what + ".")

    @app.post("/exceptions/{key:path}/act")
    def act(
        request: Request,
        key: str,
        action: str = Form(...),
        option_id: str = Form(""),
        note: str = Form(""),
        csrf: str = Form(""),
    ) -> Response:
        k = unquote(key)
        to = f"/exceptions/{quote(k, safe='')}"
        try:
            check_csrf(request, csrf)
            dec = eng(request).act(k, action, role_of(request), option_id or None, note)
        except EngineError as err:
            return back(to, str(err))
        return back(to, f"{dec.status.title()}: {dec.option_label or 'no option'}.")

    @app.post("/workbook/upload")
    async def workbook_upload(request: Request, file: UploadFile, csrf: str = Form("")) -> Response:
        try:
            check_csrf(request, csrf)
            data = await file.read(workbook.MAX_UPLOAD + 1)
            e = eng(request)
            changes = workbook.diff(e.world, data)
            if not changes:
                return back("/workbook", "No yellow cells changed. Nothing to apply.")
            applied = e.apply_batch(changes, f"{role_label(role_of(request))} (Excel)")
        except (EngineError, workbook.WorkbookError) as err:
            return back("/workbook", f"Upload refused, nothing applied. {err}")
        return back("/workbook", f"Applied {len(applied)} change(s) from Excel: " + "; ".join(applied) + ".")

    @app.post("/reset")
    def reset(request: Request, csrf: str = Form("")) -> Response:
        try:
            check_csrf(request, csrf)
        except EngineError as err:
            return back("/", str(err))
        eng(request).reset(role_label(role_of(request)))
        return back("/", "Demo reset to the seed season.")

    @app.middleware("http")
    async def headers(request: Request, call_next: Any) -> Response:
        resp: Response = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:"
        )
        return resp

    return app


app = create_app()
