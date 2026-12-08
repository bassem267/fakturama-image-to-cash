import json

from order_bot.flow.engine import ManualReview, Outcome, Runner, Step
from order_bot.flow.ensure import build_steps


def events(runner):
    return [json.loads(line) for line in runner.log_path.read_text(encoding="utf-8").splitlines()]


def test_all_steps_ok(tmp_path):
    shots = []
    runner = Runner(tmp_path, screenshot=lambda p: shots.append(p.name), retry_delay=0)
    ctx = {"n": 0}
    steps = [Step("a", lambda c: c.update(n=c["n"] + 1), lambda c: c["n"] == 1),
             Step("b", lambda c: None)]
    result = runner.run(steps, ctx)
    assert result.outcome is Outcome.OK and result.steps_done == ["a", "b"]
    assert shots == ["01-a.png", "02-b.png"]
    assert events(runner)[-1]["event"] == "run_done"


def test_retry_then_ok(tmp_path):
    runner = Runner(tmp_path, retry_delay=0)
    attempts = []
    step = Step("flaky", lambda c: attempts.append(1), lambda c: len(attempts) >= 2, retries=2)
    assert runner.run([step]).outcome is Outcome.OK
    assert [e["event"] for e in events(runner)] == ["attempt_failed", "step", "run_done"]


def test_failed_verify_stops_the_run(tmp_path):
    runner = Runner(tmp_path, retry_delay=0)
    ran = []
    steps = [Step("bad", lambda c: None, lambda c: False, retries=1), Step("never", lambda c: ran.append(1))]
    result = runner.run(steps)
    assert result.outcome is Outcome.MANUAL_REVIEW and result.stopped_at == "bad"
    assert ran == []


def test_manual_review_is_not_retried(tmp_path):
    runner = Runner(tmp_path, retry_delay=0)
    calls = []

    def ambiguous(ctx):
        calls.append(1)
        raise ManualReview("2 Debtors match exactly")

    result = runner.run([Step("select_debtor", ambiguous, retries=3)])
    assert result.reason == "2 Debtors match exactly" and calls == [1]


def test_save_and_create_steps_never_retry(sample_order):
    steps = {s.name: s for s in build_steps(sample_order)}
    for name in ("ensure_order_saved", "ensure_invoice_saved", "ensure_invoice_linked", "ensure_debtor_selected",
                 "ensure_product_1"):
        assert steps[name].retries == 0, name


def test_product_then_line_per_item_in_source_order(sample_order):
    names = [s.name for s in build_steps(sample_order) if s.name.startswith(("ensure_product_", "ensure_line_"))]
    assert names == ["ensure_product_1", "ensure_line_1", "ensure_product_2", "ensure_line_2"]  # 3.1, 3.17
    assert not any(s.name.startswith(("ensure_vat_", "ensure_payment_method")) for s in build_steps(sample_order))


def test_already_satisfied_step_does_nothing(tmp_path):
    runner = Runner(tmp_path, retry_delay=0)
    acted = []
    result = runner.run([Step("x", lambda c: acted.append(1), check=lambda c: True, target="X")])
    assert result.outcome is Outcome.OK and acted == [] and result.steps_done == []
    line = [e for e in events(runner) if e["event"] == "step"][0]
    assert line["outcome"] == "already_satisfied" and line["target"] == "X" and "duration_ms" in line


def test_check_is_the_default_verify(tmp_path):
    state = {"done": False}
    step = Step("x", lambda c: state.update(done=True), check=lambda c: state["done"])
    assert Runner(tmp_path).run([step]).steps_done == ["x"]
    broken = Step("y", lambda c: None, check=lambda c: False, retries=0)
    assert Runner(tmp_path / "2").run([broken]).outcome is Outcome.MANUAL_REVIEW


def test_log_has_before_after_and_run_id(tmp_path):
    state = {"v": "old"}
    runner = Runner(tmp_path / "20261208-170000-abcd")
    runner.run([Step("x", lambda c: state.update(v="new"), observe=lambda c: state["v"])])
    line = [e for e in events(runner) if e["event"] == "step"][0]
    assert (line["before"], line["after"], line["run_id"]) == ("old", "new", "20261208-170000-abcd")
