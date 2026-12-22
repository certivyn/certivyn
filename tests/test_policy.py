"""Policies: examples load, bad policies are refused with every problem listed (success criterion 6)."""

import pytest
import yaml

from certivyn.policies import (
    EXAMPLES_DIR,
    PolicyError,
    list_example_policies,
    load_policy,
    policy_sha256,
    validate_policy,
)
from tests.conftest import AGENT, SCREENER, example


def test_example_policies_load():
    names = sorted(load_policy(p).policy_id for p in list_example_policies())
    assert names == [AGENT, SCREENER]
    assert example(AGENT).run_gate is not None and example(AGENT).release_gate is not None
    assert example(SCREENER).run_gate is None


def test_a_bad_policy_lists_every_problem_at_once():
    bad = {
        "policy_id": "Bad Name!",
        "version": 0,
        "run_gate": {"issue_outcomes": {"missing_check": "maybe", "missing_chek": "refine"},
                     "unlisted_issue": "allow", "max_refinements": -1, "surprise": 1},
        "release_gate": {"max_fnr": 1.5, "review_on_warnings": ["not_a_warning"], "max_fnr_gap": 0.1},
    }
    check = validate_policy(bad)
    assert not check.ok
    fields = {p.field for p in check.problems}
    for expected in ("policy_id", "version", "run_gate.issue_outcomes.missing_check",
                     "run_gate.issue_outcomes.missing_chek", "run_gate.unlisted_issue", "run_gate.max_refinements",
                     "run_gate.surprise", "release_gate.max_fnr", "release_gate.review_on_warnings",
                     "release_gate.max_fnr_gap"):
        assert expected in fields, (expected, sorted(fields))
    with pytest.raises(PolicyError) as err:
        load_policy(bad)
    assert len(err.value.check.problems) == len(check.problems)


def test_unlisted_issues_can_never_be_allowed():
    check = validate_policy({"policy_id": "p", "version": 1, "run_gate": {"unlisted_issue": "allow"}})
    assert not check.ok and check.problems[0].field == "run_gate.unlisted_issue"


def test_a_policy_needs_a_gate_and_a_release_gate_needs_a_rule():
    assert not validate_policy({"policy_id": "p", "version": 1}).ok
    assert not validate_policy({"policy_id": "p", "version": 1, "release_gate": {}}).ok


def test_unreadable_policy_files_are_reported(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("policy_id: [unclosed", encoding="utf-8")
    check = validate_policy(bad)
    assert not check.ok and "cannot read" in check.problems[0].message
    assert not validate_policy(tmp_path / "missing.yaml").ok


def test_fingerprint_follows_content_not_layout(tmp_path):
    raw = yaml.safe_load((EXAMPLES_DIR / f"{AGENT}.yaml").read_text(encoding="utf-8"))
    reordered = tmp_path / "same.yaml"
    reordered.write_text("# a comment\n" + yaml.safe_dump(dict(reversed(list(raw.items())))), encoding="utf-8")
    assert policy_sha256(load_policy(reordered)) == policy_sha256(example(AGENT))
    raw["version"] = 2
    assert policy_sha256(load_policy(raw)) != policy_sha256(example(AGENT))


def test_fingerprints_are_the_same_as_in_the_released_0_1_0():
    # Printed by the certivyn 0.1.0 package, not by this code.
    assert policy_sha256(example(AGENT)) == "af161eb34b35511060d1994f778a668180b3243145f2cf96bf89517dec295130"
    assert policy_sha256(example(SCREENER)) == "a5cf5fd30a15df0222507d3fda4b5d707cd17679782eb1e45423556f572bc65b"


def test_near_limit_is_part_of_the_policy_only_when_set():
    base = {"policy_id": "p", "version": 1, "release_gate": {"max_fnr": 0.1}}
    near = {**base, "release_gate": {"max_fnr": 0.1, "near_limit": 0.8}}
    assert policy_sha256(load_policy(base)) != policy_sha256(load_policy(near))
    for bad in (0, 1, 80):
        assert not validate_policy({**base, "release_gate": {"max_fnr": 0.1, "near_limit": bad}}).ok
    assert not validate_policy({**base, "release_gate": {"near_limit": 0.8}}).ok  # an alert setting is not a rule
