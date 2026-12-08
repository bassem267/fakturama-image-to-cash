# Fakturama order bot

A Python bot that reads an order image and enters it into the Fakturama 2.2.1 desktop app (Windows) through Microsoft UI Automation: a saved, verified Order and its linked Invoice. Extraction is free by default (the built-in Windows OCR, no API key), with Claude vision as an optional plug-in; deterministic arithmetic checks gate everything before Fakturama is touched. Design: [`docs/design.md`](docs/design.md); decisions: [`docs/DECISIONS.md`](docs/DECISIONS.md).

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
| `src/order_bot/fakturama/driver.py` | The `Driver` over the live app (UIA + OCR); unbuilt parts stop cleanly for review |
| `src/order_bot/fakturama/safety.py` | Read-back, totals and currency check, guard, data-folder backup |
| `src/order_bot/fakturama/locator.py` | Tiered UIA locator: `by_name`, `by_label`, `nth_image_after_label`, `rect_click`, `grid_rect`, `wait_until`, `find_window` |
| `src/order_bot/fakturama/ocr.py` | Windows OCR (`Windows.Media.Ocr`): `ocr_image`, `ocr_region(image, rect)` for a UIA rectangle, `WindowsOcr.read(screen_rect)` |
| `src/order_bot/flow/engine.py` | Step engine: check → act → verify (ensure-steps), retries, kill switch, guard, dry run, `manual_review` stop, audit log + a screenshot per step |
| `src/order_bot/flow/ensure.py` | The brief's stages 1–5 as ensure-steps over the `Driver` interface (`flow/driver.py`) |
| `src/order_bot/flow/fake.py` | In-memory Fakturama for tests and `run --simulate` |
| `src/order_bot/audit.py` | Run id, PII masking, `summary.md` |
| `src/order_bot/cli.py` | `python -m order_bot extract …` / `run …` / `doctor` |
| `samples/` | The sample order image and its hand-verified extraction (`00-sample-order.expected.json`), the ground truth for tests |
| `memory/status.md` | Where things are, decisions, what's next: read this first on a new device |
| `docs/setup-windows.md` | How Fakturama 2.2.1 and the bot were installed, step by step |
| `tools/probe/`, `docs/probe/` | UIA probe scripts and their dumps and screenshots of Fakturama |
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
| `--skip-duplicate-check` | Goes on although the Cust.Ref. duplicate check (D-008) isn't built yet; without it the run stops there |
| `--backup` (`--data-dir` or `FAKTURAMA_DATA`) | Copies the Fakturama data folder into the run folder before any write |
| Kill switch | Create a file named `STOP` in the run folder, or press Ctrl+C: the run stops before the next step |
| Guard | Before each step: Fakturama must be the foreground window, with no unexpected dialog |
| Read-back | Every write is read back from the UI; a mismatch stops the run with expected vs actual |
| Totals check | Before Save: VAT and Total (Net when shown) within 0.01 and in the order's currency. Fakturama on the dev PC shows £: set its currency to EUR |
| Timeouts, retries | Per-step timeout and bounded retries; saves are never retried |

Any stop writes `runs/<run_id>/manual_review.json` (step, reason, expected vs actual, screenshots) and exits **2** (extraction or validation needs review), **3** (the Fakturama flow stopped) or **4** (preflight failed: run `doctor`).

**Ensure-steps and re-runs.** Each step checks whether its target already holds and acts only if not, so re-running the same image after a crash resumes the saved Order (found by its Cust.Ref.) and creates nothing twice; skipped steps are logged as `already_satisfied`.

**Before a real run:** Fakturama must show amounts in **EUR**. A fresh install on an English (UK) Windows shows £; `doctor` reports it and the steps are in `docs/setup-windows.md`.

Example (`extract`, no key set; fields shortened with `...`):
```text
extractor: ocr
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
| Locator tiers 1–3 (`by_name`, `by_label`, `nth_image_after_label`, `rect_click`) | Done; tree logic unit-tested on a fake tree, and checked read-only against a running Fakturama 2.2.1 (No., Date, Cust.Ref., the price-mode combo, both picker icons, Save) |
| Step engine (verify, retry, manual review, log, screenshots) | Done, unit-tested |
| Stage 1: preflight, open Order, record No., set Cust.Ref. (with read-back) | Implemented |
| Stage 1: Date, Net price mode | Stub |
| Stages 2–5: Debtor, Products and lines, save + Invoice, payment and final check | Stubs: each stops the run cleanly at that step |

## What's left
- Use the OCR engine (`WindowsOcr.read`) on Fakturama's grids to read selector rows and item-line cells; exact-match and ambiguity rules on the rows read.
- OCR extraction is tuned on one layout (labelled fields, ruled items table); other layouts need Claude or new anchors.
- Stages 2–5 against the live app, then the annotated screenshots for the submission.
- The Cust.Ref. duplicate-Order check (D-008) before opening a New Order.
