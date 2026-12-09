"""Orders longer than the Items grid shows at once (~12 lines), and dialogs logged to the run log."""
import json
from decimal import Decimal

import pytest

from order_bot import cli
from order_bot.fakturama.grid import LINE_DOWN, PAGE_DOWN, PAGE_UP, Row, merge_pages, read_all, scroll_to
from order_bot.flow.engine import Outcome, Runner
from order_bot.flow.ensure import build_steps
from order_bot.flow.fake import FakeFakturama
from order_bot.models import money


# --- grid paging over a fake pane ------------------------------------------------------------------

class FakeGrid:
    """A grid of `n` lines that shows `visible` at a time; a page-down moves `visible - 1` lines
    (one stays in view, as a real scrollbar does) and stops at the end."""

    def __init__(self, n: int, visible: int = 12):
        self.lines = [f"SKU-{i:02d}" for i in range(1, n + 1)]
        self.visible, self.top, self.pages = visible, 5, 0  # starts scrolled away from the top

    def max_top(self) -> int:
        return max(0, len(self.lines) - self.visible)

    def read(self, pane, columns):
        shown = self.lines[self.top:self.top + self.visible]
        return [Row({"Item No.": s}, (0, 30 * i, 100, 30 * i + 30), {"Qty.": (0, 30 * i, 50, 30 * i + 30)})
                for i, s in enumerate(shown)]

    def pager(self, pane, part) -> bool:
        step = self.visible - 1
        if part == PAGE_UP and self.top > 0:
            self.top = max(0, self.top - step)
        elif part == PAGE_DOWN and self.top < self.max_top():
            self.top = min(self.max_top(), self.top + step)
        elif part == LINE_DOWN:
            self.top = min(self.max_top(), self.top + 1)  # the button stays shown at the end
        else:
            return False  # Windows hides the part at that end
        self.pages += 1
        return True


class ClippedGrid(FakeGrid):
    """As Fakturama's: a half row shows under the last whole one, and the end view is aligned to
    the last row, so there the row above the first whole one is cut off under the header. Page
    down moves by pixels, so it would leave the view between rows: it is never used."""

    def read(self, pane, columns):
        rows = super().read(pane, columns)
        if self.top + self.visible < len(self.lines):
            rows.append(Row({"Item No.": "1 VIOL"}, (0, 210, 100, 220), clipped=True))
        if self.top == self.max_top() and self.top > 0:
            rows.insert(0, Row({"Item No.": "r. nil 1 no"}, (0, -10, 100, 0), clipped=True))
        return rows

    def pager(self, pane, part) -> bool:
        assert part != PAGE_DOWN, "page down leaves the view between rows"
        return super().pager(pane, part)


@pytest.mark.parametrize("n", [8, 15, 16, 30])
def test_read_all_reads_every_row_whole_once(n):
    g = ClippedGrid(n, visible=7)
    rows = read_all(None, ["Item No."], read=g.read, pager=g.pager)
    assert [r.cells["Item No."] for r in rows] == [f"SKU-{i:02d}" for i in range(1, n + 1)]


def test_scroll_to_reaches_the_last_row_line_by_line():
    g = ClippedGrid(16, visible=7)
    row = scroll_to(None, ["Item No."], lambda r: r.cells["Item No."] == "SKU-16", read=g.read, pager=g.pager)
    assert row.cells["Item No."] == "SKU-16"


@pytest.mark.parametrize("n", [1, 12, 13, 30])
def test_read_all_returns_every_line_once_in_order(n):
    g = FakeGrid(n)
    g.top = min(g.top, g.max_top())
    rows = read_all(None, ["Item No."], read=g.read, pager=g.pager)
    assert [r.cells["Item No."] for r in rows] == g.lines


def test_read_all_without_a_scrollbar_reads_the_one_page():
    g = FakeGrid(3)
    g.top = 0
    rows = read_all(None, ["Item No."], read=g.read, pager=lambda pane, part: False)
    assert [r.cells["Item No."] for r in rows] == g.lines


