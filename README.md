# Fakturama order bot

A Python bot that reads an order image and enters it into the Fakturama 2.2.1 desktop app (Windows) through Microsoft UI Automation. The result is a saved, verified Order and a linked, paid Invoice. Two free local OCR engines read the image, so no API key is needed. Fakturama isn't touched until the order's arithmetic adds up, and the bot stops for manual review instead of guessing. On the live app, the sample order completed all 13 steps on a clean database, and a second run wrote nothing. Watch it: [`docs/demo/demo.mp4`](docs/demo/demo.mp4) (5 min 45 s, real time).

I built this with an AI coding assistant (Claude). I set the direction and made the main design calls; the [decision record](docs/DECISIONS.md) explains each one.

**Reading order:** this page, the [design doc](docs/design.md) ([PDF, 4 pages](docs/design.pdf)), the [code walkthrough](docs/CODE_WALKTHROUGH.md), then the [decision record](docs/DECISIONS.md).

## Demo
A clean live run of the sample order, from an empty EUR database to a paid Invoice (1080p), with the whole Fakturama window in view. It plays in real time: nothing is sped up or cut. The quiet stretches are the bot waiting for a list to settle or reading a grid cell by cell.

[![The bot entering a line in Fakturama](docs/demo/demo.gif)](docs/demo/demo.mp4)

The video comes from that run's own recording (`tools/record_demo.py`: the screen plus a cursor track). `tools/make_demo_video.py` draws the cursor where the recording has it, a red ring on each click, the captions and the cards; nothing is edited by hand.

