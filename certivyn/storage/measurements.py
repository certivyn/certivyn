"""The summary numbers kept from a Concordyn report. Contract fields only, and never a record."""

from __future__ import annotations

from typing import Any, Callable

from certivyn.gate.contract import ContractReader, MissingField
from certivyn.schemas.history import Measurement

RATES = {"coverage": "coverage.coverage", "accuracy": "overall.accuracy", "fnr": "overall.fnr",
         "fpr": "overall.fpr"}
HIGHER_IS_BETTER = {"coverage", "accuracy", "checks_before_acting", "facts_at_decision"}
COUNTS = {"silent_failures", "runs_decided_after_error"}
_GAP = "equity.columns[].max_gaps[]"


def measurements_from_report(report: Any) -> list[Measurement]:
    """Rates, subgroup gaps, calibration error and counts, sorted by name. A part the report lacks is left out."""
    if hasattr(report, "model_dump"):
        report = report.model_dump(mode="json")
    r = ContractReader()
    out: list[Measurement] = []

    def rate(name: str, path: str) -> None:
        x = r.rate(report, path, path)
        out.append(Measurement(metric=name, value=x.value, low=x.low, high=x.high,
                               numerator=x.numerator, denominator=x.denominator))

    def gaps() -> None:
        for col in r.get(report, "equity.columns", "equity.columns[].column"):
            name = r.get(col, "column", "equity.columns[].column")
            for g in r.get(col, "max_gaps", f"{_GAP}.metric"):
                hi, lo = r.get(g, "high_group", f"{_GAP}.high_group"), r.get(g, "low_group", f"{_GAP}.low_group")
                out.append(Measurement(
                    metric=f"gap.{r.get(g, 'metric', f'{_GAP}.metric')}.{name}",
                    value=r.get(g, "difference", f"{_GAP}.difference"), low=r.get(g, "ci.low", f"{_GAP}.ci.low"),
                    high=r.get(g, "ci.high", f"{_GAP}.ci.high"), groups=f"{hi} vs {lo}"))

    def ece() -> None:
        if r.get(report, "calibration.available", "calibration.available"):
            out.append(Measurement(metric="ece", value=r.get(report, "calibration.ece", "calibration.ece")))

    def silent() -> None:
        out.append(Measurement(metric="silent_failures",
                               value=r.get(report, "silent_failures.n_silent", "silent_failures.n_silent")))

    def steps() -> None:
        if not r.get(report, "trajectory.scored", "trajectory.scored"):
            return
        if r.get(report, "trajectory.verification.measured", "trajectory.verification.measured"):
            rate("checks_before_acting", "trajectory.verification.rate")
        if r.get(report, "trajectory.persistence.measured", "trajectory.persistence.measured"):
            rate("facts_at_decision", "trajectory.persistence.at_decision")
        path = "trajectory.errors.n_runs_decided_after_error"
        out.append(Measurement(metric="runs_decided_after_error", value=r.get(report, path, path)))

    parts: list[Callable[[], None]] = [lambda n=n, p=p: rate(n, p) for n, p in RATES.items()]
    for part in [*parts, gaps, ece, silent, steps]:
        try:
            part()
        except (MissingField, TypeError, ValueError, AttributeError):
            continue  # the decision itself already says what the gate could not read
    return sorted(out, key=lambda m: m.metric)
