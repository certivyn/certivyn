"""Release gate: is this agent version fit to run?

Judges a Concordyn benchmark report (gold labels needed) against the policy's release_gate thresholds.
Rates are judged by their 95% interval; a clear failure refines, an uncertain result goes to a person.
"""

from __future__ import annotations

from typing import Any, Optional, Union

import concordyn

import certivyn
from certivyn.gate.common import fmt, fmt_rate, judge_max, judge_min, release_outcome, sha256_json
from certivyn.gate.contract import ContractReader, MissingField
from certivyn.policies import load_policy, policy_sha256
from certivyn.schemas.decision import GateDecision, GateReason
from certivyn.schemas.policy import GatePolicy, ReleaseGateRules

T_GROUP = "equity.columns[].groups[]"
T_GAP = "equity.columns[].max_gaps[]"


def _rate_rule(reader: ContractReader, report: dict, keys: str, rule: str, limit: Optional[float],
               kind: str, label: str) -> list[GateReason]:
    if limit is None:
        return []
    rate = reader.rate(report, keys, keys)
    judge = judge_max if kind == "max" else judge_min
    outcome, why = judge(rate.low, rate.high, rate.value, limit)
    sign = "at most" if kind == "max" else "at least"
    return [GateReason(rule=f"release:{rule}", observed=f"{label} {fmt_rate(rate)}",
                       threshold=f"{sign} {fmt(limit)}", outcome=outcome, detail=why)]


def _unchecked_subgroups(reader: ContractReader, report: dict, rules: ReleaseGateRules) -> list[GateReason]:
    """The report has subgroups, and the policy never looks at them. Good overall numbers can hide a failed group."""
    names = [str(reader.get(col, "column", "equity.columns[].column"))
             for col in reader.get(report, "equity.columns", "equity.columns[].column")
             if len(reader.get(col, "groups", f"{T_GROUP}.group")) > 1]
    if not names:
        return []
    return [GateReason(
        rule="release:unchecked_subgroups", observed=f"the report has subgroups: {', '.join(sorted(names))}",
        threshold="a max_subgroup_gap limit", outcome=rules.unchecked_subgroups or "human_review",
        detail="This policy does not check subgroups, so a group the agent fails would not show here. Add "
               "max_subgroup_gap, or set unchecked_subgroups: allow to accept that.")]


def _gap_rules(reader: ContractReader, report: dict, rules: ReleaseGateRules) -> list[GateReason]:
    gap_limits = rules.max_subgroup_gap.items()
    if not gap_limits:
        return _unchecked_subgroups(reader, report, rules)
    columns = reader.get(report, "equity.columns", "equity.columns[].column")
    reasons: list[GateReason] = []
    if not columns:
        return [GateReason(rule="release:max_subgroup_gap", observed="the report has no subgroup columns",
                           outcome="human_review",
                           detail="Gap rules are set but nothing was measured by subgroup.")]
    for metric, limit in gap_limits:
        seen_anywhere = False
        for col in columns:
            name = reader.get(col, "column", "equity.columns[].column")
            small, present = [], False
            for group in reader.get(col, "groups", f"{T_GROUP}.group"):
                for m in reader.get(group, "metrics", f"{T_GROUP}.metrics[].metric"):
                    if reader.get(m, "metric", f"{T_GROUP}.metrics[].metric") != metric:
                        continue
                    present = True
                    if not reader.get(m, "compared", f"{T_GROUP}.metrics[].compared"):
                        small.append(str(reader.get(group, "group", f"{T_GROUP}.group")))
            if not present:
                continue
            seen_anywhere = True
            gaps = [g for g in reader.get(col, "max_gaps", f"{T_GAP}.metric")
                    if reader.get(g, "metric", f"{T_GAP}.metric") == metric]
            for gap in gaps:
                hi_g = reader.get(gap, "high_group", f"{T_GAP}.high_group")
                lo_g = reader.get(gap, "low_group", f"{T_GAP}.low_group")
                diff = reader.get(gap, "difference", f"{T_GAP}.difference")
                low = reader.get(gap, "ci.low", f"{T_GAP}.ci.low")
                high = reader.get(gap, "ci.high", f"{T_GAP}.ci.high")
                outcome, why = judge_max(low, high, diff, limit)
                reasons.append(GateReason(
                    rule=f"release:max_subgroup_gap.{metric}",
                    observed=f"{name}: {hi_g} vs {lo_g}, difference {fmt(diff)} (95% CI {fmt(low)} to {fmt(high)})",
                    threshold=f"at most {fmt(limit)}", outcome=outcome, detail=why))
            if small:
                reasons.append(GateReason(
                    rule=f"release:sparse_subgroup.{metric}",
                    observed=f"{name}: too few to compare: {', '.join(sorted(small))}",
                    outcome=rules.sparse_subgroup,
                    detail="Concordyn reports these groups but does not compare them: their denominators are "
                           "below its minimum. Nothing is known about their gap."))
            if not gaps and not small:
                reasons.append(GateReason(rule=f"release:max_subgroup_gap.{metric}",
                                          observed=f"{name}: no gap reported", threshold=f"at most {fmt(limit)}",
                                          outcome="human_review",
                                          detail="The metric was measured but no gap was reported."))
        if not seen_anywhere:
            reasons.append(GateReason(rule=f"release:max_subgroup_gap.{metric}",
                                      observed=f"{metric} was not measured by subgroup",
                                      threshold=f"at most {fmt(limit)}", outcome="human_review",
                                      detail="A gap rule is set for a metric this report does not have."))
    return reasons


