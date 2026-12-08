# Design: Fakturama image-to-cash automation

## 1. Goal and shape
One order image in; one saved Order and one linked, correctly paid Invoice out. Master data (Debtor, Payment Method, VAT, Product) is created only when the Order's own selectors can't find an exact match. Every step is checked before the next one. When anything is ambiguous, the bot stops and says why rather than guessing.

The system has three parts, run in this order:

```
image ──► 1. Extract ──► order.json ──► 2. Validate ──► 3. Drive Fakturama (UIA) ──► verified records + run log
             (LLM vision,                (arithmetic,        (Order-first state
              OCR cross-check)            formats, rules)      machine, read-back checks)
```

Extraction and validation finish before Fakturama is touched. A bad read never reaches the app.

## 2. Image extraction
**Primary: a vision LLM with a strict schema.** The image goes to a Claude vision model with a JSON schema for every field the brief lists:
- order date and external reference;
- company, contact first/last name, alias, e-mail, phone;
- billing and delivery address (street, ZIP, city, country);
- payment method, paid status, payment date;
- per item: SKU, description, quantity, unit, unit net price, discount %, VAT %, line net;
- net, VAT and gross totals.

The model returns exact strings as printed, parsed straight into a typed (pydantic) model, so a missing or malformed field fails at once. Normalisation is done in code, not by the model: dates to ISO, decimals to `Decimal`, "Bank Transfer" kept verbatim.

**Cross-check: OCR.** Windows OCR (or Tesseract) reads the same image. The bot checks that every identifier the LLM returned (SKUs, reference, ZIPs, amounts) appears in the OCR text. This guards against a model "correcting" a SKU or inventing a digit. A mismatch fails extraction.

**Validation (deterministic).** These checks run in code:
- each line: `qty × unit net × (1 − disc/100) = line net`;
- the sum of lines equals the net total;
- the sum of VAT by rate equals the VAT total;
- net + VAT equals the gross total;
- dates parse; the paid status is one of a known set;
- a payment date is required only when the status is PAID;
- the payment method is one of the three the brief maps.

For the sample, the checks are: 2 × 250.00 × 0.90 = 450.00; 3 × 40.00 = 120.00; net 570.00; VAT 19% = 108.30; gross 678.30. If any check fails, the run stops for manual review before opening Fakturama.

*Tradeoff:* the LLM handles layout variety (photos, scans, other templates) far better than template OCR. It costs an API call and isn't deterministic, so the arithmetic and OCR checks are what make it trustworthy. On a typed, synthetic image like the sample, OCR alone would probably work, but it would break on the first new layout.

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

**Idempotency.** Before creating anything, the bot has already searched for it through the selector. Re-running after a crash therefore finds what was created rather than duplicating it. For documents, the extracted External Reference (Cust.Ref.) is the idempotency key: before opening a New Order, the bot searches Data › Documents for that Cust.Ref.; if an Order already exists, it stops for manual review instead of creating a duplicate. The run log records the step reached so a human can finish or delete a half-saved Order.

## 5. Verification and evidence
- Every postcondition is read back from the UI, not assumed from what was typed.
- The final check in Data › Documents compares the Order and Invoice rows with the source.
- Each run writes `output/<timestamp>/`: the extracted `order.json`, the validation report, a step log, and a screenshot after each stage. The screenshots double as the annotated evidence the brief asks for.
- *Optional, test-only oracle:* Fakturama keeps its data in a local embedded database (HSQLDB files in its data folder). In tests, a read-only query after a run can double-check the persisted values independently of the UI. It never drives the flow, because the brief asks for verification through the app.

## 6. Tradeoffs and risks
| Choice | Gain | Cost / risk |
|---|---|---|
| UIA-first, OCR only to read | Robust to window size, position, DPI and theme | NatTable grids are opaque to UIA (confirmed), so selector rows and item cells need OCR + keyboard |
| LLM extraction + OCR cross-check + arithmetic | Handles new layouts; errors are caught before the UI | API dependency and cost; needs a key |
| Stop on ambiguity | Never corrupts master data | More manual stops on messy real data |
| State machine with read-back | Clear failure point; resumable | More code than a linear script |
| Python (`uiautomation`/`pywinauto`) | The role asks for strong Python; fast to write; good UIA bindings | Windows-only, which the app is anyway. C# with FlaUI has first-class UIA3 support and was the alternative; it would not change the NatTable problem |

**Decisions on gaps in the brief** (logged in `docs/DECISIONS.md`):
- **Different billing and delivery addresses.** Step 2.8 covers only the identical case. The Main address gets only the Invoice role, and a second address gets the Delivery role, with the delivery company line ("Northstar Office Warehouse") as its additional name. If the two are identical, one address takes both roles, as in 2.8. If an existing Debtor matches the billing data but has a different delivery address, the bot stops for manual review; it never edits master data.
- **Customer ID.** Fakturama's proposed Customer ID is kept, as the brief says. The image's CUST-1007 is only written to the run log.

## 7. What a 5-hour build covers first
1. Extraction + validation on the sample (offline, unit-tested).
2. UIA probe dumps and locator tables.
3. Open Order → select an existing Debtor and Product → save the Order → follow-up Invoice → mark paid → verify (the happy path, with master data pre-created once by hand).
4. Then the creation branches: Debtor, Payment Method, VAT, Product.

Anything not reached is listed in the README under "What's left".
