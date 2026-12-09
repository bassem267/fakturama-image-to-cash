# Fakturama order bot

A Python bot that reads an order image and enters it into the Fakturama 2.2.1 desktop app (Windows) through Microsoft UI Automation: a saved, verified Order and its linked Invoice. Extraction is free by default (two OCR engines, the built-in Windows OCR and RapidOCR, compared field by field; no API key), with Claude vision as an optional extra vote; deterministic arithmetic checks gate everything before Fakturama is touched. Design: [`docs/design.md`](docs/design.md); code walkthrough: [`docs/CODE_WALKTHROUGH.md`](docs/CODE_WALKTHROUGH.md); decisions: [`docs/DECISIONS.md`](docs/DECISIONS.md).

## Demo
A clean live run of the sample order, from an empty EUR database to a paid Invoice: [`docs/demo/demo.mp4`](docs/demo/demo.mp4) (2.5 min, 1080p). Waits are sped up and marked "fast-forward"; everything else is the bot driving Fakturama in real time.

[![The bot entering a line in Fakturama](docs/demo/demo.gif)](docs/demo/demo.mp4)

The video comes from that run's own recording (`tools/record_demo.py`: the screen plus a cursor track). `tools/make_demo_video.py` adds the zooms, cursor, captions and cards; nothing is edited by hand.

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
| `memory/status.md` | Where things are, decisions, what's next: read this first on a new device |
| `docs/setup-windows.md` | How Fakturama 2.2.1 and the bot were installed, step by step |
| `tools/probe/`, `docs/probe/` | UIA probe scripts and their dumps and screenshots of Fakturama |
| `tools/annotate_evidence.py`, `tools/make_long_order.py` | Draw the annotated README screenshots; render the 15-line test order and its fixture |
| `tools/record_demo.py`, `tools/make_demo_video.py`, `docs/demo/` | Record a live run with its cursor track; turn it into the demo video |
| `docs/evidence/` | The final end-to-end runs on the live app (the sample, `2026-12-08-e2e/`; the 15-line order, `long-order/`): step screenshots, masked log, summary, the resulting Fakturama database; `blockers/` shows where Fakturama blocks the brief's clicks; `annotated/` the README screenshots |
| `tests/` | pytest, three levels (`docs/testing.md`): unit always; `--live` locator smoke; `--e2e` end to end |

