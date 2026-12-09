"""A small step engine with fail-safes. Steps are "ensure X" (D-012):

  check(ctx)  is X already true?  → yes: logged as already_satisfied, nothing is done
  action(ctx) make X true         → then verify(ctx) (defaults to check) must pass

so a run that crashed half-way is simply run again: finished steps are skipped, nothing is
duplicated. Bounded retries, a JSON-lines audit log (one line per step: target, before, after,
outcome, duration, screenshot) and a screenshot after every step that acted. A step that can't be verified
never lets the next one start.

Fail-safes checked around every step:
  kill switch     a file named STOP in the run folder (or Ctrl+C) stops the run before the next step
  guard           e.g. Fakturama must be the foreground window and show no unexpected dialog
  timeout         an attempt that overruns `Step.timeout` counts as failed (waits inside actions are
                  bounded too, through `locator.wait_until`)
  retries         bounded; steps that save use retries=0
  dry run         read-only steps run until the first step that writes; that step and all later
                  ones are skipped

Outcomes:
  ok                 verify passed
  already_satisfied  check passed before acting; nothing was done
  retry          verify failed or a transient error; the action runs again (up to `retries` extra times)
  manual_review  a ManualReview was raised, a fail-safe tripped, or retries ran out: the run stops and
                 writes manual_review.json
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


class Outcome(StrEnum):
    OK = "ok"
    ALREADY = "already_satisfied"
    RETRY = "retry"
    SKIPPED = "skipped"
    MANUAL_REVIEW = "manual_review"


class ManualReview(Exception):
    """Raise from any action or check to stop the run for a human. `details` lands in manual_review.json
    (e.g. expected vs actual values, both readers' values)."""

    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.details = details or {}


Ctx = dict[str, Any]


@dataclass
class Step:
    name: str
    action: Callable[[Ctx], Any]
    verify: Callable[[Ctx], bool] | None = None  # default: `check`, else always true
    precondition: Callable[[Ctx], bool] = lambda ctx: True
    check: Callable[[Ctx], bool] | None = None   # "already satisfied?"; must only read
    target: str = ""                             # what this step ensures, for the audit log
    observe: Callable[[Ctx], Any] | None = None  # the target's current value, logged before and after
    retries: int = 1
    brief_ref: str = ""  # the brief's step numbers, e.g. "1.3-1.7"
    timeout: float = 60.0
    writes: bool = True  # False: only reads the UI, so it also runs in a dry run
    expect_dialogs: tuple[str, ...] = ()  # dialog titles the guard allows during this step


@dataclass
class RunResult:
    outcome: Outcome
    steps_done: list[str] = field(default_factory=list)
    stopped_at: str | None = None
    reason: str | None = None
    review_path: Path | None = None


STOP_FILE = "STOP"


def write_manual_review(out_dir: Path, reason: str, step: str | None = None, brief_ref: str = "",
                        details: dict | None = None, screenshots: list[str] | None = None) -> Path:
    """The one file a human reads when a run stops: why, where, expected vs actual, evidence."""
    path = out_dir / "manual_review.json"
    path.write_text(json.dumps({
        "time": datetime.now().isoformat(timespec="seconds"),
        "step": step,
        "brief": brief_ref,
        "reason": reason,
        "details": details or {},
        "screenshots": screenshots or [],
        "log": "run.jsonl",
    }, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    return path


def review_summary(result: RunResult) -> str:
    where = f" at step '{result.stopped_at}'" if result.stopped_at else ""
    return (f"STOPPED FOR MANUAL REVIEW{where}: {result.reason}. Nothing after this step was done. "
            f"Details, expected vs actual values and screenshots are in {result.review_path}.")


class Runner:
    def __init__(
        self,
        out_dir: Path,
        screenshot: Callable[[Path], None] | None = None,
        retry_delay: float = 0.5,
        guard: Callable[[Step], str | None] | None = None,
        dry_run: bool = False,
    ):
        self.out_dir = out_dir
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = out_dir / "run.jsonl"
        self.screenshot = screenshot
        self.retry_delay = retry_delay
        self.guard = guard
        self.dry_run = dry_run
        self.shots: list[str] = []

        self.masker: Callable[[Any], Any] = lambda v: v  # set to audit.Masker(order) by the CLI

    @staticmethod
    def new_run_dir(base: Path | None = None) -> Path:
        from order_bot.audit import RUNS_DIR, new_run_id

        return (base or RUNS_DIR) / new_run_id()

    @property
    def run_id(self) -> str:
        return self.out_dir.name

    @property
    def stop_requested(self) -> bool:
        return (self.out_dir / STOP_FILE).exists()

    def log(self, **event: Any) -> None:
        event = {"ts": datetime.now().isoformat(timespec="milliseconds"), "run_id": self.run_id,
                 **self.masker(event)}
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, default=str, ensure_ascii=False) + "\n")

    def _shot(self, label: str) -> str | None:
        if not self.screenshot:
            return None
        path = self.out_dir / f"{len(self.shots) + 1:02d}-{label}.png"
        try:
            self.screenshot(path)
            self.shots.append(path.name)
            return path.name
        except Exception as e:  # a failed screenshot is logged, never fatal
            self.log(event="screenshot_failed", step=label, error=repr(e))
            return None

    def _stop(self, result: RunResult, step: Step | None, reason: str, details: dict | None = None) -> RunResult:
        shot = self._shot(f"{step.name if step else 'run'}-STOPPED")
        result.outcome, result.reason = Outcome.MANUAL_REVIEW, reason
        result.stopped_at = step.name if step else None
        result.review_path = write_manual_review(self.out_dir, reason, result.stopped_at,
                                                 step.brief_ref if step else "", details,
                                                 [s for s in [shot] if s] or self.shots[-1:])
        self.log(event="manual_review", step=result.stopped_at, reason=reason, details=details)
        return result

    def run(self, steps: list[Step], ctx: Ctx | None = None) -> RunResult:
        ctx = {} if ctx is None else ctx
        result = RunResult(Outcome.OK)
        skipped_write = False
        try:
            for step in steps:
                if self.stop_requested:
                    return self._stop(result, step, f"kill switch: {STOP_FILE} file found in {self.out_dir}")
                if self.dry_run and (step.writes or skipped_write):
                    if not skipped_write and step.check:
                        try:  # checks only read: in a dry run they show what a real run would do
                            if step.check(ctx):
                                self.log(event="step", step=step.name, brief=step.brief_ref,
                                         target=step.target or None, outcome=Outcome.ALREADY)
                                ctx.setdefault("_already_satisfied", []).append(step.name)
                                continue
                        except ManualReview as e:  # e.g. two Orders with this Cust.Ref.: a real run would stop here too
                            return self._stop(result, step, str(e), e.details)
                        except Exception as e:
                            self.log(event="dry_run_check_failed", step=step.name, error=f"{type(e).__name__}: {e}")
                    skipped_write = True  # later steps depend on writes that didn't happen
                    self.log(event="step", step=step.name, brief=step.brief_ref, target=step.target or None,
                             outcome=Outcome.SKIPPED, reason="dry run: step would write to Fakturama, or depends "
                                                             "on one that does")
                    continue
                if self.guard:
                    unsafe = self.guard(step)
                    if unsafe:
                        return self._stop(result, step, f"guard: {unsafe}")
                started = time.monotonic()
                before = self._observe(step, ctx)
                outcome, reason, details = self._run_step(step, ctx)
                after = self._observe(step, ctx) if outcome is Outcome.OK else None
                self.log(event="step", step=step.name, brief=step.brief_ref, target=step.target or None,
                         before=before, after=after, outcome=outcome, reason=reason,
                         duration_ms=round((time.monotonic() - started) * 1000),
                         screenshot=self._shot(step.name) if outcome is Outcome.OK else None)
                self._log_notes(step, ctx)
                if outcome is Outcome.ALREADY:
                    ctx.setdefault("_already_satisfied", []).append(step.name)
                    continue
                if outcome is not Outcome.OK:
                    return self._stop(result, step, reason or "step failed", details)
                result.steps_done.append(step.name)
        except KeyboardInterrupt:
            return self._stop(result, None, "kill switch: interrupted with Ctrl+C")
        self.log(event="run_done", steps=len(result.steps_done), dry_run=self.dry_run)
        return result

    def _log_notes(self, step: Step, ctx: Ctx) -> None:
        """Messages the driver dismissed during the step (e.g. Fakturama's 'Information' box), one
        log line each, so the run log shows every dialog the bot closed."""
        notes = getattr(ctx.get("driver"), "notes", None)
        while notes:
            self.log(event="dialog_dismissed", step=step.name, text=notes.pop(0))

    def _observe(self, step: Step, ctx: Ctx) -> Any:
        if not step.observe:
            return None
        try:
            return step.observe(ctx)
        except Exception as e:  # observing is evidence only, never fatal
            return f"<unreadable: {type(e).__name__}>"

    def _run_step(self, step: Step, ctx: Ctx) -> tuple[Outcome, str | None, dict | None]:
        if not step.precondition(ctx):
            return Outcome.MANUAL_REVIEW, "precondition not met", None
        try:
            if step.check and step.check(ctx):
                return Outcome.ALREADY, None, None
        except ManualReview as e:
            return Outcome.MANUAL_REVIEW, str(e), e.details
        except NotImplementedError as e:
            return Outcome.MANUAL_REVIEW, f"not implemented: {e}", None
        except Exception as e:  # the screen isn't what the check expects: a person looks, nothing is written
            return Outcome.MANUAL_REVIEW, f"check failed: {type(e).__name__}: {e}", None
        verify = step.verify or step.check or (lambda c: True)
        reason: str | None = None
        for attempt in range(1 + step.retries):
            started = time.monotonic()
            try:
                step.action(ctx)
                elapsed = time.monotonic() - started
                if elapsed > step.timeout:
                    reason = f"timed out: took {elapsed:.1f}s, limit {step.timeout:.0f}s"
                elif verify(ctx):
                    return Outcome.OK, None, None
                else:
                    reason = "verify failed"
            except ManualReview as e:
                return Outcome.MANUAL_REVIEW, str(e), e.details
            except NotImplementedError as e:
                return Outcome.MANUAL_REVIEW, f"not implemented: {e}", None
            except Exception as e:  # transient UI errors: retry, then give up to a human
                reason = f"{type(e).__name__}: {e}"
            self.log(event="attempt_failed", step=step.name, attempt=attempt + 1,
                     outcome=Outcome.RETRY, reason=reason)
            if attempt < step.retries:
                time.sleep(self.retry_delay)
        return Outcome.MANUAL_REVIEW, f"gave up after {1 + step.retries} attempts: {reason}", None