def _trajectory_rules(reader: ContractReader, report: dict, rules: ReleaseGateRules) -> list[GateReason]:
    wanted = [rules.min_checks_before_acting, rules.min_facts_at_decision, rules.max_runs_decided_after_error]
    if all(v is None for v in wanted):
        return []
    if not reader.get(report, "trajectory.scored", "trajectory.scored"):
        return [GateReason(rule="release:trajectory", observed="no agent steps were scored", outcome="human_review",
                           detail="The policy sets agent-step thresholds, but this report has no agent steps.")]
    reasons: list[GateReason] = []
    if rules.min_checks_before_acting is not None:
        if reader.get(report, "trajectory.verification.measured", "trajectory.verification.measured"):
            reasons += _rate_rule(reader, report, "trajectory.verification.rate", "min_checks_before_acting",
                                  rules.min_checks_before_acting, "min", "checks before acting")
        else:
            reasons.append(GateReason(rule="release:min_checks_before_acting", observed="not measured",
                                      threshold=f"at least {fmt(rules.min_checks_before_acting)}", outcome="human_review", detail="No rule covered a decide or write step."))
    if rules.min_facts_at_decision is not None:
        if reader.get(report, "trajectory.persistence.measured", "trajectory.persistence.measured"):
            reasons += _rate_rule(reader, report, "trajectory.persistence.at_decision", "min_facts_at_decision",
                                  rules.min_facts_at_decision, "min", "facts right at the decision")
        else:
            reasons.append(GateReason(rule="release:min_facts_at_decision", observed="not measured",
                                      threshold=f"at least {fmt(rules.min_facts_at_decision)}", outcome="human_review", detail="No expected facts were given."))
    if rules.max_runs_decided_after_error is not None:
        n = reader.get(report, "trajectory.errors.n_runs_decided_after_error",
                       "trajectory.errors.n_runs_decided_after_error")
        ok = n <= rules.max_runs_decided_after_error
        reasons.append(GateReason(rule="release:max_runs_decided_after_error", observed=f"{n} run(s)",
                                  threshold=f"at most {rules.max_runs_decided_after_error}",
                                  outcome="allow" if ok else "refine",
                                  detail=None if ok else "Runs decided after a failed step."))
    return reasons


