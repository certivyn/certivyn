"""Gate decisions and the people's reviews of them.

A decision is a pure function of its inputs: the same run or report and the same policy give the
same bytes. It therefore holds no clock time; the command line records the time in its log entry.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

DECISION_SCHEMA_VERSION = "0.1"

Outcome = Literal["allow", "refine", "human_review"]
ReviewOutcome = Literal["allow", "refine", "reject"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GateReason(_Strict):
    """One rule and what it found."""

    rule: str = Field(description='What was checked, e.g. "issue:fact_changed" or "release:max_fnr".')
    observed: str = Field(description='What was measured, e.g. "0.562 (95% CI 0.501 to 0.621; 145/258)".')
    threshold: Optional[str] = Field(default=None, description="The policy's limit, when the rule has one.")
    outcome: Outcome
    detail: Optional[str] = Field(default=None, description="Plain-language note: what it means, what to do.")


class GateDecision(_Strict):
    """The gate's decision on one live run (kind 'run') or one agent version (kind 'release')."""

    decision_id: str = Field(description="Fingerprint of kind, subject, attempt, policy and input.")
    kind: Literal["run", "release"]
    subject_id: str = Field(description="The run's record_id, or the agent version or report being judged.")
    attempt: Optional[int] = Field(default=None, ge=1, description="Run gate: 1 for the first try.")
    outcome: Outcome
    reasons: list[GateReason] = Field(min_length=1)
    policy_id: str
    policy_version: int
    policy_sha256: str = Field(description="Fingerprint of the exact policy used.")
    input_sha256: str = Field(description="Concordyn's fingerprint of what was measured.")
    settings_sha256: Optional[str] = Field(default=None, description="Concordyn's fingerprint of its settings.")
    concordyn_version: str
    certivyn_version: str
    schema_version: str = DECISION_SCHEMA_VERSION


class ReviewRecord(_Strict):
    """A named person's decision on a gate decision: a run sent to review, or an override."""

    review_id: str
    decision_id: str
    outcome: ReviewOutcome
    actor: str = Field(min_length=1, description="The person who decided. Required.")
    reason: str = Field(min_length=10, description="Why, in their words. At least 10 characters.")
    recorded_at: datetime
    schema_version: str = DECISION_SCHEMA_VERSION