def test_scroll_to_brings_a_far_line_into_view():
    g = FakeGrid(30)
    row = scroll_to(None, ["Item No."], lambda r: r.cells["Item No."] == "SKU-27", read=g.read, pager=g.pager)
    assert row.cells["Item No."] == "SKU-27"
    assert "SKU-27" in [r.cells["Item No."] for r in g.read(None, None)]  # it is on screen now


def test_scroll_to_tries_the_current_view_first():
    g = FakeGrid(30)
    scroll_to(None, ["Item No."], lambda r: r.cells["Item No."] == "SKU-07", read=g.read, pager=g.pager)
    assert g.pages == 0


def test_scroll_to_missing_line_raises():
    g = FakeGrid(20)
    with pytest.raises(LookupError):
        scroll_to(None, ["Item No."], lambda r: r.cells["Item No."] == "NOPE", read=g.read, pager=g.pager)


def test_merge_pages():
    a, b, c, d = ({"x": k} for k in "abcd")
    assert merge_pages([a, b, c], [c, d]) == [d]
    assert merge_pages([a, b], [a, b]) == []         # didn't move: the end
    assert merge_pages([a, b], [c, d]) == [c, d]     # no overlap
    assert merge_pages([], [a]) == [a]


# --- a 15-line order through the whole flow (in-memory Fakturama) ------------------------------------

def long_order(sample_order, n=15):
    items = []
    for i in range(1, n + 1):
        it = sample_order.items[i % 2].model_copy(update={"sku": f"LONG-{i:02d}", "description": f"Item {i}"})
        items.append(it.model_copy(update={"line_net": it.computed_net}))
    net = money(sum(i.line_net for i in items))
    vat = money(net * Decimal("0.19"))
    return sample_order.model_copy(update={"items": items, "net_total": net, "vat_total": vat,
                                           "gross_total": net + vat})


def test_fifteen_line_order_simulated_end_to_end(sample_order, tmp_path):
    order = long_order(sample_order)
    fake = FakeFakturama()
    result = Runner(tmp_path / "run", retry_delay=0).run(build_steps(order), {"order": order, "driver": fake})
    assert result.outcome is Outcome.OK, result.reason
    saved = next(d for d in fake.db.documents if d["kind"] == "Order")
    assert len(saved["lines"]) == 15 and saved["total"] == order.gross_total
    assert len(fake.db.products) == 15


def test_fifteen_line_order_via_cli_simulate(sample_order, tmp_path, monkeypatch):
    import order_bot.audit as audit

    monkeypatch.setattr(audit, "RUNS_DIR", tmp_path)
    path = tmp_path / "long.json"
    path.write_text(long_order(sample_order).model_dump_json(), encoding="utf-8")
    assert cli.main(["run", "--order-json", str(path), "--simulate"]) == 0
    (run_dir,) = [p for p in tmp_path.iterdir() if p.is_dir()]
    events = [json.loads(ln) for ln in (run_dir / "run.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sum(1 for e in events if e.get("step", "").startswith("ensure_line_") and e.get("outcome") == "ok") == 15


# --- dialogs the driver closed go to the run log --------------------------------------------------------

def test_dismissed_dialogs_are_logged(sample_order, tmp_path):
    class Informing(FakeFakturama):
        def select_contact(self, contact_id):
            super().select_contact(contact_id)
            self.notes.append("Northstar Office GmbH has already ordered 1 times")

    fake = Informing()
    fake.notes = []
    out = tmp_path / "run"
    result = Runner(out, retry_delay=0).run(build_steps(sample_order), {"order": sample_order, "driver": fake})
    assert result.outcome is Outcome.OK
    events = [json.loads(ln) for ln in (out / "run.jsonl").read_text(encoding="utf-8").splitlines()]
    notes = [e for e in events if e["event"] == "dialog_dismissed"]
    assert len(notes) == 1 and notes[0]["step"] == "ensure_debtor_selected" and "already ordered" in notes[0]["text"]
    assert fake.notes == []
