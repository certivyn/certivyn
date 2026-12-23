"""A policy that does not check subgroups must not quietly allow a report that has them (since 0.3.1)."""

import pytest
from concordyn import evaluate

from certivyn import gate_benchmark, gate_release, validate_policy
from certivyn.policies import EXAMPLES_DIR, load_policy, policy_sha256

T2D = "eligibility-screening-t2d-synthetic-v1"
RULE = "release:unchecked_subgroups"
EXAMPLES_030 = {  # fingerprints written by the released 0.3.0
    "eligibility-agent.yaml": "af161eb34b35511060d1994f778a668180b3243145f2cf96bf89517dec295130",
    "eligibility-screener.yaml": "a5cf5fd30a15df0222507d3fda4b5d707cd17679782eb1e45423556f572bc65b",
}


def policy(**rules):
    return {"policy_id": "p", "version": 1, "release_gate": rules}


def report(columns=("obesity",), groups=("no", "yes")):
    """100 right answers, half in each group."""
    rows = [{"record_id": f"SYN-{i}", "gold": {"label": "eligible" if i % 4 < 2 else "ineligible"},
             "final_output": {"label": "eligible" if i % 4 < 2 else "ineligible"},
             "subgroup_fields": {"obesity": groups[i % len(groups)]}} for i in range(400)]
    return evaluate(rows, {"task_type": "binary", "positive_label": "eligible", "subgroup_columns": list(columns)})


def test_the_screener_that_misses_every_patient_with_obesity_is_not_allowed_on_accuracy_alone():
    decision = gate_benchmark(T2D, "template", policy(min_accuracy=0.9))
    assert decision.outcome == "human_review"
    assert [(r.rule, r.outcome) for r in decision.reasons] == [("release:min_accuracy", "allow"), (RULE, "human_review")]
    assert "obesity" in decision.reasons[1].observed and "does not check subgroups" in decision.reasons[1].detail


def test_accepting_it_must_be_written_in_the_policy_and_stays_on_the_record():
    silent, said = policy(min_accuracy=0.9), policy(min_accuracy=0.9, unchecked_subgroups="allow")
    decision = gate_benchmark(T2D, "template", said)
    assert decision.outcome == "allow" and decision.reasons[-1].rule == RULE  # allowed, and the reason still says so
    assert policy_sha256(load_policy(silent)) != policy_sha256(load_policy(said))
    assert policy_sha256(load_policy(silent)) == policy_sha256(load_policy(policy(min_accuracy=0.9, unchecked_subgroups="human_review")))


@pytest.mark.parametrize("columns, groups", [((), ("no", "yes")), (("obesity",), ("no",))])
def test_a_report_with_nothing_to_compare_is_not_held_up(columns, groups):
    decision = gate_release(report(columns, groups), policy(min_accuracy=0.9))
    assert decision.outcome == "allow" and RULE not in [r.rule for r in decision.reasons]


def test_a_policy_that_checks_subgroups_never_gets_this_reason_and_keeps_its_fingerprint():
    decision = gate_release(report(), policy(max_subgroup_gap={"fnr": 0.2}))
    assert decision.outcome == "allow" and RULE not in [r.rule for r in decision.reasons]
    assert {n: policy_sha256(load_policy(EXAMPLES_DIR / n)) for n in EXAMPLES_030} == EXAMPLES_030


def test_a_clear_failure_still_comes_first():
    assert gate_benchmark(T2D, "template", policy(min_accuracy=0.99)).outcome == "refine"


def test_the_setting_alone_is_not_a_rule_and_a_typo_is_refused():
    assert not validate_policy(policy(unchecked_subgroups="allow")).ok
    assert not validate_policy(policy(min_accuracy=0.9, unchecked_subgroups="ignore")).ok
