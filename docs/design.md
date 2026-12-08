# Design: Fakturama image-to-cash automation

## 1. Goal and shape
One order image in; one saved Order and one linked, correctly paid Invoice out. Master data (Debtor, Payment Method, VAT, Product) is created only when the Order's own selectors can't find an exact match. Every step is checked before the next one. When anything is ambiguous, the bot stops and says why rather than guessing.

The system has three parts, run in this order:

```
image ──► 1. Extract ──► order.json ──► 2. Validate ──► 3. Drive Fakturama (UIA) ──► verified records + run log
             (Windows OCR,               (arithmetic,        (Order-first state
              or Claude vision)           formats, rules)      machine, read-back checks)
```

Extraction and validation finish before Fakturama is touched, so a bad read never reaches the app.

## 2. Image extraction
Every extractor fills the same typed (pydantic) model: order date and external reference; company, contact, alias, e-mail, phone; billing and delivery address; payment method, paid status, payment date; per item SKU, description, quantity, unit, unit net, discount %, VAT %, line net; net, VAT and gross totals. Values are captured as printed; normalisation happens in code (dates to ISO, amounts to `Decimal`, "10%" to 10).

Interchangeable extractors (`--extractor`); the default, **consensus**, runs two independent free OCR engines and compares them field by field:
- **Windows OCR.** The built-in Windows OCR engine (no key, no cost, offline). Each value is found relative to the OCR box of its printed label (the nearest line below whose x-range overlaps), so no pixel positions are stored. The items table is split by its own vertical rule lines, each column named by its header, and every cell is re-read alone at 3× scale (a whole-page read garbled 3 of 16 item cells); confusable SKU letters get a second read. On the sample all 42 fields match the hand-verified fixture.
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
4. **OCR restricted to a NatTable pane's UIA rectangle.** Needed to *read* selector rows (the exact-match and ambiguity rules in 2.3 and 3.3 compare visible Company, First Name, Name, ZIP, City or SKU) and to locate item-line cells. Row/cell positions come from OCR word boxes inside that rectangle; cell edits use keyboard navigation (Tab/arrows, type, Enter) after focusing the pane through UIA.

There are **no hardcoded coordinates**: every click point is derived from a UIA rectangle at runtime, so window size, position and DPI don't matter. Item lines are verified through the named totals (Total, VAT, Total Gross), which are exposed with Value, plus OCR of the line's Price cell.

**Waiting and stability.** No fixed sleeps. Waits poll for a condition: an editor tab with the expected title exists, a dialog appears or closes, or a result list keeps the same row count and content across two reads (this covers "wait for the list to stabilise").

**Discovery first.** `uia_probe.py` dumps the full UIA tree (types, names, ids, patterns) of each screen the flow touches. The locator tables are written from those dumps; the table above is the result.

## 4. The Order-first flow as a state machine
Each step has a **precondition** (which window or tab is active), an **action**, and a **postcondition** that is read back from the UI. A failed postcondition stops the run with a screenshot and the step name.

| Stage | Key steps (brief §) | Verified by |
|---|---|---|
| Open Order | Toolbar Order; keep the proposed No.; set Date and Cust.Ref.; Net price mode, With VAT (1.3–1.7) | Values read back from the fields |
| Debtor | Existing-contact icon → search the company → **exact match on Company, First Name, Name, ZIP and City** → OK; 0 rows → create; >1 or conflict → stop (2.1–2.4) | Invoice and delivery addresses on the Order match the source |
| Create Debtor | New Contact; fields; Main address with the Invoice role, plus a second address with the Delivery role when billing and delivery differ (see §6); Misc (alias, 0%, Net); Payment → create the method if missing via Data › terms of payment, with the brief's mapping; save once; reselect from the Order (2.5–2.13) | Reselection from the Order succeeds and the addresses match |
| Products, per line in order | Product icon → exact SKU → OK; else check or create the VAT in Data › VATs (name, value, code S), then New product with gross = net × (1 + VAT/100), rounded to 2 places; save; reselect (3.1–3.12) | The selector finds the SKU |
| Line | Qty, U.Price, VAT, Discount (3.13–3.16) | Line price = qty × unit × (1 − disc) |
| Save Order | Totals equal the source; save once; Data › Documents shows one Order row (4.1–4.5) | Row: number, date, Cust.Ref., open, total |
| Invoice | Follow-up **Invoice** from the saved Order (not the toolbar); check the copied fields; payment method; if PAID: paid, date, full total; save (4.6–5.4) | Documents: Invoice state and total; the Order is still open |

