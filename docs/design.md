# Design: Fakturama image-to-cash automation

> Section 3 is based on a UIA probe of Fakturama 2.2.1 (New Order editor, Select the address, Select a product) run on 2026-12-08, not on assumptions.

## 1. Goal and shape
One order image in; one saved Order and one linked, correctly paid Invoice out. Master data (Debtor, Payment Method, VAT, Product) is created only when the Order's own selectors can't find an exact match. Every step is checked before the next one. When anything is ambiguous, the bot stops and says why rather than guessing.

The system has three parts, run in this order:

```
image ──► 1. Extract ──► order.json ──► 2. Validate ──► 3. Drive Fakturama (UIA) ──► verified records + run log
             (2 free OCR engines,        (arithmetic,        (Order-first state
              Claude optional)            formats, rules)      machine, read-back checks)
```

Extraction and validation finish before Fakturama is touched, so a bad read never reaches the app.

## 2. Image extraction
Every extractor fills the same typed (pydantic) model: order date and external reference; company, contact, alias, e-mail, phone; billing and delivery address; payment method, paid status, payment date; per item SKU, description, quantity, unit, unit net, discount %, VAT %, line net; net, VAT and gross totals. Values are captured as printed; normalisation happens in code (dates to ISO, amounts to `Decimal`, "10%" to 10).

Interchangeable extractors (`--extractor`); the default, **consensus**, runs two independent free OCR engines and compares them field by field:
- **Windows OCR.** The built-in Windows OCR engine (no key, no cost, offline). Each value is found relative to the OCR box of its printed label (the nearest line below whose x-range overlaps), so no pixel positions are stored. The items table is split by its own vertical rule lines, each column named by its header, and every cell is re-read alone at 3× scale (a whole-page read garbled 3 of 16 item cells); confusable SKU letters get a second read. A header title it misreads is re-read from its own cell, and a lone "1" that neither engine reads alone is read with a known word drawn in front of it. On the sample all 42 fields match the hand-verified fixture; on a synthetic 15-line order (`samples/01-long-order-image.png`) all fields match its fixture too.
- **RapidOCR**, a second, independent engine (PaddleOCR models on ONNX Runtime, CPU, free), read with the same anchors. On the sample the two agree on 39 fields; 2 quantities are read only by Windows OCR and accepted by their format gate and the arithmetic.
- **Claude vision, optional plug-in.** Same schema through structured output; used when `ANTHROPIC_API_KEY` is set. Handles unseen layouts, photos and scans far better than label anchoring, at the cost of an API call and non-determinism.
- **Fixture, ground truth.** The hand-verified extraction next to the image; tests compare against it, and it runs the pipeline with no OCR or LLM.

**Validation (deterministic, for every extractor).** Each line `qty × unit net × (1 − disc/100) = line net`; lines sum to the net total; VAT by rate sums to the VAT total; net + VAT = gross; dates parse; a payment date is present when PAID; the payment method is one of the three the brief maps. Sample: 2 × 250.00 × 0.90 = 450.00; 3 × 40.00 = 120.00; net 570.00; VAT 108.30; gross 678.30. Any failure stops the run for manual review before Fakturama opens.

**Consensus rules.** Per field: readers agree → accepted; they differ → the one value that passes the field's format gate (SKU pattern, ISO country, zip, date, money), else the majority of 3+ readers, else the one combination that makes the order's arithmetic add up. An unresolved critical field (reference, SKU, quantity, price, VAT, totals, company, payment) or a required field nobody read stops the run before Fakturama opens, with every reader's value in the report. Claude joins as an extra vote when a key is set. This closes the gap the arithmetic leaves: a misread SKU or name. A local vision model (Ollama) was considered as another vote and rejected: reviewers can't be expected to run a 6 GB GPU model.

## 3. Control discovery (grounding)
Fakturama is an Eclipse RCP / SWT Java application. SWT wraps native Win32 controls, so most of them appear in the Windows UIA tree. (Java Access Bridge does not apply: SWT is not Swing.)

