"""List, compare and trend, checked on Concordyn's reference runs and on hand-made numbers."""

from datetime import datetime, timedelta, timezone

import pytest

from certivyn import ResultStore, StoreError, compare_runs, gate_release, get_metric_trend, list_runs, record_review
from certivyn.schemas.history import Measurement
from certivyn.storage.history import judge_change
from tests.conftest import AGENT, SCREENER, SCREENING_PACKS, TRAJECTORY_PACK, example
from tests.test_history_store import plain_decision

T0 = datetime(2027, 1, 1, tzinfo=timezone.utc)


@pytest.fixture()
def store(tmp_path, reports):
    """Three versions of the diabetes screener, one a month: template, precise, template again."""
    with ResultStore(tmp_path / "h.db") as s:
        for i, run in enumerate(["template", "precise", "template"]):
            report = reports[(SCREENING_PACKS[1], run)]
            s.record_decision(gate_release(report, example(SCREENER), subject_id=f"v{i + 1}"), report,
                              project_id="t2d", recorded_at=T0 + timedelta(days=30 * i))
        yield s


def test_list_is_newest_first_with_counts_and_filters(store):
    found = list_runs(store)
    assert [r.subject_id for r in found.runs] == ["v3", "v2", "v1"]
    assert found.outcomes == {"allow": 0, "refine": 2, "human_review": 1}
    assert "release:max_fnr" in found.runs[0].not_allowed_by
    assert [r.seq for r in list_runs(store, outcome="human_review").runs] == [2]
    assert list_runs(store, limit=1).total == 3 and len(list_runs(store, limit=1).runs) == 1
    # since is included, until is not
    assert [r.seq for r in list_runs(store, since="2027-01-31", until="2027-03-02").runs] == [2]
    assert list_runs(store, project_id="other").total == 0 and list_runs(store, kind="run").total == 0
    for bad in ({"since": "yesterday"}, {"since": "2027-01-01T10:00:00"}, {"limit": 0}):
        with pytest.raises(ValueError):
            list_runs(store, **bad)


def test_list_shows_the_latest_review(store):
    decision = next(e.decision for e in store.entries() if e.seq == 2)
    for outcome, actor, day in (("reject", "Ann", 1), ("allow", "Ben", 2)):
        store.record_review(record_review(decision, outcome, actor, "Looked at the small groups.",
                                          recorded_at=T0 + timedelta(days=day)))
    row = next(r for r in list_runs(store).runs if r.seq == 2)
    assert (row.n_reviews, row.review_outcome, row.review_actor) == (2, "allow", "Ben")
    assert row.outcome == "human_review"  # a review never edits the decision


def test_compare_finds_the_obesity_gap_closing(store):
    c = compare_runs(store, "v1", "v2")
    gap = next(m for m in c.measurements if m.metric == "gap.fnr.obesity_flag")
    assert gap.change == "better" and round(gap.first.value, 3) == 0.897 and gap.second.value == 0
    assert any(r.rule == "release:max_subgroup_gap.fnr" and r.about == "obesity_flag"
               and (r.first_outcome, r.second_outcome) == ("refine", "allow") for r in c.rules)
    assert c.cautions == []
    back = compare_runs(store, 2, "3")
    assert next(m for m in back.measurements if m.metric == "gap.fnr.obesity_flag").change == "worse"
    same = compare_runs(store, 1, 3)
    assert same.rules == [] and {m.change for m in same.measurements} == {"same"}


def test_compare_says_when_two_decisions_are_not_alike(store, reports):
    report = reports[(SCREENING_PACKS[1], "template")]
    policy = example(SCREENER).model_copy(update={"version": 2})
    store.record_decision(gate_release(report, policy, subject_id="other-policy"))
    c = compare_runs(store, "v1", "other-policy")
    assert any("different policies" in x for x in c.cautions) and any("without its report" in x for x in c.cautions)
    store.record_decision(plain_decision(1))
    for a, b in ((1, 5), (1, 99), ("v1", "no-such-version")):
        with pytest.raises(StoreError):
            compare_runs(store, a, b)


def test_trend_follows_one_measure(store):
    t = get_metric_trend(store, "gap.fnr.obesity_flag")
    assert [round(p.measurement.value, 3) for p in t.points] == [0.897, 0.0, 0.897]
    assert t.change == "same" and any("groups furthest apart" in x for x in t.cautions)
    assert get_metric_trend(store, "fnr", subject_id="v2").change == "unclear"  # one point is not a trend
    with pytest.raises(StoreError, match="this history has: accuracy, coverage"):
        get_metric_trend(store, "fnrr")


def test_trend_is_in_time_order_and_flags_changed_settings(store, reports):
    report = reports[(TRAJECTORY_PACK, "clean")]
    store.record_decision(gate_release(report, example(AGENT), subject_id="agent"), report,
                          recorded_at=T0 - timedelta(days=5))
    t = get_metric_trend(store, "fnr")
    assert t.points[0].subject_id == "agent" and t.points[0].seq == 4
    assert t.points[1].policy_changed and t.points[1].settings_changed and t.cautions
    assert get_metric_trend(store, "checks_before_acting").points[0].measurement.value == 1.0


def m(value, low=None, high=None):
    return Measurement(metric="x", value=value, low=low, high=high)


@pytest.mark.parametrize("metric, a, b, expected", [
    ("fnr", m(.5, .4, .6), m(.1, .05, .2), "better"), ("fnr", m(.1, .05, .2), m(.5, .4, .6), "worse"),
    ("accuracy", m(.5, .4, .6), m(.9, .8, .95), "better"), ("accuracy", m(.9, .8, .95), m(.5, .4, .6), "worse"),
    ("fnr", m(.5, .4, .6), m(.35, .3, .4), "unclear"),  # touching intervals still overlap
    ("fnr", m(.5, .4, .6), m(.5, .4, .6), "same"), ("fnr", m(None), m(.5, .4, .6), "unclear"),
    ("ece", m(.2), m(.01), "unclear"), ("silent_failures", m(151), m(0), "better"),
    ("silent_failures", m(0), m(1), "worse"), ("silent_failures", m(3), m(3), "same"),
])
def test_better_and_worse_need_intervals_that_do_not_overlap(metric, a, b, expected):
    assert judge_change(metric, a, b)[0] == expected