## Setup (Windows, Python 3.13)
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt     # installs the package in editable mode with pytest
copy .env.example .env              # optional: set ANTHROPIC_API_KEY to add Claude as a third vote
```
No API key is needed: image reading uses two free OCR engines, the one built into Windows 10/11 (needs an OCR language; English usually is installed, check with `Get-WindowsCapability -Online -Name Language.OCR*`) and RapidOCR (installed by pip, CPU only).
Fakturama 2.2.1 must be running with its main window open. Model: `claude-opus-5-5` by default; set `ORDER_BOT_MODEL` or pass `--model` to change it.

## Run
```powershell
python -m pytest                                                     # tests (the Windows OCR test skips on other OSes)
python -m order_bot extract samples\00-sample-order-image.png --report report.json  # image → validated JSON + per-field report
python -m order_bot doctor                                                 # is Fakturama ready? every locator OK?
python -m order_bot run samples\00-sample-order-image.png --simulate       # whole flow on an in-memory Fakturama
python -m order_bot run samples\00-sample-order-image.png --extract-only   # extract + validate, don't touch Fakturama
python -m order_bot run samples\00-sample-order-image.png --dry-run        # + Fakturama's read-only checks, no writes
python -m order_bot run samples\00-sample-order-image.png --backup         # full flow, data folder copied first
```

`--extractor` chooses how the image is read:
| Value | What it does | Needs |
|---|---|---|
| `auto` (default) | = `consensus` | |
| `consensus` | Windows OCR and RapidOCR read the image; fields compared one by one (below). Claude joins as a third vote when `ANTHROPIC_API_KEY` is set | Windows 10/11 |
| `ocr` | Windows OCR + label anchoring only. On the sample, all 42 fields match the fixture | Windows 10/11 |
| `rapid` | RapidOCR only | |
| `claude` | Claude vision, structured output | `ANTHROPIC_API_KEY` (in the environment or `.env`) |
| `fixture` | Loads `<image name>.expected.json` next to the image: no OCR, no LLM | the fixture file |

`--order-json FILE` runs from any order JSON instead of an image.

**Consensus, per field:** `agree` (all readers give the same value) · `single_source` (one reader; must pass the format gate) · `resolved_by_format` (only one value passes the gate: SKU pattern, ISO country, zip, date, money) · `resolved_by_majority` (3+ readers) · `resolved_by_arithmetic` (only one combination adds up) · `disagree_noncritical` (Windows OCR's value kept) · `review` (stop). On the sample: 39 agree, 2 single_source (the two quantities, which RapidOCR misses), and the order equals the fixture; about 26 s on CPU. Set `ORDER_BOT_SKU_PATTERN` for a different SKU format.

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

**Ensure-steps and re-runs.** Each step checks whether its target already holds and acts only if not, so re-running the same image after a crash resumes the saved Order (found by its Cust.Ref.) and creates nothing twice; skipped steps are logged as `already_satisfied`.

**Before a real run:** Fakturama must show amounts in **EUR**. A fresh install on an English (UK) Windows shows £; `doctor` reports it and the steps are in `docs/setup-windows.md`.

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
`extract` exits 2 if a field needs review or validation finds an issue (printed as `VALIDATION: ...`).
Each `run` writes `runs/<run_id>/`: `order.json` and `extraction.json` (full values), `run.jsonl` (one line per step: target, before, after, outcome, duration, screenshot; e-mail, phone and street masked), `summary.md`, `preflight.txt` and a screenshot after every step.

## Status
| Part | State |
|---|---|
| Models, normalisation, arithmetic validation | Done, unit-tested on the sample (450.00 + 120.00 = 570.00; VAT 108.30; gross 678.30; product gross prices 297.50 and 47.60) |
| OCR extraction (free) | Done: Windows OCR 42/42 fields on the sample; consensus with RapidOCR (39 agree, 2 single-source), equals the fixture; tested |
| Fail-safes | Done, unit-tested: kill switch, guard, timeouts, dry run, read-back, totals check, backup, manual_review.json |
| Claude vision extraction | Written; not yet run against the API (needs a key with credits) |
| Locators, `doctor`, step engine, audit trail | Done, unit-tested; locators checked against a running Fakturama 2.2.1 |
| Stage 1: open Order, Date, Cust.Ref., Net mode; duplicate check in Data › Documents | Done, live |
| Stage 2: Debtor select or create (second Delivery address), payment method Bank Transfer = Credit transfer chosen inside the Debtor (created in terms of payment if missing) | Done, live |
| Stage 3: Product found through Select a product, else VAT 19% check or create (code S) and Product created: CHR-ERG-01 (gross 297.50), MAT-DESK-02 (gross 47.60); lines with Qty., U.Price, Discount | Done, live |
| Stage 4–5: totals, save Order, follow-up Invoice, paid on 2026-07-18 with Value 678.30, final check in Data › Documents | Done, live |

**Live results (Fakturama 2.2.1, EUR, 2026-12-08)**, kept in [`docs/evidence/2026-12-08-e2e/`](docs/evidence/2026-12-08-e2e/):
- Clean database, on the brief's click path: 13/13 steps OK. Order PO000001 (14 Jul 2026, open, €678.30) and Invoice INV000001 (paid, Bank Transfer, 18 Jul 2026, Value €678.30; net 570.00, VAT 108.30).
- Re-run of the same image on that database: 10 steps `already_satisfied`, 3 read-only checks done, nothing written, no unsaved tabs.

**The brief's click path, and where Fakturama blocks it** (`docs/DECISIONS.md`). The bot follows the brief's steps: the payment method is chosen inside the open Debtor (D-022) and Select a product is the Product existence check (D-017). It departs only where Fakturama 2.2.1 stops it, each with a screenshot in [`docs/evidence/blockers/`](docs/evidence/blockers/):
- **New product** comes from the main toolbar: the left panel's entry fails with a callEditor error depending on which view is active (D-018).
- **A payment method created while the Debtor is open** isn't in its Payment list (the list is filled when the editor opens), so the unsaved Debtor is closed without saving and opened again (D-026).
- Select a product takes a lone search result by itself, so every pick is read back and a wrong SKU stops the run (D-017).
- A known customer's "has already ordered n times" Information dialog is closed with OK and noted (D-023).

## Screenshots
The final live run, annotated (`docs/evidence/annotated/`, made by `tools/annotate_evidence.py` from `docs/evidence/2026-12-08-e2e/clean-run/`; the numbers are the brief's steps):

| | |
|---|---|
| ![Stages 1-2](docs/evidence/annotated/1-order-and-debtor.png) | ![Stage 3](docs/evidence/annotated/2-product.png) |
| ![Stages 3-4](docs/evidence/annotated/3-lines-and-totals.png) | ![Stage 4](docs/evidence/annotated/4-order-saved.png) |
| ![Stage 5](docs/evidence/annotated/5-invoice-paid.png) | ![Final check](docs/evidence/annotated/6-final-check.png) |

## What's left
- **Long orders** are proven live once: a 15-line order on a window sized so the grid scrolls, then a re-run that wrote nothing ([`docs/evidence/long-order/`](docs/evidence/long-order/)). Still to run live: the unpaid and existing-Debtor-with-different-address variants.
- OCR extraction is tuned on one layout (labelled fields, ruled items table); other layouts need Claude or new anchors.
- Claude vision has not been run against the API (no credits).
- Tested on one machine (Windows 11, 200 % scaling, English UI). Other scalings and languages need a `doctor` pass and probably new header names.
- `doctor` checks the order editor, selector and main-window locators; the master-data editors' locators were checked in the live runs only (opening an editor just to check would leave a dirty tab).

## If I had 3 more hours
In order of value:
1. **Run the unpaid and existing-Debtor variants live.** The code paths are unit-tested, but only a live run proves them against the real app.
2. **Collect ten real-looking order images** (other layouts, photos, skewed scans) as fixtures. One sample can't tell me how often consensus stops or misreads.
3. **Add a small review screen for `manual_review.json`.** Today a stop needs someone to read JSON. A person should be able to fix one field and resume the run.
4. **Key `locators.py` by Fakturama version and UI language.** An update or a German UI should be a new map and a `doctor` run, not a code change.
5. **Read NatTable cells by keyboard copy where Fakturama allows it.** OCR would then only double-check the values, so most of the O/0 and truncation handling would go away.
6. **Report the two 2.2.1 bugs I worked around** (D-018, D-026). If a later version fixes them, the workarounds can come out.
7. **Run it as a queue with one Fakturama per worker.** A run already resumes by Cust.Ref., so the queue would just need retries and per-step metrics from `run.jsonl`.