## Quick start
Windows 10/11, Python 3.13, in PowerShell. This runs the whole flow on an in-memory Fakturama, so the app isn't needed:
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m pytest
python -m order_bot run samples\00-sample-order-image.png --simulate
```
- If several Python versions are installed, create the venv with `py -3.13 -m venv .venv`.
- If PowerShell refuses to run `activate` because scripts are disabled, run `Set-ExecutionPolicy -Scope Process Bypass` first. It applies to that window only.
- `pip install` downloads about 360 MB (OCR models included) and took about 6 minutes on a home connection. No API key is needed.

Against the real app, with Fakturama 2.2.1 open and set to **EUR** ([`docs/setup-windows.md`](docs/setup-windows.md)):
```powershell
python -m order_bot doctor                                           # is Fakturama ready? do the locators on screen resolve?
$env:FAKTURAMA_DATA = "<Fakturama's data folder>"                   # what --backup copies
python -m order_bot run samples\00-sample-order-image.png --backup   # full flow, data folder copied first
```
You can start it from a terminal: the bot brings Fakturama to the front itself, once. After that, don't use the PC during a live run: the guard stops it if another window comes to the front.

Windows OCR needs an OCR language (English usually is installed; check with `Get-WindowsCapability -Online -Name Language.OCR*`).

## How it works
1. **Read.** Windows OCR and RapidOCR each read the image. The two readings are compared field by field, and disagreements are settled by format checks and the order's arithmetic. An unsettled critical field stops the run.
2. **Validate.** Line nets, VAT, totals, dates and the payment method are checked before Fakturama is touched.
3. **Drive.** Each step checks whether its goal already holds, acts only if it doesn't, and verifies by reading back. Controls are found through UI Automation, with no stored coordinates. OCR reads only the grids UI Automation can't see.
4. **Resume.** After a crash, run the same image again. The saved Order is found by its Cust.Ref. and nothing is created twice.

More: [`docs/design.md`](docs/design.md) for the reasoning, [`docs/CODE_WALKTHROUGH.md`](docs/CODE_WALKTHROUGH.md) for the code.

## Results
Live on Fakturama 2.2.1, in EUR. Each folder has a screenshot per step that acted, the masked log, a summary and the resulting database.

| Run | Result | Evidence |
|---|---|---|
| Sample order, clean database | 13 of 13 steps. Order PO000001 (open, €678.30) and Invoice INV000001 (paid by Bank Transfer on 18 Jul 2026; net 570.00, VAT 108.30) | [`2026-12-08-e2e/`](docs/evidence/2026-12-08-e2e/README.md) |
| The same image again | 10 steps already satisfied, 3 read-only checks, nothing written | same folder, `rerun/` |
| 15-line order, grid has to scroll | 38 steps done, 1 already satisfied. Order PO000002 and Invoice INV000002, €5,634.65 | [`long-order/`](docs/evidence/long-order/README.md) |
| The 15-line image again | 36 steps already satisfied, 3 read-only checks, nothing written | same folder, `rerun/` |
| Sample order again on 23 Dec, after the review fixes | 13 of 13 steps on a clean database with `--backup`; the second run wrote nothing; `doctor` passes idle and with an Order open | [`2026-12-23-recheck/`](docs/evidence/2026-12-23-recheck/README.md) |
| And once more that evening, with the Invoice's copied fields checked (the brief's 5.1) | 13 of 13 steps on a clean database. The Invoice's Cust.Ref., Order Date, price mode, VAT, addresses, lines and totals were read back and equal the source before its payment was set. The second run wrote nothing | same folder, `invoice-check/` |

Unit tests: 205 pass; the 3 live tests are opt-in ([`docs/testing.md`](docs/testing.md)).

The sample run, annotated (the numbers are the brief's steps):

| | |
|---|---|
| ![Stages 1-2](docs/evidence/annotated/1-order-and-debtor.png) | ![Stage 3](docs/evidence/annotated/2-product.png) |
| ![Stages 3-4](docs/evidence/annotated/3-lines-and-totals.png) | ![Stage 4](docs/evidence/annotated/4-order-saved.png) |
| ![Stage 5](docs/evidence/annotated/5-invoice-paid.png) | ![Final check](docs/evidence/annotated/6-final-check.png) |

**Where it departs from the brief's clicks.** The bot follows the brief's path except in two places where Fakturama 2.2.1 blocks it. Screenshots are in [`docs/evidence/blockers/`](docs/evidence/blockers/).
- **New product** is opened from the main toolbar, because the left panel's entry fails depending on which view is active (D-018).
- **A payment method created while the Debtor is open** isn't in its Payment list, so the unsaved Debtor is closed without saving and opened again (D-026).

## How it was built
The brief's timebox is 90 minutes for the design doc and 5 hours for the implementation. I worked in two sittings, and the commit dates are the real ones.

| Sitting | What | Where in the history |
|---|---|---|
| 8 Dec, about 15:00 to 21:20: the timebox | The design doc, then the bot up to the full flow running live on the sample order (the 18:41 commit), the evidence of that run, the brief's click path, and the 15-line test order | The first 10 commits, up to the tag `timebox` |
| 9 Dec: after the timebox | The 15-line order proven live, the demo video, the decision record and code walkthrough, and a review of my own work: fixes, a re-edited video, and every claim in the docs checked against the code | The commits after the tag |
| 23 Dec: before the interview | The review fixes run on the live app. That showed `doctor` raising three false alarms with an Order open, which is fixed, and the bot now brings Fakturama to the front itself. Then the brief's 5.1: the linked Invoice's copied fields are confirmed before its payment is set. Running that live found two more locator faults, both fixed: `doctor` with an Invoice in front, and the payment-method lookup once Data › Documents lists a "paid" group | The last commits |

To see the state at the end of the timebox, run `git checkout timebox`. Its README has the "What's left" list as it stood then.

## Limitations
- The unpaid and existing-Debtor-with-a-different-address variants are unit-tested but haven't been run live.
- OCR is tuned on one layout (labelled fields, ruled items table). Other layouts need Claude or new anchors.
- The optional Claude vision reader is written but hasn't been run against the API.
- Tested on one machine (Windows 11, 200 % scaling, English UI). Other scalings and languages need a `doctor` pass and probably new header names.
- `doctor` checks the main window, the selectors and the document in front (an Order or an Invoice). The master-data editors' locators were checked in the live runs only, because opening an editor just to check would leave an unsaved tab.
- The Invoice is created from the Order's follow-up button, which is what links the two. The final check confirms both rows in Data › Documents; it doesn't read the link itself back from the live app.
- The Invoice's copied fields (the brief's 5.1) are confirmed when the Invoice is created, or reopened to set its payment. On a re-run, a saved Invoice is judged by its row in Data › Documents (total and paid state) and isn't reopened.
- A contact name with more than two parts stops for manual review after the Debtor is saved: Fakturama's address box shows first and last name as one string, so the split can't be confirmed.

## If I had 3 more hours
In order of value:
1. **Run the unpaid order and the existing-Debtor-with-a-different-address variant live.** The code paths are unit-tested, but only a live run proves them against the real app.
2. **Collect ten real-looking order images** (other layouts, photos, skewed scans) as fixtures. One sample can't tell me how often consensus stops or misreads.
3. **Add a small review screen for `manual_review.json`.** Today a stop needs someone to read JSON. A person should be able to fix one field and resume the run.
4. **Key `locators.py` by Fakturama version and UI language.** An update or a German UI should be a new map and a `doctor` run, not a code change.
5. **Read NatTable cells by keyboard copy where Fakturama allows it.** OCR would then only double-check the values, so most of the O/0 and truncation handling would go away.
6. **Report the two 2.2.1 bugs I worked around** (D-018, D-026). If a later version fixes them, the workarounds can come out.
7. **Run it as a queue with one Fakturama per worker.** A run already resumes by Cust.Ref., so the queue would just need retries and per-step metrics from `run.jsonl`.

## Command reference
```powershell
python -m order_bot extract IMAGE --report report.json   # image to validated JSON, plus a per-field report
python -m order_bot run IMAGE [options]                  # the full flow
python -m order_bot doctor                               # preflight checks only
```
`--order-json FILE` runs from an order JSON instead of an image. `--simulate` uses the in-memory Fakturama.

`--extractor` chooses how the image is read:
| Value | What it does | Needs |
|---|---|---|
| `auto` (default) | = `consensus` | |
| `consensus` | Windows OCR and RapidOCR read the image; fields compared one by one (below). Claude joins as a third vote when `ANTHROPIC_API_KEY` is set | Windows 10/11 |
| `ocr` | Windows OCR + label anchoring only. On the sample, all 42 values match the fixture (41 printed fields; the contact name becomes first and last name) | Windows 10/11 |
| `rapid` | RapidOCR only | |
| `claude` | Claude vision, structured output | `ANTHROPIC_API_KEY` (in the environment or `.env`) |
| `fixture` | Loads `<image name>.expected.json` next to the image: no OCR, no LLM | the fixture file |

**Consensus result per field** (`--report`): `agree` (all readers give the same value) · `single_source` (one reader; must pass the format gate) · `resolved_by_format` (only one value passes the gate: SKU pattern, country name, zip, date, money) · `resolved_by_majority` (3+ readers) · `resolved_by_arithmetic` (only one combination adds up) · `disagree_noncritical` (Windows OCR's value kept) · `review` (stop). On the sample's 41 printed fields: 39 agree, 2 single_source (the two quantities, which RapidOCR misses), and the order equals the fixture; about 14 s on the development PC, CPU only. Set `ORDER_BOT_SKU_PATTERN` for a different SKU format.

**Fail-safes in `run`:**
| Mode / safety | What it does |
|---|---|
| `--extract-only` | Extract and validate; Fakturama is never touched |
| `--dry-run` | Also runs the preflight and the read-only steps (the duplicate check), then skips the first step that would write and everything after it. An ambiguity found on the way still stops the run |
| `--backup` (`--data-dir` or `FAKTURAMA_DATA`) | Copies the Fakturama data folder into the run folder before any write. With no data folder given, the run stops before it starts. The copy is taken while Fakturama is open; the one to restore from is a copy made with Fakturama closed (`docs/testing.md`) |
| Kill switch | Create a file named `STOP` in the run folder, or press Ctrl+C: the run stops before the next step |
| Guard | Before each step of a real run: Fakturama must be the foreground window, with no unexpected dialog |
| Read-back | Every write is read back from the UI; a mismatch stops the run with expected vs actual |
| Totals check | Before Save: VAT and Total within 0.01 and in the order's currency. Fakturama must show EUR (`docs/setup-windows.md`) |
| Timeouts, retries | Bounded retries; a step that overruns its time limit counts as failed; saves are never retried |

Any stop writes `runs/<run_id>/manual_review.json` (step, reason, expected vs actual, screenshots) and exits **2** (the order couldn't be read, or extraction or validation needs review), **3** (the Fakturama flow stopped) or **4** (preflight failed: run `doctor`; or the `--backup` couldn't be taken).

Each run writes `runs/<run_id>/`: `order.json` and `extraction.json` (full values), `run.jsonl` (one line per step; e-mail, phone and street masked), `summary.md`, `preflight.txt` and a screenshot after every step that acted. After a stop, `manual_review.json` holds full values too.

Example (`extract`, no key set; fields shortened with `...`):
```text
extractor: consensus
{
  "external_ref": "WEB-2026-0714-A17",
  "order_date": "2026-07-14",
  "debtor": { "company": "Northstar Office GmbH", "first_name": "Marta", "last_name": "Klein", ... },
  "payment": { "method": "Bank Transfer", "status": "PAID", "paid_on": "2026-07-18" },
  "items": [
    { "sku": "CHR-ERG-01", "quantity": "2", "unit_net": "250.00", "discount_pct": "10", "vat_pct": "19", "line_net": "450.00", ... },
    { "sku": "MAT-DESK-02", "quantity": "3", "unit_net": "40.00", "discount_pct": "0", "vat_pct": "19", "line_net": "120.00", ... }
  ],
  "net_total": "570.00", "vat_total": "108.30", "gross_total": "678.30"
}
```

## Layout
| Path | Purpose |
|---|---|
| `src/order_bot/models.py` | Typed order (pydantic): Order, Debtor, Address, Payment, LineItem. Money is `Decimal`, half-up to cents |
| `src/order_bot/extract/__init__.py` | Picks the extractor: `consensus` (default), `ocr`, `rapid`, `claude`, `fixture` |
| `src/order_bot/extract/consensus.py`, `gates.py` | Field-by-field vote of the readers, format gates |
| `src/order_bot/extract/ocr_extract.py` | Image → order with Windows OCR: values found under their printed labels, items table split by its own rule lines, cells re-read alone |
| `src/order_bot/extract/llm.py` | Image → `RawOrder` (strings exactly as printed) with Claude vision structured output, then `normalize` → `Order` |
| `src/order_bot/extract/validate.py` | Line nets, net/VAT/gross totals, payment-date rule. Any issue = manual review |
| `src/order_bot/fakturama/locators.py` | **The locator map**: every control the bot looks up, by semantic name and strategy; fix UI changes here. Grid column headers and the Documents categories are named in `driver.py` |
| `src/order_bot/fakturama/doctor.py` | `doctor`: version, foreground, dialogs, DPI, the currency and date format when a document is open, and every locator the current screen can show. `run` uses the same checks without the locator pass |
| `src/order_bot/fakturama/driver.py` | `LiveDriver`: the `Driver` over the live app (UIA + typing + grid OCR), stages 1–5 |
| `src/order_bot/fakturama/grid.py` | NatTable grids: gridlines from pixels inside the pane's UIA rectangle, per-cell OCR, column matching by header |
| `src/order_bot/fakturama/safety.py` | Comparing read-backs and totals with the source, the guard, the data-folder backup |
| `src/order_bot/fakturama/locator.py` | Tiered UIA locator: `by_name`, `by_label`, `nth_image_after_label`, `rect_click`, `wait_until`, `find_window`, and typing (`type_text`, `type_date`) |
| `src/order_bot/fakturama/ocr.py` | The two OCR engines behind one call, `ocr_image`: Windows OCR (`Windows.Media.Ocr`) and RapidOCR |
| `src/order_bot/flow/engine.py` | Step engine: check → act → verify (ensure-steps), retries, kill switch, guard, dry run, `manual_review` stop, audit log + a screenshot per step |
| `src/order_bot/flow/ensure.py` | The brief's stages 1–5 as ensure-steps over the `Driver` interface (`flow/driver.py`) |
| `src/order_bot/flow/fake.py` | In-memory Fakturama for tests and `run --simulate` |
| `src/order_bot/audit.py` | Run id, PII masking, `summary.md` |
| `src/order_bot/cli.py` | `python -m order_bot extract …` / `run …` / `doctor` |
| `samples/` | The sample order image and its hand-verified extraction (`00-sample-order.expected.json`), the ground truth for tests; a synthetic 15-line order (`01-long-order-*`, made by `tools/make_long_order.py`) for long orders |
| `memory/status.md` | Project status: what works, known limits, next steps |
| `docs/setup-windows.md` | How Fakturama 2.2.1 and the bot were installed, step by step |
| `tools/probe/`, `docs/probe/` | UIA probe scripts and their dumps and screenshots of Fakturama |
| `tools/annotate_evidence.py`, `tools/make_long_order.py` | Draw the annotated README screenshots; render the 15-line test order and its fixture |
| `tools/record_demo.py`, `tools/make_demo_video.py`, `docs/demo/` | Record a live run with its cursor track; turn it into the demo video |
| `docs/evidence/` | The final end-to-end runs on the live app (the sample, `2026-12-08-e2e/`; the 15-line order, `long-order/`): step screenshots, masked log, summary, the resulting Fakturama database; `blockers/` shows where Fakturama blocks the brief's clicks; `annotated/` the README screenshots |
| `tests/` | pytest, three levels (`docs/testing.md`): unit always; `--live` locator smoke; `--e2e` end to end |
