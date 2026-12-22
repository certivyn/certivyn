"""Alerts warn without changing a decision; an export can be checked without the store."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from certivyn import ResultStore, StoreError, export_history, gate_release, list_alerts, record_review, verify_export
from certivyn.gate.common import sha256_json
from certivyn.schemas import GatePolicy
from certivyn.schemas.history import Measurement
from certivyn.storage import measurements_from_report
from certivyn.storage.alerts import find_alerts
from tests.conftest import AGENT, SCREENER, SCREENING_PACKS, example
from tests.test_history_store import fill, raw

T0 = datetime(2027, 1, 1, tzinfo=timezone.utc)
POLICY = GatePolicy.model_validate({"policy_id": "p", "version": 1, "release_gate": {
    "max_fnr": 0.10, "min_accuracy": 0.90, "max_silent_failures": 0, "min_checks_before_acting": 1.0,
    "max_subgroup_gap": {"fnr": 0.05}, "near_limit": 0.8}})
NEAR_SCREENER = example(SCREENER).model_copy(update={
    "release_gate": example(SCREENER).release_gate.model_copy(update={"near_limit": 0.8})})


def kinds(m, policy=POLICY):
    return [a.kind for a in find_alerts([m], policy, None)]


@pytest.mark.parametrize("metric, value, low, high, expected", [
    ("fnr", .05, .04, .06, None), ("fnr", .079, .07, .09, None), ("fnr", .08, .07, .09, "near_limit"),
    ("fnr", .15, .11, .20, "over_limit"),  # the whole interval is over
    ("fnr", .11, .08, .14, "near_limit"),  # past the limit, but the interval straddles it: the gate asks a person
    ("fnr", .15, None, None, "near_limit"),  # no interval: the gate cannot call it broken, so neither can an alert
    ("accuracy", .99, .98, .995, None), ("accuracy", .91, .88, .93, "near_limit"), ("accuracy", .85, .80, .89, "over_limit"),
    ("checks_before_acting", 1.0, .99, 1.0, None), ("checks_before_acting", .999, .99, 1.0, "over_limit"),  # every case
    ("silent_failures", 0, None, None, None), ("silent_failures", 1, None, None, "over_limit"),  # counts
    ("gap.fnr.sex", .045, .04, .049, "near_limit"), ("gap.fpr.sex", .9, .8, .95, None), ("fpr", .9, .8, .95, None),  # no limit set
    ("fnr", None, None, None, None),
])
def test_over_follows_the_gate_and_near_follows_the_policy(metric, value, low, high, expected):
    assert kinds(Measurement(metric=metric, value=value, low=low, high=high)) == ([expected] if expected else [])


def test_over_limit_alerts_are_exactly_the_limits_the_gate_found_broken(reports):
    names = {"checks_before_acting": "min_checks_before_acting", "facts_at_decision": "min_facts_at_decision",
             "accuracy": "min_accuracy", "coverage": "min_coverage"}
    seen = 0
    for report in reports.values():
        for name in (SCREENER, AGENT):
            decision = gate_release(report, example(name))
            broken = sorted(r.rule for r in decision.reasons if r.outcome == "refine")
            alerts = [a.metric for a in find_alerts(measurements_from_report(report), example(name), None)]
            rules = sorted("release:" + (f"max_subgroup_gap.{m.split('.')[1]}" if m.startswith("gap.")
                                         else names.get(m, f"max_{m}")) for m in alerts)
            assert rules == broken
            seen += len(broken)
    assert seen > 10


def test_without_the_policy_setting_there_is_no_near_alert_and_no_hidden_number():
    policy = POLICY.model_copy(update={"release_gate": POLICY.release_gate.model_copy(update={"near_limit": None})})
    assert kinds(Measurement(metric="fnr", value=.099, low=.095, high=.0999), policy) == []


def test_alerts_are_stored_and_listed_and_leave_the_decision_alone(tmp_path, reports):
    policy = NEAR_SCREENER
    with ResultStore(tmp_path / "h.db") as store:
        for i, run in enumerate(("precise", "template")):
            report = reports[(SCREENING_PACKS[1], run)]
            decision = gate_release(report, policy, subject_id=run)
            entry = store.record_decision(decision, report, policy=policy, project_id="t2d", recorded_at=T0 + timedelta(days=i))
            assert entry.decision == decision
        assert [(a.seq, a.alert.metric) for a in list_alerts(store, kind="near_limit").alerts] == [(1, "ece")]
        worse = {a.alert.metric: a.alert for a in list_alerts(store, kind="worse").alerts}
        assert worse["gap.fnr.obesity_flag"].compared_with == 1 and "ece" not in worse
        over = {a.alert.metric for a in list_alerts(store, kind="over_limit").alerts}
        assert {"fnr", "gap.fnr.obesity_flag", "silent_failures"} <= over
        assert list_alerts(store, until="2027-01-02").total == 1 and list_alerts(store, project_id="x").total == 0
        assert store.verify().ok


def test_worse_compares_only_inside_one_project_and_tenant(tmp_path, reports):
    good, bad = (reports[(SCREENING_PACKS[1], r)] for r in ("precise", "template"))
    policy = example(SCREENER)
    with ResultStore(tmp_path / "h.db") as store:
        store.record_decision(gate_release(good, policy), good, project_id="a", tenant_id="t1")
        for project, tenant in ((None, None), ("b", "t1"), ("a", "t2"), ("a", None)):
            entry = store.record_decision(gate_release(bad, policy), bad, project_id=project, tenant_id=tenant)
            assert not [a for a in entry.alerts if a.kind == "worse"], (project, tenant)


def test_alerts_need_the_policy_that_decided(tmp_path, reports):
    report = reports[(SCREENING_PACKS[1], "precise")]
    with ResultStore(tmp_path / "h.db") as store:
        with pytest.raises(ValueError, match="not the one the decision was made with"):
            store.record_decision(gate_release(report, example(SCREENER)), report, policy=POLICY)
        assert store.head() is None


@pytest.fixture()
def full(tmp_path, reports):
    path = tmp_path / "h.db"
    policy, report = NEAR_SCREENER, reports[(SCREENING_PACKS[1], "precise")]
    with ResultStore(path) as store:
        decision = gate_release(report, policy, subject_id="v1")
        for project in ("a", "b", "a"):
            store.record_decision(decision, report, policy=policy, project_id=project)
        store.record_review(record_review(decision, "allow", "Ann ×", "Small groups looked at by hand."), project_id="a")
    return path


def _export(path, out, **within):
    with ResultStore(path, read_only=True) as store:
        return export_history(store, out, **within), store.head()


def test_an_export_holds_everything_and_can_be_checked(tmp_path, full):
    out = tmp_path / "audit.json"
    check, head = _export(full, out)
    assert check.ok and verify_export(out) == check and verify_export(out, head).ok
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["complete"] and data["head"] == head and len(data["entries"]) == 4
    assert data["entries"][3]["body"]["review"]["actor"] == "Ann ×"  # readable, not an escaped string
    with pytest.raises(StoreError, match="already exists"):
        _export(full, out)


@pytest.mark.parametrize("n", range(4))
def test_a_changed_or_shortened_export_is_found(tmp_path, full, n):
    out = tmp_path / "audit.json"
    _export(full, out)
    data = json.loads(out.read_text(encoding="utf-8"))
    changed = json.loads(json.dumps(data))
    changed["entries"][n]["recorded_by"] = "someone else"
    out.write_text(json.dumps(changed), encoding="utf-8")
    assert verify_export(out).first_bad_seq == n + 1
    del data["entries"][n]
    out.write_text(json.dumps(data), encoding="utf-8")
    assert not verify_export(out).ok


def test_part_of_a_history_says_it_is_a_part(tmp_path, full):
    out = tmp_path / "a.json"
    _export(full, out, project_id="a")
    data = json.loads(out.read_text(encoding="utf-8"))
    assert [e["seq"] for e in data["entries"]] == [1, 3, 4] and not data["complete"]
    check = verify_export(out)
    assert check.ok and check.head is None and "part of a history" in check.problem
    data["entries"][1]["project_id"] = "b"
    out.write_text(json.dumps(data), encoding="utf-8")
    assert verify_export(out).first_bad_seq == 3


def test_a_broken_history_is_exported_with_its_problem(tmp_path):
    path, out = fill(tmp_path / "h.db"), tmp_path / "audit.json"
    raw(path, ("UPDATE entries SET body = 'not json' WHERE seq = 2", ()))
    check, _ = _export(path, out)
    assert not check.ok and check.first_bad_seq == 2 and verify_export(out).first_bad_seq == 2
    assert json.loads(out.read_text(encoding="utf-8"))["entries"][1]["body"] == "not json"


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"format": "x"}', '{"format": "certivyn-history-export-1", "entries": [1]}'])
def test_other_files_are_not_exports(tmp_path, text):
    (tmp_path / "x.json").write_text(text, encoding="utf-8")
    with pytest.raises(StoreError, match="not a Certivyn history export"):
        verify_export(tmp_path / "x.json")


def test_an_alert_is_part_of_the_chain(tmp_path, full):
    import sqlite3

    db = sqlite3.connect(full)
    row = list(db.execute("SELECT * FROM entries WHERE seq = 1").fetchone())
    db.close()
    body = json.loads(row[7])
    assert body.pop("alerts") and sha256_json(row[:-1]) == row[-1]
    raw(full, ("UPDATE entries SET body = ? WHERE seq = 1", (json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False),)))
    with ResultStore(full, read_only=True) as store:
        assert store.verify().first_bad_seq == 1
