# Fakturama order bot

A Python bot that reads an order image and enters it into the Fakturama 2.2.1 desktop app (Windows) through Microsoft UI Automation: a saved, verified Order and its linked Invoice. Extraction is free by default (the built-in Windows OCR, no API key), with Claude vision as an optional plug-in; deterministic arithmetic checks gate everything before Fakturama is touched. Design: [`docs/design.md`](docs/design.md); decisions: [`docs/DECISIONS.md`](docs/DECISIONS.md).

## Layout
| Path | Purpose |
|---|---|
| `src/order_bot/models.py` | Typed order (pydantic): Order, Debtor, Address, Payment, LineItem. Money is `Decimal`, half-up to cents |
| `src/order_bot/extract/__init__.py` | Picks the extractor: `ocr`, `claude`, `fixture` or `auto` |
| `src/order_bot/extract/ocr_extract.py` | Image → order with Windows OCR: values found under their printed labels, items table split by its own rule lines, cells re-read alone |
| `src/order_bot/extract/llm.py` | Image → `RawOrder` (strings exactly as printed) with Claude vision structured output, then `normalize` → `Order` |
| `src/order_bot/extract/validate.py` | Line nets, net/VAT/gross totals, payment-date rule. Any issue = manual review |
| `src/order_bot/fakturama/locator.py` | Tiered UIA locator: `by_name`, `by_label`, `nth_image_after_label`, `rect_click`, `grid_rect`, `wait_until`, `find_window` |
| `src/order_bot/fakturama/ocr.py` | Windows OCR (`Windows.Media.Ocr`): `ocr_image`, `ocr_region(image, rect)` for a UIA rectangle, `WindowsOcr.read(screen_rect)` |
| `src/order_bot/flow/engine.py` | Step engine: precondition → action → verify, retries, `manual_review` stop, JSON-lines log + a screenshot per step |
| `src/order_bot/flow/stages.py` | The brief's stages 1–5 as steps |
| `src/order_bot/cli.py` | `python -m order_bot extract …` / `run …` |
| `samples/` | The sample order image and its hand-verified extraction (`00-sample-order.expected.json`), the ground truth for tests |
| `memory/status.md` | Where things are, decisions, what's next: read this first on a new device |
| `docs/setup-windows.md` | How Fakturama 2.2.1 and the bot were installed, step by step |
| `tools/probe/`, `docs/probe/` | UIA probe scripts and their dumps and screenshots of Fakturama |
| `tests/` | pytest: validation, normalisation, OCR extraction, locator tree logic, engine |

## Setup (Windows, Python 3.13)
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt     # installs the package in editable mode with pytest
copy .env.example .env              # optional: set ANTHROPIC_API_KEY to use Claude instead of OCR
```
No API key is needed: image reading uses the OCR engine built into Windows 10/11, which needs an OCR language installed (English usually is; check with `Get-WindowsCapability -Online -Name Language.OCR*`).
Fakturama 2.2.1 must be running with its main window open. Model: `claude-opus-5-5` by default; set `ORDER_BOT_MODEL` or pass `--model` to change it.

## Run
```powershell
python -m pytest                                                     # tests (the Windows OCR test skips on other OSes)
python -m order_bot extract samples\00-sample-order-image.png        # image → validated JSON, free OCR (no key)
python -m order_bot run samples\00-sample-order-image.png --dry-run  # extract + validate, don't touch Fakturama
python -m order_bot run samples\00-sample-order-image.png            # full flow against Fakturama
```

`--extractor` chooses how the image is read:
| Value | What it does | Needs |
|---|---|---|
| `auto` (default) | `claude` if `ANTHROPIC_API_KEY` is set, else `ocr` | |
| `ocr` | Windows OCR + label anchoring. On the sample, all 42 fields match the fixture | Windows 10/11 |
| `claude` | Claude vision, structured output | `ANTHROPIC_API_KEY` (in the environment or `.env`) |
| `fixture` | Loads `<image name>.expected.json` next to the image: no OCR, no LLM | the fixture file |

`--order-json FILE` runs from any order JSON instead of an image.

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
`extract` exits 1 if validation finds an issue (printed as `VALIDATION: ...`).
Each `run` writes `output/<timestamp>/`: `order.json`, `run.jsonl` (one event per step and attempt) and a screenshot after every step. A step that can't be verified stops the run with `manual_review` and the reason.

## Status
| Part | State |
|---|---|
| Models, normalisation, arithmetic validation | Done, unit-tested on the sample (450.00 + 120.00 = 570.00; VAT 108.30; gross 678.30; product gross prices 297.50 and 47.60) |
| OCR extraction (free) | Done: 42 of 42 fields on the sample match the hand-verified fixture; tested |
| Claude vision extraction | Written; not yet run against the API (needs a key with credits) |
| Locator tiers 1–3 (`by_name`, `by_label`, `nth_image_after_label`, `rect_click`) | Done; tree logic unit-tested on a fake tree, and checked read-only against a running Fakturama 2.2.1 (No., Date, Cust.Ref., the price-mode combo, both picker icons, Save) |
| Step engine (verify, retry, manual review, log, screenshots) | Done, unit-tested |
| Stage 1: open Order, record No., set Cust.Ref. | Implemented |
| Stage 1: Date, Net price mode | Stub |
| Stages 2–5: Debtor, Products and lines, save + Invoice, payment and final check | Stubs: each stops the run cleanly at that step |

## What's left
- Use the OCR engine (`WindowsOcr.read`) on Fakturama's grids to read selector rows and item-line cells; exact-match and ambiguity rules on the rows read.
- Cross-check mode: when both OCR and Claude are available, any disagreement on an identifier means manual review.
- OCR extraction is tuned on one layout (labelled fields, ruled items table); other layouts need Claude or new anchors.
- Stages 2–5 against the live app, then the annotated screenshots for the submission.
- The Cust.Ref. duplicate-Order check (D-008) before opening a New Order.
