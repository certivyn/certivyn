"""Read Concordyn's outputs through its gate contract only.

Concordyn promises (docs/gate_contract.md) never to remove, rename or change the meaning of the fields
listed there without a new major version. The gate reads nothing else. Every read goes through a
ContractReader, which records the path, so tests can prove that the gate stays inside the contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

# contract:report rows (Concordyn docs/gate_contract.md).
REPORT_FIELDS = frozenset({
    "provenance.concordyn_version", "provenance.schema_version", "provenance.data_origin",
    "provenance.input_sha256", "provenance.config_sha256",
    "coverage.coverage.value", "coverage.coverage.numerator", "coverage.coverage.denominator",
    "overall.accuracy.value", "overall.accuracy.ci.low", "overall.accuracy.ci.high",
    "overall.fnr.value", "overall.fnr.numerator", "overall.fnr.denominator", "overall.fpr.value",
    "equity.min_denominator", "equity.columns[].column", "equity.columns[].groups[].group",
    "equity.columns[].groups[].n", "equity.columns[].groups[].metrics[].metric",
    "equity.columns[].groups[].metrics[].estimate.value", "equity.columns[].groups[].metrics[].compared",
    "equity.columns[].max_gaps[].metric", "equity.columns[].max_gaps[].high_group",
    "equity.columns[].max_gaps[].low_group", "equity.columns[].max_gaps[].difference",
    "equity.columns[].max_gaps[].ci.low", "equity.columns[].max_gaps[].ci.high",
    "equity.columns[].max_gaps[].ci_excludes_zero",
    "calibration.available", "calibration.ece",
    "silent_failures.n_silent", "silent_failures.record_ids[]", "silent_failures.truncated",
    "citations.status_counts{}", "citations.problems[].record_id", "citations.problems[].status",
    "trajectory.scored", "trajectory.verification.measured", "trajectory.verification.rate.value",
    "trajectory.verification.record_ids[]", "trajectory.persistence.measured",
    "trajectory.persistence.at_decision.value", "trajectory.persistence.corrupted[]",
    "trajectory.step_citations.measured", "trajectory.step_silent_failures.measured",
    "trajectory.errors.n_runs_with_error", "trajectory.errors.n_runs_decided_after_error",
    "warnings[].code", "warnings[].message",
})

# The contract defines a rate as an object with value, numerator, denominator and ci (low, high).
# These listed fields are rates, so all five parts of each are in the contract.
RATE_FIELDS = frozenset({
    "coverage.coverage", "overall.accuracy", "overall.fnr", "overall.fpr",
    "equity.columns[].groups[].metrics[].estimate", "trajectory.verification.rate",
    "trajectory.persistence.at_decision",
})
RATE_PARTS = ("value", "numerator", "denominator", "ci.low", "ci.high")

# contract:check_runs rows.
CHECK_RUNS_FIELDS = frozenset({
    "concordyn_version", "schema_version", "input_sha256", "settings_sha256", "n_runs",
    "n_runs_without_issues", "runs_with_issue{}", "runs[].record_id", "runs[].decision",
    "runs[].decision_confidence", "runs[].checks_before_acting.measured",
    "runs[].checks_before_acting.steps[].step_id", "runs[].checks_before_acting.steps[].missing[]",
    "runs[].facts[].fact", "runs[].facts[].status", "runs[].facts[].at_decision",
    "runs[].facts[].changed_after_match", "runs[].quotes[].where", "runs[].quotes[].status",
    "runs[].failed_steps[]", "runs[].decided_after_error", "runs[].issues[]",
})


def allowed_report_paths() -> frozenset[str]:
    return REPORT_FIELDS | {f"{r}.{p}" for r in RATE_FIELDS for p in RATE_PARTS}


class MissingField(LookupError):
    """A contract field is absent or has the wrong type: the gate cannot judge, so it fails closed."""

    def __init__(self, path: str, problem: str = "missing"):
        self.path = path
        super().__init__(f"{path}: {problem}")


@dataclass(frozen=True)
class Rate:
    value: Optional[float]
    numerator: Optional[int]
    denominator: Optional[int]
    low: Optional[float]
    high: Optional[float]


class ContractReader:
    """Reads contract fields and records the contract path of each read.

    `obj` is the dict being read (the whole output, or one list item), `keys` the dotted path inside it,
    and `template` the field's full contract path, e.g. 'equity.columns[].max_gaps[].ci.low'.
    """

    def __init__(self) -> None:
        self.used: set[str] = set()

    def get(self, obj: Any, keys: str, template: str, *, required: bool = True) -> Any:
        self.used.add(template)
        cur = obj
        for k in keys.split("."):
            if not isinstance(cur, dict) or k not in cur:
                if required:
                    raise MissingField(template)
                return None
            cur = cur[k]
        return cur

    def rate(self, obj: Any, keys: str, template: str) -> Rate:
        """A rate object: value is required; the other parts may be absent or null."""
        value = self.get(obj, f"{keys}.value", f"{template}.value")
        num = self.get(obj, f"{keys}.numerator", f"{template}.numerator", required=False)
        den = self.get(obj, f"{keys}.denominator", f"{template}.denominator", required=False)
        low = high = None
        ci = self.get(obj, f"{keys}.ci", f"{template}.ci.low", required=False)
        self.used.add(f"{template}.ci.high")
        if isinstance(ci, dict):
            low, high = ci.get("low"), ci.get("high")
        return Rate(value, num, den, low, high)
