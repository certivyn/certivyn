"""Read the stored history: list decisions, compare two, follow one measure over time.

A change is called better or worse only when the two 95% intervals do not overlap. Overlap is a cautious
rule, not a statistical test: two versions scored on the same patients can truly differ and still overlap.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional, Union

from certivyn.schemas.decision import GateDecision, Outcome
from certivyn.schemas.history import (
    AlertList,
    Change,
    HistoryEntry,
    Measurement,
    MeasurementChange,
    MetricTrend,
    RuleChange,
    RunComparison,
    RunList,
    RunSummary,
    StoredAlert,
    TrendPoint,
)
from certivyn.storage.measurements import COUNTS, HIGHER_IS_BETTER
from certivyn.storage.store import ResultStore, StoreError, utc_text


def _load(store: ResultStore, project_id: Optional[str], tenant_id: Optional[str]) -> tuple[
        list[HistoryEntry], dict[str, list[HistoryEntry]]]:
    """Decisions in time order (imported ones carry older times), and reviews by decision."""
    decisions, reviews = [], {}
    for e in store.entries(project_id=project_id, tenant_id=tenant_id):
        if e.decision:
            decisions.append(e)
        elif e.review:
            reviews.setdefault(e.review.decision_id, []).append(e)
    decisions.sort(key=lambda e: (e.recorded_at, e.seq))
    return decisions, reviews


def _summary(e: HistoryEntry, reviews: dict[str, list[HistoryEntry]]) -> RunSummary:
    d = e.decision
    about = sorted(reviews.get(d.decision_id, []), key=lambda r: (r.review.recorded_at, r.seq))
    last = about[-1].review if about else None
    return RunSummary(
        seq=e.seq, recorded_at=e.recorded_at, kind=d.kind, subject_id=d.subject_id, attempt=d.attempt,
        outcome=d.outcome, not_allowed_by=sorted({r.rule for r in d.reasons if r.outcome != "allow"}),
        policy_id=d.policy_id, policy_version=d.policy_version, project_id=e.project_id, tenant_id=e.tenant_id,
        origin=e.origin, recorded_by=e.recorded_by, n_alerts=len(e.alerts), decision_id=d.decision_id, n_reviews=len(about),
        review_outcome=last.outcome if last else None, review_actor=last.actor if last else None)


def list_runs(store: ResultStore, *, kind: Optional[str] = None, outcome: Optional[Outcome] = None,
              subject_id: Optional[str] = None, policy_id: Optional[str] = None, project_id: Optional[str] = None,
              tenant_id: Optional[str] = None, since: Union[datetime, str, None] = None,
              until: Union[datetime, str, None] = None, limit: int = 50) -> RunList:
    """Stored decisions, newest first, each with its latest review. `since` is included, `until` is not."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    lo = utc_text(since) if since is not None else None
    hi = utc_text(until) if until is not None else None
    decisions, reviews = _load(store, project_id, tenant_id)
    hits = [e for e in decisions if (kind is None or e.decision.kind == kind)
            and (outcome is None or e.decision.outcome == outcome)
            and (subject_id is None or e.decision.subject_id == subject_id)
            and (policy_id is None or e.decision.policy_id == policy_id)
            and (lo is None or e.recorded_at >= lo) and (hi is None or e.recorded_at < hi)]
    counts = {k: sum(e.decision.outcome == k for e in hits) for k in ("allow", "refine", "human_review")}
    return RunList(total=len(hits), outcomes=counts, runs=[_summary(e, reviews) for e in hits[::-1][:limit]])


