"""Release gate: reference runs (success criterion 4), interval rules and failing closed (criterion 2)."""

import copy

import pytest

from certivyn import gate_release, load_policy
from certivyn.gate.common import judge_max, judge_min, release_outcome
from certivyn.schemas.decision import GateReason
from tests.conftest import AGENT, RECORDED_PACK, SCREENER, SCREENING_PACKS, TRAJECTORY_PACK, example


@pytest.mark.parametrize("pack", SCREENING_PACKS)
def test_template_screeners_must_be_fixed(reports, pack):
    d = gate_release(reports[(pack, "template")], example(SCREENER), subject_id=f"{pack}/template")
    assert d.outcome == "refine"
    assert any(r.rule == "release:max_fnr" and r.outcome == "refine" for r in d.reasons)


def test_the_obesity_gap_is_a_clear_failure(reports):
    d = gate_release(reports[(SCREENING_PACKS[1], "template")], example(SCREENER))
    gap = [r for r in d.reasons if r.rule == "release:max_subgroup_gap.fnr" and r.observed.startswith("obesity_flag")]
    assert gap and gap[0].outcome == "refine" and "yes vs no" in gap[0].observed


@pytest.mark.parametrize("pack", SCREENING_PACKS)
def test_precise_screeners_are_never_refined_only_small_groups_need_a_person(reports, pack):
    d = gate_release(reports[(pack, "precise")], example(SCREENER))
    assert d.outcome == "human_review"
    not_allowed = {r.rule.split(".")[0] for r in d.reasons if r.outcome != "allow"}
    assert not_allowed == {"release:sparse_subgroup"}


def test_small_groups_can_be_noted_without_blocking(reports):
    raw = example(SCREENER).model_dump(mode="json")
    raw["release_gate"]["sparse_subgroup"] = "allow"
    d = gate_release(reports[(SCREENING_PACKS[1], "precise")], load_policy(raw))
    assert d.outcome == "allow"
    assert any(r.rule.startswith("release:sparse_subgroup") for r in d.reasons)


def test_planted_faults_and_recorded_runs(reports):
    planted = gate_release(reports[(TRAJECTORY_PACK, "planted_faults")], example(AGENT))
    assert planted.outcome == "refine"
    rules = {r.rule for r in planted.reasons if r.outcome == "refine"}
    assert {"release:min_checks_before_acting", "release:min_facts_at_decision",
            "release:max_runs_decided_after_error"} <= rules
    recorded = gate_release(reports[(RECORDED_PACK, "claude-haiku-4-5")], example(AGENT))
    assert recorded.outcome == "human_review"
    assert {r.rule.split(".")[0] for r in recorded.reasons if r.outcome != "allow"} == {"release:sparse_subgroup"}


@pytest.mark.parametrize("low,high,value,limit,expected", [
    (0.01, 0.04, 0.02, 0.05, "allow"),
    (0.06, 0.09, 0.07, 0.05, "refine"),
    (0.03, 0.07, 0.05, 0.05, "human_review"),
    (0.00, 0.05, 0.02, 0.05, "allow"),
    (None, None, 0.02, 0.05, "human_review"),
    (0.0, 0.0, None, 0.05, "human_review"),
    (0.0, 0.2, 0.0, 0.0, "allow"),
    (0.0, 0.2, 0.01, 0.0, "refine"),
])
def test_maximum_against_the_interval(low, high, value, limit, expected):
    assert judge_max(low, high, value, limit)[0] == expected


@pytest.mark.parametrize("low,high,value,limit,expected", [
    (0.96, 0.99, 0.97, 0.95, "allow"),
    (0.80, 0.90, 0.85, 0.95, "refine"),
    (0.93, 0.97, 0.95, 0.95, "human_review"),
    (0.996, 1.0, 1.0, 1.0, "allow"),
    (0.99, 1.0, 0.999, 1.0, "refine"),
])
def test_minimum_against_the_interval(low, high, value, limit, expected):
    assert judge_min(low, high, value, limit)[0] == expected


def test_a_clear_failure_comes_before_review():
    refine = GateReason(rule="a", observed="x", outcome="refine")
    person = GateReason(rule="b", observed="y", outcome="human_review")
    allow = GateReason(rule="c", observed="z", outcome="allow")
    assert release_outcome([person, refine]) == "refine"
    assert release_outcome([allow, person]) == "human_review"
    assert release_outcome([allow]) == "allow"


def test_agent_step_rules_on_a_report_without_steps_go_to_a_person(reports):
    d = gate_release(reports[(SCREENING_PACKS[0], "precise")], example(AGENT))
    assert any(r.rule == "release:trajectory" and r.outcome == "human_review" for r in d.reasons)


def test_calibration_without_confidences_goes_to_a_person(reports):
    report = copy.deepcopy(reports[(SCREENING_PACKS[0], "precise")])
    report["calibration"]["available"] = False
    d = gate_release(report, load_policy({"policy_id": "c", "version": 1, "release_gate": {"max_ece": 0.1}}))
    assert d.outcome == "human_review"


@pytest.mark.parametrize("path", [["provenance", "input_sha256"], ["coverage"], ["overall", "fnr"],
                                  ["equity", "columns"], ["silent_failures", "n_silent"]])
def test_a_report_missing_a_field_goes_to_a_person(reports, path):
    report = copy.deepcopy(reports[(SCREENING_PACKS[0], "template")])
    node = report
    for key in path[:-1]:
        node = node[key]
    del node[path[-1]]
    d = gate_release(report, example(SCREENER))
    assert d.outcome == "human_review" and d.reasons[0].rule == "contract:missing_field"


@pytest.mark.parametrize("bad", [None, [], "report", {}])
def test_garbage_reports_go_to_a_person(bad):
    d = gate_release(bad, example(SCREENER))
    assert d.outcome == "human_review" and d.reasons[0].rule == "contract:missing_field"


def test_warnings_and_data_origin(reports):
    report = reports[(SCREENING_PACKS[0], "planted_faults")]
    pol = load_policy({"policy_id": "w", "version": 1, "release_gate": {
        "review_on_warnings": ["missing_predictions"], "allowed_data_origins": ["deidentified"]}})
    d = gate_release(report, pol)
    rules = {r.rule: r.outcome for r in d.reasons}
    assert rules["release:warning.missing_predictions"] == "human_review"
    assert rules["release:allowed_data_origins"] == "human_review"


def test_the_release_gate_needs_a_release_gate():
    with pytest.raises(ValueError):
        gate_release({}, load_policy({"policy_id": "r", "version": 1, "run_gate": {}}))
