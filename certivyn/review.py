"""A named person's decision on a gate decision. Reviews are records, never edits of the decision."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional, Union

from certivyn.gate.common import sha256_json
from certivyn.schemas.decision import GateDecision, ReviewOutcome, ReviewRecord


def record_review(decision: Union[GateDecision, dict[str, Any]], outcome: ReviewOutcome, actor: str, reason: str,
                  *, recorded_at: Optional[datetime] = None) -> ReviewRecord:
    """Record a person's decision. `actor` names the person; `reason` says why (at least 10 characters).
    `recorded_at` defaults to now, in UTC."""
    if isinstance(decision, dict):
        decision = GateDecision.model_validate(decision)
    when = recorded_at or datetime.now(timezone.utc)
    if when.tzinfo is None:
        raise ValueError("recorded_at needs a time zone")
    actor = actor.strip()
    reason = reason.strip()
    review_id = sha256_json({"decision": decision.decision_id, "outcome": outcome, "actor": actor,
                             "reason": reason, "at": when.isoformat()})
    return ReviewRecord(review_id=review_id, decision_id=decision.decision_id, outcome=outcome,
                        actor=actor, reason=reason, recorded_at=when)
