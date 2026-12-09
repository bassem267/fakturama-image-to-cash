"""Engine fail-safes (kill switch, guard, timeout, dry run, manual_review.json) and UI value checks."""
from __future__ import annotations

import json
from decimal import Decimal

import pytest

from order_bot.fakturama.safety import parse_display_date, parse_display_money, same_value, totals_mismatches
from order_bot.flow.engine import STOP_FILE, ManualReview, Outcome, Runner, Step


def review(tmp_path):
    return json.loads((tmp_path / "manual_review.json").read_text(encoding="utf-8"))


def test_kill_switch_stops_before_next_step(tmp_path):
    runner = Runner(tmp_path, retry_delay=0)
    ran = []
    steps = [Step("a", lambda c: (tmp_path / STOP_FILE).touch()), Step("b", lambda c: ran.append("b"))]
    result = runner.run(steps)
    assert result.outcome is Outcome.MANUAL_REVIEW and result.stopped_at == "b" and ran == []
    assert "kill switch" in review(tmp_path)["reason"]


def test_ctrl_c_stops_cleanly(tmp_path):
    def interrupt(ctx):
        raise KeyboardInterrupt

    result = Runner(tmp_path, retry_delay=0).run([Step("a", interrupt)])
    assert result.outcome is Outcome.MANUAL_REVIEW and (tmp_path / "manual_review.json").exists()


def test_guard_blocks_step(tmp_path):
    ran = []
    runner = Runner(tmp_path, guard=lambda step: "unexpected dialog 'Error'" if step.name == "b" else None)
    result = runner.run([Step("a", lambda c: ran.append("a")), Step("b", lambda c: ran.append("b"))])
    assert ran == ["a"] and result.stopped_at == "b"
    assert review(tmp_path)["reason"] == "guard: unexpected dialog 'Error'"


def test_timeout_counts_as_failure(tmp_path):
    import time

    step = Step("slow", lambda c: time.sleep(0.05), timeout=0.01, retries=1)
    result = Runner(tmp_path, retry_delay=0).run([step])
    assert result.outcome is Outcome.MANUAL_REVIEW and "timed out" in result.reason


def test_dry_run_runs_reads_and_skips_writes_and_everything_after(tmp_path):
    ran = []
    steps = [Step("read1", lambda c: ran.append("read1"), writes=False),
             Step("write", lambda c: ran.append("write")),
             Step("read2", lambda c: ran.append("read2"), writes=False)]
    result = Runner(tmp_path, dry_run=True).run(steps)
    assert result.outcome is Outcome.OK and ran == ["read1"]


def test_dry_run_evaluates_checks_of_write_steps(tmp_path):
    acted = []
    steps = [Step("done_already", lambda c: acted.append(1), check=lambda c: True),
             Step("needs_work", lambda c: acted.append(2), check=lambda c: False),
             Step("later", lambda c: acted.append(3), check=lambda c: True)]
    ctx = {}
    Runner(tmp_path, dry_run=True).run(steps, ctx)
    assert acted == [] and ctx["_already_satisfied"] == ["done_already"]  # "later" is skipped, not checked


def test_manual_review_file_has_expected_and_actual(tmp_path):
    def mismatch(ctx):
        raise ManualReview("read-back mismatch in Cust.Ref.", {"expected": "WEB-1", "actual": "WEB-"})

    result = Runner(tmp_path, screenshot=lambda p: p.write_bytes(b"png"), retry_delay=0).run([Step("set", mismatch)])
    data = review(tmp_path)
    assert data["step"] == "set" and data["details"] == {"expected": "WEB-1", "actual": "WEB-"}
    assert data["screenshots"] and (tmp_path / data["screenshots"][0]).exists()
    assert result.review_path == tmp_path / "manual_review.json"


@pytest.mark.parametrize("text, value", [
    ("€570.00", "570.00"), ("570,00 €", "570.00"), ("£1,234.50", "1234.50"), ("1.234,50", "1234.50"),
    ("EUR 108.30", "108.30"), ("678.3", "678.3"),
])
def test_parse_display_money(text, value):
    assert parse_display_money(text) == Decimal(value)


