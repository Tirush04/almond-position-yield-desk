# Almond Position & Yield Desk

**Illustrative prototype · fictional data · no ofi information · built by Tirush Kumar Dixit**

A commercial desk for an almond handler. It connects what the plant produces (yield) to what has
been sold (commitments) and to what it is worth (price and margin). When a yield, a contract or a
price changes, it recomputes the position, says what opened or closed, and puts the options in
front of the person who owns the call, within parameters the Business Head sets.

```
Change (yield, sorter, contract, price)  →  Position (long/short by grade)  →  Owner  →  Decision (logged)
```

## See it without installing anything

A 25-second walkthrough of the prototype (seven screens):

![Walkthrough](docs/img/walkthrough.gif)

| | |
|---|---|
| ![Home](docs/img/home.jpg) **Home**: long and short by grade, money at risk, decisions waiting | ![Position Book](docs/img/position.jpg) **Position Book**: on hand + projected sorter output − open contracts |
| ![Yield shift](docs/img/yield_shift.jpg) **Yield Lever**: a worse crop reopens a short, even with the pilot sorter | ![Options for a short](docs/img/exc_short.jpg) **Exceptions**: a short with priced options and no pick |

## The problem

An almond handler sells by grade and size months before the crop is sorted. The position (what you
own against what you've committed) depends on yield you haven't seen yet. If more good kernels
end up in the reject stream, a grade you were long on can go short, and those kernels get sold as
manufacturing grade at a lower price. The plant sees a sorting problem; the commercial desk sees
a coverage and margin problem. This desk turns one into the other.

## What it does

| Screen | Job-description duty it covers |
|---|---|
| **Position Book**: on hand + projected sorter output − open contracts, by product; aging lots; editable contracts and market prices | Position & inventory management; forward visibility to shorts, excess and aging stock |
| **Yield Lever**: edit reject rate / good wholes in reject / unsorted meats, or switch the reject re-sort. Shows the business case (extra lbs, $ value, payback) and which shorts open or close | Plant partnership: the commercial impact of process changes and equipment investments |
| **Exceptions**: P1 short position (options: substitute, retime, buy in), P2 aging/excess (ranked disposition channels, recommended split), P3 contract below margin floor | Mitigation options escalated with recommendations; disposition; customer & product profitability |
| **Rule P4 (yield shift)**: a 1-pt move in whole yield recomputes the book and names what flipped | S&OP: supply changes translated into commercial requirements |
| **Roles**: the Commercial Director recommends and decides judgment calls; only the Business Head approves disposition; the Plant Manager view is read-only | Operating within the Business Head's pricing and risk parameters |
| **Excel & Word**: download the Position Workbook, edit yellow cells, upload (all-or-nothing validation); one-page S&OP pre-read in Word | Excel/PowerPoint-heavy reviews; decisions documented and followed through |
| **Audit log**: every edit, rule firing and decision | Decision log |

## The math (all `Decimal`, see `core/`)

- Whole yield = (1 − reject rate) + reject rate × good wholes in reject × sorter recovery
- Projected output = unsorted meats × whole yield × size split; the remainder is manufacturing grade
- Net position = on hand + projected − open contract lbs (negative = short)
- Value of a recovered lb = whole market price of the variety's size mix − manufacturing-grade price
- Payback (months) = capex ÷ annual gross-contribution uplift × 12
- Disposition: net $/lb = realised price − incremental cost; fill the best-paying channels first, up to capacity

Thresholds (short at 20,000 lbs, aging after 180 days, excess over 15%, margin floor $0.25/lb,
yield shift 1 pt) are placeholders in `core/config.py`.

## Run it

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8010
```

Open http://127.0.0.1:8010. Two-minute path:

1. **Yield Lever**: switch to the pilot re-sort. Nonpareil 27/30 goes from 45,000 lbs short to balanced; the business case shows an 11.6-month payback.
2. Same page: set Nonpareil reject rate to 10%. Rule P4 fires: Nonpareil 27/30 is short again (−37,440 lbs) even with the pilot.
3. **Exceptions → aging Carmel lot**: recommend the split as Commercial Director, switch the role to Business Head, approve.
4. **Excel & Word**: download the workbook, change a yellow cell, upload; download the S&OP pre-read.

## Tests

```powershell
.venv\Scripts\python.exe -m pytest --cov
```

43 tests (unit, engine, Excel round trip, Word, HTTP), checked against hand calculations on the
seed season. Ruff clean.

## Built vs. hypothesis

| Built and tested | Hypothesis to check with the real team |
|---|---|
| Position by product from on hand + projected yield − open contracts | That product × grade × size is the right grain (vs. pool or ship window) |
| Yield → position → $ translation; sorter payback | Real recovery rates and reject composition come from plant trials |
| Disposition ranking with capacity limits | Each exception is ranked alone; channels shared across lots are not netted yet |
| Recommend → approve, decide, reopen-on-change, audit log | Where the team wants to act: here, in Teams, or in the S&OP meeting |
| Excel round trip, Word pre-read | Real feeds would come from SAP / the planning system, not an upload |

Same operating model as my earlier Change-to-Action prototype (private-label spice procurement),
applied here to a nut business's commercial desk.
