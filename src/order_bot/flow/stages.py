"""The brief's Order-first flow as steps (stages 1-5). Built in order; unfinished steps raise
NotImplementedError, which the engine turns into a clean manual-review stop at that step.

Steps that click Save run with retries=0: the brief says each editor is saved exactly once.
Every field write goes through `safety.write_and_verify` (read-back); read-only steps are marked
writes=False so they also run in a dry run.
"""
from __future__ import annotations

from order_bot.fakturama import locator as L
from order_bot.flow.engine import Ctx, Step
from order_bot.models import Order

NEW_ORDER_BUTTON = "Create: New Order"
SAVE_BUTTON = "Save the current contents"


def _todo(what: str):
    def action(ctx: Ctx) -> None:
        raise NotImplementedError(what)

    return action


# --- stage 1: open the Order ------------------------------------------------------------------

def preflight(ctx: Ctx) -> None:
    """Read-only: Fakturama is open and the controls the flow starts with are where the probe found them."""
    win = L.main_window(timeout=5)
    for name in (NEW_ORDER_BUTTON, SAVE_BUTTON):
        L.by_name(win, "ButtonControl", name)
    ctx["win"] = win


def check_no_duplicate(ctx: Ctx) -> None:
    """D-008: an Order with this Cust.Ref. must not exist yet (Data › Documents)."""
    if ctx.get("skip_duplicate_check"):
        return
    raise NotImplementedError("searching Data › Documents for the Cust.Ref. is not built yet; "
                              "pass --skip-duplicate-check to go on knowingly")


def open_new_order(ctx: Ctx) -> None:
    win = L.main_window()
    L.invoke(L.by_name(win, "ButtonControl", NEW_ORDER_BUTTON))
    ctx["order_tab"] = L.wait_until(lambda: L.by_name(win, "TabItemControl", "New Order"), what="New Order tab")
    ctx["win"] = win


def order_number_proposed(ctx: Ctx) -> bool:
    number = L.get_value(L.by_label(ctx["win"], "No.", "EditControl"))
    ctx["order_no"] = number
    return bool(number.strip())  # 1.4: leave the proposed No. unchanged, just record it


def set_cust_ref(ctx: Ctx) -> None:
    from order_bot.fakturama.safety import write_and_verify

    order: Order = ctx["order"]
    write_and_verify(L.by_name(ctx["win"], "EditControl", "Cust.Ref."), order.external_ref, "Cust.Ref.")


def cust_ref_set(ctx: Ctx) -> bool:
    return L.get_value(L.by_name(ctx["win"], "EditControl", "Cust.Ref.")) == ctx["order"].external_ref


def stage1(order: Order) -> list[Step]:
    return [
        Step("preflight", preflight, writes=False, retries=0, brief_ref="-"),
        Step("check_no_duplicate_order", check_no_duplicate, writes=False, retries=0, brief_ref="D-008"),
        Step("open_new_order", open_new_order, order_number_proposed, brief_ref="1.3-1.4"),
        Step("set_date", _todo("Date field: type the date in Fakturama's display format and read it back"),
             brief_ref="1.5"),
        Step("set_cust_ref", set_cust_ref, cust_ref_set, brief_ref="1.6"),
        Step("price_mode_net", _todo("Net/Gross combo (unnamed, label-anchored after Date)"), brief_ref="1.7"),
    ]


# --- stage 2: Debtor ----------------------------------------------------------------------------

def stage2(order: Order) -> list[Step]:
    return [
        Step("select_debtor", _todo("Addresses icon 0 → search Company → OCR rows → exact match"),
             brief_ref="2.1-2.4"),
        Step("create_debtor", _todo("New Contact editor; Main address Invoice role, Delivery address if different"),
             retries=0, brief_ref="2.5-2.11"),
        Step("reselect_debtor", _todo("Reselect the saved Debtor from the Order and check both addresses"),
             brief_ref="2.12-2.13"),
    ]


# --- stage 3: Products and lines ---------------------------------------------------------------

def stage3(order: Order) -> list[Step]:
    steps: list[Step] = []
    for n, item in enumerate(order.items, start=1):
        steps += [
            Step(f"select_product_{n}", _todo(f"Items icon 0 → search {item.sku} → exact SKU"), brief_ref="3.2-3.3"),
            Step(f"ensure_vat_{n}", _todo(f"Data › VATs: 'VAT {item.vat_pct}%' with code S"), retries=0,
                 brief_ref="3.4-3.6"),
            Step(f"create_product_{n}", _todo(f"New product {item.sku}, gross {item.product_gross_price}"), retries=0,
                 brief_ref="3.7-3.12"),
            Step(f"complete_line_{n}", _todo(f"Qty {item.quantity}, discount {item.discount_pct}%, price "
                                              f"{item.computed_net}: keyboard edits, OCR read-back"),
                 brief_ref="3.13-3.16"),
        ]
    return steps


# --- stage 4: save the Order, follow-up Invoice -------------------------------------------------

def check_order_totals(ctx: Ctx) -> None:
    from order_bot.fakturama.safety import check_totals

    check_totals(ctx["win"], ctx["order"])  # raises ManualReview with expected vs shown


def stage4(order: Order) -> list[Step]:
    return [
        Step("check_order_totals", check_order_totals, writes=False, retries=0, brief_ref="4.1-4.3"),
        Step("save_order", _todo("Invoke Save once"), retries=0, brief_ref="4.4"),
        Step("verify_order_row", _todo("Data › Documents: one Order row with No., Date, Cust.Ref., open, Total"),
             brief_ref="4.5"),
        Step("follow_up_invoice", _todo("Create a follow-up document › Invoice (not the toolbar)"), retries=0,
             brief_ref="4.6-4.7"),
    ]


# --- stage 5: Invoice payment and final check ---------------------------------------------------

def stage5(order: Order) -> list[Step]:
    pay = order.payment
    paid = f"paid on {pay.paid_on}, value = invoice total" if pay.status == "PAID" else "leave paid clear"
    return [
        Step("invoice_copied_fields", _todo("Cust.Ref., addresses, lines and totals copied from the Order"),
             brief_ref="5.1"),
        Step("invoice_payment", _todo(f"payment method {pay.method}; {paid}"), brief_ref="5.2-5.3"),
        Step("save_invoice", _todo("Invoke Save once"), retries=0, brief_ref="5.4"),
        Step("final_verification", _todo("Data › Documents: Invoice state and total; Order still open"),
             brief_ref="5.5-5.6"),
    ]


def build_steps(order: Order) -> list[Step]:
    return stage1(order) + stage2(order) + stage3(order) + stage4(order) + stage5(order)
