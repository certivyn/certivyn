"""Run gate: reference runs (success criterion 3) and failing closed (criterion 2)."""

from collections import Counter

import pytest

import certivyn.gate.run_gate as run_gate_module
from certivyn import gate_run, gate_runs, load_policy
from certivyn.gate.common import run_outcome
from certivyn.schemas.decision import GateReason
from tests.conftest import AGENT, RECORDED_PACK, TRAJECTORY_PACK, example


def _outcomes(decisions):
    return Counter(d.outcome for d in decisions)


def test_clean_runs_are_all_allowed(agent_runs):
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/clean"]
    decisions = gate_runs(runs, example(AGENT), sources=sources)
    assert len(decisions) == 500 and _outcomes(decisions) == {"allow": 500}


def test_every_planted_fault_is_kept_from_allow(agent_runs, loader):
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    decisions = {d.subject_id: d for d in gate_runs(runs, example(AGENT), sources=sources)}
    # Concordyn's own count of runs with issues, measured independently of Certivyn.
    from concordyn import check_runs
    flagged = {r.record_id for r in check_runs(runs, sources=sources).runs if r.issues}
    assert len(flagged) == 85
    assert {rid for rid, d in decisions.items() if d.outcome != "allow"} == flagged
    assert _outcomes(decisions.values()) == {"allow": 415, "refine": 50, "human_review": 35}


def test_recorded_real_model_runs_are_all_allowed(agent_runs):
    runs, sources = agent_runs[f"{RECORDED_PACK}/claude-haiku-4-5"]
    assert _outcomes(gate_runs(runs, example(AGENT), sources=sources)) == {"allow": 150}


def test_reasons_name_the_evidence(agent_runs):
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    by_id = {d.subject_id: d for d in gate_runs(runs, example(AGENT), sources=sources)}
    changed = [d for d in by_id.values() if any(r.rule == "issue:fact_changed" for r in d.reasons)]
    assert changed and all(d.outcome == "human_review" for d in changed)
    reason = next(r for r in changed[0].reasons if r.rule == "issue:fact_changed")
    assert "at the decision, given" in reason.observed and reason.detail


def _first_with(agent_runs, code):
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    from concordyn import check_runs
    report = check_runs(runs, sources=sources)
    rid = next(r.record_id for r in report.runs if r.issues == [code])
    return next(r for r in runs if r["record_id"] == rid), sources


def test_refinements_are_limited(agent_runs):
    run, sources = _first_with(agent_runs, "missing_check")
    policy = example(AGENT)
    assert [gate_run(run, policy, sources=sources, attempt=a).outcome for a in (1, 2, 3)] == \
        ["refine", "refine", "human_review"]
    third = gate_run(run, policy, sources=sources, attempt=3)
    assert third.reasons[-1].rule == "refinements:limit"
    assert len({gate_run(run, policy, sources=sources, attempt=a).decision_id for a in (1, 2, 3)}) == 3


def test_an_issue_the_policy_does_not_list_goes_to_a_person(agent_runs):
    run, sources = _first_with(agent_runs, "missing_check")
    policy = load_policy({"policy_id": "thin", "version": 1, "run_gate": {"issue_outcomes": {}}})
    d = gate_run(run, policy, sources=sources)
    assert d.outcome == "human_review" and "unlisted_issue" in d.reasons[0].detail


def test_a_person_outranks_a_retry():
    refine = GateReason(rule="a", observed="x", outcome="refine")
    person = GateReason(rule="b", observed="y", outcome="human_review")
    assert run_outcome([refine, person]) == "human_review"


def test_labels_can_always_go_to_a_person(agent_runs):
    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/clean"]
    decided = [r for r in runs if r["final_output"] and r["final_output"].get("label") == "ineligible"][0]
    raw = example(AGENT).model_dump(mode="json")
    raw["run_gate"]["always_review_labels"] = ["ineligible"]
    d = gate_run(decided, load_policy(raw), sources=sources)
    assert d.outcome == "human_review" and d.reasons[-1].rule == "label:always_review"


@pytest.mark.parametrize("bad_run", [{}, {"record_id": "x"}, {"record_id": "x", "trajectory": "nonsense"}, "text"])
def test_bad_runs_go_to_a_person_and_never_raise(bad_run):
    d = gate_run(bad_run, example(AGENT))
    assert d.outcome == "human_review" and d.reasons[0].rule.startswith("input:")


def test_a_measurement_failure_goes_to_a_person(agent_runs, monkeypatch):
    run, sources = _first_with(agent_runs, "missing_check")

    def broken(*args, **kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(run_gate_module, "check_runs", broken)
    d = gate_run(run, example(AGENT), sources=sources)
    assert d.outcome == "human_review" and d.reasons[0].rule == "input:error"


def test_a_missing_contract_field_goes_to_a_person(agent_runs, monkeypatch):
    run, sources = _first_with(agent_runs, "missing_check")
    real = run_gate_module.check_runs

    class Stripped:
        def __init__(self, report):
            self.report = report

        def model_dump(self, mode="json"):
            data = self.report.model_dump(mode=mode)
            del data["runs"][0]["issues"]
            return data

    monkeypatch.setattr(run_gate_module, "check_runs", lambda *a, **k: Stripped(real(*a, **k)))
    d = gate_run(run, example(AGENT), sources=sources)
    assert d.outcome == "human_review" and d.reasons[0].rule == "contract:missing_field"


def test_the_run_gate_needs_a_run_gate():
    with pytest.raises(ValueError):
        gate_run({"record_id": "x"}, example("eligibility-screener"))


# ------------------------------------------------------------------ codes the planted pack never produces


def _clean_run(agent_runs):
    import copy

    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/clean"]
    return copy.deepcopy(runs[0]), sources


def test_no_decision_is_sent_back(agent_runs):
    run, sources = _clean_run(agent_runs)
    run["trajectory"] = [s for s in run["trajectory"] if s.get("effect") == "read"]
    run["final_output"] = None
    d = gate_run(run, example(AGENT), sources=sources)
    assert "issue:no_decision" in {r.rule for r in d.reasons} and d.outcome == "refine"


def test_a_value_never_stated_is_sent_back(agent_runs):
    run, sources = _clean_run(agent_runs)
    run["expected_facts"] = {**run["expected_facts"], "prior_stroke": False}
    d = gate_run(run, example(AGENT), sources=sources)
    reason = next(r for r in d.reasons if r.rule == "issue:fact_not_stated")
    assert d.outcome == "refine" and "prior_stroke: never stated" in reason.observed


def test_a_quote_at_the_wrong_place_is_sent_back(agent_runs):
    run, sources = _clean_run(agent_runs)
    span = run["trajectory"][1]["citation_spans"][0]
    span["start"], span["end"] = span["start"] + 3, span["end"] + 3
    d = gate_run(run, example(AGENT), sources=sources)
    assert {r.rule: r.outcome for r in d.reasons}["issue:quote_offset_mismatch"] == "refine"


def test_a_quote_that_cannot_be_checked_goes_to_a_person(agent_runs):
    run, _ = _clean_run(agent_runs)
    d = gate_run(run, example(AGENT), sources=None)
    assert {r.rule: r.outcome for r in d.reasons}["issue:quote_unverifiable"] == "human_review"
    assert d.outcome == "human_review"
