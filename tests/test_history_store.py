"""The result store: append-only, chained, and honest about tampering."""

import json
import multiprocessing
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from certivyn import ResultStore, StoreError, gate_release, gate_runs, record_review
from certivyn.gate.common import sha256_json
from certivyn.schemas import GateDecision
from tests.conftest import AGENT, SCREENER, SCREENING_PACKS, TRAJECTORY_PACK, example

T0 = datetime(2027, 1, 1, tzinfo=timezone.utc)
COLUMNS = ("type", "recorded_at", "project_id", "tenant_id", "recorded_by", "origin", "body", "prev_hash", "entry_hash")


def plain_decision(n: int, outcome: str = "allow") -> GateDecision:
    """A small fixed decision: no version numbers from the environment."""
    return GateDecision(
        decision_id=sha256_json(["d", n]), kind="run", subject_id=f"SYN-{n}", attempt=1, outcome=outcome,
        reasons=[{"rule": "issues:none", "observed": "no issues × ≥", "outcome": outcome}], policy_id="p",
        policy_version=1, policy_sha256="a" * 64, input_sha256=sha256_json(n), settings_sha256="b" * 64,
        concordyn_version="2.0.2", certivyn_version="0.2.0")


def fill(path, n=6):
    with ResultStore(path) as store:
        for i in range(n):
            store.record_decision(plain_decision(i), project_id="p1", recorded_by="ci", recorded_at=T0 + timedelta(days=i))
    return path


def raw(path, *statements):
    """Edit the file behind Certivyn's back, the way someone hiding something would."""
    db = sqlite3.connect(path)
    db.execute("DROP TRIGGER IF EXISTS entries_no_update")
    db.execute("DROP TRIGGER IF EXISTS entries_no_delete")
    for sql, args in statements:
        db.execute(sql, args)
    db.commit()
    db.close()


def check(path, head=None):
    with ResultStore(path, read_only=True) as store:
        return store.verify(head)


def test_an_untouched_history_is_intact(tmp_path):
    result = check(fill(tmp_path / "h.db"))
    assert result.ok and result.n_entries == 6 and result.head.startswith("6:")


def test_the_chain_is_the_same_on_every_system(tmp_path):
    # Fixed input, fixed times: CI recomputes this fingerprint on Windows, macOS and Linux.
    assert check(fill(tmp_path / "h.db")).head == "6:f8f12f73f858477daf95a58cc958d312f780123e862f1e50d30a5adbd3308326"


@pytest.mark.parametrize("seq", range(1, 7))
@pytest.mark.parametrize("column", COLUMNS)
def test_changing_any_field_of_any_record_is_found(tmp_path, seq, column):
    path = fill(tmp_path / "h.db")
    raw(path, (f"UPDATE entries SET {column} = coalesce({column}, '') || 'x' WHERE seq = ?", (seq,)))
    result = check(path)
    assert not result.ok and result.first_bad_seq == seq and result.n_entries == seq - 1


@pytest.mark.parametrize("seq", range(1, 7))
def test_deleting_any_record_is_found_including_the_newest(tmp_path, seq):
    path = fill(tmp_path / "h.db")
    raw(path, ("DELETE FROM entries WHERE seq = ?", (seq,)))
    result = check(path)
    assert not result.ok and result.first_bad_seq == seq and "missing" in result.problem


@pytest.mark.parametrize("seq", range(1, 7))
def test_changing_a_record_and_its_own_fingerprint_is_still_found(tmp_path, seq):
    path = fill(tmp_path / "h.db")
    db = sqlite3.connect(path)
    row = list(db.execute("SELECT * FROM entries WHERE seq = ?", (seq,)).fetchone())
    db.close()
    row[7] = row[7].replace('"outcome":"allow"', '"outcome":"refine"')
    raw(path, ("UPDATE entries SET body = ?, entry_hash = ? WHERE seq = ?", (row[7], sha256_json(row[:-1]), seq)))
    assert not check(path).ok


