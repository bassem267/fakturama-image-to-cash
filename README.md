# Fakturama order bot

A Python bot that reads an order image and enters the order into the Fakturama desktop app through Windows UI Automation, using OCR and/or an LLM.

## Layout
| Path | Purpose |
|---|---|
| `docs/design.md` | Design doc (Part 1) |
| `docs/DECISIONS.md` | Decision log and open questions |
| `CLAUDE.md` | Context and rules for AI assistants working in this repo |
| `src/order_bot/` | Bot source: extraction (OCR/LLM) and Fakturama automation |
| `tests/` | Tests |
| `samples/` | Sample order images |
| `scripts/` | Helper scripts (setup, run) |

## Setup (Windows)
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # then add your API key
python -m order_bot samples\00-sample-order-image.png
```
