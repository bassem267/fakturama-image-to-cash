"""A small step engine: precondition → action → verify, with retries, a JSON-lines log and a
screenshot after every step. A step that can't be verified never lets the next one start.

Outcomes:
  ok             verify passed
  retry          verify failed or a transient error; the action runs again (up to `retries` extra times)
  manual_review  a ManualReview was raised (ambiguity, conflict) or retries ran out; the run stops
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
    RETRY = "retry"
    MANUAL_REVIEW = "manual_review"


class ManualReview(Exception):
    """Raise from any action or check to stop the run for a human, with the reason."""


Ctx = dict[str, Any]


@dataclass
class Step:
    name: str
    action: Callable[[Ctx], Any]
    verify: Callable[[Ctx], bool] = lambda ctx: True
    precondition: Callable[[Ctx], bool] = lambda ctx: True
    retries: int = 1
    brief_ref: str = ""  # the brief's step numbers, e.g. "1.3-1.7"


@dataclass
class RunResult:
    outcome: Outcome
    steps_done: list[str] = field(default_factory=list)
    stopped_at: str | None = None
    reason: str | None = None


class Runner:
    def __init__(
        self,
        out_dir: Path,
        screenshot: Callable[[Path], None] | None = None,
        retry_delay: float = 0.5,
    ):
        self.out_dir = out_dir
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = out_dir / "run.jsonl"
        self.screenshot = screenshot
        self.retry_delay = retry_delay

    @staticmethod
    def new_run_dir(base: Path = Path("output")) -> Path:
        return base / datetime.now().strftime("%Y%m%d-%H%M%S")

    def log(self, **event: Any) -> None:
        event = {"ts": datetime.now().isoformat(timespec="milliseconds"), **event}
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, default=str, ensure_ascii=False) + "\n")

    def _shot(self, index: int, step: Step) -> str | None:
        if not self.screenshot:
            return None
        path = self.out_dir / f"{index:02d}-{step.name}.png"
        try:
            self.screenshot(path)
            return path.name
        except Exception as e:  # a failed screenshot is logged, never fatal
            self.log(event="screenshot_failed", step=step.name, error=repr(e))
            return None

    def run(self, steps: list[Step], ctx: Ctx | None = None) -> RunResult:
        ctx = {} if ctx is None else ctx
        result = RunResult(Outcome.OK)
        for index, step in enumerate(steps, start=1):
            outcome, reason = self._run_step(step, ctx)
            self.log(event="step", step=step.name, brief=step.brief_ref, outcome=outcome,
                     reason=reason, screenshot=self._shot(index, step))
            if outcome is not Outcome.OK:
                return RunResult(Outcome.MANUAL_REVIEW, result.steps_done, step.name, reason)
            result.steps_done.append(step.name)
        self.log(event="run_done", steps=len(result.steps_done))
        return result

    def _run_step(self, step: Step, ctx: Ctx) -> tuple[Outcome, str | None]:
        if not step.precondition(ctx):
            return Outcome.MANUAL_REVIEW, "precondition not met"
        reason: str | None = None
        for attempt in range(1 + step.retries):
            try:
                step.action(ctx)
                if step.verify(ctx):
                    return Outcome.OK, None
                reason = "verify failed"
            except ManualReview as e:
                return Outcome.MANUAL_REVIEW, str(e)
            except NotImplementedError as e:
                return Outcome.MANUAL_REVIEW, f"not implemented: {e}"
            except Exception as e:  # transient UI errors: retry, then give up to a human
                reason = f"{type(e).__name__}: {e}"
            self.log(event="attempt_failed", step=step.name, attempt=attempt + 1,
                     outcome=Outcome.RETRY, reason=reason)
            time.sleep(self.retry_delay)
        return Outcome.MANUAL_REVIEW, f"gave up after {1 + step.retries} attempts: {reason}"