def test_deleting_and_renumbering_is_found(tmp_path):
    path = fill(tmp_path / "h.db")
    raw(path, ("DELETE FROM entries WHERE seq = 3", ()), ("UPDATE entries SET seq = seq - 1 WHERE seq > 3", ()))
    assert check(path).first_bad_seq == 3


def test_swapping_two_records_is_found(tmp_path):
    path = fill(tmp_path / "h.db")
    raw(path, ("UPDATE entries SET seq = 99 WHERE seq = 2", ()), ("UPDATE entries SET seq = 2 WHERE seq = 3", ()),
        ("UPDATE entries SET seq = 3 WHERE seq = 99", ()))
    assert check(path).first_bad_seq == 2


def test_losing_the_record_of_the_end_is_found(tmp_path):
    path = fill(tmp_path / "h.db")
    raw(path, ("DELETE FROM head", ()))
    assert not check(path).ok


def test_only_a_saved_head_catches_a_history_rewritten_from_end_to_end(tmp_path):
    """The stated limit: with write access and no saved head, a full rewrite cannot be told from the real thing."""
    real = fill(tmp_path / "real.db")
    saved = check(real).head
    forged = tmp_path / "forged.db"
    with ResultStore(forged) as store:
        for i in range(6):
            store.record_decision(plain_decision(i, "refine" if i == 2 else "allow"), recorded_at=T0 + timedelta(days=i))
    assert check(forged).ok
    assert not check(forged, saved).ok
    short = fill(tmp_path / "short.db", 4)
    assert check(short).ok and "saved head" in check(short, saved).problem


def test_a_saved_head_still_holds_after_more_records(tmp_path):
    path = fill(tmp_path / "h.db")
    saved = check(path).head
    with ResultStore(path) as store:
        store.record_decision(plain_decision(7))
    assert check(path, saved).ok
    with pytest.raises(ValueError):
        check(path, "nonsense")


def test_nothing_is_added_to_a_history_whose_end_was_changed(tmp_path):
    path = fill(tmp_path / "h.db")
    raw(path, ("DELETE FROM entries WHERE seq = 6", ()))
    with ResultStore(path) as store, pytest.raises(StoreError, match="nothing was added"):
        store.record_decision(plain_decision(9))


def test_ordinary_edits_and_deletes_are_refused(tmp_path):
    db = sqlite3.connect(fill(tmp_path / "h.db"))
    for sql in ("UPDATE entries SET origin = 'x'", "DELETE FROM entries"):
        with pytest.raises(sqlite3.Error, match="append-only"):
            db.execute(sql)
    db.close()


def test_read_only_never_creates_or_writes(tmp_path):
    with pytest.raises(StoreError, match="no history"):
        ResultStore(tmp_path / "none.db", read_only=True)
    assert not (tmp_path / "none.db").exists()
    with ResultStore(fill(tmp_path / "h.db"), read_only=True) as store, pytest.raises(StoreError, match="read-only"):
        store.record_decision(plain_decision(1))


def test_other_files_are_refused_and_left_alone(tmp_path):
    other = tmp_path / "other.db"
    db = sqlite3.connect(other)
    db.execute("CREATE TABLE mine (x)")
    db.commit()
    db.close()
    text = tmp_path / "notes.txt"
    text.write_text("not a database " * 100, encoding="utf-8")
    for path in (other, text):
        before = path.read_bytes()
        with pytest.raises(StoreError):
            ResultStore(path)
        assert path.read_bytes() == before


def test_many_decisions_are_saved_together_or_not_at_all(tmp_path):
    def broken():
        yield plain_decision(1)
        raise RuntimeError("stopped half way")

    with ResultStore(tmp_path / "h.db") as store:
        with pytest.raises(RuntimeError):
            store.record_decisions(broken())
        assert store.head() is None


def _writer(path, start):
    for i in range(20):
        with ResultStore(path) as store:
            store.record_decision(plain_decision(start + i))


def test_several_programs_can_write_at_once(tmp_path):
    path = tmp_path / "h.db"
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_writer, args=(path, n * 100)) for n in range(3)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
    assert [p.exitcode for p in procs] == [0, 0, 0]
    result = check(path)
    assert result.ok and result.n_entries == 60


