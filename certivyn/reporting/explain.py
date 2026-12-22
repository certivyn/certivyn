"""A gate decision in plain words, as Markdown."""

from __future__ import annotations

from typing import Any, Union

from certivyn.schemas.attribution import AttributionReport
from certivyn.schemas.decision import GateDecision

HEADLINE = {
    ("run", "allow"): "Allowed: this output may be used.",
    ("run", "refine"): "Sent back to the agent to fix.",
    ("run", "human_review"): "Sent to a person: the gate will not decide this one alone.",
    ("release", "allow"): "Allowed: this agent version met every release rule.",
    ("release", "refine"): "Not ready: fix the agent before release.",
    ("release", "human_review"): "A person must decide: the evidence does not settle it.",
}
MARK = {"allow": "pass", "refine": "fix", "human_review": "person"}


def explain_decision(decision: Union[GateDecision, dict[str, Any]]) -> str:
    if isinstance(decision, dict):
        decision = GateDecision.model_validate(decision)
    d = decision
    what = f"run `{d.subject_id}` (attempt {d.attempt})" if d.kind == "run" else f"release of `{d.subject_id}`"
    lines = [f"## Gate decision: {d.outcome.replace('_', ' ')}", "",
             f"**{HEADLINE[(d.kind, d.outcome)]}**", "", f"Decision on the {what}.", "",
             "| Result | Rule | Observed | Limit |", "| --- | --- | --- | --- |"]
    for r in d.reasons:
        lines.append(f"| {MARK[r.outcome]} | `{r.rule}` | {r.observed} | {r.threshold or ''} |")
    notes = [f"- `{r.rule}`: {r.detail}" for r in d.reasons if r.detail]
    if notes:
        lines += ["", "What the rules found:", "", *notes]
    lines += ["", f"Policy `{d.policy_id}` version {d.policy_version} (`{d.policy_sha256[:12]}`), "
              f"Concordyn {d.concordyn_version}, Certivyn {d.certivyn_version}. "
              f"Input `{d.input_sha256[:12]}`, decision `{d.decision_id[:12]}`.", "",
              "Concordyn measures agreement with gold labels or the run's own rules, not clinical truth. "
              "The run gate checks process, not whether a decision is correct."]
    return "\n".join(lines) + "\n"


def explain_report(report: AttributionReport) -> str:
    """A critic's report in plain words, as Markdown."""
    if not report.findings:
        return f"## What to fix in run `{report.record_id}`\n\nNo findings. See the gate decision.\n"
    lines = [f"## What to fix in run `{report.record_id}`", "", "| Problem | Steps | What was found | Suggestion | Who |",
             "| --- | --- | --- | --- | --- |"]
    lines += [f"| {f.category} | {', '.join(f.evidence_step_ids) or '-'} | {f.observed} | {f.suggested_fix} | "
              f"{'the agent' if f.severity == 'fixable' else 'a person'} |" for f in report.findings]
    return "\n".join([*lines, "", "Suggestions only: nothing is applied automatically."]) + "\n"