def test_parse_display_date_formats():
    for text in ("2026-07-14", "14 Jul 2026", "14.07.2026", "14/07/2026"):
        assert parse_display_date(text).isoformat() == "2026-07-14"


def test_read_back_comparison():
    assert same_value("date", "2026-07-14", "14 Jul 2026")
    assert same_value("money", "250.00", "€250.00")
    assert not same_value("money", "250.00", "€205.00")
    assert same_value("text", "WEB-2026-0714-A17", "WEB-2026-0714-A17 ")
    assert not same_value("text", "WEB-2026-0714-A17", "WEB-2026-0714-A1")


def test_totals_check():
    want = {"VAT": Decimal("108.30"), "Total": Decimal("678.30")}
    assert totals_mismatches({"VAT": "€108.30", "Total": "€678.30"}, want, "EUR") == []
    assert totals_mismatches({"VAT": "€108.30", "Total": "€678.32"}, want, "EUR") == [
        "Total: Fakturama shows €678.32, the order says 678.30"]
    assert any("currency" in p for p in totals_mismatches({"VAT": "£108.30", "Total": "£678.30"}, want, "EUR"))
    assert totals_mismatches({"VAT": "€108.30"}, want, "EUR") == ["Total: field not found"]


def test_dry_run_stops_when_a_check_finds_something_for_a_person(tmp_path):
    def two_orders(ctx):
        raise ManualReview("2 Orders have Cust.Ref. WEB-1", {"numbers": ["PO000001", "PO000002"]})

    result = Runner(tmp_path, dry_run=True).run([Step("ensure_order_open", lambda c: None, check=two_orders)])
    assert result.outcome is Outcome.MANUAL_REVIEW and result.stopped_at == "ensure_order_open"
    assert review(tmp_path)["reason"] == "2 Orders have Cust.Ref. WEB-1"


def test_backup_refuses_a_folder_that_contains_the_run_folder(tmp_path):
    from order_bot.fakturama.safety import backup_data_folder

    run_dir = tmp_path / "runs" / "r1"
    run_dir.mkdir(parents=True)
    with pytest.raises(ValueError, match="contains the run folder"):
        backup_data_folder(tmp_path, run_dir)
    with pytest.raises(FileNotFoundError):
        backup_data_folder(tmp_path / "missing", run_dir)
    data = tmp_path / "fakturama-data"
    (data / "Database").mkdir(parents=True)
    (data / "Database" / "Database.script").write_text("x", encoding="utf-8")
    (data / "Database" / "Database.lck").write_text("x", encoding="utf-8")
    copy = backup_data_folder(data, run_dir)
    assert (copy / "Database" / "Database.script").exists() and not (copy / "Database" / "Database.lck").exists()


def _cli_run(monkeypatch, tmp_path, *argv):
    import order_bot.audit as audit
    from order_bot import cli

    monkeypatch.setattr(audit, "RUNS_DIR", tmp_path / "runs")
    code = cli.main(["run", *argv])
    (run_dir,) = [p for p in (tmp_path / "runs").iterdir() if p.is_dir()]
    return code, json.loads((run_dir / "manual_review.json").read_text(encoding="utf-8"))


def test_backup_without_a_data_folder_stops_before_anything_else(monkeypatch, tmp_path):
    monkeypatch.delenv("FAKTURAMA_DATA", raising=False)
    code, stop = _cli_run(monkeypatch, tmp_path, "--order-json", str(tmp_path / "unused.json"), "--backup")
    assert code == 4 and stop["step"] == "backup" and "--data-dir" in stop["reason"]


def test_an_order_that_cannot_be_read_is_a_stop_not_a_traceback(monkeypatch, tmp_path):
    code, stop = _cli_run(monkeypatch, tmp_path, "--order-json", str(tmp_path / "missing.json"), "--simulate")
    assert code == 2 and "could not be read" in stop["reason"]


def test_a_malformed_order_json_is_a_stop_not_a_traceback(monkeypatch, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"external_ref": "WEB-1"}', encoding="utf-8")
    code, stop = _cli_run(monkeypatch, tmp_path, "--order-json", str(bad), "--simulate")
    assert code == 2 and "could not be read" in stop["reason"]