**What the probe found** (full dumps and screenshots kept outside this repo):
| Element | What UIA exposes | How the bot reaches it |
|---|---|---|
| Toolbar buttons (Order, Save, …), selector OK/Cancel, follow-up Invoice | Named `Button`, InvokePattern (e.g. "Create: New Order", "Save the current contents") | Name + control type, Invoke |
| Cust.Ref., Consultant, Total, VAT, Total Gross, Discount | Named `Edit`, ValuePattern | Name + control type, read/write Value |
| No., Date, Net/Gross combo | `Edit` / `ComboBox` with **empty Name**; a `Text` label ("No.", "Date") sits just before | Label-anchored: the label, then the next control of the expected type |
| Addresses and Items picker icons | **Unnamed** `Image` (Static), no Invoke | The *n*th image after the label (Addresses: 1st of 2, Items: 1st of 4); click the centre of its runtime rectangle |
| Items table; result lists in Select the address / Select a product | **Opaque `Pane`** (custom-drawn NatTable): no rows, cells or even headers; no Grid/Table pattern | Read by OCR inside the pane's UIA rectangle; edit by keyboard |
| Selector search box | Unnamed `Edit` after the "Search:" label, ValuePattern | Label-anchored |
| Dialogs (selectors, message boxes) | Child `Window` of the main Fakturama window, not top-level | Searched under the main window |

Runtime ids (`AutomationId`) are window handles that change every run, so they are never used as locators.

**Tiered locator, strongest first:**
1. **UIA by Name + control type** inside a known ancestor (the active editor tab or dialog), driven through patterns: Value for text, Invoke for buttons, ExpandCollapse/Selection for combos, Toggle for checkboxes.
2. **UIA label-anchored:** find the `Text` label, then the next sibling of the expected type. Covers No., Date, the price-mode combo and the search boxes.
3. **Runtime-rectangle click** for elements with no pattern (the picker icons): the click point is the centre of the element's UIA bounding rectangle, read at that moment.
4. **OCR restricted to a NatTable pane's UIA rectangle.** Needed to *read* selector rows (the exact-match and ambiguity rules in 2.3 and 3.3 compare visible Company, First Name, Name, ZIP, City or SKU) and item-line cells. As built: the pane is captured, its gridlines are found from pixel medians, and each cell is OCR'd on its own (padded, upscaled, retried at several scales); columns are matched by header text. A cell is edited by clicking the centre of its box, typing, Enter, Esc. OCR's O/I for 0/1 in codes is folded before comparing, and a truncated cell ("…") matches by prefix only, confirmed elsewhere (D-019, D-020).

**What the live build added** (2.2.1 quirks, D-016 to D-018, D-026): fields ignore UIA Value writes, so text is typed; the date fields are CDateTime widgets typed part by part; "Select a product" picks the row by itself when one remains, so every pick is read back from the new line; the left panel's New product fails depending on the active view, so the toolbar's is used; the Debtor's Payment list is filled when the editor opens, so a method created meanwhile needs the unsaved Debtor reopened; the Items grid shows ~1.5 rows unless the editor is maximised.

There are **no hardcoded coordinates**: every click point comes from a UIA rectangle at runtime, so window size, position and DPI don't matter.

**Waiting and stability.** No fixed sleeps. Waits poll for a condition: an editor tab with the expected title exists, a dialog appears or closes, or a result list keeps the same row count and content across two reads (this covers "wait for the list to stabilise").

## 4. The Order-first flow as ensure-steps
Each step is "ensure X": **check** whether X already holds (read from the UI), **act** only if not, then **verify** by reading back. A failed verify stops the run with a screenshot and the step name. Steps talk to a small `Driver` interface, implemented over UIA for the app and in memory for tests.

| Stage | Key steps (brief §) | Verified by |
|---|---|---|
| Open Order | Toolbar Order; keep the proposed No.; set Date and Cust.Ref.; Net price mode, With VAT (1.3–1.7) | Values read back from the fields |
| Debtor | Existing-contact icon → search the company → **exact match on Company, First Name, Name, ZIP and City** → OK; 0 rows → create; >1 or conflict → stop (2.1–2.4) | Invoice and delivery addresses on the Order match the source |
| Create Debtor | New Contact; fields; Main address with the Invoice role, plus a second address with the Delivery role when billing and delivery differ (see §6); Misc (alias, 0%, Net); Payment chosen in the open Debtor → if the list lacks it, create the method if missing via Data › terms of payment, with the brief's mapping, then reopen the unsaved Debtor so the list shows it (D-026); save once; reselect from the Order (2.5–2.13) | Reselection from the Order succeeds and the addresses match |
| Products, per line in order | Product icon → exact SKU → OK; else check or create the VAT in Data › VATs (name, value, code S), then New product (main toolbar, D-018) with gross = net × (1 + VAT/100), rounded to 2 places; save; reselect (3.1–3.12) | The selector finds the SKU |
| Line | Qty, U.Price, VAT, Discount (3.13–3.16) | Line price = qty × unit × (1 − disc) |
| Save Order | Totals equal the source; save once; Data › Documents shows one Order row (4.1–4.5) | Row: number, date, Cust.Ref., open, total |
| Invoice | Follow-up **Invoice** from the saved Order (not the toolbar); check the copied fields; payment method; if PAID: paid, date, full total; save (4.6–5.4) | Documents: Invoice state and total; the Order is still open |

