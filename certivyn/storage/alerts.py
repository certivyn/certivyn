"""Early warnings on release decisions. An alert never changes a decision: the gate has already decided.

Three kinds:
- over_limit: the gate itself finds the limit broken. A rate is judged by its 95% interval, as the gate does.
- near_limit: not over the limit, but the policy's `near_limit` share of the room is used up. Only if the policy sets it.
- worse: clearly worse (95% intervals do not overlap) than the last release decision in the same project.
"""

from __future__ import annotations

from typing import Optional

from certivyn.gate.common import judge_max, judge_min
from certivyn.schemas.history import Alert, HistoryEntry, Measurement
from certivyn.schemas.policy import GatePolicy
from certivyn.storage.history import judge_change

# The gate compares these as plain values: they have no interval.
POINT_VALUES = {"ece", "silent_failures", "runs_decided_after_error"}


def _limits(policy: GatePolicy, metric: str) -> tuple[Optional[float], bool]:
    """The policy's limit for a stored measure, and whether it is a minimum."""
    r = policy.release_gate
    if metric.startswith("gap."):
        return dict(r.max_subgroup_gap.items()).get(metric.split(".", 2)[1]), False
    minimums = {"coverage": r.min_coverage, "accuracy": r.min_accuracy,
                "checks_before_acting": r.min_checks_before_acting, "facts_at_decision": r.min_facts_at_decision}
    maximums = {"fnr": r.max_fnr, "fpr": r.max_fpr, "ece": r.max_ece, "silent_failures": r.max_silent_failures,
                "runs_decided_after_error": r.max_runs_decided_after_error}
    return (minimums[metric], True) if metric in minimums else (maximums.get(metric), False)


def _over(m: Measurement, limit: float, is_min: bool) -> bool:
    """The gate's own judgement: true only where it would say refine."""
    if m.metric in POINT_VALUES:
        return m.value > limit
    return (judge_min if is_min else judge_max)(m.low, m.high, m.value, limit)[0] == "refine"


def find_alerts(measurements: list[Measurement], policy: Optional[GatePolicy],
                previous: Optional[HistoryEntry]) -> list[Alert]:
    near = policy.release_gate.near_limit if policy and policy.release_gate else None
    before = {m.metric: m for m in previous.measurements} if previous else {}
    out: list[Alert] = []
    for m in measurements:
        if m.value is None:
            continue
        limit, is_min = _limits(policy, m.metric) if policy and policy.release_gate else (None, False)
        if limit is not None:
            # Room is the distance from the best possible value to the limit: 0 to a maximum, 1 to a minimum.
            room, used = (1 - limit, 1 - m.value) if is_min else (limit, m.value)
            sign = "at least" if is_min else "at most"
            if _over(m, limit, is_min):
                out.append(Alert(kind="over_limit", metric=m.metric, value=m.value, limit=limit,
                                 message=f"{m.metric} is {m.value:.3f}; the limit is {sign} {limit:.3f}"))
            elif near is not None and room > 0 and used >= near * room - 1e-9:  # 0.8 of 0.10 is 0.08, whatever the rounding
                out.append(Alert(kind="near_limit", metric=m.metric, value=m.value, limit=limit,
                                 message=f"{m.metric} is {m.value:.3f}, close to the limit of {sign} {limit:.3f}"))
        old = before.get(m.metric)
        if old is not None and judge_change(m.metric, old, m)[0] == "worse":
            out.append(Alert(kind="worse", metric=m.metric, value=m.value, previous_value=old.value,
                             compared_with=previous.seq,
                             message=f"{m.metric} went from {old.value:.3f} (entry {previous.seq}) to {m.value:.3f}"))
    return out