def test_a_review_needs_its_decision(tmp_path):
    decision = plain_decision(1, "human_review")
    review = record_review(decision, "reject", "Ann Reviewer", "Wrong eGFR at the decision.")
    with ResultStore(tmp_path / "h.db") as store:
        with pytest.raises(StoreError, match="record the decision first"):
            store.record_review(review)
        store.record_decision(decision, project_id="p1", tenant_id="site-a")
        entry = store.record_review(review)
    assert (entry.project_id, entry.tenant_id, entry.review) == ("p1", "site-a", review)


def test_no_patient_record_from_a_report_is_stored(tmp_path, reports, loader):
    report = reports[(SCREENING_PACKS[1], "template")]
    listed = set(report["silent_failures"]["record_ids"])
    assert listed, "the report names patients, so this test means something"
    path = tmp_path / "h.db"
    with ResultStore(path) as store:
        entry = store.record_decision(gate_release(report, example(SCREENER), subject_id="v1"), report)
    assert {"fnr", "gap.fnr.obesity_flag", "silent_failures"} <= {m.metric for m in entry.measurements}
    stored = path.read_bytes().decode("utf-8", "ignore")
    assert not [r for r in listed if r in stored]


def test_a_report_must_be_the_one_that_was_judged(tmp_path, reports):
    decision = gate_release(reports[(SCREENING_PACKS[1], "template")], example(SCREENER))
    with ResultStore(tmp_path / "h.db") as store, pytest.raises(ValueError, match="fingerprints differ"):
        store.record_decision(decision, reports[(SCREENING_PACKS[1], "precise")])


@pytest.mark.parametrize("report", [{}, {"provenance": {"input_sha256": "x"}}, {"overall": {"fnr": {"value": "high"}}}, [], "x"])
def test_a_broken_report_still_leaves_a_record(tmp_path, report):
    decision = gate_release(report, example(SCREENER))
    assert decision.outcome == "human_review"
    with ResultStore(tmp_path / "h.db") as store:
        assert store.record_decision(decision, report).decision == decision


def test_an_old_log_imports_with_nothing_lost(tmp_path, agent_runs):
    from certivyn.cli import _log

    runs, sources = agent_runs[f"{TRAJECTORY_PACK}/planted_faults"]
    decisions = gate_runs(runs[:60], example(AGENT), sources=sources)
    held = next(d for d in decisions if d.outcome != "allow")
    log = tmp_path / "gate.log.jsonl"
    _log(log, "decision", decisions + [decisions[0]])  # the same decision twice is two lines, so two entries
    _log(log, "review", [record_review(held, "reject", "Ann Reviewer", "Wrong value at the decision.")])
    lines = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    path = tmp_path / "h.db"
    with ResultStore(path) as store:
        assert store.import_log(log, project_id="old") == (62, 0)
        assert store.import_log(log, project_id="old") == (0, 62)
        back = list(store.entries())
    assert [(e.decision or e.review).model_dump(mode="json") for e in back] == [x["record"] for x in lines]
    assert [datetime.fromisoformat(e.recorded_at) for e in back] == [datetime.fromisoformat(x["logged_at"]) for x in lines]
    assert {e.origin for e in back} == {"imported"} and check(path).ok


def test_a_log_with_a_bad_line_imports_nothing_and_lists_every_problem(tmp_path):
    good = {"logged_at": T0.isoformat(), "type": "decision", "record": plain_decision(1).model_dump(mode="json")}
    log = tmp_path / "bad.jsonl"
    log.write_text("\n".join([json.dumps(good), "{oops", json.dumps({**good, "type": "note"}), json.dumps({"type": "review"}),
                              "[]", json.dumps({**good, "record": {}})]), encoding="utf-8")
    with ResultStore(tmp_path / "h.db") as store:
        with pytest.raises(StoreError) as err:
            store.import_log(log)
        assert all(f"line {n}:" in str(err.value) for n in (2, 3, 4, 5, 6)) and store.head() is None
