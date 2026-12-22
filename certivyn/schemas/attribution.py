"""A critic's report: what went wrong in a run, where it shows, and what to try. Advice only: it changes nothing."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from certivyn.schemas.decision import _Strict

ATTRIBUTION_SCHEMA_VERSION = "0.1"

Severity = Literal["fixable", "needs_person"]


class AttributionFinding(_Strict):
    category: str = Field(min_length=1, description='The kind of error, e.g. "missing_check".')
    evidence_step_ids: list[str] = Field(default_factory=list, description="Steps of the run that show it.")
    observed: str = Field(description="What was found.")
    severity: Severity = Field(description="fixable: the policy lets the agent retry. needs_person: it sends this to a "
                                           "person.")
    suggested_fix: str = Field(min_length=1, description="What to try. A suggestion: nothing applies it automatically.")


class AttributionReport(_Strict):
    decision_id: str = Field(description="The gate decision this explains.")
    record_id: str
    critic: str = Field(min_length=1, description="Which critic wrote it.")
    findings: list[AttributionFinding]
    schema_version: str = ATTRIBUTION_SCHEMA_VERSION
