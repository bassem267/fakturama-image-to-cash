# Fakturama order bot

A Python bot that reads an order image and enters it into the Fakturama 2.2.1 desktop app (Windows) through Microsoft UI Automation: a saved, verified Order and its linked Invoice. Extraction uses Claude vision, then deterministic arithmetic checks gate everything before Fakturama is touched. Design: [`docs/design.md`](docs/design.md); decisions: [`docs/DECISIONS.md`](docs/DECISIONS.md).

## Layout
| Path | Purpose |
|---|---|
| `src/order_bot/models.py` | Typed order (pydantic): Order, Debtor, Address, Payment, LineItem. Money is `Decimal`, half-up to cents |
| `src/order_bot/extract/llm.py` | Image → `RawOrder` (strings exactly as printed) with Claude vision structured output, then `normalize` → `Order` |
| `src/order_bot/extract/validate.py` | Line nets, net/VAT/gross totals, payment-date rule. Any issue = manual review |
| `src/order_bot/fakturama/locator.py` | Tiered UIA locator: `by_name`, `by_label`, `nth_image_after_label`, `rect_click`, `grid_rect`, `wait_until`, `find_window` |
| `src/order_bot/fakturama/ocr.py` | OCR interface for the opaque NatTable grids (stub) |
| `src/order_bot/flow/engine.py` | Step engine: precondition → action → verify, retries, `manual_review` stop, JSON-lines log + a screenshot per step |
| `src/order_bot/flow/stages.py` | The brief's stages 1–5 as steps |
| `src/order_bot/cli.py` | `python -m order_bot extract …` / `run …` |
| `samples/` | The sample order image and its expected extraction (`00-sample-order.json`) |
| `tests/` | pytest: validation, normalisation, locator tree logic, engine |

## Setup (Windows, Python 3.13)
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt     # installs the package in editable mode with pytest
copy .env.example .env              # then set ANTHROPIC_API_KEY (only needed for extraction)
```
Fakturama 2.2.1 must be running with its main window open. Model: `claude-opus-5-5` by default; set `ORDER_BOT_MODEL` or pass `--model` to change it.

## Run
```powershell
python -m pytest                                                       # offline tests
python -m order_bot extract samples\00-sample-order-image.png          # image → validated JSON (calls Claude)
python -m order_bot run --order-json samples\00-sample-order.json --dry-run   # validate only, no Fakturama
python -m order_bot run samples\00-sample-order-image.png              # full flow against Fakturama
```
Each `run` writes `output/<timestamp>/`: `order.json`, `run.jsonl` (one event per step and attempt) and a screenshot after every step. A step that can't be verified stops the run with `manual_review` and the reason.

## Status
| Part | State |
|---|---|
| Models, normalisation, arithmetic validation | Done, unit-tested on the sample (450.00 + 120.00 = 570.00; VAT 108.30; gross 678.30; product gross prices 297.50 and 47.60) |
| Claude vision extraction | Written; not yet run against the API in tests (needs a key) |
| Locator tiers 1–3 (`by_name`, `by_label`, `nth_image_after_label`, `rect_click`) | Done; tree logic unit-tested on a fake tree, and checked read-only against a running Fakturama 2.2.1 (No., Date, Cust.Ref., the price-mode combo, both picker icons, Save) |
| Step engine (verify, retry, manual review, log, screenshots) | Done, unit-tested |
| Stage 1: open Order, record No., set Cust.Ref. | Implemented |
| Stage 1: Date, Net price mode | Stub |
| Stages 2–5: Debtor, Products and lines, save + Invoice, payment and final check | Stubs: each stops the run cleanly at that step |

## What's left
- OCR engine for tier 4 (Windows.Media.Ocr or Tesseract) to read selector rows and item-line cells; exact-match and ambiguity rules on the rows read.
- OCR cross-check of the LLM's identifiers (SKUs, reference, ZIPs, amounts), as the design describes.
- Stages 2–5 against the live app, then the annotated screenshots for the submission.
- The Cust.Ref. duplicate-Order check (D-008) before opening a New Order.