**Exact-match rules are code, not judgement.** Strings are compared after trimming and Unicode normalisation. They are case-sensitive unless the brief says otherwise. A match "by similarity" is never accepted.

**Idempotency.** Cust.Ref. is the key. A re-run finds the saved Order with it and resumes; steps already satisfied are skipped; master data is searched before it is created. Two Orders with one Cust.Ref. stop for review.

## 5. Verification, fail-safes and evidence
- Every write is read back from the UI and compared after the UI's own formatting; a mismatch stops the run with expected vs actual.
- Before Save, Fakturama's VAT and Total (and Net, when shown) must equal the source within 0.01 and be in the order's currency. The probe found Fakturama showing £ (en-GB locale), so the currency must be set to EUR first (Preferences › General › Currency locale = Ireland); the check catches it.
- Before every step a guard checks Fakturama is the foreground window with no unexpected dialog. Each step has a timeout and bounded retries; saves are never retried.
- Kill switch: a `STOP` file in the run folder, or Ctrl+C, stops before the next step. `--dry-run` runs only the read-only steps; `--extract-only` never opens Fakturama; `--backup` copies the data folder first.
- Any stop writes `manual_review.json`: step, reason, expected vs actual, screenshots.
- The final check in Data › Documents compares the Order and Invoice rows with the source.
- Each run writes `runs/<run_id>/`: `order.json`, `run.jsonl` (per step: target, before, after, outcome, duration, screenshot; personal data masked), `summary.md`, and a screenshot after each step, which doubles as the evidence the brief asks for.

## 6. Tradeoffs and risks
| Choice | Gain | Cost / risk |
|---|---|---|
| UIA-first, OCR only to read | Robust to window size, position, DPI and theme | NatTable grids are opaque to UIA (confirmed), so selector rows and item cells need OCR + keyboard |
| Two free OCR engines in consensus, Claude as an optional vote, arithmetic always | Runs with no key or cost; misreads of text and numbers are caught before the UI | Label anchoring is tied to labelled layouts; ~25 s per image on CPU |
| Stop on ambiguity | Never corrupts master data | More manual stops on messy real data |
| State machine with read-back | Clear failure point; resumable | More code than a linear script |
| Python (`uiautomation`/`pywinauto`) | The role asks for strong Python; fast to write; good UIA bindings | Windows-only, which the app is anyway. C# with FlaUI has first-class UIA3 support and was the alternative; it would not change the NatTable problem |

**Decisions on gaps in the brief** (`docs/DECISIONS.md`): different billing and delivery addresses → the Main address takes the Invoice role and a second address the Delivery role (company line as additional name); an existing Debtor with a different delivery address → manual review, never edit master data. Fakturama's proposed Customer ID is kept; the image's CUST-1007 is only logged.

## 7. Built as a production bot
1. **A wrong entry is worse than none.** Ambiguity, disagreeing readers or a failed read-back stop the run with `manual_review.json`; nothing is guessed.
2. **Ensure-style, idempotent steps.** Re-running after a crash continues without duplicates (§4).
3. **Expect the UI to change.** Every target lives in one locator map keyed by meaning; `doctor` checks version, foreground, dialogs, currency, date format and every locator before a run, and `run` fails fast on it.
4. **Audit trail.** A run id, one log line per step with before/after values, personal data masked in logs (full values only in the run's extraction files), and `summary.md`.
5. **Three test levels.** Unit (extraction, consensus, ensure-steps on an in-memory Fakturama), locator smoke (`doctor` on the live app), end-to-end on clean and pre-populated data folders with backup/restore.

**Deliberately not built:** a job queue and workers across machines, metrics and alerting, a review UI for `manual_review.json`, locator maps versioned per Fakturama release.