**Exact-match rules are code, not judgement.** Strings are compared after trimming and Unicode normalisation. They are case-sensitive unless the brief says otherwise. A match "by similarity" is never accepted.

**Idempotency.** Master data is always searched through the selector before it is created, so a re-run finds what a crashed run made. For documents, Cust.Ref. is the key: if Data › Documents already has an Order with it, the bot stops for manual review. The run log records the step reached, so a human can finish or delete a half-saved Order.

## 5. Verification, fail-safes and evidence
- Every write is read back from the UI and compared after the UI's own formatting; a mismatch stops the run with expected vs actual.
- Before Save, Fakturama's VAT and Total (and Net, when shown) must equal the source within 0.01 and be in the order's currency. The probe found Fakturama showing £ (en-GB locale), so the currency must be set to EUR first; the check catches it.
- Before every step a guard checks Fakturama is the foreground window with no unexpected dialog. Each step has a timeout and bounded retries; saves are never retried.
- Kill switch: a `STOP` file in the run folder, or Ctrl+C, stops before the next step. `--dry-run` runs only the read-only steps; `--extract-only` never opens Fakturama; `--backup` copies the data folder first.
- Any stop writes `manual_review.json`: step, reason, expected vs actual, screenshots.
- The final check in Data › Documents compares the Order and Invoice rows with the source.
- Each run writes `output/<timestamp>/`: the extracted `order.json`, the validation report, a step log, and a screenshot after each stage. The screenshots double as the annotated evidence the brief asks for.

## 6. Tradeoffs and risks
| Choice | Gain | Cost / risk |
|---|---|---|
| UIA-first, OCR only to read | Robust to window size, position, DPI and theme | NatTable grids are opaque to UIA (confirmed), so selector rows and item cells need OCR + keyboard |
| Two free OCR engines in consensus, Claude as an optional vote, arithmetic always | Runs with no key or cost; misreads of text and numbers are caught before the UI | Label anchoring is tied to labelled layouts; ~25 s per image on CPU |
| Stop on ambiguity | Never corrupts master data | More manual stops on messy real data |
| State machine with read-back | Clear failure point; resumable | More code than a linear script |
| Python (`uiautomation`/`pywinauto`) | The role asks for strong Python; fast to write; good UIA bindings | Windows-only, which the app is anyway. C# with FlaUI has first-class UIA3 support and was the alternative; it would not change the NatTable problem |

**Decisions on gaps in the brief** (logged in `docs/DECISIONS.md`):
- **Different billing and delivery addresses.** Step 2.8 covers only the identical case. The Main address gets only the Invoice role, and a second address gets the Delivery role, with the delivery company line ("Northstar Office Warehouse") as its additional name. If the two are identical, one address takes both roles, as in 2.8. If an existing Debtor matches the billing data but has a different delivery address, the bot stops for manual review; it never edits master data.
- **Customer ID.** Fakturama's proposed Customer ID is kept, as the brief says. The image's CUST-1007 is only written to the run log.

## 7. What a 5-hour build covers first
1. Extraction + validation on the sample (offline OCR and fixture, unit-tested).
2. UIA probe dumps and locator tables.
3. Open Order → select an existing Debtor and Product → save the Order → follow-up Invoice → mark paid → verify (the happy path, with master data pre-created once by hand).
4. Then the creation branches: Debtor, Payment Method, VAT, Product.

Anything not reached is listed in the README under "What's left".
