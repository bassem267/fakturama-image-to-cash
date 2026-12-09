# CLAUDE.md: guide for contributors and coding agents

## Project
A Python bot that turns one order image into a saved, verified Order and a linked, paid Invoice in the **Fakturama 2.2.1** desktop app (Windows). It uses two local OCR engines to read the image and Microsoft UI Automation (UIA) to drive the app.

Read first: `README.md`, `docs/design.md`, `docs/CODE_WALKTHROUGH.md`. Decisions and their reasons are in `docs/DECISIONS.md`, and the current state is in `memory/status.md`.

## Build, test, run
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m pytest                                                       # unit tests, no Fakturama needed
python -m order_bot run samples\00-sample-order-image.png --simulate   # whole flow on an in-memory Fakturama
python -m order_bot doctor                                             # is the live app ready?
python -m order_bot run samples\00-sample-order-image.png --backup     # live run, data folder copied first
```
Setting up Fakturama: `docs/setup-windows.md`. Live tests: `docs/testing.md`.

## Where code goes
- `src/order_bot/models.py`: the typed order.
- `src/order_bot/extract/`: image to validated order.
- `src/order_bot/fakturama/`: everything that touches the live app (locators, grid OCR, `LiveDriver`, `doctor`, safety checks).
- `src/order_bot/flow/`: `engine.py` runs steps, `ensure.py` holds them, `driver.py` is the interface, `fake.py` is the in-memory Fakturama.

## Rules
1. **No hardcoded coordinates.** Every click point comes from a UIA rectangle read at run time.
2. **Stop instead of guessing.** Ambiguous or conflicting data raises `ManualReview(message, details)`. Never pick the closest row.
3. **Verify every write.** Type through `LiveDriver._type` or `_combo`, which read the value back; give every step a verify; and check the totals against the source before Save.
4. **Save once.** A step that clicks Save has `retries=0`.
5. **Don't invent data.** If the image doesn't give a value, keep what Fakturama proposes.
6. **Never commit secrets or data:** `.env`, API keys, virtual environments, installers or a Fakturama data folder. The databases in `docs/evidence/` are the one exception (D-024).

## Conventions
- Money is `decimal.Decimal`, rounded half-up to 2 places. Never floats.
- Every control the bot looks up goes in `fakturama/locators.py` under a semantic name. Flow code never contains a control name.
- Flow behaviour is an ensure-step: check, act only if needed, verify. Write and test it on `FakeFakturama` first, including a crash and re-run, then implement it in `LiveDriver`.
- Steps that only read set `writes=False`, so `--dry-run` runs them.
- Logs never contain a full e-mail, phone number or street. Use `audit.Masker`.
- An optional reader that fails must never block the free OCR path.
- Run output goes to `runs/<run_id>/`, which git ignores. Evidence worth keeping goes in `docs/evidence/`.
- Back up the Fakturama data folder before a live run that writes, and restore it afterwards.

## Changes
- Run `python -m pytest` before committing.
- A change to live behaviour isn't done until it has run against Fakturama. Until then, say so in `memory/status.md`.
- Record a design decision in `docs/DECISIONS.md`, and keep `README.md` and `memory/status.md` current.
