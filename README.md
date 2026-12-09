# Fakturama order bot

A Python bot that reads an order image and enters it into the Fakturama 2.2.1 desktop app (Windows) through Microsoft UI Automation. The result is a saved, verified Order and a linked, paid Invoice. Two free local OCR engines read the image, so no API key is needed. Fakturama isn't touched until the order's arithmetic adds up, and the bot stops for manual review instead of guessing. On the live app, the sample order completed all 13 steps on a clean database, and a second run wrote nothing. Watch it: [`docs/demo/demo.mp4`](docs/demo/demo.mp4) (2.5 min).

I built this with an AI coding assistant (Claude). I set the direction and made the main design calls; the [decision record](docs/DECISIONS.md) explains each one.

**Reading order:** this page, the [design doc](docs/design.md), the [code walkthrough](docs/CODE_WALKTHROUGH.md), then the [decision record](docs/DECISIONS.md).

## Demo
A clean live run of the sample order, from an empty EUR database to a paid Invoice (1080p). Waits are sped up and marked "fast-forward"; everything else is the bot driving Fakturama in real time.

[![The bot entering a line in Fakturama](docs/demo/demo.gif)](docs/demo/demo.mp4)

The video comes from that run's own recording (`tools/record_demo.py`: the screen plus a cursor track). `tools/make_demo_video.py` adds the zooms, cursor, captions and cards; nothing is edited by hand.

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
python -m order_bot doctor                                           # is Fakturama ready? every locator OK?
python -m order_bot run samples\00-sample-order-image.png --backup   # full flow, data folder copied first
```
Don't use the PC during a live run: the guard stops it if another window comes to the front.

Windows OCR needs an OCR language (English usually is installed; check with `Get-WindowsCapability -Online -Name Language.OCR*`).

## How it works
1. **Read.** Windows OCR and RapidOCR each read the image. The two readings are compared field by field, and disagreements are settled by format checks and the order's arithmetic. An unsettled critical field stops the run.
2. **Validate.** Line nets, VAT, totals, dates and the payment method are checked before Fakturama is touched.
3. **Drive.** Each step checks whether its goal already holds, acts only if it doesn't, and verifies by reading back. Controls are found through UI Automation, with no stored coordinates. OCR reads only the grids UI Automation can't see.
4. **Resume.** After a crash, run the same image again. The saved Order is found by its Cust.Ref. and nothing is created twice.

More: [`docs/design.md`](docs/design.md) for the reasoning, [`docs/CODE_WALKTHROUGH.md`](docs/CODE_WALKTHROUGH.md) for the code.

## Results
Live on Fakturama 2.2.1, in EUR. Each folder has a screenshot per step, the masked log, a summary and the resulting database.

| Run | Result | Evidence |
|---|---|---|
| Sample order, clean database | 13 of 13 steps. Order PO000001 (open, €678.30) and Invoice INV000001 (paid by Bank Transfer on 18 Jul 2026; net 570.00, VAT 108.30) | [`2026-12-08-e2e/`](docs/evidence/2026-12-08-e2e/README.md) |
| The same image again | 10 steps already satisfied, 3 read-only checks, nothing written | same folder, `rerun/` |
| 15-line order, grid has to scroll | 38 steps done, 1 already satisfied. Order PO000002 and Invoice INV000002, €5,634.65 | [`long-order/`](docs/evidence/long-order/README.md) |
| The 15-line image again | 36 steps already satisfied, 3 read-only checks, nothing written | same folder, `rerun/` |

Unit tests: 182 pass; the 3 live tests are opt-in ([`docs/testing.md`](docs/testing.md)).

The sample run, annotated (the numbers are the brief's steps):

| | |
|---|---|
| ![Stages 1-2](docs/evidence/annotated/1-order-and-debtor.png) | ![Stage 3](docs/evidence/annotated/2-product.png) |
| ![Stages 3-4](docs/evidence/annotated/3-lines-and-totals.png) | ![Stage 4](docs/evidence/annotated/4-order-saved.png) |
| ![Stage 5](docs/evidence/annotated/5-invoice-paid.png) | ![Final check](docs/evidence/annotated/6-final-check.png) |

**Where it departs from the brief's clicks.** The bot follows the brief's path except in two places where Fakturama 2.2.1 blocks it. Screenshots are in [`docs/evidence/blockers/`](docs/evidence/blockers/).
- **New product** is opened from the main toolbar, because the left panel's entry fails depending on which view is active (D-018).
- **A payment method created while the Debtor is open** isn't in its Payment list, so the unsaved Debtor is closed without saving and opened again (D-026).

## Limitations
- The unpaid and existing-Debtor-with-a-different-address variants are unit-tested but haven't been run live.
- OCR is tuned on one layout (labelled fields, ruled items table). Other layouts need Claude or new anchors.
- The optional Claude vision reader is written but hasn't been run against the API.
- Tested on one machine (Windows 11, 200 % scaling, English UI). Other scalings and languages need a `doctor` pass and probably new header names.
- `doctor` checks the order editor, selector and main-window locators. The master-data editors' locators were checked in the live runs only, because opening an editor just to check would leave an unsaved tab.

## If I had 3 more hours
In order of value:
1. **Run the unpaid and existing-Debtor variants live.** The code paths are unit-tested, but only a live run proves them against the real app.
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
| `ocr` | Windows OCR + label anchoring only. On the sample, all 42 fields match the fixture | Windows 10/11 |
| `rapid` | RapidOCR only | |
| `claude` | Claude vision, structured output | `ANTHROPIC_API_KEY` (in the environment or `.env`) |
| `fixture` | Loads `<image name>.expected.json` next to the image: no OCR, no LLM | the fixture file |

**Consensus result per field** (`--report`): `agree` (all readers give the same value) · `single_source` (one reader; must pass the format gate) · `resolved_by_format` (only one value passes the gate: SKU pattern, ISO country, zip, date, money) · `resolved_by_majority` (3+ readers) · `resolved_by_arithmetic` (only one combination adds up) · `disagree_noncritical` (Windows OCR's value kept) · `review` (stop). On the sample: 39 agree, 2 single_source (the two quantities, which RapidOCR misses), and the order equals the fixture; about 26 s on CPU. Set `ORDER_BOT_SKU_PATTERN` for a different SKU format.

**Fail-safes in `run`:**
| Mode / safety | What it does |
|---|---|
| `--extract-only` | Extract and validate; Fakturama is never touched |
| `--dry-run` | Also runs the read-only steps (preflight, duplicate check); stops skipping at the first step that writes |
| `--skip-duplicate-check` | Skips the Data › Documents search for the Cust.Ref. and assumes a fresh database (knowingly unsafe; for timing runs only) |
| `--backup` (`--data-dir` or `FAKTURAMA_DATA`) | Copies the Fakturama data folder into the run folder before any write |
| Kill switch | Create a file named `STOP` in the run folder, or press Ctrl+C: the run stops before the next step |
| Guard | Before each step: Fakturama must be the foreground window, with no unexpected dialog |
| Read-back | Every write is read back from the UI; a mismatch stops the run with expected vs actual |
| Totals check | Before Save: VAT and Total (Net when shown) within 0.01 and in the order's currency. Fakturama must show EUR (`docs/setup-windows.md`) |
| Timeouts, retries | Per-step timeout and bounded retries; saves are never retried |

Any stop writes `runs/<run_id>/manual_review.json` (step, reason, expected vs actual, screenshots) and exits **2** (extraction or validation needs review), **3** (the Fakturama flow stopped) or **4** (preflight failed: run `doctor`).

Each run writes `runs/<run_id>/`: `order.json` and `extraction.json` (full values), `run.jsonl` (one line per step; e-mail, phone and street masked), `summary.md`, `preflight.txt` and a screenshot after every step.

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
| `src/order_bot/fakturama/locators.py` | **The locator map**: every UI target by semantic name and strategy; fix UI changes here |
| `src/order_bot/fakturama/doctor.py` | `doctor` / preflight: version, foreground, dialogs, DPI, currency, date format, every locator |
| `src/order_bot/fakturama/driver.py` | `LiveDriver`: the `Driver` over the live app (UIA + typing + grid OCR), stages 1–5 |
| `src/order_bot/fakturama/grid.py` | NatTable grids: gridlines from pixels inside the pane's UIA rectangle, per-cell OCR, column matching by header |
| `src/order_bot/fakturama/safety.py` | Read-back, totals and currency check, guard, data-folder backup |
| `src/order_bot/fakturama/locator.py` | Tiered UIA locator: `by_name`, `by_label`, `nth_image_after_label`, `rect_click`, `grid_rect`, `wait_until`, `find_window` |
| `src/order_bot/fakturama/ocr.py` | Windows OCR (`Windows.Media.Ocr`): `ocr_image`, `ocr_region(image, rect)` for a UIA rectangle, `WindowsOcr.read(screen_rect)` |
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
