"""Reviews need a named person and a reason; every decision explains itself (success criterion 5)."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from certivyn import explain_decision, gate_release, record_review
from certivyn.gate import gate_runs
from tests.conftest import AGENT, SCREENER, SCREENING_PACKS, TRAJECTORY_PACK, example

WHEN = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)


def _decision(reports):
    return gate_release(reports[(SCREENING_PACKS[1], "template")], example(SCREENER), subject_id="t2d-template")


def test_a_review_names_a_person_and_a_reason(reports):
    d = _decision(reports)
    rec = record_review(d, "reject", "  Emmanuel Fle Chea ", "Misses every eligible patient with obesity.",
                        recorded_at=WHEN)
    assert rec.decision_id == d.decision_id and rec.actor == "Emmanuel Fle Chea" and rec.outcome == "reject"
    assert rec.review_id == record_review(d.model_dump(mode="json"), "reject", "Emmanuel Fle Chea",
                                          "Misses every eligible patient with obesity.", recorded_at=WHEN).review_id


@pytest.mark.parametrize("actor,reason", [("", "a long enough reason"), ("Ann", "too short")])
def test_a_review_without_a_person_or_a_reason_is_refused(reports, actor, reason):
    with pytest.raises(ValidationError):
        record_review(_decision(reports), "allow", actor, reason, recorded_at=WHEN)


def test_a_review_needs_a_time_zone(reports):
    with pytest.raises(ValueError):
        record_review(_decision(reports), "allow", "Ann", "a long enough reason", recorded_at=datetime(2026, 12, 21))


def test_every_reason_carries_its_evidence(reports, agent_runs):
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    decisions = gate_runs(runs, example(AGENT), sources=sources) + [
        gate_release(r, example(SCREENER)) for r in reports.values()]
    for d in decisions:
        assert d.policy_sha256 and d.input_sha256 and d.decision_id
        for reason in d.reasons:
            assert reason.rule and reason.observed
    thresholds = [r for d in decisions if d.kind == "release" for r in d.reasons if r.rule.startswith("release:max_")]
    assert thresholds and all(r.threshold for r in thresholds if "sparse" not in r.rule)


def test_explanations_are_plain_words(reports):
    text = explain_decision(_decision(reports))
    assert text.startswith("## Gate decision: refine")
    assert "Not ready: fix the agent before release." in text
    assert "release:max_fnr" in text and "eligibility-screener" in text
    assert "not clinical truth" in text
    assert explain_decision(_decision(reports).model_dump(mode="json")) == text
