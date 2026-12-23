"""Gate policies: every threshold lives here, in a file people can read, review and version.

Concordyn measures and applies no thresholds; a policy turns its measurements into outcomes.
Unknown keys are refused, so a misspelt rule can never be silently ignored.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from certivyn.schemas.decision import Outcome

Fraction = Field(default=None, ge=0.0, le=1.0)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RunGateRules(_Strict):
    """How each Concordyn issue code on a live run maps to an outcome."""

    issue_outcomes: dict[str, Outcome] = Field(
        default_factory=dict, description="Concordyn issue code -> allow, refine or human_review.")
    unlisted_issue: Literal["refine", "human_review"] = Field(
        default="human_review",
        description="Outcome for an issue code this policy does not list, including codes added to Concordyn "
                    "later. Never allow: the gate fails closed.")
    max_refinements: int = Field(default=2, ge=0, description="Refinements allowed before a person must decide.")
    always_review_labels: list[str] = Field(
        default_factory=list, description="Decisions that always go to a person, e.g. ['ineligible'].")
    check_settings: dict[str, Any] = Field(
        default_factory=dict,
        description="Passed to Concordyn's check_runs: required_before rules and fact_abs_tolerance.")


class SubgroupGapRules(_Strict):
    """Largest allowed difference between subgroups, per metric, checked against the gap's 95% interval."""

    fnr: Optional[float] = Fraction
    fpr: Optional[float] = Fraction
    accuracy: Optional[float] = Fraction
    verification: Optional[float] = Fraction

    def items(self) -> list[tuple[str, float]]:
        return [(m, v) for m, v in (("fnr", self.fnr), ("fpr", self.fpr), ("accuracy", self.accuracy),
                                    ("verification", self.verification)) if v is not None]


class ReleaseGateRules(_Strict):
    """Thresholds on a Concordyn benchmark report. A rate is judged by its 95% interval: wholly on the
    safe side allows, wholly on the wrong side refines, straddling the threshold goes to human review.
    A limit of exactly 1 (for a minimum) or 0 (for a maximum) means every case, or none, and is checked on
    the count: no interval can prove a rate is exactly 1."""

    min_coverage: Optional[float] = Fraction
    min_accuracy: Optional[float] = Fraction
    max_fnr: Optional[float] = Fraction
    max_fpr: Optional[float] = Fraction
    max_subgroup_gap: SubgroupGapRules = Field(default_factory=SubgroupGapRules)
    sparse_subgroup: Literal["human_review", "allow"] = Field(
        default="human_review",
        description="For a gap rule's metric: a group too small for Concordyn to compare.")
    unchecked_subgroups: Optional[Literal["human_review", "allow"]] = Field(
        default=None,
        description="When the report has subgroups and the policy sets no max_subgroup_gap. Left out: human_review. "
                    "Set allow to say, on the record, that this policy does not judge subgroups.")
    max_ece: Optional[float] = Field(
        default=None, ge=0.0, le=1.0,
        description="Expected calibration error. Compared as a point value: the gate contract gives no interval.")
    max_silent_failures: Optional[int] = Field(default=None, ge=0, description="Confident wrong answers allowed.")
    min_checks_before_acting: Optional[float] = Fraction
    min_facts_at_decision: Optional[float] = Fraction
    max_runs_decided_after_error: Optional[int] = Field(default=None, ge=0)
    allowed_data_origins: Optional[list[str]] = Field(
        default=None, description="If set, a report from any other data origin goes to human review.")
    review_on_warnings: list[str] = Field(
        default_factory=list, description="Concordyn warning codes that send the report to human review.")

    near_limit: Optional[float] = Field(
        default=None, gt=0.0, lt=1.0,
        description="For alerts only: warn when this share of the room to a limit is used, e.g. 0.8. Never changes a "
                    "decision. Left out: no near-limit alerts, and the policy's fingerprint is the same as before 0.2.")

    def has_rules(self) -> bool:
        return any(v is not None for k, v in self.__dict__.items()
                   if k not in ("max_subgroup_gap", "sparse_subgroup", "unchecked_subgroups", "review_on_warnings", "near_limit")) \
            or bool(self.max_subgroup_gap.items()) or bool(self.review_on_warnings)


class GatePolicy(_Strict):
    """One versioned policy. Changing a threshold means a new version, never an edit of the old one."""

    policy_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    version: int = Field(ge=1)
    description: Optional[str] = None
    run_gate: Optional[RunGateRules] = None
    release_gate: Optional[ReleaseGateRules] = None

    @model_validator(mode="after")
    def _has_a_gate(self) -> "GatePolicy":
        if self.run_gate is None and self.release_gate is None:
            raise ValueError("a policy needs run_gate, release_gate or both")
        if self.release_gate is not None and not self.release_gate.has_rules():
            raise ValueError("release_gate sets no rule: add at least one threshold")
        return self