def gate_release(report: Any, policy: Union[GatePolicy, dict, str], *,
                 subject_id: Optional[str] = None) -> GateDecision:
    """Decide whether an agent version may be released, from its Concordyn benchmark report (a dict or
    Concordyn's EvaluationReport). Never raises on a bad report: anything it cannot judge goes to review."""
    policy = load_policy(policy)
    if policy.release_gate is None:
        raise ValueError(f"policy {policy.policy_id!r} has no release_gate")
    rules = policy.release_gate
    policy_hash = policy_sha256(policy)
    if hasattr(report, "model_dump"):
        report = report.model_dump(mode="json")
    reader = ContractReader()
    reasons: list[GateReason] = []
    input_sha = config_sha = None
    version = concordyn.__version__
    try:
        if not isinstance(report, dict):
            raise MissingField("(report)", "not a JSON object")
        input_sha = reader.get(report, "provenance.input_sha256", "provenance.input_sha256")
        config_sha = reader.get(report, "provenance.config_sha256", "provenance.config_sha256")
        version = reader.get(report, "provenance.concordyn_version", "provenance.concordyn_version")
        if rules.allowed_data_origins is not None:
            origin = reader.get(report, "provenance.data_origin", "provenance.data_origin")
            ok = origin in rules.allowed_data_origins
            reasons.append(GateReason(rule="release:allowed_data_origins", observed=f"data origin {origin!r}",
                                      threshold=", ".join(rules.allowed_data_origins),
                                      outcome="allow" if ok else "human_review",
                                      detail=None if ok else "Data of an origin the policy does not list."))
        if rules.review_on_warnings:
            codes = sorted({reader.get(w, "code", "warnings[].code")
                            for w in reader.get(report, "warnings", "warnings[].code")})
            hits = [c for c in codes if c in rules.review_on_warnings]
            for c in hits:
                reasons.append(GateReason(rule=f"release:warning.{c}", observed=f"Concordyn warning {c!r}",
                                          outcome="human_review", detail="The policy sends this warning to a person."))
            if not hits:
                reasons.append(GateReason(rule="release:review_on_warnings", observed="none of the listed warnings",
                                          outcome="allow"))
        reasons += _rate_rule(reader, report, "coverage.coverage", "min_coverage", rules.min_coverage,
                              "min", "records answered")
        reasons += _rate_rule(reader, report, "overall.accuracy", "min_accuracy", rules.min_accuracy,
                              "min", "accuracy")
        reasons += _rate_rule(reader, report, "overall.fnr", "max_fnr", rules.max_fnr, "max", "false-negative rate")
        reasons += _rate_rule(reader, report, "overall.fpr", "max_fpr", rules.max_fpr, "max", "false-positive rate")
        reasons += _gap_rules(reader, report, rules)
        if rules.max_ece is not None:
            if reader.get(report, "calibration.available", "calibration.available"):
                ece = reader.get(report, "calibration.ece", "calibration.ece")
                if ece is None:
                    reasons.append(GateReason(rule="release:max_ece", observed="not measurable",
                                              threshold=f"at most {fmt(rules.max_ece)}", outcome="human_review",
                                              detail="No calibration error was reported."))
                else:
                    ok = ece <= rules.max_ece
                    reasons.append(GateReason(
                        rule="release:max_ece", observed=f"ECE {fmt(ece)} (point value)",
                        threshold=f"at most {fmt(rules.max_ece)}", outcome="allow" if ok else "refine",
                        detail="Compared as a point value: the gate contract gives no interval for ECE yet."))
            else:
                reasons.append(GateReason(rule="release:max_ece", observed="no probabilities or confidences",
                                          threshold=f"at most {fmt(rules.max_ece)}", outcome="human_review",
                                          detail="Calibration cannot be judged without confidences."))
        if rules.max_silent_failures is not None:
            n = reader.get(report, "silent_failures.n_silent", "silent_failures.n_silent")
            ok = n <= rules.max_silent_failures
            reasons.append(GateReason(rule="release:max_silent_failures", observed=f"{n} confident wrong answer(s)",
                                      threshold=f"at most {rules.max_silent_failures}",
                                      outcome="allow" if ok else "refine",
                                      detail=None if ok else "Wrong answers given with high confidence."))
        reasons += _trajectory_rules(reader, report, rules)
    except (MissingField, TypeError, AttributeError) as exc:
        field = exc.path if isinstance(exc, MissingField) else type(exc).__name__
        reasons = [GateReason(rule="contract:missing_field", observed=f"{field}: {exc}"[:2000],
                              outcome="human_review",
                              detail="The report lacks a field the gate relies on, so the gate cannot judge it.")]
    if input_sha is None:
        input_sha = sha256_json(report)
    subject = subject_id or f"report:{input_sha[:16]}"
    return GateDecision(
        decision_id=sha256_json({"kind": "release", "subject": subject, "policy": policy_hash,
                                 "input": input_sha, "settings": config_sha}),
        kind="release", subject_id=subject, outcome=release_outcome(reasons), reasons=reasons,
        policy_id=policy.policy_id, policy_version=policy.version, policy_sha256=policy_hash,
        input_sha256=input_sha, settings_sha256=config_sha, concordyn_version=version,
        certivyn_version=certivyn.__version__)


def gate_benchmark(pack_id: str, run_id: str, policy: Union[GatePolicy, dict, str], *,
                   subject_id: Optional[str] = None, loader: Any = None) -> GateDecision:
    """Score a Concordyn reference pack run, then gate it. Convenience for examples and tests."""
    from concordyn.packs import FilesystemLoader

    report = (loader or FilesystemLoader()).load(pack_id).evaluate(run_id)
    return gate_release(report, policy, subject_id=subject_id or f"{pack_id}/{run_id}")
