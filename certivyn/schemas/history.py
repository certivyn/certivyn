"""What the result store keeps, and what the history tools return."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import Field

from certivyn.schemas.decision import GateDecision, Outcome, ReviewOutcome, ReviewRecord, _Strict

Change = Literal["better", "worse", "same", "unclear", "only_in_first", "only_in_second"]


class Measurement(_Strict):
    """One summary number from a Concordyn report. Never a patient record."""

    metric: str = Field(description='e.g. "fnr", "accuracy" or "gap.fnr.obesity_flag".')
    value: Optional[float]
    low: Optional[float] = Field(default=None, description="Lower end of the 95% interval, if reported.")
    high: Optional[float] = Field(default=None, description="Upper end of the 95% interval, if reported.")
    numerator: Optional[int] = None
    denominator: Optional[int] = None
    groups: Optional[str] = Field(default=None, description='For a gap: the two groups, e.g. "yes vs no".')


class Alert(_Strict):
    """An early warning on a release decision. It never changes the decision."""

    kind: Literal["over_limit", "near_limit", "worse"]
    metric: str
    value: float
    limit: Optional[float] = None
    previous_value: Optional[float] = None
    compared_with: Optional[int] = Field(default=None, description="For 'worse': the entry it was compared with.")
    message: str


class HistoryEntry(_Strict):
    """One link of the chain: a decision (with its measurements) or a person's review."""

    seq: int = Field(ge=1, description="Position in the chain, from 1, with no gaps.")
    type: Literal["decision", "review"]
    recorded_at: str = Field(description="When it was recorded, UTC. For an imported entry, the time in its log.")
    project_id: Optional[str] = None
    tenant_id: Optional[str] = None
    recorded_by: Optional[str] = Field(default=None, description="The person or system that saved it, if given.")
    origin: Literal["recorded", "imported"] = "recorded"
    decision: Optional[GateDecision] = None
    measurements: list[Measurement] = Field(default_factory=list)
    alerts: list[Alert] = Field(default_factory=list)
    review: Optional[ReviewRecord] = None
    prev_hash: str = Field(description="The fingerprint of the entry before this one.")
    entry_hash: str = Field(description="Fingerprint of everything above, including prev_hash.")


class HistoryCheck(_Strict):
    """What verify_history found."""

    ok: bool
    n_entries: int = Field(description="Entries that checked out before the first problem.")
    head: Optional[str] = Field(default=None, description="The chain's latest fingerprint, as 'seq:hash'.")
    first_bad_seq: Optional[int] = None
    problem: Optional[str] = None


class RunSummary(_Strict):
    """One stored decision, and the latest review of it."""

    seq: int
    recorded_at: str
    kind: Literal["run", "release"]
    subject_id: str
    attempt: Optional[int] = None
    outcome: Outcome
    not_allowed_by: list[str] = Field(description="The rules that did not pass.")
    policy_id: str
    policy_version: int
    project_id: Optional[str] = None
    tenant_id: Optional[str] = None
    origin: Literal["recorded", "imported"]
    recorded_by: Optional[str] = None
    n_alerts: int = 0
    decision_id: str
    n_reviews: int = 0
    review_outcome: Optional[ReviewOutcome] = Field(default=None, description="The latest review's outcome.")
    review_actor: Optional[str] = None


class RunList(_Strict):
    total: int = Field(description="Decisions that match, before the limit.")
    outcomes: dict[str, int] = Field(description="How many of all matching decisions had each outcome.")
    runs: list[RunSummary] = Field(description="Newest first, up to the limit.")


class RuleChange(_Strict):
    rule: str
    about: Optional[str] = Field(default=None, description="The column, for a subgroup rule.")
    first_outcome: Optional[Outcome] = None
    second_outcome: Optional[Outcome] = None
    first_observed: Optional[str] = None
    second_observed: Optional[str] = None


class MeasurementChange(_Strict):
    metric: str
    first: Optional[Measurement] = None
    second: Optional[Measurement] = None
    change: Change
    basis: str = Field(description="Why it was judged that way.")


class RunComparison(_Strict):
    first: RunSummary
    second: RunSummary
    rules: list[RuleChange] = Field(description="Rules whose outcome differs, or that only one decision has.")
    measurements: list[MeasurementChange]
    cautions: list[str] = Field(description="Reasons the two may not be directly comparable.")


class TrendPoint(_Strict):
    seq: int
    recorded_at: str
    subject_id: str
    outcome: Outcome
    measurement: Measurement
    settings_changed: bool = Field(description="Concordyn's settings differ from the point before.")
    policy_changed: bool = Field(description="The policy differs from the point before.")


class MetricTrend(_Strict):
    metric: str
    points: list[TrendPoint] = Field(description="Oldest first.")
    change: Change = Field(description="Last point against the first.")
    basis: str
    cautions: list[str]


class StoredAlert(_Strict):
    seq: int
    recorded_at: str
    subject_id: str
    project_id: Optional[str] = None
    outcome: Outcome = Field(description="What the gate decided.")
    alert: Alert


class AlertList(_Strict):
    total: int = Field(description="Alerts that match, before the limit.")
    alerts: list[StoredAlert] = Field(description="Newest decision first, up to the limit.")