def list_alerts(store: ResultStore, *, kind: Optional[str] = None, metric: Optional[str] = None,
                project_id: Optional[str] = None, tenant_id: Optional[str] = None,
                since: Union[datetime, str, None] = None, until: Union[datetime, str, None] = None,
                limit: int = 50) -> AlertList:
    """Stored alerts, newest decision first."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    lo = utc_text(since) if since is not None else None
    hi = utc_text(until) if until is not None else None
    decisions, _ = _load(store, project_id, tenant_id)
    hits = [StoredAlert(seq=e.seq, recorded_at=e.recorded_at, subject_id=e.decision.subject_id,
                        project_id=e.project_id, outcome=e.decision.outcome, alert=a)
            for e in decisions[::-1] if (lo is None or e.recorded_at >= lo) and (hi is None or e.recorded_at < hi)
            for a in e.alerts if (kind is None or a.kind == kind) and (metric is None or a.metric == metric)]
    return AlertList(total=len(hits), alerts=hits[:limit])


def judge_change(metric: str, a: Measurement, b: Measurement) -> tuple[Change, str]:
    if a.value is None or b.value is None:
        return "unclear", "not measurable in at least one of them"
    if (a.value, a.low, a.high) == (b.value, b.low, b.high):
        return "same", "identical values"
    up = b.value > a.value
    better: Change = "better" if up == (metric in HIGHER_IS_BETTER) else "worse"
    if metric in COUNTS:
        return ("same", "identical counts") if a.value == b.value else (better, "a plain count, with no interval")
    if None in (a.low, a.high, b.low, b.high):
        return "unclear", "no interval is reported for this measure, so its uncertainty is unknown"
    if b.low > a.high or b.high < a.low:
        return better, "the 95% intervals do not overlap"
    return "unclear", "the 95% intervals overlap"


def _cautions(first: HistoryEntry, second: HistoryEntry) -> list[str]:
    a, b, out = first.decision, second.decision, []
    if a.policy_sha256 != b.policy_sha256:
        out.append("They were judged by different policies, so an outcome can change without the agent changing.")
    if a.settings_sha256 != b.settings_sha256:
        out.append("Concordyn measured them with different settings.")
    if a.concordyn_version != b.concordyn_version:
        out.append(f"Concordyn versions differ: {a.concordyn_version} and {b.concordyn_version}.")
    sizes = [next((m.denominator for m in e.measurements if m.metric == "coverage"), None) for e in (first, second)]
    if None not in sizes and sizes[0] != sizes[1]:
        out.append(f"The number of records differs: {sizes[0]} and {sizes[1]}.")
    return out


def _find(decisions: list[HistoryEntry], ref: Union[int, str]) -> HistoryEntry:
    if isinstance(ref, int) or ref.isdigit():
        hits = [e for e in decisions if e.seq == int(ref)]
        if not hits:
            raise StoreError(f"entry {ref} is not a decision in this history")
        return hits[0]
    hits = [e for e in decisions if e.decision.subject_id == ref]
    if not hits:
        raise StoreError(f"no decision about {ref!r} in this history")
    return hits[-1]


def _by_rule(d: GateDecision) -> dict[tuple[str, str], list]:
    """Subgroup rules appear once per column, and the column comes first in what was observed."""
    out: dict[tuple[str, str], list] = {}
    for r in d.reasons:
        about = ""
        if r.rule.startswith(("release:max_subgroup_gap.", "release:sparse_subgroup.")) and ": " in r.observed:
            about = r.observed.split(": ", 1)[0]
        out.setdefault((r.rule, about), []).append(r)
    return out


def compare_runs(store: ResultStore, first: Union[int, str], second: Union[int, str], *,
                 project_id: Optional[str] = None, tenant_id: Optional[str] = None) -> RunComparison:
    """What changed between two stored decisions. Name each by its entry number, or by its subject (an agent
    version, say), which means the latest decision about it."""
    decisions, reviews = _load(store, project_id, tenant_id)
    a, b = _find(decisions, first), _find(decisions, second)
    if a.decision.kind != b.decision.kind:
        raise StoreError("one is a run decision and the other a release decision, so they cannot be compared")
    ra, rb = _by_rule(a.decision), _by_rule(b.decision)
    rules = []
    for key in sorted(set(ra) | set(rb)):
        x, y = ra.get(key), rb.get(key)
        ox, oy = x[0].outcome if x else None, y[0].outcome if y else None
        if ox != oy:
            rules.append(RuleChange(rule=key[0], about=key[1] or None, first_outcome=ox, second_outcome=oy,
                                    first_observed=x[0].observed if x else None,
                                    second_observed=y[0].observed if y else None))
    ma, mb = {m.metric: m for m in a.measurements}, {m.metric: m for m in b.measurements}
    changes = []
    for name in sorted(set(ma) | set(mb)):
        x, y = ma.get(name), mb.get(name)
        if x and y:
            change, basis = judge_change(name, x, y)
        else:
            change, basis = ("only_in_first" if x else "only_in_second"), "measured in only one of them"
        changes.append(MeasurementChange(metric=name, first=x, second=y, change=change, basis=basis))
    cautions = _cautions(a, b)
    if a.decision.kind == "release" and not (ma and mb):
        cautions.append("At least one was stored without its report, so its numbers cannot be compared.")
    return RunComparison(first=_summary(a, reviews), second=_summary(b, reviews), rules=rules,
                         measurements=changes, cautions=cautions)


def get_metric_trend(store: ResultStore, metric: str, *, subject_id: Optional[str] = None,
                     policy_id: Optional[str] = None, project_id: Optional[str] = None,
                     tenant_id: Optional[str] = None) -> MetricTrend:
    """One measure across stored release decisions, oldest first. Keep each agent and task in its own
    project_id: a trend that mixes them means nothing."""
    decisions, _ = _load(store, project_id, tenant_id)
    decisions = [e for e in decisions if (subject_id is None or e.decision.subject_id == subject_id)
                 and (policy_id is None or e.decision.policy_id == policy_id)]
    points, known, prev = [], set(), None
    for e in decisions:
        known |= {m.metric for m in e.measurements}
        found = next((m for m in e.measurements if m.metric == metric), None)
        if found is None:
            continue
        d = e.decision
        points.append(TrendPoint(
            seq=e.seq, recorded_at=e.recorded_at, subject_id=d.subject_id, outcome=d.outcome, measurement=found,
            settings_changed=prev is not None and prev.decision.settings_sha256 != d.settings_sha256,
            policy_changed=prev is not None and prev.decision.policy_sha256 != d.policy_sha256))
        prev = e
    if not points:
        raise StoreError(f"no stored measurement named {metric!r}; this history has: {', '.join(sorted(known)) or 'none'}")
    cautions = []
    if any(p.settings_changed for p in points):
        cautions.append("Concordyn's settings changed along the way, so the points are not all measured alike.")
    if metric.startswith("gap.") and len({p.measurement.groups for p in points}) > 1:
        cautions.append("The two groups furthest apart are not the same at every point.")
    if len(points) == 1:
        return MetricTrend(metric=metric, points=points, change="unclear", basis="only one point", cautions=cautions)
    change, basis = judge_change(metric, points[0].measurement, points[-1].measurement)
    return MetricTrend(metric=metric, points=points, change=change, basis=basis, cautions=cautions)
