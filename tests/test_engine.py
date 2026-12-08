import json

from order_bot.flow.engine import ManualReview, Outcome, Runner, Step
from order_bot.flow.stages import build_steps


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


def test_save_steps_never_retry(sample_order):
    saves = [s for s in build_steps(sample_order) if s.name.startswith(("save_", "create_", "ensure_vat"))]
    assert saves and all(s.retries == 0 for s in saves)


def test_one_product_branch_per_item(sample_order):
    names = [s.name for s in build_steps(sample_order)]
    assert names.count("select_product_1") == 1 and names.count("complete_line_2") == 1
