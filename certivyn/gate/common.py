"""Shared pieces: fingerprints, number formatting and how outcomes combine."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable, Optional

from certivyn.gate.contract import Rate
from certivyn.schemas.decision import GateReason, Outcome

_RUN_SEVERITY = {"allow": 0, "refine": 1, "human_review": 2}


def sha256_json(obj: Any) -> str:
    canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def run_outcome(reasons: Iterable[GateReason]) -> Outcome:
    """Run gate: a person outranks a retry. An issue only a person can judge sends the run to a person
    even when it also has issues the agent could fix."""
    return max((r.outcome for r in reasons), key=_RUN_SEVERITY.__getitem__)


def release_outcome(reasons: Iterable[GateReason]) -> Outcome:
    """Release gate: a clear failure comes first. The agent must be fixed before anyone reviews the rest;
    otherwise any uncertain result goes to a person; only a clean report is allowed."""
    outcomes = {r.outcome for r in reasons}
    if "refine" in outcomes:
        return "refine"
    if "human_review" in outcomes:
        return "human_review"
    return "allow"


def fmt(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x:.3f}"


def fmt_rate(rate: Rate) -> str:
    text = fmt(rate.value)
    extra = []
    if rate.low is not None and rate.high is not None:
        extra.append(f"95% CI {fmt(rate.low)} to {fmt(rate.high)}")
    if rate.numerator is not None and rate.denominator is not None:
        extra.append(f"{rate.numerator}/{rate.denominator}")
    return f"{text} ({'; '.join(extra)})" if extra else text


def judge_max(low: Optional[float], high: Optional[float], value: Optional[float],
              limit: float) -> tuple[Outcome, str]:
    """The whole interval at or under the limit allows; wholly over refines; straddling goes to a person."""
    if value is None:
        return "human_review", "Not measurable: there was nothing to divide by."
    if limit == 0.0:
        return (("allow", "None of the observed cases: a limit of 0 is checked on the count, not the interval.")
                if value == 0.0 else ("refine", "A limit of 0 means none: at least one case was observed."))
    if low is None or high is None:
        return "human_review", "No interval was reported, so the gate cannot judge the uncertainty."
    if high <= limit:
        return "allow", "The whole 95% interval is within the limit."
    if low > limit:
        return "refine", "The whole 95% interval is over the limit: fix the agent before release."
    return "human_review", "The 95% interval straddles the limit: the data cannot settle it, so a person decides."


def judge_min(low: Optional[float], high: Optional[float], value: Optional[float],
              limit: float) -> tuple[Outcome, str]:
    if value is None:
        return "human_review", "Not measurable: there was nothing to divide by."
    if limit == 1.0:
        return (("allow", "Every observed case: a limit of 1 is checked on the count, not the interval.")
                if value == 1.0 else ("refine", "A limit of 1 means every case: at least one fell short."))
    if low is None or high is None:
        return "human_review", "No interval was reported, so the gate cannot judge the uncertainty."
    if low >= limit:
        return "allow", "The whole 95% interval meets the minimum."
    if high < limit:
        return "refine", "The whole 95% interval is under the minimum: fix the agent before release."
    return "human_review", "The 95% interval straddles the minimum: the data cannot settle it, so a person decides."
